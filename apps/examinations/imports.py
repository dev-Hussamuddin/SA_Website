from apps.pdf_imports.staging import stage_pdfs
from apps.students.models import ClassGroup
from .models import Exam
from .scanning import scan_timetable
from apps.pdf_imports.models import ImportRow
from apps.students.curriculum import key
from collections import defaultdict
from functools import lru_cache


def scan_with_catalog(path, codes, year):
    mode, rows = scan_timetable(path, codes)
    catalog = defaultdict(set)
    sources = ImportRow.objects.filter(file__withdrawn_at__isnull=True, file__batch__academic_year=year,
        file__batch__kind="students", supported_enrollment__isnull=False).values_list("supported_enrollment__class_group__code", "extracted")
    for code, data in sources.iterator():
        for semester, papers in data.get("curriculum", {}).items():
            catalog[code, semester].update(key(title) for _, title in papers)
    result = []
    for page, row in rows:
        from apps.pdf_imports.classes import registered_code
        titles = catalog[registered_code(row.get("group",""), codes), str(row.get("semester"))]
        lines = row.get("title_lines", [])
        @lru_cache(None)
        def splits(i):
            if i == len(lines):
                return [()]
            options = []
            for j in range(i+1, len(lines)+1):
                title = " ".join(lines[i:j])
                if key(title) in titles:
                    options.extend((title, *rest) for rest in splits(j))
                    if len(options)>1:
                        break
            return options[:2]
        options = splits(0) if lines and len(lines)<=32 else []
        if len(options)==1:
            result.extend((page, dict(row, subject=title)) for title in options[0])
        else:
            if len(options)>1:
                row["file_error"]="The semester catalog allows multiple readings of this paper title."
            result.append((page,row))
    return mode,result


def upload_timetable(actor, year, files):
    codes = list(ClassGroup.objects.values_list("code", flat=True))
    return stage_pdfs(actor, year, files if isinstance(files,(tuple,list)) else [files], kind="timetable", scan=lambda path: scan_with_catalog(path, codes, year))


def confirmed_exams():
    return Exam.active().filter(source__status="verified", source__file__batch__kind="timetable",
                               source__file__batch__status="confirmed").select_related(
                                   "class_group", "subject", "academic_year")
