"""Validate and persist an upload under the academic-year lock."""
from collections import Counter
from datetime import date, time
from hashlib import sha256
import re
import unicodedata

from django.core.exceptions import ValidationError
from django.db import DataError, IntegrityError, transaction
from django.utils import timezone

from apps.examinations.models import Exam
from apps.students.models import AcademicYear, ClassGroup, Enrollment, Student, Subject
from .classes import class_key
from .models import ImportBatch, ImportRow


def normalized(value):
    return " ".join(value.casefold().split())


def name_key(value):
    value = unicodedata.normalize("NFC", value).casefold()
    return " ".join(value.translate(str.maketrans({"’": "'", "‐": "-", "‑": "-", ".": " "})).split())


def save_student(batch, row, group):
    data = row.extracted
    roll, name = (data.get(key, "").strip() for key in ("roll", "name"))
    if not roll or len(roll)>32 or not name or len(name)>200 or not any(c.isalpha() for c in name):
        raise ValidationError("A reliable student name and roll number are required.")
    prior = Enrollment.objects.filter(academic_year=batch.academic_year,class_group=group,roll=roll).select_related("student").first()
    if prior:
        if name_key(prior.student.name)!=name_key(name):
            raise ValidationError(f"{group.code} roll {roll} already has a different student name. Verify the original roster before correcting the enrollment.")
        restored = bool(prior.source_id and prior.source.file.withdrawn_at and not Enrollment.active().filter(pk=prior.pk).exists())
        row.supported_enrollment = prior
        row.save(update_fields=["supported_enrollment"])
        return restored
    student=Student.objects.create(name=name)
    row.supported_enrollment = Enrollment.objects.create(student=student,academic_year=batch.academic_year,class_group=group,roll=roll,source=row)
    row.save(update_fields=["supported_enrollment"])
    return True


def save_exam(batch,row,group):
    data=row.extracted
    try:
        day=date.fromisoformat(data["date"])
        start,end=(time.fromisoformat(data[key]) for key in ("start","end"))
        if start.tzinfo or end.tzinfo or start>=end:
            raise ValueError
    except (KeyError,ValueError):
        raise ValidationError("The examination date or time range could not be verified.")
    name=" ".join(data.get("subject","").split())
    if not name or len(name)>150 or not any(c.isalpha() for c in name):
        raise ValidationError("The paper title is missing or unreadable.")
    matches=[s for s in Subject.objects.all() if normalized(name) in (normalized(s.name),normalized(s.code))]
    assigned=[s for s in matches if s.classes.filter(pk=group.pk).exists()]
    matches=assigned or matches
    if len(matches)>1:
        raise ValidationError("The paper matches multiple registered subjects.")
    if matches:
        subject=matches[0]
    else:
        if data.get("uncertain") or re.search(r"[A-Za-z]\d+[A-Za-z]|\d[A-Za-z]\d",name):
            raise ValidationError("OCR could not verify the paper title.")
        code="PDF-"+sha256(normalized(name).encode()).hexdigest()[:40]
        subject=Subject.objects.create(code=code,name=name)
    subject.classes.add(group)
    lookup=dict(academic_year=batch.academic_year,class_group=group,subject=subject,date=day,start=start)
    prior=Exam.objects.filter(**lookup).first()
    if prior:
        if prior.end!=end:
            raise ValidationError("A previously saved paper has a different end time.")
        restored = bool(prior.source_id and prior.source.file.withdrawn_at and not Exam.active().filter(pk=prior.pk).exists())
        row.supported_exam = prior
        row.save(update_fields=["supported_exam"])
        return restored
    row.supported_exam = Exam.objects.create(**lookup,end=end,source=row)
    row.save(update_fields=["supported_exam"])
    return True


@transaction.atomic
def finish(batch,actor):
    actor.require_admin()
    AcademicYear.objects.select_for_update().get(pk=batch.academic_year_id)
    batch=ImportBatch.objects.select_for_update().get(pk=batch.pk)
    if batch.status!="review":
        return
    groups=list(ClassGroup.objects.all())
    rows=list(ImportRow.objects.filter(file__batch=batch).order_by("pk"))
    batch.confirmed_at=timezone.now()
    batch.confirmed_by=actor
    batch.status="confirmed"
    batch.save()
    for row in rows:
        key=row.extracted.get("class_code" if batch.kind=="students" else "group","")
        matches=[g for g in groups if key and (g.code.casefold()==key.casefold() or
                 (class_key(key) and class_key(g.code)==class_key(key)))]
        try:
            with transaction.atomic():
                if row.extracted.get("file_error"):
                    raise ValidationError(row.extracted["file_error"])
                if len(matches)!=1:
                    if not matches and key:
                        raise ValidationError(f"Class {key} is not registered. Verify its Academic setup record and retry.")
                    raise ValidationError("Unable to identify one registered class.")
                row.status="verified"
                row.reviewed_by=actor
                row.reviewed_at=batch.confirmed_at
                row.save()
                created=(save_student if batch.kind=="students" else save_exam)(batch,row,matches[0])
                if not created:
                    row.status="rejected"
                    row.errors=["Duplicate"]
                    row.save()
        except (ValidationError, DataError, IntegrityError) as exc:
            row.status="rejected"
            row.reviewed_by=actor
            row.reviewed_at=batch.confirmed_at
            row.errors=exc.messages if isinstance(exc,ValidationError) else ["A database constraint prevented saving this record."]
            row.save()


