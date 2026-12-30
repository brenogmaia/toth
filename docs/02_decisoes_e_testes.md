# Decisões Técnicas e Log de Validação

## Fase 0 — Walking Skeleton

### Decisões Registradas

1. **Settings modulares com `django-environ`**:
   - Separação em `src/config/settings/base.py`, `dev.py` e `prod.py`, com leitura tipada de variáveis via `.env` e suporte explícito a `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` e cabeçalhos de proxy reverso (`X-Forwarded-Proto` / `X-Forwarded-Host`).
2. **Driver PostgreSQL (`psycopg[binary]`)**:
   - Uso do `psycopg` v3 com binário pré-compilado, compatível nativamente com Django 5.2 LTS e PostgreSQL 16, mantendo a imagem `python:3.12-slim` enxuta e sem compiladores C.
3. **Healthcheck do container `web` em Python puro**:
   - Executa `python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/', timeout=3)"`, evitando instalar `curl` ou `wget` na imagem final.
4. **Política de reinício e isolamento de rede**:
   - Todos os 5 serviços (`db`, `redis`, `web`, `worker`, `caddy`) usam `restart: unless-stopped`.
   - Apenas `caddy` expõe portas no host (`80:80` e `443:443`); `db`, `redis`, `web` e `worker` operam estritamente na rede interna `toth_net`.
5. **Dependências explicitamente pinadas**:
   - Versões fixadas com `==` em `requirements.txt` e `requirements-dev.txt` para builds reproduzíveis.
6. **Cache do Pytest em `/tmp/.pytest_cache`**:
   - Configurado `cache_dir = "/tmp/.pytest_cache"` no `pyproject.toml` para manter `/app` sem necessidade de escrita pelo usuário não-root `appuser` e eliminar avisos de permissão ao rodar `pytest`.
7. **Padronização de comunicação em pt-BR**:
   - Regra formalizada em `AGENTS.md` para todas as sessões futuras.

### Log de Validação da Fase 0

- Todos os 5 serviços (`db`, `redis`, `web`, `worker`, `caddy`) saudáveis; apenas `caddy` expõe `80`/`443`.
- Execução não-root confirmada (`uid=1000(appuser)`).
- Celery online (`OK / pong`), `pytest` (`4 passed`), e HTTPS operacional em `https://dev.garciamaia.com.br`.

---

## Fase 1 — Núcleo Multi-Tenant, Identidade Campo/Gestão, Ativos e QR Code

### Decisões Registradas

1. **Custom User Model (`core.User`) com `username` UUID imutável**:
   - Adotado `username` (UUIDv4 automático e não editável) como `USERNAME_FIELD`, tornando `email` opcional (`null=True, blank=True`) com índice único parcial case-insensitive (`uniq_core_user_email_ci`).
   - E-mail é exigido exclusivamente para `admin`/`manager` e dispensado para `technician`, permitindo operação de campo sem atrito.
   - `UserManager.create_superuser` gera `username` automaticamente quando omitido.
2. **Postergação do padrão de quarentena / `InboundSubmission` para a Fase 3**:
   - **Decisão arquitetural**: nesta Fase 1 (sem integração de mensageria paga / webhook de entrada), telefones não cadastrados **não possuem acesso** e não há fila aberta ou tabela de quarentena (`InboundSubmission`). O acesso de campo é estritamente controlado por `UserPhone` previamente cadastrado e ativado pela gestão (`admin`/`manager`), com entrega manual assistida via `https://wa.me/`. O fluxo de quarentena/triagem de números desconhecidos fica explicitamente postergado para a Fase 3 (integração de canais de entrada).
3. **Passaporte Público Stateless em `q.garciamaia.com.br`**:
   - Adicionado `PublicQRHostMiddleware` posicionado em `SecurityMiddleware` → `WhiteNoiseMiddleware` → `PublicQRHostMiddleware` (antes de `SessionMiddleware` e `CsrfViewMiddleware`).
   - `https://q.garciamaia.com.br` foi deliberadamente mantido fora de `DJANGO_CSRF_TRUSTED_ORIGINS` por ser um host estritamente stateless e somente leitura (apenas `GET`/`HEAD` em `/<public_token>` com barra opcional e `/health/`).
   - Cookies de sessão mantidos como host-only (`SESSION_COOKIE_DOMAIN = None`), garantindo isolamento total entre `dev.garciamaia.com.br` e `q.garciamaia.com.br`.
