import re
import uuid

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q, Value
from django.db.models.functions import Concat, Substr
from django.urls import reverse

from .attributes import DataType, validate_attributes

CODE_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def validate_code(value):
    if not CODE_RE.match(value):
        raise ValidationError("Kod: małe litery bez polskich znaków, cyfry i _, zaczyna się od litery.")


class ObjectType(models.Model):
    """Rodzaj obiektu, np. budynek, pomieszczenie, klimatyzator. Definiuje zestaw atrybutów."""

    code = models.CharField("kod", max_length=50, unique=True, validators=[validate_code])
    name = models.CharField("nazwa", max_length=100)
    name_plural = models.CharField("nazwa w liczbie mnogiej", max_length=100, blank=True)
    description = models.TextField("opis", blank=True)
    allowed_parent_types = models.ManyToManyField(
        "self",
        symmetrical=False,
        blank=True,
        related_name="allowed_child_types",
        verbose_name="dozwolone typy nadrzędne",
        help_text="Puste: obiekt może leżeć w dowolnym miejscu drzewa, także na najwyższym poziomie. "
        "Wypełnione: obiekt musi mieć rodzica jednego z tych typów.",
    )
    is_active = models.BooleanField("aktywny", default=True)
    order = models.PositiveIntegerField("kolejność", default=0)

    class Meta:
        verbose_name = "typ obiektu"
        verbose_name_plural = "typy obiektów"
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class AttributeDefinition(models.Model):
    """Cecha, którą mają obiekty danego typu (np. „moc chłodnicza”, „data przeglądu”)."""

    object_type = models.ForeignKey(
        ObjectType, on_delete=models.CASCADE, related_name="attribute_definitions", verbose_name="typ obiektu"
    )
    code = models.CharField("kod", max_length=50, validators=[validate_code])
    label = models.CharField("etykieta", max_length=100)
    data_type = models.CharField("typ danych", max_length=20, choices=DataType.CHOICES, default=DataType.TEXT)
    required = models.BooleanField("wymagany", default=False)
    options = models.JSONField(
        "wartości do wyboru",
        default=list,
        blank=True,
        help_text='Dla list wyboru: [{"value": "sprawny", "label": "Sprawny"}, ...]',
    )
    unit = models.CharField("jednostka", max_length=20, blank=True)
    min_value = models.DecimalField("minimum", max_digits=20, decimal_places=6, null=True, blank=True)
    max_value = models.DecimalField("maksimum", max_digits=20, decimal_places=6, null=True, blank=True)
    help_text = models.CharField("podpowiedź", max_length=300, blank=True)
    section = models.CharField("sekcja na karcie", max_length=100, blank=True)
    order = models.PositiveIntegerField("kolejność", default=0)
    is_active = models.BooleanField("aktywny", default=True)

    class Meta:
        verbose_name = "atrybut"
        verbose_name_plural = "atrybuty"
        ordering = ["object_type", "order", "label"]
        constraints = [
            models.UniqueConstraint(fields=["object_type", "code"], name="catalog_attribute_unique_code"),
        ]

    def __str__(self):
        return f"{self.object_type}: {self.label}"

    def clean(self):
        errors = {}
        if self.data_type in DataType.WITH_OPTIONS:
            options = self.options or []
            ok = isinstance(options, list) and options and all(
                isinstance(o, dict) and str(o.get("value", "")).strip() and str(o.get("label", "")).strip()
                for o in options
            )
            if not ok:
                errors["options"] = 'Podaj listę wartości, np. [{"value": "a", "label": "A"}].'
            elif len({str(o["value"]) for o in options}) != len(options):
                errors["options"] = "Wartości na liście muszą być unikalne."
        if self.data_type not in DataType.NUMERIC and (self.min_value is not None or self.max_value is not None):
            errors["min_value"] = "Minimum i maksimum dotyczą tylko liczb."
        if self.min_value is not None and self.max_value is not None and self.min_value > self.max_value:
            errors["max_value"] = "Maksimum musi być większe od minimum."
        if errors:
            raise ValidationError(errors)


class AssetQuerySet(models.QuerySet):
    def subtree_of(self, asset, include_self=True):
        qs = self.filter(path__startswith=asset.path)
        return qs if include_self else qs.exclude(pk=asset.pk)

    def within_paths(self, paths):
        """Obiekty leżące w którymkolwiek z poddrzew o podanych ścieżkach."""
        paths = list(paths)
        if not paths:
            return self.none()
        condition = Q()
        for path in paths:
            condition |= Q(path__startswith=path)
        return self.filter(condition)


