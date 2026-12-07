from django import forms
from django.contrib.auth import get_user_model

from apps.access import permissions as perms
from apps.access import services as access
from apps.accounts.models import Company
from apps.catalog.forms import DateInput

from .models import State, Ticket, TicketType, Transition, Workflow
from .services import ticket_types_for


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class PhotosField(forms.FileField):
    """Kilka plików naraz (np. zdjęcia z telefonu); wynik to lista plików."""

    def __init__(self, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"accept": "image/*,application/pdf"}))
        kwargs.setdefault("required", False)
        super().__init__(**kwargs)

    def clean(self, data, initial=None):
        from django.conf import settings

        files = data if isinstance(data, (list, tuple)) else ([data] if data else [])
        result = [super(PhotosField, self).clean(f, initial) for f in files]
        limit = settings.PSOZ_MAX_UPLOAD_MB * 1024 * 1024
        for f in result:
            if f.size > limit:
                raise forms.ValidationError(f"Plik „{f.name}” jest za duży (limit {settings.PSOZ_MAX_UPLOAD_MB} MB).")
        if len(result) > 10:
            raise forms.ValidationError("Naraz można dodać najwyżej 10 plików.")
        return result


class TicketCreateForm(forms.ModelForm):
    photos = PhotosField(label="Zdjęcia lub pliki", help_text="Na telefonie możesz od razu zrobić zdjęcie.")

    class Meta:
        model = Ticket
        fields = ["asset", "ticket_type", "title", "description", "priority", "due_date"]
        widgets = {"description": forms.Textarea(attrs={"rows": 5}), "due_date": DateInput()}

    def __init__(self, *args, user, asset=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["asset"].queryset = access.assets_for(user, perms.TICKET_CREATE).filter(is_active=True)
        self.fields["ticket_type"].queryset = (
            ticket_types_for(asset) if asset else TicketType.objects.filter(is_active=True)
        )
        if asset is not None:
            self.fields["asset"].initial = asset
            self.fields["asset"].widget = forms.HiddenInput()
        types = list(self.fields["ticket_type"].queryset[:2])
        if len(types) == 1:  # jedyny możliwy typ: od razu wybrany (szybciej na telefonie)
            self.fields["ticket_type"].initial = types[0]

    def clean(self):
        cleaned = super().clean()
        asset, ticket_type = cleaned.get("asset"), cleaned.get("ticket_type")
        if asset and ticket_type and not ticket_types_for(asset).filter(pk=ticket_type.pk).exists():
            self.add_error("ticket_type", "Tego typu zgłoszenia nie można utworzyć dla wybranego obiektu.")
        if ticket_type and ticket_type.current_workflow() is None:
            self.add_error("ticket_type", "Ten typ zgłoszenia nie ma jeszcze opublikowanego workflow.")
        return cleaned


class TicketEditForm(forms.ModelForm):
    class Meta:
        model = Ticket
        fields = ["title", "description", "priority", "due_date"]
        widgets = {"description": forms.Textarea(attrs={"rows": 5}), "due_date": DateInput()}


class TransitionForm(forms.Form):
    transition = forms.ModelChoiceField(queryset=Transition.objects.all(), widget=forms.HiddenInput)
    comment = forms.CharField(label="Komentarz", widget=forms.Textarea(attrs={"rows": 2}), required=False)
    comment_internal = forms.BooleanField(label="Komentarz wewnętrzny", required=False)


class AssignForm(forms.Form):
    assignee = forms.ModelChoiceField(label="Osoba", queryset=get_user_model().objects.none(), required=False)
    company = forms.ModelChoiceField(label="Firma zewnętrzna", queryset=Company.objects.none(), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assignee"].queryset = get_user_model().objects.filter(is_active=True)
        self.fields["company"].queryset = Company.objects.filter(is_active=True)


class TicketFilterForm(forms.Form):
    STATUS = [("open", "otwarte"), ("closed", "zamknięte"), ("all", "wszystkie")]
    SCOPE = [("all", "wszystkie dostępne"), ("mine", "przypisane do mnie"), ("reported", "zgłoszone przeze mnie")]

    q = forms.CharField(label="Szukaj", required=False)
    status = forms.ChoiceField(label="Status", choices=STATUS, required=False)
    scope = forms.ChoiceField(label="Zakres", choices=SCOPE, required=False)


# --- konfiguracja --------------------------------------------------------------------------


class TicketTypeForm(forms.ModelForm):
    workflow_code = forms.ChoiceField(label="Workflow")

    class Meta:
        model = TicketType
        fields = ["name", "code", "description", "workflow_code", "object_types", "order", "is_active"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2}), "object_types": forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        codes = Workflow.objects.order_by("code").values_list("code", "name").distinct()
        seen = {}
        for code, name in codes:
            seen.setdefault(code, name)
        self.fields["workflow_code"].choices = [(c, f"{n} ({c})") for c, n in seen.items()]
        if self.instance.pk:
            self.fields["code"].disabled = True


class WorkflowCreateForm(forms.Form):
    name = forms.CharField(label="Nazwa", max_length=100)
    code = forms.CharField(label="Kod", max_length=50, help_text="Małe litery, cyfry i _, np. awarie.")

    def clean_code(self):
        from apps.catalog.models import validate_code

        code = self.cleaned_data["code"]
        validate_code(code)
        if Workflow.objects.filter(code=code).exists():
            raise forms.ValidationError("Workflow o tym kodzie już istnieje.")
        return code


class WorkflowForm(forms.ModelForm):
    class Meta:
        model = Workflow
        fields = ["name", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}


class StateForm(forms.ModelForm):
    class Meta:
        model = State
        fields = ["name", "code", "category", "is_initial", "pauses_sla", "order"]


class TransitionEditForm(forms.ModelForm):
    class Meta:
        model = Transition
        fields = [
            "from_state",
            "to_state",
            "name",
            "permission",
            "allow_reporter",
            "require_comment",
            "require_assignee",
            "order",
        ]

    def __init__(self, *args, workflow=None, **kwargs):
        super().__init__(*args, **kwargs)
        states = State.objects.filter(workflow=workflow)
        self.fields["from_state"].queryset = states
        self.fields["to_state"].queryset = states

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("from_state") and cleaned.get("from_state") == cleaned.get("to_state"):
            self.add_error("to_state", "Przejście musi prowadzić do innego stanu.")
        return cleaned


StateFormSet = forms.inlineformset_factory(Workflow, State, form=StateForm, extra=0, can_delete=True)
TransitionFormSet = forms.inlineformset_factory(
    Workflow, Transition, form=TransitionEditForm, extra=0, can_delete=True
)
