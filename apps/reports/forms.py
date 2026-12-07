import datetime

from django import forms
from django.utils import timezone

from apps.access import permissions as perms
from apps.access import services as access
from apps.catalog.models import Asset
from apps.tickets.models import TicketType


class DateInput(forms.DateInput):
    input_type = "date"


class ReportForm(forms.Form):
    date_from = forms.DateField(label="Od", required=False, widget=DateInput())
    date_to = forms.DateField(label="Do", required=False, widget=DateInput())
    asset = forms.ModelChoiceField(label="Obiekt (z podobiektami)", queryset=Asset.objects.none(), required=False, empty_label="wszystkie")
    ticket_type = forms.ModelChoiceField(label="Typ", queryset=TicketType.objects.none(), required=False, empty_label="wszystkie")

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["asset"].queryset = (
            access.assets_for(user, perms.TICKET_VIEW).filter(is_active=True, depth__lte=2).order_by("path")
        )
        self.fields["asset"].label_from_instance = lambda a: ("— " * a.depth) + a.name
        self.fields["ticket_type"].queryset = TicketType.objects.order_by("name")

    def period(self):
        """(od, do) jako daty; domyślnie ostatnie 90 dni."""
        today = timezone.localdate()
        data = self.cleaned_data if self.is_bound and self.is_valid() else {}
        date_to = data.get("date_to") or today
        date_from = data.get("date_from") or date_to - datetime.timedelta(days=89)
        if date_from > date_to:
            date_from, date_to = date_to, date_from
        return date_from, date_to
