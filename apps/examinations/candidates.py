"""Determine eligibility from annual enrollment and source-backed paper choices."""
from collections import defaultdict
import re

from django.db.models import Q

from apps.pdf_imports.models import ImportRow
from apps.students.curriculum import key
from apps.students.models import Enrollment


def candidates(exam):
    roster=Enrollment.active().filter(academic_year_id=exam.academic_year_id,class_group_id=exam.class_group_id)
    from .models import Exam
    peers=list(Exam.active().filter(academic_year_id=exam.academic_year_id,class_group_id=exam.class_group_id,
        date=exam.date,start__lt=exam.end,end__gt=exam.start).select_related("subject","source"))
    if exam.pk not in {paper.pk for paper in peers}:
        return roster.none(), "The timetable source has been withdrawn."
    if not roster.exists():
        return roster.none(),"No active class enrollment for this academic year"
    rows=ImportRow.objects.filter(file__withdrawn_at__isnull=True,file__batch__academic_year_id=exam.academic_year_id,
        file__batch__status="confirmed").filter(Q(status="verified")|Q(errors=["Duplicate"]))
    metadata={}
    for paper in peers:
        original=paper.source.extracted if paper.source_id and not paper.source.file.withdrawn_at else (rows.filter(supported_exam=paper).order_by("-pk").values_list("extracted",flat=True).first() or {})
        sem=original.get("semester")
        if not sem and paper.source_id:
            recent=rows.filter(file__batch__kind="timetable",extracted__group=original.get("group"),
                extracted__date=exam.date.isoformat(),extracted__start=original.get("start"),
                extracted__subject=original.get("subject")).order_by("-pk")
            sem=next((v.get("semester") for v in recent.values_list("extracted",flat=True) if v.get("semester")),None)
        raw=original.get("raw","")
        category=re.match(r"^\s*(CC|MAJOR|MINOR|ELECTIVE)\b",raw,re.I)
        metadata[paper.pk]=(key(paper.subject.name),str(sem) if sem else "",category[1].upper() if category else "")
    source={}
    for data in rows.filter(file__batch__kind="students",extracted__class_code=exam.class_group.code).order_by("pk").values_list("extracted",flat=True):
        source[(data.get("roll"),key(data.get("name","")))]=data
    if len(peers)==1 and not metadata[exam.pk][2]:
        name,sem,_=metadata[exam.pk]
        # A paper scheduled on its own may still belong to just one combination.
        # Use a class-wide roster only if the annual source shows no split.
        selections=[{key(title) for _,title in data.get("curriculum",{}).get(sem,[])}
                    for data in source.values()]
        evidenced=[name in options for options in selections if options]
        if not evidenced or all(evidenced) or not any(evidenced):
            return roster,""
    eligible=[]
    other_choices=0
    missing=defaultdict(int)
    for student in roster.select_related("student","source"):
        original=student.source.extracted if student.source_id and not student.source.file.withdrawn_at else {}
        data=source.get((student.roll,key(student.student.name)),original)
        assignments=data.get("subjects",{})
        direct={key(v) for v in assignments.values()} if isinstance(assignments,dict) else set()
        matches=set()
        for pk,(name,sem,category) in metadata.items():
            subjects={key(title) for _,title in data.get("curriculum",{}).get(sem,[])}
            if sem and (name in subjects or name in direct):
                matches.add(pk)
        if len(peers)==1 and not matches and metadata[exam.pk][1] and metadata[exam.pk][2]=="CC":
            if isinstance(assignments,dict) and any(key(k)=="cocurricular" and v for k,v in assignments.items()):
                other_choices+=1
                # This student has an explicit, different co-curricular course.
                continue
        if len(matches)!=1:
            reason=("timetable semester unavailable" if not all(sem for _,sem,_ in metadata.values()) else
                    "multiple matching papers" if matches else "no matching individual assignment or semester combination")
            missing[reason]+=1
        elif exam.pk in matches:
            eligible.append(student.pk)
    if missing:
        return roster.none(),"Candidate mapping required: "+", ".join(f"{count} with {reason}" for reason,count in missing.items())
    if other_choices:
        exam.candidate_note=f"{other_choices} assigned to other co-curricular courses with no paper in this session"
    return roster.filter(pk__in=eligible),""
