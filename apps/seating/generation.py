"""Build and confirm one Admin-reviewed examination day."""
from collections import defaultdict
from hashlib import sha256
from itertools import groupby

from apps.students.rolls import roll_key
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import connection, transaction

from apps.classrooms.models import Classroom
from apps.examinations.imports import confirmed_exams
from apps.examinations.readiness import candidate_warning, import_warnings
from apps.students.models import AcademicYear
from .models import Arrangement, ArrangementYear, Block, Placement, Revision, RoomUse
from .services import record_revision
from . import policy


def prepare(actor, day, *, lock=False):
    actor.require_admin()
    query = confirmed_exams().filter(date=day).order_by("start", "class_group__code", "pk")
    if lock:
        list(AcademicYear.objects.select_for_update().order_by("pk").values_list("pk", flat=True))
        query = query.select_for_update()
    exams = list(query)
    years = sorted({e.academic_year_id for e in exams})
    errors = import_warnings(day, set(years), include_other_dated=True)
    if not exams:
        errors.append("No confirmed examinations for this date.")
    rooms = Classroom.objects.order_by("number")
    if lock:
        rooms = rooms.select_for_update()
    rooms = [room for room in rooms if room.can_allocate()]
    if not rooms:
        errors.append("No available classroom has a usable seating capacity.")
    latest = Revision.objects.filter(arrangement__date=day).order_by("-number").first()
    if latest and not latest.details.get("arrangement_deleted"):
        errors.append("Delete the current arrangement before generating a replacement.")
    entries, excluded, endings = [], [], {}
    facts = [day.isoformat(), latest.pk if latest else None,
             [(r.pk, r.number, r.floor, r.capacity) for r in rooms]]
    for exam in exams:
        roster, reason = exam.candidate_roster()
        if reason:
            errors.append(candidate_warning(exam, reason))
            continue
        omissions = set(exam.exclusion_set.values_list("enrollment_id", flat=True))
        facts.append((exam.pk, exam.academic_year_id, exam.class_group_id, exam.subject_id,
                      exam.start.isoformat(), exam.end.isoformat()))
        for member in sorted(roster, key=lambda member: roll_key(member.roll)):
            omitted = member.pk in omissions
            facts.append((exam.pk, member.pk, member.roll, omitted))
            if omitted:
                excluded.append((exam, member))
                continue
            if member.student_id in endings and endings[member.student_id] > exam.start:
                errors.append(f"{exam.class_group.code}: overlapping examinations for roll {member.roll}.")
            endings[member.student_id] = exam.end
            entries.append((exam, member))
    if not entries:
        errors.append("There are no appearing students for this date.")
    if errors:
        raise ValidationError(list(dict.fromkeys(errors)))
    digest = sha256(repr(facts).encode()).hexdigest()
    return dict(years=years, rooms=rooms, entries=entries, excluded=excluded, digest=digest,
                version=latest.number if latest else 0)


