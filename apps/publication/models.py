from apps.students.rolls import roll_key
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction

from apps.accounts.models import Role
from apps.seating.models import Arrangement, Revision
from apps.seating.services import lock_revision_rooms, validate_revision


class PublicationQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Published snapshots are immutable.")

    def delete(self):
        raise ValidationError("Published snapshots are immutable.")

    def active(self):
        withdrawn=Revision.objects.filter(arrangement_id=models.OuterRef("revision__arrangement_id"),
            number__gt=models.OuterRef("revision__number"),action="reset",details__arrangement_deleted=True)
        return self.filter(~models.Exists(withdrawn))

    def visible(self, actor, date):
        if not actor.is_active or actor.role not in (Role.ADMIN, Role.TEACHER):
            raise PermissionDenied
        history = self.filter(date=date).order_by("-id")
        if actor.role == Role.ADMIN:
            return history
        latest = Publication.objects.active().filter(date=date).order_by("-id").values("id")[:1]
        return history.filter(pk=models.Subquery(latest))

    def archive(self, actor, academic_year_id, date):
        actor.require_admin()
        return self.filter(models.Q(snapshot__academic_years__has_key=str(academic_year_id)) | (models.Q(snapshot__academic_year_id=academic_year_id) & ~models.Q(snapshot__has_key="academic_years")), date=date).order_by("-id")

    def reprint(self, actor, academic_year_id, date, publication_id):
        return self.archive(actor, academic_year_id, date).get(pk=publication_id).snapshot


class Publication(models.Model):
    date = models.DateField(db_index=True)
    revision = models.OneToOneField("seating.Revision", on_delete=models.PROTECT)
    publisher = models.ForeignKey("accounts.Account", on_delete=models.PROTECT)
    published_at = models.DateTimeField(auto_now_add=True)
    snapshot = models.JSONField()
    objects = PublicationQuerySet.as_manager()

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Published snapshots are immutable.")
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Published snapshots are immutable.")


@transaction.atomic
def publish(actor, revision, *, report_heading=None):
    actor.require_admin()
    from apps.students.models import AcademicYear
    years = dict(AcademicYear.objects.select_for_update().filter(pk__in=revision.academic_year_ids()).order_by("pk").values_list("pk", "label"))
    day = Arrangement.objects.select_for_update().get(pk=revision.arrangement_id)
    if revision.pk != day.revisions.order_by("-number").values_list("pk", flat=True).first():
        raise ValidationError("Only the current revision can be published.")
    if revision.details.get("arrangement_deleted"):
        raise ValidationError("Generate a fresh arrangement before publication.")
    existing = Publication.objects.filter(revision=revision).first()
    if existing:
        return existing
    catalog = lock_revision_rooms(revision)
    validate_revision(revision, final=True, catalog=catalog)
    rows = []
    placements = revision.placements.filter(status="allocated").select_related("block__room_use__classroom", "exam__class_group",
        "exam__subject", "enrollment__student").order_by("block__number", "enrollment__roll")
    for p in sorted(placements, key=lambda p: (p.block.number, p.exam_id, roll_key(p.enrollment.roll))):
        room = catalog[p.block.room_use.classroom_id]
        rows.append(dict(exam=p.exam_id, start=p.exam.start.isoformat(), end=p.exam.end.isoformat(),
                         academic_year_id=p.exam.academic_year_id, class_code=p.exam.class_group.code, subject=p.exam.subject.name, roll=p.enrollment.roll,
                         student_name=p.enrollment.student.name, capacity=room.capacity,
                         status=p.status, room=room.number if room else None, floor=room.floor if room else None,
                         block=p.block.number if room else None))
    return Publication.objects.create(date=day.date, revision=revision, publisher=actor, snapshot={
        "report_heading": dict(report_heading or {}),
        "date": day.date.isoformat(), "academic_year_id": day.academic_year_id, "academic_year": day.academic_year.label,
        "academic_years": {str(pk): label for pk, label in years.items()}, "revision": revision.number, "teachers_required": revision.blocks.count(),
        "placements": rows,
    })
