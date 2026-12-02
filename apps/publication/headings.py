"""Conservative publication defaults from the actual timetable pages."""
from functools import lru_cache
from pathlib import Path
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from apps.students.scanning import ocr_words
from apps.students.curriculum import semester_number


@lru_cache(maxsize=64)
def page_heading(path, digest, number):
    try:
        page = PdfReader(path).pages[number-1]
        native = page.extract_text() or ""
        result = parse_heading(native)
        if result or (native.strip() and not page.images.keys()):
            return result
        from apps.examinations.grid import word_lines
        words = ocr_words(path, number)
        title = "\n".join(line for _, line in word_lines([
            (w["x"], w["y"], w["h"], w["text"]) for w in words
        ]))
        return parse_heading(title)
    except (OSError, ValidationError, PyPdfError, IndexError, ValueError):
        return None


def parse_heading(text):
    # Explicit labels support arbitrary program names, exam types and schemes.
    title = re.split(r"(?im)^\s*(?:date\s*(?:[|]|&\s*day)|exam date\s*[|])", text, maxsplit=1)[0]
    values = {}
    for field, label in (("name", r"exam(?:ination)? name"), ("kind", r"exam(?:ination)? type"),
                         ("semester", r"sem(?:ester)?")):
        found = {m.strip() for m in re.findall(r"(?im)^[ \t]*"+label+r"[ \t]*:[ \t]*([^|\r\n]+)$", title)}
        if len(found)>1:
            return None
        if found:
            values[field] = found.pop()
    if "name" in values or "kind" in values:
        if len(values)==3 and semester_number(values["semester"]):
            return values["name"], values["semester"], values["kind"]
        return None
    pattern = (r"\b([FST])\.?\s*Y\.?\s*Semester\s+(\d+|[IVXil1]+)\s*"
               r"(\([A-Za-z0-9 -]+\))?\s*(Internal|External)\s+Examination\b"
               r"(?:\s*\(?\s*(Regular\s*/\s*ATKT)\s*\)?)?")
    matches = list(re.finditer(pattern, title, re.I))
    if len(matches) != 1:
        return None
    level, roman, scheme, kind, category = matches[0].groups()
    if not roman.isdecimal():
        roman = roman.upper().replace("L","I").replace("1","I")
    if not semester_number(roman):
        return None
    name = f"{level.upper()}Y {scheme} Examination" if scheme else f"{level.upper()}Y Examination"
    return name, roman, kind.title() + (f" ({category})" if category else "")


def source_heading(rows):
    sources = rows.values_list("file__storage_key","file__sha256","page").distinct()
    headings = {page_heading(Path(settings.MEDIA_ROOT)/path, digest, page) for path,digest,page in sources}
    if len(headings)==1 and None not in headings:
        return dict(zip(("name","semester","kind"),headings.pop()))
    return {}
