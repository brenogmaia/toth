# Arquitetura — Núcleo Multi-Tenant, Identidade e QR Code (Fase 1)

## Visão Geral

O `toth` adota uma arquitetura de **monólito modular** em Python 3.12 / Django 5.2 LTS para evoluir rapidamente preservando fronteiras estritas entre o núcleo transversal da plataforma e futuras verticais de negócio.

- **`src/config/`**: bootstrap da aplicação (settings modulares em `settings/base.py`, `dev.py` e `prod.py`, configuração do Celery, WSGI/ASGI e roteamento raiz).
- **`src/apps/core/`**: núcleo estritamente **agnóstico de vertical**. Contém identidade campo/gestão, multi-tenancy por organização, revogação instantânea de sessão, hierarquia genérica de ativos (`Client` → `Site` → `Asset`), geração de etiquetas QR Code em SVG e passaporte público stateless.
- **`src/apps/verticals/`**: namespace reservado para verticais de negócio futuras. O núcleo (`core`) nunca importa nem referencia conceitos de nenhuma vertical.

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
└───────────────────────┬──────────────────────────────┘
                        │ HTTP interno (rede toth_net)
                        ▼
┌──────────────────────────────────────────────────────┐
│  web (Django 5.2 + Gunicorn :8000 + WhiteNoise)      │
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
│ JSONB habilitado   │        └─────────────┬────────────┘
└──────────▲─────────┘                      │ Broker / Result
           │                                ▼
           │                  ┌──────────────────────────┐
           └──────────────────┤ worker (Celery 5)        │
                              │ Sem portas no host       │
                              └──────────────────────────┘
```

## Modelo de Domínio do Núcleo (`src/apps/core/models.py`)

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
- **`User` (`AUTH_USER_MODEL = "core.User"`)**: utiliza `username` (UUIDv4 gerado automaticamente e não editável) como `USERNAME_FIELD`, permitindo que `email` seja opcional (`null=True, blank=True`, único case-insensitive quando preenchido). Possui suporte a PIN de campo (`pin_hash` com hashers nativos do Django, `pin_failed_attempts`, `pin_locked_until`).
- **`UserPhone`**: relação `1:N` com `User`. Armazena `phone_e164` único globalmente e normalizado no padrão E.164 (`^\+[1-9]\d{7,14}$`), rótulo (`Principal`, `Corporativo`, `Reserva`), `is_primary` (único por usuário via constraint parcial), `is_active` e `verified_at`.
- **`Organization`**: representa o tenant (`name`, `slug`, `document`, `timezone`, `settings` em `JSONB`, `is_active`).
- **`Membership`**: vínculo único `(user, organization)` com `role` (`admin`, `manager`, `technician`), `is_active` e `metadata` (`JSONB`). Exige `user.email` para `admin`/`manager` e dispensa para `technician`.
- **`AccessLinkToken`**: armazena apenas o hash **SHA-256** do token criptográfico de uso único (`token_hash`), validade padrão de 30 minutos (`expires_at`), vínculo opcional com `UserPhone` e marcação de consumo (`used_at`).

### Hierarquia Agnóstica de Ativos
- **`Client`** → **`Site`** → **`Asset`**, todos vinculados diretamente à `Organization` e acessados por `OrganizationScopedManager` (`.for_organization(org)`).
- Integridade cross-tenant garantida na camada de modelo (`Site.organization == Client.organization` e `Asset.organization == Site.organization`) e nos formulários.
- **`Asset.public_token`**: token opaco de alta entropia (`secrets.token_urlsafe(24)`), único e indexado, usado para compor `https://q.garciamaia.com.br/<public_token>` e gerar a etiqueta QR Code em **SVG** via `segno`.

## Princípios de Isolamento e Segurança

1. **Superfície mínima exposta**: apenas `caddy` publica portas no host (`80` e `443`); `web`, `worker`, `db` e `redis` comunicam-se exclusivamente em `toth_net`. Containers da aplicação executam como `appuser` (UID 1000).
2. **Passaporte Público 100% Stateless**: `PublicQRHostMiddleware` intercepta `q.garciamaia.com.br` (e `/q/<token>`) **antes** de `SessionMiddleware` e `CsrfViewMiddleware`. A resposta não emite `Set-Cookie`, não compartilha cookie de sessão entre subdomínios (`SESSION_COOKIE_DOMAIN = None`), inclui `X-Robots-Tag: noindex, nofollow` e `Cache-Control: no-store`, e bloqueia rotas privadas no host `q.` com HTTP `404`.
3. **Revogação Instantânea**: no login (e-mail/senha ou link mágico), a sessão persiste `organization_id`. A cada requisição autenticada (exceto `/admin/`, `/logout/`, `/health/`, `/auth/link/`), `TenantContextMiddleware` valida no banco se `User`, `Membership` e `Organization` seguem ativos; se qualquer um for desativado, encerra a sessão imediatamente no servidor (`logout(request)`).
4. **Resiliência do Link Mágico e PIN**: `GET /auth/link/<token>/` apenas valida sem consumir (proteção contra prefetch/preview do WhatsApp). `POST` consome atomicamente com `select_for_update(of=("self",))`; em erro de PIN, `register_pin_failure()` é persistido sem consumir o token e bloqueia por 15 minutos após 5 falhas consecutivas.
5. **Isolamento Multi-Tenant e Hierarquia**: todas as views autenticadas filtram por `request.organization` retornando `404` para recursos de outro tenant. Na gestão de equipe, `manager` não pode criar, editar, desativar ou redefinir PIN de `admin`, e nenhum usuário pode desativar a própria `Membership`. Exclusões em Clientes/Unidades/Ativos são exclusivamente `POST` com desativação lógica e bloqueio quando existem registros filhos ativos.
