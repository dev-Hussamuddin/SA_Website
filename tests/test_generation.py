from datetime import date, time
from django.core import signing
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from apps.accounts.models import Account, Role
from apps.classrooms.models import Classroom
from apps.examinations.models import Exam, Exclusion
from apps.pdf_imports.models import ImportBatch, ImportFile, ImportRow
from apps.publication.models import Publication, publish
from apps.seating.generation import generate_day, prepare
from apps.seating.models import ArrangementYear, Revision
from apps.students.models import AcademicYear, ClassGroup, Department, Enrollment, Stream, Student, Subject


class GenerationTests(TestCase):
    day = date(2026, 10, 28)

    def setUp(self):
        self.admin = Account.objects.create_user("generate-admin", "Only-test-443", role=Role.ADMIN)
        self.client.force_login(self.admin)
        self.year = AcademicYear.objects.create(label="Synthetic I")
        self.group = ClassGroup.objects.create(code="TYBA", level="TY", department=Department.objects.create(name="Arts"),
                                               stream=Stream.objects.create(name="Arts"))
        self.room = Classroom.objects.create(number="3A", floor="Third", capacity=66)
        self.url = "/exams/generate/exclusions/?date=2026-10-28"

    def schedule(self, size, *, year=None, start=9, end=10, group=None):
        year = year or self.year
        group = group or self.group
        subject = Subject.objects.create(name=f"Paper {start} {year.pk} {group.pk}", code=f"{start}-{year.pk}-{group.pk}")
        subject.classes.add(group)
        batch = ImportBatch.objects.create(kind="timetable", academic_year=year, uploaded_by=self.admin,
                                          status="confirmed", confirmed_at=timezone.now(), confirmed_by=self.admin)
        file = ImportFile.objects.create(batch=batch, original_name="synthetic.pdf", storage_key="synthetic.pdf")
        row = ImportRow.objects.create(file=file, status="verified", page=1, extracted={"semester":"5"})
        exam = Exam.objects.create(date=self.day,start=time(start),end=time(end),academic_year=year,
                                   subject=subject,class_group=group,source=row)
        for i in range(size):
            Enrollment.objects.create(student=Student.objects.create(name=f"Member {i}"),academic_year=year,
                                      class_group=group,roll=f"{i:03}")
        return exam

    def token(self):
        return signing.dumps([self.admin.pk, prepare(self.admin, self.day)["digest"]], salt="sa-generate-day")

    def test_first_pass_then_last_resort(self):
        self.schedule(66)
        extra=Classroom.objects.create(number="4B",floor="Fourth",capacity=3)
        rev=generate_day(self.admin,self.day,self.token())
        self.assertEqual([b.placements.count() for b in rev.blocks.order_by("number")],[30,30,3,3])
        self.assertEqual(list(rev.blocks.order_by("number").values_list("room_use__classroom_id",flat=True)),
                         [self.room.pk,self.room.pk,extra.pk,self.room.pk])
        self.assertFalse(Publication.objects.exists())

    def test_exclusions_preview_confirmation_and_stale_input(self):
        exam=self.schedule(35)
        preview=self.client.post(self.url,{"generation":"preview"})
        token=preview.context["generation_token"]
        excluded=Enrollment.objects.first()
        Exclusion.objects.create(exam=exam,enrollment=excluded,actor=self.admin)
        response=self.client.post(self.url,{"generation":"confirm","final":"yes","generation_token":token})
        self.assertContains(response,"preview changed")
        self.assertFalse(Revision.objects.exists())
        token=self.client.post(self.url,{"generation":"preview"}).context["generation_token"]
        self.assertEqual(self.client.post(self.url,{"generation":"confirm","final":"yes","generation_token":token}).status_code,302)
        rev=Revision.objects.get()
        self.assertEqual(rev.blocks.get().placements.count(),34)
        self.assertIsNone(rev.placements.get(enrollment=excluded).block_id)
        with self.assertRaises(ValidationError):
            generate_day(self.admin,self.day,token)

    def test_mixed_year_archive_and_frozen_versions(self):
        self.schedule(1)
        year2=AcademicYear.objects.create(label="Synthetic II")
        self.schedule(1,year=year2)
        rev=generate_day(self.admin,self.day,self.token())
        self.assertEqual(ArrangementYear.objects.count(),2)
        self.assertEqual(rev.blocks.get().placements.count(),2)
        pub=publish(self.admin,rev)
        for year in (self.year,year2):
            self.assertEqual(Publication.objects.reprint(self.admin,year.pk,self.day,pub.pk),pub.snapshot)
        self.assertFalse(Publication.objects.archive(self.admin,999,self.day).exists())

    def test_room_reuse_and_overflow(self):
        self.room.capacity=1
        self.room.save()
        self.schedule(1,start=9,end=11)
        other=ClassGroup.objects.create(code="FYBA",level="FY",department=self.group.department,stream=self.group.stream)
        self.schedule(1,start=10,end=11,group=other)
        self.schedule(0,start=11,end=12)
        rev=generate_day(self.admin,self.day,self.token())
        self.assertEqual(list(rev.rooms.order_by("start").values_list("start",flat=True)),[time(9),time(11)])
        self.assertEqual(rev.placements.filter(status="unallocated").count(),1)
        with self.assertRaises(ValidationError):
            publish(self.admin,rev)

    def test_missing_data_and_permissions(self):
        self.schedule(0)
        self.room.available=False
        self.room.save()
        Classroom.objects.create(number="106",floor="First",capacity=50)
        response=self.client.post(self.url,{"generation":"preview"})
        self.assertContains(response,"Student data for TYBA is missing")
        self.assertContains(response,"No available classroom")
        for role in (Role.CREATOR,Role.TEACHER):
            self.client.force_login(Account.objects.create_user(role,"Only-test-443",role=role))
            self.assertEqual(self.client.post(self.url,{"generation":"confirm"}).status_code,403)

    def test_later_year_on_same_day_requires_fresh_draft(self):
        self.schedule(1)
        revision=generate_day(self.admin,self.day,self.token())
        self.schedule(1,year=AcademicYear.objects.create(label="Additional year"))
        with self.assertRaisesMessage(ValidationError,"academic years scheduled"):
            publish(self.admin,revision)

    def test_existing_day_backfill_preserves_publications(self):
        from importlib import import_module
        from types import SimpleNamespace
        from django.apps import apps
        from django.db import connection
        from apps.seating.models import Arrangement
        day=Arrangement.objects.create(date=self.day,academic_year=self.year)
        rev=Revision.objects.create(arrangement=day,number=1,actor=self.admin,action="generate")
        snapshot={"academic_year_id":self.year.pk,"placements":[]}
        pub=Publication.objects.create(date=self.day,revision=rev,publisher=self.admin,snapshot=snapshot)
        migration=import_module("apps.seating.migrations.0002_arrangement_year_memberships")
        migration.backfill(apps,SimpleNamespace(connection=connection))
        self.assertEqual(day.year_memberships.get().academic_year_id,self.year.pk)
        self.assertEqual(Publication.objects.reprint(self.admin,self.year.pk,self.day,pub.pk),snapshot)

    def test_three_block_ceiling_and_identified_overflow(self):
        self.room.capacity = 200
        self.room.save()
        self.schedule(96)
        rev = generate_day(self.admin, self.day, self.token())
        blocks = rev.blocks.order_by("number")
        self.assertEqual([block.placements.count() for block in blocks], [30, 30, 30])
        overflow = rev.placements.filter(status="unallocated")
        self.assertEqual(overflow.count(), 6)
        self.assertFalse(overflow.exclude(block=None).exists())
        response = self.client.get("/exams/generate/", {"date": self.day})
        self.assertContains(response, "Unallocated students (6)")
        for placement in overflow:
            self.assertContains(response, placement.enrollment.roll)
        from apps.seating.models import Block
        from apps.seating.services import validate_revision
        Block.objects.create(revision=rev, room_use=rev.rooms.get(), number=4)
        with self.assertRaisesMessage(ValidationError, "three blocks"):
            validate_revision(rev)

    def test_capacity_fit_and_eligibility(self):
        self.schedule(35)
        Classroom.objects.create(number="01", floor="First", capacity=10)
        room = Classroom.objects.create(number="Fit", floor="First", capacity=35)
        Classroom.objects.create(number="106", floor="First", capacity=35)
        Classroom.objects.create(number="Closed", floor="First", capacity=35, available=False)
        rev = generate_day(self.admin, self.day, self.token())
        self.assertEqual(rev.rooms.get().classroom, room)
        self.assertEqual(rev.blocks.get().placements.count(), 35)

    def test_third_class_never_enters_even_if_room_has_space(self):
        for index in range(3):
            group=ClassGroup.objects.create(code=f"TEST{index}", level="FY",
                department=self.group.department, stream=self.group.stream)
            self.schedule(1, group=group)
        rev = generate_day(self.admin, self.day, self.token())
        self.assertEqual(rev.placements.filter(status="allocated").count(), 2)
        self.assertEqual(rev.placements.filter(status="unallocated").count(), 1)

    def test_previous_room_shuffling_and_same_floor(self):
        from datetime import timedelta
        from apps.seating.models import Arrangement, Block, Placement, RoomUse
        exam = self.schedule(66)
        self.room.capacity = 60
        self.room.save()
        alternate = Classroom.objects.create(number="B", floor="First", capacity=60)
        same_floor = Classroom.objects.create(number="Z", floor="First", capacity=60)
        day = Arrangement.objects.create(date=self.day-timedelta(days=1), academic_year=self.year)
        rev = Revision.objects.create(arrangement=day, number=1, actor=self.admin, action="generate")
        use = RoomUse.objects.create(revision=rev, classroom=self.room, start=exam.start)
        block = Block.objects.create(revision=rev, room_use=use, number=1)
        old_exam = Exam.objects.create(date=day.date, start=exam.start, end=exam.end,
            academic_year=self.year, class_group=self.group, subject=exam.subject)
        Placement.objects.create(revision=rev, block=block, status="allocated",
                                 enrollment=Enrollment.objects.first(), exam=old_exam)
        current = generate_day(self.admin, self.day, self.token())
        self.assertEqual(list(current.blocks.order_by("number").values_list("room_use__classroom_id",flat=True)),
                         [alternate.pk, alternate.pk, same_floor.pk])