4. **Revogação Instantânea e Isenção de Rotas de Infraestrutura/Admin**:
   - O login (tradicional e link mágico) grava `organization_id` na sessão e `TenantContextMiddleware` valida a `Membership` específica + `User.is_active` + `Organization.is_active` a cada requisição, encerrando a sessão no servidor em caso de revogação.
   - Rotas `/admin/`, `/logout/`, `/health/` e `/auth/link/` são isentas da exigência de `Membership` para permitir operação do Django Admin por superusuários sem conflito.
5. **Link Mágico Resiliente a Previews e Erros de PIN**:
   - Tokens são armazenados exclusivamente como hash **SHA-256** (`AccessLinkToken.token_hash`).
   - `GET /auth/link/<raw_token>/` apenas valida o token sem consumi-lo (imune a prefetch/preview do WhatsApp).
   - `POST` utiliza `transaction.atomic()` + `select_for_update(of=("self",))` (evitando erro `FOR UPDATE` sobre `LEFT OUTER JOIN` no PostgreSQL com FK nullable `phone`). Em caso de PIN incorreto, `register_pin_failure()` é persistido normalmente sem rollback e `used_at` permanece `None`, bloqueando por 15 minutos na 5ª falha consecutiva.
   - Adicionada rota `POST /team/<uuid:pk>/reset-pin/` (respeitando hierarquia `admin` > `manager`) para redefinição administrativa do PIN.
6. **Hierarquia de Equipe e Exclusão Lógica Segura**:
   - `manager` é impedido de criar, editar, desativar, resetar PIN ou gerenciar telefones de usuários `admin`; nenhum usuário pode desativar a própria `Membership`.
   - Rotas `/delete/` de Clientes, Unidades e Ativos aceitam apenas `POST`, bloqueiam desativação quando existem registros filhos ativos e aplicam desativação lógica (`is_active=False`), sem `CASCADE` silencioso na UI.
7. **QR Code SVG sem dependências pesadas e Frontend sem Node.js**:
   - Adicionado `segno==1.6.6` (pinado em `requirements.txt`) para geração de SVG leve e nativo.
   - Mantido `Dockerfile` 100% Python (sem Node.js/npm), com `htmx.min.js` (v2.0.4) e `app.css` servidos via WhiteNoise + Tailwind CSS leve.
8. **Reset cirúrgico do PostgreSQL em dev preservando certificados TLS**:
   - Na introdução de `AUTH_USER_MODEL = "core.User"`, derrubamos os containers com `docker compose down` e removemos apenas o volume `toth_postgres_data`, preservando integralmente `toth_caddy_data` e `toth_caddy_config`.

### Log de Validação da Fase 1

- **Reset cirúrgico e rebuild (`docker compose down` + `docker volume rm toth_postgres_data` + `docker compose up -d --build`)**:
  - Volumes `toth_caddy_data`, `toth_caddy_config` e `toth_redis_data` preservados; apenas `toth_postgres_data` recriado.
  - Todos os 5 containers (`db`, `redis`, `web`, `worker`, `caddy`) subiram saudáveis (`restart: unless-stopped`); auditoria de portas confirmou exposição apenas de `80`/`443` no `caddy`.
- **Migrations, Check, Collectstatic e Bootstrap Idempotente**:
  - `python src/manage.py makemigrations core`: gerou `src/apps/core/migrations/0001_initial.py` com os 8 modelos e as 3 constraints únicas (`uniq_core_user_email_ci`, `uniq_core_membership_user_org`, `uniq_core_primary_phone_per_user`).
  - `python src/manage.py migrate --noinput`: aplicado sem erros no PostgreSQL 16.
  - `python src/manage.py check`: `System check identified no issues (0 silenced).`
  - `python src/manage.py collectstatic --noinput`: `129 static files copied to '/app/staticfiles', 129 post-processed.`
  - `python src/manage.py bootstrap_dev --with-sample-data` (executado 2x): 1ª execução criou organização, admin, técnico sem e-mail, cliente, unidade e ativo de exemplo; 2ª execução reportou todos como existentes (idempotência validada).
