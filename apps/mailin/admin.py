from django.contrib import admin

from .models import InboundMessage


@admin.register(InboundMessage)
class InboundMessageAdmin(admin.ModelAdmin):
    list_display = ["received_at", "from_address", "subject", "result", "ticket"]
    list_filter = ["result"]
    search_fields = ["from_address", "subject", "message_id"]
    raw_id_fields = ["user", "ticket"]
