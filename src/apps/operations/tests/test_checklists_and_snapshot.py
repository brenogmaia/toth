import pytest
from django.urls import reverse

from apps.operations.models import ChecklistItem, ChecklistTemplate, WorkOrder
from apps.operations.services.work_orders import create_work_order


@pytest.mark.django_db
def test_checklist_crud_and_logical_deactivation_preserves_history(
    auth_client_factory, admin_a, manager_a, org_a, hierarchy_a
):
    admin_user, _ = admin_a
    manager_user, _ = manager_a
    _, _, asset_a = hierarchy_a

    http_manager = auth_client_factory(manager_user, org_a)
    http_admin = auth_client_factory(admin_user, org_a)

    # Manager cria template + 2 itens via formset
    create_resp = http_manager.post(
        reverse("operations:checklist_create"),
        data={
            "name": "Inspeção Periódica Base",
            "description": "Descrição inicial",
            "is_active": "on",
            "metadata": '{"categoria": "geral"}',
            "items-TOTAL_FORMS": "2",
            "items-INITIAL_FORMS": "0",
            "items-MIN_NUM_FORMS": "0",
            "items-MAX_NUM_FORMS": "1000",
            "items-0-order": "1",
            "items-0-label": "Verificar vedação",
            "items-0-item_type": ChecklistItem.ItemType.OK_NOK_NA,
            "items-0-is_required": "on",
            "items-0-requires_photo": "on",
            "items-1-order": "2",
            "items-1-label": "Pressão aferida",
            "items-1-item_type": ChecklistItem.ItemType.NUMBER,
            "items-1-is_required": "on",
        },
    )
    assert create_resp.status_code == 302
    template = ChecklistTemplate.objects.for_organization(org_a).get(name="Inspeção Periódica Base")
    assert template.items.count() == 2

    # Cria OS vinculada para gerar uso histórico
    wo = create_work_order(
        organization=org_a,
        asset=asset_a,
        checklist_template=template,
        origin=WorkOrder.Origin.MANUAL_BACKOFFICE,
    )
    assert template.has_historical_usage is True

    # Desativação lógica via POST (não faz hard delete)
    toggle_resp = http_admin.post(reverse("operations:checklist_toggle_active", args=[template.pk]))
    assert toggle_resp.status_code == 302
    template.refresh_from_db()
    assert template.is_active is False
    assert ChecklistTemplate.objects.filter(pk=template.pk).exists()
    wo.refresh_from_db()
    assert wo.checklist_template_id == template.pk


@pytest.mark.django_db
def test_work_order_item_snapshot_is_immutable_when_template_changes_or_deactivates(
    org_a, hierarchy_a, sample_template_a
):
    _, _, asset_a = hierarchy_a
    wo = create_work_order(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        origin=WorkOrder.Origin.MANUAL_BACKOFFICE,
    )

    original_snapshot = list(
        wo.items.order_by("order").values_list(
            "order", "label", "item_type", "is_required", "requires_photo"
        )
    )
    assert len(original_snapshot) == 4

    # Edita, adiciona e remove itens no template + desativa template
    first_tpl_item = sample_template_a.items.order_by("order").first()
    first_tpl_item.label = "LABEL ALTERADO POSTERIORMENTE"
    first_tpl_item.item_type = ChecklistItem.ItemType.TEXT
    first_tpl_item.is_required = False
    first_tpl_item.requires_photo = False
    first_tpl_item.save()

    sample_template_a.items.order_by("order").last().delete()
    ChecklistItem.objects.create(
        template=sample_template_a,
        order=99,
        label="Item novo adicionado depois",
        item_type=ChecklistItem.ItemType.BOOLEAN,
    )
    sample_template_a.is_active = False
    sample_template_a.save(update_fields=["is_active", "updated_at"])

    # Snapshot da OS deve permanecer 100% inalterado
    current_snapshot = list(
        wo.items.order_by("order").values_list(
            "order", "label", "item_type", "is_required", "requires_photo"
        )
    )
    assert current_snapshot == original_snapshot


@pytest.mark.django_db
def test_checklist_multitenant_isolation_returns_404(
    auth_client_factory, admin_b, org_b, sample_template_a
):
    admin_b_user, _ = admin_b
    http_b = auth_client_factory(admin_b_user, org_b)

    assert http_b.get(reverse("operations:checklist_detail", args=[sample_template_a.pk])).status_code == 404
    assert http_b.get(reverse("operations:checklist_edit", args=[sample_template_a.pk])).status_code == 404
    assert (
        http_b.post(reverse("operations:checklist_toggle_active", args=[sample_template_a.pk])).status_code
        == 404
    )
