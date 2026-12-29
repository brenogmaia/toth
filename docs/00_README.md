# Toth

Plataforma SaaS B2B de conformidade e recorrência operacional em campo, estruturada como **monólito modular** em Python/Django.

## Stack Tecnológica

- **Backend**: Python 3.12, Django 5.2 LTS, Gunicorn
- **Banco de Dados**: PostgreSQL 16 (preparado para `JSONB`)
- **Cache & Filas**: Redis 7 + Celery 5
- **Frontend (fases seguintes)**: HTMX + Tailwind CSS
- **Proxy Reverso & HTTPS**: Caddy 2 (ACME automático)
- **Testes**: Pytest + `pytest-django`
- **Infraestrutura**: Docker + Docker Compose

## Estrutura do Projeto

```text
toth/
├── AGENTS.md                 # Contrato e regras invioláveis do repositório
├── Dockerfile                # Imagem Python 3.12-slim não-root
├── docker-compose.yml        # Stack completa (web, worker, db, redis, caddy)
├── requirements.txt          # Dependências de produção pinadas
├── requirements-dev.txt      # Dependências de dev/testes pinadas
├── pyproject.toml            # Configuração do Pytest
├── deploy/Caddyfile          # Proxy reverso HTTPS (dev.garciamaia.com.br)
├── docs/                     # Documentação operacional e arquitetural
└── src/
    ├── manage.py
    ├── config/               # Settings modulares, URLs, WSGI/ASGI, Celery
    └── apps/
        ├── core/             # Núcleo agnóstico de vertical
        └── verticals/        # Verticais isoladas de negócio
```

## Configuração Inicial

1. Copie o template de ambiente (caso `.env` ainda não exista):
   ```bash
   cp .env.example .env
   ```
2. Preencha `DJANGO_SECRET_KEY` e `POSTGRES_PASSWORD` com valores aleatórios fortes em `.env` (nunca versione este arquivo).

## Comandos Principais de Operação

### Subir e rebuildar a stack
```bash
docker compose up -d --build
```

### Verificar status dos containers
```bash
docker compose ps
```

### Acompanhar logs
```bash
# Todos os serviços
docker compose logs -f

# Serviço específico (web, worker, caddy, db, redis)
docker compose logs -f web caddy
```

### Executar migrations e verificações do Django
```bash
docker compose exec web python src/manage.py migrate --noinput
docker compose exec web python src/manage.py check
```

### Verificar Celery worker
```bash
docker compose exec worker celery -A config inspect ping
```

### Executar suíte de testes (`pytest`)
```bash
docker compose exec web pytest -v
```

### Parar a stack (preservando volumes)
```bash
docker compose down
```
