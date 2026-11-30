from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.examinations.models import Exam
from apps.classrooms.models import Classroom
from .models import Arrangement, Revision


def lock_revision_rooms(revision):
    """Use one current catalog reading throughout draft validation and publication."""
    rooms = Classroom.objects.select_for_update().filter(
        pk__in=revision.rooms.values("classroom_id")
    ).order_by("pk")
    return {room.pk: room for room in rooms}


def preserve_legacy_capacity(room, capacity):
    """Fill a missing historical value before the first Admin capacity edit."""
    revisions = Revision.objects.select_for_update().filter(
        pk__in=Revision.objects.filter(rooms__classroom_id=room.pk).values("pk")
    ).order_by("pk")
    for revision in revisions:
        capacities = revision.details.setdefault("room_capacities", {})
        if str(room.pk) not in capacities:
            historical = capacity
            if hasattr(revision, "publication"):
                for row in revision.publication.snapshot.get("placements", []):
                    if row.get("room") == room.number and row.get("capacity") is not None:
                        historical = row["capacity"]
                        break
            capacities[str(room.pk)] = historical
            revision.save(update_fields=["details"])


def validate_revision(revision, *, final=False, catalog=None):
    """Check a whole proposed state before committing an edit or publishing it."""
    revision.full_clean()
    rooms = list(revision.rooms.select_related("classroom"))
    blocks = list(revision.blocks.select_related("room_use").order_by("number"))
    if [b.number for b in blocks] != list(range(1, len(blocks) + 1)):
        raise ValidationError("Day block numbers must be continuous from 1.")
    counts = defaultdict(int)
    occupancy = defaultdict(list)
    student_times = defaultdict(list)
    recorded = {}
    for placement in revision.placements.select_related("enrollment", "exam", "block__room_use", "revision__arrangement"):
        placement.clean()
        recorded[placement.exam_id, placement.enrollment_id] = placement.status
        if placement.status == "allocated":
            counts[placement.block_id] += 1
            occupancy[placement.block.room_use_id].append(placement.exam)
            student_times[placement.enrollment.student_id].append((placement.exam.start, placement.exam.end))
        elif final and placement.status == "unallocated":
            raise ValidationError("Resolve unallocated students before publication.")
    for times in student_times.values():
        times.sort()
        if any(current[0] < previous[1] for previous, current in zip(times, times[1:])):
            raise ValidationError("A student has overlapping seat reservations.")
    for block in blocks:
        block.clean()
        if counts[block.pk] > revision.exceptional_max or (final and not counts[block.pk]):
            raise ValidationError("Block exceeds its maximum or is empty at publication.")
    previous_end = {}
    for room in sorted(rooms, key=lambda r: (r.classroom_id, r.start)):
        if catalog is not None:
            room.classroom = catalog[room.classroom_id]
        room.clean()
        exams = occupancy[room.pk]
        if not exams:
            continue
        if room.unavailable or not room.classroom.can_allocate() or len(exams) > room.classroom.capacity:
            raise ValidationError("Room is unavailable or exceeds physical capacity.")
        if len({e.class_group_id for e in exams}) > revision.class_limit:
            raise ValidationError("Room exceeds the distinct class limit.")
        if room.classroom_id in previous_end and previous_end[room.classroom_id] > room.start:
            raise ValidationError("Room is occupied until its last examination ends.")
        previous_end[room.classroom_id] = max(e.end for e in exams)
    exams = Exam.objects.filter(date=revision.arrangement.date, academic_year=revision.arrangement.academic_year)
    if final or revision.action=="generate":
        from apps.examinations.readiness import candidate_warning, import_warnings
        warnings=import_warnings(revision.arrangement.date,{revision.arrangement.academic_year_id})
        if not exams.exists():
            warnings.append("No examinations are scheduled for the selected date and academic year.")
        for exam in exams:
            reason=candidate_warning(exam,exam.candidate_roster()[1])
            if reason:
                warnings.append(reason)
        if warnings:
            raise ValidationError(warnings)
    expected = set()
    for exam in exams:
        exam.clean()
        for enrollment_id in exam.appearing().values_list("pk", flat=True):
            expected.add((exam.pk, enrollment_id))
        excluded = exam.exclusion_set.values_list("enrollment_id", flat=True)
        if any(recorded.get((exam.pk, pk)) == "allocated" for pk in excluded):
            raise ValidationError("An excluded candidate cannot hold a seat.")
    appearing = {key for key, status in recorded.items() if status != "excluded"}
    if expected != appearing:
        raise ValidationError("Draft must account for all appearing students in the selected day's exams.")
    if final and not recorded:
        raise ValidationError("An empty arrangement cannot be published.")


@transaction.atomic
def record_revision(actor, arrangement, expected_number, action, write_state, *, details=None, **settings):
    """Trusted edit handlers write a complete new state inside this transaction."""
    actor.require_admin()
    arrangement = Arrangement.objects.select_for_update().get(pk=arrangement.pk)
    previous = arrangement.revisions.order_by("-number").first()
    if expected_number != (previous.number if previous else 0):
        raise ValidationError("The draft has changed. Reload before editing.")
    if details and "arrangement_deleted" in details:
        raise ValidationError("Use the confirmed deletion operation.")
    if previous and previous.details.get("arrangement_deleted"):
        if action!="generate":
            raise ValidationError("Generate a fresh arrangement before editing.")
        previous=None
    for field in ("preferred_size", "normal_max", "exceptional_max", "class_limit", "prefer_same_floor", "minimize_rooms", "shuffle_using_history"):
        if previous:
            settings.setdefault(field, getattr(previous, field))
    revision = Revision(arrangement=arrangement, based_on=previous, number=expected_number + 1,
                        actor=actor, action=action, details=details or {}, **settings)
    revision.full_clean()
    revision.save()
    write_state(revision)
    catalog = lock_revision_rooms(revision)
    validate_revision(revision, catalog=catalog)
    revision.details["room_capacities"] = {str(pk): room.capacity for pk, room in catalog.items()}
    revision.save(update_fields=["details"])
    return revision

@transaction.atomic
def discard_arrangement(actor, day, revision_id):
    actor.require_admin()
    arrangement=Arrangement.objects.select_for_update().get(date=day)
    current=arrangement.revisions.order_by("-number").first()
    if not current or current.pk!=revision_id or current.details.get("arrangement_deleted"):
        raise ValidationError("The arrangement changed. Reload before confirming deletion.")
    return Revision.objects.create(arrangement=arrangement,number=current.number+1,based_on=current,
        actor=actor,action="reset",details={"arrangement_deleted":True})
