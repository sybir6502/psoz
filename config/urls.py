from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path
from django.views.generic import RedirectView

admin.site.site_header = "PSOZ – konfiguracja"
admin.site.site_title = "PSOZ"
admin.site.index_title = "Konfiguracja systemu"

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="catalog:asset_list", permanent=False)),
    path("logowanie/", auth_views.LoginView.as_view(), name="login"),
    path("wyloguj/", auth_views.LogoutView.as_view(), name="logout"),
    path("obiekty/", include("apps.catalog.urls")),
    path("zgloszenia/", include("apps.tickets.urls")),
    path("aktywnosc/", include("apps.activity.urls")),
    path("automatyzacja/", include("apps.automation.urls")),
    path("propozycje/", include("apps.ideas.urls")),
    path("rozmowy/", include("apps.chat.urls")),
    path("dokumenty/", include("apps.paperless.urls")),
    path("admin/", admin.site.urls),
]
