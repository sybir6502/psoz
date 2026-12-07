import json

from django import forms
from django.utils import timezone

from apps.catalog.models import Asset, ObjectType
from apps.tickets.models import Ticket, TicketType

from . import actions as action_lib
from . import logic
from .models import BusinessCalendar, Holiday, Rule


class RuleForm(forms.ModelForm):
    advanced_condition = forms.CharField(
        label="Warunek zaawansowany (JSONLogic)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 4, "spellcheck": "false"}),
        help_text="Jeśli wypełnione, zastępuje warunki z wierszy powyżej.",
    )

    class Meta:
        model = Rule
        fields = [
            "name",
            "description",
            "is_active",
            "trigger",
            "target",
            "frequency",
            "at_time",
            "weekday",
            "event",
            "timer_basis",
            "timer_minutes",
            "business_time",
            "calendar",
            "scope",
            "object_types",
            "ticket_types",
            "condition_mode",
            "once_per_target",
            "max_actions_per_run",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 2}),
            "at_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "object_types": forms.CheckboxSelectMultiple,
            "ticket_types": forms.CheckboxSelectMultiple,
            "condition_mode": forms.Select(choices=[("and", "wszystkie warunki (I)"), ("or", "dowolny warunek (LUB)")]),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["scope"].queryset = Asset.objects.filter(is_active=True).select_related("object_type")
        self.fields["object_types"].queryset = ObjectType.objects.filter(is_active=True)
        self.fields["ticket_types"].queryset = TicketType.objects.filter(is_active=True)
        if self.instance.pk and self.instance.condition and not self.instance.condition_rows:
            self.fields["advanced_condition"].initial = json.dumps(self.instance.condition, ensure_ascii=False, indent=2)

    def clean_advanced_condition(self):
        raw = self.cleaned_data["advanced_condition"].strip()
        if not raw:
            return None
        try:
            condition = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise forms.ValidationError(f"To nie jest poprawny JSON: {exc}")
        error = logic.validate(condition)
        if error:
            raise forms.ValidationError(error)
        return condition


FIELD_HELP = "np. asset.attributes.ostatni_przeglad albo ticket.priority"


class ConditionRowForm(forms.Form):
    field = forms.CharField(label="Pole", required=False, widget=forms.TextInput(attrs={"list": "rule-fields"}))
    op = forms.ChoiceField(label="Warunek", choices=logic.OPERATORS, required=False)
    value = forms.CharField(
        label="Wartość",
        required=False,
        help_text="Liczba, tekst albo @pole (np. @asset.attributes.okres_przegladu).",
    )


ConditionRowFormSet = forms.formset_factory(ConditionRowForm, extra=0, can_delete=True)


