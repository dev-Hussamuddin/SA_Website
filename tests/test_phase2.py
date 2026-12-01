from datetime import date, time

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Account, Role, manage_account
from apps.classrooms.models import Classroom
from apps.examinations.models import Exam, Exclusion
from apps.publication.models import Publication, publish
from apps.pdf_imports.models import ImportBatch, ImportFile, ImportRow
from apps.seating.models import Arrangement, Block, Placement, RoomUse
from apps.seating.services import record_revision, validate_revision
from apps.students.models import AcademicYear, ClassGroup, Department, Enrollment, Stream, Student, Subject


class FoundationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Account.objects.create_user("sample-admin", "Synthetic-passphrase-42", role=Role.ADMIN)
        cls.teacher = Account.objects.create_user("sample-teacher", "Synthetic-passphrase-43", role=Role.TEACHER)
        cls.creator = Account.objects.create_user("sample-creator", "Synthetic-passphrase-44", role=Role.CREATOR)
        cls.year = AcademicYear.objects.create(label="test year")
        cls.group = ClassGroup.objects.create(code="sample", level="FY", department=Department.objects.create(name="D"),
                                              stream=Stream.objects.create(name="S"))
        cls.subject = Subject.objects.create(code="X", name="Example")
        cls.subject.classes.add(cls.group)
        cls.enrollment = Enrollment.objects.create(student=Student.objects.create(name="Synthetic Student"),
                                                  academic_year=cls.year, class_group=cls.group, roll="001")
        cls.day = Arrangement.objects.create(date=date(2026, 1, 1), academic_year=cls.year)
        cls.exam = Exam.objects.create(academic_year=cls.year, date=cls.day.date, start=time(9), end=time(11),
                                      class_group=cls.group, subject=cls.subject)
        cls.room = Classroom.objects.create(number="TEST", floor="1", capacity=1)

    def fill(self, revision):
        room = RoomUse.objects.create(revision=revision, classroom=self.room, start=self.exam.start)
        block = Block.objects.create(revision=revision, room_use=room, number=1)
        Placement.objects.create(revision=revision, exam=self.exam, enrollment=self.enrollment,
                                 status="allocated", block=block)

    def test_capacity_edit_preserves_history_and_revalidates_draft(self):
        self.client.force_login(self.admin)
        url = f"/classrooms/{self.room.pk}/edit/"
        def set_capacity(value):
            response = self.client.post(url, dict(number=self.room.number, floor=self.room.floor,
                                                   capacity=str(value), available="True"))
            self.assertRedirects(response, "/classrooms/")

        first = record_revision(self.admin, self.day, 0, "generate", self.fill)
        publication = publish(self.admin, first)
        snapshot = publication.snapshot
        # Simulate a pre-correction revision with existing audit metadata.
        first.details = {"original_action": "retained"}
        first.save(update_fields=["details"])
        set_capacity(3)
        extra = Enrollment.objects.create(student=Student.objects.create(name="Synthetic Second"),
            academic_year=self.year, class_group=self.group, roll="002")

        def two_seats(revision):
            self.fill(revision)
            Placement.objects.create(revision=revision, exam=self.exam, enrollment=extra,
                                     status="allocated", block=revision.blocks.get())

        draft = record_revision(self.admin, self.day, 1, "reset", two_seats)
        self.assertEqual(draft.details["room_capacities"], {str(self.room.pk): 3})
        set_capacity(1)
        with self.assertRaisesMessage(ValidationError, "exceeds physical capacity"):
            publish(self.admin, draft)
        self.assertFalse(Publication.objects.filter(revision=draft).exists())
        set_capacity(2)
        second = publish(self.admin, draft)
        self.assertEqual([p["capacity"] for p in second.snapshot["placements"]], [2, 2])
        first.refresh_from_db()
        draft.refresh_from_db()
        publication.refresh_from_db()
        self.assertEqual(publication.snapshot, snapshot)
        self.assertEqual(first.details, {"original_action": "retained", "room_capacities": {str(self.room.pk): 1}})
        self.assertEqual(draft.details["room_capacities"], {str(self.room.pk): 3})

    def test_role_boundaries(self):
        self.assertTrue(self.admin.check_password("Synthetic-passphrase-42"))
        self.assertTrue(self.creator.can_manage(Role.ADMIN))
        self.assertTrue(self.admin.can_manage(Role.TEACHER))
        self.assertFalse(self.admin.can_manage(Role.CREATOR))
        self.assertFalse(self.creator.has_perm("students.view_student"))
        self.assertFalse(self.teacher.has_perm("seating.change_block"))
        with self.assertRaises(PermissionDenied):
            manage_account(self.teacher, Role.TEACHER, username="other", action="remove")
        with self.assertRaises(PermissionDenied):
            record_revision(self.creator, self.day, 0, "generate", self.fill)

    def test_year_archive_survives_promotion_edits_and_republication(self):
        from apps.students.models import StudentHistory

        first = publish(self.admin, record_revision(self.admin, self.day, 0, "generate", self.fill))
        original = first.snapshot
        new_year = AcademicYear.objects.create(label="next year")
        Enrollment.objects.create(student=self.enrollment.student, academic_year=new_year,
                                  class_group=self.group, roll="022")
        Student.objects.filter(pk=self.enrollment.student_id).update(name="Updated synthetic name")
        Enrollment.objects.filter(pk=self.enrollment.pk).update(roll="002")
        self.exam.end = time(12)
        self.exam.save()
        self.room.capacity = 5
        self.room.save()
        second = publish(self.admin, record_revision(self.admin, self.day, 1, "reset", self.fill))
        archive = Publication.objects
        self.assertEqual(archive.reprint(self.admin, self.year.pk, self.day.date, first.pk), original)
        row = original["placements"][0]
        self.assertEqual((row["student_name"], row["roll"], row["capacity"], row["end"]),
                         ("Synthetic Student", "001", 1, "11:00:00"))
        self.assertFalse(archive.archive(self.admin, new_year.pk, self.day.date).exists())
        self.assertEqual(list(archive.visible(self.teacher, self.day.date)), [second])
        self.assertFalse(archive.filter(pk=first.pk).visible(self.teacher, self.day.date).exists())
        history = StudentHistory.for_year(self.admin, self.year.pk)
        self.assertEqual((history.first().name, history.first().roll), ("Synthetic Student", "001"))
        self.assertEqual(history.last().roll, "002")
        for actor in (self.creator, self.teacher):
            with self.assertRaises(PermissionDenied):
                archive.reprint(actor, self.year.pk, self.day.date, first.pk)
            with self.assertRaises(PermissionDenied):
                StudentHistory.for_year(actor, self.year.pk)
        with self.assertRaises(DatabaseError), transaction.atomic():
            history.update(roll="changed")
        with self.assertRaises(DatabaseError), transaction.atomic():
            history.delete()

    def test_roll_uniqueness(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Enrollment.objects.create(academic_year=self.year, class_group=self.group, roll="001",
                                      student=Student.objects.create(name="Another"))
        other = ClassGroup.objects.create(code="other", level="SY", department=self.group.department,
                                          stream=self.group.stream)
        entry = Enrollment.objects.create(academic_year=self.year, class_group=other, roll="001",
                                          student=Student.objects.create(name="Another"))
        self.assertEqual(Enrollment.objects.get(pk=entry.pk).roll, "001")

    def test_import_review_and_provenance(self):
        batch = ImportBatch.objects.create(kind="timetable", academic_year=self.year, uploaded_by=self.admin)
        file = ImportFile.objects.create(batch=batch, original_name="sample.pdf", storage_key="synthetic/sample",
                                         sha256="0" * 64, format="hybrid")
        row = ImportRow.objects.create(file=file, page=1, extracted={"subject": "X"}, errors=["time unclear"])
        self.exam.source = row
        with self.assertRaises(ValidationError):
            self.exam.full_clean()
        row.status, row.reviewed_by, row.reviewed_at = "verified", self.admin, timezone.now()
        with self.assertRaises(ValidationError):
            row.full_clean()
        row.errors = []
        row.full_clean()
        row.save()
        batch.status, batch.confirmed_at, batch.confirmed_by = "confirmed", timezone.now(), self.admin
        batch.full_clean()
        batch.save()
        self.exam.full_clean()
        self.enrollment.source = row
        with self.assertRaises(ValidationError):
            self.enrollment.full_clean()

    def test_exclusions_are_exam_specific(self):
        other = Exam.objects.create(academic_year=self.year, date=self.day.date, start=time(13), end=time(14),
                                    class_group=self.group, subject=self.subject)
        Exclusion.objects.create(exam=self.exam, enrollment=self.enrollment, actor=self.admin)
        self.assertFalse(self.exam.appearing().exists())
        self.assertTrue(other.appearing().filter(pk=self.enrollment.pk).exists())
        with self.assertRaises(ValidationError):
            record_revision(self.admin, self.day, 0, "generate", self.fill)
        self.assertFalse(self.day.revisions.exists())

    def test_unallocated_blocks_publication(self):
        def no_seat(revision):
            Placement.objects.create(revision=revision, exam=self.exam, enrollment=self.enrollment,
                                     status="unallocated", note="No available seat")
        rev = record_revision(self.admin, self.day, 0, "generate", no_seat)
        with self.assertRaises(ValidationError):
            publish(self.admin, rev)

    def test_room_106_and_capacity(self):
        for number, capacity in [("106", 1), ("TEST", 0)]:
            self.room.number, self.room.capacity = number, capacity
            self.room.save()
            with self.assertRaises(ValidationError):
                record_revision(self.admin, self.day, 0, "generate", self.fill)
        self.assertFalse(self.day.revisions.exists())

    def test_room_release_and_continuous_numbers(self):
        other = Exam.objects.create(academic_year=self.year, date=self.day.date, start=time(10), end=time(12),
                                    class_group=self.group, subject=self.subject)
        def two_sessions(revision):
            self.fill(revision)
            room = RoomUse.objects.create(revision=revision, classroom=self.room, start=other.start)
            block = Block.objects.create(revision=revision, room_use=room, number=2)
            Placement.objects.create(revision=revision, exam=other, enrollment=self.enrollment,
                                     status="allocated", block=block)
        with self.assertRaises(ValidationError):
            record_revision(self.admin, self.day, 0, "generate", two_sessions)
        other.start = time(11)
        other.save()
        revision = record_revision(self.admin, self.day, 0, "generate", two_sessions)
        revision.blocks.filter(number=2).update(number=3)
        with self.assertRaises(ValidationError):
            validate_revision(revision)

    def test_publication_history_and_database_immutability(self):
        rev = record_revision(self.admin, self.day, 0, "generate", self.fill)
        first = publish(self.admin, rev)
        next_rev = record_revision(self.admin, self.day, 1, "reset", self.fill)
        self.assertEqual(list(Publication.objects.visible(self.teacher, self.day.date)), [first])
        latest = publish(self.admin, next_rev)
        self.assertEqual(list(Publication.objects.visible(self.teacher, self.day.date)), [latest])
        self.assertEqual(Publication.objects.visible(self.admin, self.day.date).count(), 2)
        self.assertFalse(self.teacher.has_perm("publication.view_publication", first))
        self.assertTrue(self.teacher.has_perm("publication.view_publication", latest))
        with self.assertRaises(PermissionDenied):
            Publication.objects.visible(self.creator, self.day.date)
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("DELETE FROM publication_publication WHERE id = %s", [first.pk])
        with self.assertRaises(ValidationError):
            record_revision(self.admin, self.day, 1, "undo", self.fill)

    def test_approved_capacity_examples_and_absolute_block_limit(self):
        enrollments = [self.enrollment]
        for roll in range(2, 67):
            enrollments.append(Enrollment.objects.create(student=Student.objects.create(name=f"Sample {roll}"),
                academic_year=self.year, class_group=self.group, roll=str(roll)))
        spare = Classroom.objects.create(number="SPARE", floor="1", capacity=6)
        for total, capacity, second, remainder in (
            (60, 66, 30, 0), (63, 66, 33, 0), (65, 66, 35, 0), (66, 66, 30, 6),
            (66, 64, 30, 6), (66, 62, 30, 6), (66, 60, 30, 6),
        ):
            with self.subTest(total=total, capacity=capacity), transaction.atomic():
                self.room.capacity = capacity
                self.room.save()
                for enrollment in enrollments[total:]:
                    Exclusion.objects.create(exam=self.exam, enrollment=enrollment, actor=self.admin)
                def write_example(revision):
                    use = RoomUse.objects.create(revision=revision, classroom=self.room, start=self.exam.start)
                    offset = 0
                    for number, count in enumerate([30, second, remainder], start=1):
                        if not count:
                            continue
                        if number == 3:
                            use = RoomUse.objects.create(revision=revision, classroom=spare, start=self.exam.start)
                        block = Block.objects.create(revision=revision, room_use=use, number=number)
                        Placement.objects.bulk_create([Placement(revision=revision, exam=self.exam, enrollment=e,
                            block=block, status="allocated") for e in enrollments[offset:offset + count]])
                        offset += count
                revision = record_revision(self.admin, self.day, 0, "generate", write_example)
                validate_revision(revision, final=True)
                if second == 35:
                    seat = revision.placements.filter(block__number=1).first()
                    seat.block = revision.blocks.get(number=2)
                    seat.save()
                    with self.assertRaises(ValidationError):
                        validate_revision(revision)
                transaction.set_rollback(True)

    def test_mixed_papers_release_at_last_end(self):
        other_class = ClassGroup.objects.create(code="second", level="SY", department=self.group.department,
                                                stream=self.group.stream)
        self.subject.classes.add(other_class)
        student = Enrollment.objects.create(student=Student.objects.create(name="Second synthetic student"),
            class_group=other_class, academic_year=self.year, roll="001")
        long_exam = Exam.objects.create(academic_year=self.year, date=self.day.date, start=time(9), end=time(12),
                                        class_group=other_class, subject=self.subject)
        next_exam = Exam.objects.create(academic_year=self.year, date=self.day.date, start=time(11), end=time(13),
                                        class_group=self.group, subject=self.subject)
        self.room.capacity = 2
        self.room.save()
        def fill_room(revision):
            self.fill(revision)
            Placement.objects.create(revision=revision, enrollment=student, exam=long_exam,
                                     block=revision.blocks.get(number=1), status="allocated")
            room = RoomUse.objects.create(revision=revision, classroom=self.room, start=next_exam.start)
            block = Block.objects.create(revision=revision, room_use=room, number=2)
            Placement.objects.create(revision=revision, enrollment=self.enrollment, exam=next_exam,
                                     block=block, status="allocated")
        with self.assertRaisesMessage(ValidationError, "last examination ends"):
            record_revision(self.admin, self.day, 0, "generate", fill_room)
        next_exam.start = time(12)
        next_exam.save()
        validate_revision(record_revision(self.admin, self.day, 0, "generate", fill_room), final=True)

    def test_discard_confirm_and_explicit_republication(self):
        first=record_revision(self.admin,self.day,0,"generate",self.fill)
        published=publish(self.admin,first)
        draft=record_revision(self.admin,self.day,1,"reset",self.fill)
        url=f"/exams/generate/discard/?date={self.day.date}"
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.post(url,{"revision":draft.pk,"confirm":"delete"}).status_code,403)
        self.client.force_login(self.creator)
        self.assertEqual(self.client.post(url,{"revision":draft.pk,"confirm":"delete"}).status_code,403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code,405)
        self.assertEqual(self.client.post(url,{"revision":draft.pk}).status_code,404)
        self.assertEqual(self.client.post(url,{"revision":first.pk,"confirm":"delete"}).status_code,409)
        self.assertEqual(self.client.post(url,{"revision":draft.pk,"confirm":"delete"}).status_code,302)
        self.assertFalse(Publication.objects.visible(self.teacher,self.day.date).exists())
        self.client.force_login(self.teacher)
        self.assertFalse(list(self.client.get("/final/").context["dates"]))
        self.assertEqual(Publication.objects.archive(self.admin,self.year.pk,self.day.date).get(),published)
        with self.assertRaises(ValidationError):
            publish(self.admin,draft)
        fresh=record_revision(self.admin,self.day,3,"generate",self.fill)
        self.assertIsNone(fresh.based_on_id)
        self.assertFalse(Publication.objects.visible(self.teacher,self.day.date).exists())
        active=publish(self.admin,fresh)
        self.assertEqual(list(Publication.objects.visible(self.teacher,self.day.date)),[active])
        self.assertEqual(Enrollment.objects.count(),1)
        self.assertEqual(Classroom.objects.count(),1)
        self.assertEqual(Exam.objects.count(),1)

    def test_discard_unpublished_and_require_data_for_regeneration(self):
        draft=record_revision(self.admin,self.day,0,"generate",self.fill)
        self.client.force_login(self.admin)
        response=self.client.post(f"/exams/generate/discard/?date={self.day.date}",
                                  {"revision":draft.pk,"confirm":"delete"})
        self.assertEqual(response.status_code,302)
        self.assertFalse(Publication.objects.exists())
        self.assertFalse(self.day.revisions.latest("number").placements.exists())
        from datetime import timedelta
        empty=Arrangement.objects.create(date=self.day.date+timedelta(days=1),academic_year=self.year)
        with self.assertRaisesMessage(ValidationError,"No examinations are scheduled"):
            record_revision(self.admin,empty,0,"generate",lambda revision: None)
        self.assertFalse(empty.revisions.exists())
