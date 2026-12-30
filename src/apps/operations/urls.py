from django.urls import path

from . import views_checklists, views_media, views_recurrence, views_work_orders

app_name = "operations"

urlpatterns = [
    # Templates de Checklist (somente admin/manager)
    path("checklists/", views_checklists.checklist_list, name="checklist_list"),
    path("checklists/new/", views_checklists.checklist_create, name="checklist_create"),
    path(
        "checklists/install-pack/<str:vertical_key>/",
        views_checklists.checklist_install_pack,
        name="checklist_install_pack",
    ),
    path("checklists/<uuid:pk>/", views_checklists.checklist_detail, name="checklist_detail"),
    path("checklists/<uuid:pk>/edit/", views_checklists.checklist_edit, name="checklist_edit"),
    path(
        "checklists/<uuid:pk>/toggle-active/",
        views_checklists.checklist_toggle_active,
        name="checklist_toggle_active",
    ),
    # Planos de Recorrência
    path("recurrence-plans/", views_recurrence.recurrence_list, name="recurrence_list"),
    path("recurrence-plans/new/", views_recurrence.recurrence_create, name="recurrence_create"),
    path(
        "recurrence-plans/<uuid:pk>/edit/",
        views_recurrence.recurrence_edit,
        name="recurrence_edit",
    ),
    path(
        "recurrence-plans/<uuid:pk>/toggle-active/",
        views_recurrence.recurrence_toggle_active,
        name="recurrence_toggle_active",
    ),
    path(
        "recurrence-plans/run-now/",
        views_recurrence.recurrence_run_now,
        name="recurrence_run_now",
    ),
    # Atendimento Rápido via QR Code
    path(
        "assets/<uuid:pk>/service/",
        views_work_orders.asset_quick_service,
        name="asset_quick_service",
    ),
    path(
        "assets/<uuid:pk>/service/start-qr/",
        views_work_orders.asset_start_qr_work_order,
        name="asset_start_qr_work_order",
    ),
    # Ordens de Serviço
    path("work-orders/", views_work_orders.work_order_list, name="work_order_list"),
    path("work-orders/new/", views_work_orders.work_order_create, name="work_order_create"),
    path("work-orders/<uuid:pk>/", views_work_orders.work_order_detail, name="work_order_detail"),
    path(
        "work-orders/<uuid:pk>/start/",
        views_work_orders.work_order_start,
        name="work_order_start",
    ),
    path(
        "work-orders/<uuid:pk>/save/",
        views_work_orders.work_order_save,
        name="work_order_save",
    ),
    path(
        "work-orders/<uuid:pk>/photos/",
        views_work_orders.work_order_photo_upload,
        name="work_order_photo_upload",
    ),
    path(
        "work-orders/<uuid:pk>/photos/<uuid:photo_pk>/delete/",
        views_work_orders.work_order_photo_delete,
        name="work_order_photo_delete",
    ),
    path(
        "work-orders/<uuid:pk>/signature/",
        views_work_orders.work_order_signature_save,
        name="work_order_signature_save",
    ),
    path(
        "work-orders/<uuid:pk>/complete/",
        views_work_orders.work_order_complete,
        name="work_order_complete",
    ),
    path(
        "work-orders/<uuid:pk>/cancel/",
        views_work_orders.work_order_cancel,
        name="work_order_cancel",
    ),
    # Mídia protegida (isolada por organização, nunca pública)
    path(
        "media/photos/<uuid:pk>/",
        views_media.serve_work_order_photo,
        name="media_work_order_photo",
    ),
    path(
        "media/work-orders/<uuid:pk>/signature/",
        views_media.serve_work_order_signature,
        name="media_work_order_signature",
    ),
]