def summary(batch):
    rows=list(ImportRow.objects.filter(file__batch=batch).select_related("file").order_by("pk"))
    counts=Counter("saved" if r.status=="verified" else "duplicates" if r.errors==["Duplicate"] else "errors" for r in rows)
    return dict(batch=batch,total=len(rows),saved=counts["saved"],duplicates=counts["duplicates"],
                issues=[r for r in rows if r.status!="verified" and r.errors!=["Duplicate"]],
                classes=sorted({r.extracted.get("class_code") or r.extracted.get("group") for r in rows}-{None,""}),
                dates=sorted({r.extracted.get("date") for r in rows}-{None,""}))


@transaction.atomic
def reconcile_retry(previous, current, file_id=None):
    """A clean replacement must cover every old saved identity before clearing a failure."""
    if previous.kind!=current.kind or previous.academic_year_id!=current.academic_year_id or current.pk<=previous.pk:
        return
    original=ImportRow.objects.filter(file__batch=previous)
    if file_id:
        original=original.filter(file_id=file_id)
    old=list(original.select_related("file"))
    if not old:
        return
    new=list(ImportRow.objects.filter(file__batch=current).select_related("file"))
    if not new or any(r.status!="verified" and r.errors!=["Duplicate"] for r in new):
        return
    fields=("class_code","roll","name") if current.kind=="students" else ("date","group","subject","start","end")
    def identity(row):
        return tuple(normalized(row.extracted.get(k,"")) for k in fields)
    by_key={identity(row):row for row in new}
    saved={identity(r) for r in old if r.status=="verified" or r.errors==["Duplicate"]}
    if not saved.issubset(by_key):
        return
    available=[r for key,r in by_key.items() if key not in saved]
    issues=[r for r in old if r.status=="rejected" and r.errors!=["Duplicate"]]
    if len(issues)==1 and issues[0].extracted.get("file_error") and len({r.file_id for r in new})==1:
        new[0].corrected={"resolves_row":issues[0].pk}
        new[0].save(update_fields=["corrected"])
        return True
    if len(available)!=len(issues):
        return
    # An explicit retry may fix previously unreadable fields. Relate replacements
    # to a unique source page and identity, never by row order alone.
    decisions=[]
    for prior in issues:
        anchors=("roll","class_code") if current.kind=="students" else ("group","date","start","subject")
        if not (prior.extracted.get("roll") or prior.extracted.get("name") or prior.extracted.get("subject") or
                all(prior.extracted.get(k) for k in ("group","date","start"))):
            return
        matches=[r for r in available if r.page==prior.page and
                 (r.file.original_name==prior.file.original_name or len({o.file_id for o in old})==1)
                 and all(not prior.extracted.get(k) or not r.extracted.get(k) or
                         normalized(prior.extracted[k])==normalized(r.extracted[k])
                         for k in anchors if k!="subject" or not prior.extracted.get("uncertain"))]
        if len(matches)!=1:
            return
        decisions.append((prior,matches[0]))
        available.remove(matches[0])
    for prior,replacement in decisions:
        replacement.corrected={"resolves_row":prior.pk}
        replacement.save(update_fields=["corrected"])
    return True


def incomplete_for(exam):
    """Resolve a prior failure only when a later valid upload identifies the same row."""
    rows=ImportRow.objects.filter(file__withdrawn_at__isnull=True,file__batch__academic_year_id=exam.academic_year_id,status="rejected").select_related("file__batch")
    for row in rows:
        if row.errors==["Duplicate"] or not row.errors:
            continue
        data=row.extracted
        group=data.get("group") or data.get("class_code")
        if group and class_key(group) and class_key(group)!=class_key(exam.class_group.code):
            continue
        if data.get("date") and re.fullmatch(r"\d{4}-\d{2}-\d{2}",data["date"]) and data["date"]!=exam.date.isoformat():
            continue
        if ImportRow.objects.filter(file__withdrawn_at__isnull=True,file__batch__academic_year_id=exam.academic_year_id,corrected__resolves_row=row.pk).exists():
            continue
        return True
    return False
