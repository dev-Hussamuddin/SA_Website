"""Local PDF processing. Unrecognized rows remain visible for manual review."""
import json
import re
import subprocess
from pathlib import Path

from django.core.exceptions import ValidationError
from pypdf import PdfReader
from pypdf.errors import PyPdfError


def ocr_words(path, number, scale=3):
    try:
        run = subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-File",
             str(Path(__file__).with_name("ocr.ps1")), "-Path", str(path.resolve()), "-Page", str(number), "-ScaleLimit", str(scale)],
            capture_output=True, check=True, timeout=60, encoding="utf-8",
        )
        words = json.loads(run.stdout.lstrip("\ufeff"))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise ValidationError(f"Windows OCR could not read page {number}. Check the installed OCR language and retry.") from exc
    return words


def ocr_text(path, number):
    words = ocr_words(path, number)
    lines = []
    for word in sorted(words, key=lambda w: w["y"]):
        if not lines or abs(lines[-1][0]["y"] - word["y"]) > max(4, lines[-1][0]["h"] * .55, word["h"] * .55):
            lines.append([])
        lines[-1].append(word)
    result = []
    for line in lines:
        previous = None
        text = ""
        for word in sorted(line, key=lambda w: w["x"]):
            if previous:
                gap = word["x"] - previous["x"] - previous["w"]
                text += "  " if gap > word["h"] else " "
            text += word["text"]
            previous = word
        result.append(text)
    return "\n".join(result)


def parse_page(text, codes, current_class):
    """Handle labeled tables, class headings, and simple roll/name lists."""
    aliases = {"roll": "roll", "roll no": "roll", "roll number": "roll", "roll no.": "roll",
               "student name": "name", "name": "name", "class": "class_code", "subjects": "subjects"}
    columns = []
    rows = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or re.fullmatch(r"page\s+\d+(?:\s+of\s+\d+)?", line, re.I):
            continue
        if re.fullmatch(r"(?:academic\s+year\s*[: -]?\s*)?20\d{2}\s*[-/\u2013\u2014]\s*(?:20)?\d{2}", line, re.I):
            continue
        cells = [cell.strip() for cell in re.split(r"\s*\|\s*|\t+| {2,}", line)]
        labels = [aliases.get(cell.casefold(), "") for cell in cells]
        if "roll" in labels and "name" in labels:
            columns = labels
            continue
        if re.search(r"\broll\s*(?:no\.?|number)?\s+(?:student\s+)?name\b", line, re.I):
            continue
        heading = re.sub(r"^class\s*[:\-]\s*", "", line, flags=re.I)
        from apps.pdf_imports.classes import class_key, registered_code
        if key := registered_code(heading, codes.values()) or class_key(heading):
            current_class = key
            continue
        if heading.casefold() in codes:
            current_class = codes[heading.casefold()]
            continue
        record = {"roll": "", "name": "", "class_code": current_class, "subjects": "", "raw": line}
        if columns and len(cells) == len(columns):
            record.update({key: value for key, value in zip(columns, cells) if key})
        else:
            parts = line.split(None, 1)
            if parts[0].casefold() in codes and len(parts) == 2:
                record["class_code"] = codes[parts[0].casefold()]
                parts = parts[1].split(None, 1)
            if len(parts) == 2 and any(c.isdigit() for c in parts[0]):
                record["roll"], record["name"] = parts
                tail = record["name"].rsplit(None, 1)
                if len(tail) == 2 and tail[-1].casefold() in codes:
                    record["name"], record["class_code"] = tail[0], codes[tail[1].casefold()]
        rows.append(record)
    return rows, current_class


def roster_page(text, codes):
    """Read column offsets from the roster itself, including wrapped name cells."""
    from apps.pdf_imports.classes import class_key, registered_code
    lines = text.splitlines()
    header = next((i for i, line in enumerate(lines)
                   if "ROLL" in line.upper() and "NAME OF THE STUDENT" in line.upper()), None)
    if header is None:
        return None
    label = lines[header].upper()
    name = label.index("NAME OF THE STUDENT")
    mother = label.find("MOTHER", name)
    if mother < 0:
        return None
    headings = {registered_code(line, codes.values()) or class_key(line) for line in lines[:header]} - {""}
    group = next(iter(headings)) if len(headings) == 1 else ""
    columns = [(m.start(), m.group().title()) for m in re.finditer(
        r"Major|Minor|Co-Curricular|Elective|VSC|SEC|AEC|OE|DSE|VEC|IKS", label, re.I)]
    rows = []
    for line in lines[header + 1:]:
        if re.search(r"\bprincipal\b|page\s+\d+\s+of", line, re.I):
            break
        # The name heading can be centred slightly right of its data.
        start = re.match(r"^\s*(\d+)\s+(?:/\s*)?", line)
        prefix = start[1] if start else line[:max(0,name-3)].strip()
        if re.fullmatch(r"[A-Za-z]{2}\d{4}", prefix) and not line[name:mother].strip():
            break
        if prefix and prefix.upper() not in ("NO", "NO."):
            rows.append(dict(roll=prefix if re.fullmatch(r"[A-Za-z0-9-]*\d[A-Za-z0-9-]*", prefix) else "",
                             name="", class_code=group, subjects={}, raw="Roster row"))
        if not rows:
            continue
        row = rows[-1]
        part = line[start.end() if start else max(0,name-3):mother].strip()
        if part:
            row["name"] = " ".join((row["name"] + " " + part).split())
        for i, (start, title) in enumerate(columns):
            value = line[start:columns[i+1][0] if i+1 < len(columns) else None].strip()
            if value:
                row["subjects"][title] = (row["subjects"].get(title, "") + " " + value).strip()
    return rows


