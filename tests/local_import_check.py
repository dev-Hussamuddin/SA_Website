"""Local acceptance runner. Input files and roster details stay outside the repository."""
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ["DJANGO_SETTINGS_MODULE"]="config.test_settings"
import django
django.setup()
from django.conf import settings
from django.core.files import File
from django.core.management import call_command
from django.test import Client, override_settings
from apps.accounts.models import Account,Role
from apps.pdf_imports.automatic import summary
from apps.pdf_imports.models import ImportBatch
from apps.students.models import AcademicYear,ClassGroup,Department,Stream
from apps.examinations.models import Exam

def run(paths, temporary_datadir=None):
    if temporary_datadir is not None:
        from django.db import connection
        with connection.cursor() as cursor:
            cursor.execute("SELECT DATABASE(), @@datadir")
            name,directory=cursor.fetchone()
        if name!="sa_import_verification" or Path(directory).resolve()!=temporary_datadir.resolve():
            raise RuntimeError("Unexpected MySQL verification target.")
    elif settings.DATABASES["default"]["NAME"]!=":memory:":
        raise RuntimeError("This runner requires the in-memory test database.")
    call_command("migrate",verbosity=0)
    admin=Account.objects.create_user("import-test",os.urandom(20).hex(),role=Role.ADMIN)
    year=AcademicYear.objects.create(label="2026-2027")
    department=Department.objects.create(name="Test")
    stream=Stream.objects.create(name="Test")
    for level in ("FY","SY","TY"):
        for program in ("BA","BCOM","BSC","CS","BMS","BAF"):
            ClassGroup.objects.create(code=level+program,level=level,department=department,stream=stream)
    client=Client()
    client.force_login(admin)
    with TemporaryDirectory() as private,override_settings(MEDIA_ROOT=private):
        for path in paths:
            exam="exam" in path.name.casefold()
            with path.open("rb") as source:
                response=client.post("/exams/timetable/" if exam else "/students/upload/",
                    {"academic_year":year.pk,"pdf" if exam else "files":File(source,name=path.name)})
            if response.status_code!=302:
                print(path.name,"UPLOAD FAILED",response.status_code,flush=True)
                continue
            batch=ImportBatch.objects.latest("pk")
            result=summary(batch)
            print(path.name, result["total"],result["saved"],result["duplicates"],len(result["issues"]),
                  result["classes"],result["dates"],client.get(response.url).status_code,flush=True)
            with path.open("rb") as source:
                duplicate=client.post("/exams/timetable/" if exam else "/students/upload/",
                    {"academic_year":year.pk,"pdf" if exam else "files":File(source,name=path.name)})
            if duplicate.status_code!=302:
                raise RuntimeError("Duplicate upload failed.")
            repeated=summary(ImportBatch.objects.latest("pk"))
            print("Repeat:",repeated["saved"],"added,",repeated["duplicates"],"duplicates,",len(repeated["issues"]),"failed",flush=True)
            assert repeated["saved"]==0
            if exam:
                for paper in Exam.objects.filter(source__file__batch=batch).select_related("subject","class_group"):
                    print(paper.class_group.code,paper.date,paper.start,paper.end,paper.subject.name,flush=True)

if __name__=="__main__":
    run([Path(arg) for arg in sys.argv[1:]])
