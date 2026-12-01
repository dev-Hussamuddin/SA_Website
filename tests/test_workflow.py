from io import BytesIO
from tempfile import TemporaryDirectory

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from pypdf import PdfReader

from apps.accounts.models import Account, Role
from apps.classrooms.models import Classroom
from apps.examinations.models import Exam
from apps.publication.models import Publication
from apps.seating.models import Revision
from apps.students.models import AcademicYear, ClassGroup, Department, Stream
from tests.test_students import sample_upload
from tests.test_timetable import synthetic_pdf, HEADER, FIRST


class CollegeWorkflowTests(TestCase):
    def test_import_to_teacher_download(self):
        private = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=private))
        password = "Synthetic-workflow-527!"
        Account.objects.create_user("workflow-creator", password, role=Role.CREATOR)
        year = AcademicYear.objects.create(label="2026-2027")
        group = ClassGroup.objects.create(code="FYBA", level="FY",
            department=Department.objects.create(name="Arts"), stream=Stream.objects.create(name="Arts"))
        def signin(role):
            client = Client()
            response = client.post(f"/login/{role}/", {"username":f"workflow-{role}", "password":password})
            self.assertEqual(response.url, f"/dashboard/{role}/")
            return client
        def create(client, role):
            response = client.post(f"/accounts/{role}/create/", {"username":f"workflow-{role}", "password":password,
                                   "confirmation":password, "action":"create"})
            self.assertEqual(response.status_code, 302)
        creator = signin("creator")
        create(creator, "admin")
        self.assertEqual(creator.get("/students/").status_code, 403)
        admin = signin("admin")
        create(admin, "teacher")
        teacher = signin("teacher")
        for number in ("201", "202"):
            self.assertEqual(admin.post("/classrooms/add/", {"number":number,"floor":"Second",
                                        "capacity":"35","available":"True"}).status_code,302)
        self.assertEqual(admin.post("/students/upload/",{"academic_year":year.pk,"files":sample_upload()}).status_code,302)
        self.assertEqual(admin.post("/students/add/",{"academic_year":year.pk,"level":"FY","class_group":group.pk,
                                   "roll":"002","name":"Synthetic Manual"}).status_code,302)
        self.assertEqual(admin.post("/exams/timetable/",{"academic_year":year.pk,"pdf":synthetic_pdf([HEADER,FIRST])}).status_code,302)
        exam = Exam.objects.get()
        url = f"/exams/generate/exclusions/?date={exam.date}&group={group.pk}&paper={exam.pk}"
        version = admin.get(url).context["version"]
        self.assertEqual(admin.post(url,{"version":version,"rolls":"002"}).status_code,302)
        token = admin.post(url,{"generation":"preview"}).context["generation_token"]
        response = admin.post(url,{"generation":"confirm","final":"yes","generation_token":token})
        self.assertEqual(response.status_code,302)
        preview = response.url
        self.assertEqual(teacher.get(preview).status_code,403)
        self.assertContains(teacher.get("/final/"),"No published arrangements")
        revision = Revision.objects.get()
        self.assertEqual(revision.placements.filter(status="excluded").count(),1)
        self.assertEqual(admin.post(preview+"?tool=move_blocks",{"revision":revision.pk,"block":1,
            "room":Classroom.objects.get(number="202").pk}).status_code,302)
        revision = Revision.objects.latest("number")
        self.assertEqual(admin.post(reverse("seating-publish",args=[exam.date]),{"revision":revision.pk,
            "name":"Synthetic Examination","semester":"I","kind":"Internal"}).status_code,302)
        pub = Publication.objects.get()
        download = reverse("download-report",args=[exam.date,pub.pk])
        self.assertContains(teacher.get("/final/",{"date":exam.date}),download)
        pdf = teacher.get(download)
        self.assertEqual(pdf["Content-Type"],"application/pdf")
        text = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
        self.assertIn("202",text)
        self.assertIn("001",text)
        self.assertNotIn("002",text)
        self.assertEqual(creator.get(download).status_code,403)
        teacher.post("/logout/")
        self.assertEqual(teacher.get(download).status_code,302)
