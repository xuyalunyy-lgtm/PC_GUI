# Materialize the exact LVGL ABI used by the preview workers alongside the IDE.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Destination)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$native = Split-Path -Parent $PSScriptRoot
$root = Split-Path -Parent $native
$deps = Join-Path $root 'runtime/native-deps'
$sdk = [IO.Path]::GetFullPath($Destination)
if (Test-Path -LiteralPath $sdk) { throw "SDK destination already exists: $sdk" }

function Copy-SdkFile([string]$Source, [string]$Relative) {
    $to = Join-Path $sdk $Relative
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($to))
    [IO.File]::Copy($Source, $to)
}

& "$PSScriptRoot/stage-compiler.ps1" -Source "$deps/Tools/mingw1310_64" -Destination "$sdk/mingw"
Copy-SdkFile "$native/firmware/lv_conf.h" 'studio/lv_conf.h'
Copy-SdkFile "$native/firmware/hosts/list_scroll.h" 'studio/list_scroll.h'
Copy-SdkFile "$native/firmware/hosts/sample_rows.h" 'studio/sample_rows.h'
Copy-SdkFile "$native/firmware/hosts/simulator_main.c" 'studio/simulator_main.c'
Copy-SdkFile "$native/firmware/hosts/verify_main.c" 'studio/verify_main.c'
$archives = [ordered]@{
    '8.4.0' = 'native-preview-qt84/lib/liblvgl.a'
    '9.5.0' = 'native-preview-qt95/lvgl/lib/liblvgl.a'
}
foreach ($version in $archives.Keys) {
    $name = "lvgl-$version"
    $source = Join-Path $root "runtime/$name"
    Copy-SdkFile "$root/build/$($archives[$version])" "$name/liblvgl.a"
    Copy-SdkFile "$source/LICENCE.txt" "$name/LICENCE.txt"
    Copy-SdkFile "$source/lvgl.h" "$name/lvgl.h"
    if ($version -eq '9.5.0') {
        foreach ($file in @('lv_version.h', 'lvgl_private.h', 'COPYRIGHTS.md')) {
            Copy-SdkFile "$source/$file" "$name/$file"
        }
    }
    foreach ($file in Get-ChildItem -LiteralPath "$source/src" -Filter '*.h' -Recurse -File) {
        $relative = [IO.Path]::GetRelativePath($source, $file.FullName)
        Copy-SdkFile $file.FullName "$name/$relative"
    }
}
