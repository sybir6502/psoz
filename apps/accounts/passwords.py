"""Zmiana i reset hasła – tylko dla kont lokalnych.

Hasło konta z AD zmienia się w Windows (Ctrl+Alt+Del) – PSOZ go nie zna i nie przechowuje.
"""

from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import PasswordResetForm
from django.shortcuts import redirect
from django.urls import reverse_lazy

from apps.audit.models import AuditEvent
from apps.audit.tracking import record

from .models import User

def reset_timeout_hours():
    return max(1, settings.PASSWORD_RESET_TIMEOUT // 3600)


AD_PASSWORD_MESSAGE = "Masz konto domenowe – hasło zmieniasz w Windows (Ctrl+Alt+Del → Zmień hasło)."


class LocalPasswordResetForm(PasswordResetForm):
    """Wysyła link tylko do aktywnych kont lokalnych z hasłem. Dla pozostałych adresów
    nie robi nic, a użytkownik widzi tę samą stronę – nie zdradzamy, czy konto istnieje."""

    def get_users(self, email):
        for user in super().get_users(email):
            if user.source == User.Source.LOCAL:
                yield user


class PasswordChangeView(auth_views.PasswordChangeView):
    template_name = "registration/password_change.html"
    success_url = reverse_lazy(settings.LOGIN_REDIRECT_URL)

    def dispatch(self, request, *args, **kwargs):
        user = request.user
        if user.is_authenticated and user.source != User.Source.LOCAL:
            messages.info(request, AD_PASSWORD_MESSAGE)
            return redirect(settings.LOGIN_REDIRECT_URL)
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        record(AuditEvent.Action.PASSWORD_CHANGE, self.request.user, actor=self.request.user)
        messages.success(self.request, "Hasło zostało zmienione.")
        return response


class PasswordResetView(auth_views.PasswordResetView):
    form_class = LocalPasswordResetForm
    template_name = "registration/password_reset_form.html"
    email_template_name = "registration/password_reset_email.txt"
    subject_template_name = "registration/password_reset_subject.txt"

    def form_valid(self, form):
        # Link budujemy z PSOZ_BASE_URL, a nie z nagłówka Host żądania (za serwerem pośredniczącym
        # Host bywa adresem wewnętrznym).
        base = urlsplit(settings.PSOZ_BASE_URL)
        form.save(
            domain_override=base.netloc,
            use_https=base.scheme == "https",
            token_generator=self.token_generator,
            from_email=self.from_email,
            email_template_name=self.email_template_name,
            subject_template_name=self.subject_template_name,
            request=self.request,
            html_email_template_name=self.html_email_template_name,
            extra_email_context={"timeout_hours": reset_timeout_hours(), **(self.extra_email_context or {})},
        )
        return redirect(self.get_success_url())


class PasswordResetDoneView(auth_views.PasswordResetDoneView):
    template_name = "registration/password_reset_done.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(timeout_hours=reset_timeout_hours(), **kwargs)


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    template_name = "registration/password_reset_confirm.html"

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        return user if user is not None and user.source == User.Source.LOCAL else None

    def form_valid(self, form):
        response = super().form_valid(form)
        record(AuditEvent.Action.PASSWORD_RESET, form.user, actor=form.user)
        return response


class PasswordResetCompleteView(auth_views.PasswordResetCompleteView):
    template_name = "registration/password_reset_complete.html"
