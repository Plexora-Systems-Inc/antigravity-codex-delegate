<#
.SYNOPSIS
    Install or uninstall the antigravity-codex-delegate Antigravity plugin on Windows.

.PARAMETER Workspace
    Optional workspace directory. When provided, installs into
    <Workspace>\.agents\plugins\antigravity-codex-delegate instead of the global
    $HOME\.gemini\config\plugins\antigravity-codex-delegate directory.

.PARAMETER Uninstall
    Remove the installed plugin from the target location.

.PARAMETER DryRun
    Print planned operations without modifying disk.
#>
[CmdletBinding()]
param(
    [string]$Workspace = "",
    [switch]$Uninstall,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$PluginName = "antigravity-codex-delegate"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$SrcPlugin = Join-Path $RepoRoot "plugin"
$RunnerRel = Join-Path "skills" (Join-Path "antigravity-codex-delegate" (Join-Path "scripts" "codex_runner.py"))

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

function Report-CodexCliStatus {
    param([bool]$RunBinary = $true)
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
            $ver = ""
            if ($RunBinary) {
                try {
                    $ver = (& $codexCmd.Source --version 2>$null | Select-Object -First 1)
                } catch {
                    $ver = ""
                }
            }
            if ($ver) {
                Write-Output "Codex CLI: found at $($codexCmd.Source) ($ver)"
            } else {
                Write-Output "Codex CLI: found at $($codexCmd.Source)"
            }
        } else {
            Write-Output "Codex CLI: NOT FOUND in PATH."
            Write-Output "  Install with: npm install -g @openai/codex"
        }
    } finally {
        $env:PATH = $origPath
    }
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

$ManifestPath = Join-Path $SrcPlugin "plugin.json"
$SrcRunner = Join-Path $SrcPlugin $RunnerRel

if (-not (Test-Path -LiteralPath $ManifestPath)) {
    throw "Missing plugin manifest at $ManifestPath"
}
if (-not (Test-Path -LiteralPath $SrcRunner)) {
    throw "Missing runner script at $SrcRunner"
}

$Python = Resolve-PythonCommand
if (-not $Python) {
    throw "Python 3 (python or py -3) is required to verify and run $PluginName."
}

if ($DryRun) {
    Write-Output "[dry-run] Source plugin: $SrcPlugin"
    Write-Output "[dry-run] Target directory: $TargetDir"
    Write-Output "[dry-run] Would verify no reparse points, acquire lock, stage plugin\, compile-check $RunnerRel, and swap into place."
    $pyArgs = @($Python.Prefix + @("-c", "import pathlib, sys; compile(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'), sys.argv[1], 'exec')", $SrcRunner))
    & $Python.Exe @pyArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Python syntax check failed for $SrcRunner"
    }
    Write-Output "[dry-run] Syntax check passed for $SrcRunner"
    Report-CodexCliStatus -RunBinary $false
    Write-Output "[dry-run] Verification command: $($Python.Display) `"$InstalledRunner`" doctor --json"
    exit 0
}

Assert-NoReparseChain -BaseRoot $ManagedRoot -Parts $ManagedParts
if (-not (Test-Path -LiteralPath $TargetParent)) {
    New-Item -ItemType Directory -Path $TargetParent -Force | Out-Null
}

$UniqueId = [guid]::NewGuid().ToString("N").Substring(0, 8)
$LockDir = Join-Path $TargetParent ".lock.$PluginName"
$StagingDir = Join-Path $TargetParent ".staging.$PluginName.$UniqueId"
$BackupDir = Join-Path $TargetParent ".backup.$PluginName.$UniqueId"
$MovedOld = $false

if (Test-Path -LiteralPath $LockDir) {
    throw "Another install/uninstall operation is in progress ($LockDir)."
}

try {
    [IO.Directory]::CreateDirectory($LockDir) | Out-Null
    New-Item -ItemType Directory -Path $StagingDir -Force | Out-Null
    Get-ChildItem -LiteralPath $SrcPlugin -Force | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $StagingDir -Recurse -Force
    }

    Get-ChildItem -LiteralPath $StagingDir -Directory -Recurse -Filter "__pycache__" -ErrorAction SilentlyContinue |
        Remove-Item -LiteralPath { $_.FullName } -Recurse -Force -ErrorAction SilentlyContinue
    Get-ChildItem -LiteralPath $StagingDir -File -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -in @(".pyc", ".pyo", ".pyd") -or $_.Name -in @(".DS_Store", "Thumbs.db") } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue }

    $StagedRunner = Join-Path $StagingDir $RunnerRel
    $pyArgs = @($Python.Prefix + @("-c", "import pathlib, sys; compile(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'), sys.argv[1], 'exec')", $StagedRunner))
    & $Python.Exe @pyArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Python syntax check failed for $StagedRunner"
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
    if (Test-Path -LiteralPath $LockDir) {
        Remove-Item -LiteralPath $LockDir -Force -ErrorAction SilentlyContinue
    }
}

Write-Output "Installed $PluginName to: $TargetDir"
Report-CodexCliStatus -RunBinary $true
Write-Output "Verify installation with:"
Write-Output "  $($Python.Display) `"$InstalledRunner`" doctor --json"
