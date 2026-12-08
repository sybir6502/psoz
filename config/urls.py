from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path
from django.views.generic import RedirectView

from apps.accounts import passwords
from apps.accounts import sso as sso_views
from apps.catalog import views as catalog_views
from apps.mailin import views as mailin_views

admin.site.site_header = "PSOZ – konfiguracja"
admin.site.site_title = "PSOZ"
admin.site.index_title = "Konfiguracja systemu"

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="catalog:asset_list", permanent=False)),
    path(
        "logowanie/",
        auth_views.LoginView.as_view(extra_context={"sso_enabled": sso_views.enabled}),
        name="login",
    ),
    path("logowanie/sso/", sso_views.sso_login, name="sso_login"),
    path("wyloguj/", auth_views.LogoutView.as_view(), name="logout"),
    path("haslo/zmiana/", passwords.PasswordChangeView.as_view(), name="password_change"),
    path("haslo/reset/", passwords.PasswordResetView.as_view(), name="password_reset"),
    path("haslo/reset/wyslano/", passwords.PasswordResetDoneView.as_view(), name="password_reset_done"),
    path("haslo/reset/<uidb64>/<token>/", passwords.PasswordResetConfirmView.as_view(), name="password_reset_confirm"),
    path("haslo/reset/gotowe/", passwords.PasswordResetCompleteView.as_view(), name="password_reset_complete"),
    path("obiekty/", include("apps.catalog.urls")),
    path("zgloszenia/", include("apps.tickets.urls")),
    path("aktywnosc/", include("apps.activity.urls")),
    path("automatyzacja/", include("apps.automation.urls")),
    path("propozycje/", include("apps.ideas.urls")),
    path("q/<str:code>", catalog_views.qr_redirect, name="asset_qr_redirect"),
    path("rozmowy/", include("apps.chat.urls")),
    path("dokumenty/", include("apps.paperless.urls")),
    path("raporty/", include("apps.reports.urls")),
    path("poczta/", mailin_views.inbox_log, name="mail_log"),
    path("admin/", admin.site.urls),
]
