#!/usr/bin/env bash
set -euo pipefail

# Universal, idempotent, zero-sudo installer for OntoGraph (Linux verified; macOS unverified; WSL2 on Windows).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

INSTALL_ROOT="${ONTOGRAPH_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/ontograph}"
BIN_DIR="${ONTOGRAPH_BIN_DIR:-$HOME/.local/bin}"
TIER="light"
WITH_GRAMMARS=0
SOURCE_SPEC=""
DRY_RUN=0
VERIFY_ONLY=0
SKIP_DOCTOR=0
ALLOW_ROOT=0
NO_SETUP_HINT=0

usage() {
  cat <<'EOF'
Usage: scripts/install.sh [options]

Options:
  --light            Install zero-ML core + [mcp] runtime (default)
  --with-grammars    Also install optional polyglot Tree-sitter grammars ([grammars])
  --with-lightgbm    Also install pinned LightGBM into isolated ml-venv
  --with-ml-cpu      Also install pinned CPU PyTorch + LightGBM + safetensors into isolated ml-venv
  --prefix DIR       Isolated install root (default: ~/.local/share/ontograph)
  --bin-dir DIR      Stable executable directory (default: ~/.local/bin)
  --from PATH        Wheel file or local OntoGraph checkout directory
  --dry-run          Print detected environment and install plan without modifying disk
  --verify-only      Verify an existing installation without reinstalling
  --skip-doctor      Skip `ontograph doctor --mcp` health check
  --no-setup-hint    Suppress post-install `ontograph setup` hint
  --allow-root       Allow running as UID 0 (not recommended)
  -h, --help         Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --light) TIER="light"; shift ;;
    --with-grammars) WITH_GRAMMARS=1; shift ;;
    --with-lightgbm) TIER="lightgbm"; shift ;;
    --with-ml-cpu) TIER="ml-cpu"; shift ;;
    --prefix)
      [[ $# -ge 2 ]] || { echo "error: --prefix requires a value" >&2; exit 2; }
      INSTALL_ROOT="$2"; shift 2 ;;
    --bin-dir)
      [[ $# -ge 2 ]] || { echo "error: --bin-dir requires a value" >&2; exit 2; }
      BIN_DIR="$2"; shift 2 ;;
    --from)
      [[ $# -ge 2 ]] || { echo "error: --from requires a value" >&2; exit 2; }
      SOURCE_SPEC="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --verify-only) VERIFY_ONLY=1; shift ;;
    --skip-doctor) SKIP_DOCTOR=1; shift ;;
    --no-setup-hint) NO_SETUP_HINT=1; shift ;;
    --allow-root) ALLOW_ROOT=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ "$(id -u)" -eq 0 && "$ALLOW_ROOT" -ne 1 ]]; then
  echo "error: refusing to run as root (no sudo needed). Pass --allow-root only inside containers." >&2
  exit 2
fi

RAW_OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
RAW_ARCH="$(uname -m | tr '[:upper:]' '[:lower:]')"
case "$RAW_OS" in
  linux) OS_NAME="linux" ;;
  darwin) OS_NAME="macos" ;;
  *) echo "error: unsupported POSIX OS '$RAW_OS'. On Windows, use WSL2." >&2; exit 2 ;;
esac
case "$RAW_ARCH" in
  x86_64|amd64) ARCH="x86_64" ;;
  aarch64|arm64) ARCH="arm64" ;;
  *) ARCH="$RAW_ARCH" ;;
esac

if [[ -z "$SOURCE_SPEC" ]]; then
  if [[ -f "$REPO_ROOT/pyproject.toml" ]]; then
    SOURCE_SPEC="$REPO_ROOT"
  else
    echo "error: pass --from /path/to/ontograph.whl or run from an OntoGraph checkout." >&2
    exit 2
  fi
fi

if [[ "$SOURCE_SPEC" == *"://"* ]]; then
  echo "error: remote URL sources are refused by default; clone/download a verified checkout or wheel first." >&2
  exit 2
fi

UV_BIN="$(command -v uv || true)"
PY_BIN=""
for cand in python3.12 python3.11 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
      PY_BIN="$(command -v "$cand")"
      break
    fi
  fi
done

VENV_DIR="$INSTALL_ROOT/venv"
STAGE_DIR="$INSTALL_ROOT/venv.staging"
PREV_DIR="$INSTALL_ROOT/venv.prev"
STATE_FILE="$INSTALL_ROOT/.install_state.json"
WRAPPER="$BIN_DIR/ontograph"