- **Suíte de Testes Automatizados (`docker compose exec -T web pytest -v`)**:
  - **`28 passed in 6.87s`** (0 warnings, 0 failures), cobrindo:
    - Healthcheck (200 saudável, 503 falha DB/Redis), dashboard, `create_superuser` automático e `bootstrap_dev` idempotente.
    - Usuários sem e-mail, obrigatoriedade de e-mail para `admin`/`manager`, unicidade case-insensitive de e-mail, múltiplos `UserPhone` (normalização E.164, unicidade global, troca atômica de principal, toggle individual), permissões por papel, hierarquia `admin`/`manager` e bloqueio de auto-desativação.
    - Isolamento multi-tenant (`404` em leituras/mutações/QR cross-tenant), integridade de FKs cross-tenant e desativação lógica segura com bloqueio por filhos ativos.
    - Link mágico completo (apenas SHA-256 no banco, URL `wa.me`, `GET` sem consumo, `POST` criando sessão de 30 dias, confirmação de PIN opcional, rejeição de reuso/expiração, erro de PIN persistindo tentativas sem consumir token, bloqueio de 15 min após 5 erros e `reset-pin`).
    - Login e-mail/senha gravando `organization_id`, revogação instantânea via desativação de `Membership`/`Organization` e acesso de superuser ao `/admin/`.
    - Passaporte público em `q.garciamaia.com.br` e `/q/<token>` (`200` válido, `404` inválido/inativo/rotas privadas, sem vazamento de dados privados, botão "Acesso Técnico", resposta 100% stateless sem `Set-Cookie`, `/health/` em `q.`) e geração/download de QR Code SVG.
- **Celery Worker (`docker compose exec -T worker celery -A config inspect ping`)**:
  - `1 node online` respondendo `OK / pong`.
- **HTTPS Ponta a Ponta via Caddy (`dev.garciamaia.com.br` e `q.garciamaia.com.br`)**:
  - `GET https://dev.garciamaia.com.br/health/` → `HTTP/2 200` (`{"status": "ok", "db": "ok", "redis": "ok"}`).
  - `GET https://dev.garciamaia.com.br/login/` → `HTTP/2 200` (cookie `csrftoken` host-only, `SameSite=Lax`).
  - `GET https://dev.garciamaia.com.br/static/core/js/htmx.min.js` → `HTTP/2 200` (`50917` bytes via WhiteNoise).
  - `GET https://q.garciamaia.com.br/health/` → `HTTP/2 200` (`{"status": "ok", "db": "ok", "redis": "ok"}`).
  - `GET https://q.garciamaia.com.br/token-invalido-teste` → `HTTP/2 404` (`x-robots-tag: noindex, nofollow`, `cache-control: no-store`, sem `Set-Cookie`).
  - `GET https://q.garciamaia.com.br/sqAwW5LdIxHLJKtNKzTJbhMYG8celOSV` → `HTTP/2 200` (`Equipamento Central 01 — Passaporte do Ativo`, `x-robots-tag: noindex, nofollow`, `cache-control: no-store`, sem `Set-Cookie`).
- **Higiene Git (`git status -s`)**:
  - `.env` preservado localmente e devidamente ignorado pelo `.gitignore`; `.env.example` sincronizado.

---

## Fase 2 — Checklists, Recorrência, Ordens de Serviço e Execução em Campo

### Decisões Registradas

