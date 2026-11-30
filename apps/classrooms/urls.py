from django.urls import path
from .views import manage

app_name = "classrooms"
urlpatterns = [
    path("", manage, name="list"),
    path("add/", manage, {"operation": "add"}, name="add"),
    path("<int:pk>/edit/", manage, {"operation": "edit"}, name="edit"),
    path("<int:pk>/remove/", manage, {"operation": "remove"}, name="remove"),
]
