<#
.SYNOPSIS
  One-shot toolchain bootstrap for a fresh clone.

.DESCRIPTION
  New machine flow:
    1. git clone / pull
    2. .\bootstrap_runtime.ps1
    3. python ui_editor.py   (or continue WASM / simulator development)

  Steps:
    - Require Python 3.10+ and git
     - Install pinned Python dependencies from requirements.txt
    - python -m scripts.runtime.prepare_runtime  (LVGL, CMake, Ninja, LLVM-MinGW, fonts, SDL2)
    - Install/activate pinned emsdk under runtime\emsdk (preview_wasm\toolchain.lock.json)
    - python preview_wasm\build.py  (writes preview_wasm\dist\)

.PARAMETER EditorOnly
  Prepare Python dependencies and font tools and validate the shipped WASM
  kernels. Skip native compilation tools, emsdk and the WASM build.

.PARAMETER SkipBuild
  Prepare runtime + emsdk only; do not compile WASM.
.PARAMETER SkipEmsdk
  Skip emsdk installation; requires -SkipBuild and a valid checked-in preview_wasm\dist.

.PARAMETER Clean
  Pass --clean to preview_wasm\build.py (wipe build-emscripten).

.PARAMETER ForceEmsdk
  Re-run emsdk install/activate even when emcc already reports the pinned version.
#>
[CmdletBinding()]
param(
    [switch]$EditorOnly,
    [switch]$SkipBuild,
    [switch]$SkipEmsdk,
    [switch]$Clean,
    [switch]$ForceEmsdk
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
if ($EditorOnly) {
    $SkipBuild = $true
    $SkipEmsdk = $true
}
if ($SkipEmsdk -and -not $SkipBuild) {
    throw "-SkipEmsdk requires -SkipBuild."
}
if ($SkipEmsdk -and $ForceEmsdk) {
    throw "-SkipEmsdk cannot be combined with -ForceEmsdk."
}

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host ("==> " + $Message) -ForegroundColor Cyan
}

function Get-PythonExe {
    $exe = $null
    if (Get-Command py -ErrorAction SilentlyContinue) {
        try {
            $exe = (& py -3 -c "import sys; print(sys.executable)")
        } catch {
            $exe = $null
        }
    }
    if (-not $exe -and (Get-Command python -ErrorAction SilentlyContinue)) {
        try {
            $exe = (& python -c "import sys; print(sys.executable)")
        } catch {
            $exe = $null
        }
    }
    if ($exe) {
        $exe = [string]$exe
        $exe = $exe.Trim()
    }
    if (-not $exe -or -not (Test-Path -LiteralPath $exe)) {
        throw "Python not found. Install Python 3.10+ and ensure py/python is on PATH."
    }
    return $exe
}

function Assert-PythonVersion {
    param([string]$PythonExe)
    # Use concat (not nested quotes): PowerShell strips quotes when calling native exes.
    $raw = & $PythonExe -c "import sys; print(str(sys.version_info[0]) + '.' + str(sys.version_info[1]))"
    $raw = ([string]$raw).Trim()
    $parts = $raw.Split(".")
    $major = [int]$parts[0]
    $minor = [int]$parts[1]
    if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 10)) {
        throw ("Need Python 3.10+, got {0} ({1})" -f $raw, $PythonExe)
    }
    Write-Host ("Python: {0} ({1})" -f $raw, $PythonExe)
}

function Get-GitExe {
    if (Get-Command git -ErrorAction SilentlyContinue) {
        return (Get-Command git).Source
    }
    $candidates = @(
        (Join-Path ${env:ProgramFiles} "Git\bin\git.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Git\bin\git.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Git\bin\git.exe")
    )
    foreach ($path in $candidates) {
        if ($path -and (Test-Path -LiteralPath $path)) {
            return $path
        }
    }
    throw "git not found. Install Git for Windows (or add git to PATH)."
}

function Assert-Git {
    $git = Get-GitExe
    $version = & $git --version
    Write-Host ("git: {0} ({1})" -f $version, $git)
    return $git
}

function Read-ToolchainLock {
    $lockPath = Join-Path $Root "preview_wasm\toolchain.lock.json"
    if (-not (Test-Path -LiteralPath $lockPath)) {
        throw ("Missing {0}" -f $lockPath)
    }
    return (Get-Content -LiteralPath $lockPath -Raw -Encoding UTF8 | ConvertFrom-Json)
}

