from apps.pdf_imports.staging import detect_year
from apps.pdf_imports.automatic import reconcile_retry, summary
from functools import wraps

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError, Q
from django.forms import modelform_factory
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.views import private
from apps.pdf_imports.models import ImportBatch, ImportRow
from .forms import ClassForm, StudentForm, SubjectForm, UploadForm
from .imports import start_import
from .models import AcademicYear, ClassGroup, Department, Enrollment, Stream, Student, StudentHistory, Subject


def admin_only(view):
    @private
    @wraps(view)
    def guarded(request, *args, **kwargs):
        request.user.require_admin()
        return view(request, *args, **kwargs)
    return guarded


@admin_only
@require_GET
def roster(request):
    rows = Enrollment.active().select_related("student", "class_group", "academic_year", "source")
    for param, field in (("year", "academic_year_id"), ("department", "class_group__department_id"), ("group", "class_group_id")):
        value = request.GET.get(param)
        if value:
            if not value.isascii() or not value.isdigit() or len(value) > 18:
                raise Http404
            rows = rows.filter(**{field: value})
    search = request.GET.get("q", "").strip()
    if search:
        rows = rows.filter(Q(student__name__icontains=search) | Q(roll__icontains=search))
    page = Paginator(rows.order_by("class_group__code", "roll", "pk"), 50).get_page(request.GET.get("page"))
    for row in page:
        source = row.source
        if source and source.file.withdrawn_at:
            source = row.support_rows.filter(file__withdrawn_at=None).order_by("-pk").first()
        row.subjects = (source.corrected or source.extracted).get("subjects", "") if source else ""
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "students/roster.html", dict(page=page, params=params.urlencode(),
        years=AcademicYear.objects.order_by("-label"), departments=Department.objects.order_by("name"),
        groups=ClassGroup.objects.order_by("code")))


@admin_only
@require_http_methods(["GET", "POST"])
def edit(request, pk=None):
    item = get_object_or_404(Enrollment.active(), pk=pk) if pk else None
    initial = dict(academic_year=item.academic_year_id, level=item.class_group.level, class_group=item.class_group_id,
                   roll=item.roll, name=item.student.name) if item else {}
    form = StudentForm(request.POST if request.method == "POST" else None, initial=initial)
    if item:
        form.fields["academic_year"].disabled = True
    if form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic():
                if pk:
                    item = get_object_or_404(Enrollment.active().select_for_update(), pk=pk)
                student = item.student if item else Student()
                student.name = data["name"]
                student.save()
                if item is None:
                    item = Enrollment(student=student, academic_year=data["academic_year"])
                item.class_group, item.roll = data["class_group"], data["roll"]
                item.full_clean()
                item.save()
            return redirect("students:roster")
        except ValidationError as error:
            form.add_error(None, " ".join(error.messages))
        except IntegrityError:
            form.add_error("roll", "This roll is already used in the selected class and academic year.")
    return render(request, "students/edit.html", {"form": form, "groups": ClassGroup.objects.select_related("department","stream")})


@admin_only
@require_http_methods(["GET", "POST"])
def remove(request, pk):
    with transaction.atomic():
        item = get_object_or_404(Enrollment.active().select_for_update(), pk=pk)
        if request.method == "POST":
            StudentHistory.objects.create(event="withdrawn", enrollment_key=item.pk, student_key=item.student_id,
                year_key=item.academic_year_id, academic_year=item.academic_year.label, name=item.student.name,
                roll=item.roll, class_code=item.class_group.code, level=item.class_group.level,
                department=item.class_group.department.name, stream=item.class_group.stream.name)
            return redirect("students:roster")
    return render(request, "students/remove.html", {"item": item})


CATALOG = {"years": (AcademicYear, "label", "Academic years"), "departments": (Department, "name", "Departments"),
           "streams": (Stream, "name", "Streams"), "classes": (ClassGroup, "code", "Classes"),
           "subjects": (Subject, "code", "Subjects")}


@admin_only
@require_http_methods(["GET", "POST"])
def setup(request, kind="years", pk=None):
    if kind not in CATALOG:
        raise Http404
    model, field, title = CATALOG[kind]
    obj = get_object_or_404(model, pk=pk) if pk else None
    factory = {ClassGroup: ClassForm, Subject: SubjectForm}.get(model) or modelform_factory(model, fields=[field])
    form = factory(request.POST if request.method == "POST" else None, instance=obj)
    if request.method == "POST" and request.POST.get("action") == "remove" and obj:
        try:
            obj.delete()
            return redirect("students:setup-kind", kind=kind)
        except ProtectedError:
            form.add_error(None, "This record is in use and must be retained.")
    elif form.is_valid():
        try:
            form.save()
            return redirect("students:setup-kind", kind=kind)
        except IntegrityError:
            form.add_error(None, "This value already exists.")
    return render(request, "students/setup.html", dict(kind=kind, title=title, obj=obj, form=form,
        sections=[(k, v[2]) for k,v in CATALOG.items()], entries=model.objects.order_by(field).values_list("pk", field)))


@admin_only
@require_http_methods(["GET", "POST"])
def upload(request):
    form = UploadForm(request.POST if request.method == "POST" else None, request.FILES or None)
    retry=request.GET.get("retry")
    prior=get_object_or_404(ImportBatch,pk=retry,kind="students") if retry and retry.isdecimal() and len(retry)<=18 else None
    if request.GET.get("file") and (not prior or not request.GET["file"].isascii() or not request.GET["file"].isdigit() or len(request.GET["file"])>18 or not prior.importfile_set.filter(pk=request.GET["file"]).exists()):
        raise Http404
    if form.is_valid():
        try:
            year=form.cleaned_data["academic_year"] or (prior.academic_year if prior else detect_year(form.cleaned_data["files"]))
            if prior and prior.academic_year_id!=year.pk:
                raise ValidationError("Select the same academic year as the original import.")
            batch = start_import(request.user, year, form.cleaned_data["files"], detect=not prior and not form.cleaned_data["academic_year"])
            reconciled = reconcile_retry(prior, batch, request.GET.get("file")) if prior else True
            response = redirect("students:summary", pk=batch.pk)
            if not reconciled:
                response["Location"] += "?unresolved=1"
            return response
        except ValidationError as error:
            form.add_error(None, " ".join(error.messages))
    from apps.pdf_imports.withdrawal import listed_files
    return render(request, "students/upload.html", {"form": form, "files": listed_files("students")})


@admin_only
@require_GET
def import_summary(request, pk):
    batch=get_object_or_404(ImportBatch,pk=pk,kind="students")
    return render(request,"students/summary.html",summary(batch))