class Asset(models.Model):
    """Obiekt: budynek, pomieszczenie, urządzenie… Tworzy drzewo (hierarchię lokalizacji).

    `path` to ścieżka zmaterializowana: identyfikatory przodków i samego obiektu,
    np. „<id_budynku>/<id_piętra>/<id_obiektu>/”. Pozwala jednym zapytaniem
    (`path LIKE 'prefiks%'`) pobrać całe poddrzewo, na czym opierają się uprawnienia.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    object_type = models.ForeignKey(
        ObjectType, on_delete=models.PROTECT, related_name="assets", verbose_name="typ obiektu"
    )
    name = models.CharField("nazwa", max_length=200)
    code = models.CharField("oznaczenie", max_length=100, blank=True, help_text="Np. numer inwentarzowy.")
    parent = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="children", verbose_name="nadrzędny"
    )
    path = models.CharField(max_length=1024, unique=True, editable=False)
    depth = models.PositiveSmallIntegerField(default=0, editable=False)
    attributes = models.JSONField("atrybuty", default=dict, blank=True)
    description = models.TextField("opis", blank=True)
    is_active = models.BooleanField("aktywny", default=True)
    created_at = models.DateTimeField("utworzono", auto_now_add=True)
    updated_at = models.DateTimeField("zmieniono", auto_now=True)

    objects = AssetQuerySet.as_manager()

    class Meta:
        verbose_name = "obiekt"
        verbose_name_plural = "obiekty"
        ordering = ["path"]
        constraints = [
            models.UniqueConstraint(fields=["code"], condition=~Q(code=""), name="catalog_asset_unique_code"),
        ]

    def __str__(self):
        return f"{self.code} – {self.name}" if self.code else self.name

    def get_absolute_url(self):
        return reverse("catalog:asset_detail", args=[self.pk])

    # --- drzewo ------------------------------------------------------------------------

    def _own_path(self, parent):
        return f"{parent.path if parent else ''}{self.pk.hex}/"

    @property
    def ancestor_ids(self):
        return [uuid.UUID(part) for part in self.path.strip("/").split("/")[:-1]] if self.path else []

    def ancestors(self):
        ids = self.ancestor_ids
        return Asset.objects.filter(pk__in=ids).order_by("depth")

    def descendants(self):
        return Asset.objects.subtree_of(self, include_self=False)

    def is_descendant_of(self, other):
        return bool(self.path) and self.path.startswith(other.path) and self.pk != other.pk

    # --- walidacja i zapis -------------------------------------------------------------

    def clean(self):
        errors = {}
        if self.parent_id:
            if self.parent_id == self.pk or (self.path and self.parent.path.startswith(self.path)):
                errors["parent"] = "Obiekt nie może być umieszczony w sobie ani w swoim podobiekcie."
        if self.object_type_id:
            allowed = list(self.object_type.allowed_parent_types.all())
            if allowed and (self.parent is None or self.parent.object_type not in allowed):
                names = ", ".join(t.name for t in allowed)
                errors["parent"] = f"Obiekt typu „{self.object_type}” musi leżeć w obiekcie typu: {names}."
            try:
                self.attributes = validate_attributes(self.object_type, self.attributes)
            except ValidationError as exc:
                errors.update(exc.message_dict)
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        with transaction.atomic():
            parent = Asset.objects.select_for_update().get(pk=self.parent_id) if self.parent_id else None
            if parent and self.path and parent.path.startswith(self.path):
                raise ValidationError("Obiekt nie może być umieszczony w sobie ani w swoim podobiekcie.")
            old_path = self.path
            new_path = self._own_path(parent)
            new_depth = parent.depth + 1 if parent else 0
            depth_delta = new_depth - self.depth
            self.path, self.depth = new_path, new_depth
            if "update_fields" in kwargs and kwargs["update_fields"] is not None:
                kwargs["update_fields"] = set(kwargs["update_fields"]) | {"path", "depth"}
            super().save(*args, **kwargs)
            if old_path and old_path != new_path:
                # Przeniesienie: przepisujemy ścieżki całego poddrzewa jednym UPDATE.
                Asset.objects.filter(path__startswith=old_path).exclude(pk=self.pk).update(
                    path=Concat(
                        Value(new_path), Substr("path", len(old_path) + 1), output_field=models.CharField()
                    ),
                    depth=F("depth") + depth_delta,
                )
