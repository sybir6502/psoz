import datetime

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError

from apps.access import permissions as perms
from apps.access import services

from .attributes import DataType
from .models import Asset, AttributeDefinition, ObjectType

ATTR_PREFIX = "attr__"


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


class DateTimeInput(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%dT%H:%M", **kwargs)


def attribute_field(definition, user):
    """Pole formularza dla definicji atrybutu."""
    common = {"label": definition.label, "required": definition.required, "help_text": definition.help_text}
    if definition.unit:
        common["label"] = f"{definition.label} [{definition.unit}]"
    data_type = definition.data_type

    if data_type == DataType.TEXT:
        return forms.CharField(max_length=500, **common)
    if data_type == DataType.LONGTEXT:
        return forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), **common)
    if data_type == DataType.INTEGER:
        return forms.IntegerField(min_value=definition.min_value, max_value=definition.max_value, **common)
    if data_type == DataType.DECIMAL:
        # localize: akceptuje przecinek dziesiętny („3,5”), jak w polskim Excelu.
        return forms.DecimalField(
            min_value=definition.min_value, max_value=definition.max_value, localize=True, **common
        )
    if data_type == DataType.BOOLEAN:
        return forms.TypedChoiceField(
            choices=[("", "—"), ("true", "tak"), ("false", "nie")],
            coerce=lambda v: v == "true",
            empty_value=None,
            **common,
        )
    if data_type == DataType.DATE:
        return forms.DateField(widget=DateInput(), **common)
    if data_type == DataType.DATETIME:
        return forms.DateTimeField(widget=DateTimeInput(), **common)
    if data_type == DataType.CHOICE:
        choices = [("", "—")] + [(str(o["value"]), o["label"]) for o in definition.options]
        return forms.ChoiceField(choices=choices, **common)
    if data_type == DataType.MULTICHOICE:
        choices = [(str(o["value"]), o["label"]) for o in definition.options]
        return forms.MultipleChoiceField(choices=choices, widget=forms.CheckboxSelectMultiple, **common)
    if data_type == DataType.ASSET:
        queryset = services.assets_for(user, perms.ASSET_VIEW).filter(is_active=True)
        return forms.ModelChoiceField(queryset=queryset, **common)
    if data_type == DataType.USER:
        return forms.ModelChoiceField(queryset=get_user_model().objects.filter(is_active=True), **common)
    raise ValueError(data_type)


def initial_value(definition, value):
    if value is None:
        return None
    if definition.data_type == DataType.BOOLEAN:
        return "true" if value else "false"
    if definition.data_type == DataType.DATE:
        return datetime.date.fromisoformat(value)
    if definition.data_type == DataType.DATETIME:
        return datetime.datetime.fromisoformat(value)
    return value


