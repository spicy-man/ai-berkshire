#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ "${1:-}" == "--global" ]]; then
  DEST="${HOME}/.gemini/config/skills"
  MODE="global"
else
  DEST="${ROOT}/.agents/skills"
  MODE="project"
fi

if command -v python3 >/dev/null 2>&1; then
  PY="python3"
elif command -v python >/dev/null 2>&1; then
  PY="python"
else
  echo "[ERROR] Python 3 not found." >&2
  exit 1
fi

"$PY" "${ROOT}/scripts/sync-codex-skills.py"

mkdir -p "${DEST}"

if [[ "${MODE}" == "project" ]]; then
  for existing in "${DEST}"/*; do
    if [[ -d "${existing}" ]]; then
      skill_name="$(basename "${existing}")"
      if [[ ! -d "${ROOT}/codex-skills/${skill_name}" ]]; then
        rm -rf "${DEST:?}/${skill_name}"
      fi
    fi
  done
fi

for skill_dir in "${ROOT}/codex-skills"/*; do
  if [[ -d "${skill_dir}" ]]; then
    skill_name="$(basename "${skill_dir}")"
    rm -rf "${DEST:?}/${skill_name}"
    cp -R "${skill_dir}" "${DEST}/${skill_name}"
  fi
done

echo "Installed Antigravity skills to ${DEST}"
if [[ "${MODE}" == "global" ]]; then
  echo "Mode: Global (~/.gemini/config/skills)"
else
  echo "Mode: Project (.agents/skills)"
  echo 'Tip: Run "./scripts/install-antigravity-skills.sh --global" for global installation across all projects.'
fi
