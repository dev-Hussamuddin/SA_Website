"""Day-specific evidence from source imports and the verified candidate rosters."""
from datetime import date
from apps.pdf_imports.models import ImportRow
from .models import Exam


def pending_rows():
    resolved = set(ImportRow.objects.filter(corrected__has_key="resolves_row").values_list("corrected__resolves_row",flat=True))
    return ImportRow.objects.filter(status="rejected",file__batch__status="confirmed").exclude(
        errors=["Duplicate"]).exclude(errors=[]).exclude(pk__in=resolved).select_related("file__batch__academic_year")


def evidence_dates():
    dates=set()
    for data in pending_rows().filter(file__batch__kind="timetable").values_list("extracted",flat=True):
        try:
            dates.add(date.fromisoformat(data.get("date","")))
        except ValueError:
            continue
    return dates


def import_warnings(day, year_ids, *, include_other_dated=False):
    warnings=[]
    for row in pending_rows():
        data=row.extracted
        raw=data.get("date")
        try:
            source_date=date.fromisoformat(raw or "")
        except ValueError:
            source_date=None
        if source_date and source_date!=day:
            continue
        if year_ids and row.file.batch.academic_year_id not in year_ids and not (include_other_dated and source_date==day and day):
            continue
        group=data.get("group") or data.get("class_code")
        if day and row.file.batch.kind=="students" and group and not Exam.objects.filter(
                date=day,academic_year_id=row.file.batch.academic_year_id,class_group__code__iexact=group).exists():
            continue
        label=" - ".join(filter(None,[row.file.original_name,row.file.batch.academic_year.label,group,data.get("subject")]))
        message=" ".join(row.errors)
        if row.file.batch.kind=="timetable" and group and source_date:
            if not Exam.objects.filter(academic_year_id=row.file.batch.academic_year_id,date=day,class_group__code__iexact=group).exists():
                message=f"Expected examination timetable for {group} is missing. Please upload the corresponding examination PDF. "+message
            if not data.get("start") or not data.get("end"):
                message+=f" Examination timing for {group} is missing."
        warnings.append(f"{label}: {message}")
    return list(dict.fromkeys(warnings))


def candidate_warning(exam, reason):
    if reason.startswith("No active class enrollment"):
        return f"Student data for {exam.class_group.code} is missing. Please upload the corresponding student list PDF."
    if reason:
        return f"Student-to-subject mapping could not be resolved for {exam.subject.name}. {reason}"
    return ""
