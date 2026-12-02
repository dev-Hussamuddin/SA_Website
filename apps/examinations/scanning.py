"""Read timetable pages locally; preserve uncertain lines for the reviewer."""
from copy import copy
from datetime import datetime
import re
import subprocess

from django.core.exceptions import ValidationError
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from apps.pdf_imports.classes import registered_code
from apps.students.scanning import ocr_text


DATE = re.compile(r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{1,2}[- ](?:[A-Za-z]{3,9})[- ]\d{4})\b")
CLOCK = r"\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm)?"
RANGE = re.compile(rf"(?<!\w)({CLOCK})\s*(?:[-–—]|\bto\b)\s*({CLOCK})(?!\w)", re.I)
HEADERS = {"date": "date", "exam date": "date", "examination date": "date", "class": "group",
           "class / stream": "group", "class/stream": "group", "stream": "group", "subject": "subject",
           "paper": "subject", "examination paper": "subject", "time": "time", "timing": "time",
           "start": "start", "end": "end", "start time": "start", "end time": "end"}


def iso_date(value):
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y",
                "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%B-%Y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def clock(value):
    value = value.strip().upper().replace(".", ":").replace(" ", "")
    for fmt in ("%I:%M%p", "%I%p", "%H:%M"):
        try:
            return datetime.strptime(value, fmt).strftime("%H:%M")
        except ValueError:
            continue
    return ""


def times(value):
    match = RANGE.fullmatch(value.strip())
    if not match:
        return "", ""
    left, right = (part.strip().upper() for part in match.groups())
    # V4 prints the common meridiem once, e.g. 3:30 - 5:30 PM.
    if right.endswith(("AM", "PM")) and not left.endswith(("AM", "PM")):
        left += right[-2:]
    elif left.endswith(("AM", "PM")) and not right.endswith(("AM", "PM")):
        return "", ""
    return clock(left), clock(right)


def norm(value):
    return " ".join(value.casefold().split())


class TableReader:
    def __init__(self, codes):
        self.codes = {norm(code):code for code in codes}
        self.columns = []
        self.date = ""
        self.heading = False

    def parse(self, text):
        rows = []
        for raw in text.splitlines():
            if not raw.strip() or re.fullmatch(r"\s*page\s+\d+(?:\s+of\s+\d+)?\s*", raw, re.I):
                continue
            cells = [cell.strip() for cell in re.split(r"\s*\|\s*|\t+| {2,}", raw.strip())]
            keys = [HEADERS.get(norm(c), registered_code(c, self.codes.values())) for c in cells]
            if ("date" in keys or "time" in keys or "start" in keys) and (
                "subject" in keys or any(c in self.codes.values() for c in keys)
            ):
                self.columns = keys
                if not self.heading:
                    self.date = ""
                self.heading = False
                continue
            dates = DATE.findall(raw)
            if len(dates) == 1 and re.fullmatch(r"(?:exam(?:ination)?\s+date|date)?\s*[:\-]?\s*"+re.escape(dates[0]), raw.strip(), re.I):
                self.date, self.heading = iso_date(dates[0]), True
                continue
            self.heading = False
            if (len(cells) + 1 == len(self.columns) and self.columns[0] == "date"
                    and not dates and self.date):
                cells.insert(0, "")
            if self.columns and len(cells) == len(self.columns):
                fields = dict(zip(self.columns, cells))
                if fields.get("date"):
                    self.date = iso_date(fields["date"])
                start, end = times(fields.get("time", ""))
                base = dict(date=self.date, start=clock(fields.get("start","")) or start,
                            end=clock(fields.get("end","")) or end, raw=raw.strip())
                matrix = [code for code in self.columns if code in self.codes.values()]
                if matrix:
                    for code in matrix:
                        if fields[code] and fields[code] not in ("-", "—"):
                            rows.append(dict(base, group=code, subject=fields[code]))
                else:
                    rows.append(dict(base, group=fields.get("group",""), subject=fields.get("subject","")))
                continue
            # Text/OCR without reliable column boundaries. Recognize only explicit tokens.
            line = raw.strip()
            if dates:
                self.date = iso_date(dates[0]) if len(dates) == 1 else ""
                for token in dates:
                    line = line.replace(token, " ")
            ranges = list(RANGE.finditer(line))
            start, end = times(ranges[0][0]) if len(ranges) == 1 else ("", "")
            line = RANGE.sub(" ", line)
            if not ranges:
                # An isolated clock cannot establish which endpoint was lost in scanning.
                line = re.sub(r"\b\d{1,2}[:.]\d{2}(?:\s*[ap]m)?\b", " ", line, flags=re.I)
            matches = [(code, m) for code in self.codes.values()
                       if (m := re.search(r"(?<!\w)"+re.escape(code)+r"(?!\w)", line, re.I))]
            group, subject = "", ""
            if len(matches) == 1:
                group, m = matches[0]
                subject = (line[:m.start()]+" "+line[m.end():]).strip(" |:\t-")
                subject = " ".join(subject.split())
            if not dates and not ranges and not matches:
                self.date = ""
            rows.append(dict(date=self.date, group=group, subject=subject, start=start, end=end, raw=raw.strip()))
        return rows


