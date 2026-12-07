from django.urls import path

from . import views

app_name = "activity"

urlpatterns = [
    path("<str:kind>/<str:object_id>/komentarz/", views.add_comment, name="add_comment"),
    path("<str:kind>/<str:object_id>/zalacznik/", views.add_attachment, name="add_attachment"),
    path("zalacznik/<uuid:pk>/", views.download_attachment, name="download"),
]
