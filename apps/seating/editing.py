"""Validated full-state draft revisions for the V4 preview editor."""
from apps.students.rolls import roll_key
from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from apps.classrooms.models import Classroom
from apps.examinations.models import Exam, Exclusion
from apps.students.models import AcademicYear
from .models import Arrangement, Block, Placement, RoomUse
from .services import record_revision

TOOLS = {
    "move_students": "Move students", "move_blocks": "Move block",
    "swap_students": "Swap students", "swap_blocks": "Swap blocks",
    "split": "Split block", "merge": "Merge blocks", "exclude": "Exclude students",
    "restore": "Restore students", "change_room": "Change room",
    "room_unavailable": "Mark room unavailable",
}


class EditForm(forms.Form):
    def __init__(self, revision, action, data=None):
        super().__init__(data)
        blocks = [(b.number, f"Block {b.number} · Room {b.room_use.classroom.number} · {b.room_use.start:%H:%M}")
                  for b in revision.blocks.select_related("room_use__classroom").order_by("number")]
        rooms = [(r.pk, f"{r.number} · {r.floor}") for r in Classroom.objects.filter(available=True).order_by("number")
                 if r.can_allocate() and r.pk not in revision.details.get("unavailable_rooms", [])]
        seats = revision.placements.select_related("enrollment", "exam__class_group", "exam__subject", "block").order_by(
            "exam__start", "exam_id", "enrollment__roll")
        def choice(name, label, options, required=True):
            self.fields[name] = forms.TypedChoiceField(label=label, choices=[("", "Select")] + options,
                                                       coerce=int, required=required, empty_value=None)
        def students(name, label, statuses):
            options = [(p.pk, f"{p.exam.class_group.code} · {p.exam.subject.name} · {p.exam.start:%H:%M} · {p.enrollment.roll}")
                       for p in sorted(seats, key=lambda p: (p.exam.start, p.exam_id, roll_key(p.enrollment.roll))) if p.status in statuses]
            self.fields[name] = forms.TypedMultipleChoiceField(label=label, choices=options, coerce=int)
        if action in {"move_students", "swap_students", "split", "exclude", "restore"}:
            statuses = {"excluded"} if action == "restore" else {"allocated"} if action in {"split","swap_students"} else {"allocated","unallocated"}
            students("students", "Roll numbers", statuses)
        if action == "swap_students":
            students("others", "Swap with", {"allocated"})
        if action in {"move_blocks", "swap_blocks", "merge"}:
            choice("block", "Source block", blocks)
        if action in {"move_students", "swap_blocks", "merge"}:
            choice("destination", "Destination block", blocks, required=action != "move_students")
        if action in {"change_room","room_unavailable"}:
            used = sorted({(u.classroom_id,u.classroom.number) for u in revision.rooms.select_related("classroom") if not u.unavailable})
            choice("source_room", "Source room", used)
        if action in {"move_students","move_blocks","split","change_room"}:
            choice("room", "Destination room" if action != "move_students" else "Or start a new block in room",
                   rooms, required=action != "move_students")


