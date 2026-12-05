<#
.SYNOPSIS
    Install or uninstall the antigravity-codex-delegate Antigravity plugin on Windows.

.DESCRIPTION
    Supports both local checkout installation and remote one-line installation via:
      irm https://raw.githubusercontent.com/Plexora-Systems-Inc/antigravity-codex-delegate/main/scripts/install.ps1 | iex

.PARAMETER Workspace
    Optional workspace directory. When provided, installs into
    <Workspace>\.agents\plugins\antigravity-codex-delegate instead of the global
    $HOME\.gemini\config\plugins\antigravity-codex-delegate directory.

.PARAMETER Repo
    GitHub repository (<owner/repo>) for remote bootstrap downloads.

.PARAMETER Version
    Optional release tag (e.g. v0.1.0). Defaults to latest GitHub Release, falling
    back to the main branch archive if no release exists yet.

.PARAMETER NoCheck
    Skip the automatic 0-token post-install diagnostic report.

.PARAMETER Uninstall
    Remove the installed plugin from the target location.

.PARAMETER DryRun
    Print planned operations without downloading or modifying disk.
#>
[CmdletBinding()]
param(
    [string]$Workspace = "",
    [string]$Repo = "",
    [string]$Version = "",
    [switch]$NoCheck,
    [switch]$Uninstall,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$PluginName = "antigravity-codex-delegate"
$DefaultRepo = if ($env:ACD_REPO) { $env:ACD_REPO } else { "Plexora-Systems-Inc/antigravity-codex-delegate" }
if (-not $Repo) {
    $Repo = $DefaultRepo
}

if ($Repo -notmatch '^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$') {
    throw "Invalid -Repo format '$Repo' (expected <owner/repo>)."
}
if ($Version -and ($Version -notmatch '^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)([.-][0-9A-Za-z.-]+)?$')) {
    throw "Invalid -Version tag '$Version' (expected e.g. v0.1.0)."
}

$RunnerRel = Join-Path "skills" (Join-Path "antigravity-codex-delegate" (Join-Path "scripts" "codex_runner.py"))

$LocalPlugin = ""
if ($PSScriptRoot) {
    $RepoRoot = Split-Path -Parent $PSScriptRoot
    $CandidatePlugin = Join-Path $RepoRoot "plugin"
    if (Test-Path -LiteralPath (Join-Path $CandidatePlugin "plugin.json")) {
        $LocalPlugin = $CandidatePlugin
    }
}

function Assert-NoReparseChain {
    param(
        [string]$BaseRoot,
        [string[]]$Parts
    )
    if (Test-Path -LiteralPath $BaseRoot) {
        $rootItem = Get-Item -LiteralPath $BaseRoot -Force
        if (($rootItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Managed base root cannot be a symlink or reparse point: $BaseRoot"
        }
    }
    $current = $BaseRoot
    foreach ($part in $Parts) {
        $current = Join-Path $current $part
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "Refusing symlink/junction in managed destination path: $current"
            }
        }
    }
}

function Test-PluginIdentity {
    param([string]$Dir)
    $manifest = Join-Path $Dir "plugin.json"
    if (-not (Test-Path -LiteralPath $manifest)) {
        return $false
    }
    try {
        $obj = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
        return ($null -ne $obj -and $obj.name -eq $PluginName)
    } catch {
        return $false
    }
}

if ($Workspace) {
    if (Test-Path -LiteralPath $Workspace) {
        $wsItem = Get-Item -LiteralPath $Workspace -Force
        if (($wsItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Workspace root cannot be a symlink or reparse point: $Workspace"
        }
        $ResolvedWorkspace = (Resolve-Path -LiteralPath $Workspace).Path
    } elseif ($DryRun) {
        $ResolvedWorkspace = $Workspace
    } else {
        throw "Workspace directory does not exist: $Workspace"
    }
    $ManagedRoot = $ResolvedWorkspace
    $ManagedParts = @(".agents", "plugins", $PluginName)
    $TargetDir = Join-Path $ResolvedWorkspace (Join-Path ".agents" (Join-Path "plugins" $PluginName))
} else {
    $ManagedRoot = $HOME
    $ManagedParts = @(".gemini", "config", "plugins", $PluginName)
    $TargetDir = Join-Path $HOME (Join-Path ".gemini" (Join-Path "config" (Join-Path "plugins" $PluginName)))
}

$TargetParent = Split-Path -Parent $TargetDir
$InstalledRunner = Join-Path $TargetDir $RunnerRel

function Resolve-PythonCommand {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) {
        return @{ Exe = $pyCmd.Source; Prefix = @(); Display = "python" }
    }
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        return @{ Exe = $pyLauncher.Source; Prefix = @("-3"); Display = "py -3" }
    }
    $py3Cmd = Get-Command python3 -ErrorAction SilentlyContinue
    if ($py3Cmd) {
        return @{ Exe = $py3Cmd.Source; Prefix = @(); Display = "python3" }
    }
    return $null
}

