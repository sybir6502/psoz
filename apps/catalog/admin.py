from django.contrib import admin

from .models import Asset, AttributeDefinition, ObjectType


class AttributeDefinitionInline(admin.StackedInline):
    model = AttributeDefinition
    extra = 0
    fields = (
        ("code", "label", "data_type"),
        ("required", "is_active", "order"),
        ("section", "unit"),
        ("min_value", "max_value"),
        "options",
        "help_text",
    )


@admin.register(ObjectType)
class ObjectTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_active", "order")
    list_filter = ("is_active",)
    search_fields = ("name", "code")
    filter_horizontal = ("allowed_parent_types",)
    inlines = [AttributeDefinitionInline]


@admin.register(Asset)
class AssetAdmin(admin.ModelAdmin):
    list_display = ("indented_name", "code", "object_type", "is_active")
    list_filter = ("object_type", "is_active")
    search_fields = ("name", "code")
    autocomplete_fields = ("parent",)
    readonly_fields = ("id", "created_at", "updated_at")
    fields = ("object_type", "name", "code", "parent", "description", "attributes", "is_active", "id", "created_at", "updated_at")

    @admin.display(description="nazwa", ordering="path")
    def indented_name(self, obj):
        return f"{'— ' * obj.depth}{obj.name}"
