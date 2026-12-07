from django.urls import path

from . import views

app_name = "catalog"

urlpatterns = [
    path("", views.asset_list, name="asset_list"),
    path("<uuid:pk>/", views.asset_detail, name="asset_detail"),
]
