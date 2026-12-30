from __future__ import annotations

import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.verticals.registry import vertical_registry

from .models import Asset, Client, Membership, Organization, Site, User, UserPhone
from .services.organization_settings import (
    COUNCIL_TYPE_CHOICES,
    build_updated_organization_settings,
    get_organization_institutional_profile,
    get_organization_rt_profile,
)
from .validators import normalize_phone_e164

INPUT_CLASS = (
    "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 "
    "shadow-sm focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
)
TEXTAREA_CLASS = f"{INPUT_CLASS} font-mono text-xs"
CHECKBOX_CLASS = "h-4 w-4 rounded border-slate-300 text-slate-900 focus:ring-slate-900"


class JSONMetadataField(forms.CharField):
    """Campo de texto que valida e serializa objetos JSON para campos JSONB."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault(
            "widget",
            forms.Textarea(
                attrs={
                    "rows": 4,
                    "class": TEXTAREA_CLASS,
                    "placeholder": '{"chave": "valor"}',
                }
            ),
        )
        super().__init__(*args, **kwargs)

    def prepare_value(self, value):
        if value is None or value == "":
            return "{}"
        if isinstance(value, str):
            return value
        return json.dumps(value, ensure_ascii=False, indent=2)

    def clean(self, value):
        raw = super().clean(value)
        if not raw or not raw.strip():
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"JSON inválido: {exc.msg}.") from exc
        if not isinstance(parsed, dict):
            raise ValidationError("Os metadados devem ser um objeto JSON (ex.: {\"chave\": \"valor\"}).")
        return parsed


class LoginForm(forms.Form):
    email = forms.EmailField(
        label="E-mail",
        widget=forms.EmailInput(
            attrs={
                "class": INPUT_CLASS,
                "placeholder": "gestor@empresa.com.br",
                "autocomplete": "email",
                "autofocus": True,
            }
        ),
    )
    password = forms.CharField(
        label="Senha",
        widget=forms.PasswordInput(
            attrs={
                "class": INPUT_CLASS,
                "placeholder": "••••••••",
                "autocomplete": "current-password",
            }
        ),
    )


class MemberCreateForm(forms.Form):
    full_name = forms.CharField(
        label="Nome completo",
        max_length=255,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Ex.: João da Silva"}),
    )
    role = forms.ChoiceField(
        label="Papel na organização",
        choices=Membership.Role.choices,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    email = forms.EmailField(
        label="E-mail (obrigatório para Administrador/Gestor; opcional para Técnico)",
        required=False,
        widget=forms.EmailInput(
            attrs={"class": INPUT_CLASS, "placeholder": "nome@empresa.com.br"}
        ),
    )
    password = forms.CharField(
        label="Senha inicial (opcional para técnico)",
        required=False,
        widget=forms.PasswordInput(attrs={"class": INPUT_CLASS, "autocomplete": "new-password"}),
    )
    initial_phone = forms.CharField(
        label="Telefone inicial (E.164, opcional)",
        required=False,
        widget=forms.TextInput(
            attrs={"class": INPUT_CLASS, "placeholder": "+5511999999999"}
        ),
    )
    initial_phone_label = forms.CharField(
        label="Rótulo do telefone",
        required=False,
        initial="Principal",
        max_length=50,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Principal"}),
    )
    metadata = JSONMetadataField(label="Metadados (JSON)")

    def __init__(self, *args, organization: Organization, actor_role: str, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.actor_role = actor_role
        if actor_role == Membership.Role.MANAGER:
            self.fields["role"].choices = [
                (Membership.Role.MANAGER, Membership.Role.MANAGER.label),
                (Membership.Role.TECHNICIAN, Membership.Role.TECHNICIAN.label),
            ]

    def clean_role(self):
        role = self.cleaned_data["role"]
        if self.actor_role == Membership.Role.MANAGER and role == Membership.Role.ADMIN:
            raise ValidationError("Gestores não podem criar usuários administradores.")
        return role

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        return email or None

    def clean_initial_phone(self):
        raw = (self.cleaned_data.get("initial_phone") or "").strip()
        if not raw:
            return ""
        normalized = normalize_phone_e164(raw)
        if UserPhone.objects.filter(phone_e164=normalized).exists():
            raise ValidationError("Este telefone já está cadastrado para outro usuário.")
        return normalized

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get("role")
        email = cleaned.get("email")
        password = cleaned.get("password")

        if role in Membership.MANAGEMENT_ROLES and not email:
            self.add_error("email", "E-mail é obrigatório para Administrador e Gestor.")

        if email:
            existing_user = User.objects.filter(email__iexact=email).first()
            if existing_user and Membership.objects.filter(
                user=existing_user, organization=self.organization
            ).exists():
                self.add_error("email", "Este usuário já faz parte desta organização.")
            elif existing_user is None and role in Membership.MANAGEMENT_ROLES and not password:
                self.add_error(
                    "password",
                    "Defina uma senha inicial para o novo Administrador ou Gestor.",
                )

        return cleaned

    @transaction.atomic
    def save(self) -> Membership:
        email = self.cleaned_data.get("email")
        full_name = self.cleaned_data["full_name"].strip()
        password = self.cleaned_data.get("password") or None
        role = self.cleaned_data["role"]
        metadata = self.cleaned_data.get("metadata") or {}
        phone_e164 = self.cleaned_data.get("initial_phone")
        phone_label = (self.cleaned_data.get("initial_phone_label") or "Principal").strip()

        user = User.objects.filter(email__iexact=email).first() if email else None
        if user is None:
            user = User.objects.create_user(
                full_name=full_name,
                email=email,
                password=password,
            )

        membership = Membership.objects.create(
            user=user,
            organization=self.organization,
            role=role,
            metadata=metadata,
            is_active=True,
        )

        if phone_e164:
            is_primary = not user.phones.filter(is_primary=True).exists()
            UserPhone.objects.create(
                user=user,
                phone_e164=phone_e164,
                label=phone_label or "Principal",
                is_primary=is_primary,
                is_active=True,
            )

        return membership


class MemberEditForm(forms.Form):
    full_name = forms.CharField(
        label="Nome completo",
        max_length=255,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS}),
    )
    role = forms.ChoiceField(
        label="Papel na organização",
        choices=Membership.Role.choices,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    email = forms.EmailField(
        label="E-mail",
        required=False,
        widget=forms.EmailInput(attrs={"class": INPUT_CLASS}),
    )
    new_password = forms.CharField(
        label="Nova senha (opcional)",
        required=False,
        widget=forms.PasswordInput(attrs={"class": INPUT_CLASS, "autocomplete": "new-password"}),
    )
    is_active = forms.BooleanField(
        label="Vínculo ativo nesta organização",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
    )
    metadata = JSONMetadataField(label="Metadados (JSON)")

    def __init__(
        self,
        *args,
        membership: Membership,
        actor_membership: Membership,
        **kwargs,
    ):
        self.membership = membership
        self.actor_membership = actor_membership
        initial = kwargs.setdefault("initial", {})
        initial.setdefault("full_name", membership.user.full_name)
        initial.setdefault("role", membership.role)
        initial.setdefault("email", membership.user.email or "")
        initial.setdefault("is_active", membership.is_active)
        initial.setdefault("metadata", membership.metadata)
        super().__init__(*args, **kwargs)

        if actor_membership.role == Membership.Role.MANAGER:
            self.fields["role"].choices = [
                (Membership.Role.MANAGER, Membership.Role.MANAGER.label),
                (Membership.Role.TECHNICIAN, Membership.Role.TECHNICIAN.label),
            ]

    def clean_role(self):
        role = self.cleaned_data["role"]
        if (
            self.actor_membership.role == Membership.Role.MANAGER
            and role == Membership.Role.ADMIN
        ):
            raise ValidationError("Gestores não podem promover usuários a Administrador.")
        return role

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower() or None
        if email and User.objects.filter(email__iexact=email).exclude(pk=self.membership.user_id).exists():
            raise ValidationError("Este e-mail já está em uso por outro usuário.")
        return email

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get("role")
        email = cleaned.get("email")
        is_active = cleaned.get("is_active")

        if role in Membership.MANAGEMENT_ROLES and not email:
            self.add_error("email", "E-mail é obrigatório para Administrador e Gestor.")

        if self.membership.user_id == self.actor_membership.user_id and not is_active:
            self.add_error("is_active", "Você não pode desativar o seu próprio vínculo.")

        return cleaned

    @transaction.atomic
    def save(self) -> Membership:
        user = self.membership.user
        user.full_name = self.cleaned_data["full_name"].strip()
        user.email = self.cleaned_data.get("email")
        new_password = self.cleaned_data.get("new_password")
        if new_password:
            user.set_password(new_password)
        user.save()

        self.membership.role = self.cleaned_data["role"]
        self.membership.is_active = bool(self.cleaned_data.get("is_active"))
        self.membership.metadata = self.cleaned_data.get("metadata") or {}
        self.membership.save()
        return self.membership


class UserPhoneForm(forms.ModelForm):
    class Meta:
        model = UserPhone
        fields = ["phone_e164", "label", "is_primary"]
        widgets = {
            "phone_e164": forms.TextInput(
                attrs={"class": INPUT_CLASS, "placeholder": "+5511999999999"}
            ),
            "label": forms.TextInput(
                attrs={"class": INPUT_CLASS, "placeholder": "Principal, Corporativo, Reserva..."}
            ),
            "is_primary": forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
        }

    def __init__(self, *args, user: User, **kwargs):
        self.target_user = user
        super().__init__(*args, **kwargs)

    def clean_phone_e164(self):
        normalized = normalize_phone_e164(self.cleaned_data.get("phone_e164", ""))
        qs = UserPhone.objects.filter(phone_e164=normalized)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise ValidationError("Este telefone já está cadastrado no sistema.")
        return normalized

    @transaction.atomic
    def save(self, commit=True):
        phone = super().save(commit=False)
        phone.user = self.target_user
        wants_primary = phone.is_primary or not self.target_user.phones.filter(is_primary=True).exists()
        phone.is_primary = False
        if commit:
            phone.save()
            if wants_primary:
                UserPhone.set_primary(phone)
        return phone


class ClientForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = ["name", "document", "contact_name", "contact_phone"]
        widgets = {
            "name": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "document": forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "CNPJ ou CPF"}),
            "contact_name": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "contact_phone": forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "+5511999999999"}),
        }


class SiteForm(forms.ModelForm):
    class Meta:
        model = Site
        fields = ["client", "name", "address", "city", "state"]
        widgets = {
            "client": forms.Select(attrs={"class": INPUT_CLASS}),
            "name": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "address": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "city": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "state": forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "SP"}),
        }

    def __init__(self, *args, organization: Organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.fields["client"].queryset = Client.objects.for_organization(organization).order_by("name")


class AssetForm(forms.ModelForm):
    class Meta:
        model = Asset
        fields = ["site", "name", "code", "category", "status"]
        widgets = {
            "site": forms.Select(attrs={"class": INPUT_CLASS}),
            "name": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "code": forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Ex.: PAT-001"}),
            "category": forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Categoria livre"}),
            "status": forms.Select(attrs={"class": INPUT_CLASS}),
        }

    def __init__(self, *args, organization: Organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.fields["site"].queryset = (
            Site.objects.for_organization(organization)
            .select_related("client")
            .order_by("client__name", "name")
        )


class OrganizationSettingsForm(forms.Form):
    # Dados institucionais da organização (cabeçalho de relatórios futuros)
    name = forms.CharField(
        label="Razão social / Nome da organização",
        max_length=255,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS}),
    )
    document = forms.CharField(
        label="CNPJ / CPF",
        max_length=32,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "00.000.000/0001-00"}),
    )
    timezone = forms.CharField(
        label="Fuso horário (IANA)",
        max_length=64,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "America/Sao_Paulo"}),
    )
    institutional_trade_name = forms.CharField(
        label="Nome fantasia (cabeçalho dos laudos)",
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Opcional"}),
    )
    institutional_phone = forms.CharField(
        label="Telefone comercial",
        max_length=32,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "+551133334444"}),
    )
    institutional_email = forms.EmailField(
        label="E-mail comercial",
        required=False,
        widget=forms.EmailInput(attrs={"class": INPUT_CLASS, "placeholder": "contato@empresa.com.br"}),
    )
    institutional_address = forms.CharField(
        label="Endereço comercial",
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Rua, número, cidade/UF"}),
    )
    institutional_website = forms.URLField(
        label="Site institucional",
        required=False,
        assume_scheme="https",
        widget=forms.URLInput(attrs={"class": INPUT_CLASS, "placeholder": "https://empresa.com.br"}),
    )

    # Logo da organização
    logo_file = forms.FileField(
        label="Enviar nova logo (PNG, WebP ou JPG — máx. 5 MB)",
        required=False,
        widget=forms.ClearableFileInput(
            attrs={
                "class": (
                    "block w-full text-sm text-slate-700 file:mr-3 file:rounded-lg "
                    "file:border-0 file:bg-slate-900 file:px-3 file:py-2 file:text-xs "
                    "file:font-semibold file:text-white hover:file:bg-slate-800"
                ),
                "accept": "image/png,image/webp,image/jpeg",
            }
        ),
    )

    # Responsável Técnico (RT)
    rt_name = forms.CharField(
        label="Nome do Responsável Técnico (RT)",
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Ex.: Eng. Carlos Silva"}),
    )
    rt_title = forms.CharField(
        label="Cargo / Título profissional",
        max_length=120,
        required=False,
        widget=forms.TextInput(
            attrs={"class": INPUT_CLASS, "placeholder": "Ex.: Engenheiro Mecânico / Técnico em Refrigeração"}
        ),
    )
    rt_council_type = forms.ChoiceField(
        label="Conselho profissional",
        required=False,
        choices=COUNCIL_TYPE_CHOICES,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    rt_council_registration = forms.CharField(
        label="Registro no conselho (CREA / CFT)",
        max_length=80,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Ex.: CREA-SP 5069123456"}),
    )
    rt_default_art_trt = forms.CharField(
        label="ART / TRT padrão",
        max_length=80,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Ex.: ART 28027230260012345"}),
    )
    rt_phone = forms.CharField(
        label="Telefone do RT",
        max_length=32,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "+5511999998888"}),
    )
    rt_email = forms.EmailField(
        label="E-mail do RT",
        required=False,
        widget=forms.EmailInput(attrs={"class": INPUT_CLASS, "placeholder": "engenharia@empresa.com.br"}),
    )

    # Verticais ativas da organização (dinâmico via VerticalRegistry)
    enabled_verticals = forms.MultipleChoiceField(
        label="Verticais ativas",
        required=False,
        choices=(),
        widget=forms.CheckboxSelectMultiple(attrs={"class": CHECKBOX_CLASS}),
    )

    def __init__(self, *args, organization: Organization, read_only: bool = False, **kwargs):
        self.organization = organization
        self.read_only = read_only

        inst = get_organization_institutional_profile(organization)
        rt = get_organization_rt_profile(organization)
        initial = kwargs.setdefault("initial", {})
        initial.setdefault("name", organization.name)
        initial.setdefault("document", organization.document)
        initial.setdefault("timezone", organization.timezone)
        initial.setdefault("institutional_trade_name", inst["trade_name"])
        initial.setdefault("institutional_phone", inst["phone"])
        initial.setdefault("institutional_email", inst["email"])
        initial.setdefault("institutional_address", inst["address"])
        initial.setdefault("institutional_website", inst["website"])
        initial.setdefault("rt_name", rt["name"])
        initial.setdefault("rt_title", rt["title"])
        initial.setdefault("rt_council_type", rt["council_type"])
        initial.setdefault("rt_council_registration", rt["council_registration"])
        initial.setdefault("rt_default_art_trt", rt["default_art_trt"])
        initial.setdefault("rt_phone", rt["phone"])
        initial.setdefault("rt_email", rt["email"])
        initial.setdefault("enabled_verticals", vertical_registry.get_enabled_keys(organization))

        super().__init__(*args, **kwargs)
        self.available_verticals = vertical_registry.all()
        self.fields["enabled_verticals"].choices = [
            (plugin.key, plugin.name) for plugin in self.available_verticals
        ]

        if read_only:
            for field in self.fields.values():
                field.disabled = True

    def clean_timezone(self):
        tz_name = (self.cleaned_data.get("timezone") or "").strip()
        try:
            ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValidationError(
                "Fuso horário inválido. Use um identificador IANA válido (ex.: America/Sao_Paulo)."
            ) from exc
        return tz_name

    def build_settings_payload(self) -> dict:
        cleaned = self.cleaned_data
        return build_updated_organization_settings(
            self.organization,
            enabled_verticals=list(cleaned.get("enabled_verticals") or []),
            institutional={
                "trade_name": cleaned.get("institutional_trade_name", ""),
                "phone": cleaned.get("institutional_phone", ""),
                "email": cleaned.get("institutional_email", ""),
                "address": cleaned.get("institutional_address", ""),
                "website": cleaned.get("institutional_website", ""),
            },
            technical_responsible={
                "name": cleaned.get("rt_name", ""),
                "title": cleaned.get("rt_title", ""),
                "council_type": cleaned.get("rt_council_type", ""),
                "council_registration": cleaned.get("rt_council_registration", ""),
                "default_art_trt": cleaned.get("rt_default_art_trt", ""),
                "phone": cleaned.get("rt_phone", ""),
                "email": cleaned.get("rt_email", ""),
            },
        )