echo "OntoGraph Installer"
echo "  OS/Arch:     $OS_NAME/$ARCH"
echo "  Tier:        $TIER (auto ranking policy default; no model weights downloaded)"
echo "  Install dir: $INSTALL_ROOT"
echo "  Executable:  $WRAPPER"
echo "  Source:      $SOURCE_SPEC"
echo "  uv found:    ${UV_BIN:-no}"
echo "  Python 3.11+: ${PY_BIN:-missing}"

if [[ "$OS_NAME" == "macos" ]]; then
  echo "  Note:        macOS is currently UNVERIFIED in CI."
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "  Mode:        dry-run (no files modified)"
  if [[ -z "$PY_BIN" && -n "$UV_BIN" ]]; then
    echo "  Plan:        would provision Python 3.12 via uv"
  elif [[ -z "$PY_BIN" ]]; then
    echo "  Plan:        Python 3.11+ required (install Python 3.11+ or uv)"
    exit 1
  fi
  echo "  Plan:        stage isolated venv -> install '${SOURCE_SPEC}[mcp]' -> link '$WRAPPER' -> doctor --mcp"
  if [[ "$TIER" != "light" ]]; then
    echo "  Plan:        run '$WRAPPER runtime install-ml --tier $TIER --install-root $INSTALL_ROOT'"
  fi
  exit 0
fi

if [[ "$VERIFY_ONLY" -eq 1 ]]; then
  if [[ ! -x "$WRAPPER" ]]; then
    echo "error: executable not found at $WRAPPER" >&2
    exit 1
  fi
  "$WRAPPER" doctor --mcp
  exit $?
fi

mkdir -p "$INSTALL_ROOT" "$BIN_DIR"

if [[ -f "$STATE_FILE" && -n "$PY_BIN" ]]; then
  PREV_STATUS="$("$PY_BIN" -c 'import json,sys; print(json.load(open(sys.argv[1])).get("status",""))' "$STATE_FILE" 2>/dev/null || true)"
  if [[ "$PREV_STATUS" == "staging" || "$PREV_STATUS" == "failed" ]]; then
    echo "  Recovering from prior interrupted install ($PREV_STATUS)..."
    rm -rf "$STAGE_DIR"
    if [[ ! -d "$VENV_DIR" && -d "$PREV_DIR" ]]; then
      mv "$PREV_DIR" "$VENV_DIR"
    fi
  fi
fi

if [[ -z "$PY_BIN" ]]; then
  if [[ -n "$UV_BIN" ]]; then
    echo "  Provisioning Python 3.12 with uv..."
    "$UV_BIN" python install 3.12
    PY_BIN="$("$UV_BIN" python find 3.12)"
  else
    echo "error: Python 3.11+ is required (or install uv first)." >&2
    exit 1
  fi
fi

write_state() {
  local st="$1"
  local msg="${2:-}"
  "$PY_BIN" - "$STATE_FILE" "$st" "$TIER" "$OS_NAME" "$ARCH" "$msg" <<'PY'
import json, os, sys
p, st, tier, osn, arch, msg = sys.argv[1:7]
tmp = p + ".tmp"
with open(tmp, "w", encoding="utf-8") as fh:
    json.dump({"status": st, "tier": tier, "os": osn, "arch": arch, "message": msg}, fh, indent=2)
    fh.write("\n")
os.replace(tmp, p)
PY
}

cleanup_on_err() {
  local rc=$?
  if [[ $rc -ne 0 ]]; then
    rm -rf "$STAGE_DIR"
    if [[ ! -d "$VENV_DIR" && -d "$PREV_DIR" ]]; then
      mv "$PREV_DIR" "$VENV_DIR"
    fi
    write_state "failed" "exit_code=$rc" || true
  fi
  exit $rc
}
trap cleanup_on_err EXIT

rm -rf "$STAGE_DIR"
write_state "staging" "creating_isolated_venv"

EXTRAS="mcp"
if [[ "$WITH_GRAMMARS" -eq 1 ]]; then
  EXTRAS="mcp,grammars"
fi
if [[ -d "$SOURCE_SPEC" ]]; then
  INSTALL_TARGET="${SOURCE_SPEC}[${EXTRAS}]"
