#!/usr/bin/env bash
set -euo pipefail

PLUGIN_NAME="antigravity-codex-delegate"
DEFAULT_REPO="${ACD_REPO:-Plexora-Systems-Inc/antigravity-codex-delegate}"
RUNNER_REL="skills/antigravity-codex-delegate/scripts/codex_runner.py"

SCRIPT_SOURCE="${BASH_SOURCE[0]:-}"
LOCAL_PLUGIN=""
if [[ -n "$SCRIPT_SOURCE" && -f "$SCRIPT_SOURCE" ]]; then
  SCRIPT_DIR="$(CDPATH="" cd -- "$(dirname -- "$SCRIPT_SOURCE")" && pwd)"
  REPO_ROOT="$(CDPATH="" cd -- "$SCRIPT_DIR/.." && pwd)"
  if [[ -f "$REPO_ROOT/plugin/plugin.json" ]]; then
    LOCAL_PLUGIN="$REPO_ROOT/plugin"
  fi
fi

DRY_RUN=false
UNINSTALL=false
NO_CHECK=false
WORKSPACE_DIR=""
REPO="$DEFAULT_REPO"
VERSION=""

usage() {
  cat <<EOF
Usage: $(basename "${SCRIPT_SOURCE:-install.sh}") [OPTIONS]

Install or uninstall the $PLUGIN_NAME Antigravity plugin on macOS / Linux.
Supports both local checkout installation and remote one-line installation via curl | bash.

Options:
  --workspace <DIR>     Install into <DIR>/.agents/plugins/$PLUGIN_NAME
                        (default: \$HOME/.gemini/config/plugins/$PLUGIN_NAME)
  --repo <owner/repo>   GitHub repository for remote install
                        (default: $DEFAULT_REPO)
  --version <tag>       Release tag to download (e.g. v0.1.0; default: latest release,
                        falling back to main branch archive if no release exists yet)
  --no-check            Skip the automatic 0-token post-install diagnostic report
  --uninstall           Remove the installed plugin from the target location
  --dry-run             Print planned operations without downloading or modifying disk
  -h, --help            Show this help message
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
    --no-check)
      NO_CHECK=true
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
    --repo)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "Error: --repo requires <owner/repo>." >&2
        exit 1
      fi
      REPO="$2"
      shift 2
      ;;
    --version)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "Error: --version requires a release tag (e.g. v0.1.0)." >&2
        exit 1
      fi
      VERSION="$2"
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

if [[ ! "$REPO" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]]; then
  echo "Error: Invalid --repo format '$REPO' (expected <owner/repo>)." >&2
  exit 1
fi
if [[ -n "$VERSION" && ! "$VERSION" =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)([.-][0-9A-Za-z.-]+)?$ ]]; then
  echo "Error: Invalid --version tag '$VERSION' (expected e.g. v0.1.0)." >&2
  exit 1
fi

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
  local search_path="${PATH:-}"
  local p
  for p in "${extra_paths[@]}"; do
    if [[ -d "$p" && ":$search_path:" != *":$p:"* ]]; then
      search_path="$search_path:$p"
    fi
  done
  PATH="$search_path" command -v codex 2>/dev/null || true
}

report_codex_cli_dry_run() {
  local codex_bin
  codex_bin="$(find_codex_cli)"
  if [[ -n "$codex_bin" ]]; then
    echo "Codex CLI: found at $codex_bin"
  else
    echo "Codex CLI: NOT FOUND in PATH (install later with: npm install -g @openai/codex)"
  fi
}

print_post_install_card() {
  local target_dir="$1"
  local runner_path="$2"
  local install_source="$3"
  python3 - "$target_dir" "$runner_path" "$install_source" "$PLUGIN_NAME" <<'PY'
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

target_dir = Path(sys.argv[1])
runner_path = Path(sys.argv[2])
install_source = sys.argv[3]
plugin_name = sys.argv[4]

manifest = json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))
version = manifest.get("version", "unknown")
agents_count = len(list((target_dir / "agents").glob("*.md"))) if (target_dir / "agents").is_dir() else 0
rules_count = len(list((target_dir / "rules").glob("*.md"))) if (target_dir / "rules").is_dir() else 0
skills_count = len([p for p in (target_dir / "skills").iterdir() if p.is_dir()]) if (target_dir / "skills").is_dir() else 0

