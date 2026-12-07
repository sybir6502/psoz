from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("", views.report, name="report"),
    path("zgloszenia.csv", views.export_csv, name="export_csv"),
]
