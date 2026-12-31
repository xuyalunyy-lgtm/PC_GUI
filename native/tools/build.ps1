# Windows development build. Run from any working directory with pwsh -File native/tools/build.ps1.
[CmdletBinding()]
param(
    [ValidateRange(1, 64)]
    [int]$Jobs = 6,
    # An empty staging directory supplied by package-windows.ps1.
    [string]$PortableOutput
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$native = Split-Path -Parent $PSScriptRoot
$root = Split-Path -Parent $native
$build = Join-Path $root 'build'
$deps = Join-Path $root 'runtime/native-deps'
$qtBin = Join-Path $deps 'bin'
$mingw = Join-Path $deps 'Tools/mingw1310_64/bin'
$plugins = Join-Path $deps 'plugins'
$cmakeBin = Join-Path $root 'runtime/toolchain/cmake-4.4.3/bin'
$cmake = Join-Path $cmakeBin 'cmake.exe'
$ctest = Join-Path $cmakeBin 'ctest.exe'
$ninja = Join-Path $root 'runtime/toolchain/ninja-1.13.2/ninja.exe'
$studio = Join-Path $build 'native-studio'
$app = Join-Path $build 'native-preview-app'
if ($PortableOutput) {
    $app = [IO.Path]::GetFullPath($PortableOutput)
    if ([IO.Path]::GetRelativePath($build, $app) -notmatch '^\.qt-[0-9a-f]{12}\\dist\\LVGLStudio$' -or
        (Test-Path -LiteralPath $app)) {
        throw 'Use a fresh portable staging directory created by package-windows.ps1.'
    }
}
$previews = [ordered]@{ '84' = '8.4.0'; '95' = '9.5.0' }
$fonts = @('SourceHanSansSC-Regular.otf', 'LICENSE-SourceHanSansSC.txt')

function Invoke-StudioTool([string]$Tool, [string[]]$Arguments) {
    & $Tool @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Tool exited with code $LASTEXITCODE while running $($Arguments -join ' ')"
    }
}

function New-StudioDirectory([string]$Directory) {
    $folder = [IO.Directory]::CreateDirectory($Directory)
    if ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Expected a local build directory, found a link at $Directory"
    }
}

function Copy-StudioFiles([string]$Source, [string]$Destination, [string[]]$Files) {
    New-StudioDirectory $Destination
    foreach ($file in $Files) {
        $target = Join-Path $Destination $file
        if (Test-Path -LiteralPath $target) {
            $existing = Get-Item -LiteralPath $target -Force
            if ($existing.PSIsContainer -or ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw "Expected a regular file at $target"
            }
        }
        Copy-Item -LiteralPath (Join-Path $Source $file) -Destination $target -Force
    }
}

function Build-StudioTarget([string]$Source, [string]$Output, [string]$Release, [switch]$Portable) {
    New-StudioDirectory $Output
    $options = @(
        '-S', $Source, '-B', $Output, '-G', 'Ninja',
        "-DCMAKE_MAKE_PROGRAM:FILEPATH=$ninja", "-DCMAKE_PREFIX_PATH:PATH=$deps",
        '-DCMAKE_BUILD_TYPE=Release', "-DBUILD_TESTING:BOOL=$(!$Portable)"
    )
    if ($Release) {
        $options += @(
            "-DCMAKE_C_COMPILER:FILEPATH=$mingw/gcc.exe", "-DCMAKE_CXX_COMPILER:FILEPATH=$mingw/g++.exe",
            "-DLVGL_DIR:PATH=$root/runtime/lvgl-$Release", "-DPREVIEW_RELEASE=$Release",
            '-DPREVIEW_KERNEL_ONLY=OFF'
        )
    } else {
        $options += @("-DCMAKE_CXX_COMPILER:FILEPATH=$mingw/c++.exe", "-DSTUDIO_PORTABLE:BOOL=$([bool]$Portable)")
        if (!$Portable) {
            # A reused developer cache may have disabled the firmware tests.
            $options += @('-DSTUDIO_TEST_FIRMWARE:BOOL=ON', "-DSTUDIO_TEST_CC:FILEPATH=$mingw/gcc.exe")
        }
    }
    Invoke-StudioTool $cmake $options
    Invoke-StudioTool $cmake @('--build', $Output, '--parallel', $Jobs)
    if (!$Portable) {
        Invoke-StudioTool $ctest @('--test-dir', $Output, '--output-on-failure', '--no-tests=error')
    }
}