def write_day(revision, plan):
    busy_until, floors = {}, {}
    previous_rooms = defaultdict(set)
    prior = Revision.objects.filter(arrangement__date__lt=revision.arrangement.date).order_by(
        "-arrangement__date", "-number").first()
    if prior and revision.shuffle_using_history:
        for group, room in prior.placements.filter(status="allocated").values_list(
                "exam__class_group_id", "block__room_use__classroom_id"):
            previous_rooms[group].add(room)
    placements = [Placement(revision=revision, exam=e, enrollment=m, status="excluded") for e,m in plan["excluded"]]
    number = 0
    for start, session in groupby(plan["entries"], key=lambda pair: pair[0].start):
        waiting = list(session)
        rooms = [r for r in plan["rooms"] if r.pk not in busy_until or busy_until[r.pk] <= start]
        occupancy = {}

        def fill(room, limit):
            nonlocal number, waiting
            use, seats, groups = occupancy.get(room.pk, (None, 0, set()))
            for _ in range(limit):
                free = room.capacity - seats
                if not waiting or free <= 0:
                    break
                allowed = set(groups)
                for exam, _member in waiting:
                    if len(allowed) < revision.class_limit:
                        allowed.add(exam.class_group_id)
                eligible = [pair for pair in waiting if pair[0].class_group_id in allowed]
                if not eligible:
                    break
                size = policy.next_block_size(len(eligible), free, revision.preferred_size, revision.normal_max)
                batch = eligible[:size]
                if use is None:
                    use = RoomUse.objects.create(revision=revision, classroom=room, start=start)
                number += 1
                block = Block.objects.create(revision=revision, room_use=use, number=number)
                taken = {(e.pk, m.pk) for e,m in batch}
                waiting = [(e,m) for e,m in waiting if (e.pk,m.pk) not in taken]
                for exam, member in batch:
                    groups.add(exam.class_group_id)
                    floors.setdefault(exam.class_group_id, room.floor)
                    busy_until[room.pk] = max(busy_until.get(room.pk, exam.end), exam.end)
                    placements.append(Placement(revision=revision, exam=exam, enrollment=member, block=block, status="allocated"))
                seats += len(batch)
                occupancy[room.pk] = use, seats, groups

        unused = rooms.copy()
        while waiting and unused:
            group = waiting[0][0].class_group_id
            # Compare seats that can actually be used in the initial two blocks.
            # A room with extra physical benches beyond that limit has no advantage.
            classes = list(dict.fromkeys(exam.class_group_id for exam, member in waiting))[:revision.class_limit]
            demand = sum(exam.class_group_id in classes for exam, member in waiting)
            target = 0
            for _ in range(policy.INITIAL_ROOM_BLOCKS):
                target += policy.next_block_size(demand - target, demand - target,
                                                 revision.preferred_size, revision.normal_max)
            room = min(unused, key=lambda r: (
                -min(r.capacity, target),
                revision.prefer_same_floor and group in floors and floors[group] != r.floor,
                r.pk in previous_rooms[group], max(0, r.capacity - target), r.number))
            unused.remove(room)
            fill(room, policy.INITIAL_ROOM_BLOCKS)
        for room in rooms:
            if waiting:
                fill(room, policy.MAX_ROOM_BLOCKS - policy.INITIAL_ROOM_BLOCKS)
        placements.extend(Placement(revision=revision, exam=e, enrollment=m, status="unallocated",
                                    note="No remaining seat meets the classroom, timing and block limits.") for e,m in waiting)
    Placement.objects.bulk_create(placements)


@transaction.atomic
def generate_day(actor, day, token):
    actor.require_admin()
    if ArrangementYear._meta.db_table not in connection.introspection.table_names():
        raise ValidationError("Draft generation is waiting for the academic-year archive migration.")
    plan = prepare(actor, day, lock=True)
    try:
        confirmed = signing.loads(token, salt="sa-generate-day", max_age=3600)
    except signing.BadSignature:
        confirmed = None
    if confirmed != [actor.pk, plan["digest"]]:
        raise ValidationError("The preview changed or expired. Review the current exclusions before generating.")
    arrangement, _ = Arrangement.objects.get_or_create(date=day, defaults={"academic_year_id": plan["years"][0]})
    ArrangementYear.objects.bulk_create(
        [ArrangementYear(arrangement=arrangement, academic_year_id=year) for year in plan["years"]],
        ignore_conflicts=True)
    return record_revision(actor, arrangement, plan["version"], "generate", lambda revision: write_day(revision, plan),
                           details={"academic_year_ids":plan["years"]}, preferred_size=policy.STANDARD_BLOCK_SIZE,
                           normal_max=policy.MAX_BLOCK_SIZE, exceptional_max=policy.MAX_BLOCK_SIZE,
                           class_limit=policy.MAX_ROOM_CLASSES)