def native_names(page, rows):
    """Use the PDF's positioned text runs to keep mother and subject columns separate."""
    runs = []
    def collect(text, cm, tm, font, size):
        if text.strip():
            runs.append((tm[4],tm[5]," ".join(text.split())))
    page.extract_text(visitor_text=collect)
    heading = next(((x,y) for x,y,t in runs if t.upper()=="NAME OF THE STUDENT"),None)
    if not heading:
        return
    nx,hy=heading
    anchors=sorted([(y,t) for x,y,t in runs if x<nx-12 and y<hy-12 and re.fullmatch(r"\d+",t)],reverse=True)
    if [t for _,t in anchors]!=[r["roll"] for r in rows]:
        return
    for i,((y,_),row) in enumerate(zip(anchors,rows)):
        bottom=anchors[i+1][0]+6 if i+1<len(anchors) else y-34
        pieces=sorted([(yy,x,t) for x,yy,t in runs if abs(x-nx)<12 and bottom<yy<=y+6 and t!="/"],
                      key=lambda part:(-part[0],part[1]))
        subject_heads=sorted((x,t) for x,yy,t in runs if abs(yy-hy)<5 and re.search(r"\b(major|minor|co-curricular|elective|vsc|sec|aec|oe|dse|vec|iks)\b",t,re.I))
        if subject_heads:
            subjects={}
            for j,(x,title) in enumerate(subject_heads):
                left=x-14
                right=subject_heads[j+1][0]-14 if j+1<len(subject_heads) else float("inf")
                spans=sorted([(yy,xx,t) for xx,yy,t in runs if left<=xx<right and bottom<yy<=y+7],
                             key=lambda part:(-part[0],part[1]))
                if spans:
                    subjects[title]=" ".join(t for _,_,t in spans)
            row["subjects"]=subjects
        if pieces:
            row["name"]=" ".join(t for _,_,t in pieces)


def auxiliary_page(text):
    return bool(re.search(r"regular lectures|t[ir]me\s*[- ]*table|room\s*no|hall.ticket|practical|monday.*tuesday",text,re.I|re.S)
                and not re.search(r"roll\s*(?:no|number)|name of the student",text,re.I))


def positioned_roster(words, codes):
    """Project OCR words onto fixed columns while retaining their page positions."""
    from statistics import median
    if not words:
        return None
    pitch=max(1,median(w["w"]/max(1,len(w["text"])) for w in words)*.8)
    lines=[]
    for word in sorted(words,key=lambda w:w["y"]):
        if not lines or word["y"]-lines[-1][0]["y"]>max(word["h"]*.6,4):
            lines.append([])
        lines[-1].append(word)
    projected=[]
    for line in lines:
        parts=""
        for w in sorted(line,key=lambda w:w["x"]):
            parts+=" "*max(int(w["x"]/pitch)-len(parts),1)+w["text"]
        projected.append(parts)
    return roster_page("\n".join(projected),codes)


def scan_pdf(path, class_codes):
    codes = {code.casefold(): code for code in class_codes}
    records, modes, current = [], set(), ""
    try:
        reader = PdfReader(path)
        if reader.is_encrypted or not 1 <= len(reader.pages) <= 100:
            raise ValidationError("Choose an unencrypted PDF containing 1–100 pages.")
        pages = [page.extract_text(extraction_mode="layout") or "" for page in reader.pages]
        from .curriculum import read_catalog, qualifications
        catalog=read_catalog(pages, codes.values())
        roster = [roster_page(text, codes) for text in pages]
        if any(rows is not None for rows in roster):
            for number, rows in enumerate(roster, 1):
                if rows is not None:
                    native_names(reader.pages[number-1],rows)
                    for row in rows:
                        row["curriculum"]=qualifications(row,catalog)
                    records.extend((number, row) for row in rows)
                elif not pages[number-1].strip() or re.search(r"roll\s*(?:no|number)",pages[number-1],re.I):
                    extra=reader.pages[number-1].extract_text()
                    if not extra:
                        words=ocr_words(path,number)
                        recovered=positioned_roster(words,codes)
                        if recovered is not None:
                            records.extend((number,row) for row in recovered)
                            continue
                        extra=" ".join(w["text"] for w in words)
                    if not auxiliary_page(extra):
                        more, _ = parse_page(extra,codes,"")
                        records.extend((number,row) for row in more if row["roll"])
                        if not any(row["roll"] for row in more):
                            records.append((number,dict(roll="",name="",class_code="",raw="Unrecognized page")))
            return "text", records
        for number, page in enumerate(reader.pages, 1):
            text = page.extract_text(extraction_mode="layout") or ""
            rows, next_class = parse_page(text, codes, current)
            if not any(row["roll"] for row in rows) and (page.images.keys() or not text.strip()):
                text = ocr_text(path, number)
                rows, next_class = parse_page(text, codes, current)
                if re.search(r"NAME OF THE STUDENT",text,re.I):
                    positioned=positioned_roster(ocr_words(path,number),codes)
                    if positioned is not None:
                        rows=positioned
                modes.add("scanned")
            else:
                modes.add("text")
            if auxiliary_page(text):
                continue
            current = next_class
            if not rows:
                rows = [dict(roll="", name="", class_code=current, subjects="", raw="Unreadable page")]
            records.extend((number, row) for row in rows)
    except (PyPdfError, ValueError, OSError, RecursionError) as exc:
        raise ValidationError("This file could not be read as a PDF.") from exc
    if not records:
        records=[(1,dict(roll="",name="",class_code="",raw="No student records identified"))]
    return ("hybrid" if len(modes) > 1 else modes.pop()), records
