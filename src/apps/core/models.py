from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from .validators import normalize_phone_e164, validate_metadata_dict, validate_pin


def generate_uuid_str() -> str:
    return str(uuid.uuid4())


def generate_public_token() -> str:
    # 24 bytes -> 32 caracteres URL-safe (192 bits de entropia)
    return secrets.token_urlsafe(24)


def default_access_link_expiry():
    ttl_minutes = getattr(settings, "MAGIC_LINK_TTL_MINUTES", 30)
    return timezone.now() + timedelta(minutes=ttl_minutes)


def organization_logo_upload_to(instance: "Organization", filename: str) -> str:
    ext = "png"
    if "." in filename:
        candidate = filename.rsplit(".", 1)[-1].lower()
        if candidate in {"png", "webp"}:
            ext = candidate
    return f"orgs/{instance.pk}/branding/logo_{uuid.uuid4()}.{ext}"


class TimestampedModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class OrganizationScopedQuerySet(models.QuerySet):
    def for_organization(self, organization):
        if organization is None:
            return self.none()
        org_id = organization.pk if hasattr(organization, "pk") else organization
        return self.filter(organization_id=org_id)


class OrganizationScopedManager(models.Manager.from_queryset(OrganizationScopedQuerySet)):
    pass


class Organization(TimestampedModel):
    name = models.CharField("Nome", max_length=255)
    slug = models.SlugField("Slug", max_length=100, unique=True)
    document = models.CharField("CNPJ/CPF", max_length=32, blank=True, default="")
    timezone = models.CharField("Fuso horário", max_length=64, default="America/Sao_Paulo")
    settings = models.JSONField(
        "Configurações",
        default=dict,
        blank=True,
        validators=[validate_metadata_dict],
    )
    logo = models.ImageField(
        "Logo da organização",
        upload_to=organization_logo_upload_to,
        max_length=255,
        null=True,
        blank=True,
    )
    is_active = models.BooleanField("Ativa", default=True)

    class Meta:
        verbose_name = "Organização"
        verbose_name_plural = "Organizações"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    @property
    def has_logo(self) -> bool:
        return bool(self.logo and self.logo.name)


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _normalize_optional_email(self, email: str | None) -> str | None:
        if email is None:
            return None
        cleaned = str(email).strip().lower()
        return cleaned or None

    def create_user(
        self,
        full_name: str = "",
        email: str | None = None,
        password: str | None = None,
        username: str | None = None,
        **extra_fields,
    ) -> "User":
        normalized_email = self._normalize_optional_email(email)
        internal_username = (username or "").strip() or generate_uuid_str()

        user = self.model(
            username=internal_username,
            email=normalized_email,
            full_name=(full_name or "").strip(),
            **extra_fields,
        )
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(
        self,
        email: str | None = None,
        full_name: str = "Administrador",
        password: str | None = None,
        username: str | None = None,
        **extra_fields,
    ) -> "User":
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superusuário precisa ter is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superusuário precisa ter is_superuser=True.")
        if not email or not str(email).strip():
            raise ValueError("Superusuário precisa de um endereço de e-mail válido.")
        if not password:
            raise ValueError("Superusuário precisa de uma senha definida.")

        return self.create_user(
            full_name=full_name,
            email=email,
            password=password,
            username=username,
            **extra_fields,
        )


