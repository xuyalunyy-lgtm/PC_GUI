#requires -Version 7.2
# Reuse the CTest exporter fixture. Keep the expected scenes independent so a
# generator bug (such as applying canvasVisible to firmware) cannot mask itself.
[CmdletBinding()]
param(
    [string]$ExporterDirectory,
    [ValidateSet('offscreen', 'windows')][string]$Platform = 'offscreen'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$native = Split-Path -Parent $PSScriptRoot
$root = Split-Path -Parent $native
$build = Join-Path $root 'build'
$qt = Join-Path $root 'runtime/native-deps'
$mingw = Join-Path $qt 'Tools/mingw1310_64/bin'
$output = Join-Path $build $(if ($Platform -eq 'windows') { 'native-export-controls-windows' } else { 'native-export-controls' })
if (!$ExporterDirectory) { $ExporterDirectory = Join-Path $build 'native-studio/export' }

function New-PreviewItem($Id, $Type, $X, $Y, $Width, $Height, $Text = '', $Overrides = @{}) {
    $item = @{
        id=$Id; type=$Type; x=$X; y=$Y; w=$Width; h=$Height; text=$Text
        opacity=255; visible=$true; fontSize=16; radius=0; bg='#ffffff'; fg='#18283d'
    }
    foreach ($key in $Overrides.Keys) { $item[$key] = $Overrides[$key] }
    return $item
}

# Expected first frames of example() + catalog() in tests/firmware/exporter_test.cpp.
# "index" and "INDEX" both occur in the exported fixture.
$pages = [Collections.Specialized.OrderedDictionary]::new([StringComparer]::Ordinal)
$pages['home'] = @(
    New-PreviewItem current label 0 0 200 25 '温度 "A" \ 36 °C'
    New-PreviewItem badge box 0 30 100 20 '' @{bg='#123456'}
    New-PreviewItem push button 0 55 280 32
)
$pages['detail'] = @(
    New-PreviewItem warning box 0 0 140 25 '高温告警' @{visible=$false}
    New-PreviewItem ack button 0 65 80 30 '确认' @{fontSize=22}
    New-PreviewItem back button 0 120 80 30
    New-PreviewItem door box 0 150 80 30 '' @{visible=$false}
)
$pages['more'] = @()
$kinds = 'image line led bar slider arc switch checkbox dropdown roller textarea spinbox spinner keyboard list table chart tabview tileview spangroup scale meter'
foreach ($kind in $kinds.Split(' ')) {
    $props = @{bg='#e0e0e0'; fg='#0080ff'; value=1}
    switch ($kind) {
        { $_ -in 'led','bar','slider','arc','spinbox','scale','meter' } {
            $props.min = -50; $props.max = 80; $props.value = 38
        }
        { $_ -in 'dropdown','roller','list','tabview','tileview' } { $props.text = "A`nB`nC" }
        { $_ -in 'checkbox','spangroup','textarea' } { $props.text = 'Active' }
        'table' { $props.text = "A`tB`n1`t2" }
        'chart' { $props.text = '20,40,30,50' }
        'image' { $props.w = 2; $props.h = 1; $props.pixels = '/wAA/wD/AIA=' }
        'keyboard' { $props.inputIndex = 1 }
    }
    $pages["sample_$kind"] = @(
        New-PreviewItem example $kind 8 10 220 100 '' $props
        if ($kind -eq 'image') { New-PreviewItem duplicate image 12 10 2 1 '' $props }
        if ($kind -eq 'keyboard') {
            New-PreviewItem input textarea 8 125 220 40 '' @{fontSize=17}
            New-PreviewItem unbound keyboard 8 10 220 100 '' @{visible=$false;value=1;inputIndex=-1}
        }
    )
}
$pages['sample_component'] = @(
    New-PreviewItem status box 0 0 160 36
    New-PreviewItem 'status/bar' bar 4 4 60 18 '' @{value=30}
    New-PreviewItem 'status/ack' button 70 4 60 18
)
foreach ($id in 'index', 'index_2', 'INDEX', 'stack', 'count', 'invalid') {
    $pages[$id] = @()
}

$requests = @(
    '{"op":"hello","session":"catalog","seq":1,"revision":1,"page":"home"}'
    $seq = 1
    foreach ($name in $pages.Keys) {
        $seq++
        @{
            op='render'; session='catalog'; revision=1; seq=$seq; page=$name
            width=320; height=240; bg='#ffffff'; widgets=$pages[$name]
            fontPath=(Join-Path $root 'fonts/SourceHanSansSC-Regular.otf')
        } | ConvertTo-Json -Depth 5 -Compress
    }
)

function Compare-ControlFrames([string]$Version, [string]$Tag, [string]$Archive) {
    $work = Join-Path $output $Version
    $ui = Join-Path $work 'firmware'
    $runner = Join-Path $work 'capture.exe'
    $worker = Join-Path $build "native-preview-qt$Tag/preview$Tag.exe"
    $header = Get-Content -LiteralPath "$ui/studio_ui.h" -Raw
    if ($header -notmatch '(?m)^#define STUDIO_PAGE_COUNT (\d+)' -or [int]$Matches[1] -ne $pages.psbase.Count) {
        throw "$Version fixture page count changed. Update the expected scenes."
    }
    $flags = @('-O1','-municode','-DLV_CONF_INCLUDE_SIMPLE','-DLV_LVGL_H_INCLUDE_SIMPLE','-DLV_KCONFIG_IGNORE')
    if ($Tag -eq '84') { $flags += '-DPREVIEW_LVGL8=1' }
    & "$root/runtime/toolchain/cmake-4.4.3/bin/cmake.exe" "-DCC=$mingw/gcc.exe" "-DOPTIONS=$($flags -join ';')" `
        "-DCONFIG=$native/firmware" "-DLVGL_DIR=$root/runtime/lvgl-$Version" "-DLAYOUT=$ui" `
        "-DCHECK=$native/firmware/hosts/verify_main.c" "-DARCHIVE=$build/native-preview-qt$Tag/$Archive" `
        "-DRUNNER=$runner" -P "$native/tests/firmware/compile.cmake"
    if ($LASTEXITCODE) { throw "$Version capture build failed ($LASTEXITCODE)" }

    $responses = @($requests | & $worker)
    if ($LASTEXITCODE -or $responses.Count -ne $requests.Count) { throw "$Version preview protocol failed" }
    $hello = $responses[0] | ConvertFrom-Json
    if (!$hello.ok -or $hello.version -ne $Version -or $hello.depth -ne 16) { throw "$Version preview ABI mismatch" }
    $index = 0
    $frame = Join-Path $work 'firmware.rgba'
    foreach ($name in $pages.Keys) {
        $reply = $responses[$index + 1] | ConvertFrom-Json
        if (!$reply.ok -or $reply.page -cne $name -or $reply.seq -ne $index + 2) {
            throw "$Version preview rejected $name or returned a stale frame"
        }
        & $runner $frame - - - $index
        if ($LASTEXITCODE) { throw "$Version capture failed on $name ($LASTEXITCODE)" }
        $actual = [IO.File]::ReadAllBytes($frame)
        if ($actual.Length -ne 320 * 240 * 4) { throw "$Version invalid frame size for $name" }
        if (![String]::Equals([Convert]::ToBase64String($actual), $reply.rgba, [StringComparison]::Ordinal)) {
            $expected = [Convert]::FromBase64String($reply.rgba)
            [IO.File]::WriteAllBytes("$work/preview.rgba", $expected)
            if ($expected.Length -ne $actual.Length) { throw "$Version invalid preview size for $name" }
            $offset = 0
            while ($expected[$offset] -eq $actual[$offset]) { $offset++ }
            $pixel = $offset -shr 2
            throw "$Version page $index ($name) differs at ($($pixel % 320),$([math]::Floor($pixel / 320))). Frames in $work"
        }
        $index++
    }
    Write-Output "LVGL $Version  $index/$($pages.psbase.Count) RGBA frames identical"
}

$saved = @{}
foreach ($key in 'PATH','QT_PLUGIN_PATH','QT_QPA_PLATFORM','QT_QPA_PLATFORM_PLUGIN_PATH','QT_QPA_FONTDIR') {
    $saved[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
}
try {
    $OutputEncoding = [Text.UTF8Encoding]::new($false)
    $env:PATH = "$mingw;$qt/bin;$env:PATH"
    $env:QT_PLUGIN_PATH = "$qt/plugins"
    $env:QT_QPA_PLATFORM_PLUGIN_PATH = "$qt/plugins/platforms"
    $env:QT_QPA_FONTDIR = "$root/fonts"
    $env:QT_QPA_PLATFORM = $Platform
    & "$ExporterDirectory/studio_export_test.exe" $output
    if ($LASTEXITCODE) { throw "Fixture export failed ($LASTEXITCODE)" }
    Compare-ControlFrames '8.4.0' '84' 'lib/liblvgl.a'
    Compare-ControlFrames '9.5.0' '95' 'lvgl/lib/liblvgl.a'
} finally {
    foreach ($key in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($key, $saved[$key], 'Process')
    }
}