elif [[ "$SOURCE_SPEC" == *.whl ]]; then
  INSTALL_TARGET="${SOURCE_SPEC}[${EXTRAS}]"
else
  echo "error: --from must be a local directory or .whl file: $SOURCE_SPEC" >&2
  exit 2
fi

if [[ -n "$UV_BIN" ]]; then
  "$UV_BIN" venv "$STAGE_DIR" --python "$PY_BIN"
  "$UV_BIN" pip install --python "$STAGE_DIR/bin/python" --no-sources "$INSTALL_TARGET" || \
    "$UV_BIN" pip install --python "$STAGE_DIR/bin/python" "$INSTALL_TARGET"
else
  "$PY_BIN" -m venv "$STAGE_DIR"
  "$STAGE_DIR/bin/python" -m pip install --no-input "$INSTALL_TARGET"
fi

if [[ ! -x "$STAGE_DIR/bin/python" ]]; then
  echo "error: staged install did not produce $STAGE_DIR/bin/python" >&2
  exit 1
fi
"$STAGE_DIR/bin/python" -c 'import ontograph' >/dev/null

rm -rf "$PREV_DIR"
if [[ -d "$VENV_DIR" ]]; then
  mv "$VENV_DIR" "$PREV_DIR"
fi
mv "$STAGE_DIR" "$VENV_DIR"
rm -rf "$PREV_DIR"

TMP_WRAP="$WRAPPER.tmp.$$"
cat > "$TMP_WRAP" <<EOF
#!/usr/bin/env bash
set -euo pipefail
exec "$VENV_DIR/bin/python" -m ontograph "\$@"
EOF
chmod 0755 "$TMP_WRAP"
mv "$TMP_WRAP" "$WRAPPER"

if [[ "$TIER" != "light" ]]; then
  REQ_ARGS=()
  if [[ "$TIER" == "ml-cpu" ]]; then
    if [[ -d "$SOURCE_SPEC" && -f "$SOURCE_SPEC/requirements-ml-cpu.txt" ]]; then
      REQ_ARGS=(--requirements "$SOURCE_SPEC/requirements-ml-cpu.txt")
    elif [[ -f "$REPO_ROOT/requirements-ml-cpu.txt" ]]; then
      REQ_ARGS=(--requirements "$REPO_ROOT/requirements-ml-cpu.txt")
    fi
  fi
  "$WRAPPER" runtime install-ml --tier "$TIER" --install-root "$INSTALL_ROOT" --from "$INSTALL_TARGET" "${REQ_ARGS[@]}"
  if [[ -x "$INSTALL_ROOT/ml-venv/bin/python" ]]; then
    "$INSTALL_ROOT/ml-venv/bin/python" -c 'import ontograph' >/dev/null
    TMP_WRAP="$WRAPPER.tmp.$$"
    cat > "$TMP_WRAP" <<EOF
#!/usr/bin/env bash
set -euo pipefail
exec "$INSTALL_ROOT/ml-venv/bin/python" -m ontograph "\$@"
EOF
    chmod 0755 "$TMP_WRAP"
    mv "$TMP_WRAP" "$WRAPPER"
  fi
fi

if [[ -d "$SOURCE_SPEC" && -d "$SOURCE_SPEC/artifacts/models/compact_typed_s42_full_v1" ]]; then
  MODEL_DST="$INSTALL_ROOT/models/compact_typed_s42_full_v1"
  mkdir -p "$MODEL_DST"
  cp -f "$SOURCE_SPEC/artifacts/models/compact_typed_s42_full_v1/"* "$MODEL_DST/"
  echo "  ✓ Provisioned local Pure-NumPy Compact GNN weights into $MODEL_DST"
fi

write_state "complete" "ok"
trap - EXIT

echo "  ✓ Installed OntoGraph into $VENV_DIR"
echo "  ✓ Executable ready at $WRAPPER"

if [[ "$SKIP_DOCTOR" -eq 0 ]]; then
  "$WRAPPER" doctor --mcp
fi

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "  Note: add '$BIN_DIR' to your PATH (e.g. export PATH=\"$BIN_DIR:\$PATH\")." ;;
esac

if [[ "$NO_SETUP_HINT" -eq 0 ]]; then
  echo "  Next: run '$WRAPPER setup --client <ide> --workspace /path/to/project' (or add --dynamic)."
fi
