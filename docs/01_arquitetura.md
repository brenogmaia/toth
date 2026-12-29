# Arquitetura — Núcleo Multi-Tenant e Operações em Campo (Fases 1 e 2)

## Visão Geral

O `toth` adota uma arquitetura de **monólito modular** em Python 3.12 / Django 5.2 LTS para evoluir rapidamente preservando fronteiras estritas entre a plataforma transversal e futuras verticais de negócio.

- **`src/config/`**: bootstrap da aplicação (settings modulares em `settings/base.py`, `dev.py` e `prod.py`, configuração do Celery + `CELERY_BEAT_SCHEDULE`, WSGI/ASGI e roteamento raiz).
- **`src/apps/core/`**: núcleo de identidade, multi-tenancy e hierarquia genérica de ativos (`Client` → `Site` → `Asset`), etiquetas QR Code em SVG e passaporte público stateless. Estritamente **agnóstico de vertical** e sem dependências em `core/models.py` sobre outros apps.
- **`src/apps/operations/`**: domínio operacional **100% agnóstico de vertical**, cobrindo templates de checklist (`ChecklistTemplate`/`ChecklistItem`), planos de recorrência parametrizáveis (`RecurrencePlan`), ordens de serviço com snapshot imutável (`WorkOrder`/`WorkOrderItem`), evidências fotográficas comprimidas (`WorkOrderPhoto`), assinatura digital mobile-first, carimbo opcional de geolocalização, atendimento rápido via QR Code e entrega de mídia autenticada.
- **`src/apps/verticals/`**: namespace reservado para verticais de negócio futuras (Fase 3+). Nem `core` nem `operations` importam ou referenciam conceitos específicos de nenhuma vertical.

## Topologia de Rede e Subdomínios

```text
Internet (HTTPS :443 / HTTP :80)
        │
        ▼
┌──────────────────────────────────────────────────────┐
│  caddy (caddy:2-alpine)                              │
│  Portas no host: 80:80, 443:443                      │
│  TLS/ACME automático:                                │
│    - dev.garciamaia.com.br (App Gestão & Campo)      │
│    - q.garciamaia.com.br   (Passaporte QR Stateless) │
│  NUNCA serve /media/ diretamente                     │
└───────────────────────┬──────────────────────────────┘
                        │ HTTP interno (rede toth_net)
                        ▼
┌──────────────────────────────────────────────────────┐
│  web (Django 5.2 + Gunicorn :8000 + WhiteNoise)      │
│  Volume persistente: media_data -> /app/media        │
│  Ordem crítica de middlewares:                       │
│    1. SecurityMiddleware                             │
│    2. WhiteNoiseMiddleware                           │
│    3. PublicQRHostMiddleware (stateless para q. e /q)│
│    4. Session / CSRF / Auth / Messages               │
│    5. TenantContextMiddleware (revogação instantânea)│
└──────────┬──────────────────────────────┬────────────┘
           │ PostgreSQL :5432             │ Redis :6379
           │ (rede interna)               │ (rede interna)
           ▼                              ▼
┌────────────────────┐        ┌──────────────────────────┐
│ db                 │        │ redis (redis:7-alpine)   │
│ postgres:16-alpine │        │ Sem portas no host       │
│ JSONB + partial UX │        └──────┬────────────┬──────┘
└──────────▲─────────┘               │            │
           │                         ▼            ▼
           │          ┌───────────────────┐  ┌─────────────────────────┐
           ├──────────┤ worker (Celery 5) │  │ beat (Celery Beat)      │
           │          │ media_data:/app/m │  │ --schedule=/tmp/...     │
           │          │ Sem portas no host│  │ Sem portas no host      │
           │          └───────────────────┘  └─────────────────────────┘
```

## Modelo de Domínio — Núcleo (`src/apps/core/models.py`)

