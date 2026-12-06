# Stock Paste USD uninstaller (Windows). Removes what install.ps1 added. Stocks (the saved data) are NOT deleted.
# Messages are ASCII on purpose (avoids code page problems).
#   uninstall.ps1                                  remove from every DCC and delete the program files
#   uninstall.ps1 -Targets "maya:2025,nuke"        remove only from these (keys from install.ps1 -List)
#   uninstall.ps1 -KeepFiles                       do not delete the program files
#   uninstall.ps1 -InstallDir "D:\Tools\StockPasteUSD"   also delete this program files folder (must be named StockPasteUSD)
param([string]$Targets = '', [string]$InstallDir = '', [switch]$KeepFiles, [switch]$Progress)
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $here 'spu_common.ps1')
$utf8 = New-Object Text.UTF8Encoding($false)
$docs = $spuDocs

$all = -not $Targets.Trim()
$sel = @($Targets.Split(',') | ForEach-Object { $_.Trim().ToLower() } | Where-Object { $_ })
function Test-Want($key) { return ($all -or ($sel -contains $key)) }
function Get-WantVersions($dcc) {
    if ($all -or ($sel -contains $dcc)) { return @('*') }
    return @($sel | Where-Object { $_.StartsWith($dcc + ':') } | ForEach-Object { $_.Substring($dcc.Length + 1) })
}
function Test-WantVersion($wanted, $name) {
    if ($wanted -contains '*') { return $true }
    foreach ($w in $wanted) { if ($name -match ('^(houdini)?' + [regex]::Escape($w) + '(\b|$)')) { return $true } }
    return $false
}
$step = 0
function Write-Step($name) {
    $script:step++
    if ($Progress) { Write-Host ("@@PROGRESS {0} 8 {1}" -f $script:step, $name) }
}
function Remove-IfExists($path, $label) {
    if (Test-Path $path) {
        try { Remove-Item -Recurse -Force $path; Write-Host ("{0,-16}: removed {1}" -f $label, $path) }
        catch { Write-Host ("{0,-16}: could not remove {1} ({2})" -f $label, $path, $_.Exception.Message) }
    }
}

