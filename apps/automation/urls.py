from django.urls import path

from . import views

app_name = "automation"

urlpatterns = [
    path("", views.rule_list, name="rule_list"),
    path("nowa/", views.rule_edit, name="rule_create"),
    path("<int:pk>/", views.rule_edit, name="rule_edit"),
    path("<int:pk>/symulacja/", views.rule_simulate, name="rule_simulate"),
    path("<int:pk>/uruchom/", views.rule_run_now, name="rule_run_now"),
    path("<int:pk>/usun/", views.rule_delete, name="rule_delete"),
    path("kalendarz/", views.calendar_edit, name="calendar"),
    path("kolejka/", views.queue, name="queue"),
    path("kolejka/<int:pk>/ponow/", views.job_retry, name="job_retry"),
]
