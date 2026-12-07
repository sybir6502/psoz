from django.contrib import admin

from .models import DocumentLink


@admin.register(DocumentLink)
class DocumentLinkAdmin(admin.ModelAdmin):
    list_display = ["title", "document_id", "status", "content_type", "object_id", "created_at"]
    list_filter = ["status", "content_type"]
    search_fields = ["title"]
    raw_id_fields = ["added_by", "attachment"]
