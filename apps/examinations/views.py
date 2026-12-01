from apps.pdf_imports.automatic import reconcile_retry, summary, incomplete_for
from datetime import date

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from apps.pdf_imports.models import ImportBatch, ImportRow
from apps.students.forms import MultipleFiles, NamedChoice, PDFs
from apps.students.models import AcademicYear, ClassGroup, Enrollment, Subject
from apps.students.views import admin_only
from .imports import confirmed_exams, upload_timetable
from .models import Exclusion
from .readiness import candidate_warning, evidence_dates, import_warnings
from apps.seating.models import Arrangement, Revision
from apps.seating.services import discard_arrangement


def record_id(value):
    if not value.isascii() or not value.isdecimal() or len(value) > 19 or int(value) > 2**63 - 1:
        raise Http404
    return int(value)


class Upload(forms.Form):
    academic_year = NamedChoice(AcademicYear.objects.order_by("-label"), label="Academic year")
    pdf = PDFs(label="Choose PDFs", widget=MultipleFiles(attrs={"accept":"application/pdf,.pdf"}))


@admin_only
@require_http_methods(["GET","POST"])
def upload(request):
    form = Upload(request.POST if request.method == "POST" else None, request.FILES or None)
    retry=request.GET.get("retry")
    prior=get_object_or_404(ImportBatch,pk=retry,kind="timetable") if retry and retry.isdecimal() and len(retry)<=18 else None
    if request.GET.get("file") and (not prior or not request.GET["file"].isascii() or not request.GET["file"].isdigit() or len(request.GET["file"])>18 or not prior.importfile_set.filter(pk=request.GET["file"]).exists()):
        raise Http404
    if form.is_valid():
        try:
            if prior and prior.academic_year_id!=form.cleaned_data["academic_year"].pk:
                raise ValidationError("Select the same academic year as the original import.")
            batch = upload_timetable(request.user, form.cleaned_data["academic_year"], form.cleaned_data["pdf"])
            reconciled = reconcile_retry(prior, batch, request.GET.get("file")) if prior else True
            response = redirect("exams:summary", pk=batch.pk)
            if not reconciled:
                response["Location"] += "?unresolved=1"
            return response
        except ValidationError as exc:
            form.add_error(None, exc)
    from apps.pdf_imports.withdrawal import listed_files
    return render(request, "exams/upload.html", {"form": form, "files": listed_files("timetable")})


@admin_only
@require_GET
def import_summary(request, pk):
    batch=get_object_or_404(ImportBatch,pk=pk,kind="timetable")
    return render(request,"exams/summary.html",summary(batch))


def selected_day(request):
    raw = request.GET.get("date", "")
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise Http404 from None


@admin_only
@require_GET
def generate(request):
    day = selected_day(request)
    confirmed = confirmed_exams()
    exams = list(confirmed.filter(date=day).order_by("start","end","class_group__code","subject__name")) if day else []
    years={exam.academic_year_id for exam in exams}
    warnings=import_warnings(day,years,include_other_dated=True)
    for exam in exams:
        roster, reason = exam.candidate_roster()
        exam.blocked = candidate_warning(exam,reason) or ("Incomplete import" if incomplete_for(exam) else "")
        exam.appearing_count = None if exam.blocked else roster.exclude(pk__in=exam.exclusion_set.values("enrollment_id")).count()
    dates=set(confirmed.values_list("date",flat=True))|evidence_dates()|set(Arrangement.objects.values_list("date",flat=True))
    current=Revision.objects.filter(arrangement__date=day).order_by("-number").first() if day else None
    return render(request, "exams/generate.html", {"selected":day,"exams":exams,"warnings":warnings,
        "unallocated": current.placements.filter(status="unallocated").select_related("exam__class_group","exam__academic_year","exam__subject","enrollment").order_by("exam__start","exam_id","enrollment__roll") if current else [],
        "notice":request.session.pop("arrangement_notice",""),
        "can_continue":bool(exams) and not warnings and not any(e.blocked for e in exams),
        "current":current if current and not current.details.get("arrangement_deleted") else None,
        "dates":sorted(dates,reverse=True),
        "timings":list(dict.fromkeys((e.start,e.end) for e in exams))})


