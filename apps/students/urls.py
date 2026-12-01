from django.urls import path
from . import views
from apps.pdf_imports.withdrawal import delete_pdf

app_name = "students"
urlpatterns = [
    path("pdf/<int:pk>/delete/", delete_pdf, {"kind": "students"}, name="delete-pdf"),
    path("<int:pk>/summary/", views.import_summary, name="summary"),
    path("", views.roster, name="roster"),
    path("add/", views.edit, name="add"),
    path("<int:pk>/edit/", views.edit, name="edit"),
    path("<int:pk>/remove/", views.remove, name="remove"),
    path("academic/", views.setup, name="setup"),
    path("academic/<str:kind>/", views.setup, name="setup-kind"),
    path("academic/<str:kind>/<int:pk>/", views.setup, name="setup-edit"),
    path("upload/", views.upload, name="upload"),
]
