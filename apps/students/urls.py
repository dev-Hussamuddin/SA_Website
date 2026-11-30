from django.urls import path
from . import views

app_name = "students"
urlpatterns = [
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
