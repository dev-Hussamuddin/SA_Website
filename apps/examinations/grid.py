"""Locate ruled cells in a rendered timetable and assign OCR words by position."""
import os
import re
import shutil
import sys
import subprocess
from statistics import median
import tempfile
from pathlib import Path

from apps.pdf_imports.classes import class_key, registered_code


def clusters(values):
    runs = []
    for value in values:
        if not runs or value > runs[-1][-1] + 1:
            runs.append([])
        runs[-1].append(value)
    return [(run[0] + run[-1]) // 2 for run in runs]


def geometry(data):
    header = re.match(rb"P5\s+(\d+)\s+(\d+)\s+255\s", data)
    width, height = map(int, header.groups())
    pixels = data[header.end():]
    vertical = []
    for x in range(3, width-3):
        streak = 0
        for y in range(4, height-4, 4):
            pos = y*width+x
            if min(pixels[pos-3:pos+4]) < 212:
                streak += 4
                if streak >= height*.095:
                    vertical.append(x)
                    break
            else:
                streak = 0
    edges = clusters(vertical)
    columns = []
    for left, right in zip(edges, edges[1:]):
        if right-left < width*.048:
            continue
        probes = [left+(right-left)*i//20 for i in range(1,20)]
        horizontal = []
        for y in range(4, height-4):
            def follows_rule(slope):
                return sum(min(pixels[(y+round(slope*(x-left))+d)*width+x]
                               for d in (-1,0,1)) < 215 for x in probes) >= 18
            if y>9 and y<height-10 and any(follows_rule(k) for k in (0,.012,-.012,.023,-.023)):
                horizontal.append(y)
        boundaries = clusters(horizontal)
        if len(boundaries) >= 3:
            columns.append((left,right,boundaries))
    return width,height,columns


def word_lines(words):
    lines = []
    for x,y,h,token in sorted(words,key=lambda item:item[1]):
        if not lines or y-lines[-1][0] > max(3,h*.65):
            lines.append((y,[]))
        lines[-1][1].append((x,token))
    return [(y," ".join(token for _,token in sorted(line))) for y,line in lines]


def grid_records(data, words, codes, original=None):
    from .scanning import iso_date, times
    width,height,columns = geometry(data)
    if len(columns)<2 or not words:
        return None
    sx,sy = width/words[0]["pageWidth"],height/words[0]["pageHeight"]
    points=[((w["x"]+w["w"]/2)*sx,w["y"]*sy,w["h"]*sy,w["text"]) for w in words]
    def lines(left,right,top,bottom):
        return word_lines([p for p in points if left<p[0]<right and top<p[1]<bottom])
    def cell(col,i):
        left,right,ys=col
        return lines(left,right,ys[i],ys[i+1])
    def joined(items):
        return " ".join(t for _,t in items)
    first=columns[0][2]
    def align(col):
        left,right,edges=col
        shift=(left-columns[0][0])*.005
        top,head,bottom=(edge+shift for edge in (first[0],first[1],first[-1]))
        return left,right,[top,head,*[y for y in edges if head+5<y<bottom-5 and
            not any(left<x<right and abs(cy-y)<h*.35 for x,cy,h,_ in points)],bottom]
    columns=[align(col) for col in columns]
    headers=[joined(cell(col,0)) for col in columns]
    if original:
        for index,(left,right,edges) in enumerate(columns):
            candidates=[]
            for word in original:
                x=(word["x"]+word["w"]/2)*width/word["pageWidth"]
                y=word["y"]*height/word["pageHeight"]
                if left<x<right and edges[0]<y<edges[1]:
                    candidates.append((x,y,word["h"]*height/word["pageHeight"],word["text"]))
            heading=joined(word_lines(candidates))
            if registered_code(heading, codes) or class_key(heading):
                headers[index]=heading
    if not re.search(r"date",headers[0],re.I):
        return None
    from apps.students.curriculum import semester
    title=joined(lines(0,width,0,columns[0][2][0]))
    sem=semester(title)
    if original:
        header_words=[(w["x"],w["y"],w["h"],w["text"]) for w in original
                      if w["y"]*height/w["pageHeight"]<columns[0][2][0]]
        alternate=semester(joined(word_lines(header_words)))
        sem=None if sem and alternate and alternate!=sem else sem or alternate
    if not re.search(r"exam",title,re.I) or re.search(r"practical|hall.ticket|lecture",title,re.I):
        return []
    def class_heading(text):
        return registered_code(text, codes) or class_key(text)
    single=len(columns)==3 and "time" in headers[1].lower()
    group=""
    if single:
        for _,line in lines(0,width,0,columns[0][2][0]):
            if key:=class_heading(line):
                group=key
    def overlapping(col,y):
        return next((joined(cell(col,i)) for i in range(len(col[2])-1) if col[2][i]<=y<col[2][i+1]),"")
    records=[]
    categories=re.compile(r"^(?:AEC|VEC|IKS|OE|SEC|VSC|CC|Major|Minor)[ .:]*$",re.I)
    for j,col in enumerate(columns[2:] if single else columns[1:],2 if single else 1):
        code=group if single else class_heading(headers[j])
        for i in range(1,len(col[2])-1):
            y=(col[2][i]+col[2][i+1])/2
            date_cell=overlapping(columns[0],y)
            time_cell=overlapping(columns[1],y) if single else date_cell
            dates=re.findall(r"\b\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{4}\b",date_cell)
            day=iso_date(re.sub(r"\s","",dates[0])) if len(dates)==1 else ""
            time_cell=re.sub(r"(?<=\d)\(\)", "0", time_cell)
            interval=re.search(r"\d{1,2}\s*[:.]\s*\d{2}\s*[ap]m\s*(?:to|[-–])\s*\d{1,2}\s*[:.]\s*\d{2}\s*[ap]m",time_cell,re.I)
            start,end=times(re.sub(r"\s*([:.])\s*",r"\1",interval[0])) if interval else ("","")
            content=cell(col,i)
            if not content or re.fullmatch(r"[\s.\-—–_]+",joined(content)):
                continue
            chunks=[]
            previous=None
            for cy,line in content:
                if categories.fullmatch(re.sub(r"[^a-zA-Z]","",line)):
                    previous=None
                    continue
                if previous is None or (not single and cy-previous > max(15, median(h for x,yy,h,_ in points if col[0]<x<col[1])*2.1)):
                    chunks.append([])
                chunks[-1].append(line)
                previous=cy
            for chunk in chunks:
                discipline=""
                if single and len(chunk)>1 and len(chunk[0].split())<=3 and ":" not in chunk[0]:
                    # A printed discipline is a separate heading only when repeated in
                    # the paper title or followed by a clearly distinct named paper.
                    if not categories.fullmatch(content[0][1].strip()) and len(chunk[0].split())<=2:
                        discipline=chunk[0]
                        chunk=chunk[1:]
                subject=" ".join(chunk)
                if single and ":" in subject and len(subject.split(":",1)[0].split())<=2 and not discipline:
                    discipline,subject=(part.strip() for part in subject.split(":",1))
                alternatives = re.split(r"(?<=\w)\s*/\s*(?=[A-Za-z])",subject) if not single and re.match(r"^CC\b",joined(content),re.I) else re.split(r"(?<=\w)/\s+(?=[A-Za-z])",subject)
                for paper in alternatives:
                    record=dict(group=code,date=day,start=start,end=end,subject=paper,semester=sem,discipline=discipline,raw=joined(content))
                    if not single and len(alternatives)==1 and len(chunk)>1:
                        record["title_lines"]=chunk
                    records.append(record)
    for row in records:
        if re.search(r"[a-z][A-Z][a-z]|[A-Za-z]\d+[A-Za-z]",row["subject"]):
            row["uncertain"]=True
    return records


def renderer():
    """Resolve Poppler under the same environment as the Django worker."""
    configured = os.environ.get("SA_PDFTOPPM")
    local = Path(sys.prefix) / "poppler" / "bin" / "pdftoppm.exe"
    executable = configured or (local if local.is_file() else shutil.which("pdftoppm"))
    if not executable or not Path(executable).is_absolute() or not Path(executable).is_file():
        from django.core.exceptions import ValidationError
        raise ValidationError("Configure SA_PDFTOPPM with the full path to the installed Poppler pdftoppm executable.")
    return str(executable)


def read_grid(path,page,codes):
    from .ocr_match import combine
    from apps.students.scanning import ocr_words
    with tempfile.TemporaryDirectory() as directory:
        prefix=Path(directory)/"page"
        subprocess.run([renderer(),"-f",str(page),"-l",str(page),"-scale-to","1100","-gray","-singlefile",
                        str(path),str(prefix)],check=True,capture_output=True,timeout=45)
        data=prefix.with_suffix(".pgm").read_bytes()
        width,height,columns=geometry(data)
        if len(columns)<2:
            return None
        subprocess.run([renderer(),"-f",str(page),"-l",str(page),"-scale-to","2400","-singlefile","-png",
                        str(path),str(prefix)],check=True,capture_output=True,timeout=45)
        import cv2
        from .column_ocr import column_ocr
        import numpy as np
        image=cv2.imdecode(np.frombuffer(prefix.with_suffix(".png").read_bytes(),dtype=np.uint8),cv2.IMREAD_COLOR)
        words=column_ocr(image,columns,width,height)
        original=ocr_words(path,page)
        combined=combine(original,words,width,height,columns)
        return grid_records(data,combined,codes,original)
