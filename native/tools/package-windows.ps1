#Requires -Version 7.2
# Windows x64 Qt release. Build, extract and exercise the archive before switching releases.
[CmdletBinding()]
param([ValidateRange(1,64)][int]$Jobs=6, [switch]$CheckOnly)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$native = Split-Path -Parent $PSScriptRoot
$root = Split-Path -Parent $native
$build = Join-Path $root 'build'
$output = Join-Path $root 'release'
$stage = Join-Path $build ('.qt-' + [guid]::NewGuid().ToString('N').Substring(0,12))
$archive = 'LVGLStudio-windows-x64.zip'
$app = Join-Path $stage 'dist/LVGLStudio'
$zip = Join-Path $stage $archive
$installed = Join-Path $output 'LVGLStudio'
$previous = Join-Path $build '.qt-previous'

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
    Copy-Item -LiteralPath "$root/LICENSE", "$root/runtime/native-deps/sbom/qtbase-6.8.3.spdx" -Destination $notices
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
    & "$PSScriptRoot/test-portable.ps1" -Directory $checked
}

function Assert-Release([string]$Directory, [switch]$Legacy) {
    Assert-LocalTree $Directory
    $files = @(Get-ChildItem -LiteralPath $Directory -Force -Name)
    $appEntry = if ($Legacy) { 'dist' } else { 'LVGLStudio' }
    if ($files.Count -ne 3 -or $appEntry -notin $files -or $archive -notin $files -or
        "$archive.sha256" -notin $files) {
        throw "Unexpected contents in $Directory. Keep personal files outside the release directory."
    }
    $parent = $Directory
    if ($Legacy) {
        $parent = Join-Path $Directory 'dist'
        Assert-LocalFolder $parent
        if (@(Get-ChildItem -LiteralPath $parent -Force).Count -ne 1) {
            throw "Other files in $parent. Preserving the legacy directory."
        }
    }
    Test-ReleaseFiles "$parent/LVGLStudio" -LocalAlbum
    if ((Get-Content -LiteralPath "$Directory/$archive.sha256" -Raw).Trim() -ne "$(Get-Digest "$Directory/$archive")  $archive") {
        throw "ZIP checksum mismatch in $Directory."
    }
}

function Publish-Release {
    $ready = Join-Path $stage 'dist'
    # First publication from a checkout still using the old Qt layout. Never
    # collect unrelated Python editions or choose between two local albums.
    $legacy = Join-Path $build 'windows'
    $fromLegacy = Test-Path -LiteralPath "$legacy/dist/LVGLStudio" -PathType Container
    $prior = $output
    $sampleApp = $installed
    if ($fromLegacy) {
        if ((Test-Path -LiteralPath $output) -and (Get-ChildItem -LiteralPath $output -Force)) {
            throw "Found both $output and $legacy. Keeping both until the local projects are reconciled."
        }
        $prior = $legacy
        $sampleApp = Join-Path $legacy 'dist/LVGLStudio'
    }
    if (Test-Path -LiteralPath $prior) { Assert-LocalTree $prior }
    # The ZIP is sealed before the local-only album enters the installed copy.
    foreach ($sample in @("$sampleApp/examples/album.lvgs", "$build/native-preview-app/examples/album.lvgs")) {
        if (Test-Path -LiteralPath $sample -PathType Leaf) {
            [void][IO.Directory]::CreateDirectory("$app/examples")
            Copy-Item -LiteralPath $sample -Destination "$app/examples/album.lvgs"
            if ((Get-Digest $sample) -ne (Get-Digest "$app/examples/album.lvgs")) { throw 'Album copy mismatch.' }
            break
        }
    }
    Move-Item -LiteralPath $zip, "$zip.sha256" -Destination $ready
    Assert-Release $ready

    # Switch the app, ZIP and checksum together. The rollback copy is never
    # placed inside disposable staging, even if restoring it fails.
    $saved = $false
    $placed = $false
    try {
        if ((Test-Path -LiteralPath $output) -and !(Get-ChildItem -LiteralPath $output -Force)) {
            [IO.Directory]::Delete($output)
        }
        if (Test-Path -LiteralPath $prior) {
            Assert-Release $prior -Legacy:$fromLegacy
            [IO.Directory]::Move($prior, $previous)
            $saved = $true
        }
        [IO.Directory]::Move($ready, $output)
        $placed = $true
        Assert-Release $output
    } catch {
        if ($placed) { [IO.Directory]::Move($output, $ready) }
        if ($saved) { [IO.Directory]::Move($previous, $prior) }
        throw
    }
    if ($saved) {
        Assert-LocalTree $previous
        Remove-Item -LiteralPath $previous -Recurse -Force
    }
}

