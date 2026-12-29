# AGENTS.md — Regras Invioláveis do Repositório `toth`

Este documento define o contrato técnico e operacional que todo agente e desenvolvedor deve seguir ao trabalhar no repositório `toth`.

## 1. Idioma e Comunicação
- **Responder sempre em Português do Brasil (pt-BR)** em todas as sessões futuras — incluindo planos, explicações, resumos de comandos e documentação.
- Manter código-fonte, identificadores, commits técnicos convencionais e termos técnicos padrão do ecossistema (ex.: `healthcheck`, `worker`, `reverse_proxy`, `JSONB`) em sua grafia padrão.

## 2. Stack Fixa
Não introduzir frameworks, bancos ou runtimes fora desta stack sem decisão arquitetural explicitamente aprovada:
- **Linguagem**: Python 3.12
- **Framework Web**: Django 5.2 LTS (servido via Gunicorn)
- **Banco de Dados**: PostgreSQL 16 (preparado para uso futuro de `JSONB`)
- **Cache / Broker**: Redis 7
- **Processamento Assíncrono**: Celery 5
- **Frontend**: HTMX + Tailwind CSS
- **Proxy Reverso / TLS**: Caddy 2 (HTTPS automático via ACME)
- **Testes**: Pytest + `pytest-django`

## 3. Arquitetura de Monólito Modular
- **`src/config/`**: configuração Django modular (`settings/base.py`, `dev.py`, `prod.py`), roteamento raiz, ASGI/WSGI e `celery.py`.
- **`src/apps/core/`**: código de negócio **estritamente agnóstico de vertical** (infraestrutura de aplicação, domínio comum, health checks, autenticação/tenancy futuros).
- **`src/apps/verticals/`**: verticais de negócio isoladas em módulos próprios.
- **Regra inviolável de desacoplamento**: NUNCA acoplar termos, modelos, regras ou dependências específicas de uma vertical (por exemplo, `pmoc`) dentro de `src/apps/core/`. A dependência deve apontar das verticais para o `core`, nunca o contrário.

## 4. Segurança de Rede e Containers
- **NUNCA mapear portas do PostgreSQL (`5432`) ou do Redis (`6379`) para o host** no `docker-compose.yml`. Toda comunicação entre aplicação, worker, banco e cache deve ocorrer exclusivamente na rede interna do Docker (`toth_net`).
- Apenas o proxy reverso (`caddy`) pode publicar portas no host (`80:80` e `443:443`).
- Containers da aplicação devem executar com **usuário não-root** e não devem incluir segredos ou `.env` na imagem (`.dockerignore` obrigatório).
- Todos os serviços de longa duração no `docker-compose.yml` devem manter política `restart: unless-stopped`.

## 5. Higiene, Dependências e Qualidade
- **NUNCA commitar `.env`** nem credenciais/chaves reais no Git.
- **Sempre manter `.env.example` atualizado** sempre que qualquer variável de ambiente for criada, renomeada ou removida.
- **Sempre pinar versões explicitamente (`==`)** em `requirements.txt` e `requirements-dev.txt`.
- **Sempre rodar `pytest`** (`docker compose exec web pytest`) e garantir que todos os testes passam antes de concluir qualquer tarefa.
- **Sempre reiniciar `web`, `worker` e `beat`** (`docker compose restart web worker beat`) após qualquer edição de código Python em `src/` antes da validação final (mesmo com bind mount `./src:/app/src`, o Gunicorn e os processos Celery mantêm o código anterior em memória até serem reiniciados).
- Registrar decisões técnicas relevantes e evidências de validação em `docs/02_decisoes_e_testes.md`.
