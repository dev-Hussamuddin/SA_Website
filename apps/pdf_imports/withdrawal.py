from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from apps.students.models import AcademicYear
from apps.students.views import admin_only
from .models import ImportFile, ImportRow


def listed_files(kind):
    return ImportFile.objects.filter(batch__kind=kind).filter(
        Q(withdrawn_at=None) | Q(cleanup_pending=True)
    ).select_related("batch__academic_year").order_by("-pk")


def cleanup(pk):
    file = ImportFile.objects.get(pk=pk)
    if not file.withdrawn_at or not file.cleanup_pending:
        return
    root = Path(settings.MEDIA_ROOT).resolve()
    folder = "student-imports" if file.batch.kind == "students" else "timetable-imports"
    path = (root / file.storage_key).resolve()
    if path.parent != root / folder or path.suffix.lower() != ".pdf":
        return
    if ImportFile.objects.filter(storage_key=file.storage_key, withdrawn_at=None).exists():
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return
    ImportFile.objects.filter(pk=pk).update(cleanup_pending=False)


@transaction.atomic
def withdraw(actor, file):
    actor.require_admin()
    AcademicYear.objects.select_for_update().get(pk=file.batch.academic_year_id)
    file = ImportFile.objects.select_for_update().get(pk=file.pk)
    if not file.withdrawn_at:
        # An unlinked legacy duplicate might be the only remaining evidence
        # for a record in the selected file. Keep it active until resolved.
        field = "supported_enrollment" if file.batch.kind == "students" else "supported_exam"
        unknown = ImportRow.objects.filter(file__batch__academic_year=file.batch.academic_year,
            file__batch__kind=file.batch.kind, file__withdrawn_at=None, errors=["Duplicate"],
            **{field + "__isnull": True}).exclude(file=file).select_related("file").first()
        if unknown:
            raise ValidationError(f"Cannot delete this PDF while a duplicate in {unknown.file.original_name} has an unresolved source.")
        file.withdrawn_at = timezone.now()
        file.withdrawn_by = actor
        file.cleanup_pending = True
        file.save(update_fields=["withdrawn_at", "withdrawn_by", "cleanup_pending"])
    transaction.on_commit(lambda: cleanup(file.pk))


@admin_only
@require_http_methods(["GET", "POST"])
def delete_pdf(request, pk, kind):
    file = get_object_or_404(listed_files(kind), pk=pk)
    student = kind == "students"
    upload = "students:upload" if student else "exams:upload"
    error = ""
    if request.method == "POST":
        if request.POST.get("confirm") != "delete":
            raise Http404
        try:
            withdraw(request.user, file)
            return redirect(upload)
        except ValidationError as exc:
            error = " ".join(exc.messages)
    return render(request, "imports/delete.html", {
        "file": file, "upload": upload, "error": error,
        "base": "students/base.html" if student else "exams/base.html",
    }, status=409 if error else 200)