class ActionForm(forms.Form):
    type = forms.ChoiceField(label="Akcja", choices=action_lib.ACTION_TYPES)
    ticket_type = forms.ChoiceField(label="Typ zgłoszenia", required=False)
    title = forms.CharField(label="Tytuł", required=False, help_text="Można używać np. {{ asset.name }}.")
    recipients = forms.CharField(label="Odbiorcy", required=False, help_text=action_lib.RECIPIENT_HELP)
    subject = forms.CharField(label="Temat", required=False)
    message = forms.CharField(
        label="Treść / opis",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Szablon, np. {{ ticket.number }}, {{ asset.attributes.ostatni_przeglad }}.",
    )
    priority = forms.TypedChoiceField(
        label="Priorytet", required=False, coerce=int, empty_value=None, choices=[("", "—")] + Ticket.Priority.choices
    )
    user = forms.CharField(label="Osoba (login)", required=False)
    company = forms.CharField(label="Firma (nazwa)", required=False)
    transition = forms.CharField(label="Przejście (nazwa przycisku)", required=False)
    attribute = forms.CharField(label="Atrybut (kod)", required=False)
    value = forms.CharField(label="Wartość atrybutu", required=False, help_text="Np. {{ today }}.")
    skip_if_open = forms.BooleanField(label="Nie twórz, jeśli jest już otwarte zgłoszenie tego typu", required=False, initial=True)
    internal = forms.BooleanField(label="Komentarz wewnętrzny", required=False, initial=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["ticket_type"].choices = [("", "—")] + list(
            TicketType.objects.filter(is_active=True).values_list("code", "name")
        )

    def to_action(self):
        data = {k: v for k, v in self.cleaned_data.items() if k != "DELETE" and v not in ("", None)}
        kind = data["type"]
        keep = {
            "create_ticket": {"ticket_type", "title", "message", "priority", "skip_if_open"},
            "notify": {"recipients", "subject", "message"},
            "comment": {"message", "internal"},
            "set_priority": {"priority"},
            "assign": {"user", "company"},
            "transition": {"transition"},
            "set_attribute": {"attribute", "value"},
        }[kind]
        action = {"type": kind}
        for key in keep:
            if key in ("skip_if_open", "internal"):
                action[key] = bool(self.cleaned_data.get(key))
            elif key in data:
                action[key] = data[key]
        if kind == "create_ticket" and "message" in action:
            action["description"] = action.pop("message")
        return action

    @staticmethod
    def initial_from(action):
        initial = dict(action)
        if action.get("type") == "create_ticket" and "description" in action:
            initial["message"] = action["description"]
        return initial

    def clean(self):
        cleaned = super().clean()
        if self.errors or cleaned.get("DELETE"):
            return cleaned
        for error in action_lib.validate_action(self.to_action()):
            self.add_error(None, error)
        return cleaned


ActionFormSet = forms.formset_factory(ActionForm, extra=0, can_delete=True)


def save_rule(form, rows, actions_formset):
    rule = form.save(commit=False)
    rule.condition_rows = [
        {k: f.cleaned_data.get(k, "") for k in ("field", "op", "value")}
        for f in rows.forms
        if f.cleaned_data and not f.cleaned_data.get("DELETE") and f.cleaned_data.get("field")
    ]
    advanced = form.cleaned_data.get("advanced_condition")
    if advanced is not None:
        rule.condition, rule.condition_rows = advanced, []
    else:
        rule.condition = logic.rows_to_logic(rule.condition_rows, rule.condition_mode)
    rule.actions = [
        f.to_action() for f in actions_formset.forms if f.cleaned_data and not f.cleaned_data.get("DELETE")
    ]
    from .engine import next_run

    rule.next_run_at = next_run(rule, timezone.now()) if rule.trigger == Rule.Trigger.SCHEDULE else None
    rule.save()
    form.save_m2m()
    return rule


class CalendarForm(forms.ModelForm):
    class Meta:
        model = BusinessCalendar
        fields = ["name", "polish_holidays"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        hours = self.instance.hours or {}
        for day, label in enumerate(BusinessCalendar.WEEKDAYS):
            start, end = hours.get(str(day), ["", ""])
            self.fields[f"start_{day}"] = forms.TimeField(
                label=f"{label} od", required=False, initial=start, widget=forms.TimeInput(attrs={"type": "time"})
            )
            self.fields[f"end_{day}"] = forms.TimeField(
                label="do", required=False, initial=end, widget=forms.TimeInput(attrs={"type": "time"})
            )

    def day_fields(self):
        return [
            (label, self[f"start_{d}"], self[f"end_{d}"]) for d, label in enumerate(BusinessCalendar.WEEKDAYS)
        ]

    def clean(self):
        cleaned = super().clean()
        hours = {}
        for day in range(7):
            start, end = cleaned.get(f"start_{day}"), cleaned.get(f"end_{day}")
            if bool(start) != bool(end):
                self.add_error(f"end_{day}", "Podaj obie godziny albo żadną (dzień wolny).")
            elif start and end:
                if start >= end:
                    self.add_error(f"end_{day}", "Koniec musi być po początku.")
                hours[str(day)] = [start.strftime("%H:%M"), end.strftime("%H:%M")]
        self.instance.hours = hours
        return cleaned


HolidayFormSet = forms.inlineformset_factory(
    BusinessCalendar,
    Holiday,
    fields=["date", "name"],
    extra=0,
    can_delete=True,
    widgets={"date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")},
)
