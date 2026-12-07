from django.urls import path

from . import views

app_name = "catalog"

urlpatterns = [
    path("", views.asset_list, name="asset_list"),
    path("nowy/", views.asset_create, name="asset_create"),
    path("<uuid:pk>/", views.asset_detail, name="asset_detail"),
    path("<uuid:pk>/edycja/", views.asset_edit, name="asset_edit"),
    path("typy/", views.type_list, name="type_list"),
    path("typy/nowy/", views.type_edit, name="type_create"),
    path("typy/<int:pk>/", views.type_edit, name="type_edit"),
    path("import/", views.asset_import, name="import"),
]