function Remove-PackageStage([string]$Directory) {
    $full = [IO.Path]::GetFullPath($Directory)
    if ([IO.Path]::GetDirectoryName($full) -ne $build -or [IO.Path]::GetFileName($full) -cnotmatch '^\.qt-[0-9a-f]{12}$') {
        throw "Invalid staging directory: $full"
    }
    Assert-LocalFolder $build
    Assert-LocalTree $full
    Remove-Item -LiteralPath $full -Recurse -Force
}

function Move-TestOutputToStage([string]$Relative) {
    # CTest writes beside its binaries. Retire only outputs that did not
    # exist before this packaging run. Keep developer captures and caches.
    $path = [IO.Path]::GetFullPath((Join-Path $build $Relative))
    if (!$path.StartsWith("$build\", [StringComparison]::OrdinalIgnoreCase)) { throw "Invalid test path: $path" }
    if (!(Test-Path -LiteralPath $path)) { return }
    for ($parent = Split-Path -Parent $path; $parent -ne $build; $parent = Split-Path -Parent $parent) {
        Assert-LocalFolder $parent
    }
    $item = Get-Item -LiteralPath $path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Unexpected link: $path" }
    if ($item.PSIsContainer) { Assert-LocalTree $path }
    Move-Item -LiteralPath $path -Destination (Join-Path $stage (Split-Path -Leaf $path))
}

$revision = Get-SourceRevision
[void][IO.Directory]::CreateDirectory($build)
Assert-LocalFolder $build
# Only one packager may reuse the CMake trees or collect abandoned test stages.
$lock = [IO.FileStream]::new((Join-Path $build '.qt-package.lock'), [IO.FileMode]::OpenOrCreate,
    [IO.FileAccess]::ReadWrite, [IO.FileShare]::None, 1, [IO.FileOptions]::DeleteOnClose)
try {
    if (Test-Path -LiteralPath $previous) { throw "Inspect unfinished publication at $previous first." }
    if (Test-Path -LiteralPath $output) { Assert-LocalFolder $output }
    $marker = '.lvglstudio-package'
    foreach ($folder in Get-ChildItem -LiteralPath $build -Directory -Force -Filter '.qt-*') {
        if ($folder.Name -cnotmatch '^\.qt-[0-9a-f]{12}$' -or ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
        $stamp = Join-Path $folder.FullName $marker
        if ((Test-Path -LiteralPath $stamp -PathType Leaf) -and
            (Get-Content -LiteralPath $stamp -Raw) -ceq $folder.Name) {
            Remove-PackageStage $folder.FullName
        }
    }
    New-Item -ItemType Directory -Path $stage | Out-Null
    $temporaryTests = @()
    try {
        Set-Content -LiteralPath "$stage/$marker" -Value (Split-Path -Leaf $stage) -NoNewline -Encoding ascii
        $testOutputs = @('native-studio/evidence', 'native-studio/studio-sample.png', 'native-studio/studio-live.png',
            'native-studio/export/generated-fixtures', 'native-studio/export/sequence-fixtures', 'native-studio/export/video-fixtures',
            'native-studio/export/video-fixtures-native')
        $temporaryTests = $testOutputs | Where-Object { !(Test-Path -LiteralPath (Join-Path $build $_)) }
        & "$PSScriptRoot/build.ps1" -Jobs $Jobs -PortableOutput $app
        & "$PSScriptRoot/stage-sdk.ps1" -Destination "$app/sdk"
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
        try {
            foreach ($relative in $temporaryTests) { Move-TestOutputToStage $relative }
        } finally {
            Remove-PackageStage $stage
        }
    }
} finally {
    $lock.Dispose()
}