function Report-CodexCliDryRun {
    $extraDirs = @(
        (Join-Path $HOME ".local\bin"),
        (Join-Path $env:APPDATA "npm")
    )
    $origPath = $env:PATH
    try {
        foreach ($d in $extraDirs) {
            if ($d -and (Test-Path -LiteralPath $d) -and ($env:PATH -notlike "*$d*")) {
                $env:PATH = "$env:PATH;$d"
            }
        }
        $codexCmd = Get-Command codex -ErrorAction SilentlyContinue
        if ($codexCmd) {
            Write-Output "Codex CLI: found at $($codexCmd.Source)"
        } else {
            Write-Output "Codex CLI: NOT FOUND in PATH (install later with: npm install -g @openai/codex)"
        }
    } finally {
        $env:PATH = $origPath
    }
}

function Invoke-SafeExtractZip {
    param(
        [hashtable]$PythonCmd,
        [string]$ZipPath,
        [string]$OutDir,
        [bool]$WantSubPlugin
    )
    $pyScript = @'
import pathlib
import stat
import sys
import zipfile

zip_path = pathlib.Path(sys.argv[1])
out_dir = pathlib.Path(sys.argv[2]).resolve()
want_sub = sys.argv[3] == "true"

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
if want_sub:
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
'@
    $flag = if ($WantSubPlugin) { "true" } else { "false" }
    $pyArgs = @($PythonCmd.Prefix + @("-c", $pyScript, $ZipPath, $OutDir, $flag))
    $extracted = & $PythonCmd.Exe @pyArgs
    if ($LASTEXITCODE -ne 0 -or -not $extracted) {
        throw "Failed to safely extract archive $ZipPath"
    }
    return ($extracted | Select-Object -Last 1).Trim()
}

function Assert-Sha256Match {
    param(
        [string]$ChecksumsPath,
        [string]$ZipPath
    )
    $targetName = Split-Path -Leaf $ZipPath
    $expected = $null
    foreach ($line in Get-Content -LiteralPath $ChecksumsPath -Encoding UTF8) {
        $trimmed = $line.Trim()
        if (-not $trimmed) { continue }
        $parts = $trimmed -split '\s+'
        if ($parts.Count -ge 2) {
            $entryName = Split-Path -Leaf ($parts[-1].TrimStart('*'))
            if ($entryName -eq $targetName) {
                $expected = $parts[0].ToLowerInvariant()
                break
            }
        }
    }
    if (-not $expected -or $expected.Length -ne 64) {
        throw "Missing valid SHA-256 entry for $targetName in $ChecksumsPath"
    }
    $actual = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) {
        throw "SHA-256 mismatch for ${targetName}: expected $expected, got $actual"
    }
}