```mermaid
erDiagram
    Organization ||--o{ Membership : possui
    User ||--o{ Membership : participa
    User ||--o{ UserPhone : possui
    Organization ||--o{ AccessLinkToken : emite
    User ||--o{ AccessLinkToken : recebe
    UserPhone ||--o{ AccessLinkToken : vincula
    Organization ||--o{ Client : gerencia
    Organization ||--o{ Site : escopa
    Organization ||--o{ Asset : escopa
    Client ||--o{ Site : contem
    Site ||--o{ Asset : abriga
```

### Identidade, Telefones e Multi-Tenancy
- **`User` (`AUTH_USER_MODEL = "core.User"`)**: utiliza `username` (UUIDv4 automático e não editável) como `USERNAME_FIELD`, permitindo `email` opcional (`null=True, blank=True`, único case-insensitive quando preenchido) e PIN de campo com bloqueio por tentativas (`pin_hash`, `pin_failed_attempts`, `pin_locked_until`).
- **`UserPhone`**: relação `1:N` com `User`, telefone E.164 único globalmente, rótulo, `is_primary` único por usuário via constraint parcial e toggle individual.
- **`Organization`** e **`Membership`**: vínculo único `(user, organization)` com `role` (`admin`, `manager`, `technician`), exigindo e-mail apenas para `admin`/`manager`.
- **`AccessLinkToken`**: hash **SHA-256** de token de uso único (TTL 30 min), resiliente a previews de mensageiros e preservando redirecionamento seguro `next` (ex.: `/?asset_token=...`).
- **`Client` → `Site` → `Asset`**: todos escopados via `OrganizationScopedManager` (`.for_organization(org)`), com integridade cross-tenant e `Asset.public_token` de alta entropia (192 bits) para geração de etiquetas QR SVG (`segno`).

## Modelo de Domínio — Operações (`src/apps/operations/models.py`)

```mermaid
erDiagram
    Organization ||--o{ ChecklistTemplate : possui
    ChecklistTemplate ||--o{ ChecklistItem : contem
    Organization ||--o{ RecurrencePlan : gerencia
    Asset ||--o{ RecurrencePlan : possui_multiplos
    ChecklistTemplate ||--o{ RecurrencePlan : define
    Organization ||--o{ WorkOrder : escopa
    Asset ||--o{ WorkOrder : recebe
    ChecklistTemplate |o--o{ WorkOrder : origina
    RecurrencePlan |o--o{ WorkOrder : agenda
    WorkOrder ||--o{ WorkOrderItem : snapshot_imutavel
    WorkOrder ||--o{ WorkOrderPhoto : anexa
    WorkOrderItem |o--o{ WorkOrderPhoto : evidencia
```

