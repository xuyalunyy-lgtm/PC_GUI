# Development only. Run from a fresh PowerShell process. No system installation or PATH changes.
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$build = Join-Path $root 'build'
$deps = Join-Path $build 'native-deps'
$repository = 'https://download.qt.io/online/qtsdkrepository/windows_x86/desktop'
$packages = @(
    @{
        Name = 'qtbase'
        Url = "$repository/qt6_683/qt6_683/qt.qt6.683.win64_mingw/6.8.3-0-202503201308qtbase-Windows-Windows_10_22H2-Mingw-Windows-Windows_10_22H2-X86_64.7z"
        Hash = 'a2cd09053e907b161d84696ec5f1c316cfc089482c5b04de9141b949fa19acd1'
        Folders = @('bin', 'doc', 'include', 'lib', 'metatypes', 'mkspecs', 'modules', 'plugins', 'sbom')
        Required = @(
            'bin/moc.exe', 'bin/rcc.exe', 'bin/qmake.exe', 'bin/Qt6Core.dll', 'bin/Qt6Gui.dll',
            'bin/Qt6Widgets.dll', 'bin/Qt6Test.dll', 'include/QtWidgets/QWidget',
            'lib/cmake/Qt6/Qt6Config.cmake', 'lib/libQt6Widgets.a',
            'plugins/platforms/qwindows.dll', 'plugins/platforms/qoffscreen.dll'
        )
    }
    @{
        Name = 'mingw'
        Url = "$repository/tools_mingw1310/qt.tools.win64_mingw1310/13.1.0-202407240918mingw1310.7z"
        Hash = 'a7b502294a903b64fccd4a41ba39f48d3f6c9a5ece167f0cfaeac920d15b344f'
        Folders = @('Tools')
        Required = @(
            'Tools/mingw1310_64/bin/g++.exe', 'Tools/mingw1310_64/bin/gcc.exe',
            'Tools/mingw1310_64/bin/mingw32-make.exe', 'Tools/mingw1310_64/bin/windres.exe',
            'Tools/mingw1310_64/bin/libstdc++-6.dll', 'Tools/mingw1310_64/bin/libwinpthread-1.dll',
            'Tools/mingw1310_64/bin/libgcc_s_seh-1.dll', 'Tools/mingw1310_64/lib/gcc/x86_64-w64-mingw32/13.1.0/libgcc.a'
        )
    }
)

function Test-StudioDependency([string]$Folder, [hashtable]$Package) {
    foreach ($relative in $Package.Required) {
        if (-not (Test-Path -LiteralPath (Join-Path $Folder $relative) -PathType Leaf)) { return $false }
    }
    if ($Package.Name -eq 'qtbase') {
        return (Get-Item -LiteralPath (Join-Path $Folder 'bin/Qt6Core.dll')).VersionInfo.FileVersion -eq '6.8.3.0'
    }
    return $true
}

function Assert-StudioDigest([string]$Archive, [hashtable]$Package) {
    if ((Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash -ne $Package.Hash) {
        throw "SHA256 mismatch. Refusing to extract $Archive"
    }
}

foreach ($folder in @($build, $deps)) {
    if (Test-Path -LiteralPath $folder) {
        if ((Get-Item -LiteralPath $folder -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Expected a local directory, found a link at $folder"
        }
    }
}

foreach ($package in $packages) {
    $name = $package.Name
    if (Test-StudioDependency $deps $package) {
        Write-Output "$name already available"
        continue
    }
    foreach ($entry in $package.Folders) {
        if (Test-Path -LiteralPath (Join-Path $deps $entry)) {
            throw "Incomplete or different $name installation. Refusing to overwrite $deps\$entry"
        }
    }
    $extractor = (Get-Command 7z.exe -CommandType Application).Source
    [void][IO.Directory]::CreateDirectory($deps)
    $archive = Join-Path $deps "$name.7z"
    if (Test-Path -LiteralPath $archive) {
        Assert-StudioDigest $archive $package
    } else {
        $temporary = Join-Path $deps "$name-$([guid]::NewGuid()).part"
        & curl.exe --disable --fail --location --proto '=https' --proto-redir '=https' --retry 2 --output $temporary $package.Url
        if ($LASTEXITCODE -ne 0) { throw "Download failed for $name (curl $LASTEXITCODE)" }
        Assert-StudioDigest $temporary $package
        [IO.File]::Move($temporary, $archive)
    }
    # Unpack in isolation. A failed extraction must not leave a half-populated Qt bin or Tools.
    $stage = Join-Path $build "native-validation-$name-$([guid]::NewGuid())"
    & $extractor x -y "-o$stage" $archive
    if ($LASTEXITCODE -ne 0 -or -not (Test-StudioDependency $stage $package)) {
        throw "Invalid extraction in $stage"
    }
    foreach ($entry in $package.Folders) {
        # Both parents are absolute paths under the repository build directory.
        # Directory.Move also refuses a destination created concurrently.
        $source = Join-Path $stage $entry
        $target = Join-Path $deps $entry
        if ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($source)) -ne $stage -or
            [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($target)) -ne $deps) {
            throw 'Invalid toolchain destination'
        }
        [IO.Directory]::Move($source, $target)
    }
    [IO.Directory]::Delete($stage, $false)
    Write-Output "$name installed"
}
Write-Output "Qt 6.8.3 and MinGW 13.1.0 ready in $deps"
