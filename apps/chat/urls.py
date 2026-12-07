from django.urls import path

from . import views

app_name = "chat"

urlpatterns = [
    path("", views.inbox, name="inbox"),
    path("<str:kind>/<str:object_id>/", views.send, name="send"),
    path("<str:kind>/<str:object_id>/nowe/", views.poll, name="poll"),
    path("<str:kind>/<str:object_id>/wycisz/", views.toggle_mute, name="mute"),
]