function Test-EmccVersion {
    param(
        [string]$EmccBat,
        [string]$ExpectedVersion
    )
    if (-not (Test-Path -LiteralPath $EmccBat)) {
        return $false
    }
    $comspec = if ($env:COMSPEC) { $env:COMSPEC } else { "cmd.exe" }
    $output = & $comspec /d /s /c ("`"{0}`" --version" -f $EmccBat) 2>&1
    $text = ($output | Out-String)
    return ($LASTEXITCODE -eq 0 -and $text -match ('(?<![\d.])' + [regex]::Escape($ExpectedVersion) + '(?![\d.])'))
}

function Invoke-CmdBat {
    param(
        [string]$Bat,
        [string[]]$BatArgs,
        [string]$WorkingDirectory
    )
    $comspec = if ($env:COMSPEC) { $env:COMSPEC } else { "cmd.exe" }
    $parts = @($Bat) + @($BatArgs)
    $quoted = foreach ($part in $parts) {
        if ($part -match '[\s"]') {
            '"' + ($part -replace '"', '""') + '"'
        } else {
            $part
        }
    }
    $cmdline = [string]::Join(" ", $quoted)
    Push-Location $WorkingDirectory
    try {
        & $comspec /d /s /c $cmdline
        if ($LASTEXITCODE -ne 0) {
            throw ("Command failed (exit {0}): {1}" -f $LASTEXITCODE, $cmdline)
        }
    } finally {
        Pop-Location
    }
}

function Set-EmsdkRevision {
    param([string]$Directory, [string]$GitExe, [string]$Revision)

    if ($Revision -notmatch '^[0-9a-f]{40}$') { throw 'Invalid emsdk_revision in toolchain.lock.json' }
    if (-not (Test-Path -LiteralPath (Join-Path $Directory '.git') -PathType Container)) {
        if ((Test-Path -LiteralPath $Directory) -and (Get-ChildItem -LiteralPath $Directory -Force)) {
            throw "Cannot verify existing emsdk directory: $Directory"
        }
        & $GitExe init --quiet $Directory
        if ($LASTEXITCODE) { throw 'git init emsdk failed' }
    }
    $head = & $GitExe -C $Directory rev-parse --verify --quiet HEAD
    if ($head) {
        & $GitExe -C $Directory diff --quiet HEAD --
        if ($LASTEXITCODE) { throw "Local emsdk changes detected: $Directory" }
        if ($head -eq $Revision) { return }
    }
    & $GitExe -C $Directory fetch --depth 1 --no-tags https://github.com/emscripten-core/emsdk.git $Revision
    if ($LASTEXITCODE) { throw "Could not fetch emsdk $Revision" }
    & $GitExe -C $Directory checkout --quiet --detach $Revision
    if ($LASTEXITCODE -or (& $GitExe -C $Directory rev-parse HEAD) -ne $Revision) {
        throw "Could not activate emsdk $Revision"
    }
}

function Ensure-Emsdk {
    param(
        [string]$ExpectedVersion,
        [string]$ExpectedRevision,
        [string]$GitExe,
        [switch]$Force
    )
    $emsdkRoot = Join-Path $Root "runtime\emsdk"
    $emsdkBat = Join-Path $emsdkRoot "emsdk.bat"
    $emccBat = Join-Path $emsdkRoot "upstream\emscripten\emcc.bat"

    Set-EmsdkRevision -Directory $emsdkRoot -GitExe $GitExe -Revision $ExpectedRevision
    if ((-not $Force) -and (Test-EmccVersion -EmccBat $emccBat -ExpectedVersion $ExpectedVersion)) {
        Write-Host ("emsdk {0}: ready ({1})" -f $ExpectedVersion, $emsdkRoot)
        return
    }

    Write-Host ("emsdk install {0} ..." -f $ExpectedVersion)
    Invoke-CmdBat -Bat $emsdkBat -BatArgs @("install", $ExpectedVersion) -WorkingDirectory $emsdkRoot
    Write-Host ("emsdk activate {0} ..." -f $ExpectedVersion)
    Invoke-CmdBat -Bat $emsdkBat -BatArgs @("activate", $ExpectedVersion) -WorkingDirectory $emsdkRoot

    if (-not (Test-EmccVersion -EmccBat $emccBat -ExpectedVersion $ExpectedVersion)) {
        throw ("emsdk install finished but emcc {0} not found at {1}" -f $ExpectedVersion, $emccBat)
    }
    Write-Host ("emsdk {0}: installed" -f $ExpectedVersion)
}

Write-Step "Check local tools"
$Python = Get-PythonExe
Assert-PythonVersion -PythonExe $Python
$Git = Assert-Git

Write-Step "Install Python dependencies"
& $Python -m pip install -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    throw ("Python dependency installation failed (exit {0})" -f $LASTEXITCODE)
}

$lock = Read-ToolchainLock
$emsdkVersion = [string]$lock.emsdk_version
if (-not $emsdkVersion) {
    throw "toolchain.lock.json missing emsdk_version"
}
Write-Host ("Locked emsdk={0} lvgl={1}" -f $emsdkVersion, $lock.lvgl_version)
if ($SkipEmsdk) {
    Write-Step "Validate committed WASM distribution"
    & $Python (Join-Path $Root "scripts\check_dist.py")
    if ($LASTEXITCODE -ne 0) {
        throw "Committed WASM distribution validation failed."
    }
}

if ($EditorOnly) {
    Write-Step "Prepare editor runtime only (Node / lv_font_conv; native toolchain skipped)"
    & $Python -m scripts.runtime.prepare_runtime --profile editor
} else {
    Write-Step "Prepare runtime (LVGL / CMake / Ninja / LLVM-MinGW / fonts / SDL2)"
    & $Python -m scripts.runtime.prepare_runtime
}
if ($LASTEXITCODE -ne 0) {
    throw ("scripts.runtime.prepare_runtime failed (exit {0})" -f $LASTEXITCODE)
}

if (-not $SkipEmsdk) {
    Write-Step ("Prepare Emscripten (emsdk {0})" -f $emsdkVersion)
    Ensure-Emsdk -ExpectedVersion $emsdkVersion -ExpectedRevision $lock.emsdk_revision -GitExe $Git -Force:$ForceEmsdk
}

if ($SkipBuild) {
    Write-Step "Skipped WASM build (-SkipBuild)"
    Write-Host "Done. Build later with: python preview_wasm\build.py"
    exit 0
}

Write-Step "Build preview WASM -> preview_wasm\dist\"
$buildScript = Join-Path $Root "preview_wasm\build.py"
if ($Clean) {
    & $Python $buildScript --clean
} else {
    & $Python $buildScript
}
if ($LASTEXITCODE -ne 0) {
    throw ("preview_wasm\build.py failed (exit {0})" -f $LASTEXITCODE)
}

Write-Step "Bootstrap complete"
Write-Host ("dist: {0}" -f (Join-Path $Root "preview_wasm\dist"))
Write-Host "Start editor: python ui_editor.py"
exit 0
