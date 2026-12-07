from django.contrib import admin

from .models import Idea


@admin.register(Idea)
class IdeaAdmin(admin.ModelAdmin):
    list_display = ["title", "status", "author", "created_at"]
    list_filter = ["status"]
    search_fields = ["title", "description"]
    filter_horizontal = ["supporters"]
