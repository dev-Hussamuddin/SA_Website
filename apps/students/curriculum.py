"""Read semester columns and major/minor combinations from annual college lists."""
import re

from apps.pdf_imports.classes import class_key, registered_code


def key(text):
    return re.sub(r"[^a-z0-9]", "", text.casefold().replace("&","and").replace("defence","defense"))


def semester_number(token):
    token = token.upper()
    if token.isascii() and token.isdecimal():
        return int(token) if 0 < len(token) <= 3 and int(token) else None
    if not re.fullmatch(r"X{0,3}(?:IX|IV|V?I{0,3})", token) or not token:
        return None
    values = {"I": 1, "V": 5, "X": 10}
    return sum(-values[c] if i+1 < len(token) and values[c] < values[token[i+1]] else values[c]
               for i,c in enumerate(token))


def semester(text):
    match = re.search(r"\bsem(?:ester)?\s*[.:-]?\s*(\d+|[IVXil1]+)\b", text, re.I)
    if match:
        token = match[1]
        if not token.isdecimal():
            token = token.upper().replace("L","I").replace("1","I")
        return semester_number(token)


def read_catalog(pages, codes=()):
    catalog=[]
    for text in pages:
        if not re.search(r"SUBJECT\s+SEM",text,re.I):
            continue
        lines=text.splitlines()
        groups = {registered_code(line, codes) or class_key(line) for line in lines} - {""}
        cls = next(iter(groups)) if len(groups) == 1 else None
        active=[]
        for line in lines:
            markers=list(re.finditer(r"\bSEMESTER\s+(?:[IVX]+|\d+)\b",line,re.I))
            if len(markers)>=2:
                labels=re.split(r"\s{2,}",line[:markers[0].start()].strip())
                active=[]
                for i,m in enumerate(markers):
                    entry=dict(group=cls,major=labels[0] if len(labels)==2 else "",
                        minor=labels[1] if len(labels)==2 else "",semester=semester(m[0]),papers=[])
                    catalog.append(entry)
                    active.append((m.start(),markers[i+1].start() if i+1<len(markers) else None,entry))
                continue
            if "PRINCIPAL" in line.upper() or "PAGE " in line.upper():
                active=[]
            for start,end,entry in active:
                # Alignment can vary by one character between adjacent printed rows.
                cell=line[max(0,start-2):end-2 if end else None].strip()
                tag=re.match(r"(?:\d+\.\s*)?([A-Za-z][A-Za-z0-9 -]{0,17})\s*:\s*(.+)",cell)
                if tag:
                    entry["papers"].append([re.sub(r"^EELECTIVE$","ELECTIVE",tag[1].strip().upper()),tag[2].strip()])
                elif cell and entry["papers"]:
                    entry["papers"][-1][1]+=" "+cell
    return catalog


def qualifications(row,catalog):
    entries=[e for e in catalog if e["group"] and e["group"] in (row["class_code"], class_key(row["class_code"]))]
    labels={key(k):v for k,v in row["subjects"].items()}
    def resolve(role):
        value=next((key(v) for k,v in labels.items() if k.startswith(role)),"")
        options={key(e[role]) for e in entries if e[role]}
        if value in options:
            return value
        possible=[opt for opt in options if len(value)>=3 and opt.startswith(value)]
        return possible[0] if len(possible)==1 else None
    major,minor=resolve("major"),resolve("minor")
    result={}
    for e in entries:
        if e["major"] and (key(e["major"])!=major or key(e["minor"])!=minor):
            continue
        result.setdefault(str(e["semester"]),[]).extend(e["papers"])
    return result
