from django.urls import include, path

from apps.accounts import views

urlpatterns = [
    path("classrooms/", include("apps.classrooms.urls")),
    path("exams/", include("apps.examinations.urls")),
    path("students/", include("apps.students.urls")),
    path("", views.welcome, name="welcome"),
    path("login/<str:role>/", views.signin, name="signin"),
    path("logout/", views.signout, name="signout"),
    path("dashboard/<str:role>/", views.dashboard, name="dashboard"),
    path("accounts/<str:role>/", views.accounts, name="accounts"),
    path("accounts/<str:role>/create/", views.account_form, name="account-create"),
    path("accounts/<str:role>/<int:pk>/", views.account_form, name="account-actions"),
    path("final/", views.final, name="final"),
]
