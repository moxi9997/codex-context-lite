#!/usr/bin/env bash
# Codex Context Lite — One-line installer with mandatory SHA-256 verification (macOS / Linux)
set -euo pipefail

REPO="moxi9997/codex-context-lite"
MANIFEST_URL="https://github.com/${REPO}/releases/latest/download/manifest.json"
INSTALL_ROOT="${CODEX_CONTEXT_INSTALL_DIR:-${HOME}/.codex-context-lite}"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

echo "==> Fetching latest manifest from ${REPO}..."
curl -fsSL "${MANIFEST_URL}" -o "${TMP_DIR}/manifest.json"

read -r VERSION ZIP_URL ZIP_SHA < <(python3 -c '
import json, sys
m = json.load(open(sys.argv[1], encoding="utf-8"))
print(m["version"], m["macos_zip_url"], m["macos_zip_sha256"])
' "${TMP_DIR}/manifest.json")

echo "==> Downloading v${VERSION}..."
curl -fsSL "${ZIP_URL}" -o "${TMP_DIR}/plugin.zip"

ACTUAL_SHA="$(python3 -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "${TMP_DIR}/plugin.zip")"
if [ "${ACTUAL_SHA}" != "${ZIP_SHA}" ]; then
  echo "ERROR: SHA-256 mismatch! expected=${ZIP_SHA} actual=${ACTUAL_SHA}" >&2
  exit 1
fi
echo "==> SHA-256 verified (${ACTUAL_SHA:0:16}...)"

mkdir -p "${INSTALL_ROOT}"
python3 -c '
import shutil, sys, zipfile
from pathlib import Path
dst = Path(sys.argv[2])
stage = Path(sys.argv[3])
with zipfile.ZipFile(sys.argv[1]) as z:
    z.extractall(stage)
src = stage / "codex-context-lite-marketplace"
target = dst / "codex-context-lite-marketplace"
if target.exists():
    shutil.rmtree(target)
shutil.move(str(src), str(target))
' "${TMP_DIR}/plugin.zip" "${INSTALL_ROOT}" "${TMP_DIR}/stage"

MARKETPLACE="${INSTALL_ROOT}/codex-context-lite-marketplace"
echo "==> Installed marketplace to ${MARKETPLACE}"

if command -v codex >/dev/null 2>&1; then
  echo "==> Registering plugin with codex CLI..."
  codex plugin marketplace add "${MARKETPLACE}" >/dev/null 2>&1 || true
  codex plugin add codex-context-lite@codex-context-lite-local
  echo "==> Done! Restart Codex desktop app to load v${VERSION}."
else
  echo "==> codex CLI not found in PATH. Run manually after installing Codex:"
  echo "    codex plugin marketplace add \"${MARKETPLACE}\""
  echo "    codex plugin add codex-context-lite@codex-context-lite-local"
fi
