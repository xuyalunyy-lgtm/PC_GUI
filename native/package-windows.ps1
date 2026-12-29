#Requires -Version 7.2
# Windows x64 Qt release. Build, extract and exercise the archive before switching releases.
[CmdletBinding()]
param([ValidateRange(1,64)][int]$Jobs=6, [switch]$CheckOnly)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$build = Join-Path $root 'build'
$output = Join-Path $build 'windows'
$stage = Join-Path $output ('.qt-' + [guid]::NewGuid().ToString('N').Substring(0,12))
$archive = 'LVGLStudio-windows-x64.zip'
$app = Join-Path $stage 'dist/LVGLStudio'
$zip = Join-Path $stage $archive
$installed = Join-Path $output 'dist/LVGLStudio'
$previous = Join-Path $output '.qt-previous'

function Assert-LocalFolder([string]$Path) {
    $full = [IO.Path]::GetFullPath($Path)
    if (!$full.StartsWith("$root\", [StringComparison]::OrdinalIgnoreCase)) { throw "Outside workspace: $full" }
    $dir = Get-Item -LiteralPath $full -Force
    if (!$dir.PSIsContainer -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Expected a local directory: $full"
    }
}

function Assert-LocalTree([string]$Path) {
    Assert-LocalFolder $Path
    if (Get-ChildItem -LiteralPath $Path -Recurse -Force -Attributes ReparsePoint) {
        throw "Unexpected link in: $Path"
    }
}

function Get-SourceRevision {
    $commit = git -C $root rev-parse --verify HEAD
    if ($LASTEXITCODE) { throw 'Cannot determine the source revision.' }
    $changes = git -C $root status --porcelain --untracked-files=all
    if ($LASTEXITCODE -or ($changes -and !$CheckOnly)) { throw 'Commit all changes before publishing.' }
    return $commit
}

function Get-Digest([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Write-ReleaseInfo([string]$Commit) {
    $notices = Join-Path $app 'licenses'
    [void][IO.Directory]::CreateDirectory($notices)
    Copy-Item -LiteralPath "$root/LICENSE", "$build/native-deps/sbom/qtbase-6.8.3.spdx" -Destination $notices
    Copy-Item -LiteralPath "$PSScriptRoot/portable-readme.txt" -Destination "$app/使用说明.txt"
    $manifest = [ordered]@{
        app='LVGLStudio'; edition='full'; architecture='windows-x64'; source_commit=$Commit
        source_dirty=[bool]$CheckOnly; qt='6.8.3'; lvgl=@('8.4.0','9.5.0')
        compiler='MinGW-w64 GCC 13.1.0'; files=[ordered]@{}
    }
    foreach ($file in (Get-ChildItem -LiteralPath $app -File -Recurse -Force | Sort-Object FullName)) {
        $key = [IO.Path]::GetRelativePath($app,$file.FullName).Replace('\','/')
        if ($key -match '(^examples/|\.(mp4|gif|lvgs|py|pyc|wasm|js)$|(^|/)(python|node|CanvasWebViewHost)\.exe$)') {
            throw "Unexpected personal or legacy content: $key"
        }
        $manifest.files[$key] = Get-Digest $file.FullName
    }
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath "$app/package-manifest.json" -Encoding utf8
}

function Test-ReleaseFiles([string]$Base, [switch]$LocalAlbum) {
    Assert-LocalTree $Base
    $manifest = Get-Content -LiteralPath "$Base/package-manifest.json" -Raw | ConvertFrom-Json -AsHashtable
    if ($manifest.app -ne 'LVGLStudio' -or $manifest.edition -ne 'full') { throw 'Unknown release directory.' }
    $count = 0
    foreach ($file in Get-ChildItem -LiteralPath $Base -File -Recurse -Force) {
        $rel = [IO.Path]::GetRelativePath($Base,$file.FullName).Replace('\','/')
        if ($rel -ceq 'package-manifest.json' -or ($LocalAlbum -and $rel -ceq 'examples/album.lvgs')) { continue }
        if ($manifest.files[$rel] -ne (Get-Digest $file.FullName)) { throw "Extra or modified file: $rel" }
        $count++
    }
    if ($count -ne $manifest.files.Count) { throw "Incomplete package: $Base" }
    Write-Output "Verified $count files under $Base"
}

function New-ReleaseArchive {
    $encoder = Get-Command '7z.exe' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($encoder) {
        Push-Location "$stage/dist"
        try {
            & $encoder.Source a -tzip -mm=Deflate -mx=9 -mfb=258 -mpass=5 -mmt=8 -mtc=off -mcu=on -sse -bso0 -bsp0 $zip 'LVGLStudio'
            if ($LASTEXITCODE) { throw 'ZIP creation failed.' }
        } finally { Pop-Location }
    } else {
        [IO.Compression.ZipFile]::CreateFromDirectory($app, $zip, [IO.Compression.CompressionLevel]::SmallestSize, $true)
    }
    "$(Get-Digest $zip)  $archive" | Set-Content -LiteralPath "$zip.sha256" -Encoding ascii
    $extract = Join-Path $stage '解压 验证'
    [IO.Compression.ZipFile]::ExtractToDirectory($zip,$extract)
    $checked = Join-Path $extract 'LVGLStudio'
    if ((Get-Digest "$checked/package-manifest.json") -ne (Get-Digest "$app/package-manifest.json")) {
        throw 'Packaged manifest mismatch.'
    }
    Test-ReleaseFiles $checked
    & "$PSScriptRoot/validation/test-portable.ps1" -Directory $checked
}

function Publish-Release {
    # Serialize the three replacements. A recovered backup is never silently discarded.
    New-Item -ItemType Directory -Path $previous -ErrorAction Stop | Out-Null
    $saved = @()
    $placed = @()
    $paths = @('dist/LVGLStudio', $archive, "$archive.sha256")
    try {
        if (Test-Path -LiteralPath $installed) {
            Test-ReleaseFiles $installed -LocalAlbum
            if ((Get-Content -LiteralPath "$output/$archive.sha256" -Raw).Trim() -ne "$(Get-Digest "$output/$archive")  $archive") {
                throw 'Previous ZIP checksum mismatch.'
            }
        } elseif ((Test-Path -LiteralPath "$output/$archive") -or (Test-Path -LiteralPath "$output/$archive.sha256")) {
            throw 'Unexpected existing release archive.'
        }
        # Add the private sample only after the distributable ZIP has been sealed.
        foreach ($sample in @("$installed/examples/album.lvgs", "$build/native-preview-app/examples/album.lvgs")) {
            if (Test-Path -LiteralPath $sample -PathType Leaf) {
                [void][IO.Directory]::CreateDirectory("$app/examples")
                Copy-Item -LiteralPath $sample -Destination "$app/examples/album.lvgs"
                if ((Get-Digest $sample) -ne (Get-Digest "$app/examples/album.lvgs")) { throw 'Album copy mismatch.' }
                break
            }
        }
        foreach ($rel in $paths) {
            $live = Join-Path $output $rel
            if (Test-Path -LiteralPath $live) {
                if ((Get-Item -LiteralPath $live -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                    throw "Unexpected link: $live"
                }
                Move-Item -LiteralPath $live -Destination $previous
                $saved += $rel
            }
        }
        foreach ($rel in $paths) {
            Move-Item -LiteralPath "$stage/$rel" -Destination "$output/$rel"
            $placed += $rel
        }
        if ((Get-Content -LiteralPath "$output/$archive.sha256" -Raw).Trim() -ne "$(Get-Digest "$output/$archive")  $archive") {
            throw 'Installed ZIP checksum mismatch.'
        }
    } catch {
        foreach ($rel in $placed) { Move-Item -LiteralPath "$output/$rel" -Destination "$stage/$rel" }
        foreach ($rel in $saved) {
            Move-Item -LiteralPath (Join-Path $previous (Split-Path -Leaf $rel)) -Destination "$output/$rel"
        }
        [IO.Directory]::Delete($previous)
        throw
    }
    Assert-LocalTree $previous
    Remove-Item -LiteralPath $previous -Recurse -Force
}

$revision = Get-SourceRevision
foreach ($directory in @($build,$output,"$output/dist")) {
    [void][IO.Directory]::CreateDirectory($directory)
    Assert-LocalFolder $directory
}
if (Test-Path -LiteralPath $previous) { throw "Inspect unfinished publication at $previous first." }
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    & "$PSScriptRoot/build.ps1" -Jobs $Jobs -PortableOutput $app
    & "$PSScriptRoot/validation/stage-sdk.ps1" -Destination "$app/sdk"
    Write-ReleaseInfo $revision
    New-ReleaseArchive
    if ((Get-SourceRevision) -ne $revision) { throw 'Source revision changed while building.' }
    if (!$CheckOnly) {
        Publish-Release
        Write-Output "Published $revision"
        Write-Output "$installed\LVGLStudio.exe"
        Write-Output "$output\$archive"
    } else {
        Write-Output 'Portable verification passed. No release replaced.'
    }
} finally {
    Assert-LocalTree $stage
    Remove-Item -LiteralPath $stage -Recurse -Force
}