1. **Isolamento do domínio operacional em `src/apps/operations/` (100% agnóstico de vertical)**:
   - Mantido `src/apps/core/` focado em identidade, multi-tenancy e hierarquia de ativos (sem dependências em `core/models.py`), e criado o app modular `src/apps/operations/` preservando `src/apps/verticals/` intacto para a Fase 3.
   - Pontos de integração de leitura no painel (`/`), ficha do ativo (`/assets/<pk>/`) e passaporte público (`q.garciamaia.com.br`) consomem exclusivamente a interface de leitura pura em `apps/operations/services/compliance.py`.
2. **Snapshot imutável sem FK para `ChecklistItem` e travamento pós-conclusão**:
   - `WorkOrderItem` clona `order`, `label`, `item_type`, `is_required` e `requires_photo` na criação da OS mantendo apenas `source_item_id` (UUID solto sem FK), garantindo que edições ou desativações de templates jamais afetem OS existentes.
   - `WorkOrderItem.is_answered()` valida `is not None` para `boolean_value` e `number_value`, tratando `False` e `0` como respostas válidas.
   - Imutabilidade pós-conclusão/cancelamento garantida nas views (`409 Conflict`), nos serviços (`WorkOrderLockedError`) e na camada de modelo (`WorkOrder.save()` usando `if not self._state.adding:`, `WorkOrderItem.save()`/`delete()`, `WorkOrderPhoto.save()`/`delete()`).
   - Validação de `Membership.is_active=True` para `assigned_to` aplicada apenas na criação ou troca de atribuição, evitando bloquear conclusão/cancelamento caso o técnico originalmente atribuído seja desativado posteriormente.
3. **Motor de recorrência idempotente com `celery-beat`, constraint parcial e fuso da organização**:
   - Adicionado serviço leve `beat` no `docker-compose.yml` rodando como `appuser` com `--schedule=/tmp/celerybeat-schedule` (evitando erro de escrita em `/app`) e agendamento estático em `CELERY_BEAT_SCHEDULE` (`CELERY_TIMEZONE = "America/Sao_Paulo"`).
   - Validação `lead_time_days < interval_days` em `RecurrencePlan.clean()` e nos formulários, evitando reentrada imediata em `due_soon` logo após conclusão.
   - Idempotência garantida em dupla camada: transação com `select_for_update(of=("self",))` (evitando `FOR UPDATE` sobre outer join nullable no PostgreSQL) + `UniqueConstraint` parcial `uniq_ops_active_wo_per_recurrence_plan` para `status IN ('open', 'in_progress')`.
   - Cálculos de status (`up_to_date`, `due_soon`, `overdue`), geração diária e recálculo de `next_due_date` utilizam `ZoneInfo(organization.timezone)` e filtram toda a cadeia ativa (`Organization`/`Client`/`Site`/`Asset`/`RecurrencePlan`).
4. **Mídia protegida preparada para R2, compressão Pillow e assinatura em `<canvas>`**:
   - Adicionado `Pillow==12.3.0` (explicitamente pinado em `requirements.txt`). Fotos são transpostas via `ImageOps.exif_transpose`, convertidas para RGB, redimensionadas para no máximo `1600px` no maior lado e salvas em WebP (~78% de qualidade) sem EXIF, com `max_length=255` nos `ImageField` para acomodar o particionamento `orgs/<org_id>/work_orders/<wo_id>/...`.
   - Configurado `MEDIA_ROOT=/app/media` e volume persistente `media_data` montado em `web` e `worker` (com diretório criado no `Dockerfile` com ownership `appuser:appuser`), mantendo `STORAGES["default"]` padrão do Django para futura migração transparente para Cloudflare R2.
   - Nenhuma mídia é servida por Caddy, WhiteNoise ou URLs públicas; views autenticadas `/operations/media/...` validam `request.organization` (`404` cross-tenant ou `FileNotFoundError`) e enviam `Content-Type` estrito, `X-Content-Type-Options: nosniff` e `Cache-Control: private, max-age=300`.
   - Remoção de foto antes da conclusão exclui o arquivo físico via `transaction.on_commit(...)`; fotos de OS concluídas mantêm retenção longa sem exclusão automática.
   - Assinatura digital capturada em `<canvas>` HTML5 + JS vanilla (`field_execution.js`, sem Node.js/npm) salva em PNG; assinatura é opcional para concluir a OS, mas exige `signer_name` quando registrada.
