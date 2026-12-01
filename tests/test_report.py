from datetime import date, datetime, timezone
from io import BytesIO
from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from pypdf import PdfReader

from apps.accounts.models import Account, Role
from apps.publication.models import Publication
from apps.publication.report import block_rows, render_publication, roll_groups
from tests import test_preview


def sample_publication():
    """Synthetic printable fixture; no roster or college records are read."""
    placements = []
    for block in range(1, 13):
        room = str(200 + (block + 1)//2)
        for cls, subject, prefix, numbers in [
            ("SYBCom", "Principles of Management", f"C{block:02}-", (1,2,3,5,6,11)),
            ("SYBCom", "Principles of Management", f"P{block:02}-", (21,22)),
            ("SYBA", "Contemporary Literature", f"A{block:02}-", (1,2,4,8)),
        ]:
            for n in numbers:
                placements.append(dict(block=block,room=room,subject=subject,class_code=cls,
                                       roll=f"{prefix}{n:03}",start="09:30",end="11:30",status="allocated"))
    return SimpleNamespace(date=date(2030,10,9),published_at=datetime(2030,9,28,5,tzinfo=timezone.utc),
        snapshot={"date":"2030-10-09","report_heading":{"name":"Demonstration Examination",
                  "semester":"III","kind":"External (Regular / ATKT)"},"placements":placements})


class ReportTests(SimpleTestCase):
    def test_natural_rolls_preserve_numeric_runs_and_spelling(self):
        from apps.students.rolls import roll_key
        rolls = ["R10-2", "11", "R2-10", "001", "2", "10", "R2-02"]
        self.assertEqual(sorted(rolls, key=roll_key),
                         ["001", "2", "10", "11", "R2-02", "R2-10", "R10-2"])
        self.assertEqual(list(roll_groups(["R10-2", "R2-02", "R2-04", "R2-05"])),
                         [("R2-02, R2-04–R2-05", 3), ("R10-2", 1)])

    def test_original_rolls_gaps_and_series(self):
        groups=dict(roll_groups(["P-099","P-100","P-101","P-103","A002","A001","X",
                                 "001","002","5","6","009","10"]))
        self.assertEqual(groups["P-099–P-101, P-103"],4)
        self.assertEqual(groups["A001–A002"],2)
        self.assertEqual(groups["001–002, 5–6, 009, 10"],6)
        self.assertEqual(groups["X"],1)

    def test_block_subtotals_and_exclusions(self):
        pub=sample_publication()
        src=pub.snapshot["placements"]
        src.append(dict(src[0],roll="DO-NOT-PRINT",status="excluded"))
        blocks=list(block_rows(src))
        self.assertEqual(len(blocks),12)
        for rows in blocks:
            self.assertEqual(sorted(int(r[6]) for r in rows),[2,4,6])
            self.assertEqual(sum(int(r[6]) for r in rows),12)
        reader=PdfReader(BytesIO(render_publication(pub)))
        self.assertGreater(len(reader.pages),1)
        for page in reader.pages:
            text=page.extract_text()
            for label in ("Royal College of Arts, Science & Commerce","(Autonomous)","Demonstration Examination",
                          "Semester: III","External (Regular / ATKT)","October 2030","Seating Arrangement",
                          "09-10-2030 Wednesday","28/09/2030","Room No.","Block No.","Class","Subject","Time","Roll Nos.","Total"):
                self.assertIn(label," ".join(text.split()))
            self.assertNotIn("DO-NOT-PRINT",text)
            for b in range(1,13):
                self.assertEqual(f"C{b:02}-001" in text,f"A{b:02}-001" in text)
        text=" ".join(page.extract_text() for page in reader.pages)
        for b in range(1,13):
            self.assertIn(f"C{b:02}-011",text)

    def test_one_oversized_block_can_continue_without_losing_rolls(self):
        pub=sample_publication()
        pub.snapshot["placements"]=[dict(pub.snapshot["placements"][0],subject=f"Long paper {n} "+"literature "*12,
                                         roll=f"R{n:02}-001") for n in range(35)]
        pages=PdfReader(BytesIO(render_publication(pub))).pages
        self.assertGreater(len(pages),1)
        text=" ".join(p.extract_text() for p in pages)
        for n in range(35):
            self.assertEqual(text.count(f"R{n:02}-001"),1)
        self.assertEqual(sum(p.extract_text().splitlines().count("35") for p in pages),1)


class DownloadTests(TestCase):
    day=test_preview.PreviewTests.day
    schedule=test_preview.PreviewTests.schedule
    token=test_preview.PreviewTests.token
    edit=test_preview.PreviewTests.edit

    def setUp(self):
        test_preview.PreviewTests.setUp(self)
        self.heading={"name":"Synthetic degree examination","semester":"V","kind":"Internal"}
        self.teacher=Account.objects.create_user("report-reader","Only-test-874",role=Role.TEACHER)

    def publish(self):
        response=self.client.post(self.confirm,dict(self.heading,revision=self.revision.pk))
        self.assertEqual(response.status_code,302)
        return Publication.objects.latest("pk")

    def download_url(self,pub):
        return reverse("download-report",args=[self.day,pub.pk])

    def test_republish_authorization_and_frozen_content(self):
        self.assertEqual(self.client.get(reverse("download-report",args=[self.day,99999])).status_code,404)
        first=self.publish()
        url=self.download_url(first)
        response=self.client.get(url)
        self.assertEqual(response["Content-Type"],"application/pdf")
        self.assertIn("attachment",response["Content-Disposition"])
        def content(resp):
            return PdfReader(BytesIO(resp.content)).pages[0].extract_text()
        original=content(response)
        self.assertIn("000–003",original)
        self.assertIn("3A",original)
        self.edit("change_room",source_room=self.room.pk,room=self.other.pk)
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get("/final/?date="+self.day.isoformat()),url)
        self.assertEqual(content(self.client.get(url)),original)
        self.client.force_login(self.admin)
        self.heading["kind"]="External"
        second=self.publish()
        self.exam.subject.name="Changed after publication"
        self.exam.subject.save()
        self.assertEqual(self.client.get(url).content,response.content)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(url).status_code,404)
        self.assertEqual(self.client.get(reverse("download-report",args=["2026-10-29",second.pk])).status_code,404)
        latest=content(self.client.get(self.download_url(second)))
        self.assertIn("4B",latest)
        self.assertIn("External",latest)
        self.assertNotIn("Changed after publication",latest)
        creator=Account.objects.create_user("report-creator","Only-test-874",role=Role.CREATOR)
        self.client.force_login(creator)
        self.assertEqual(self.client.get(self.download_url(second)).status_code,403)
        self.client.logout()
        self.assertEqual(self.client.get(self.download_url(second)).status_code,302)

    def test_heading_confirmation_and_legacy_export(self):
        response=self.client.post(self.confirm,{"revision":self.revision.pk})
        self.assertContains(response,"This field is required")
        self.assertFalse(Publication.objects.exists())
        first=Publication.objects.create(publisher=self.admin,revision=self.revision,date=self.day,
            snapshot={"placements":[{"class_code":"TYBA","room":"3B","block":1,"roll":"011"}]})
        reader=PdfReader(BytesIO(self.client.get(self.download_url(first)).content))
        self.assertIn("Not recorded",reader.pages[0].extract_text())
        first.refresh_from_db()
        self.assertNotIn("report_heading",first.snapshot)
