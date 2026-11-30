from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.students.views import admin_only
from apps.seating.services import preserve_legacy_capacity
from .forms import ClassroomForm
from .models import Classroom


@admin_only
@require_http_methods(["GET", "POST"])
def manage(request, pk=None, operation=None):
    error = ""
    form = None
    room = None
    if request.method == "POST":
        if not operation:
            raise Http404
        try:
            with transaction.atomic():
                room = get_object_or_404(Classroom.objects.select_for_update(), pk=pk) if pk else None
                if operation == "remove":
                    room.delete()
                    notice = "Classroom removed."
                else:
                    previous = (room.number, room.floor, room.capacity) if room else None
                    form = ClassroomForm(request.POST, instance=room)
                    if form.is_valid():
                        if room and previous[:2] != (room.number, room.floor) and room.roomuse_set.exists():
                            form.add_error(None, "An arrangement references this room. Its identifier and floor are protected.")
                        else:
                            if room and previous[2] != room.capacity:
                                preserve_legacy_capacity(room, previous[2])
                            form.save()
                    notice = "Classroom saved."
                if form is None or not form.errors:
                    request.session["classroom_notice"] = notice
                    return redirect("classrooms:list")
        except ProtectedError:
            error = "An arrangement references this classroom. You can mark it unavailable."
        except IntegrityError:
            error = "The classroom could not be saved or removed. Check the identifier and existing arrangements."
    elif operation:
        room = get_object_or_404(Classroom, pk=pk) if pk else None
        if operation != "remove":
            form = ClassroomForm(instance=room)

    rooms = Classroom.objects.order_by("number")
    search = request.GET.get("q", "").strip()
    floor = request.GET.get("floor", "")
    status = request.GET.get("availability", "")
    if search:
        rooms = rooms.filter(Q(number__icontains=search) | Q(floor__icontains=search))
    if floor:
        rooms = rooms.filter(floor=floor)
    usable = Q(available=True, capacity__gt=0) & ~Q(number="106")
    if status in ("available", "unavailable"):
        rooms = rooms.filter(usable if status == "available" else ~usable)
    return render(request, "classrooms/manage.html", {
        "rooms": rooms, "form": form, "room": room, "operation": operation,
        "error": error, "notice": request.session.pop("classroom_notice", ""),
        "search": search, "floor": floor, "status": status,
        "floors": Classroom.objects.order_by("floor").values_list("floor", flat=True).distinct(),
    })
