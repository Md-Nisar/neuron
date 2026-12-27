#!/usr/bin/env bash
# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
#
# Builds the whole local HR test setup, or stops it. For local use only.
#
#   export NVIDIA_API_KEY=...  HR_RUN=$HOME/hr-run
#   evaluation/hr_agent/scripts/setup.sh up      # from nothing to a client ready for questions
#   evaluation/hr_agent/scripts/setup.sh stop    # stops it and keeps the data
#   evaluation/hr_agent/scripts/setup.sh start   # starts it again
#   evaluation/hr_agent/scripts/setup.sh remove  # deletes the containers and their data
#
# HR_RUN holds passwords, keys and logs. It must be outside the repository.
set -euo pipefail
umask 077

SCRIPTS=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$SCRIPTS/../../.." && pwd)
: "${HR_RUN:?set HR_RUN to a new folder outside the repository}"
mkdir -p "$HR_RUN"
HR_RUN=$(cd "$HR_RUN" && pwd)
export HR_RUN
case "$HR_RUN/" in "$REPO"/*) echo "HR_RUN must be outside the repository" >&2; exit 1 ;; esac

PREFIX=${HR_PREFIX:-hr}
PY=$REPO/.venv/bin/python
OWNER="host=127.0.0.1 port=5433 user=neuron_owner password=owner-local-only"
CONTAINERS=("$PREFIX-postgres" "$PREFIX-keycloak" "$PREFIX-embed" "$PREFIX-docling")
MODEL_URL=https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf
MODEL_SHA=06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439

wait_for() { # <what> <command...>
  local what=$1; shift
  for _ in $(seq 90); do "$@" >/dev/null 2>&1 && { echo "ready: $what"; return; }; sleep 2; done
  echo "not ready after 3 minutes: $what (see $HR_RUN/*.log)" >&2
  exit 1
}

services_ready() {
  wait_for Postgres "$PY" -c "import psycopg; psycopg.connect('$OWNER dbname=neuron')"
  wait_for Keycloak curl -sf http://localhost:8180/realms/neuron/.well-known/openid-configuration
  wait_for "embedding model" curl -sf http://127.0.0.1:8085/health
  wait_for "document parser" curl -sf http://127.0.0.1:5001/health
}

run() { # <api|worker|gateway|setup> <command...>, with only that process's settings
  # Becomes the command, so call it in a subshell; then `$!` is the command's own number.
  local name=$1; shift
  cd "$REPO" && unset NVIDIA_API_KEY && . "$HR_RUN/$name.env" && exec "$@"
}

processes() {
  for p in api worker gateway; do
    command=neuron-$p; [ $p = gateway ] && command=neuron-data-gateway
    run $p nohup "$REPO/.venv/bin/$command" >>"$HR_RUN/$p.log" 2>&1 &
    echo $! >"$HR_RUN/$p.pid"
  done
  wait_for "Neuron API" curl -sf http://127.0.0.1:8000/health/ready
}

stop_processes() {
  for p in api worker gateway; do
    [ -f "$HR_RUN/$p.pid" ] || continue
    pid=$(cat "$HR_RUN/$p.pid")
    # Only a process this script started: the number may since belong to another program.
    if ps -o args= -p "$pid" 2>/dev/null | grep -q neuron-; then kill "$pid"; fi
    rm "$HR_RUN/$p.pid"
  done
}

up() {
  : "${NVIDIA_API_KEY:?set NVIDIA_API_KEY}"
  [ ! -e "$HR_RUN/sources.json" ] || { echo "$HR_RUN is already set up; use start" >&2; exit 1; }
  (cd "$REPO" && uv sync --quiet)

  mkdir -p -m 755 "$HR_RUN/model"
  [ -f "$HR_RUN/model/q8.gguf" ] || curl -fL --retry 3 -o "$HR_RUN/model/q8.gguf" "$MODEL_URL"
  echo "$MODEL_SHA  $HR_RUN/model/q8.gguf" | sha256sum -c --quiet
  # The repository's sign-in theme needs its own image, so this realm uses the default theme.
  sed '/"loginTheme"/d' "$REPO/deploy/keycloak/neuron-realm.json" >"$HR_RUN/realm.json"
  chmod 644 "$HR_RUN/realm.json" "$HR_RUN/model/q8.gguf"

  docker run -d --name "$PREFIX-postgres" --shm-size 256m -p 127.0.0.1:5433:5432 \
    -e POSTGRES_USER=neuron_owner -e POSTGRES_PASSWORD=owner-local-only -e POSTGRES_DB=neuron \
    -v "$REPO/deploy/reference/init-roles.sql:/docker-entrypoint-initdb.d/10-roles.sql:ro" \
    -v "$REPO/deploy/reference/init-knowledge.sql:/docker-entrypoint-initdb.d/20-knowledge.sql:ro" \
    pgvector/pgvector:pg16@sha256:0dd3149a06e4579a0d70d8fef9945636cd514005e7237deb27f9b67886f8dc4f
  docker run -d --name "$PREFIX-keycloak" -p 127.0.0.1:8180:8080 \
    -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD=admin-local-only \
    -e KC_HOSTNAME=http://localhost:8180 \
    -v "$HR_RUN/realm.json:/opt/keycloak/data/import/neuron-realm.json:ro" \
    quay.io/keycloak/keycloak:26.8.1@sha256:3f3c5f8e03c614774b4bd9173b88391fefa4153bfc010d8012d59ad825377332 \
    start-dev --import-realm
  docker run -d --name "$PREFIX-embed" -p 127.0.0.1:8085:8080 -v "$HR_RUN/model:/model:ro" \
    ghcr.io/ggml-org/llama.cpp@sha256:39d531ef01cf30b251ab62fcab590bd8476e8a47f03f371ac6b0830859759365 \
    -m /model/q8.gguf --embedding --pooling last -c 8192 -np 4 -ub 2048 -b 2048 -t 3 --host 0.0.0.0
  docker run -d --name "$PREFIX-docling" -p 127.0.0.1:5001:5001 \
    -e DOCLING_SERVE_ENABLE_UI=false -e DOCLING_SERVE_ENABLE_REMOTE_SERVICES=false \
    -e DOCLING_SERVE_ALLOW_EXTERNAL_PLUGINS=false -e DOCLING_SERVE_MAX_SYNC_WAIT=900 \
    -e HF_HUB_OFFLINE=1 \
    quay.io/docling-project/docling-serve-cpu@sha256:7a480a1604fa3b42efeddc7db9527690d9f9bc903226136013e2bfe6b1a4dfb0
  services_ready

  cd "$SCRIPTS"
  "$PY" load.py "$OWNER dbname=postgres" "$HR_RUN"
  "$PY" verify_data.py "$OWNER dbname=client_acme_hr" | tail -n 1
  uv run --no-project --quiet --with reportlab==5.2.0 --with python-docx==1.2.0 --with openpyxl==3.1.5 \
    python documents.py "$HR_RUN/docs"
  "$PY" stack.py "$HR_RUN"
  (run setup "$PY" -m neuron_agent.persistence.cli setup)
  processes
  "$PY" onboard.py
  echo "Done. Ask questions with assess.py; see evaluation/hr_agent/README.md."
}

case "${1:-}" in
  up) up ;;
  start) docker start "${CONTAINERS[@]}"; services_ready; processes ;;
  stop) stop_processes; docker stop "${CONTAINERS[@]}" ;;
  remove) stop_processes; docker rm -f -v "${CONTAINERS[@]}"; echo "Kept $HR_RUN; delete it before the next 'up'." ;;
  *) grep '^#   ' "$0"; exit 2 ;;
esac
