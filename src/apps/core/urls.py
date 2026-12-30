from django.urls import path

from . import views, views_assets, views_auth, views_public, views_settings, views_team

app_name = "core"

urlpatterns = [
    # Saúde e painel
    path("health/", views.health_check, name="health"),
    path("", views.dashboard, name="dashboard"),
    # Autenticação (gestão + link mágico)
    path("login/", views_auth.login_view, name="login"),
    path("logout/", views_auth.logout_view, name="logout"),
    path("auth/link/<str:raw_token>/", views_auth.magic_link_consume_view, name="magic_link_consume"),
    # Alias público local para o passaporte QR Code (também interceptado stateless pelo middleware)
    path("q/<str:public_token>", views_public.public_asset_passport, name="public_passport"),
    path("q/<str:public_token>/", views_public.public_asset_passport, name="public_passport_slash"),
    # Gestão de equipe
    path("team/", views_team.team_list, name="team_list"),
    path("team/new/", views_team.team_create, name="team_create"),
    path("team/<uuid:pk>/", views_team.team_detail, name="team_detail"),
    path("team/<uuid:pk>/edit/", views_team.team_edit, name="team_edit"),
    path("team/<uuid:pk>/toggle-active/", views_team.team_toggle_active, name="team_toggle_active"),
    path("team/<uuid:pk>/reset-pin/", views_team.team_reset_pin, name="team_reset_pin"),
    path("team/<uuid:pk>/phones/add/", views_team.team_phone_add, name="team_phone_add"),
    path(
        "team/<uuid:pk>/phones/<uuid:phone_pk>/toggle/",
        views_team.team_phone_toggle,
        name="team_phone_toggle",
    ),
    path(
        "team/<uuid:pk>/phones/<uuid:phone_pk>/primary/",
        views_team.team_phone_set_primary,
        name="team_phone_set_primary",
    ),
    path(
        "team/<uuid:pk>/access-link/",
        views_team.team_generate_access_link,
        name="team_generate_access_link",
    ),
    # Configurações da organização e logo autenticada
    path("settings/", views_settings.organization_settings, name="organization_settings"),
    path(
        "settings/logo/remove/",
        views_settings.organization_logo_remove,
        name="organization_logo_remove",
    ),
    path(
        "media/organizations/<uuid:org_pk>/logo/",
        views_settings.serve_organization_logo,
        name="organization_logo",
    ),
    # Clientes
    path("clients/", views_assets.client_list, name="client_list"),
    path("clients/new/", views_assets.client_create, name="client_create"),
    path("clients/<uuid:pk>/", views_assets.client_detail, name="client_detail"),
    path("clients/<uuid:pk>/edit/", views_assets.client_edit, name="client_edit"),
    path("clients/<uuid:pk>/delete/", views_assets.client_delete, name="client_delete"),
    path("clients/<uuid:pk>/reactivate/", views_assets.client_reactivate, name="client_reactivate"),
    # Unidades
    path("sites/", views_assets.site_list, name="site_list"),
    path("sites/new/", views_assets.site_create, name="site_create"),
    path("sites/<uuid:pk>/", views_assets.site_detail, name="site_detail"),
    path("sites/<uuid:pk>/edit/", views_assets.site_edit, name="site_edit"),
    path("sites/<uuid:pk>/delete/", views_assets.site_delete, name="site_delete"),
    path("sites/<uuid:pk>/reactivate/", views_assets.site_reactivate, name="site_reactivate"),
    # Ativos e QR Code SVG
    path("assets/", views_assets.asset_list, name="asset_list"),
    path("assets/new/", views_assets.asset_create, name="asset_create"),
    path("assets/<uuid:pk>/", views_assets.asset_detail, name="asset_detail"),
    path("assets/<uuid:pk>/edit/", views_assets.asset_edit, name="asset_edit"),
    path("assets/<uuid:pk>/delete/", views_assets.asset_delete, name="asset_delete"),
    path("assets/<uuid:pk>/reactivate/", views_assets.asset_reactivate, name="asset_reactivate"),
    path("assets/<uuid:pk>/qr.svg", views_assets.asset_qr_svg, name="asset_qr_svg"),
]
