from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import TestCase, override_settings

from apps.accounts.models import Account, Role
from apps.examinations.imports import upload_timetable
from apps.examinations.models import Exam
from apps.pdf_imports.automatic import summary
from apps.pdf_imports.classes import registered_code
from apps.pdf_imports.models import ImportRow
from apps.publication.headings import parse_heading, source_heading
from apps.publication.report import roll_groups
from apps.students.imports import start_import
from apps.students.models import AcademicYear, ClassGroup, Department, Enrollment, Stream
from tests.test_timetable import synthetic_pdf


class FutureUploadTests(TestCase):
    def test_new_programs_and_years(self):
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(TemporaryDirectory())))
        admin = Account.objects.create_user("future-admin", "Synthetic-Campus-473!", role=Role.ADMIN)
        for year, code, printed, dept, sem, mode, paper, day in [
            ("2033-2034","TY-ARCH","T.Y. Arch","Design","VI","Portfolio","Urban Morphology","12/03/2034"),
            ("2034-2035","ENV2","Env-2","Ecology","9","Field assessment","River Processes","17/02/2035"),
        ]:
            academic = AcademicYear.objects.create(label=year)
            group = ClassGroup.objects.create(code=code, department=Department.objects.create(name=dept),
                stream=Stream.objects.create(name=dept+" studies"), level="TY" if code.startswith("TY") else "SY")
            roster = synthetic_pdf([f"Class: {printed}", "Roll No | Student Name", "Z-010 | Synthetic Alpha",
                                    "Z-002 | Synthetic Beta", "Z-003 | Synthetic Gamma"])
            self.assertEqual(summary(start_import(admin, academic, [roster]))["saved"], 3)
            schedule = synthetic_pdf([f"Examination name: {dept} Assessment",f"Examination type: {mode}",
                f"Semester: {sem}",f"Date | Time | {printed}",f"{day} | 13:10 - 14:50 | {paper}"])
            batch = upload_timetable(admin, academic, [schedule])
            self.assertEqual(summary(batch)["saved"],1)
            exam = Exam.objects.get(academic_year=academic)
            self.assertEqual((exam.class_group,exam.subject.name,exam.start.hour),(group,paper,13))
            roster, reason = exam.candidate_roster()
            self.assertEqual(reason,"")
            self.assertEqual(list(roll_groups(roster.values_list("roll",flat=True))),[("Z-002–Z-003, Z-010",3)])
            self.assertEqual(source_heading(ImportRow.objects.filter(file__batch=batch)),
                             {"name":dept+" Assessment","semester":sem,"kind":mode})
            schedule.seek(0)
            self.assertEqual(summary(upload_timetable(admin, academic,[schedule]))["duplicates"],1)
        self.assertEqual(Enrollment.active().count(),6)

    def test_ambiguity_and_missing_metadata(self):
        self.assertEqual(registered_code("a.b", ["A-B","AB"]),"")
        self.assertIsNone(parse_heading("Examination name: Studio\nExamination type: Jury"))
        self.assertIsNone(parse_heading("Exam name: A\nExam name: B\nExam type: Oral\nSemester: IX"))
        self.assertEqual(parse_heading("T.Y. Semester 10 (CBCS) External Examination"),
                         ("TY (CBCS) Examination","10","External"))
