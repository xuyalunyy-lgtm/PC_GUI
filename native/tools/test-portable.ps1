# Run the extracted editor without a developer Qt, compiler or fonts on PATH.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Directory)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$app = (Resolve-Path -LiteralPath $Directory).Path

function Invoke-PortableTest([string[]]$Arguments, [string]$Program = 'LVGLStudio.exe') {
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = Join-Path $app $Program
    $start.WorkingDirectory = $app
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.WindowStyle = [Diagnostics.ProcessWindowStyle]::Hidden
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = [Text.Encoding]::UTF8
    $start.StandardErrorEncoding = [Text.Encoding]::UTF8
    foreach ($argument in $Arguments) { $start.ArgumentList.Add($argument) }
    foreach ($key in @($start.Environment.Keys)) {
        if ($key -match '^(QT_|QTDIR|GCC_|CPATH|C_INCLUDE_PATH|LIBRARY_PATH|COMPILER_PATH)') {
            [void]$start.Environment.Remove($key)
        }
    }
    $start.Environment['PATH'] = "$env:SystemRoot\System32;$env:SystemRoot"
    $start.Environment['QT_QPA_PLATFORM'] = 'offscreen'
    $start.Environment['QT_QPA_FONTDIR'] = Join-Path $app 'fonts'
    $child = [Diagnostics.Process]::Start($start)
    try {
        $stdout = $child.StandardOutput.ReadToEndAsync()
        $stderr = $child.StandardError.ReadToEndAsync()
        if (!$child.WaitForExit(360000)) {
            $child.Kill($true)
            throw "$Program $Arguments timed out."
        }
        Write-Output $stdout.Result.Trim()
        if ($stderr.Result) { Write-Output $stderr.Result.Trim() }
        if ($child.ExitCode) { throw "$Program $Arguments returned $($child.ExitCode)." }
    } finally {
        $child.Dispose()
    }
}

Invoke-PortableTest @('--verify-package')
foreach ($version in @('8.4.0', '9.5.0')) {
    $gallery = Join-Path $root "build/native-studio/evidence/gallery-$version.json"
    Invoke-PortableTest @('--verify', $gallery)
    # The console program finds the font and the Qt libraries in the same way.
    Invoke-PortableTest @('estimate', $gallery) 'studio-cli.exe'
}