### Checklists, Recorrência, OS e Execução em Campo
- **`ChecklistTemplate` e `ChecklistItem`**: templates multi-tenant com itens ordenados (`ok_nok_na`, `boolean`, `text`, `number`), obrigatoriedade (`is_required`) e exigência de evidência (`requires_photo`). Desativação lógica via `POST` preservando histórico.
- **`RecurrencePlan`**: múltiplos planos ativos permitidos por ativo (ex.: 30d e 180d), validação `lead_time_days < interval_days` e integridade cross-tenant. Status derivado (`up_to_date`, `due_soon`, `overdue`) calculado no fuso horário da organização (`ZoneInfo(organization.timezone)`).
- **Motor autônomo (`celery-beat`)**: task diária idempotente (`apps.operations.tasks.generate_due_recurrence_work_orders`) agendada estaticamente em `CELERY_BEAT_SCHEDULE` (`America/Sao_Paulo`), filtrando cadeia integralmente ativa (`Organization`/`Client`/`Site`/`Asset`/`RecurrencePlan`) e protegida por `select_for_update(of=("self",))` + constraint parcial no PostgreSQL (`uniq_ops_active_wo_per_recurrence_plan`).
- **`WorkOrder` e `WorkOrderItem` (Snapshot Imutável)**: ao criar a OS, os atributos dos `ChecklistItem` são copiados para `WorkOrderItem` sem FK para o item do template (`source_item_id` solto), isolando completamente OS existentes de edições ou desativações futuras do template. Ao concluir (`completed`), valida itens obrigatórios (aceitando `False` e `0` como preenchidos) e fotos obrigatórias, trava a OS contra mutações (views `409` + guarda em `save()`/`delete()`) e recalcula `last_completed_at` e `next_due_date` no `RecurrencePlan` vinculado.
- **Evidências Fotográficas, Assinatura e GPS**:
  - `WorkOrderPhoto`: compressão automática via Pillow (`exif_transpose`, RGB, maior lado `<= 1600px`, WebP qualidade 78%, remoção de EXIF), sem exclusão automática por ciclo (retenção longa para auditoria) e limpeza física via `transaction.on_commit` em remoções manuais antes da conclusão.
  - Assinatura digital opcional (`signer_name`, `signer_document`, `signature_image` PNG via `<canvas>` HTML5 + JS vanilla em `field_execution.js`, exigindo `signer_name` ao salvar).
  - Geolocalização opcional com captura silenciosa + botão manual, validação de faixa no servidor, carimbo `geo_captured_at` no servidor e preservação das coordenadas existentes caso salvamentos posteriores venham sem GPS.
- **Fluxo QR Code (`/?asset_token=...`) e Passaporte Público**:
  - Autenticado em `/?asset_token=<token>`: valida cadeia ativa + pertencimento à organização da sessão (`404` caso contrário) e redireciona para a tela mobile-first de atendimento rápido (`/operations/assets/<pk>/service/`), permitindo retomar OS aberta/em andamento em 1 toque ou iniciar nova OS (`origin="scanned_qr"`) vinculada a preventiva adiantada (`RecurrencePlan`) ou avulsa.
  - Passaporte em `q.garciamaia.com.br/<token>` e `/q/<token>`: lista branca estrita enriquecida apenas com **badge de conformidade** (`Em dia`, `Vencendo`, `Vencido` ou `Sem plano/registro`) e **data da última execução concluída**. Permanece 100% stateless (zero `Set-Cookie`, `X-Robots-Tag: noindex, nofollow`, `Cache-Control: no-store`) e sem vazar fotos, assinaturas, GPS, notas ou usuários.

## Princípios de Isolamento e Segurança

1. **Superfície mínima exposta**: apenas `caddy` publica portas no host (`80` e `443`); `web`, `worker`, `beat`, `db` e `redis` comunicam-se exclusivamente em `toth_net`. Containers da aplicação executam como `appuser` (UID 1000).
2. **Isolamento absoluto de mídia**: `/media/` nunca é servido pelo Caddy, WhiteNoise ou rotas públicas do Django. Fotos e assinaturas são armazenadas em `/app/media` (volume `media_data` particionado por `orgs/<org_id>/...`, pronto para troca transparente via `STORAGES` para Cloudflare R2) e servidas exclusivamente por views autenticadas (`/operations/media/...`) que validam `request.organization` (`404` cross-tenant ou arquivo ausente), retornando `Content-Type` estrito, `X-Content-Type-Options: nosniff` e `Cache-Control: private, max-age=300`.
3. **Passaporte Público Stateless e bloqueio no host `q.`**: `PublicQRHostMiddleware` intercepta `q.garciamaia.com.br` antes de `SessionMiddleware` e `CsrfViewMiddleware`, bloqueando rotas privadas e `/operations/...` (incluindo mídia) com HTTP `404` sem `Set-Cookie`.
4. **Revogação Instantânea e Controle por Papel**: `TenantContextMiddleware` valida `User`/`Membership`/`Organization` a cada requisição; `admin`/`manager` controlam checklists, planos, criação manual e cancelamento de OS; `technician` executa o fluxo de campo e recebe `403` nas ações administrativas.