class AssetForm(forms.ModelForm):
    """Formularz obiektu z polami atrybutów wygenerowanymi z definicji typu."""

    class Meta:
        model = Asset
        fields = ["name", "code", "description", "is_active"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, user, object_type, parent=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.instance.object_type = object_type
        if self.instance._state.adding:
            self.instance.parent = parent
            del self.fields["is_active"]
        self.definitions = list(object_type.attribute_definitions.filter(is_active=True))
        self.sections = {}
        for definition in self.definitions:
            name = ATTR_PREFIX + definition.code
            self.fields[name] = attribute_field(definition, user)
            self.fields[name].initial = initial_value(definition, self.instance.attributes.get(definition.code))
            self.sections.setdefault(definition.section or "Atrybuty", []).append(name)

    def section_fields(self):
        return [(title, [self[name] for name in names]) for title, names in self.sections.items()]

    def _post_clean(self):
        attributes = dict(self.instance.attributes or {})
        for definition in self.definitions:
            name = ATTR_PREFIX + definition.code
            if name not in self.cleaned_data:
                continue
            value = self.cleaned_data[name]
            if hasattr(value, "pk"):
                value = str(value.pk)
            if value in (None, "", []):
                attributes.pop(definition.code, None)
            else:
                attributes[definition.code] = value
        self.instance.attributes = attributes
        super()._post_clean()

    def _update_errors(self, errors):
        """Błędy z modelu przypisuje do pól formularza.

        Błąd atrybutu („moc: Podaj liczbę.”) trafia do pola tego atrybutu, a błędy pól,
        których nie ma w formularzu (np. „parent”), do błędów ogólnych.
        """
        if not hasattr(errors, "error_dict"):
            return super()._update_errors(errors)
        remapped = {}
        for field, error_list in errors.error_dict.items():
            for error in error_list:
                message = " ".join(error.messages)
                key = field
                if field == "attributes":
                    code, sep, text = message.partition(": ")
                    if sep and ATTR_PREFIX + code in self.fields:
                        key, message = ATTR_PREFIX + code, text
                if key not in self.fields:
                    key = NON_FIELD_ERRORS
                remapped.setdefault(key, []).append(message)
        super()._update_errors(ValidationError(remapped))


class ChildTypeForm(forms.Form):
    object_type = forms.ModelChoiceField(label="Typ obiektu", queryset=ObjectType.objects.none())

    def __init__(self, *args, parent=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["object_type"].queryset = allowed_child_types(parent)


def allowed_child_types(parent):
    """Typy, które mogą leżeć w `parent` (None = najwyższy poziom drzewa)."""
    types = ObjectType.objects.filter(is_active=True).prefetch_related("allowed_parent_types")
    allowed = []
    for object_type in types:
        parents = list(object_type.allowed_parent_types.all())
        if not parents or (parent is not None and parent.object_type in parents):
            allowed.append(object_type.pk)
    return ObjectType.objects.filter(pk__in=allowed)


# --- edytor typów obiektów -------------------------------------------------------------


class ObjectTypeForm(forms.ModelForm):
    class Meta:
        model = ObjectType
        fields = ["name", "name_plural", "code", "description", "allowed_parent_types", "order", "is_active"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 2}),
            "allowed_parent_types": forms.CheckboxSelectMultiple,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            # Kod jest używany w regułach i imporcie, więc po utworzeniu się nie zmienia.
            self.fields["code"].disabled = True
            self.fields["allowed_parent_types"].queryset = ObjectType.objects.exclude(pk=self.instance.pk)


class OptionsField(forms.CharField):
    """Lista wartości do wyboru: jedna na linię, „wartość = Etykieta” albo sama etykieta."""

    widget = forms.Textarea(attrs={"rows": 3, "placeholder": "sprawny = Sprawny\nawaria = Awaria"})

    def prepare_value(self, value):
        if isinstance(value, list):
            return "\n".join(
                o["label"] if str(o["value"]) == o["label"] else f'{o["value"]} = {o["label"]}' for o in value
            )
        return value

    def to_python(self, value):
        options = []
        for line in (value or "").splitlines():
            line = line.strip()
            if not line:
                continue
            key, sep, label = line.partition("=")
            key, label = key.strip(), label.strip()
            options.append({"value": key, "label": label if sep else key})
        return options


class AttributeDefinitionForm(forms.ModelForm):
    options = OptionsField(label="Wartości do wyboru", required=False)

    class Meta:
        model = AttributeDefinition
        fields = [
            "label",
            "code",
            "data_type",
            "required",
            "unit",
            "section",
            "options",
            "min_value",
            "max_value",
            "help_text",
            "order",
            "is_active",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["code"].disabled = True

    def clean_data_type(self):
        data_type = self.cleaned_data["data_type"]
        if self.instance.pk and data_type != self.instance.data_type:
            in_use = Asset.objects.filter(
                object_type_id=self.instance.object_type_id, attributes__has_key=self.instance.code
            ).exists()
            if in_use:
                raise ValidationError(
                    "Obiekty mają już wartości tego atrybutu, więc typu danych nie można zmienić. "
                    "Dodaj nowy atrybut i wyłącz stary."
                )
        return data_type


AttributeFormSet = forms.inlineformset_factory(
    ObjectType,
    AttributeDefinition,
    form=AttributeDefinitionForm,
    extra=0,
    can_delete=True,
)
