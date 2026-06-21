# RCA Eval Agent - common commands.
# Usage examples:
#   make run-offline CASE=checkoutservice_cpu/1   # no Docker needed
#   make doctor                                   # check your environment
#   make up                                       # start infra (RabbitMQ/Redis/Postgres)
#   make agents && make run CASE=checkoutservice_cpu/1
#   make dashboard

# Prefer project venv so `make agents` can import the `rca` package.
PY ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python)
CASE ?= checkoutservice_cpu/1
export MPLCONFIGDIR := $(CURDIR)/.mplconfig

# Docker Desktop on macOS is often NOT on PATH (broken /usr/local/bin symlink).
DOCKER := $(shell \
  if command -v docker >/dev/null 2>&1; then command -v docker; \
  elif test -x /Applications/Docker.app/Contents/Resources/bin/docker; then \
    echo /Applications/Docker.app/Contents/Resources/bin/docker; \
  else echo docker; fi)

# Docker Desktop credential helpers live next to the binary — add to PATH for compose.
DOCKER_BIN := $(shell dirname "$(DOCKER)")
export PATH := $(DOCKER_BIN):$(PATH)
export DOCKER := $(DOCKER)

DC := $(DOCKER) compose

SERVICE ?= checkoutservice
FAULT ?= cpu

.PHONY: help doctor up down logs ps data agents stop-agents metrics-agent log-agent trace-agent \
        run run-offline live-up live-down live-run chaos dashboard stack-up stack-down stack-reset-infra stack-health stack-monitoring stack-agents \
        slm-pull investigate investigate-% ui-build ui-dev ui-install \
        demo demo-data demo-redis demo-memory demo-offline clean

INFRA_FAULT ?= secrets_misconfig

COMPOSE_LIVE := $(DC) -f docker-compose.yml -f docker-compose.live.yml
COMPOSE_STACK := $(DC) -f docker-compose.yml -f docker-compose.live.yml -f docker-compose.investigate.yml

help:
	@echo "Targets:"
	@echo "  doctor       - check Python, Docker, Ollama, data"
	@echo "  run-offline  - RCA from static RCAEval files (no broker)"
	@echo "  up / down    - start/stop Docker infra (RabbitMQ, Redis :6380, Postgres :5433)"
	@echo "  live-up      - start infra + live microservices demo"
	@echo "  live-run     - REAL fault in Docker + live telemetry + RCA"
	@echo "  chaos        - continuous random stress-ng faults"
	@echo "  agents       - start the 3 consumer agents"
	@echo "  run CASE=... - replay static case through RabbitMQ"
	@echo "  dashboard    - web UI at http://localhost:8088"
	@echo "  demo-redis   - Redis cache down scenario (best demo)"
	@echo "  demo-memory  - memory overload scenario"
	@echo "  demo         - run demo-redis + instructions"
	@echo "  stack-up     - full Docker stack (infra + live + mock-infra + SLM + dashboard)"
	@echo "  ui-build     - build React 3D UI (Vite + R3F + Framer Motion)"
	@echo "  ui-dev       - Vite dev server with API proxy (:5173)"
	@echo "  investigate  - KG probe walk (INFRA_FAULT=postgres_down, dns_failure, ...)"

doctor:
	@echo "=== RCA Eval Agent — environment check ==="
	@echo "Python:  $$($(PY) --version 2>&1)"
	@echo "Docker:  $(DOCKER)"
	@$(DOCKER) --version 2>/dev/null && $(DC) ps 2>/dev/null || \
	  echo "  ✗ Docker not reachable. Offline mode still works (make run-offline)."
	@echo "Ollama:  $$(curl -sf $(OLLAMA_HOST) 2>/dev/null && echo ok || echo not running — set OLLAMA_ENABLED=0 or start Ollama)"
	@echo "Data:    $$(test -f data/re2-ob/checkoutservice_cpu/1/inject_time.txt && echo synthetic case ready || echo run: python scripts/download_data.py --synthetic)"
	@echo "SQLite:  artifacts/runs.db (auto-created on offline runs)"
	@echo ""
	@echo "Quick start (no Docker):  make run-offline CASE=checkoutservice_cpu/1"

up:
	@test -x "$(DOCKER)" || (echo "Docker not found. Install Docker Desktop or add it to PATH:" && \
	  echo '  export PATH="/Applications/Docker.app/Contents/Resources/bin:$$PATH"' && exit 1)
	$(DC) up -d
	@echo "Infra started. Redis :6380, Postgres :5433 (avoids local port clashes)."

down:
	$(DC) down

logs:
	$(DC) logs -f