env = os.environ.copy()
extra_dirs = [str(Path.home() / ".local" / "bin"), "/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".npm-global" / "bin")]
path_parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
for extra in extra_dirs:
    if Path(extra).is_dir() and extra not in path_parts:
        path_parts.append(extra)
env["PATH"] = os.pathsep.join(path_parts)

def run_json_cmd(cmd):
    try:
        proc = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
        data = json.loads(proc.stdout) if proc.stdout.strip() else {}
        return proc.returncode, data, proc.stderr.strip()
    except Exception as exc:
        return 1, {}, str(exc)

doc_rc, doctor, doc_err = run_json_cmd([sys.executable, str(runner_path), "doctor", "--json"])
mod_rc, models, mod_err = run_json_cmd([sys.executable, str(runner_path), "list-models", "--json"])
quota_router_path = runner_path.parent / "quota_router.py"
qr_rc, qplan, qr_err = (
    run_json_cmd([sys.executable, str(quota_router_path), "status", "--json"])
    if quota_router_path.is_file() else (1, {}, "")
)

presets = models.get("presets") or doctor.get("presets") or {}
codex_bin = doctor.get("codex_bin") or ""
codex_ver = doctor.get("codex_version") or ""
git_ver = doctor.get("git_version") or ""
warnings = doctor.get("warnings") or []

print("")
print("┌──────────────────────────────────────────────────────────────────────────")
print(f"│ {plugin_name} v{version} · Post-Install Verification (0 API tokens)")
print("├──────────────────────────────────────────────────────────────────────────")
print(f"│ Install path : {target_dir}")
print(f"│ Source       : {install_source}")
print(f"│ Manifest     : [OK] {manifest.get('displayName', plugin_name)} ({skills_count} skill, {agents_count} agents, {rules_count} rule)")
print(f"│ Python       : [OK] {platform.python_version()} (stdlib runner ready)")
if git_ver:
    print(f"│ Git          : [OK] {git_ver}")
else:
    print("│ Git          : [WARN] not found (--worktree isolation requires Git)")

if codex_bin:
    extra = f" ({codex_ver})" if codex_ver else ""
    print(f"│ Codex CLI    : [OK] {codex_bin}{extra}")
else:
    print("│ Codex CLI    : [WARN] not found in PATH -> install with: npm install -g @openai/codex")

for w in warnings:
    print(f"│ Warning      : [WARN] {w}")

if presets:
    print("│ Presets      : " + " | ".join(
        f"{k}={presets[k].get('model')}/{presets[k].get('default_effort')}"
        for k in ("fast", "standard", "deep") if isinstance(presets.get(k), dict)
    ))
elif mod_rc != 0 and mod_err:
    print(f"│ Presets      : [INFO] Unavailable ({mod_err})")
else:
    print("│ Presets      : [INFO] Will resolve from ~/.codex/models_cache.json on first Codex login")

if qr_rc == 0 and isinstance(qplan, dict) and qplan.get("ok"):
    pools = qplan.get("pools", {})
    gem = pools.get("gemini", {})
    tp = pools.get("third_party", {})
    res3p = tp.get("resolved", {})
    if qplan.get("agy_available"):
        g5 = "n/a" if gem.get("five_hour") is None else f"{gem['five_hour']:.0%}"
        gw = "n/a" if gem.get("weekly") is None else f"{gem['weekly']:.0%}"
        t5 = "n/a" if tp.get("five_hour") is None else f"{tp['five_hour']:.0%}"
        tw = "n/a" if tp.get("weekly") is None else f"{tp['weekly']:.0%}"
        print(f"│ 3-Pool Quota : Gemini {qplan.get('gemini_zone', 'unknown').upper()} (5h={g5}, wk={gw}) | Built-in 3P (5h={t5}, wk={tw})")
        print(f"│ 3P Routing   : Claude>=medium -> fast={res3p.get('claude_fast')} | std={res3p.get('claude_standard')} | failover={res3p.get('coordinator_failover')}")
    else:
        print("│ 3-Pool Quota : [INFO] agy CLI not in PATH (Codex + Gemini subagents ready)")

print("│ Token cost   : 0 tokens (local offline verification)")
print("├──────────────────────────────────────────────────────────────────────────")
print("│ Next steps:")
print("│   1. Verify Antigravity registration : agy plugin list")
demo_path = runner_path.parent / "visual_demo.py"
print(f'│   2. Run offline visual demo (0 tok) : python3 "{demo_path}" --mock')
print("│   3. Open MCP App UI (0 LLM tokens)  : Antigravity App side pane '+' -> Codex Delegate")
print("│   4. Open a NEW Antigravity conversation to load the installed plugin")
print("└──────────────────────────────────────────────────────────────────────────")
PY
}

