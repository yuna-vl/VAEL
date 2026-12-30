#!/usr/bin/env bash
set -euo pipefail

# Vael uninstaller — removes ONLY Vael's own processes, containers, volume,
# images, model cache, and .venv. NEVER runs any global Docker prune.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}"

echo "=== Vael Uninstaller ==="
echo "Workspace: ${PROJECT_DIR}"
echo

# 1. Stop any running Vael processes (API, worker, MCP, local model service)
echo "Checking for running Vael processes..."
pkill -f "uvicorn vael\.api\.main" 2>/dev/null || true
pkill -f "vael\.worker" 2>/dev/null || true
pkill -f "vael\.mcp" 2>/dev/null || true
pkill -f "vael\.models" 2>/dev/null || true

# 2. Offer a database backup before destroying anything
if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx "vael-db"; then
  read -r -p "Create a PostgreSQL backup before uninstalling? [y/N] " backup_reply
  if [[ "${backup_reply}" =~ ^[Yy]$ ]]; then
    BACKUP_FILE="${PROJECT_DIR}/vael_backup_$(date +%Y%m%d_%H%M%S).sql"
    echo "Writing backup to ${BACKUP_FILE}..."
    docker exec vael-db pg_dump -U vael vael > "${BACKUP_FILE}"
    echo "Backup saved: ${BACKUP_FILE}"
  fi
fi

# 3. Require explicit typed confirmation
echo
echo "This will permanently remove:"
echo "  - Vael Docker container (vael-db) and its named volume (pgdata)"
echo "  - Vael Docker image(s) defined in docker-compose.yml"
echo "  - Vael local model cache (~/.cache/vael and bge-m3 / bge-reranker-v2-m3 caches)"
echo "  - Python virtual environment (${PROJECT_DIR}/.venv)"
echo
read -r -p "Type 'DELETE VAEL' to confirm: " confirm
if [[ "${confirm}" != "DELETE VAEL" ]]; then
  echo "Aborted. Nothing was removed."
  exit 1
fi

# 4. Stop and remove ONLY Vael's compose containers, named volume, and images
if command -v docker >/dev/null 2>&1; then
  echo "Removing Vael Docker container, volume, and compose image(s)..."
  docker compose -f "${PROJECT_DIR}/docker-compose.yml" down -v --rmi all --remove-orphans || true
fi

# 5. Remove Vael model caches (only Vael-specific directories)
rm -rf "${HOME}/.cache/vael"
rm -rf "${HOME}/.cache/huggingface/hub/models--BAAI--bge-m3"
rm -rf "${HOME}/.cache/huggingface/hub/models--BAAI--bge-reranker-v2-m3"

# 6. Remove project .venv
rm -rf "${PROJECT_DIR}/.venv"

echo "Vael has been uninstalled."
