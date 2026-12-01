from django.core.exceptions import ValidationError
from django.db import models


class Arrangement(models.Model):
    date = models.DateField(unique=True)
    academic_year = models.ForeignKey("students.AcademicYear", on_delete=models.PROTECT)


class ArrangementYear(models.Model):
    arrangement = models.ForeignKey(Arrangement, on_delete=models.PROTECT, related_name="year_memberships")
    academic_year = models.ForeignKey("students.AcademicYear", on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["arrangement", "academic_year"], name="unique_arrangement_year")]


class Revision(models.Model):
    def academic_year_ids(self):
        return self.details.get("academic_year_ids", [self.arrangement.academic_year_id])


    arrangement = models.ForeignKey(Arrangement, related_name="revisions", on_delete=models.PROTECT)
    number = models.PositiveIntegerField()
    based_on = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT)
    actor = models.ForeignKey("accounts.Account", on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=24, choices=[(s, s) for s in (
        "generate", "move_students", "move_blocks", "swap_students", "swap_blocks", "split", "merge",
        "exclude", "restore", "change_room", "room_unavailable", "undo", "redo", "reset",
    )])
    details = models.JSONField(default=dict, blank=True)
    preferred_size = models.PositiveSmallIntegerField(default=30)
    normal_max = models.PositiveSmallIntegerField(default=35)
    exceptional_max = models.PositiveSmallIntegerField(default=36)
    class_limit = models.PositiveSmallIntegerField(default=2)
    prefer_same_floor = models.BooleanField(default=True)
    minimize_rooms = models.BooleanField(default=True)
    shuffle_using_history = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["arrangement", "number"], name="unique_day_revision"),
            models.CheckConstraint(condition=models.Q(preferred_size__gte=1, preferred_size__lte=models.F("normal_max"),
                normal_max__lte=models.F("exceptional_max"), exceptional_max__lte=36, class_limit__range=(1, 2)),
                name="valid_allocation_limits"),
        ]


class RoomUse(models.Model):
    revision = models.ForeignKey(Revision, related_name="rooms", on_delete=models.PROTECT)
    classroom = models.ForeignKey("classrooms.Classroom", on_delete=models.PROTECT)
    start = models.TimeField()
    unavailable = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["revision", "classroom", "start"], name="unique_room_start")]

    def clean(self):
        if self.classroom_id and self.classroom.number.strip() == "106":
            raise ValidationError("Room 106 cannot participate in seating.")


class Block(models.Model):
    revision = models.ForeignKey(Revision, related_name="blocks", on_delete=models.PROTECT)
    room_use = models.ForeignKey(RoomUse, related_name="blocks", on_delete=models.PROTECT)
    number = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["revision", "number"], name="unique_revision_block"),
            models.CheckConstraint(condition=models.Q(number__gte=1), name="positive_block_number"),
        ]

    def clean(self):
        if self.room_use_id and self.room_use.revision_id != self.revision_id:
            raise ValidationError("Block and room must belong to the same revision.")


class Placement(models.Model):
    revision = models.ForeignKey(Revision, related_name="placements", on_delete=models.PROTECT)
    exam = models.ForeignKey("examinations.Exam", on_delete=models.PROTECT)
    enrollment = models.ForeignKey("students.Enrollment", on_delete=models.PROTECT)
    status = models.CharField(max_length=12, choices=[(s, s) for s in ("allocated", "unallocated", "excluded")])
    block = models.ForeignKey(Block, null=True, blank=True, related_name="placements", on_delete=models.PROTECT)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["revision", "exam", "enrollment"], name="one_placement_per_exam"),
            models.CheckConstraint(condition=(models.Q(status="allocated", block__isnull=False)
                | models.Q(status__in=["excluded", "unallocated"], block__isnull=True)), name="seat_only_if_allocated"),
        ]

    def clean(self):
        if self.exam_id and self.enrollment_id and (
            self.exam.class_group_id != self.enrollment.class_group_id or self.exam.academic_year_id != self.enrollment.academic_year_id
        ):
            raise ValidationError("Student does not belong to the scheduled class and year.")
        if self.exam_id and self.revision_id and (
            self.exam.date != self.revision.arrangement.date or self.exam.academic_year_id not in self.revision.academic_year_ids()
        ):
            raise ValidationError("Exam falls outside the selected day or academic year.")
        if self.block_id and (self.block.revision_id != self.revision_id or self.block.room_use.start != self.exam.start):
            raise ValidationError("Block must match the revision and exam start.")