safe_extract_zip() {
  local zip_file="$1"
  local out_dir="$2"
  local want_subplugin="$3"
  python3 - "$zip_file" "$out_dir" "$want_subplugin" <<'PY'
import pathlib
import stat
import sys
import zipfile

zip_path = pathlib.Path(sys.argv[1])
out_dir = pathlib.Path(sys.argv[2]).resolve()
want_subplugin = sys.argv[3] == "true"

with zipfile.ZipFile(zip_path) as zf:
    for info in zf.infolist():
        name = info.filename
        if not name or name.startswith("/") or "\\" in name:
            raise SystemExit(f"Unsafe archive entry path: {name}")
        rel = pathlib.PurePosixPath(name)
        if ".." in rel.parts or (rel.parts and ":" in rel.parts[0]):
            raise SystemExit(f"Unsafe path traversal entry: {name}")
        mode = (info.external_attr >> 16) & 0o170000
        if stat.S_ISLNK(mode):
            raise SystemExit(f"Refusing symlink in archive: {name}")
    zf.extractall(out_dir)

candidates = []
if want_subplugin:
    for p in out_dir.iterdir():
        if p.is_dir() and (p / "plugin" / "plugin.json").is_file():
            candidates.append(p / "plugin")
else:
    if (out_dir / "plugin.json").is_file():
        candidates.append(out_dir)
    for p in out_dir.iterdir():
        if p.is_dir() and (p / "plugin.json").is_file():
            candidates.append(p)

if len(candidates) != 1:
    raise SystemExit(f"Expected exactly 1 plugin root in archive, found {len(candidates)}")
print(str(candidates[0]))
PY
}

verify_sha256() {
  local checksums_file="$1"
  local zip_file="$2"
  python3 - "$checksums_file" "$zip_file" <<'PY'
import hashlib
import pathlib
import sys

checksums_path = pathlib.Path(sys.argv[1])
zip_path = pathlib.Path(sys.argv[2])
target_name = zip_path.name

expected = None
for line in checksums_path.read_text(encoding="utf-8").splitlines():
    parts = line.strip().split()
    if len(parts) >= 2 and pathlib.Path(parts[-1].lstrip("*")).name == target_name:
        expected = parts[0].lower()
        break

if not expected or len(expected) != 64:
    raise SystemExit(f"Missing valid SHA-256 entry for {target_name} in {checksums_path}")

actual = hashlib.sha256(zip_path.read_bytes()).hexdigest().lower()
if actual != expected:
    raise SystemExit(f"SHA-256 mismatch for {target_name}: expected {expected}, got {actual}")
PY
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

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required to verify and run $PLUGIN_NAME." >&2
  exit 1
fi

USE_REMOTE=false
if [[ -n "$VERSION" || -z "$LOCAL_PLUGIN" ]]; then
  USE_REMOTE=true
fi

if [[ "$DRY_RUN" == true ]]; then
  if [[ "$USE_REMOTE" == true ]]; then
    if [[ -n "$VERSION" ]]; then
      REMOTE_DESC="https://github.com/$REPO/releases/download/$VERSION/${PLUGIN_NAME}-${VERSION}.zip (SHA-256 verified)"
    else
      REMOTE_DESC="https://github.com/$REPO/releases/latest (fallback: https://github.com/$REPO/archive/refs/heads/main.zip)"
    fi
    echo "[dry-run] Mode: remote bootstrap (no downloads or disk modifications performed)"
    echo "[dry-run] Source repository: $REPO"
    echo "[dry-run] Remote source: $REMOTE_DESC"
    echo "[dry-run] Target directory: $TARGET_DIR"
    echo "[dry-run] Would verify archive integrity, stage plugin/, set chmod +x, swap atomically, and run 0-token doctor check."
    report_codex_cli_dry_run
  else
    echo "[dry-run] Mode: local checkout"
    echo "[dry-run] Source plugin: $LOCAL_PLUGIN"
    echo "[dry-run] Target directory: $TARGET_DIR"
    echo "[dry-run] Would check for symlinked ancestors, acquire target lock, stage plugin/, set chmod +x, and swap into place."
    python3 -c 'import pathlib, sys; compile(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"), sys.argv[1], "exec")' "$LOCAL_PLUGIN/$RUNNER_REL"
    echo "[dry-run] Syntax check passed for $LOCAL_PLUGIN/$RUNNER_REL"
    report_codex_cli_dry_run
    echo "[dry-run] Post-install check: 0-token doctor & preset resolution summary"
  fi
  exit 0
fi

DOWNLOAD_DIR=""
STAGING_DIR=""
BACKUP_DIR=""
LOCK_DIR=""

cleanup() {
  if [[ -n "$DOWNLOAD_DIR" && -d "$DOWNLOAD_DIR" ]]; then
    rm -rf "$DOWNLOAD_DIR"
  fi
  if [[ -n "$STAGING_DIR" && -d "$STAGING_DIR" ]]; then
    rm -rf "$STAGING_DIR"
  fi
  if [[ -n "$BACKUP_DIR" && -d "$BACKUP_DIR" && -d "$TARGET_DIR" ]]; then
    rm -rf "$BACKUP_DIR"
  fi
  if [[ -n "$LOCK_DIR" ]]; then
    rmdir "$LOCK_DIR" 2>/dev/null || true
  fi
}
trap cleanup EXIT

SRC_PLUGIN="$LOCAL_PLUGIN"
INSTALL_SOURCE="Local checkout ($LOCAL_PLUGIN)"

if [[ "$USE_REMOTE" == true ]]; then
  if ! command -v curl >/dev/null 2>&1; then
    echo "Error: curl is required for remote installation." >&2
    exit 1
  fi
  DOWNLOAD_DIR="$(mktemp -d)"
  EXTRACT_DIR="$DOWNLOAD_DIR/extracted"
  mkdir -p "$EXTRACT_DIR"

  RELEASE_TAG="$VERSION"
  if [[ -z "$RELEASE_TAG" ]]; then
    RELEASE_JSON="$DOWNLOAD_DIR/latest.json"
    if curl -fsSL -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/$REPO/releases/latest" -o "$RELEASE_JSON" 2>/dev/null; then
      RELEASE_TAG="$(python3 - "$RELEASE_JSON" <<'PY'
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    print(data.get("tag_name") or "")
except Exception:
    print("")
PY
)"
    fi
  fi

  if [[ -n "$RELEASE_TAG" ]]; then
    ZIP_NAME="${PLUGIN_NAME}-${RELEASE_TAG}.zip"
    BASE_URL="https://github.com/$REPO/releases/download/$RELEASE_TAG"
    echo "Downloading $PLUGIN_NAME $RELEASE_TAG from $REPO..."
    curl -fsSL "$BASE_URL/$ZIP_NAME" -o "$DOWNLOAD_DIR/$ZIP_NAME"
    curl -fsSL "$BASE_URL/SHA256SUMS.txt" -o "$DOWNLOAD_DIR/SHA256SUMS.txt"
    verify_sha256 "$DOWNLOAD_DIR/SHA256SUMS.txt" "$DOWNLOAD_DIR/$ZIP_NAME"
    echo "SHA-256 verified: $ZIP_NAME"
    SRC_PLUGIN="$(safe_extract_zip "$DOWNLOAD_DIR/$ZIP_NAME" "$EXTRACT_DIR" "false")"
    INSTALL_SOURCE="GitHub Release $REPO@$RELEASE_TAG (SHA-256 verified)"
  else
    echo "No GitHub Release published yet for $REPO; falling back to main branch archive..."
    ARCHIVE_ZIP="$DOWNLOAD_DIR/main.zip"
    curl -fsSL "https://github.com/$REPO/archive/refs/heads/main.zip" -o "$ARCHIVE_ZIP"
    SRC_PLUGIN="$(safe_extract_zip "$ARCHIVE_ZIP" "$EXTRACT_DIR" "true")"
    INSTALL_SOURCE="GitHub archive $REPO@main"
  fi