function Show-PostInstallCard {
    param(
        [hashtable]$PythonCmd,
        [string]$TargetDir,
        [string]$RunnerPath,
        [string]$InstallSource
    )
    $pyScript = @'
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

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
extra_dirs = [str(Path.home() / ".local" / "bin")]
appdata = os.environ.get("APPDATA")
if appdata:
    extra_dirs.append(str(Path(appdata) / "npm"))
path_parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
for extra in extra_dirs:
    if Path(extra).is_dir() and extra not in path_parts:
        path_parts.append(extra)
env["PATH"] = os.pathsep.join(path_parts)

def run_json_cmd(cmd):
    try:
        proc = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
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
print("+--------------------------------------------------------------------------")
print(f"| {plugin_name} v{version} - Post-Install Verification (0 API tokens)")
print("+--------------------------------------------------------------------------")
print(f"| Install path : {target_dir}")
print(f"| Source       : {install_source}")
print(f"| Manifest     : [OK] {manifest.get('displayName', plugin_name)} ({skills_count} skill, {agents_count} agents, {rules_count} rule)")
print(f"| Python       : [OK] {platform.python_version()} (stdlib runner ready)")
if git_ver:
    print(f"| Git          : [OK] {git_ver}")
else:
    print("| Git          : [WARN] not found (--worktree isolation requires Git)")

if codex_bin:
    extra = f" ({codex_ver})" if codex_ver else ""
    print(f"| Codex CLI    : [OK] {codex_bin}{extra}")
else:
    print("| Codex CLI    : [WARN] not found in PATH -> install with: npm install -g @openai/codex")

for w in warnings:
    print(f"| Warning      : [WARN] {w}")

if presets:
    print("| Presets      : " + " | ".join(
        f"{k}={presets[k].get('model')}/{presets[k].get('default_effort')}"
        for k in ("fast", "standard", "deep") if isinstance(presets.get(k), dict)
    ))
elif mod_rc != 0 and mod_err:
    print(f"| Presets      : [INFO] Unavailable ({mod_err})")
else:
    print("| Presets      : [INFO] Will resolve from ~/.codex/models_cache.json on first Codex login")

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
        print(f"| 3-Pool Quota : Gemini {qplan.get('gemini_zone', 'unknown').upper()} (5h={g5}, wk={gw}) | Built-in 3P (5h={t5}, wk={tw})")
        print(f"| 3P Routing   : Claude>=medium -> fast={res3p.get('claude_fast')} | std={res3p.get('claude_standard')} | failover={res3p.get('coordinator_failover')}")
    else:
        print("| 3-Pool Quota : [INFO] agy CLI not in PATH (Codex + Gemini subagents ready)")

print("| Token cost   : 0 tokens (local offline verification)")
print("+--------------------------------------------------------------------------")
print("| Next steps:")
print("|   1. Verify Antigravity registration : agy plugin list")
demo_path = runner_path.parent / "visual_demo.py"
print(f'|   2. Run offline visual demo (0 tok) : python "{demo_path}" --mock')
print("|   3. Open MCP App UI (0 LLM tokens)  : Antigravity App side pane '+' -> Codex Delegate")
print("|   4. Open a NEW Antigravity conversation to load the installed plugin")
print("+--------------------------------------------------------------------------")
'@
    $pyArgs = @($PythonCmd.Prefix + @("-c", $pyScript, $TargetDir, $RunnerPath, $InstallSource, $PluginName))
    & $PythonCmd.Exe @pyArgs
}

if ($Uninstall) {
    if ($DryRun) {
        if (Test-Path -LiteralPath $TargetDir) {
            Write-Output "[dry-run] Would validate identity and remove plugin directory: $TargetDir"
        } else {
            Write-Output "[dry-run] Plugin directory does not exist (nothing to remove): $TargetDir"
        }
        exit 0
    }

    Assert-NoReparseChain -BaseRoot $ManagedRoot -Parts $ManagedParts
    if (-not (Test-Path -LiteralPath $TargetDir)) {
        Write-Output "Plugin not installed at: $TargetDir (nothing to remove)"
        exit 0
    }
    if (-not (Test-PluginIdentity -Dir $TargetDir)) {
        throw "Refusing to remove $TargetDir because it is not a valid $PluginName plugin directory."
    }
    $LockDir = Join-Path $TargetParent ".lock.$PluginName"
    try {
        [IO.Directory]::CreateDirectory($LockDir) | Out-Null
        Remove-Item -LiteralPath $TargetDir -Recurse -Force
        Write-Output "Uninstalled $PluginName from: $TargetDir"
    } finally {
        if (Test-Path -LiteralPath $LockDir) {
            Remove-Item -LiteralPath $LockDir -Force -ErrorAction SilentlyContinue
        }
    }
    exit 0
}

$Python = Resolve-PythonCommand
if (-not $Python) {
    throw "Python 3 (python or py -3) is required to verify and run $PluginName."
}

$UseRemote = [bool]($Version -or -not $LocalPlugin)

