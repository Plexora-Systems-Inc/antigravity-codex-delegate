#!/usr/bin/env bash
set -euo pipefail

PLUGIN_NAME="antigravity-codex-delegate"
SCRIPT_DIR="$(CDPATH="" cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(CDPATH="" cd -- "$SCRIPT_DIR/.." && pwd)"
SRC_PLUGIN="$REPO_ROOT/plugin"
RUNNER_REL="skills/antigravity-codex-delegate/scripts/codex_runner.py"

DRY_RUN=false
UNINSTALL=false
WORKSPACE_DIR=""

usage() {
  cat <<EOF
Usage: $(basename "$0") [OPTIONS]

Install or uninstall the $PLUGIN_NAME Antigravity plugin on macOS / Linux.

Options:
  --workspace <DIR>  Install into <DIR>/.agents/plugins/$PLUGIN_NAME
                     (default: \$HOME/.gemini/config/plugins/$PLUGIN_NAME)
  --uninstall        Remove the installed plugin from the target location
  --dry-run          Print planned operations without modifying disk
  -h, --help         Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=true
      shift
      ;;
    --uninstall)
      UNINSTALL=true
      shift
      ;;
    --workspace)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "Error: --workspace requires a directory path." >&2
        exit 1
      fi
      WORKSPACE_DIR="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: Unknown option '$1'" >&2
      usage >&2
      exit 1
      ;;
  esac
done

reject_symlink_chain() {
  local base_root="$1"
  shift
  local current="$base_root"
  local part
  if [[ -L "$current" ]]; then
    echo "Error: Managed base root cannot be a symlink: $current" >&2
    exit 1
  fi
  for part in "$@"; do
    current="$current/$part"
    if [[ -L "$current" ]]; then
      echo "Error: Refusing symlinked path component in managed destination: $current" >&2
      exit 1
    fi
  done
}

verify_plugin_identity() {
  local dir="$1"
  python3 - "$dir/plugin.json" "$PLUGIN_NAME" <<'PY'
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        data = json.load(fh)
except Exception:
    sys.exit(1)
sys.exit(0 if isinstance(data, dict) and data.get("name") == sys.argv[2] else 1)
PY
}

if [[ -n "$WORKSPACE_DIR" ]]; then
  if [[ "$DRY_RUN" == true && ! -d "$WORKSPACE_DIR" ]]; then
    ABS_WORKSPACE="$WORKSPACE_DIR"
  else
    if [[ -L "$WORKSPACE_DIR" ]]; then
      echo "Error: Workspace root cannot be a symlink: $WORKSPACE_DIR" >&2
      exit 1
    fi
    ABS_WORKSPACE="$(CDPATH="" cd -- "$WORKSPACE_DIR" && pwd)"
  fi
  MANAGED_ROOT="$ABS_WORKSPACE"
  MANAGED_PARTS=(".agents" "plugins" "$PLUGIN_NAME")
  TARGET_DIR="$ABS_WORKSPACE/.agents/plugins/$PLUGIN_NAME"
else
  ABS_HOME="$(CDPATH="" cd -- "$HOME" && pwd)"
  MANAGED_ROOT="$ABS_HOME"
  MANAGED_PARTS=(".gemini" "config" "plugins" "$PLUGIN_NAME")
  TARGET_DIR="$ABS_HOME/.gemini/config/plugins/$PLUGIN_NAME"
fi

TARGET_PARENT="$(dirname "$TARGET_DIR")"
INSTALLED_RUNNER="$TARGET_DIR/$RUNNER_REL"

find_codex_cli() {
  local extra_paths=("$HOME/.local/bin" "/opt/homebrew/bin" "/usr/local/bin" "$HOME/.npm-global/bin")
  local search_path="$PATH"
  local p
  for p in "${extra_paths[@]}"; do
    if [[ -d "$p" && ":$search_path:" != *":$p:"* ]]; then
      search_path="$search_path:$p"
    fi
  done
  PATH="$search_path" command -v codex 2>/dev/null || true
}

report_codex_cli() {
  local run_binary="${1:-true}"
  local codex_bin
  codex_bin="$(find_codex_cli)"
  if [[ -n "$codex_bin" ]]; then
    if [[ "$run_binary" == true ]]; then
      local codex_ver=""
      codex_ver="$("$codex_bin" --version 2>/dev/null | head -n 1 || true)"
      echo "Codex CLI: found at $codex_bin${codex_ver:+ ($codex_ver)}"
    else
      echo "Codex CLI: found at $codex_bin"
    fi
  else
    echo "Codex CLI: NOT FOUND in PATH (checked ~/.local/bin, /opt/homebrew/bin, /usr/local/bin, ~/.npm-global/bin)"
    echo "  Install with: npm install -g @openai/codex"
  fi
}

