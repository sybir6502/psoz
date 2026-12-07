from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from .permissions import PERMISSION_CODES, PERMISSION_LABELS


class Role(models.Model):
    """Nazwany zestaw uprawnień, np. „Technik”, „Kierownik obiektu”, „Serwis zewnętrzny”."""

    code = models.SlugField("kod", max_length=50, unique=True)
    name = models.CharField("nazwa", max_length=100)
    description = models.TextField("opis", blank=True)
    permissions = models.JSONField("uprawnienia", default=list, blank=True)

    class Meta:
        verbose_name = "rola"
        verbose_name_plural = "role"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        unknown = set(self.permissions or []) - PERMISSION_CODES
        if unknown:
            raise ValidationError({"permissions": f"Nieznane uprawnienia: {', '.join(sorted(unknown))}"})

    @property
    def permission_labels(self):
        return [PERMISSION_LABELS.get(code, code) for code in self.permissions]


class RoleAssignment(models.Model):
    """Kto (użytkownik / grupa AD / firma) ma jaką rolę i w jakim zakresie.

    Zakres to węzeł drzewa obiektów; rola obowiązuje w nim i we wszystkich podobiektach.
    Brak zakresu oznacza rolę globalną (wszystkie obiekty).
    """

    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="assignments", verbose_name="rola")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="role_assignments",
        verbose_name="użytkownik",
    )
    directory_group = models.ForeignKey(
        "accounts.DirectoryGroup",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="role_assignments",
        verbose_name="grupa AD",
    )
    company = models.ForeignKey(
        "accounts.Company",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="role_assignments",
        verbose_name="firma zewnętrzna",
    )
    scope = models.ForeignKey(
        "catalog.Asset",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="role_assignments",
        verbose_name="zakres (obiekt)",
        help_text="Puste = wszystkie obiekty.",
    )
    note = models.CharField("uwagi", max_length=200, blank=True)
    created_at = models.DateTimeField("utworzono", auto_now_add=True)

    class Meta:
        verbose_name = "przypisanie roli"
        verbose_name_plural = "przypisania ról"
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(user__isnull=False, directory_group__isnull=True, company__isnull=True)
                    | Q(user__isnull=True, directory_group__isnull=False, company__isnull=True)
                    | Q(user__isnull=True, directory_group__isnull=True, company__isnull=False)
                ),
                name="access_assignment_exactly_one_principal",
            ),
        ]

    @property
    def principal(self):
        return self.user or self.directory_group or self.company

    def __str__(self):
        where = self.scope if self.scope_id else "wszystkie obiekty"
        return f"{self.principal}: {self.role} @ {where}"

    def clean(self):
        if sum(x is not None for x in (self.user_id, self.directory_group_id, self.company_id)) != 1:
            raise ValidationError("Wskaż dokładnie jedno: użytkownika, grupę AD albo firmę.")
