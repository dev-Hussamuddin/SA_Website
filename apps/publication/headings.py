"""Conservative publication defaults from the actual timetable pages."""
from functools import lru_cache
from pathlib import Path
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from apps.students.scanning import ocr_words


@lru_cache(maxsize=64)
def page_heading(path, digest, number):
    try:
        page = PdfReader(path).pages[number-1]
        title = (page.extract_text() or "").split("Timetable")[0]
        if not title.strip():
            words = ocr_words(path, number)
            title = " ".join(w["text"] for w in words if w["y"] / w["pageHeight"] < .28)
    except (OSError, ValidationError, PyPdfError, IndexError, ValueError):
        return None
    pattern = (r"\b([FST])\.?\s*Y\.?\s*Semester\s+([IVXil1]+)\s*"
               r"(\([A-Za-z0-9 -]+\))?\s*(Internal|External)\s+Examination\b"
               r"(?:\s*\(?\s*(Regular\s*/\s*ATKT)\s*\)?)?")
    matches = list(re.finditer(pattern, title, re.I))
    if len(matches) != 1:
        return None
    level, roman, scheme, kind, category = matches[0].groups()
    roman = roman.upper().replace("L","I").replace("1","I")
    if roman not in ("I","II","III","IV","V","VI","VII","VIII"):
        return None
    name = f"{level.upper()}Y {scheme} Examination" if scheme else f"{level.upper()}Y Examination"
    return name, roman, kind.title() + (f" ({category})" if category else "")


def source_heading(rows):
    sources = rows.values_list("file__storage_key","file__sha256","page").distinct()
    headings = {page_heading(Path(settings.MEDIA_ROOT)/path, digest, page) for path,digest,page in sources}
    if len(headings)==1 and None not in headings:
        return dict(zip(("name","semester","kind"),headings.pop()))
    return {}
