from django import forms
from django.contrib import admin

from .models import Role, RoleAssignment
from .permissions import PERMISSIONS


class RoleForm(forms.ModelForm):
    permissions = forms.MultipleChoiceField(
        label="Uprawnienia", choices=PERMISSIONS, widget=forms.CheckboxSelectMultiple, required=False
    )

    class Meta:
        model = Role
        fields = ["code", "name", "description", "permissions"]


class RoleAssignmentInline(admin.TabularInline):
    model = RoleAssignment
    extra = 0
    autocomplete_fields = ["user", "directory_group", "company", "scope"]


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    form = RoleForm
    list_display = ("name", "code", "permission_summary")
    search_fields = ("name", "code")
    inlines = [RoleAssignmentInline]

    @admin.display(description="uprawnienia")
    def permission_summary(self, obj):
        return ", ".join(obj.permission_labels)


@admin.register(RoleAssignment)
class RoleAssignmentAdmin(admin.ModelAdmin):
    list_display = ("role", "user", "directory_group", "company", "scope", "note")
    list_filter = ("role",)
    search_fields = ("user__username", "user__last_name", "directory_group__name", "company__name", "scope__name")
    autocomplete_fields = ["user", "directory_group", "company", "scope"]
