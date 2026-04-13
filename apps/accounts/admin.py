from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from apps.accounts.models import AccountUser, OAuthUserMapping


@admin.register(AccountUser)
class AccountUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        ("Enterprise Profile", {"fields": ("display_name", "employee_id")}),
    )
    list_display = ("username", "email", "display_name", "is_staff", "is_active")


@admin.register(OAuthUserMapping)
class OAuthUserMappingAdmin(admin.ModelAdmin):
    list_display = ("provider", "external_user_id", "external_username", "user", "updated_at")
    search_fields = ("external_user_id", "external_username", "user__username")
