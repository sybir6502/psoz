from django.urls import path

from . import views

app_name = "tickets"

urlpatterns = [
    path("", views.ticket_list, name="ticket_list"),
    path("nowe/", views.ticket_create, name="ticket_create"),
    path("konfiguracja/", views.config_index, name="config"),
    path("konfiguracja/typy/nowy/", views.ticket_type_edit, name="type_create"),
    path("konfiguracja/typy/<int:pk>/", views.ticket_type_edit, name="type_edit"),
    path("konfiguracja/workflow/nowy/", views.workflow_create, name="workflow_create"),
    path("konfiguracja/workflow/<int:pk>/", views.workflow_edit, name="workflow_edit"),
    path("konfiguracja/workflow/<int:pk>/nowa-wersja/", views.workflow_new_version, name="workflow_new_version"),
    path("<str:number>/", views.ticket_detail, name="ticket_detail"),
    path("<str:number>/edycja/", views.ticket_edit, name="ticket_edit"),
    path("<str:number>/przypisz/", views.ticket_assign, name="ticket_assign"),
    path("<str:number>/przejscie/<int:transition_id>/", views.ticket_transition, name="ticket_transition"),
]
