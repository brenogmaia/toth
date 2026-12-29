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