function Test-StudioDeployment([string]$Directory, [string]$Program = 'LVGLStudio.exe', [string]$Mode = '--self-test') {
    # Isolate the child from the toolchain so a missing DLL or platform plugin fails here.
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = Join-Path $Directory $Program
    $start.Arguments = $Mode
    $start.WorkingDirectory = $Directory
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.WindowStyle = [Diagnostics.ProcessWindowStyle]::Hidden
    $start.EnvironmentVariables['PATH'] = "$env:SystemRoot\System32;$env:SystemRoot"
    foreach ($key in @('QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH', 'QTDIR')) {
        $start.EnvironmentVariables.Remove($key)
    }
    $start.EnvironmentVariables['QT_QPA_PLATFORM'] = 'offscreen'
    $start.EnvironmentVariables['QT_QPA_FONTDIR'] = Join-Path $Directory 'fonts'
    $child = [Diagnostics.Process]::Start($start)
    try {
        if (-not $child.WaitForExit(60000)) {
            $child.Kill()
            throw "$Program $Mode timed out after 60 seconds"
        }
        if ($child.ExitCode -ne 0) {
            throw "$Program $Mode failed with exit code $($child.ExitCode)"
        }
    } finally {
        $child.Dispose()
    }
}

foreach ($tool in @($cmake, $ctest, $ninja)) {
    if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) {
        throw "Missing local build tool: $tool. Prepare the repository runtime first."
    }
}
& (Join-Path $PSScriptRoot 'bootstrap-qt.ps1')

$saved = @{}
foreach ($key in @('PATH', 'QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH', 'QT_QPA_FONTDIR', 'QT_FORCE_STDERR_LOGGING')) {
    $saved[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
}
try {
    $env:PATH = "$mingw;$qtBin;$cmakeBin;$(Split-Path -Parent $ninja);$env:PATH"
    $env:QT_PLUGIN_PATH = $plugins
    $env:QT_FORCE_STDERR_LOGGING = '1'
    $env:QT_QPA_PLATFORM_PLUGIN_PATH = Join-Path $plugins 'platforms'
    $env:QT_QPA_FONTDIR = Join-Path $root 'fonts'
    New-StudioDirectory $studio
    foreach ($tag in $previews.Keys) {
        $output = Join-Path $build "native-preview-qt$tag"
        Build-StudioTarget (Join-Path $native 'preview') $output $previews[$tag]
        Copy-StudioFiles $output $studio @("preview$tag.exe")
    }
    Copy-StudioFiles (Join-Path $root 'fonts') (Join-Path $studio 'fonts') $fonts
    Build-StudioTarget $native $studio ''
    $editor = $studio
    if ($PortableOutput) {
        $editor = Join-Path $build 'native-portable'
        Build-StudioTarget $native $editor '' -Portable
    }
} finally {
    foreach ($key in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($key, $saved[$key], 'Process')
    }
}

Copy-StudioFiles $editor $app @('LVGLStudio.exe', 'studio-cli.exe')
New-StudioDirectory "$app/licenses"
Copy-Item -LiteralPath "$native/third_party/lz4/LICENSE" -Destination "$app/licenses/LZ4.txt"
Copy-StudioFiles $studio $app @('preview84.exe', 'preview95.exe')
Copy-StudioFiles (Join-Path $studio 'fonts') (Join-Path $app 'fonts') $fonts
Copy-StudioFiles $qtBin $app @('Qt6Core.dll', 'Qt6Gui.dll', 'Qt6Widgets.dll')
Copy-StudioFiles $mingw $app @('libgcc_s_seh-1.dll', 'libstdc++-6.dll', 'libwinpthread-1.dll')
Copy-StudioFiles (Join-Path $plugins 'platforms') (Join-Path $app 'platforms') @('qwindows.dll', 'qoffscreen.dll')
Copy-StudioFiles (Join-Path $plugins 'imageformats') (Join-Path $app 'imageformats') @('qjpeg.dll','qgif.dll')
Test-StudioDeployment $app
Test-StudioDeployment $app 'studio-cli.exe' '--version'
Write-Output "Qt editor and preview workers verified: $(Join-Path $app 'LVGLStudio.exe')"
