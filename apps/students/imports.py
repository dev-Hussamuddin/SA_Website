from apps.pdf_imports.staging import stage_pdfs
from .models import ClassGroup
from .scanning import scan_pdf


def start_import(actor, year, files, *, detect=False):
    codes = list(ClassGroup.objects.values_list("code", flat=True))
    return stage_pdfs(actor, year, files, kind="students", require_printed_year=detect, scan=lambda path: scan_pdf(path, codes))