@admin_only
@require_http_methods(["POST"])
def discard(request):
    day=selected_day(request)
    get_object_or_404(Arrangement,date=day)
    if request.POST.get("confirm")!="delete":
        raise Http404
    try:
        discard_arrangement(request.user,day,record_id(request.POST.get("revision","")))
    except ValidationError as exc:
        from django.http import HttpResponse
        return HttpResponse(" ".join(exc.messages),status=409,content_type="text/plain")
    request.session["arrangement_notice"]="Arrangement deleted. Update the source data before generating a fresh arrangement."
    from django.urls import reverse
    return redirect(reverse("exams:generate")+"?date="+day.isoformat())


@admin_only
@require_http_methods(["GET", "POST"])
def exclusions(request):
    day = selected_day(request)
    exams = confirmed_exams().filter(date=day).order_by("start", "subject__name")
    if not day or not exams.exists():
        raise Http404
    groups = ClassGroup.objects.filter(pk__in=exams.values("class_group_id")).order_by("code")
    group = None
    papers = exams.none()
    paper = None
    group_id = request.GET.get("group", "")
    if group_id:
        group = get_object_or_404(groups, pk=record_id(group_id))
        papers = exams.filter(class_group=group)
        paper_id = request.GET.get("paper", "")
        if paper_id:
            paper = get_object_or_404(papers, pk=record_id(paper_id))
        elif len(papers) == 1:
            paper = papers[0]
    error = ""
    raw = None
    generation_token = ""
    if request.method == "POST" and request.POST.get("generation") in {"preview", "confirm"}:
        from apps.seating.generation import generate_day, prepare
        try:
            if request.POST["generation"] == "preview":
                plan = prepare(request.user, day)
                generation_token = signing.dumps([request.user.pk, plan["digest"]], salt="sa-generate-day")
            elif request.POST.get("final") != "yes":
                raise ValidationError("Confirm the exclusion preview before generating.")
            else:
                revision = generate_day(request.user, day, request.POST.get("generation_token", ""))
                unallocated = revision.placements.filter(status="unallocated").count()
                request.session["arrangement_notice"] = (
                    f"Draft generated: {revision.blocks.count()} blocks, {unallocated} unallocated. "
                    "The draft is visible only to Admin.")
                from django.urls import reverse
                return redirect("seating-preview", day=day.isoformat())
        except ValidationError as exc:
            error = " ".join(exc.messages)

    if request.method == "POST" and not request.POST.get("generation"):
        if not paper or paper.needs_candidate_mapping() or incomplete_for(paper):
            raise Http404
        raw = request.POST.get("rolls", "")
        rolls = {roll.strip() for roll in raw.split(",") if roll.strip()}
        try:
            with transaction.atomic():
                paper = papers.select_for_update().get(pk=paper.pk)
                prior = set(paper.exclusion_set.values_list("enrollment_id", flat=True))
                if signing.loads(request.POST.get("version", ""), salt="sa-exclusions") != [paper.pk, sorted(prior)]:
                    raise ValidationError("These exclusions changed. Check the current preview before saving.")
                eligible, reason = paper.candidate_roster()
                if reason:
                    raise ValidationError(reason)
                roster = eligible.filter(roll__in=rolls)
                found = {entry.roll:entry.pk for entry in roster}
                missing = rolls.difference(found)
                if missing:
                    raise ValidationError("Unknown active roll numbers: " + ", ".join(sorted(missing)))
                wanted = set(found.values())
                paper.exclusion_set.filter(enrollment_id__in=prior - wanted).delete()
                Exclusion.objects.bulk_create([Exclusion(exam=paper, enrollment_id=pk, actor=request.user)
                                               for pk in wanted - prior])
            return redirect(request.get_full_path())
        except signing.BadSignature:
            error = "Reload the paper before saving exclusions."
        except ValidationError as exc:
            error = " ".join(exc.messages)
    if paper and (paper.needs_candidate_mapping() or incomplete_for(paper)):
        error=paper.candidate_roster()[1] or "Incomplete import for this paper."
        paper=None
    saved = list(paper.exclusion_set.order_by("enrollment__roll").values_list("enrollment_id","enrollment__roll")) if paper else []
    return render(request, "exams/exclusions.html", {
        "selected":day, "groups":groups, "group":group, "papers":papers, "paper":paper,
        "rolls":raw if raw is not None else ", ".join(roll for _,roll in saved),
        "version":signing.dumps([paper.pk, sorted(pk for pk,_ in saved)], salt="sa-exclusions") if paper else "",
        "generation_token": generation_token, "preview":Exclusion.objects.filter(exam__in=exams).select_related("exam__class_group","exam__subject","enrollment")
            .order_by("exam__start","exam_id","enrollment__roll"), "error":error,
    })
