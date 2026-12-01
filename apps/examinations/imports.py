from apps.pdf_imports.staging import stage_pdfs
from apps.students.models import ClassGroup
from .models import Exam
from .scanning import scan_timetable


def upload_timetable(actor, year, files):
    codes = list(ClassGroup.objects.values_list("code", flat=True))
    return stage_pdfs(actor, year, files if isinstance(files,(tuple,list)) else [files], kind="timetable", scan=lambda path: scan_timetable(path, codes))


def confirmed_exams():
    return Exam.active().filter(source__status="verified", source__file__batch__kind="timetable",
                               source__file__batch__status="confirmed").select_related(
                                   "class_group", "subject", "academic_year")
