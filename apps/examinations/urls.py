from django.urls import path

from . import views
from apps.pdf_imports.withdrawal import delete_pdf

app_name = "exams"
urlpatterns = [
    path("pdf/<int:pk>/delete/", delete_pdf, {"kind": "timetable"}, name="delete-pdf"),
    path("timetable/<int:pk>/summary/", views.import_summary, name="summary"),
    path("timetable/", views.upload, name="upload"),
    path("generate/discard/", views.discard, name="discard"),
    path("generate/", views.generate, name="generate"),
    path("generate/exclusions/", views.exclusions, name="exclusions"),
]
