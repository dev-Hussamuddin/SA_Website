from datetime import date, time

from django.test import TestCase

from apps.accounts.models import Account, Role
from apps.classrooms.models import Classroom
from apps.seating.models import Arrangement, Revision, RoomUse
from apps.students.models import AcademicYear


class ClassroomTests(TestCase):
    def setUp(self):
        self.admin = Account.objects.create_user("rooms-admin", "Synthetic-room-pass29", role=Role.ADMIN)
        self.client.force_login(self.admin)
        self.data = dict(number="3a", floor="Ground", capacity="38", available="True")

    def test_lifecycle_filters_and_persistence(self):
        self.assertRedirects(self.client.post("/classrooms/add/", self.data), "/classrooms/")
        room = Classroom.objects.get()
        self.assertEqual((room.number, room.floor, room.capacity), ("3A", "Ground", 38))
        edit = f"/classrooms/{room.pk}/edit/"
        response = self.client.post(edit, dict(self.data, number="3B", capacity="37", available="False"), follow=True)
        self.assertContains(response, "Classroom saved.")
        room.refresh_from_db()
        self.assertFalse(room.can_allocate())
        self.assertEqual((room.number, room.capacity), ("3B", 37))
        self.assertContains(self.client.get("/classrooms/?q=3b&floor=Ground&availability=unavailable"), "3B")
        self.assertContains(self.client.get("/classrooms/?availability=available"), "No classrooms found")
        remove = f"/classrooms/{room.pk}/remove/"
        self.assertContains(self.client.get(remove), "Remove room 3B?")
        self.assertTrue(Classroom.objects.exists())
        self.assertRedirects(self.client.post(remove), "/classrooms/")
        self.assertFalse(Classroom.objects.exists())

    def test_validation(self):
        for field, values in {"capacity": ["", "0", "-1", "1.5", "2.0", "xx", "2147483648"],
                              "number": ["", " 106 "], "floor": [" "], "available": [""]}.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    response = self.client.post("/classrooms/add/", dict(self.data, **{field:value}))
                    self.assertTrue(response.context["form"].errors)
        self.assertFalse(Classroom.objects.exists())
        self.client.post("/classrooms/add/", self.data)
        self.assertContains(self.client.post("/classrooms/add/", dict(self.data, number=" 3A ")), "already exists")
        self.assertEqual(Classroom.objects.count(), 1)
        legacy = Classroom.objects.create(number="106", floor="First", capacity=99)
        self.assertFalse(legacy.can_allocate())
        self.assertNotContains(self.client.get("/classrooms/?availability=available"), f'href="/classrooms/{legacy.pk}/edit/"')

    def test_historical_room(self):
        room = Classroom.objects.create(number="201", floor="First", capacity=40)
        arrangement = Arrangement.objects.create(date=date(2026,1,10), academic_year=AcademicYear.objects.create(label="Synthetic"))
        revision = Revision.objects.create(arrangement=arrangement, number=1, actor=self.admin, action="generate")
        use = RoomUse.objects.create(classroom=room, revision=revision, start=time(9))
        url = f"/classrooms/{room.pk}/edit/"
        self.assertContains(self.client.post(url, self.data), "are protected")
        self.assertContains(self.client.post(f"/classrooms/{room.pk}/remove/"), "references this classroom")
        self.assertRedirects(self.client.post(url, dict(number="201", floor="First", capacity="40", available="False")), "/classrooms/")
        room.refresh_from_db()
        self.assertEqual((room.number, room.floor, room.capacity, room.available), ("201","First",40,False))
        self.assertEqual(RoomUse.objects.get(pk=use.pk).classroom_id, room.pk)

    def test_permissions_and_csrf(self):
        from django.test import Client
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.admin)
        self.assertEqual(protected.post("/classrooms/add/", self.data).status_code, 403)
        for role in (Role.TEACHER, Role.CREATOR):
            self.client.force_login(Account.objects.create_user(role, "Synthetic-room-pass29", role=role))
            for url in ("/classrooms/", "/classrooms/add/", "/classrooms/1/edit/", "/classrooms/1/remove/"):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url,self.data).status_code, 403)
        self.assertFalse(Classroom.objects.exists())