# Maya: module file (shared one, and the per-version ones written when only some versions were selected)
Write-Step 'maya'
$mayaWant = @(Get-WantVersions 'maya')
foreach ($mayaDir in Get-SpuMayaAppDirs) {
    $shared = Join-Path $mayaDir 'modules\stockPasteUSD.mod'
    if ($mayaWant -contains '*') {
        Remove-IfExists $shared 'Maya'
        Get-ChildItem $mayaDir -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^20\d\d$' } | ForEach-Object {
            Remove-IfExists (Join-Path $_.FullName 'modules\stockPasteUSD.mod') 'Maya'
        }
    } elseif ($mayaWant.Count) {
        if (Test-Path $shared) {
            # the shared file loads it in every version: keep it only for the versions that stay
            foreach ($v in Get-SpuMayaVersions | Where-Object { $mayaWant -notcontains $_ }) {
                $m2 = Join-Path $mayaDir "$v\modules"
                New-Item -ItemType Directory -Force -Path $m2 | Out-Null
                Copy-Item -Force $shared (Join-Path $m2 'stockPasteUSD.mod')
            }
            Remove-IfExists $shared 'Maya'
        }
        foreach ($v in $mayaWant) { Remove-IfExists (Join-Path $mayaDir "$v\modules\stockPasteUSD.mod") "Maya $v" }
    }
}
# 3ds Max: startup script in every profile
Write-Step 'max'
$maxWant = @(Get-WantVersions 'max')
Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Autodesk\3dsMax') -Directory -ErrorAction SilentlyContinue | Where-Object { $maxWant.Count -and (Test-WantVersion $maxWant $_.Name) } | ForEach-Object {
    Get-ChildItem $_.FullName -Directory -ErrorAction SilentlyContinue | ForEach-Object {
        Remove-IfExists (Join-Path $_.FullName 'scripts\startup\stockPasteUSD_startup.ms') '3ds Max'
    }
}
# Blender: add-on stub in every version
Write-Step 'blender'
$blWant = @(Get-WantVersions 'blender')
Get-ChildItem (Join-Path $env:APPDATA 'Blender Foundation\Blender') -Directory -ErrorAction SilentlyContinue | Where-Object { $blWant.Count -and (Test-WantVersion $blWant $_.Name) } | ForEach-Object {
    Remove-IfExists (Join-Path $_.FullName 'scripts\addons\stock_paste_usd_addon') 'Blender'
}
if ($blWant -contains '*') { foreach ($d in Get-SpuBlenderExtraAddonDirs) { Remove-IfExists (Join-Path $d 'stock_paste_usd_addon') 'Blender' } }
# Houdini: package file
Write-Step 'houdini'
$houWant = @(Get-WantVersions 'houdini')
$houDirs = @()
foreach ($b in Get-SpuHoudiniBases) { $houDirs += @(Get-ChildItem $b -Directory -Filter 'houdini*' -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^houdini(\d+\.\d+)$' } | ForEach-Object { $_.FullName }) }
if ($env:HOUDINI_USER_PREF_DIR) { foreach ($v in Get-SpuHoudiniVersions) { $houDirs += $env:HOUDINI_USER_PREF_DIR.Replace('__HVER__', $v) } }
foreach ($d in $houDirs | Select-Object -Unique) {
    $hv = ''
    if ((Split-Path -Leaf $d) -match '(\d+\.\d+)') { $hv = $Matches[1] }
    if ($houWant.Count -and (($houWant -contains '*') -or ($houWant -contains $hv))) { Remove-IfExists (Join-Path $d 'packages\stock_paste_usd.json') 'Houdini' }
}
# Nuke: the one line in ~/.nuke/menu.py
Write-Step 'nuke'
foreach ($nd in Get-SpuNukeDirs) {
    $menu = Join-Path $nd 'menu.py'
    if ((Test-Want 'nuke') -and (Test-Path $menu)) {
        $lines = [IO.File]::ReadAllLines($menu)
        $keep = @($lines | Where-Object { $_ -notmatch '# Stock Paste USD' })
        if ($keep.Count -ne $lines.Count) {
            # also drop the empty lines the installer added before its line
            $n = $keep.Count
            while ($n -gt 0 -and -not $keep[$n - 1].Trim()) { $n-- }
            $keep = @($keep | Select-Object -First $n)
            [IO.File]::WriteAllText($menu, (($keep -join "`r`n") + "`r`n"), $utf8)
            Write-Host "Nuke            : removed the line from $menu"
        }
    }
}
# Substance 3D Painter: startup script
Write-Step 'painter'
if (Test-Want 'painter') {
    foreach ($d in Get-SpuPainterPythonDirs) { Remove-IfExists (Join-Path $d 'startup\stock_paste_usd_painter.py') 'Painter' }
}
# Unreal: UE_PYTHONPATH entry
Write-Step 'unreal'
$cur = [Environment]::GetEnvironmentVariable('UE_PYTHONPATH', 'User')
if ((Test-Want 'unreal') -and $cur -and $cur -match 'StockPasteUSD') {
    $parts = @($cur.Split(';') | Where-Object { $_ -and ($_ -notmatch 'StockPasteUSD') })
    if ($env:SPU_INSTALL_TEST) {
        Write-Host "Unreal Engine   : (test) UE_PYTHONPATH would become: $($parts -join ';')"
    } elseif ($parts.Count) {
        [Environment]::SetEnvironmentVariable('UE_PYTHONPATH', ($parts -join ';'), 'User')
        Write-Host "Unreal Engine   : removed from UE_PYTHONPATH"
    } else {
        [Environment]::SetEnvironmentVariable('UE_PYTHONPATH', $null, 'User')
        Write-Host "Unreal Engine   : removed UE_PYTHONPATH"
    }
}
# Program files
Write-Step 'files'
if ($KeepFiles) {
    Write-Host "Program files   : kept"
} else {
    $homes = @()
    $homes += @(Get-SpuHomeCandidates)
    if ($InstallDir) {
        $d = $InstallDir.Trim().Trim('"').TrimEnd('\', '/')
        if (-not (Test-SpuSafeHome $d)) { $d = Join-Path $d 'StockPasteUSD' }   # same rule as install.ps1
        if ((Test-SpuSafeHome $d) -and (Test-Path (Join-Path $d 'stock_paste_usd'))) { $homes += $d }
        else { Write-Host "Program files   : not removed (not a Stock Paste USD folder): $d" }
    }
    foreach ($h in $homes | Select-Object -Unique) {
        if ((Test-SpuSafeHome $h) -and (Test-Path (Join-Path $h 'stock_paste_usd'))) { Remove-IfExists $h 'Program files' }
    }
}
Write-Host ""
Write-Host "Unity: remove Assets/Editor/StockPasteUSD from each project (and Packages/com.unity.importer.usd.stockpaste if present)."
Write-Host "Your stocks were NOT deleted (default: %USERPROFILE%\stock_paste_usd, or the folder set in the window)."
Write-Host "Done. Restart the applications."
