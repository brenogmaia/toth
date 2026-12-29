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
   - Versões fixadas com `==` em `requirements.txt` (`Django==5.2.20`, `celery==5.7.0`, `django-environ==0.14.0`, `gunicorn==27.0.1`, `psycopg[binary]==3.3.11`, `redis==8.2.1`, `whitenoise==6.12.0`) e `requirements-dev.txt` (`pytest==9.2.0`, `pytest-django==4.14.0`) para builds reproduzíveis.
6. **Cache do Pytest em `/tmp/.pytest_cache`**:
   - Configurado `cache_dir = "/tmp/.pytest_cache"` no `pyproject.toml` para manter `/app` sem necessidade de escrita pelo usuário não-root `appuser` e eliminar avisos de permissão ao rodar `pytest`.
7. **Padronização de comunicação em pt-BR**:
   - Regra formalizada em `AGENTS.md` para todas as sessões futuras.

### Log de Validação da Fase 0

- **Build e orquestração (`docker compose up -d --build` / `docker compose ps`)**:
  - Todos os 5 serviços (`db`, `redis`, `web`, `worker`, `caddy`) subiram com `restart: unless-stopped`.
  - Healthchecks saudáveis em `db`, `redis` e `web` (via Python puro em `http://127.0.0.1:8000/health/`).
  - Auditoria de portas confirmada: apenas `caddy` publica `80:80` e `443:443` no host; `db`, `redis`, `web` e `worker` permanecem restritos à rede interna `toth_net`.
- **Execução não-root (`docker compose exec -T web id`)**:
  - Confirmado `uid=1000(appuser) gid=1000(appuser)`.
- **Django migrations e check**:
  - `python src/manage.py migrate --noinput`: todas as migrations iniciais aplicadas com sucesso no PostgreSQL 16.
  - `python src/manage.py check`: `System check identified no issues (0 silenced).`
- **Celery worker (`docker compose exec -T worker celery -A config inspect ping`)**:
  - `1 node online` respondendo `OK / pong` via Redis 7.
- **Testes automatizados (`docker compose exec -T web pytest -v`)**:
  - `4 passed in 0.39s` (0 warnings): `GET /` (200), `GET /health/` saudável com DB e Redis reais (200), e cenários degradados de falha de DB (503) e falha de Redis (503).
- **HTTPS ponta a ponta via Caddy (`https://dev.garciamaia.com.br`)**:
  - Certificado TLS emitido automaticamente (TLSv1.3 / HTTP/2).
  - `GET https://dev.garciamaia.com.br/` → `HTTP/2 200` com HTML exibindo `Toth Core — Ambiente de Desenvolvimento Online`.
  - `GET https://dev.garciamaia.com.br/health/` → `HTTP/2 200` com JSON `{"status": "ok", "db": "ok", "redis": "ok"}`.
- **Higiene Git (`git status -uall`)**:
  - `.env` gerado localmente com permissões `600` e devidamente ignorado pelo `.gitignore`.
