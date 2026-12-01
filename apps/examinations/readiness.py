"""Day-specific evidence from source imports and the verified candidate rosters."""
from datetime import date
from apps.pdf_imports.models import ImportRow
from .models import Exam


def pending_rows():
    resolved = set(ImportRow.objects.filter(file__withdrawn_at__isnull=True,corrected__has_key="resolves_row").values_list("corrected__resolves_row",flat=True))
    return ImportRow.objects.filter(file__withdrawn_at__isnull=True,status="rejected",file__batch__status="confirmed").exclude(
        errors=["Duplicate"]).exclude(errors=[]).exclude(pk__in=resolved).select_related("file__batch__academic_year")


def evidence_dates():
    dates=set(Exam.objects.exclude(pk__in=Exam.active()).values_list("date",flat=True))
    for data in pending_rows().filter(file__batch__kind="timetable").values_list("extracted",flat=True):
        try:
            dates.add(date.fromisoformat(data.get("date","")))
        except ValueError:
            continue
    return dates


def import_warnings(day, year_ids, *, include_other_dated=False):
    withdrawn = Exam.objects.filter(date=day).exclude(pk__in=Exam.active())
    if year_ids and not include_other_dated:
        withdrawn = withdrawn.filter(academic_year_id__in=year_ids)
    warnings = [f"{exam.academic_year.label} - {exam.class_group.code} - {exam.subject.name}: Required examination timetable data is missing. Upload the corresponding examination PDF."
                for exam in withdrawn.select_related("academic_year", "class_group", "subject")]
    from apps.students.models import Enrollment, StudentHistory
    scheduled = Exam.active().filter(date=day)
    if year_ids and not include_other_dated:
        scheduled = scheduled.filter(academic_year_id__in=year_ids)
    for year, group, label, code in scheduled.values_list("academic_year_id", "class_group_id", "academic_year__label", "class_group__code").distinct():
        missing = Enrollment.objects.filter(academic_year_id=year,class_group_id=group,source__file__withdrawn_at__isnull=False).exclude(pk__in=Enrollment.active()).exclude(pk__in=StudentHistory.objects.filter(event="withdrawn").values("enrollment_key")).count()
        if missing:
            warnings.append(f"{label} - {code}: Student data for {missing} previously imported students is missing. Upload the corresponding student list PDF.")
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
        if day and row.file.batch.kind=="students" and group and not Exam.active().filter(
                date=day,academic_year_id=row.file.batch.academic_year_id,class_group__code__iexact=group).exists():
            continue
        label=" - ".join(filter(None,[row.file.original_name,row.file.batch.academic_year.label,group,data.get("subject")]))
        message=" ".join(row.errors)
        if row.file.batch.kind=="timetable" and group and source_date:
            if not Exam.active().filter(academic_year_id=row.file.batch.academic_year_id,date=day,class_group__code__iexact=group).exists():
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
