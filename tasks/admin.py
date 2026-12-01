from django.contrib import admin
from .models import Task


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ('id', 'title', 'owner', 'hotel', 'category', 'priority', 'status', 'due_date', 'created_at')
    list_filter = ('status', 'priority', 'category')
    search_fields = ('title', 'description', 'owner__username', 'hotel__name')
    readonly_fields = ('start_date', 'completed_at', 'verified_at', 'created_at', 'updated_at')
