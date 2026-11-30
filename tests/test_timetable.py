from datetime import date, time
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from apps.accounts.models import Account, Role
from apps.examinations.models import Exam, Exclusion
from apps.examinations.scanning import TableReader, scan_timetable
from apps.pdf_imports.models import ImportBatch, ImportFile, ImportRow
from apps.students.models import AcademicYear, ClassGroup, Department, Enrollment, Stream, Student, Subject


HEADER = "Date | Class | Subject | Time"
FIRST = "29/10/2026 | FYBA | History | 09:00 - 11:00"
SECOND = " | FYCS | Python | 10:30 - 12:30"
THIRD = "30/10/2026 | FYBA | History | 14:00 - 16:00"


def synthetic_pdf(*pages):
    """Each page is a list of text lines, or None for the synthetic raster timetable."""
    writer = PdfWriter()
    N = NameObject
    font = writer._add_object(DictionaryObject({N("/Type"):N("/Font"), N("/Subtype"):N("/Type1"),
                                                N("/BaseFont"):N("/Helvetica")}))
    for lines in pages:
        page = writer.add_blank_page(850, 250)
        stream = DecodedStreamObject()
        if lines is None:
            image = DecodedStreamObject()
            image.set_data((Path(__file__).parent/"fixtures"/"synthetic-timetable.jpg").read_bytes())
            image.update({N("/Type"):N("/XObject"), N("/Subtype"):N("/Image"), N("/Width"):NumberObject(1700),
                          N("/Height"):NumberObject(500), N("/BitsPerComponent"):NumberObject(8),
                          N("/ColorSpace"):N("/DeviceRGB"), N("/Filter"):N("/DCTDecode")})
            page[N("/Resources")] = DictionaryObject({N("/XObject"):DictionaryObject({N("/Photo"):writer._add_object(image)})})
            stream.set_data(b"q 850 0 0 250 0 0 cm /Photo Do Q")
        else:
            page[N("/Resources")] = DictionaryObject({N("/Font"):DictionaryObject({N("/F1"):font})})
            commands = ["BT /F1 12 Tf 20 230 Td"]
            for line in lines:
                commands.extend([f"({line}) Tj", "0 -20 Td"])
            stream.set_data((" ".join(commands)+" ET").encode("ascii"))
        page[N("/Contents")] = writer._add_object(stream)
    result = BytesIO()
    writer.write(result)
    return SimpleUploadedFile("synthetic.pdf", result.getvalue(), content_type="application/pdf")


class TimetableTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Account.objects.create_user("phase5-admin","Synthetic-timetable-390",role=Role.ADMIN)
        cls.year = AcademicYear.objects.create(label="Synthetic year")
        department = Department.objects.create(name="Sample department")
        stream = Stream.objects.create(name="Sample stream")
        for code, paper in [("FYBA","History"),("FYCS","Python")]:
            group = ClassGroup.objects.create(code=code, department=department, stream=stream, level="FY")
            subject = Subject.objects.create(code=paper[:3], name=paper)
            subject.classes.add(group)
            Enrollment.objects.create(student=Student.objects.create(name=f"Manual {code}"), roll="001",
                                      academic_year=cls.year,class_group=group)

    def setUp(self):
        self.client.force_login(self.admin)
        self.directory = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=self.directory))

    def upload(self, *pages):
        response = self.client.post("/exams/timetable/", {"academic_year":self.year.pk,"pdf":synthetic_pdf(*pages)})
        self.assertEqual(response.status_code,302)
        return ImportBatch.objects.latest("pk")

    def test_multidate_merged_multiple_tables_and_pages(self):
        batch = self.upload([HEADER,FIRST,SECOND,HEADER,THIRD],
                            ["Subject | Start time | Date | Class | End time", "Python | 08:15 | 31/10/2026 | FYCS | 09:45"])
        self.assertEqual(batch.status,"confirmed")
        self.assertEqual(Exam.objects.count(),4)
        result=self.client.get("/exams/generate/",{"date":"2026-10-29"})
        self.assertEqual([(e.class_group.code,e.start,e.appearing_count) for e in result.context["exams"]],
                         [("FYBA",time(9),1),("FYCS",time(10,30),1)])
        self.assertEqual(len(self.client.get("/exams/generate/?date=2026-10-30").context["exams"]),1)
        exams=Exam.objects.filter(date=date(2026,10,31))
        self.assertEqual(exams.get().end,time(9,45))
        self.assertEqual(self.client.get(f"/exams/timetable/{batch.pk}/summary/").status_code,200)

    def test_partial_and_repeat_upload(self):
        batch=self.upload([HEADER,FIRST,FIRST,"invalid | UNKNOWN | Mystery | unclear"])
        url=f"/exams/timetable/{batch.pk}/summary/"
        self.assertContains(self.client.get(url),"Incomplete import")
        self.assertEqual(Exam.objects.count(),1)
        self.assertEqual(ImportRow.objects.filter(errors=["Duplicate"]).count(),1)
        self.upload([HEADER,FIRST])
        self.assertEqual(Exam.objects.count(),1)
        self.assertEqual(self.client.post(f"/exams/timetable/{batch.pk}/review/").status_code,404)

    def test_exclusions_paper_date_and_class_boundaries(self):
        batch=self.upload([HEADER,FIRST,SECOND,THIRD])
        exam=Exam.objects.get(date=date(2026,10,29),class_group__code="FYBA")
        url=f"/exams/generate/exclusions/?date=2026-10-29&group={exam.class_group_id}&paper={exam.pk}"
        version=self.client.get(url).context["version"]
        self.assertEqual(self.client.post(url,{"version":version,"rolls":"001"}).status_code,302)
        self.assertFalse(exam.appearing().exists())
        self.assertEqual(Exam.objects.get(date=date(2026,10,30)).appearing().count(),1)
        self.assertEqual(self.client.post(url.replace("10-29","10-30"),{"version":version,"rolls":""}).status_code,404)
        self.assertEqual(self.client.post(url,{"version":version,"rolls":""}).status_code,200)
        fresh=self.client.get(url).context["version"]
        self.assertContains(self.client.post(url,{"version":fresh,"rolls":"999"}),"Unknown active")
        self.assertEqual(Exclusion.objects.count(),1)
        self.client.post(url,{"version":fresh,"rolls":""})
        self.assertEqual(exam.appearing().count(),1)
        context=self.client.get("/exams/generate/exclusions/?date=2026-10-30").context
        self.assertEqual(list(context["groups"].values_list("code",flat=True)),["FYBA"])
        self.assertIsNone(context["group"])
        self.assertIsNone(context["paper"])

    def test_unknown_unconfirmed_and_access(self):
        batch=self.upload([HEADER,"29/10/2026 | FYBA | Python | 09:00 - 11:00"])
        self.assertTrue(Exam.objects.filter(class_group__code="FYBA",subject__name="Python").exists())
        for role in (Role.CREATOR,Role.TEACHER):
            self.client.force_login(Account.objects.create_user("sample-"+role,"Synthetic-timetable-391",role=role))
            for url in ("/exams/timetable/", f"/exams/timetable/{batch.pk}/summary/","/exams/generate/","/exams/generate/exclusions/"):
                self.assertEqual(self.client.get(url).status_code,403)
                self.assertEqual(self.client.post(url,{"action":"confirm"}).status_code,403)

    def test_same_class_simultaneous_papers_need_mapping(self):
        self.upload([HEADER,FIRST,"29/10/2026 | FYBA | Economics | 09:00 - 11:00"])
        self.assertEqual(Exam.objects.count(),2)
        for paper in Exam.objects.all():
            self.assertTrue(paper.needs_candidate_mapping())
            self.assertEqual(paper.appearing().count(),0)
        self.assertContains(self.client.get("/exams/generate/?date=2026-10-29"),"Candidate mapping required")

    def test_ambiguous_paper_remains_unsaved(self):
        group=ClassGroup.objects.get(code="FYBA")
        variant=Subject.objects.create(code="HIS2",name="History")
        variant.classes.add(group)
        batch=self.upload([HEADER,FIRST])
        self.assertContains(self.client.get(f"/exams/timetable/{batch.pk}/summary/"),"multiple registered subjects")
        self.assertFalse(Exam.objects.exists())

    def test_matrix_and_unresolved_times(self):
        parser=TableReader(["FYBA","FYCS"])
        rows=parser.parse("Date | Time | FYBA | FYCS\n29/10/2026 | 3:30 - 5:30 PM | History | Python")
        self.assertEqual([(r["group"],r["subject"],r["start"]) for r in rows],
                         [("FYBA","History","15:30"),("FYCS","Python","15:30")])
        batch=self.upload([HEADER,"29/10/2026 | FYBA | History | 09:00 - ?"])
        self.assertContains(self.client.get(f"/exams/timetable/{batch.pk}/summary/"),"time range")

    def test_scanned_and_hybrid_review(self):
        with patch("apps.examinations.scanning.ocr_text", return_value="29/10/2026 FYCS Python 10:30 - 12:30"):
            for pages, expected in [((None,), "scanned"), (([HEADER,THIRD],None),"hybrid")]:
                batch=self.upload(*pages)
                self.assertEqual(ImportFile.objects.get(batch=batch).format,expected)
                row=ImportRow.objects.filter(file__batch=batch).last()
                self.assertEqual((row.extracted["group"],row.extracted["subject"]),("FYCS","Python"))
                self.assertEqual(row.page,len(pages))

    def test_subject_setup_and_private_file(self):
        group=ClassGroup.objects.get(code="FYCS")
        self.client.post("/students/academic/subjects/",{"code":"SE","name":"Software Engineering","classes":[group.pk]})
        self.assertTrue(group.subjects.filter(code="SE").exists())
        batch=self.upload([HEADER,FIRST])
        key=ImportFile.objects.get(batch=batch).storage_key
        self.assertTrue((Path(self.directory)/key).exists())
        self.assertEqual(self.client.get("/media/"+key).status_code,404)

    def test_retry_requires_complete_replacement_in_original_year(self):
        first=self.upload([HEADER,FIRST,"29/10/2026 | FYBA | Geography | 12:00 - ?"])
        original=Exam.objects.get()
        self.assertFalse(original.appearing().exists())
        url=f"/exams/timetable/?retry={first.pk}"
        def retry(year,lines):
            return self.client.post(url,{"academic_year":year.pk,"pdf":synthetic_pdf(lines)},follow=True)
        other=AcademicYear.objects.create(label="Next")
        self.assertContains(retry(other,[HEADER,FIRST]),"same academic year")
        self.assertEqual(ImportBatch.objects.count(),1)
        self.assertContains(retry(self.year,[HEADER,FIRST]),"remains blocked")
        self.assertFalse(original.appearing().exists())
        complete=retry(self.year,[HEADER,FIRST,"29/10/2026 | FYBA | Geography | 12:00 - 13:00"])
        self.assertContains(complete,"Import complete")
        self.assertEqual(original.appearing().count(),1)
        self.assertEqual(Exam.objects.count(),2)

    def test_retry_and_summary_authorization(self):
        original=self.upload([HEADER,FIRST])
        for role in (Role.CREATOR,Role.TEACHER):
            actor=Account.objects.create_user("retry-"+role,"Synthetic-credentials-49",role=role)
            self.client.force_login(actor)
            for url in (f"/exams/timetable/?retry={original.pk}",f"/students/upload/?retry={original.pk}"):
                self.assertEqual(self.client.post(url,{}).status_code,403)
            for url in (f"/exams/timetable/{original.pk}/summary/",f"/students/{original.pk}/summary/"):
                self.assertEqual(self.client.get(url).status_code,403)
        self.assertEqual(ImportBatch.objects.count(),1)

    def test_combination_mapping_retry_and_exam_exclusion(self):
        group=ClassGroup.objects.get(code="FYBA")
        enrollment=Enrollment.objects.get(class_group=group)
        subject_data=dict(roll=enrollment.roll,name=enrollment.student.name,class_code=group.code,
                          subjects={"Major":"Art"},curriculum={"1":[["SEC","Art Methods"]],"2":[["SEC","Curating"]]})
        upload="/students/upload/"
        def send(records,path):
            with patch("apps.students.imports.scan_pdf",return_value=("text",[(1,data) for data in records])):
                return self.client.post(path,{"academic_year":self.year.pk,"files":[synthetic_pdf(["Sample"])]})
        missing=dict(subject_data,roll="002",name="",curriculum={"1":[["SEC","Curating"]]})
        send([subject_data,missing],upload)
        prior=ImportBatch.objects.latest("pk")
        self.upload(["Semester I",HEADER,"29/10/2026 | FYBA | Art Methods | 09:00 - 11:00",
                     "29/10/2026 | FYBA | Curating | 09:00 - 11:00"])
        art=Exam.objects.get(subject__name="Art Methods")
        other=Exam.objects.get(subject__name="Curating")
        self.assertFalse(art.appearing().exists())
        records=[subject_data,dict(missing,name="Synthetic Second")]
        send(records,f"{upload}?retry={prior.pk}")
        send(records,upload)
        self.assertEqual(list(art.appearing().values_list("roll",flat=True)),["001"])
        self.assertEqual(list(other.appearing().values_list("roll",flat=True)),["002"])
        url=f"/exams/generate/exclusions/?date=2026-10-29&group={group.pk}&paper={art.pk}"
        version=self.client.get(url).context["version"]
        self.assertContains(self.client.post(url,{"version":version,"rolls":"002"}),"Unknown active")
        self.assertEqual(self.client.post(url,{"version":version,"rolls":"001"}).status_code,302)
        self.assertFalse(art.appearing().exists())
        self.assertEqual(other.appearing().count(),1)
        self.client.post(url,{"version":self.client.get(url).context["version"],"rolls":""})
        self.assertEqual(art.appearing().count(),1)

    def test_multiple_files_errors_and_file_only_retry(self):
        bad=SimpleUploadedFile("damaged.pdf",b"%PDF-unreadable")
        response=self.client.post("/exams/timetable/",{"academic_year":self.year.pk,
            "pdf":[synthetic_pdf([HEADER,FIRST]),bad,synthetic_pdf([HEADER,THIRD])]},follow=True)
        self.assertContains(response,"damaged.pdf")
        self.assertContains(response,"Unable to extract data")
        self.assertEqual(Exam.objects.count(),2)
        batch=ImportBatch.objects.latest("pk")
        failed=batch.importfile_set.get(original_name="damaged.pdf")
        report=self.client.get("/exams/generate/?date=2026-10-29")
        self.assertContains(report,"damaged.pdf")
        self.assertFalse(report.context["can_continue"])
        url=f"/exams/timetable/?retry={batch.pk}&file={failed.pk}"
        retry=self.client.post(url,{"academic_year":self.year.pk,"pdf":synthetic_pdf([HEADER,FIRST])},follow=True)
        self.assertContains(retry,"Import complete")
        self.assertTrue(self.client.get("/exams/generate/?date=2026-10-29").context["can_continue"])
        self.assertEqual(Exam.objects.count(),2)

    def test_evidence_only_missing_data(self):
        self.upload([HEADER,FIRST,"30/10/2026 | FYCS | Python | 10:00 - ?"])
        day=self.client.get("/exams/generate/?date=2026-10-30")
        self.assertContains(day,"Expected examination timetable for FYCS is missing")
        self.assertContains(day,"Examination timing for FYCS is missing")
        self.assertNotContains(self.client.get("/exams/generate/?date=2026-10-29"),"Expected examination timetable")
        Enrollment.objects.filter(class_group__code="FYBA").delete()
        self.assertContains(self.client.get("/exams/generate/?date=2026-10-29"),"Student data for FYBA is missing")
