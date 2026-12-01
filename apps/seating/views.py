from collections import Counter, defaultdict
from apps.students.rolls import roll_key
from django import forms
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from apps.publication.models import publish
from apps.students.views import admin_only
from .editing import TOOLS, EditForm, apply_edit
from .models import Arrangement
from .services import validate_revision


def current(day):
    arrangement = get_object_or_404(Arrangement, date=day)
    revision = arrangement.revisions.order_by("-number").first()
    if not revision or revision.details.get("arrangement_deleted"):
        raise Http404
    return revision


def summary(revision):
    rows = defaultdict(list)
    used, capacities = Counter(), {}
    statuses = Counter()
    periods = set()
    for p in revision.placements.select_related("enrollment", "exam__class_group", "exam__subject",
                                                "block__room_use__classroom").order_by("exam__start","block__number","enrollment__roll"):
        statuses[p.status] += 1
        periods.add((p.exam.start,p.exam.end))
        room = p.block.room_use.classroom if p.block_id else None
        key = (room.number if room else p.get_status_display(), p.block.number if room else None,
               p.exam.class_group.code,p.exam.subject.name,p.exam.start,p.exam.end,p.exam.academic_year_id)
        rows[key].append(p.enrollment.roll)
        if room:
            k = room.number,p.exam.start
            used[k] += 1
            capacities[k] = room.capacity
    for rolls in rows.values():
        rolls.sort(key=roll_key)
    return dict(rows=rows.items(),periods=sorted(periods),count=statuses["allocated"]+statuses["unallocated"],
                excluded=statuses["excluded"],unallocated=statuses["unallocated"],rooms=len({k[0] for k in used}),
                vacant=sum(capacities.values())-sum(used.values()),blocks=revision.blocks.count(),
                usage=[(room,t,n,capacities[room,t]) for (room,t),n in used.items()])


@admin_only
@require_http_methods(["GET","POST"])
def preview(request, day):
    from datetime import date
    try:
        day = date.fromisoformat(day)
    except ValueError:
        raise Http404
    revision = current(day)
    action = request.GET.get("tool","")
    if action and action not in TOOLS and action not in {"undo","redo","reset"}:
        raise Http404
    form = EditForm(revision,action,request.POST if request.method=="POST" else None) if action in TOOLS else None
    message = ""
    if request.method=="POST":
        try:
            if request.POST.get("revision")!=str(revision.pk):
                raise ValidationError("This draft changed. Reload the current preview.")
            if form is None or form.is_valid():
                apply_edit(request.user,revision,action,form.cleaned_data if form else {})
                return redirect(reverse("seating-preview",args=[day])+"?edit=1")
        except ValidationError as exc:
            message = " ".join(exc.messages)
    try:
        validate_revision(revision,final=True)
        validation = ""
    except ValidationError as exc:
        validation = " ".join(exc.messages)
    return render(request,"seating/preview.html",dict(revision=revision,day=day,edit=bool(action or request.GET.get("edit")),
        tool=action,label=TOOLS.get(action),tools=TOOLS.items(),form=form,error=message,validation=validation,**summary(revision)))


class ReportHeading(forms.Form):
    name = forms.CharField(label="Examination name", max_length=160)
    semester = forms.CharField(label="Semester", max_length=80)
    kind = forms.CharField(label="Examination type", max_length=120)


def initial_heading(revision):
    from apps.pdf_imports.models import ImportRow
    from apps.publication.headings import source_heading
    exam_ids = revision.placements.values("exam_id")
    rows = ImportRow.objects.filter(supported_exam_id__in=exam_ids, file__withdrawn_at=None)
    initial = source_heading(rows)
    if initial:
        return initial
    # Ask for fresh confirmation when retained timetable pages do not establish a heading.
    semesters = {str(value) for value in rows.values_list("extracted__semester",flat=True) if value and value != "null"}
    if semesters:
        initial["semester"] = ", ".join(sorted(semesters))
    return initial


@admin_only
@require_http_methods(["GET","POST"])
def confirm(request,day):
    from datetime import date
    try:
        day = date.fromisoformat(day)
    except ValueError:
        raise Http404
    revision = current(day)
    form = ReportHeading(request.POST if request.method=="POST" else None, initial=initial_heading(revision))
    error = ""
    try:
        if request.method=="POST":
            if request.POST.get("revision")!=str(revision.pk):
                raise ValidationError("The draft changed. Review the current revision.")
            if form.is_valid():
                publish(request.user,revision,report_heading=form.cleaned_data)
                return redirect(reverse("final")+"?date="+day.isoformat())
        validate_revision(revision,final=True)
    except ValidationError as exc:
        error = " ".join(exc.messages)
    return render(request,"seating/confirm.html",dict(day=day,revision=revision,error=error,form=form))
