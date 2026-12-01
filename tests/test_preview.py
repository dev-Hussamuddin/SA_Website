from django.test import Client, TestCase
from django.urls import reverse
from apps.accounts.models import Account, Role
from apps.classrooms.models import Classroom
from apps.examinations.models import Exclusion
from apps.publication.models import Publication
from apps.seating.generation import generate_day
from apps.seating.models import Revision
from tests import test_generation


class PreviewTests(TestCase):
    day = test_generation.GenerationTests.day
    schedule = test_generation.GenerationTests.schedule
    token = test_generation.GenerationTests.token

    def setUp(self):
        test_generation.GenerationTests.setUp(self)
        self.exam = self.schedule(4)
        self.revision = generate_day(self.admin, self.day, self.token())
        self.other = Classroom.objects.create(number="4B", floor="Fourth", capacity=4)
        self.url = reverse("seating-preview", args=[self.day])
        self.confirm = reverse("seating-publish", args=[self.day])

    def edit(self, tool, **data):
        response = self.client.post(self.url+"?tool="+tool, dict(revision=self.revision.pk, **data))
        self.assertEqual(response.status_code, 302, response.content[:100])
        self.revision = Revision.objects.latest("number")

    def student(self, roll):
        return self.revision.placements.get(enrollment__roll=roll).pk

    def room_for(self, roll):
        return self.revision.placements.get(enrollment__roll=roll).block.room_use.classroom_id

    def split(self):
        self.edit("split",students=[self.student("000"), self.student("001")],room=self.other.pk)

    def test_move_swap_split_merge_and_room_tools(self):
        self.split()
        self.assertEqual(self.room_for("000"), self.other.pk)
        self.edit("swap_students", students=[self.student("000")],others=[self.student("003")])
        self.assertEqual(self.room_for("000"), self.room.pk)
        self.edit("move_students",students=[self.student("000")],destination=2)
        self.assertEqual(self.room_for("000"),self.other.pk)
        self.edit("swap_blocks",block=1,destination=2)
        self.assertEqual(self.room_for("000"),self.room.pk)
        self.edit("move_blocks",block=2,room=self.other.pk)
        self.assertEqual(self.room_for("000"),self.other.pk)
        self.edit("change_room",source_room=self.other.pk,room=self.room.pk)
        self.assertEqual(self.revision.rooms.count(),1)
        self.edit("merge",block=2,destination=1)
        self.assertEqual(list(self.revision.blocks.values_list("number",flat=True)),[1])

    def test_exclusion_restore_undo_redo_reset_and_branch(self):
        self.edit("exclude",students=[self.student("002")])
        self.assertEqual(Exclusion.objects.count(),1)
        self.edit("undo")
        self.assertFalse(Exclusion.objects.exists())
        self.edit("redo")
        self.assertEqual(Exclusion.objects.count(),1)
        self.edit("restore",students=[self.student("002")])
        self.assertEqual(self.revision.placements.get(enrollment__roll="002").status,"unallocated")
        self.assertFalse(Exclusion.objects.exists())
        self.edit("move_students",students=[self.student("002")],destination=1)
        self.edit("room_unavailable",source_room=self.room.pk)
        self.assertEqual(self.revision.placements.filter(status="unallocated").count(),4)
        self.assertTrue(Classroom.objects.get(pk=self.room.pk).available)
        self.client.post(self.confirm,{"revision":self.revision.pk,"name":"Synthetic examination","semester":"V","kind":"Internal"})
        self.assertFalse(Publication.objects.exists())
        self.edit("reset")
        self.assertEqual(self.revision.placements.filter(status="allocated").count(),4)
        self.edit("undo")
        self.edit("move_students",students=[self.student("000")],room=self.other.pk)
        self.assertFalse(self.revision.details["redo"])

    def test_stale_and_invalid_edits_leave_history_intact(self):
        first=self.revision.pk
        self.split()
        response=self.client.post(self.url+"?tool=reset",{"revision":first})
        self.assertContains(response,"draft changed")
        self.other.capacity=1
        self.other.save()
        response=self.client.post(self.url+"?tool=move_blocks",{"revision":self.revision.pk,"block":1,"room":self.other.pk})
        self.assertContains(response,"exceeds physical capacity")
        self.assertEqual(Revision.objects.latest("number").pk,self.revision.pk)
        response=self.client.post(self.url+"?tool=exclude",{"revision":self.revision.pk,"students":[987654]})
        self.assertEqual(response.status_code,200)
        self.assertFalse(Exclusion.objects.exists())

    def test_publish_edit_republish_and_teacher_visibility(self):
        self.assertContains(self.client.get(self.url),"Manual Edit")
        self.assertContains(self.client.get(self.confirm),"Ready for final review")
        self.assertEqual(self.client.post(self.confirm,{"revision":self.revision.pk,"name":"Synthetic examination","semester":"V","kind":"Internal"}).status_code,302)
        prior=Publication.objects.get()
        teacher=Account.objects.create_user("preview-t","Only-test-541",role=Role.TEACHER)
        self.edit("change_room",source_room=self.room.pk,room=self.other.pk)
        url=reverse("final")+"?date="+self.day.isoformat()
        self.client.force_login(teacher)
        self.assertContains(self.client.get(url),self.room.number)
        self.assertNotContains(self.client.get(url),self.other.number)
        self.assertContains(self.client.get(url+"&version="+str(prior.pk)),self.room.number)
        self.client.force_login(self.admin)
        self.client.post(self.confirm,{"revision":self.revision.pk,"name":"Synthetic examination","semester":"V","kind":"Internal"})
        self.assertEqual(Publication.objects.count(),2)
        self.assertContains(self.client.get(url+"&version="+str(prior.pk)),self.room.number)
        self.client.force_login(teacher)
        self.assertContains(self.client.get(url),self.other.number)
        self.assertNotContains(self.client.get(url),self.room.number)
        self.assertNotContains(self.client.get(url+"&version="+str(prior.pk)),self.room.number)

    def test_role_csrf_and_get_protection(self):
        for role in (Role.TEACHER, Role.CREATOR):
            self.client.force_login(Account.objects.create_user(role,"Only-test-541",role=role))
            for url in (self.url,self.confirm):
                self.assertEqual(self.client.get(url).status_code,403)
                self.assertEqual(self.client.post(url,{"revision":self.revision.pk}).status_code,403)
        client=Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        for url in (self.url+"?tool=reset",self.confirm):
            self.assertEqual(client.get(url).status_code,200)
            self.assertEqual(client.post(url,{"revision":self.revision.pk}).status_code,403)
        self.assertEqual(Revision.objects.count(),1)
        self.assertFalse(Publication.objects.exists())

    def test_third_block_requires_exhausted_alternatives(self):
        self.edit("split",students=[self.student("000")],room=self.room.pk)
        response=self.client.post(self.url+"?tool=split",dict(revision=self.revision.pk,
            students=[self.student("001")],room=self.room.pk))
        self.assertContains(response,"Use the remaining suitable classrooms")
        self.assertEqual(Revision.objects.latest("number").pk,self.revision.pk)
        self.other.available=False
        self.other.save(update_fields=["available"])
        self.edit("split",students=[self.student("001")],room=self.room.pk)
        self.assertEqual(self.revision.blocks.count(),3)
        response=self.client.post(self.url+"?tool=split",dict(revision=self.revision.pk,
            students=[self.student("002")],room=self.room.pk))
        self.assertContains(response,"at most three blocks")
        self.assertEqual(Revision.objects.latest("number").pk,self.revision.pk)

    def test_room_106_and_inactive_targets_rejected(self):
        for number,available in (("106",True),("Closed",False)):
            room=Classroom.objects.create(number=number,capacity=50,floor="First",available=available)
            response=self.client.post(self.url+"?tool=move_blocks",dict(revision=self.revision.pk,block=1,room=room.pk))
            self.assertContains(response,"Select a valid choice")
        self.assertEqual(Revision.objects.count(),1)

    def test_undo_exclusions_is_scoped_to_paper(self):
        self.edit("exclude",students=[self.student("000")])
        old=self.revision.pk
        outsider=self.revision.placements.get(enrollment__roll="001")
        Exclusion.objects.create(exam=self.exam,enrollment=outsider.enrollment,actor=self.admin)
        response=self.client.post(self.url+"?tool=undo",dict(revision=old))
        self.assertContains(response,"examination exclusions have changed")
        self.assertEqual(Exclusion.objects.count(),2)
        self.assertEqual(Revision.objects.latest("number").pk,old)