class DraftState:
    def __init__(self, revision):
        self.rooms = {b.number: (b.room_use.classroom_id, b.room_use.start)
                      for b in revision.blocks.select_related("room_use")}
        self.seats = {p.pk:p for p in revision.placements.select_related("block","exam")}
        self.assignments = {k:p.block.number if p.block_id else p.status for k,p in self.seats.items()}
        self.unavailable = set(revision.details.get("unavailable_rooms", []))

    def change(self, action, data):
        selected = data.get("students", [])
        source, dest, room = (data.get(k) for k in ("block","destination","room"))
        if action in {"split","move_students"}:
            if bool(dest) == bool(room):
                raise ValidationError("Choose a destination block or a room for a new block.")
            if action == "split":
                origins = {self.assignments[k] for k in selected}
                if len(origins)!=1 or all(k in selected for k,b in self.assignments.items() if b in origins):
                    raise ValidationError("Select part of one block to split.")
            if room:
                starts = {self.seats[k].exam.start for k in selected}
                if len(starts)!=1:
                    raise ValidationError("A new block requires one start time.")
                dest = max(self.rooms, default=0)+1
                self.rooms[dest] = room, starts.pop()
            self.assignments.update(dict.fromkeys(selected,dest))
        elif action == "swap_students":
            other = data["others"]
            first = {self.assignments[k] for k in selected}
            second = {self.assignments[k] for k in other}
            if len(first)!=1 or len(second)!=1 or first==second or set(selected)&set(other):
                raise ValidationError("Choose students from two distinct blocks.")
            self.assignments.update(dict.fromkeys(selected,second.pop()))
            self.assignments.update(dict.fromkeys(other,first.pop()))
        elif action == "move_blocks":
            self.rooms[source] = room, self.rooms[source][1]
        elif action in {"merge","swap_blocks"}:
            if source==dest:
                raise ValidationError("Choose two distinct blocks.")
            if action=="merge":
                self.assignments = {k: dest if b==source else b for k,b in self.assignments.items()}
            else:
                a, b = self.rooms[source], self.rooms[dest]
                if a == b:
                    self.assignments = {k: dest if v==source else source if v==dest else v
                                        for k,v in self.assignments.items()}
                else:
                    self.rooms[source], self.rooms[dest] = b, a
        elif action in {"exclude","restore"}:
            self.assignments.update(dict.fromkeys(selected,"excluded" if action=="exclude" else "unallocated"))
        elif action in {"change_room","room_unavailable"}:
            old = data["source_room"]
            if action=="change_room":
                self.rooms = {n:(room if r==old else r,t) for n,(r,t) in self.rooms.items()}
            else:
                self.unavailable.add(old)
                displaced = {n for n,(r,t) in self.rooms.items() if r==old}
                self.assignments = {k:"unallocated" if b in displaced else b for k,b in self.assignments.items()}

    def excluded(self):
        return {(self.seats[k].exam_id,self.seats[k].enrollment_id) for k,v in self.assignments.items() if v=="excluded"}

    def save(self, revision):
        active = sorted({v for v in self.assignments.values() if isinstance(v,int)})
        uses, blocks = {}, {}
        for number, key in enumerate(active,1):
            room, start = self.rooms[key]
            if room in self.unavailable:
                raise ValidationError("The room is unavailable for this arrangement.")
            if (room,start) not in uses:
                uses[room,start] = RoomUse.objects.create(revision=revision,classroom_id=room,start=start)
            blocks[key] = Block.objects.create(revision=revision,room_use=uses[room,start],number=number)
        placements = []
        for k,v in self.assignments.items():
            p = self.seats[k]
            placements.append(Placement(revision=revision,exam_id=p.exam_id,enrollment_id=p.enrollment_id,
                block=blocks.get(v),status="allocated" if isinstance(v,int) else v))
        Placement.objects.bulk_create(placements)
        revision.details["unavailable_rooms"] = sorted(self.unavailable)


@transaction.atomic
def apply_edit(actor, revision, action, data):
    actor.require_admin()
    list(AcademicYear.objects.select_for_update().filter(pk__in=revision.academic_year_ids()).order_by("pk"))
    day = Arrangement.objects.select_for_update().get(pk=revision.arrangement_id)
    latest = day.revisions.order_by("-number").first()
    if latest.pk != revision.pk or latest.details.get("arrangement_deleted"):
        raise ValidationError("This draft changed. Reload the current preview.")
    baseline = day.revisions.filter(action="generate",number__lte=revision.number).latest("number")
    state = DraftState(revision)
    before = state.excluded()
    exam_ids = {p.exam_id for p in state.seats.values()}
    list(Exam.objects.select_for_update().filter(pk__in=exam_ids).order_by("pk"))
    undo = list(revision.details.get("undo", []))
    redo = list(revision.details.get("redo", []))
    if action in {"undo","redo","reset"}:
        if action=="reset":
            target = baseline
            undo.append(revision.pk)
            redo.clear()
        else:
            stack, opposite = (undo,redo) if action=="undo" else (redo,undo)
            if not stack:
                raise ValidationError("No revision is available for this action.")
            target = day.revisions.get(pk=stack.pop(),number__gte=baseline.number)
            opposite.append(revision.pk)
        state = DraftState(target)
    elif action in TOOLS:
        state.change(action,data)
        undo.append(revision.pk)
        redo.clear()
    else:
        raise ValidationError("Unknown edit.")
    after = state.excluded()
    if before != set(Exclusion.objects.filter(exam_id__in=exam_ids).values_list("exam_id","enrollment_id")):
        raise ValidationError("The examination exclusions have changed. Regenerate the draft before editing.")
    for exam,student in before-after:
        Exclusion.objects.filter(exam_id=exam,enrollment_id=student).delete()
    for exam,student in after-before:
        Exclusion.objects.get_or_create(exam_id=exam,enrollment_id=student,defaults={"actor":actor})
    return record_revision(actor,day,revision.number,action,state.save,
                           details={"undo":undo,"redo":redo,"edited_from":revision.pk})
