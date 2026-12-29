# Arquitetura — Fase 0 (Walking Skeleton)

## Visão Geral

O `toth` adota uma arquitetura de **monólito modular** para entregar velocidade de evolução sem abrir mão de fronteiras claras entre o núcleo da plataforma e as verticais de negócio.

- **`src/config/`**: camada de bootstrap da aplicação (settings por ambiente em `settings/base.py`, `dev.py` e `prod.py`, configuração do Celery e roteamento principal).
- **`src/apps/core/`**: núcleo transversal e agnóstico de vertical. Na Fase 0, expõe a página de status em `/` e o endpoint de observabilidade real em `/health/`.
- **`src/apps/verticals/`**: namespace isolado para verticais futuras. O núcleo (`core`) não conhece nem importa nada de `verticals`.

## Fluxo de Requisições e Topologia de Rede

```text
Internet (HTTPS :443 / HTTP :80)
        │
        ▼
┌──────────────────────────────────────────┐
│  caddy (caddy:2-alpine)                  │
│  Portas no host: 80:80, 443:443          │
│  TLS/ACME automático:                    │
│    dev.garciamaia.com.br                 │
└───────────────────┬──────────────────────┘
                    │ HTTP interno (rede toth_net)
                    ▼
┌──────────────────────────────────────────┐
│  web (Django 5.2 + Gunicorn :8000)       │
│  Sem portas publicadas no host           │
└───────┬──────────────────────────┬───────┘
        │                          │
        │ PostgreSQL :5432         │ Redis :6379
        │ (rede interna)           │ (rede interna)
        ▼                          ▼
┌───────────────────┐    ┌──────────────────────────┐
│ db                │    │ redis (redis:7-alpine)   │
│ postgres:16-alpine│    │ Sem portas no host       │
│ Sem portas no host│    └─────────────┬────────────┘
└─────────▲─────────┘                  │ Broker / Result Backend
          │                            ▼
          │              ┌──────────────────────────┐
          └──────────────┤ worker (Celery 5)        │
                         │ Sem portas no host       │
                         └──────────────────────────┘
```

## Princípios de Isolamento e Segurança

1. **Superfície mínima exposta**: apenas o serviço `caddy` publica portas no host (`80` e `443`). `web`, `worker`, `db` e `redis` comunicam-se exclusivamente pela rede interna `toth_net`.
2. **Proxy reverso confiável**: o Django lê `X-Forwarded-Proto` (`SECURE_PROXY_SSL_HEADER`) e `X-Forwarded-Host` enviados pelo Caddy para reconhecer requisições HTTPS corretamente (incluindo validação CSRF).
3. **Execução sem privilégios**: os containers `web` e `worker` rodam com usuário não-root (`appuser`, UID 1000).
4. **Verificação real de saúde (`/health/`)**: executa `SELECT 1` no PostgreSQL e `PING` no Redis, retornando HTTP `200` somente quando ambos respondem, ou HTTP `503` em caso de falha.
5. **Persistência**: dados do banco (`postgres_data`), Redis (`redis_data`) e certificados/estado do Caddy (`caddy_data`, `caddy_config`) usam volumes nomeados do Docker.
