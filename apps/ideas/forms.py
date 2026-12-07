from django import forms

from .models import Idea


class IdeaForm(forms.ModelForm):
    class Meta:
        model = Idea
        fields = ["title", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 6})}


class DecisionForm(forms.ModelForm):
    class Meta:
        model = Idea
        fields = ["status", "response"]
        widgets = {"response": forms.Textarea(attrs={"rows": 3})}
        help_texts = {"response": "Widoczna dla wszystkich, np. dlaczego odrzucono albo kiedy planujemy."}


class FilterForm(forms.Form):
    STATUS_CHOICES = [("open", "Otwarte"), ("", "Wszystkie"), *Idea.Status.choices]
    SORT_CHOICES = [("support", "Najwięcej poparć"), ("new", "Najnowsze")]
    status = forms.ChoiceField(choices=STATUS_CHOICES, required=False)
    sort = forms.ChoiceField(choices=SORT_CHOICES, required=False)
    q = forms.CharField(required=False, widget=forms.TextInput(attrs={"placeholder": "Szukaj…"}))
