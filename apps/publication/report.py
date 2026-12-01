"""Print a published SA snapshot in the college's eight-column format."""
from collections import defaultdict
from datetime import date, time, timedelta, timezone
from io import BytesIO
from itertools import groupby
import re
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, Table, TableStyle


HEADERS = ("Room No.", "Block No.", "Class", "Subject", "Time", "Roll Nos.", "Total", "Grand Total")
PAGE_W, PAGE_H = landscape(A4)
MARGIN = 32
WIDTH = PAGE_W - 2 * MARGIN
COL_WIDTHS = [WIDTH * fraction for fraction in (.063, .063, .125, .20, .145, .287, .055, .062)]
IST = timezone(timedelta(hours=5, minutes=30))
MISSING = "Not recorded"


def roll_parts(roll):
    match = re.fullmatch(r"(.*?)([0-9]+)", roll)
    if not match:
        return (roll, -1), None
    prefix, digits = match.groups()
    return (prefix, len(digits) if digits.startswith("0") and len(digits)>1 else 0), int(digits)


def roll_groups(rolls):
    series = defaultdict(list)
    for roll in rolls:
        (prefix, width), number = roll_parts(roll)
        series[prefix].append((roll, number, width))
    for prefix in sorted(series):
        entries = sorted(series[prefix], key=lambda e: (-1 if e[1] is None else e[1],e[0]))
        runs = []
        for roll, number, width in entries:
            if runs:
                first, last, prior, pad = runs[-1]
                # A padded series may cross 099 -> 100, but never 009 -> 10.
                if (number is not None and prior is not None and number == prior + 1
                        and roll == prefix + str(number).zfill(pad)):
                    runs[-1] = (first, roll, number, pad)
                    continue
            runs.append((roll, roll, number, width))
        text = ", ".join(first if first == last else f"{first}–{last}" for first,last,_,_ in runs)
        yield text, len(entries)


def clock(value):
    return time.fromisoformat(value).strftime("%I:%M %p").lstrip("0").lower() if value else MISSING


def block_rows(placements):
    groups = defaultdict(lambda: defaultdict(list))
    for p in placements:
        if p.get("status","allocated") != "allocated":
            continue
        key = (p["block"], str(p["room"]))
        paper = (p["class_code"], p.get("academic_year_id") or 0, p.get("subject") or MISSING,
                 p.get("start") or "", p.get("end") or "", p.get("exam") or 0)
        groups[key][paper].append(p["roll"])
    for (block, room), papers in sorted(groups.items()):
        rows = []
        for paper, rolls in sorted(papers.items()):
            cls, _, subject, start, end, _ = paper
            timing = f"{clock(start)} to {clock(end)}" if start and end else MISSING
            for text, count in roll_groups(rolls):
                rows.append((room,str(block),cls,subject,timing,text,str(count),paper))
        yield rows


def cell(text, *, bold=False, size=10):
    style = ParagraphStyle("cell",fontName="Times-Bold" if bold else "Times-Roman",
                           fontSize=size,leading=size+2,alignment=TA_CENTER,splitLongWords=True)
    return Paragraph(escape(str(text)),style)


def grid(values, spans=()):
    table = Table(values,colWidths=COL_WIDTHS)
    table.setStyle(TableStyle([("GRID",(0,0),(-1,-1),.55,colors.black),
        ("VALIGN",(0,0),(-1,-1),"MIDDLE"),("ALIGN",(0,0),(-1,-1),"CENTER"),
        ("LEFTPADDING",(0,0),(-1,-1),4),("RIGHTPADDING",(0,0),(-1,-1),4),
        ("TOPPADDING",(0,0),(-1,-1),5),("BOTTOMPADDING",(0,0),(-1,-1),5),*spans]))
    return table


def block_table(rows, total, last):
    values = [[cell(v) for v in r[:7]] + [cell(total if last else "")] for r in rows]
    spans = []
    def merge(col, start, end):
        if end > start:
            spans.append(("SPAN",(col,start),(col,end)))
    for col in (0,1,7):
        merge(col,0,len(rows)-1)
    # Keep distinct papers and years distinct even when their displayed titles match.
    for col, key in ((2,lambda r:r[7][:2]), (3,lambda r:r[7]), (4,lambda r:r[7][3:5])):
        pos = 0
        for _, same in groupby(rows,key):
            length = sum(1 for _ in same)
            merge(col,pos,pos+length-1)
            pos += length
    return grid(values,spans)


def render_publication(publication):
    snapshot = publication.snapshot
    day = date.fromisoformat(snapshot.get("date") or publication.date.isoformat())
    issued = publication.published_at.astimezone(IST).date()
    heading = snapshot.get("report_heading",{})
    out = BytesIO()
    canvas = Canvas(out,pagesize=(PAGE_W,PAGE_H),pageCompression=1,invariant=1)
    canvas.setTitle(f"Seating Arrangement - {day:%d-%m-%Y}")
    def draw(flow, y, width=WIDTH, left=MARGIN):
        _,height = flow.wrap(width,PAGE_H)
        flow.drawOn(canvas,left,y-height)
        return y-height
    def page_header():
        canvas.setFont("Times-Roman",10)
        canvas.drawRightString(PAGE_W-MARGIN,PAGE_H-MARGIN,issued.strftime("%d/%m/%Y"))
        y = PAGE_H-MARGIN+4
        for text,size in (("Royal College of Arts, Science & Commerce",14),("(Autonomous)",12),
                          (heading.get("name") or f"Examination: {MISSING}",12),
                          (f"Semester: {heading.get('semester') or MISSING}   |   {heading.get('kind') or 'Examination type: '+MISSING}   |   {day:%B %Y}",11),
                          ("Seating Arrangement",13),(day.strftime("%d-%m-%Y %A"),12)):
            y=draw(cell(text,bold=True,size=size),y,WIDTH-144,MARGIN+72)-2
        return draw(grid([[cell(h,bold=True) for h in HEADERS]]),y-5)
    top = y = page_header()
    for rows in block_rows(snapshot["placements"]):
        total = sum(int(r[6]) for r in rows)
        while rows:
            table = block_table(rows,total,True)
            height = table.wrap(WIDTH,PAGE_H)[1]
            if height > y-MARGIN and y != top:
                canvas.showPage()
                top = y = page_header()
                continue
            take = len(rows)
            while table.wrap(WIDTH,PAGE_H)[1] > y-MARGIN and take>1:
                take -= 1
                table = block_table(rows[:take],total,False)
            if table.wrap(WIDTH,PAGE_H)[1] > y-MARGIN:
                raise ValueError("A single report row exceeds one printable page.")
            y=draw(table,y)
            rows=rows[take:]
            if rows:
                canvas.showPage()
                top = y = page_header()
    canvas.save()
    return out.getvalue()