class User(TimestampedModel, AbstractBaseUser, PermissionsMixin):
    username = models.CharField(
        "Identificador interno",
        max_length=36,
        unique=True,
        default=generate_uuid_str,
        editable=False,
    )
    email = models.EmailField("E-mail", unique=True, null=True, blank=True)
    full_name = models.CharField("Nome completo", max_length=255)
    pin_hash = models.CharField("Hash do PIN", max_length=255, blank=True, default="")
    pin_failed_attempts = models.PositiveSmallIntegerField("Tentativas inválidas de PIN", default=0)
    pin_locked_until = models.DateTimeField("PIN bloqueado até", null=True, blank=True)
    is_active = models.BooleanField("Ativo", default=True)
    is_staff = models.BooleanField("Acesso ao admin", default=False)

    objects = UserManager()

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["email", "full_name"]

    class Meta:
        verbose_name = "Usuário"
        verbose_name_plural = "Usuários"
        ordering = ["full_name", "created_at"]
        constraints = [
            models.UniqueConstraint(
                Lower("email"),
                condition=Q(email__isnull=False) & ~Q(email=""),
                name="uniq_core_user_email_ci",
            ),
        ]

    def __str__(self) -> str:
        return self.full_name or self.email or self.username

    def save(self, *args, **kwargs):
        if self.email is not None:
            cleaned = self.email.strip().lower()
            self.email = cleaned or None
        if not self.username:
            self.username = generate_uuid_str()
        super().save(*args, **kwargs)

    @property
    def has_pin(self) -> bool:
        return bool(self.pin_hash)

    def set_pin(self, raw_pin: str) -> None:
        cleaned = validate_pin(raw_pin)
        self.pin_hash = make_password(cleaned)
        self.pin_failed_attempts = 0
        self.pin_locked_until = None

    def clear_pin(self) -> None:
        self.pin_hash = ""
        self.pin_failed_attempts = 0
        self.pin_locked_until = None

    def check_pin(self, raw_pin: str) -> bool:
        if not self.pin_hash or raw_pin is None:
            return False
        return check_password(str(raw_pin).strip(), self.pin_hash)

    def is_pin_locked(self, now=None) -> bool:
        if self.pin_locked_until is None:
            return False
        reference = now or timezone.now()
        return self.pin_locked_until > reference

    def register_pin_failure(self, now=None) -> None:
        reference = now or timezone.now()
        max_attempts = getattr(settings, "PIN_MAX_FAILED_ATTEMPTS", 5)
        lock_minutes = getattr(settings, "PIN_LOCK_DURATION_MINUTES", 15)

        self.pin_failed_attempts += 1
        if self.pin_failed_attempts >= max_attempts:
            self.pin_locked_until = reference + timedelta(minutes=lock_minutes)
        self.save(update_fields=["pin_failed_attempts", "pin_locked_until", "updated_at"])

    def reset_pin_failures(self) -> None:
        if self.pin_failed_attempts != 0 or self.pin_locked_until is not None:
            self.pin_failed_attempts = 0
            self.pin_locked_until = None
            self.save(update_fields=["pin_failed_attempts", "pin_locked_until", "updated_at"])


class UserPhone(TimestampedModel):
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="phones",
        verbose_name="Usuário",
    )
    phone_e164 = models.CharField(
        "Telefone (E.164)",
        max_length=20,
        unique=True,
        db_index=True,
    )
    label = models.CharField("Rótulo", max_length=50, default="Principal")
    is_primary = models.BooleanField("Principal", default=False)
    is_active = models.BooleanField("Ativo", default=True)
    verified_at = models.DateTimeField("Verificado em", null=True, blank=True)

    class Meta:
        verbose_name = "Telefone do Usuário"
        verbose_name_plural = "Telefones dos Usuários"
        ordering = ["-is_primary", "-is_active", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(is_primary=True),
                name="uniq_core_primary_phone_per_user",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.phone_e164} ({self.label})"

    @property
    def whatsapp_digits(self) -> str:
        return re.sub(r"\D", "", self.phone_e164)

    def clean(self) -> None:
        super().clean()
        self.phone_e164 = normalize_phone_e164(self.phone_e164)

    def save(self, *args, **kwargs):
        self.phone_e164 = normalize_phone_e164(self.phone_e164)
        super().save(*args, **kwargs)

    @classmethod
    def set_primary(cls, phone: "UserPhone") -> None:
        """Promove um telefone a principal resetando o anterior atomicamente."""
        with transaction.atomic():
            cls.objects.filter(user_id=phone.user_id, is_primary=True).exclude(
                pk=phone.pk
            ).update(is_primary=False, updated_at=timezone.now())
            if not phone.is_primary:
                phone.is_primary = True
                phone.save(update_fields=["is_primary", "updated_at"])