5. **Geolocalização opcional resiliente e preventiva adiantada via QR Code**:
   - Captura silenciosa via `navigator.geolocation` ao abrir OS sem GPS + botão manual "Capturar / Atualizar GPS"; faixas validadas no servidor (`-90..90`, `-180..180`, `>= 0`), `geo_captured_at` oficial no servidor, preservação automática das coordenadas existentes quando salvamentos posteriores vêm sem GPS, e link "Ver no mapa" apenas na tela interna (100% fora do passaporte público).
   - Fluxo `/?asset_token=<token>` (inclusive retorno `next` pós-login e pós-link mágico) valida cadeia ativa (`404` cross-tenant/inativo) e redireciona para a tela mobile-first de atendimento rápido, suportando continuar OS aberta em 1 toque ou iniciar nova OS `scanned_qr` vinculada a um `RecurrencePlan` elegível (preventiva adiantada) ou checklist avulso.

### Log de Validação da Fase 2

- **Rebuild preservando volumes (`docker compose up -d --build`, sem `down -v`)**:
  - Volumes `toth_postgres_data`, `toth_redis_data`, `toth_caddy_data` e `toth_caddy_config` integralmente preservados; novo volume `toth_media_data` criado com permissões `drwxr-xr-x appuser:appuser` validadas (leitura/escrita) em `web` e `worker`.
  - Todos os **6 serviços** (`db`, `redis`, `web`, `worker`, `beat`, `caddy`) operacionais; apenas `caddy` expõe `80`/`443`; `web`, `worker` e `beat` rodando como `uid=1000(appuser)`.
- **Migration incremental, Check, Collectstatic e Bootstrap Idempotente**:
  - `python src/manage.py makemigrations operations`: gerou `src/apps/operations/migrations/0001_initial.py` com os 6 modelos, índices e constraint parcial `uniq_ops_active_wo_per_recurrence_plan`.
  - `python src/manage.py migrate --noinput`: `Applying operations.0001_initial... OK`.
  - `python src/manage.py makemigrations --check --dry-run`: `No changes detected`.
  - `python src/manage.py check`: `System check identified no issues (0 silenced).`
  - `python src/manage.py collectstatic --noinput`: `130 static files copied to '/app/staticfiles', 130 post-processed.`
  - `python src/manage.py bootstrap_dev --with-sample-data` (executado 2x): preservou organização, admin, técnico, ativo e `public_token` existentes e garantiu idempotentemente `Inspeção Operacional Padrão`, `Rotina Preventiva Mensal` e `Inspeção Inicial de Exemplo`.
- **Celery Worker, Beat e Idempotência de Recorrência**:
  - `docker compose exec -T worker celery -A config inspect ping`: `1 node online` (`OK / pong`).
  - `beat-1`: iniciado sem erros em `America/Sao_Paulo` usando `--schedule=/tmp/celerybeat-schedule`.
  - `python src/manage.py generate_due_work_orders` (executado 2x):
    - 1ª execução: `verificados=1 | elegíveis=1 | criadas=1 | já existentes=0`.
    - 2ª execução: `verificados=1 | elegíveis=1 | criadas=0 | já existentes=1` (idempotência validada).
