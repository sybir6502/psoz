from django.contrib import admin

from .models import Ticket, TicketEvent, TicketType, Workflow


@admin.register(TicketType)
class TicketTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "workflow_code", "is_active")


@admin.register(Workflow)
class WorkflowAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "version", "status", "published_at")
    list_filter = ("status",)

    # Workflow edytuje się w edytorze aplikacji (wersjonowanie, walidacja publikacji).
    def has_change_permission(self, request, obj=None):
        return False


class TicketEventInline(admin.TabularInline):
    model = TicketEvent
    extra = 0
    can_delete = False
    readonly_fields = ("kind", "actor", "created_at", "from_state", "to_state", "transition_name", "data")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ("number", "title", "ticket_type", "state", "asset", "assignee", "created_at")
    list_filter = ("ticket_type", "state__category")
    search_fields = ("number", "title")
    readonly_fields = ("number", "workflow", "state", "created_at", "closed_at")
    autocomplete_fields = ("asset", "reporter", "assignee")
    inlines = [TicketEventInline]
