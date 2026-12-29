# Stage the C compiler used by firmwareBuild() for the standalone Windows editor.
# The layout and dependency set match the MinGW archive pinned in bootstrap-qt.ps1.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$Destination
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = (Get-Item -LiteralPath $Source -Force).FullName
$out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination)
if ($out.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase) -or $out -eq $root) {
    throw 'Stage the compiler outside the source toolchain.'
}
if (Test-Path -LiteralPath $out) {
    $dir = Get-Item -LiteralPath $out -Force
    if (!$dir.PSIsContainer -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        (Get-ChildItem -LiteralPath $out -Force | Select-Object -First 1)) {
        throw "Expected an empty compiler destination: $out"
    }
}

$target = 'x86_64-w64-mingw32'
$gcc = "gcc/$target/13.1.0"
$files = @(
    'bin/gcc.exe', 'bin/as.exe', 'bin/ld.exe', 'bin/libwinpthread-1.dll'
    # GCC invokes collect2 with the plugin even for ordinary non-LTO links.
    "libexec/$gcc/cc1.exe", "libexec/$gcc/collect2.exe",
    "libexec/$gcc/liblto_plugin.dll", "libexec/$gcc/lto-wrapper.exe"
    "lib/$gcc/crtbegin.o", "lib/$gcc/crtend.o", "lib/$gcc/libgcc.a", "lib/$gcc/libgcc_eh.a"
    # Both main (simulator) and wmain (verification) use the default CRT libraries.
    "$target/lib/crt2.o", "$target/lib/crt2u.o"
    foreach ($name in @('mingw32','moldname','mingwex','msvcrt','kernel32','pthread',
                        'advapi32','shell32','user32','iconv')) {
        "$target/lib/lib$name.a"
    }
    # gcc -H on both LVGL versions, generated modules and desktop entry points.
    foreach ($name in @('limits','mm_malloc','stdarg','stdbool','stddef','stdint','syslimits')) {
        "lib/$gcc/include/$name.h"
    }
    "$target/include/swprintf.inl"
    foreach ($name in @('_mingw','_mingw_mac','_mingw_off_t','_mingw_secapi','_mingw_stat64',
                        '_mingw_stdarg','corecrt','corecrt_stdio_config','corecrt_wstdlib',
                        'crtdefs','errno','fcntl','inttypes','io','limits','malloc','sdks/_mingw_ddk',
                        'sec_api/stdio_s','sec_api/stdlib_s','sec_api/string_s','sec_api/wchar_s',
                        'stdarg','stddef','stdint','stdio','stdlib','string','vadefs','wchar')) {
        "$target/include/$name.h"
    }
    foreach ($name in @('binutils','gcc','mingw-w64','winpthreads','libiconv','gmp','mpfr',
                        'mpc','isl','zlib','bzip2','xz','libffi','mingw-libgnurx')) {
        $notices = @(Get-ChildItem -LiteralPath "$root/licenses/$name" -File)
        if (!$notices.Count) { throw "Missing license files for $name" }
        foreach ($notice in $notices) { "licenses/$name/$($notice.Name)" }
    }
)

foreach ($relative in $files) {
    $item = Get-Item -LiteralPath (Join-Path $root $relative) -Force
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or !$item.Length) {
        throw "Invalid compiler input: $relative"
    }
}
foreach ($relative in $files) {
    $file = Join-Path $out $relative
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($file))
    [IO.File]::Copy((Join-Path $root $relative), $file)
}