- **Suíte de Testes Automatizados (`docker compose exec -T web pytest -v`)**:
  - **`40 passed in 9.71s`** (28 da Fase 1 + 12 abrangentes da Fase 2, 0 warnings, 0 failures), cobrindo:
    - CRUD de checklists, desativação lógica preservando histórico, isolamento multi-tenant e imutabilidade do snapshot `WorkOrderItem`.
    - Múltiplos planos ativos por ativo, validação `lead_time_days < interval_days` e cross-tenant, cálculo de status no fuso horário da organização, cadeia ativa e idempotência da task Celery / comando / endpoint manual.
    - Execução completa de OS (`False` e `0` válidos, bloqueio por itens/fotos obrigatórios, conclusão independente de desativação posterior do técnico atribuído), compressão Pillow WebP com `exif_transpose` e remoção de EXIF, limpeza física `on_commit`, assinatura PNG exigindo `signer_name`, geolocalização opcional (faixa, preservação sem sobrescrita e link de mapa), travamento pós-conclusão (`409` + model guards), recálculo do plano de recorrência e isolamento multi-tenant + headers estritos das views de mídia (`404` cross-tenant e `FileNotFoundError`).
    - Fluxo `/?asset_token=...` (atendimento rápido, preventiva adiantada, `404` cross-tenant/cadeia inativa, retorno `next` pós-login e pós-link mágico), controle de permissões (`technician` recebendo `403` em ações de gestão), passaporte público atualizado (badges `Sem plano/registro`, `Em dia`, `Vencendo`, `Vencido`, última execução, zero `Set-Cookie`, zero vazamento de dados operacionais e bloqueio `404` de `/operations/...` no host `q.`), e idempotência do `bootstrap_dev --with-sample-data`.
- **HTTPS Ponta a Ponta via Caddy (`dev.garciamaia.com.br` e `q.garciamaia.com.br`)**:
  - `GET https://dev.garciamaia.com.br/health/` → `HTTP/2 200`.
  - `GET https://dev.garciamaia.com.br/static/operations/js/field_execution.js` → `HTTP/2 200`.
  - `GET https://q.garciamaia.com.br/sqAwW5LdIxHLJKtNKzTJbhMYG8celOSV` → `HTTP/2 200` (`Conformidade: Vencendo`, `Última execução concluída`, `x-robots-tag: noindex, nofollow`, `cache-control: no-store`, **zero `Set-Cookie`**).
  - `GET https://q.garciamaia.com.br/operations/work-orders/` → `HTTP/2 404` (`x-robots-tag: noindex, nofollow`, **zero `Set-Cookie`**).
- **Incidente operacional pós-validação e lição aprendida (reload de processos Python em memória)**:
  - No teste real pelo celular, o upload de foto e a assinatura dispararam `SuspiciousFileOperation` apesar de `models.py`, `0001_initial.py` e as colunas PostgreSQL (`operations_workorderphoto.image` e `operations_workorder.signature_image`) já estarem em `varchar(255)`: o Gunicorn em `toth-web-1` (e os processos Celery) ainda mantinha em memória a definição anterior (`max_length=100`) carregada antes da última edição em `models.py`.
  - **Correção aplicada**: confirmadas as colunas `character_maximum_length = 255` no PostgreSQL, reiniciados os serviços Python (`docker compose restart web worker beat`, preservando volumes), validado `max_length == 255` em `web`, `celery inspect ping` (`OK / pong`) e `pytest -v` (`40 passed in 9.98s`).
  - **Regra formalizada em `AGENTS.md`**: sempre executar `docker compose restart web worker beat` após qualquer alteração em código Python antes da validação final.


---

## Fase 3A — Arquitetura de Verticais, Cartucho PMOC, Perfil da Empresa/RT e Polimento de UX

### Decisões Registradas

1. **Arquitetura plugável de verticais com auto-registro (`src/apps/verticals/registry.py`)**:
   - Introduzido contrato leve (`VerticalPlugin` + `VerticalRegistry`) consumido de forma 100% agnóstica por `core` e `operations`.
   - Cartuchos residem em `src/apps/verticals/<vertical_key>/` e se auto-registram via `AppConfig.ready()` quando incluídos em `INSTALLED_APPS` (`apps.verticals.pmoc.apps.PmocConfig`).
   - Desacoplamento verificado automaticamente por teste estático AST garantindo zero imports diretos de `pmoc` em `src/apps/core/` e `src/apps/operations/`.
   - Ativação por tenant armazenada em `Organization.settings["enabled_verticals"]`, sem alterar schema para habilitar/desabilitar verticais.
