from django.urls import path

from . import views

app_name = "paperless"

urlpatterns = [
    path("<str:kind>/<str:object_id>/szukaj/", views.search, name="search"),
    path("<str:kind>/<str:object_id>/podepnij/", views.link, name="link"),
    path("dokument/<int:pk>/odepnij/", views.unlink, name="unlink"),
    path("dokument/<int:pk>/podglad/", views.open_file, {"variant": "preview"}, name="preview"),
    path("dokument/<int:pk>/plik/", views.open_file, {"variant": "download"}, name="download"),
    path("dokument/<int:pk>/miniatura/", views.open_file, {"variant": "thumb"}, name="thumb"),
    path("zalacznik/<uuid:pk>/wyslij/", views.send_attachment, name="send_attachment"),
]
