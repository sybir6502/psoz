from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import Company, DirectoryGroup, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ("username", "first_name", "last_name", "email", "source", "company", "is_active")
    list_filter = ("source", "is_active", "is_staff", "company", "directory_groups")
    search_fields = ("username", "first_name", "last_name", "email", "department")
    readonly_fields = ("ldap_dn", "last_directory_sync", "last_login", "date_joined")
    filter_horizontal = ("directory_groups", "groups", "user_permissions")
    fieldsets = BaseUserAdmin.fieldsets + (
        (
            "PSOZ",
            {
                "fields": (
                    "source",
                    "company",
                    "department",
                    "phone",
                    "directory_groups",
                    "ldap_dn",
                    "last_directory_sync",
                )
            },
        ),
    )
    add_fieldsets = BaseUserAdmin.add_fieldsets + (("PSOZ", {"fields": ("company", "email")}),)


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("name", "tax_id", "email", "phone", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "tax_id")


@admin.register(DirectoryGroup)
class DirectoryGroupAdmin(admin.ModelAdmin):
    list_display = ("name", "dn")
    search_fields = ("name", "dn")