2. **Logo da organização (`Organization.logo`) e Configurações / Responsável Técnico (`/settings/`)**:
   - Adicionado `Organization.logo = ImageField(..., max_length=255, null=True, blank=True)` via migration incremental `core.0002_organization_logo` (particionamento `orgs/<org_id>/branding/logo_<uuid>.<ext>`, compatível com futura migração para R2 e visível no `OrganizationAdmin`).
   - Processamento Pillow em `src/apps/core/services/branding.py`: captura `DecompressionBombError`/`UnidentifiedImageError` como `ValidationError`, corrige EXIF, redimensiona proporcionalmente (`<= 800x320px`), preserva transparência (convertendo inclusive modo `P` com transparência para `RGBA` em PNG otimizado) e salva imagens opacas em WebP sem EXIF. Substituições e remoções limpam o arquivo físico anterior via `transaction.on_commit(lambda old=old_name: default_storage.delete(old))` somente quando `old_name != new_name`.
   - Entrega autenticada exclusivamente em `GET /media/organizations/<uuid:org_pk>/logo/` com isolamento cross-tenant (`404`), tratamento de `FileNotFoundError` (`404`), `Content-Type` estrito (`.png`/`.webp`), `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store` e cache-busting `?v=...` no preview.
   - Controle de acesso em `/settings/`: `admin` lê e edita (`GET`/`POST`), `manager` acessa em modo somente leitura (`403` em `POST` de edição e remoção de logo), `technician` recebe `403` em todos os métodos.
   - Dados institucionais e do Responsável Técnico (`technical_responsible` / `institutional`) persistidos em `Organization.settings` com merge seguro preservando chaves desconhecidas.
3. **Polimento de UX no `core` e guarda simétrica de reativação**:
   - Removido o textarea cru `Metadados (JSON)` e a exibição crua de JSONB das telas operacionais de `Client`, `Site` e `Asset` (mantendo a coluna intacta no banco e acessível no Django Admin), garantindo preservação integral de chaves pré-existentes em `metadata` em qualquer edição.
   - Removido o checkbox ambíguo `is_active` tanto na criação (todo registro nasce `is_active=True`) quanto na edição, adicionando fluxos explícitos `POST` de **Reativar** no detalhe quando inativo com guardas simétricas: bloqueia reativar `Site` se `Client` estiver inativo e bloqueia reativar `Asset` se `Site` ou `Client` estiverem inativos.
4. **Cartucho PMOC (`Asset.metadata["pmoc"]`, Carga Térmica e Pacote Portaria 3.523/GM)**:
   - `PmocAssetSpecsForm` (`prefix="vertical_pmoc"`) injeta seção tipada somente quando `"pmoc"` está ativa na organização, com opção vazia nos selects opcionais, `localize=False`/`{% localize off %}` em `capacity_btu` para `<input type="number">` em `pt-br` e preservação de sub-chaves extras dentro de `metadata["pmoc"]` (limpando apenas campos conhecidos esvaziados e removendo o namespace quando vazio).
   - Conversão automática `BTU/h` → `TR` (`1 TR = 12.000 BTU/h`) no detalhe do `Asset` e card **Resumo de Carga Térmica PMOC** no detalhe da `Site` considerando integralmente todos os ativos da unidade (sem truncamento) com `is_active=True` e `status != "inactive"` (mantendo equipamentos em `maintenance` na carga instalada).
   - Serviço idempotente `install_pmoc_checklist_pack(organization)` acionável por `POST /operations/checklists/install-pack/pmoc/` (`admin`/`manager`; `403` para `technician`; `404` se PMOC inativa na org) e integrado de forma agnóstica ao `bootstrap_dev --with-sample-data`: instala **PMOC — Rotina Mensal (30d/7d)** e **PMOC — Higienização Profunda Semestral (180d/15d, fotos obrigatórias em evaporadora e condensadora)** sem duplicar, sem sobrescrever customizações manuais e com zero itens genéricos de "Observações" (preparado para futura IA).
   - `RecurrencePlan` (`recurrence_create`) lê sugestões `suggested_interval_days` / `suggested_lead_time_days` de `ChecklistTemplate.metadata`, pré-preenchendo via `?template=<uuid>` ou no evento `change` do select sem sobrescrever valores digitados em retornos de erro de validação.
   - Passaporte público (`q.garciamaia.com.br`) mantido 100% stateless (zero `Set-Cookie`), sem expor metadados PMOC internos, dados do RT/CREA/ART, contatos comerciais nem logo privada.