def scan_timetable(path, codes):
    reader = TableReader(codes)
    records, modes = [], set()
    try:
        pdf = PdfReader(path)
        if pdf.is_encrypted or not 1 <= len(pdf.pages) <= 100:
            raise ValidationError("Choose an unencrypted timetable PDF with 1–100 pages.")
        for page_no, page in enumerate(pdf.pages, 1):
            native = page.extract_text(extraction_mode="layout") or ""
            native_rows = []
            if page.images.keys() or not native.strip():
                from .grid import read_grid
                try:
                    grid = read_grid(path,page_no,codes)
                except (OSError, subprocess.SubprocessError) as exc:
                    raise ValidationError("The local timetable PDF renderer is unavailable.") from exc
                if grid is not None:
                    modes.add("scanned")
                    if native.strip():
                        modes.add("text")
                    records.extend((page_no,row) for row in grid or [dict(raw="No theory exams recognized.")])
                    continue
            # OCR the entire rendered page when it includes raster content, including mixed pages.
            if page.images.keys() or not native.strip():
                text = ocr_text(path, page_no)
                modes.add("scanned")
                if native.strip():
                    modes.add("text")
                    native_rows = copy(reader).parse(native)
                if not text.strip():
                    text = native
            else:
                text = native
                modes.add("text")
            if re.search(r"hall.ticket.{0,40}distribution|regular lectures|practical exam",text,re.I):
                records.append((page_no,dict(raw="This page does not describe theory examinations.")))
                continue
            from apps.students.curriculum import semester
            headings=[line for line in text.splitlines() if semester(line) and not DATE.search(line) and "|" not in line]
            semesters={semester(line) for line in headings}
            rows = reader.parse("\n".join(line for line in text.splitlines() if line not in headings
                and not re.match(r"^\s*exam(?:ination)? (?:name|type)\s*:", line, re.I)))
            if native_rows:
                # Keep digital rows missed by OCR. Differences go through the same duplicate review.
                keys = {tuple(norm(row[k]) for k in ("date","group","subject","start","end")) for row in rows}
                for row in native_rows:
                    key = tuple(norm(row[k]) for k in ("date","group","subject","start","end"))
                    if key not in keys and row["group"] and row["subject"]:
                        rows.append(row)
            if not rows:
                rows = [dict(raw="No examination rows recognized on this page.", date="", group="", subject="", start="", end="")]
            for row in rows:
                row["semester"]=next(iter(semesters)) if len(semesters)==1 else None
            records.extend((page_no, row) for row in rows)
    except (PyPdfError, ValueError, OSError, RecursionError) as exc:
        raise ValidationError("Unable to read this timetable PDF.") from exc
    return ("hybrid" if len(modes) > 1 else modes.pop()), records
