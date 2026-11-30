"""Compare two local readings of the same physical line without generating replacement words."""
import re
from functools import lru_cache
from difflib import SequenceMatcher


@lru_cache(maxsize=1)
def dictionary():
    from spellchecker import SpellChecker
    return SpellChecker().word_frequency


def quality(text):
    tokens=re.findall(r"[A-Za-z0-9]+",text)
    return sum(len(t) for t in tokens if len(t)>1 and t.casefold() not in dictionary()
               and not t.isdigit() and not t.isupper()) + sum(5 for c in text if ord(c)>255)


def choose(first,second):
    if not first:
        return second.strip()
    if not second:
        return first.strip()
    second=re.sub(r"(?<=[a-z])(?=[A-Z])"," ",second)
    # Word segmentation from the other OCR reading can repair fused words.
    if re.fullmatch(r"[A-Za-z &()]+",first) and re.search(r"accounting|finance|management|science",first,re.I):
        if quality(first)<=quality(second):
            return first
    roman=lambda t:re.sub(r"[ .-]","",t.casefold()).replace("1","i")
    if roman(first)==roman(second) and second.rstrip(".").endswith("I"):
        return re.sub(r"[1lI]\.?$", "I",first)
    if first.replace(" ","").casefold()==second.replace(" ","").casefold():
        return min((second,first),key=lambda t:(quality(t),-len(t.split())))
    if re.search(r"\d[:.]\d",second):
        if re.search(r"[ap]m\s*to\s*\d{1,2}[:.]\d{2}\s*[ap]m",second,re.I):
            return re.sub(r"(?<=m)\s*to\s*(?=\d)"," to ",second,flags=re.I)
    if SequenceMatcher(None,first.casefold(),second.casefold()).ratio()<.4:
        return first
    a,b=quality(first),quality(second)
    if a!=b:
        return first if a<b else second
    if "&" in second and "&" not in first:
        return second
    return first


def combine(words, alternative, width,height,columns):
    from .grid import word_lines
    def points(items):
        return [((w["x"]+w["w"]/2)*width/w["pageWidth"],w["y"]*height/w["pageHeight"],
                 w["h"]*height/w["pageHeight"],w["text"]) for w in items]
    win,other=points(words),points(alternative)
    top,bottom=columns[0][2][0],columns[0][2][-1]
    regions=[(0,width,0,top)]+[(l,r,top,bottom) for l,r,_ in columns]
    result=[]
    for l,r,t,b in regions:
        segment=[p for p in win if l<p[0]<r and t<p[1]<b]
        lines=word_lines(segment)
        from apps.pdf_imports.classes import class_key
        header_end=columns[0][2][1]+(l-columns[0][0])*.005
        exact_header=(t==top and class_key(" ".join(value for cy,value in lines if cy<header_end)))
        used=set()
        for x,y,h,second in other:
            if not (l<x<r and t<y<b) or not second.strip():
                continue
            near=[(abs(cy-y),i) for i,(cy,_) in enumerate(lines) if abs(cy-y)<max(3,h*.61) and i not in used]
            if near:
                _,i=min(near)
                used.add(i)
                value=lines[i][1] if exact_header and y<header_end else choose(lines[i][1],second)
            elif len(second.strip())>1 and bool(re.search('[a-zA-Z]',second)):
                value=second.strip()
            else:
                continue
            result.append(dict(x=x,y=y,w=0,h=h,text=value,pageWidth=width,pageHeight=height))
        for i,(cy,value) in enumerate(lines):
            if i not in used:
                result.append(dict(x=(l+r)/2,y=cy,w=0,h=8,text=value,pageWidth=width,pageHeight=height))
    return result