if ($DryRun) {
    if ($UseRemote) {
        $remoteDesc = if ($Version) {
            "https://github.com/$Repo/releases/download/$Version/${PluginName}-${Version}.zip (SHA-256 verified)"
        } else {
            "https://github.com/$Repo/releases/latest (fallback: https://github.com/$Repo/archive/refs/heads/main.zip)"
        }
        Write-Output "[dry-run] Mode: remote bootstrap (no downloads or disk modifications performed)"
        Write-Output "[dry-run] Source repository: $Repo"
        Write-Output "[dry-run] Remote source: $remoteDesc"
        Write-Output "[dry-run] Target directory: $TargetDir"
        Write-Output "[dry-run] Would verify archive integrity, stage plugin\, compile-check $RunnerRel, swap atomically, and run 0-token doctor check."
        Report-CodexCliDryRun
    } else {
        $SrcRunner = Join-Path $LocalPlugin $RunnerRel
        Write-Output "[dry-run] Mode: local checkout"
        Write-Output "[dry-run] Source plugin: $LocalPlugin"
        Write-Output "[dry-run] Target directory: $TargetDir"
        Write-Output "[dry-run] Would verify no reparse points, acquire lock, stage plugin\, compile-check $RunnerRel, and swap into place."
        $pyArgs = @($Python.Prefix + @("-c", "import pathlib, sys; compile(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'), sys.argv[1], 'exec')", $SrcRunner))
        & $Python.Exe @pyArgs
        if ($LASTEXITCODE -ne 0) {
            throw "Python syntax check failed for $SrcRunner"
        }
        Write-Output "[dry-run] Syntax check passed for $SrcRunner"
        Report-CodexCliDryRun
        Write-Output "[dry-run] Post-install check: 0-token doctor & preset resolution summary"
    }
    exit 0
}

$DownloadDir = ""
$SrcPlugin = $LocalPlugin
$InstallSource = "Local checkout ($LocalPlugin)"

$UniqueId = [guid]::NewGuid().ToString("N").Substring(0, 8)
$LockDir = Join-Path $TargetParent ".lock.$PluginName"
$StagingDir = Join-Path $TargetParent ".staging.$PluginName.$UniqueId"
$BackupDir = Join-Path $TargetParent ".backup.$PluginName.$UniqueId"
$MovedOld = $false