fi

if [[ ! -f "$SRC_PLUGIN/plugin.json" ]]; then
  echo "Error: Missing plugin manifest at $SRC_PLUGIN/plugin.json" >&2
  exit 1
fi
if [[ ! -f "$SRC_PLUGIN/$RUNNER_REL" ]]; then
  echo "Error: Missing runner script at $SRC_PLUGIN/$RUNNER_REL" >&2
  exit 1
fi

reject_symlink_chain "$MANAGED_ROOT" "${MANAGED_PARTS[@]}"
mkdir -p "$TARGET_PARENT"
LOCK_DIR="$TARGET_PARENT/.lock.${PLUGIN_NAME}"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "Error: Another install/uninstall operation is in progress ($LOCK_DIR)." >&2
  exit 1
fi

STAGING_DIR="$(mktemp -d "$TARGET_PARENT/.staging.${PLUGIN_NAME}.XXXXXX")"

cp -R "$SRC_PLUGIN/." "$STAGING_DIR/"
find "$STAGING_DIR" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "$STAGING_DIR" -name "*.py[cod]" -type f -delete 2>/dev/null || true
find "$STAGING_DIR" -name ".DS_Store" -type f -delete 2>/dev/null || true

STAGED_RUNNER="$STAGING_DIR/$RUNNER_REL"
chmod +x "$STAGED_RUNNER"
for extra_script in \
  "skills/antigravity-codex-delegate/scripts/visual_demo.py" \
  "skills/antigravity-codex-delegate/scripts/quota_router.py" \
  "skills/antigravity-codex-delegate/scripts/telemetry.py" \
  "skills/antigravity-codex-delegate/scripts/debate_ledger.py" \
  "mcp/dashboard_server.py"; do
  if [[ -f "$STAGING_DIR/$extra_script" ]]; then
    chmod +x "$STAGING_DIR/$extra_script"
  fi
done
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
if [[ "$NO_CHECK" == true ]]; then
  echo "Verify installation with:"
  echo "  python3 \"$INSTALLED_RUNNER\" doctor --json"
else
  print_post_install_card "$TARGET_DIR" "$INSTALLED_RUNNER" "$INSTALL_SOURCE"
fi
