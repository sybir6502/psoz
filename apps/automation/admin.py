from django.contrib import admin

from .models import Job, Rule


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = ("pk", "kind", "status", "attempts", "run_at", "finished_at")
    list_filter = ("status", "kind")
    readonly_fields = [f.name for f in Job._meta.fields]


@admin.register(Rule)
class RuleAdmin(admin.ModelAdmin):
    list_display = ("name", "trigger", "target", "is_active", "last_run_at", "next_run_at")
    list_filter = ("trigger", "is_active")
