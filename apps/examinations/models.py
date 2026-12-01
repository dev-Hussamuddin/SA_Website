from django.core.exceptions import ValidationError
from django.db import models


class Exam(models.Model):
    @classmethod
    def active(cls):
        retained = cls.objects.filter(support_rows__isnull=False, support_rows__file__withdrawn_at__isnull=True)
        return cls.objects.filter(models.Q(source__file__withdrawn_at__isnull=True) | models.Q(pk__in=retained.values("pk")))

    academic_year = models.ForeignKey("students.AcademicYear", on_delete=models.PROTECT)
    date = models.DateField(db_index=True)
    start = models.TimeField()
    end = models.TimeField()
    class_group = models.ForeignKey("students.ClassGroup", on_delete=models.PROTECT)
    subject = models.ForeignKey("students.Subject", on_delete=models.PROTECT)
    source = models.ForeignKey("pdf_imports.ImportRow", null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(end__gt=models.F("start")), name="exam_positive_duration"),
            models.UniqueConstraint(fields=["academic_year", "date", "start", "class_group", "subject"], name="unique_scheduled_paper"),
        ]

    def clean(self):
        if self.source_id:
            self.source.validate_source("timetable", self.academic_year_id)
        if self.subject_id and self.class_group_id and not self.subject.classes.filter(pk=self.class_group_id).exists():
            raise ValidationError("Subject is not assigned to this class.")

    def candidate_roster(self):
        from .candidates import candidates
        return candidates(self)

    def needs_candidate_mapping(self):
        return bool(self.candidate_roster()[1])

    def appearing(self):
        from apps.pdf_imports.automatic import incomplete_for
        roster,reason=self.candidate_roster()
        if reason or incomplete_for(self):
            return roster.none()
        return roster.exclude(pk__in=self.exclusion_set.values("enrollment_id"))


class Exclusion(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.PROTECT)
    enrollment = models.ForeignKey("students.Enrollment", on_delete=models.PROTECT)
    actor = models.ForeignKey("accounts.Account", on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["exam", "enrollment"], name="unique_exam_exclusion")]

    def clean(self):
        if self.exam_id and self.enrollment_id and (
            self.exam.class_group_id != self.enrollment.class_group_id or self.exam.academic_year_id != self.enrollment.academic_year_id
        ):
            raise ValidationError("Enrollment must belong to the scheduled class and academic year.")
