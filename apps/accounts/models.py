from django.contrib.auth.models import AbstractUser
from django.db import models


class Company(models.Model):
    """Firma zewnętrzna (np. serwis). Jej użytkownicy mają konta lokalne."""

    name = models.CharField("nazwa", max_length=200, unique=True)
    tax_id = models.CharField("NIP", max_length=20, blank=True)
    email = models.EmailField("e-mail kontaktowy", blank=True)
    phone = models.CharField("telefon", max_length=50, blank=True)
    notes = models.TextField("uwagi", blank=True)
    is_active = models.BooleanField("aktywna", default=True)

    class Meta:
        verbose_name = "firma zewnętrzna"
        verbose_name_plural = "firmy zewnętrzne"
        ordering = ["name"]

    def __str__(self):
        return self.name


class DirectoryGroup(models.Model):
    """Grupa AD, która ma znaczenie w PSOZ (np. dostaje role).

    Rejestrujemy tylko grupy wskazane przez administratora, żeby nie kopiować całego AD.
    Członkostwo (także pośrednie, przez grupy zagnieżdżone) jest odświeżane przy logowaniu
    i przez polecenie `sync_ldap`.
    """

    dn = models.CharField("DN grupy", max_length=500, unique=True)
    name = models.CharField("nazwa", max_length=200)
    description = models.TextField("opis", blank=True)

    class Meta:
        verbose_name = "grupa AD"
        verbose_name_plural = "grupy AD"
        ordering = ["name"]

    def save(self, *args, **kwargs):
        # AD porównuje DN bez względu na wielkość liter, więc normalizujemy.
        self.dn = self.dn.strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class User(AbstractUser):
    class Source(models.TextChoices):
        LOCAL = "local", "konto lokalne"
        LDAP = "ldap", "Active Directory"

    source = models.CharField("źródło konta", max_length=10, choices=Source.choices, default=Source.LOCAL)
    ldap_dn = models.CharField("DN w AD", max_length=500, blank=True)
    department = models.CharField("dział", max_length=200, blank=True)
    phone = models.CharField("telefon", max_length=50, blank=True)
    company = models.ForeignKey(
        Company,
        verbose_name="firma zewnętrzna",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="users",
        help_text="Wypełnione tylko dla użytkowników firm zewnętrznych.",
    )
    directory_groups = models.ManyToManyField(
        DirectoryGroup, verbose_name="grupy AD", blank=True, related_name="users"
    )
    last_directory_sync = models.DateTimeField("ostatnia synchronizacja z AD", null=True, blank=True)

    class Meta:
        verbose_name = "użytkownik"
        verbose_name_plural = "użytkownicy"
        ordering = ["last_name", "first_name", "username"]

    @property
    def is_external(self):
        return self.company_id is not None

    def __str__(self):
        full = self.get_full_name()
        return f"{full} ({self.username})" if full else self.username
