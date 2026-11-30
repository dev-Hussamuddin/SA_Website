from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from pypdf import PdfReader, PdfWriter

from apps.accounts.models import Account, Role
from apps.pdf_imports.models import ImportBatch, ImportFile, ImportRow
from apps.students.models import AcademicYear, ClassGroup, Department, Enrollment, Stream, StudentHistory
from apps.students.scanning import parse_page, scan_pdf


FIXTURE = Path(__file__).parent / "fixtures" / "synthetic-students.pdf"


def sample_upload(pages=(0,)):
    writer = PdfWriter()
    source = PdfReader(FIXTURE)
    for i in pages:
        writer.add_page(source.pages[i])
    stream = BytesIO()
    writer.write(stream)
    return SimpleUploadedFile("sample.pdf", stream.getvalue(), content_type="application/pdf")


class StudentManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Account.objects.create_user("sample-student-admin", "Synthetic-credentials-45", role=Role.ADMIN)
        cls.year = AcademicYear.objects.create(label="2026–2027")
        cls.department = Department.objects.create(name="Arts")
        cls.stream = Stream.objects.create(name="Arts")
        cls.group = ClassGroup.objects.create(code="FYBA", level="FY", department=cls.department, stream=cls.stream)

    def setUp(self):
        self.client.force_login(self.admin)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=directory.name))

    def data(self, roll="001", group=None):
        group = group or self.group
        return dict(academic_year=self.year.pk, level=group.level, class_group=group.pk,
                    name="Synthetic student", roll=roll)

    def test_manual_roster_and_withdrawal(self):
        self.assertEqual(self.client.post("/students/add/", self.data()).status_code, 302)
        item = Enrollment.objects.get()
        self.assertEqual(item.roll, "001")
        self.client.post("/students/add/", self.data())
        self.assertEqual(Enrollment.objects.count(), 1)
        alternate = ClassGroup.objects.create(code="SYBA", level="SY", department=self.department, stream=self.stream)
        self.client.post("/students/add/", self.data(group=alternate))
        self.assertEqual(Enrollment.objects.count(), 2)
        self.assertEqual(len(self.client.get("/students/", {"q":"001","year":self.year.pk,
            "department":self.department.pk,"group":alternate.pk}).context["page"]), 1)
        self.client.post(f"/students/{item.pk}/edit/", self.data("009"))
        self.assertContains(self.client.get("/students/?q=009"), "009")
        self.assertNotContains(self.client.get("/students/?q=missing"), "Synthetic student")
        self.client.post(f"/students/{item.pk}/remove/")
        self.assertFalse(Enrollment.active().filter(pk=item.pk).exists())
        self.assertTrue(StudentHistory.objects.filter(enrollment_key=item.pk, event="withdrawn", roll="009").exists())
        self.assertEqual(self.client.get(f"/students/{item.pk}/edit/").status_code, 404)

    def test_academic_setup(self):
        for kind, key in (("years","label"),("departments","name"),("streams","name")):
            self.assertEqual(self.client.post(f"/students/academic/{kind}/", {key:"Sample"}).status_code, 302)
        self.client.post("/students/academic/classes/", dict(code="TYBA", level="TY", department=self.department.pk,
                                                           stream=self.stream.pk))
        self.assertTrue(ClassGroup.objects.filter(level="TY", code="TYBA").exists())
        url = f"/students/academic/departments/{self.department.pk}/"
        self.assertContains(self.client.post(url, {"action":"remove"}), "in use")
        self.client.post(url, {"action":"save", "name":"Arts revised"})
        self.assertTrue(Department.objects.filter(name="Arts revised").exists())

    def test_all_routes_require_admin(self):
        for role in (Role.CREATOR, Role.TEACHER):
            actor = Account.objects.create_user("sample-"+role, "Synthetic-credentials-49", role=role)
            self.client.force_login(actor)
            for path in ("","add/","1/edit/","1/remove/","academic/","academic/classes/","upload/","1/summary/"):
                self.assertEqual(self.client.get("/students/"+path).status_code, 403)
                self.assertEqual(self.client.post("/students/"+path).status_code, 403)

    def test_multiple_files_save_once_and_report_duplicates(self):
        response=self.client.post("/students/upload/", {"academic_year":self.year.pk, "files":[sample_upload(),sample_upload()]})
        batch=ImportBatch.objects.get()
        self.assertRedirects(response,f"/students/{batch.pk}/summary/")
        self.assertEqual(ImportFile.objects.count(),2)
        self.assertEqual(Enrollment.objects.get().roll,"001")
        self.assertEqual(ImportRow.objects.filter(errors=["Duplicate"]).count(),1)
        self.assertEqual(self.client.get(f"/students/review/{batch.pk}/").status_code,404)

    def test_invalid_upload(self):
        bad=SimpleUploadedFile("fake.pdf",b"Not a PDF")
        self.assertContains(self.client.post("/students/upload/",{"academic_year":self.year.pk,"files":[bad]}),
                            "PDF documents only")
        self.assertFalse(ImportBatch.objects.exists())

    def test_scan_page_with_injected_recognition(self):
        with patch("apps.students.scanning.ocr_text", return_value="FYBA\n002  Sample Beta"):
            mode, rows = scan_pdf(FIXTURE, ["FYBA"])
        self.assertEqual(mode,"hybrid")
        self.assertEqual([(page,r["roll"],r["class_code"]) for page,r in rows], [(1,"001","FYBA"),(2,"002","FYBA")])

    def test_header_order_and_unknown_line_preserved(self):
        rows, _ = parse_page("Student name  Class  Roll no.  Subjects\nSample Name  FYBA  01A  ECO\nunclear row",
                             {"fyba":"FYBA"}, "")
        self.assertEqual(rows[0]["roll"],"01A")
        self.assertEqual(rows[0]["subjects"],"ECO")
        self.assertEqual(rows[1]["raw"],"unclear row")

    def test_corrected_roster_retry_preserves_existing_enrollment(self):
        known=dict(class_code="FYBA",roll="001",name="Synthetic Alpha")
        missing=dict(class_code="FYBA",roll="009",name="")
        def upload(url,rows):
            with patch("apps.students.imports.scan_pdf",return_value=("text",[(1,r) for r in rows])):
                return self.client.post(url,{"academic_year":self.year.pk,"files":[sample_upload()]},follow=True)
        self.assertContains(upload("/students/upload/",[known,missing]),"Incomplete import")
        original=Enrollment.objects.get().pk
        first=ImportBatch.objects.get()
        failed=ImportRow.objects.get(status="rejected")
        repaired=upload(f"/students/upload/?retry={first.pk}",[known,dict(missing,name="Synthetic Beta")])
        self.assertContains(repaired,"Import complete")
        self.assertEqual(Enrollment.objects.get(roll="001").pk,original)
        self.assertEqual(Enrollment.objects.get(roll="009").source.corrected,{"resolves_row":failed.pk})
        self.assertEqual(Enrollment.objects.count(),2)

    def test_multi_class_year_detection_and_partial_upload(self):
        from tests.test_timetable import synthetic_pdf
        ClassGroup.objects.create(code="SYCS",level="SY",department=self.department,stream=self.stream)
        files=[synthetic_pdf(["2026-2027","FYBA","001  Sample Alpha"]),
               SimpleUploadedFile("invalid.pdf",b"Not PDF"),
               synthetic_pdf(["2026-2027","SYCS","001  Sample Beta"])]
        response=self.client.post("/students/upload/",{"files":files},follow=True)
        self.assertContains(response,"invalid.pdf")
        self.assertContains(response,"Incomplete import")
        self.assertEqual(set(Enrollment.objects.values_list("class_group__code","roll","academic_year_id")),
                         {("FYBA","001",self.year.pk),("SYCS","001",self.year.pk)})