class Membership(TimestampedModel):
    class Role(models.TextChoices):
        ADMIN = "admin", "Administrador"
        MANAGER = "manager", "Gestor"
        TECHNICIAN = "technician", "Técnico"

    MANAGEMENT_ROLES = {Role.ADMIN, Role.MANAGER}

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="memberships",
        verbose_name="Usuário",
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="memberships",
        verbose_name="Organização",
    )
    role = models.CharField("Papel", max_length=20, choices=Role.choices, default=Role.TECHNICIAN)
    is_active = models.BooleanField("Ativo", default=True)
    metadata = models.JSONField(
        "Metadados",
        default=dict,
        blank=True,
        validators=[validate_metadata_dict],
    )

    objects = OrganizationScopedManager()

    class Meta:
        verbose_name = "Vínculo de Organização"
        verbose_name_plural = "Vínculos de Organização"
        ordering = ["user__full_name", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "organization"],
                name="uniq_core_membership_user_org",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user} @ {self.organization} ({self.get_role_display()})"

    @property
    def is_management(self) -> bool:
        return self.role in self.MANAGEMENT_ROLES

    def clean(self) -> None:
        super().clean()
        if self.role in self.MANAGEMENT_ROLES and self.user_id:
            if not self.user.email:
                raise ValidationError(
                    {"role": "Usuários com papel Administrador ou Gestor precisam de e-mail."}
                )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class AccessLinkToken(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    token_hash = models.CharField("Hash do token", max_length=64, unique=True, db_index=True)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="access_link_tokens",
        verbose_name="Usuário",
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="access_link_tokens",
        verbose_name="Organização",
    )
    phone = models.ForeignKey(
        UserPhone,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="access_link_tokens",
        verbose_name="Telefone",
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_access_link_tokens",
        verbose_name="Gerado por",
    )
    expires_at = models.DateTimeField("Expira em", default=default_access_link_expiry)
    used_at = models.DateTimeField("Usado em", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = OrganizationScopedManager()

    class Meta:
        verbose_name = "Token de Link de Acesso"
        verbose_name_plural = "Tokens de Link de Acesso"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Link para {self.user} ({self.organization})"

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    @property
    def is_used(self) -> bool:
        return self.used_at is not None

    def is_expired(self, now=None) -> bool:
        return self.expires_at <= (now or timezone.now())

    def clean(self) -> None:
        super().clean()
        if self.phone_id and self.user_id and self.phone.user_id != self.user_id:
            raise ValidationError("O telefone selecionado não pertence ao usuário informado.")

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class Client(TimestampedModel):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="clients",
        verbose_name="Organização",
    )
    name = models.CharField("Nome", max_length=255)
    document = models.CharField("CNPJ/CPF", max_length=32, blank=True, default="")
    contact_name = models.CharField("Contato", max_length=255, blank=True, default="")
    contact_phone = models.CharField("Telefone de contato", max_length=32, blank=True, default="")
    is_active = models.BooleanField("Ativo", default=True)
    metadata = models.JSONField(
        "Metadados",
        default=dict,
        blank=True,
        validators=[validate_metadata_dict],
    )

    objects = OrganizationScopedManager()

    class Meta:
        verbose_name = "Cliente"
        verbose_name_plural = "Clientes"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Site(TimestampedModel):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="sites",
        verbose_name="Organização",
    )
    client = models.ForeignKey(
        Client,
        on_delete=models.CASCADE,
        related_name="sites",
        verbose_name="Cliente",
    )
    name = models.CharField("Nome da unidade", max_length=255)
    address = models.CharField("Endereço", max_length=255, blank=True, default="")
    city = models.CharField("Cidade", max_length=120, blank=True, default="")
    state = models.CharField("Estado", max_length=64, blank=True, default="")
    is_active = models.BooleanField("Ativa", default=True)
    metadata = models.JSONField(
        "Metadados",
        default=dict,
        blank=True,
        validators=[validate_metadata_dict],
    )

    objects = OrganizationScopedManager()

    class Meta:
        verbose_name = "Unidade"
        verbose_name_plural = "Unidades"
        ordering = ["client__name", "name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.client.name})"

    def clean(self) -> None:
        super().clean()
        if self.client_id and self.organization_id:
            if self.client.organization_id != self.organization_id:
                raise ValidationError(
                    {"client": "A unidade deve pertencer à mesma organização do cliente."}
                )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class Asset(TimestampedModel):
    class Status(models.TextChoices):
        ACTIVE = "active", "Ativo"
        MAINTENANCE = "maintenance", "Em manutenção"
        INACTIVE = "inactive", "Inativo"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="assets",
        verbose_name="Organização",
    )
    site = models.ForeignKey(
        Site,
        on_delete=models.CASCADE,
        related_name="assets",
        verbose_name="Unidade",
    )
    name = models.CharField("Nome do ativo", max_length=255)
    code = models.CharField("Código / Patrimônio", max_length=100, blank=True, default="")
    category = models.CharField("Categoria", max_length=120, blank=True, default="")
    status = models.CharField(
        "Status",
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    public_token = models.CharField(
        "Token público",
        max_length=43,
        unique=True,
        db_index=True,
        default=generate_public_token,
        editable=False,
    )
    metadata = models.JSONField(
        "Metadados",
        default=dict,
        blank=True,
        validators=[validate_metadata_dict],
    )
    is_active = models.BooleanField("Ativo no cadastro", default=True)

    objects = OrganizationScopedManager()

    class Meta:
        verbose_name = "Ativo"
        verbose_name_plural = "Ativos"
        ordering = ["site__client__name", "site__name", "name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.code})" if self.code else self.name

    @property
    def public_url(self) -> str:
        base = getattr(settings, "QR_BASE_URL", "https://q.garciamaia.com.br").rstrip("/")
        return f"{base}/{self.public_token}"

    def clean(self) -> None:
        super().clean()
        if self.site_id and self.organization_id:
            if self.site.organization_id != self.organization_id:
                raise ValidationError(
                    {"site": "O ativo deve pertencer à mesma organização da unidade."}
                )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)