ps:
	$(DC) ps

data:
	$(PY) scripts/download_data.py

# Start all three agents in the background (logs go to .logs/).
agents:
	@mkdir -p .logs
	@echo "Starting metrics/log/trace agents (logs in .logs/) ..."
	@cd "$(CURDIR)" && $(PY) -m rca.agents.metrics_agent >> .logs/metrics_agent.log 2>&1 & echo $$! > .logs/metrics_agent.pid
	@sleep 0.5
	@cd "$(CURDIR)" && $(PY) -m rca.agents.log_agent     >> .logs/log_agent.log     2>&1 & echo $$! > .logs/log_agent.pid
	@sleep 0.5
	@cd "$(CURDIR)" && $(PY) -m rca.agents.trace_agent   >> .logs/trace_agent.log   2>&1 & echo $$! > .logs/trace_agent.pid
	@sleep 1
	@pgrep -f rca.agents.metrics_agent >/dev/null && echo "✓ Agents running." || \
	  (echo "✗ Agents failed to start. Check .logs/*.log" && exit 1)

stop-agents:
	@for f in .logs/*.pid; do [ -f "$$f" ] && kill `cat $$f` 2>/dev/null; rm -f $$f; done
	@pkill -f "rca.agents.metrics_agent" 2>/dev/null || true
	@pkill -f "rca.agents.log_agent"     2>/dev/null || true
	@pkill -f "rca.agents.trace_agent"   2>/dev/null || true
	@echo "Agents stopped."

metrics-agent:
	$(PY) -m rca.agents.metrics_agent

log-agent:
	$(PY) -m rca.agents.log_agent

trace-agent:
	$(PY) -m rca.agents.trace_agent

run:
	$(PY) -m rca.pipeline --case $(CASE)

run-offline:
	$(PY) -m rca.pipeline --case $(CASE) --offline

stack-unpause:
	@echo "Unpausing containers left paused by fault injection..."
	@paused=$$($(DOCKER) ps -a --filter status=paused --format '{{.Names}}' 2>/dev/null); \
	if [ -n "$$paused" ]; then \
	  echo "$$paused" | while read c; do \
	    [ -n "$$c" ] && $(DOCKER) unpause "$$c" && echo "  unpaused $$c"; \
	  done; \
	else echo "  (none paused)"; fi

stack-up: stack-unpause ui-build
	@test -x "$(DOCKER)" || (echo "Docker not found. Install Docker Desktop or run:" && \
	  echo '  export PATH="/Applications/Docker.app/Contents/Resources/bin:$$PATH"' && exit 1)
	@echo "Starting infra (postgres, redis, rabbitmq, neo4j)…"
	$(COMPOSE_STACK) up -d postgres redis rabbitmq neo4j localstack mock-infra ollama
	@echo "Waiting for infra health (up to 90s)…"
	@for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18; do \
	  pg=$$($(DOCKER) inspect rca_postgres --format '{{.State.Health.Status}}' 2>/dev/null); \
	  mq=$$($(DOCKER) inspect rca_rabbitmq --format '{{.State.Health.Status}}' 2>/dev/null); \
	  rd=$$($(DOCKER) inspect rca_redis --format '{{.State.Health.Status}}' 2>/dev/null); \
	  if [ "$$pg" = "healthy" ] && [ "$$mq" = "healthy" ] && [ "$$rd" = "healthy" ]; then \
	    echo "  infra ready (postgres=$$pg rabbitmq=$$mq redis=$$rd)"; break; \
	  fi; \
	  echo "  waiting… postgres=$${pg:-?} rabbitmq=$${mq:-?} redis=$${rd:-?}"; \
	  sleep 5; \
	done
	$(COMPOSE_STACK) up -d --build
	@echo "Stack: dashboard http://localhost:8088 | Neo4j :7474 | SQS :4567 | frontend :18080"
	@echo "Free monitors: builtin health + log watcher (auto). Optional: make stack-monitoring"

stack-reset-infra:
	@echo "Removing infra containers + volumes (postgres/redis/rabbitmq/neo4j data)…"
	$(COMPOSE_STACK) down
	-$(DOCKER) volume rm practicercaeval_postgres_data practicercaeval_rabbitmq_data \
	  practicercaeval_redis_data practicercaeval_neo4j_data 2>/dev/null || true
	@echo "Done. Run: make stack-up"

stack-health:
	@$(DOCKER) ps -a --filter name=rca_ --format 'table {{.Names}}\t{{.Status}}' 2>/dev/null || \
	  echo "Docker not in PATH — run: export PATH=\"/Applications/Docker.app/Contents/Resources/bin:\$$PATH\""

stack-monitoring:
	$(COMPOSE_STACK) --profile monitoring up -d blackbox-exporter prometheus alertmanager
	@echo "Prometheus http://localhost:9090 | Alertmanager http://localhost:9093"
	@echo "Alerts → http://localhost:8088/api/integrations/alerts/webhook → SQS → agent"
	@echo "SLM model: make slm-pull"

ui-install:
	cd frontend && npm install

ui-build:
	cd frontend && npm install && npm run build

ui-dev:
	cd frontend && npm run dev

stack-down:
	$(COMPOSE_STACK) down

stack-agents:
	$(COMPOSE_STACK) --profile agents up -d metrics-agent log-agent trace-agent

slm-pull:
	$(DOCKER) exec rca_ollama ollama pull $(or $(SLM_MODEL),qwen2.5:1.5b)

investigate:
	$(PY) -m rca.pipeline --investigate --inject-fault $(INFRA_FAULT) --scenario checkout_failure

investigate-%:
	$(PY) -m rca.pipeline --investigate --inject-fault $* --scenario checkout_failure

live-up:
	@test -x "$(DOCKER)" || (echo "Docker not found." && exit 1)
	$(COMPOSE_STACK) up -d --build
	@echo "Live demo up. Services: frontend, checkoutservice, paymentservice, cartservice + loadgen + mock-infra"
	@echo "Frontend: http://localhost:18080/checkout"

live-down:
	$(COMPOSE_LIVE) down

live-run:
	@echo "Ensure agents are running: make agents"
	$(PY) -m rca.pipeline --live --service $(SERVICE) --fault $(FAULT)

chaos:
	$(PY) -m rca.fault_scheduler --interval 20 --duration 30

dashboard:
	$(PY) -m rca.api.server

demo-data:
	$(PY) scripts/download_data.py --synthetic --service checkoutservice --fault cpu
	$(PY) scripts/download_data.py --synthetic --service cartservice --fault redis
	$(PY) scripts/download_data.py --synthetic --service cartservice --fault mem
	@echo "✓ Demo cases: checkoutservice_cpu/1, cartservice_redis/1, cartservice_mem/1"

demo-redis: demo-data
	@echo "=== Redis Cache Down — realistic RCA scenario ==="
	$(PY) -m rca.pipeline --offline --case cartservice_redis/1
	@echo "Open http://localhost:8088 → Reports → see Investigation Timeline"

demo-memory: demo-data
	@echo "=== Memory Overload — realistic RCA scenario ==="
	$(PY) -m rca.pipeline --offline --case cartservice_mem/1
	@echo "Open http://localhost:8088 → Reports"

# Reliable demo: offline RCA always produces a Hit@1 report in ~15s.
demo-offline:
	@echo ""
	@echo "=== RCA Eval Demo (offline) ==="
	@echo "Running RCA on checkoutservice_cpu/1 ..."
	$(PY) -m rca.pipeline --offline --case checkoutservice_cpu/1
	@echo ""
	@echo "✓ Report saved. Next steps:"
	@echo "  1. make dashboard          (if not already running)"
	@echo "  2. Open http://localhost:8088"
	@echo "  3. Click Reports → select the latest run"
	@echo "  4. Show: verdict=checkoutservice, fault=cpu, Hit@1 ✓, agent findings, causal graph"
	@echo ""

demo:
	@echo ""
	@echo "╔══════════════════════════════════════════════════════════════╗"
	@echo "║  RCA Eval Agent — Demo Script                                ║"
	@echo "╚══════════════════════════════════════════════════════════════╝"
	@echo ""
	@echo "STORY: Cart/checkout failing. SRE drills from symptom → Redis/memory root cause."
	@echo ""
	@echo "── Best demo (Redis down) ──"
	@echo "  Terminal 1:  make dashboard"
	@echo "  Terminal 2:  make demo-redis"
	@echo "  Browser:     Overview → Demo Scenarios, or Reports"
	@echo ""
	@echo "── Option A: CPU case ──"
	@echo "  make demo-offline"
	@echo ""
	@echo "── Option B: Live fault injection ──"
	@echo "  Terminal 1:  make up && make live-up"
	@echo "  Terminal 2:  make agents"
	@echo "  Terminal 3:  make dashboard"
	@echo "  Browser:     http://localhost:8088"
	@echo "  Click:       Run Live RCA  (injects CPU on checkoutservice)"
	@echo "  Watch:       Agents page → auto-opens curated report"
	@echo ""
	@$(MAKE) demo-redis

clean:
	rm -rf .logs