### Log de Validação da Fase 3A

- **Preservação de volumes e Migration incremental (sem `down -v`)**:
  - `python src/manage.py makemigrations core`: gerou `src/apps/core/migrations/0002_organization_logo.py` (`+ Add field logo to organization`).
  - `python src/manage.py migrate --noinput`: `Applying core.0002_organization_logo... OK`.
  - `python src/manage.py makemigrations --check --dry-run`: `No changes detected`.
  - `python src/manage.py check`: `System check identified no issues (0 silenced).`
  - `python src/manage.py collectstatic --noinput`: `130 unmodified, 130 post-processed`.
  - Volumes `postgres_data`, `redis_data`, `media_data`, `caddy_data` e `caddy_config` 100% preservados.
- **Reinício dos serviços Python e saúde da stack**:
  - `docker compose restart web worker beat` executado antes das validações finais.
  - Todos os 6 containers (`db`, `redis`, `web`, `worker`, `beat`, `caddy`) operacionais; apenas `caddy` expõe `80`/`443`.
  - `docker compose exec -T worker celery -A config inspect ping`: `1 node online` (`OK / pong`).
- **Bootstrap Idempotente (`bootstrap_dev --with-sample-data`, 2x)**:
  - Executado duas vezes consecutivas preservando organização, usuários, ativo (`public_token` intacto) e templates sem duplicações.
- **Suíte de Testes Automatizados (`docker compose exec -T web pytest -v`)**:
  - **`53 passed in 16.52s`** (43 existentes preservados + 10 novos da Fase 3A, 0 failures, 0 warnings), cobrindo:
    - Isolamento AST (zero imports diretos de `pmoc` em `core` e `operations`) e isolamento funcional para organizações sem PMOC.
    - Permissões em `/settings/` (`admin` vs `manager` leitura vs `technician` `403`), persistência de RT/institucional/verticais preservando chaves extras.
    - Processamento Pillow da logo (transparência RGBA/modo `P`, remoção de EXIF, WebP opaco, substituição/remoção via `on_commit`, `FileNotFoundError` → `404`, `Cache-Control: private, no-store`, `404` cross-tenant e `404` stateless em `q.`).
    - Remoção de `metadata` cru e `is_active` na criação/edição de `Client`/`Site`/`Asset`, preservação integral de `metadata` pré-existente e guardas simétricas de desativação/reativação.
    - Validação/persistência de `Asset.metadata["pmoc"]` (incluindo preservação de sub-chaves extras e renderização unlocalized em `pt-br`), exibição `BTU/h` + `TR` e cálculo de carga térmica consolidada da `Site` (incluindo `maintenance` e excluindo inativos/sem PMOC).
    - Instalação idempotente do pacote PMOC (sem duplicar nem sobrescrever edições manuais, zero itens de "Observações", `requires_photo=True` na semestral, sugestões no `RecurrencePlan` preservando inputs em erro) e ausência total de vazamentos no passaporte público stateless.
- **HTTPS Ponta a Ponta via Caddy (`dev.garciamaia.com.br` e `q.garciamaia.com.br`)**:
  - `GET https://dev.garciamaia.com.br/health/` → `HTTP/2 200`.
  - `GET https://dev.garciamaia.com.br/settings/` (anônimo) → `HTTP/2 302` (`/login/?next=%2Fsettings%2F`).
  - `GET https://q.garciamaia.com.br/health/` → `HTTP/2 200`.
  - `GET https://q.garciamaia.com.br/settings/` → `HTTP/2 404` (`x-robots-tag: noindex, nofollow`, `cache-control: no-store`, zero `Set-Cookie`).
  - `GET https://q.garciamaia.com.br/sqAwW5LdIxHLJKtNKzTJbhMYG8celOSV` → `HTTP/2 200` (`x-robots-tag: noindex, nofollow`, `cache-control: no-store`, zero `Set-Cookie`).
