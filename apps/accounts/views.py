from collections import defaultdict
from datetime import date

from apps.students.rolls import roll_key
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.publication.models import Publication
from .models import Account, Role, manage_account
from .throttle import ThrottleUnavailable, admit_login


def private(view):
    return never_cache(login_required(view))


@never_cache
@require_GET
def welcome(request):
    if request.user.is_authenticated:
        return redirect("dashboard", role=request.user.role)
    return render(request, "accounts/login.html")


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def signin(request, role):
    if role not in Role.values:
        raise Http404
    if request.user.is_authenticated:
        return redirect("dashboard", role=request.user.role)
    error = ""
    status = 200
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        try:
            allowed = admit_login(request.META.get("REMOTE_ADDR", ""), username)
        except ThrottleUnavailable:
            return render(request, "accounts/login.html", {"role": role,
                "error": "Sign-in is temporarily unavailable. Please try again later."}, status=503)
        if not allowed:
            error, status = "Too many attempts. Try again later.", 429
        else:
            user = authenticate(request, username=username, password=request.POST.get("password", ""))
            if user is not None and user.role == role:
                login(request, user)
                return redirect("dashboard", role=user.role)
            error = "Incorrect user ID or password."
    return render(request, "accounts/login.html", {"role": role, "error": error}, status=status)


@require_POST
@never_cache
def signout(request):
    logout(request)
    return redirect("welcome")


@private
@require_GET
def dashboard(request, role):
    if request.user.role != role:
        raise PermissionDenied
    teacher_list = reverse("accounts", args=["teacher"])
    final = reverse("final")
    cards = {
        Role.CREATOR: [("Manage Admins", "Create, remove, change password", reverse("accounts", args=["admin"])),
                       ("Manage Teachers", "Create, remove, change password", teacher_list)],
        Role.ADMIN: [("Student management", "Annual PDFs and student records", reverse("students:roster")),
                     ("Exam timetable", "Upload and scan PDF", reverse("exams:upload")),
                     ("Classrooms", "Benches and availability", reverse("classrooms:list")),
                     ("Teacher accounts", "Create and remove accounts", teacher_list),
                     ("Generate SA", "Select date and exclusions", reverse("exams:generate")),
                     ("Preview & edit", "Review draft allocation", reverse("exams:generate")),
                     ("Final arrangement", "View approved output", final)],
        Role.TEACHER: [("Final arrangement", "View Admin-approved seating only", final)],
    }
    return render(request, "accounts/dashboard.html", {"cards": cards[role]})


def check_management(request, role):
    if not request.user.can_manage(role):
        raise PermissionDenied


@private
@require_GET
def accounts(request, role):
    check_management(request, role)
    rows = Account.objects.filter(role=role, is_active=True).order_by("username")
    return render(request, "accounts/list.html", {"role": role, "rows": rows})


@sensitive_post_parameters()
@private
@require_http_methods(["GET", "POST"])
def account_form(request, role, pk=None):
    check_management(request, role)
    target = get_object_or_404(Account, pk=pk, role=role, is_active=True) if pk is not None else None
    error = ""
    username = target.username if target else request.POST.get("username", "").strip()
    if request.method == "POST":
        action = request.POST.get("action")
        if action not in (("password", "remove") if target else ("create",)):
            raise PermissionDenied
        password = request.POST.get("password", "")
        try:
            if not username or len(username) > 150:
                raise ValidationError("Enter a User ID of up to 150 characters.")
            if action != "remove" and password != request.POST.get("confirmation"):
                raise ValidationError("Passwords do not match.")
            manage_account(request.user, role, username=username, action=action, password=password)
            return redirect("accounts", role=role)
        except ValidationError as exc:
            error = " ".join(exc.messages)
        except IntegrityError:
            error = "That User ID is unavailable."
        except Account.DoesNotExist:
            raise Http404 from None
    return render(request, "accounts/form.html", {"role": role, "target": target, "username": username, "error": error})


@private
@require_GET
def final(request):
    if request.user.role not in (Role.ADMIN, Role.TEACHER):
        raise PermissionDenied
    publications = Publication.objects.active() if request.user.role==Role.TEACHER else Publication.objects.all()
    dates = publications.order_by("-date").values_list("date", flat=True).distinct()
    raw = request.GET.get("date")
    try:
        selected = date.fromisoformat(raw) if raw else None
    except ValueError:
        raise Http404
    versions = Publication.objects.visible(request.user, selected) if selected else Publication.objects.none()
    if "version" in request.GET and request.user.role == Role.ADMIN:
        version = request.GET["version"]
        if not version.isascii() or not version.isdecimal() or len(version)>18:
            raise Http404
        publication = get_object_or_404(versions, pk=version)
    else:
        publication = versions.first()
    groups = defaultdict(list)
    if publication:
        for row in publication.snapshot["placements"]:
            groups[row["room"], row["class_code"], row["block"], row.get("subject",""), row.get("start","")[:5], row.get("end","")[:5]].append(row["roll"])
    for rolls in groups.values():
        rolls.sort(key=roll_key)
    return render(request, "accounts/final.html", {"dates": dates, "selected": selected, "groups": groups.items(), "publication":publication, "versions":versions if request.user.role==Role.ADMIN else None})


@private
@require_GET
def download_report(request, day, version):
    from django.http import HttpResponse
    from apps.publication.report import render_publication
    try:
        selected = date.fromisoformat(day)
    except ValueError:
        raise Http404 from None
    publication = get_object_or_404(Publication.objects.visible(request.user,selected),pk=version)
    response = HttpResponse(render_publication(publication),content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="SA-{selected.isoformat()}-v{publication.pk}.pdf"'
    return response