try {
    if ($UseRemote) {
        $DownloadDir = Join-Path ([IO.Path]::GetTempPath()) ("acd-dl-" + $UniqueId)
        $ExtractDir = Join-Path $DownloadDir "extracted"
        New-Item -ItemType Directory -Path $ExtractDir -Force | Out-Null

        $ReleaseTag = $Version
        if (-not $ReleaseTag) {
            try {
                $latest = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases/latest" -Headers @{ Accept = "application/vnd.github+json" } -TimeoutSec 20
                if ($latest -and $latest.tag_name) {
                    $ReleaseTag = [string]$latest.tag_name
                }
            } catch {
                $ReleaseTag = ""
            }
        }

        if ($ReleaseTag) {
            $ZipName = "${PluginName}-${ReleaseTag}.zip"
            $BaseUrl = "https://github.com/$Repo/releases/download/$ReleaseTag"
            $ZipPath = Join-Path $DownloadDir $ZipName
            $ChecksumsPath = Join-Path $DownloadDir "SHA256SUMS.txt"
            Write-Output "Downloading $PluginName $ReleaseTag from $Repo..."
            Invoke-WebRequest -Uri "$BaseUrl/$ZipName" -OutFile $ZipPath -TimeoutSec 60
            Invoke-WebRequest -Uri "$BaseUrl/SHA256SUMS.txt" -OutFile $ChecksumsPath -TimeoutSec 30
            Assert-Sha256Match -ChecksumsPath $ChecksumsPath -ZipPath $ZipPath
            Write-Output "SHA-256 verified: $ZipName"
            $SrcPlugin = Invoke-SafeExtractZip -PythonCmd $Python -ZipPath $ZipPath -OutDir $ExtractDir -WantSubPlugin $false
            $InstallSource = "GitHub Release $Repo@$ReleaseTag (SHA-256 verified)"
        } else {
            Write-Output "No GitHub Release published yet for $Repo; falling back to main branch archive..."
            $ArchiveZip = Join-Path $DownloadDir "main.zip"
            Invoke-WebRequest -Uri "https://github.com/$Repo/archive/refs/heads/main.zip" -OutFile $ArchiveZip -TimeoutSec 60
            $SrcPlugin = Invoke-SafeExtractZip -PythonCmd $Python -ZipPath $ArchiveZip -OutDir $ExtractDir -WantSubPlugin $true
            $InstallSource = "GitHub archive $Repo@main"
        }
    }

    $ManifestPath = Join-Path $SrcPlugin "plugin.json"
    $SrcRunner = Join-Path $SrcPlugin $RunnerRel
    if (-not (Test-Path -LiteralPath $ManifestPath)) {
        throw "Missing plugin manifest at $ManifestPath"
    }
    if (-not (Test-Path -LiteralPath $SrcRunner)) {
        throw "Missing runner script at $SrcRunner"
    }

    Assert-NoReparseChain -BaseRoot $ManagedRoot -Parts $ManagedParts
    if (-not (Test-Path -LiteralPath $TargetParent)) {
        New-Item -ItemType Directory -Path $TargetParent -Force | Out-Null
    }

    if (Test-Path -LiteralPath $LockDir) {
        throw "Another install/uninstall operation is in progress ($LockDir)."
    }

    [IO.Directory]::CreateDirectory($LockDir) | Out-Null
    New-Item -ItemType Directory -Path $StagingDir -Force | Out-Null
    Get-ChildItem -LiteralPath $SrcPlugin -Force | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $StagingDir -Recurse -Force
    }

    Get-ChildItem -LiteralPath $StagingDir -Directory -Recurse -Filter "__pycache__" -ErrorAction SilentlyContinue |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
    Get-ChildItem -LiteralPath $StagingDir -File -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -in @(".pyc", ".pyo", ".pyd") -or $_.Name -in @(".DS_Store", "Thumbs.db") } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue }

    $StagedRunner = Join-Path $StagingDir $RunnerRel
    $pyArgs = @($Python.Prefix + @("-c", "import pathlib, sys; compile(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'), sys.argv[1], 'exec')", $StagedRunner))
    & $Python.Exe @pyArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Python syntax check failed for $StagedRunner"
    }

    $StagedMcpConfig = Join-Path $StagingDir "mcp_config.json"
    if (Test-Path -LiteralPath $StagedMcpConfig) {
        $patchMcpScript = @'
import json, pathlib, sys
cfg_path = pathlib.Path(sys.argv[1])
py_exe = sys.argv[2]
prefix = json.loads(sys.argv[3])
data = json.loads(cfg_path.read_text(encoding="utf-8"))
srv = data.get("mcpServers", {}).get("delegate_dashboard")
if isinstance(srv, dict):
    srv["command"] = py_exe
    srv["args"] = prefix + [a for a in srv.get("args", []) if a not in prefix]
    cfg_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
'@
        $prefixJson = ConvertTo-Json -Compress @($Python.Prefix)
        $patchArgs = @($Python.Prefix + @("-c", $patchMcpScript, $StagedMcpConfig, $Python.Exe, $prefixJson))
        & $Python.Exe @patchArgs
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to configure Windows Python command in $StagedMcpConfig"
        }
    }

    if (Test-Path -LiteralPath $TargetDir) {
        Move-Item -LiteralPath $TargetDir -Destination $BackupDir
        $MovedOld = $true
    }
    if (Test-Path -LiteralPath $TargetDir) {
        throw "Target directory unexpectedly reappeared at $TargetDir"
    }

    Move-Item -LiteralPath $StagingDir -Destination $TargetDir
    if (-not (Test-Path -LiteralPath $InstalledRunner)) {
        throw "Installed runner verification failed at $InstalledRunner"
    }

    if ($MovedOld -and (Test-Path -LiteralPath $BackupDir)) {
        Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
    }
} catch {
    if ($MovedOld -and (Test-Path -LiteralPath $BackupDir) -and (-not (Test-Path -LiteralPath $TargetDir))) {
        Move-Item -LiteralPath $BackupDir -Destination $TargetDir -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $StagingDir) {
        Remove-Item -LiteralPath $StagingDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    throw
} finally {
    if ($DownloadDir -and (Test-Path -LiteralPath $DownloadDir)) {
        Remove-Item -LiteralPath $DownloadDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $LockDir) {
        Remove-Item -LiteralPath $LockDir -Force -ErrorAction SilentlyContinue
    }
}

Write-Output "Installed $PluginName to: $TargetDir"
if ($NoCheck) {
    Write-Output "Verify installation with:"
    Write-Output "  $($Python.Display) `"$InstalledRunner`" doctor --json"
} else {
    Show-PostInstallCard -PythonCmd $Python -TargetDir $TargetDir -RunnerPath $InstalledRunner -InstallSource $InstallSource
}
