"""Run an isolated loopback instance for manual timetable verification."""
import os
import sys
from getpass import getpass
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    if not sys.stdin.isatty():
        raise SystemExit("Run the demo in an interactive local terminal for hidden password entry.")
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.test_settings"
    import django
    from django.conf import settings

    with TemporaryDirectory(prefix="sa-timetable-") as directory:
        root = Path(directory)
        settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": root/"demo.sqlite3"}}
        settings.MEDIA_ROOT = root/"private"
        django.setup()

        from django.core.management import call_command
        from django.db import connections
        from apps.accounts.models import Account, Role
        from apps.students.models import AcademicYear, ClassGroup, Department, Enrollment, Stream, Student, Subject
        from tests.test_timetable import synthetic_pdf, HEADER, FIRST, SECOND, THIRD

        call_command("migrate", verbosity=0)
        password = getpass("Set a temporary local demo Admin password (hidden): ")
        Account.objects.create_user("timetable-demo", password, role=Role.ADMIN)
        year = AcademicYear.objects.create(label="2026–2027")
        for code, name in [("FYBA","History"), ("FYCS","Python")]:
            group = ClassGroup.objects.create(code=code, level="FY", department=Department.objects.create(name=code),
                                              stream=Stream.objects.create(name=code))
            subject = Subject.objects.create(code=name[:3], name=name)
            subject.classes.add(group)
            Enrollment.objects.create(class_group=group, academic_year=year, roll="001",
                                      student=Student.objects.create(name="Sample "+code))
        (root/"multi-date.pdf").write_bytes(synthetic_pdf([HEADER,FIRST,SECOND],[HEADER,THIRD]).read())
        (root/"scanned.pdf").write_bytes(synthetic_pdf(None).read())
        (root/"hybrid.pdf").write_bytes(synthetic_pdf([HEADER,THIRD],None).read())
        print("Synthetic PDFs:", root)
        print("Open http://127.0.0.1:8765/ and sign in as Admin with User ID timetable-demo.")
        try:
            call_command("runserver","127.0.0.1:8765",use_reloader=False,insecure_serving=True)
        finally:
            connections.close_all()


if __name__ == "__main__":
    main()
