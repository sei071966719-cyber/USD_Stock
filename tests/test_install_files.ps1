# Install-SpuFiles (install.ps1) regression test. External review 2026-12-17 No.3.
# Runs only the file-copy function in a throw-away folder under %TEMP% (no DCC is registered).
#   powershell -NoProfile -ExecutionPolicy Bypass -File tests\test_install_files.ps1
$ErrorActionPreference = 'Stop'
$installer = Join-Path (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)) 'install.ps1'
$text = [IO.File]::ReadAllText($installer)
$m = [regex]::Match($text, '(?ms)^function Install-SpuFiles\(\$dst\) \{.*?^\}')
if (-not $m.Success) { throw 'Install-SpuFiles not found' }
. ([scriptblock]::Create($m.Value))
$dirs = 'stock_paste_usd', 'maya', 'max', 'blender', 'houdini', 'nuke', 'painter', 'unreal', 'unity'
$work = Join-Path $env:TEMP ('spu_install_test_' + [guid]::NewGuid().ToString('N'))

function New-Dist($p, $tag) {
    foreach ($d in $dirs) {
        New-Item -ItemType Directory -Force (Join-Path $p $d) | Out-Null
        Set-Content -Encoding ascii (Join-Path $p "$d\marker.txt") $tag
    }
}
function Get-Count($p) { return @(Get-ChildItem -Recurse -File $p -Filter marker.txt -ErrorAction SilentlyContinue).Count }
$n = 0
try {
    # 1) installer runs from the install folder: nothing is deleted
    $a = Join-Path $work 'a\StockPasteUSD'; New-Dist $a 'new'
    $src = $a
    Install-SpuFiles $a
    if ((Get-Count $a) -ne 9) { throw 'same folder: source files were deleted' }
    $n++

    # 2) normal install to another folder replaces the old files
    $b = Join-Path $work 'b\StockPasteUSD'; New-Dist $b 'old'
    Install-SpuFiles $b
    if ((Get-Count $b) -ne 9) { throw 'normal: files missing' }
    if ((Get-Content (Join-Path $b 'maya\marker.txt')) -ne 'new') { throw 'normal: old files were kept' }
    $n++

    # 3) installer folder inside a folder that would be replaced: refuse before deleting anything
    $c = Join-Path $work 'c\StockPasteUSD'; New-Dist $c 'old'
    $inner = Join-Path $c 'unity\dist'; New-Dist $inner 'new'
    $src = $inner
    $failed = $false
    try { Install-SpuFiles $c } catch { $failed = $true }
    if (-not $failed) { throw 'inside: no error' }
    if ((Get-Count $inner) -ne 9) { throw 'inside: source files were deleted' }
    $n++
    Write-Host "$n tests passed"
} finally {
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}
