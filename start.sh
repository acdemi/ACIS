#!/usr/bin/env bash
# ACIS Docker one-click launcher (Linux / macOS)
# Usage:
#   ./start.sh            start (build + up + wait healthy)
#   ./start.sh import     optional: import real AgriKG graph into Neo4j
#   ./start.sh status     show service status
#   ./start.sh logs       tail API logs
#   ./start.sh stop       stop (keep data volumes)
# Docker Compose requires private ACIS_API_KEY and NEO4J_PASSWORD values in .env or the environment.
# Optional: export DEEPSEEK_API_KEY before start for LLM Judge/Critic.

set -euo pipefail

# Bypass any system proxy (e.g. Clash) that would hijack httpx requests to
# localhost and return 502 on Docker-published local services (Qdrant 6333).
# Never use a bracketed IPv6 literal ([::1]) here: httpx 0.28 turns it into
# all://*[::1] and raises InvalidURL when the Qdrant client is constructed.
export NO_PROXY="localhost,127.0.0.1,::1"
export no_proxy="$NO_PROXY"

CMD="${1:-start}"

require_docker() {
  if ! docker info >/dev/null 2>&1; then
    echo "[ACIS] Docker is not running. Start Docker first." >&2
    exit 1
  fi
}

wait_healthy() {
  echo "[ACIS] waiting for API health (http://localhost:8000/health) ..."
  for i in $(seq 1 30); do
    sleep 2
    if curl -sf --max-time 3 http://localhost:8000/health >/dev/null 2>&1; then
      echo "[ACIS] API ready: $(curl -sf http://localhost:8000/health)"
      return
    fi
  done
  echo "[ACIS] API did not become ready in 60s; check logs: ./start.sh logs" >&2
  exit 1
}

show_hints() {
  echo ""
  echo "============================================"
  echo "  ACIS is up"
  echo "  API:        http://localhost:8000   (GET /health, POST /diagnose)"
  echo "  Neo4j console: http://localhost:17474"
  echo "  Qdrant:     http://localhost:6333"
  echo "============================================"
  echo ""
  echo "Tips:"
  echo "  - Set ACIS_API_KEY and NEO4J_PASSWORD in .env; do not commit secrets"
  echo "  - API is bound to localhost; send X-API-Key for diagnosis requests"
  echo "  - Enable LLM Judge/Critic by setting DEEPSEEK_API_KEY before start"
  echo "  - Import real AgriKG graph:  ./start.sh import"
  echo "  - Stop:                      ./start.sh stop"
}

case "$CMD" in
  start)
    require_docker
    docker compose up -d --build
    wait_healthy
    show_hints
    ;;
  import)
    require_docker
    if [ ! -d "data/Agriculture_KnowledgeGraph-master" ]; then
      echo "[ACIS] data/Agriculture_KnowledgeGraph-master not found; skipping import."
      echo "       Unpack AgriKG data there and re-run ./start.sh import"
      exit 0
    fi
    docker compose exec api python scripts/import_agrikg.py --yes
    ;;
  status) require_docker; docker compose ps ;;
  logs)   require_docker; docker compose logs -f api ;;
  stop)
    require_docker
    docker compose down
    echo "[ACIS] stopped (volumes kept). To wipe data: docker compose down -v"
    ;;
  *)
    echo "Usage: $0 [start|import|status|logs|stop]"
    exit 1
    ;;
esac
