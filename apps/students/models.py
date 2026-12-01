from django.db import models


class AcademicYear(models.Model):
    label = models.CharField(max_length=32, unique=True)


class Stream(models.Model):
    name = models.CharField(max_length=100, unique=True)


class Department(models.Model):
    name = models.CharField(max_length=100, unique=True)


class ClassGroup(models.Model):
    code = models.CharField(max_length=40, unique=True)
    department = models.ForeignKey(Department, on_delete=models.PROTECT)
    stream = models.ForeignKey(Stream, on_delete=models.PROTECT)
    level = models.CharField(max_length=2, choices=[(x, x) for x in ("FY", "SY", "TY")])

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(level__in=["FY", "SY", "TY"]), name="valid_class_level")]


class Subject(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    classes = models.ManyToManyField(ClassGroup, related_name="subjects")


class Student(models.Model):
    name = models.CharField(max_length=200)


class StudentHistory(models.Model):
    """Append-only enrollment facts, independent of mutable catalog records."""
    enrollment_key = models.BigIntegerField(db_index=True)
    student_key = models.BigIntegerField()
    year_key = models.BigIntegerField(db_index=True)
    academic_year = models.CharField(max_length=32)
    name = models.CharField(max_length=200)
    roll = models.CharField(max_length=32)
    class_code = models.CharField(max_length=40)
    level = models.CharField(max_length=2)
    department = models.CharField(max_length=100)
    stream = models.CharField(max_length=100)
    event = models.CharField(max_length=16)
    recorded_at = models.DateTimeField(db_default=models.functions.Now())

    @classmethod
    def for_year(cls, actor, year_id):
        actor.require_admin()
        return cls.objects.filter(year_key=year_id).order_by("enrollment_key", "pk")


class Enrollment(models.Model):
    @classmethod
    def active(cls):
        return cls.objects.filter(models.Q(source__file__withdrawn_at__isnull=True) | models.Q(pk__in=cls.objects.filter(support_rows__file__withdrawn_at__isnull=True, support_rows__isnull=False).values("pk"))).exclude(pk__in=StudentHistory.objects.filter(event="withdrawn").values("enrollment_key"))

    student = models.ForeignKey(Student, on_delete=models.PROTECT)
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.PROTECT)
    class_group = models.ForeignKey(ClassGroup, on_delete=models.PROTECT)
    roll = models.CharField(max_length=32)
    source = models.ForeignKey("pdf_imports.ImportRow", null=True, blank=True, on_delete=models.PROTECT)

    def clean(self):
        if self.source_id:
            self.source.validate_source("students", self.academic_year_id)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["academic_year", "class_group", "roll"], name="unique_class_year_roll"),
            models.UniqueConstraint(fields=["academic_year", "class_group", "student"], name="unique_student_class_year"),
        ]
