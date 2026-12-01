from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Account, Role
from apps.examinations.models import Exam
from apps.pdf_imports.models import ImportFile
from apps.students.models import AcademicYear, ClassGroup, Department, Enrollment, Stream, Student
from tests.test_students import sample_upload
from tests.test_timetable import FIRST, HEADER, synthetic_pdf


class PdfDeletionTests(TestCase):
    def setUp(self):
        self.admin = Account.objects.create_user("deletion-admin", "Synthetic-account-450", role=Role.ADMIN)
        self.client.force_login(self.admin)
        self.year = AcademicYear.objects.create(label="2026-2027")
        self.group = ClassGroup.objects.create(code="FYBA", level="FY",
            department=Department.objects.create(name="Arts"), stream=Stream.objects.create(name="Arts"))
        self.directory = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=self.directory))

    def upload(self, timetable=False):
        field, pdf = ("pdf", synthetic_pdf([HEADER, FIRST])) if timetable else ("files", sample_upload())
        response = self.client.post(reverse(("exams" if timetable else "students") + ":upload"),
            {"academic_year": self.year.pk, field: pdf})
        self.assertEqual(response.status_code, 302)
        return ImportFile.objects.latest("pk")

    def delete(self, file):
        route = reverse(("students" if file.batch.kind == "students" else "exams") + ":delete-pdf", args=[file.pk])
        self.assertContains(self.client.get(route), "Cancel")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(route, {"confirm": "delete"})
        return response

    def exercise(self, model, timetable):
        first = self.upload(timetable)
        count = model.active().count()
        self.assertGreater(count, 0)
        second = self.upload(timetable)
        self.assertEqual(self.delete(first).status_code, 302)
        self.assertFalse((Path(self.directory) / first.storage_key).exists())
        self.assertEqual(model.active().count(), count)
        self.assertEqual(self.delete(second).status_code, 302)
        self.assertEqual(model.active().count(), 0)
        self.assertEqual(model.objects.count(), count)
        self.upload(timetable)
        self.assertEqual(model.active().count(), count)
        self.assertEqual(model.objects.count(), count)

    def test_shared_students_and_replacement(self):
        self.exercise(Enrollment, False)

    def test_shared_exams_and_replacement(self):
        self.exercise(Exam, True)

    def test_manual_and_other_type_survive(self):
        student = self.upload()
        self.upload(True)
        manual = Enrollment.objects.create(student=Student.objects.create(name="Manual student"),
            roll="M1", academic_year=self.year, class_group=self.group)
        self.delete(student)
        self.assertEqual(list(Enrollment.active()), [manual])
        self.assertEqual(Exam.active().count(), 1)

    def test_unresolved_source_blocks_and_locked_file_retries(self):
        first = self.upload()
        second = self.upload()
        second.importrow_set.update(supported_enrollment=None)
        self.assertEqual(self.delete(first).status_code, 409)
        with patch("pathlib.Path.unlink", side_effect=PermissionError):
            self.assertEqual(self.delete(second).status_code, 302)
        second.refresh_from_db()
        self.assertTrue(second.cleanup_pending)
        self.assertEqual(self.delete(second).status_code, 302)
        second.refresh_from_db()
        self.assertFalse(second.cleanup_pending)

    def test_access_confirmation_csrf_and_scope(self):
        f = self.upload()
        url = reverse("students:delete-pdf", args=[f.pk])
        self.assertContains(self.client.get(reverse("students:upload")), url)
        self.assertEqual(self.client.post(url, {}).status_code, 404)
        self.assertEqual(self.client.get(reverse("exams:delete-pdf", args=[f.pk])).status_code, 404)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(url, {"confirm": "delete"}).status_code, 403)
        for role in (Role.TEACHER, Role.CREATOR):
            self.client.force_login(Account.objects.create_user(str(role), "Synthetic-account-450", role=role))
            self.assertEqual(self.client.post(url, {"confirm": "delete"}).status_code, 403)
        f.refresh_from_db()
        self.assertIsNone(f.withdrawn_at)

    def test_snapshot_survives_and_draft_is_revalidated(self):
        from django.core.exceptions import ValidationError
        from apps.publication.models import Publication, publish
        from apps.seating.models import Arrangement, Revision

        file = self.upload(True)
        exam = Exam.active().get()
        day = Arrangement.objects.create(date=exam.date, academic_year=self.year)
        prior = Revision.objects.create(arrangement=day, number=1, actor=self.admin, action="generate")
        snapshot = {"academic_year_id": self.year.pk, "placements": [{"exam": exam.pk, "subject": exam.subject.name}]}
        publication = Publication.objects.create(date=day.date, publisher=self.admin, revision=prior, snapshot=snapshot)
        draft = Revision.objects.create(arrangement=day, number=2, actor=self.admin, action="generate")
        self.assertEqual(self.delete(file).status_code, 302)
        self.assertEqual(Publication.objects.reprint(self.admin, self.year.pk, day.date, publication.pk), snapshot)
        with self.assertRaisesMessage(ValidationError, "No examinations"):
            publish(self.admin, draft)

    def test_backfill_original_and_duplicate_sources(self):
        from importlib import import_module
        from django.apps import apps
        from apps.pdf_imports.models import ImportRow

        for timetable in (False, True):
            self.upload(timetable)
            self.upload(timetable)
        links = list(ImportRow.objects.order_by("pk").values_list("supported_enrollment_id", "supported_exam_id"))
        ImportRow.objects.update(supported_enrollment=None, supported_exam=None)
        migration = import_module("apps.pdf_imports.migrations.0003_pdf_withdrawal")
        migration.link_existing(apps, None)
        self.assertEqual(list(ImportRow.objects.order_by("pk").values_list("supported_enrollment_id", "supported_exam_id")), links)
