from django.urls import path

from . import views

app_name = "ideas"

urlpatterns = [
    path("", views.idea_list, name="idea_list"),
    path("nowa/", views.idea_create, name="idea_create"),
    path("<int:pk>/", views.idea_detail, name="idea_detail"),
    path("<int:pk>/popieram/", views.idea_support, name="idea_support"),
]
