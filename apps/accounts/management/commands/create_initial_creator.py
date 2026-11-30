import sys
from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.accounts.models import Account, Role


class Command(BaseCommand):
    help = "Provision the first Creator interactively from a trusted local terminal."

    def handle(self, **options):
        if not sys.stdin.isatty():
            raise CommandError("Use an interactive local terminal.")
        if Account.objects.filter(role=Role.CREATOR).exists():
            raise CommandError("A Creator already exists.")
        username = input("Creator User ID: ").strip()
        password = getpass("Password: ")
        if password != getpass("Confirm password: "):
            raise CommandError("Passwords do not match.")
        try:
            validate_password(password, Account(username=username, role=Role.CREATOR))
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from None
        with connection.cursor() as cursor:
            mysql = connection.vendor == "mysql"
            if mysql:
                cursor.execute("SELECT GET_LOCK('sa_db.first_creator', 10)")
                if cursor.fetchone()[0] != 1:
                    raise CommandError("Another provisioning operation is active.")
            try:
                with transaction.atomic():
                    if Account.objects.filter(role=Role.CREATOR).exists():
                        raise CommandError("A Creator already exists.")
                    Account.objects.create_user(username, password, role=Role.CREATOR)
            finally:
                if mysql:
                    cursor.execute("SELECT RELEASE_LOCK('sa_db.first_creator')")
        self.stdout.write("Initial Creator created.")