if [[ "$UNINSTALL" == true ]]; then
  if [[ "$DRY_RUN" == true ]]; then
    if [[ -e "$TARGET_DIR" || -L "$TARGET_DIR" ]]; then
      echo "[dry-run] Would validate identity and remove plugin directory: $TARGET_DIR"
    else
      echo "[dry-run] Plugin directory does not exist (nothing to remove): $TARGET_DIR"
    fi
    exit 0
  fi

  reject_symlink_chain "$MANAGED_ROOT" "${MANAGED_PARTS[@]}"
  if [[ ! -e "$TARGET_DIR" ]]; then
    echo "Plugin not installed at: $TARGET_DIR (nothing to remove)"
    exit 0
  fi
  if [[ ! -d "$TARGET_DIR" ]] || ! verify_plugin_identity "$TARGET_DIR"; then
    echo "Error: Refusing to remove $TARGET_DIR because it is not a valid $PLUGIN_NAME plugin directory." >&2
    exit 1
  fi
  LOCK_DIR="$TARGET_PARENT/.lock.${PLUGIN_NAME}"
  if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    echo "Error: Another install/uninstall operation is in progress ($LOCK_DIR)." >&2
    exit 1
  fi
  trap 'rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT
  rm -rf "$TARGET_DIR"
  echo "Uninstalled $PLUGIN_NAME from: $TARGET_DIR"
  exit 0
fi

if [[ ! -f "$SRC_PLUGIN/plugin.json" ]]; then
  echo "Error: Missing plugin manifest at $SRC_PLUGIN/plugin.json" >&2
  exit 1
fi
if [[ ! -f "$SRC_PLUGIN/$RUNNER_REL" ]]; then
  echo "Error: Missing runner script at $SRC_PLUGIN/$RUNNER_REL" >&2
  exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required to verify and run $PLUGIN_NAME." >&2
  exit 1
fi

if [[ "$DRY_RUN" == true ]]; then
  echo "[dry-run] Source plugin: $SRC_PLUGIN"
  echo "[dry-run] Target directory: $TARGET_DIR"
  echo "[dry-run] Would check for symlinked ancestors, acquire target lock, stage plugin/, set chmod +x, and swap into place."
  python3 -c 'import pathlib, sys; compile(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"), sys.argv[1], "exec")' "$SRC_PLUGIN/$RUNNER_REL"
  echo "[dry-run] Syntax check passed for $SRC_PLUGIN/$RUNNER_REL"
  report_codex_cli false
  echo "[dry-run] Verification command: python3 \"$INSTALLED_RUNNER\" doctor --json"
  exit 0
fi

reject_symlink_chain "$MANAGED_ROOT" "${MANAGED_PARTS[@]}"
mkdir -p "$TARGET_PARENT"
LOCK_DIR="$TARGET_PARENT/.lock.${PLUGIN_NAME}"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "Error: Another install/uninstall operation is in progress ($LOCK_DIR)." >&2
  exit 1
fi

STAGING_DIR="$(mktemp -d "$TARGET_PARENT/.staging.${PLUGIN_NAME}.XXXXXX")"
BACKUP_DIR=""

cleanup() {
  if [[ -n "$STAGING_DIR" && -d "$STAGING_DIR" ]]; then
    rm -rf "$STAGING_DIR"
  fi
  if [[ -n "$BACKUP_DIR" && -d "$BACKUP_DIR" && -d "$TARGET_DIR" ]]; then
    rm -rf "$BACKUP_DIR"
  fi
  rmdir "$LOCK_DIR" 2>/dev/null || true
}
trap cleanup EXIT

cp -R "$SRC_PLUGIN/." "$STAGING_DIR/"
find "$STAGING_DIR" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "$STAGING_DIR" -name "*.py[cod]" -type f -delete 2>/dev/null || true
find "$STAGING_DIR" -name ".DS_Store" -type f -delete 2>/dev/null || true

STAGED_RUNNER="$STAGING_DIR/$RUNNER_REL"
chmod +x "$STAGED_RUNNER"
python3 -c 'import pathlib, sys; compile(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"), sys.argv[1], "exec")' "$STAGED_RUNNER"

if [[ -e "$TARGET_DIR" ]]; then
  if [[ -L "$TARGET_DIR" || ! -d "$TARGET_DIR" ]]; then
    echo "Error: Refusing to replace non-directory target $TARGET_DIR" >&2
    exit 1
  fi
  BACKUP_DIR="$TARGET_PARENT/.backup.${PLUGIN_NAME}.$$"
  rm -rf "$BACKUP_DIR"
  mv "$TARGET_DIR" "$BACKUP_DIR"
fi

if [[ -e "$TARGET_DIR" ]]; then
  echo "Error: Target directory unexpectedly reappeared at $TARGET_DIR" >&2
  exit 1
fi

if mv "$STAGING_DIR" "$TARGET_DIR" && [[ -f "$INSTALLED_RUNNER" ]]; then
  STAGING_DIR=""
  if [[ -n "$BACKUP_DIR" && -d "$BACKUP_DIR" ]]; then
    rm -rf "$BACKUP_DIR"
    BACKUP_DIR=""
  fi
else
  if [[ -n "$BACKUP_DIR" && -d "$BACKUP_DIR" && ! -e "$TARGET_DIR" ]]; then
    mv "$BACKUP_DIR" "$TARGET_DIR" || true
  fi
  echo "Error: Failed to install plugin atomically into $TARGET_DIR" >&2
  exit 1
fi

echo "Installed $PLUGIN_NAME to: $TARGET_DIR"
report_codex_cli true
echo "Verify installation with:"
echo "  python3 \"$INSTALLED_RUNNER\" doctor --json"
