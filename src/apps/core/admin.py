from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import (
    AccessLinkToken,
    Asset,
    Client,
    Membership,
    Organization,
    Site,
    User,
    UserPhone,
)


class UserPhoneInline(admin.TabularInline):
    model = UserPhone
    extra = 0
    fields = ("phone_e164", "label", "is_primary", "is_active", "verified_at")
    readonly_fields = ("verified_at",)


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ("full_name", "email")
    list_display = ("full_name", "email", "username", "is_active", "is_staff", "has_pin_display")
    list_filter = ("is_active", "is_staff", "is_superuser")
    search_fields = ("full_name", "email", "username", "phones__phone_e164")
    readonly_fields = ("username", "last_login", "created_at", "updated_at", "pin_failed_attempts", "pin_locked_until")
    inlines = [UserPhoneInline]

    fieldsets = (
        ("Identificação", {"fields": ("username", "full_name", "email", "password")}),
        ("Segurança de Campo (PIN)", {"fields": ("pin_failed_attempts", "pin_locked_until")}),
        ("Permissões", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Auditoria", {"fields": ("last_login", "created_at", "updated_at")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("full_name", "email", "password1", "password2", "is_active", "is_staff"),
            },
        ),
    )

    @admin.display(boolean=True, description="PIN configurado")
    def has_pin_display(self, obj: User) -> bool:
        return obj.has_pin


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "document", "timezone", "has_logo_display", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "slug", "document")
    prepopulated_fields = {"slug": ("name",)}
    fields = ("name", "slug", "document", "timezone", "logo", "settings", "is_active")

    @admin.display(boolean=True, description="Logo")
    def has_logo_display(self, obj: Organization) -> bool:
        return obj.has_logo


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "organization", "role", "is_active", "created_at")
    list_filter = ("role", "is_active", "organization")
    search_fields = ("user__full_name", "user__email", "organization__name")


@admin.register(UserPhone)
class UserPhoneAdmin(admin.ModelAdmin):
    list_display = ("phone_e164", "user", "label", "is_primary", "is_active", "verified_at")
    list_filter = ("is_active", "is_primary")
    search_fields = ("phone_e164", "user__full_name", "user__email")
    readonly_fields = ("verified_at",)


@admin.register(AccessLinkToken)
class AccessLinkTokenAdmin(admin.ModelAdmin):
    list_display = ("user", "organization", "phone", "created_by", "expires_at", "used_at", "created_at")
    list_filter = ("organization", "used_at")
    search_fields = ("user__full_name", "phone__phone_e164")
    readonly_fields = ("token_hash", "user", "organization", "phone", "created_by", "expires_at", "used_at", "created_at")

    def has_add_permission(self, request):
        return False


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ("name", "organization", "document", "contact_name", "is_active")
    list_filter = ("is_active", "organization")
    search_fields = ("name", "document", "contact_name")


@admin.register(Site)
class SiteAdmin(admin.ModelAdmin):
    list_display = ("name", "client", "organization", "city", "state", "is_active")
    list_filter = ("is_active", "organization", "state")
    search_fields = ("name", "client__name", "city")


@admin.register(Asset)
class AssetAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "category", "status", "site", "organization", "is_active")
    list_filter = ("status", "is_active", "organization")
    search_fields = ("name", "code", "category", "public_token", "site__name")
    readonly_fields = ("public_token",)
