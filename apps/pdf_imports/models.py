from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class ImportBatch(models.Model):
    kind = models.CharField(max_length=12, choices=[("students", "Students"), ("timetable", "Timetable")])
    academic_year = models.ForeignKey("students.AcademicYear", on_delete=models.PROTECT)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=12, default="uploaded", choices=[(s, s) for s in ("uploaded", "processing", "review", "confirmed", "failed")])
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="+", null=True, blank=True, on_delete=models.PROTECT)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=(models.Q(status="confirmed", confirmed_at__isnull=False, confirmed_by__isnull=False)
                       | (~models.Q(status="confirmed") & models.Q(confirmed_at__isnull=True, confirmed_by__isnull=True))),
            name="import_confirmation_complete",
        )]


class ImportFile(models.Model):
    batch = models.ForeignKey(ImportBatch, on_delete=models.PROTECT)
    original_name = models.CharField(max_length=255)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    withdrawn_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    cleanup_pending = models.BooleanField(default=False)
    storage_key = models.CharField(max_length=512)
    sha256 = models.CharField(max_length=64, db_index=True)
    format = models.CharField(max_length=12, default="unknown", choices=[(s, s) for s in ("unknown", "text", "scanned", "hybrid")])


class ImportRow(models.Model):
    file = models.ForeignKey(ImportFile, on_delete=models.PROTECT)
    supported_enrollment = models.ForeignKey("students.Enrollment", null=True, blank=True, related_name="support_rows", on_delete=models.PROTECT)
    supported_exam = models.ForeignKey("examinations.Exam", null=True, blank=True, related_name="support_rows", on_delete=models.PROTECT)
    page = models.PositiveIntegerField()
    extracted = models.JSONField()
    corrected = models.JSONField(default=dict, blank=True)
    errors = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=12, default="pending", choices=[(s, s) for s in ("pending", "verified", "rejected")])
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    def clean(self):
        if self.page is not None and self.page < 1:
            raise ValidationError("Source page numbers start at one.")
        if self.status != "pending" and (not self.reviewed_by_id or not self.reviewed_at):
            raise ValidationError("A review decision needs its reviewer and time.")
        if self.status == "verified" and self.errors:
            raise ValidationError("Resolve validation errors before verifying the row.")

    def validate_source(self, kind, year_id):
        batch = self.file.batch
        if self.status != "verified" or batch.status != "confirmed":
            raise ValidationError("The source row and import must be confirmed.")
        if batch.kind != kind or batch.academic_year_id != year_id:
            raise ValidationError("The source import type or academic year does not match.")
