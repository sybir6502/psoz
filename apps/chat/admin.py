from django.contrib import admin

from .models import Message


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ["created_at", "author", "content_type", "object_id", "is_internal"]
    list_filter = ["content_type", "is_internal"]
    search_fields = ["body"]
    raw_id_fields = ["author", "mentions"]
