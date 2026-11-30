from datetime import date
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command, CommandError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Account, Role
from apps.publication.models import Publication
from apps.seating.models import Arrangement, Revision
from apps.students.models import AcademicYear


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AuthenticationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = "Synthetic-testing-only-978"
        cls.users = {role: Account.objects.create_user(f"sample-{role}", cls.password, role=role) for role in Role}

    def setUp(self):
        cache.clear()

    def signin(self, role, client=None):
        return (client or self.client).post(reverse("signin", args=[role]), {
            "username": self.users[role].username, "password": self.password})

    def test_login_dashboards_and_logout(self):
        for role in Role:
            with self.subTest(role=role):
                self.assertRedirects(self.signin(role), reverse("dashboard", args=[role]))
                self.assertEqual(self.client.get("/logout/").status_code, 405)
                self.client.post("/logout/")
                self.assertNotIn("_auth_user_id", self.client.session)
                self.assertEqual(self.client.get(reverse("dashboard", args=[role])).status_code, 302)

    def test_invalid_unknown_and_wrong_role_are_indistinguishable(self):
        for username, password in (("sample-admin", "wrong"), ("unknown", self.password),
                                   ("sample-teacher", self.password)):
            response = self.client.post("/login/admin/", {"username": username, "password": password})
            self.assertContains(response, "Incorrect user ID or password.")
            self.assertNotIn("_auth_user_id", self.client.session)

    def test_throttle_shared_across_role_urls(self):
        for _ in range(8):
            self.client.post("/login/teacher/", {"username": "sample-admin", "password": "incorrect"})
        self.assertEqual(self.signin(Role.ADMIN).status_code, 429)

    def test_csrf_login_logout_and_mutation(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(self.signin(Role.CREATOR, client).status_code, 403)
        client.get("/login/creator/")
        old_token = client.cookies["csrftoken"].value
        client.post("/login/creator/", {"username": "sample-creator", "password": self.password,
                                        "csrfmiddlewaretoken": old_token})
        self.assertIn("_auth_user_id", client.session)
        self.assertEqual(client.post("/logout/").status_code, 403)
        self.assertEqual(client.post("/accounts/admin/create/", {"action": "create"}).status_code, 403)
        self.assertNotEqual(old_token, client.cookies["csrftoken"].value)

    def test_role_guards_and_forged_targets(self):
        for role, urls in [
            (Role.CREATOR, ["/final/", "/dashboard/admin/", "/dashboard/teacher/"]),
            (Role.TEACHER, ["/accounts/teacher/", "/accounts/admin/create/", "/dashboard/admin/"]),
            (Role.ADMIN, ["/accounts/admin/", "/accounts/admin/create/", "/accounts/creator/create/"]),
        ]:
            self.client.force_login(self.users[role])
            for url in urls:
                with self.subTest(role=role, url=url):
                    self.assertEqual(self.client.get(url).status_code, 403)
                    self.assertIn(self.client.post(url, {"action": "remove"}).status_code, (403, 405))
        forged = reverse("account-actions", args=["teacher", self.users[Role.ADMIN].pk])
        self.assertEqual(self.client.post(forged, {"action": "remove"}).status_code, 404)
        self.assertTrue(Account.objects.get(pk=self.users[Role.ADMIN].pk).is_active)

    def test_create_targets_and_password_validation(self):
        for actor, target in [(Role.CREATOR, Role.ADMIN), (Role.CREATOR, Role.TEACHER), (Role.ADMIN, Role.TEACHER)]:
            self.client.force_login(self.users[actor])
            url = reverse("account-create", args=[target])
            data = {"username": f"{actor}-{target}", "password": "123", "confirmation": "123", "action": "create"}
            self.assertEqual(self.client.post(url, data).status_code, 200)
            self.assertFalse(Account.objects.filter(username=data["username"]).exists())
            data.update(password=self.password, confirmation="mismatch")
            self.assertContains(self.client.post(url, data), "Passwords do not match.")
            data.update(confirmation=self.password, role="creator")
            self.assertRedirects(self.client.post(url, data), reverse("accounts", args=[target]))
            account = Account.objects.get(username=data["username"])
            self.assertEqual(account.role, target)
            self.assertTrue(account.check_password(self.password))
            self.assertNotEqual(account.password, self.password)

    def test_reset_and_removal_revoke_other_sessions(self):
        teacher = self.users[Role.TEACHER]
        clients = [Client(), Client()]
        for client in clients:
            self.signin(Role.TEACHER, client)
        self.client.force_login(self.users[Role.ADMIN])
        url = reverse("account-actions", args=["teacher", teacher.pk])
        changed = "Synthetic-replacement-931"
        self.client.post(url, {"action": "password", "password": changed, "confirmation": changed})
        for client in clients:
            self.assertEqual(client.get("/dashboard/teacher/").status_code, 302)
            client.post("/login/teacher/", {"username": teacher.username, "password": changed})
            self.assertIn("_auth_user_id", client.session)
        self.client.post(url, {"action": "remove"})
        for client in clients:
            self.assertEqual(client.get("/dashboard/teacher/").status_code, 302)
        teacher.refresh_from_db()
        self.assertFalse(teacher.is_active)
        self.assertFalse(teacher.has_usable_password())
        self.assertNotContains(self.client.get("/accounts/teacher/"), teacher.username)

    def test_only_latest_publication_for_selected_day(self):
        self.client.force_login(self.users[Role.TEACHER])
        empty_page = self.client.get("/final/")
        self.assertContains(empty_page, "No published arrangements available.")
        self.assertContains(empty_page, "Select examination date")
        year = AcademicYear.objects.create(label="Synthetic")
        admin = self.users[Role.ADMIN]
        for day_number, labels in [(1, ["superseded", "published"]), (2, ["other-date"])]:
            day = Arrangement.objects.create(date=date(2026, 1, day_number), academic_year=year)
            for number, label in enumerate(labels, 1):
                rev = Revision.objects.create(arrangement=day, actor=admin, action="generate", number=number)
                Publication.objects.create(date=day.date, revision=rev, publisher=admin, snapshot={
                    "placements": [{"room": label, "block": 1, "class_code": "FY", "roll": "001"}]})
            Revision.objects.create(arrangement=day, actor=admin, action="move_students", number=len(labels)+1)
        self.client.force_login(self.users[Role.TEACHER])
        initial = self.client.get("/final/")
        self.assertIsNone(initial.context["selected"])
        self.assertContains(initial, "01/01/2026")
        self.assertNotContains(initial, "No published arrangements available.")
        response = self.client.get("/final/?date=2026-01-01&version=1")
        self.assertContains(response, "published")
        self.assertNotContains(response, "superseded")
        self.assertNotContains(response, "other-date")
        self.assertEqual(self.client.get("/final/?date=invalid").status_code, 404)

    def test_bootstrap_rejects_existing_creator(self):
        with patch("sys.stdin.isatty", return_value=True), self.assertRaises(CommandError):
            call_command("create_initial_creator")


class BootstrapTests(TestCase):
    def test_interactive_first_creator(self):
        password = "Synthetic-bootstrap-974"
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="sample-root"), patch(
            "apps.accounts.management.commands.create_initial_creator.getpass", return_value=password
        ):
            call_command("create_initial_creator")
        creator = Account.objects.get(role=Role.CREATOR)
        self.assertTrue(creator.check_password(password))
