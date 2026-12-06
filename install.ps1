# Stock Paste USD installer (Windows). Messages are ASCII on purpose (avoids code page problems).
#   install.ps1                      install for every DCC found (same as install.bat)
#   install.ps1 -List                print the DCCs found ("ITEM|key|label|found"), change nothing
#   install.ps1 -Targets "maya:2025,blender:5.2,nuke"   install only for these (keys from -List)
#   install.ps1 -InstallDir "D:\Tools\StockPasteUSD"     program files folder (default: ProgramData, or LOCALAPPDATA)
param([string]$Targets = '', [string]$InstallDir = '', [switch]$List, [switch]$Progress)
$ErrorActionPreference = 'Stop'
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $src 'spu_common.ps1')
$utf8 = New-Object Text.UTF8Encoding($false)
$utf8bom = New-Object Text.UTF8Encoding($true)
# Documents folder (OneDrive / localized names are resolved by Windows). SPU_DOCUMENTS overrides it (used for tests).
$docs = $spuDocs
$progFiles = $spuProgFiles

if ($List) {
    foreach ($it in Get-SpuItems) { Write-Output ("ITEM|{0}|{1}|{2}" -f $it.Key, $it.Label, [int]$it.Found) }
    exit 0
}

$all = -not $Targets.Trim()
$sel = @($Targets.Split(',') | ForEach-Object { $_.Trim().ToLower() } | Where-Object { $_ })
function Test-Want($key) { return ($all -or ($sel -contains $key)) }
function Get-WantVersions($dcc) {
    # selected versions of one DCC ('*' = all, also when the bare name "maya" is given)
    if ($all -or ($sel -contains $dcc)) { return @('*') }
    return @($sel | Where-Object { $_.StartsWith($dcc + ':') } | ForEach-Object { $_.Substring($dcc.Length + 1) })
}
function Test-WantVersion($wanted, $name) {
    # $name: a folder name that starts with the version ("2026 - 64bit", "5.2", "houdini21.0")
    if ($wanted -contains '*') { return $true }
    foreach ($w in $wanted) { if ($name -match ('^(houdini)?' + [regex]::Escape($w) + '(\b|$)')) { return $true } }
    return $false
}
$step = 0
function Write-Step($name) {
    $script:step++
    if ($Progress) { Write-Host ("@@PROGRESS {0} 8 {1}" -f $script:step, $name) }
}

# 1) Program files go to an ASCII-only folder. Maya cannot load Python plug-ins from a path that
#    contains non-ASCII characters (e.g. a localized "Documents" folder).
Write-Step 'files'
if ($InstallDir) {
    $dst = $InstallDir.Trim().Trim('"').TrimEnd('\', '/')
    if (-not (Test-SpuSafeHome $dst)) { $dst = Join-Path $dst 'StockPasteUSD' }
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
} else {
    $dst = Join-Path $env:ProgramData 'StockPasteUSD'
    try {
        New-Item -ItemType Directory -Force -Path $dst | Out-Null
        $probe = Join-Path $dst '.write_test'
        Set-Content -Path $probe -Value 'x'
        Remove-Item -Force $probe
    } catch {
        $dst = Join-Path $env:LOCALAPPDATA 'StockPasteUSD'
        New-Item -ItemType Directory -Force -Path $dst | Out-Null
    }
}
if ($dst -notmatch '^[\x20-\x7E]+$') {
    Write-Warning "Install folder contains non-ASCII characters: $dst  (Maya may fail to load the plug-in)"
}
foreach ($d in 'stock_paste_usd', 'maya', 'max', 'blender', 'houdini', 'nuke', 'painter', 'unreal', 'unity') {
    $to = Join-Path $dst $d
    if (Test-Path $to) { Remove-Item -Recurse -Force $to }
    Copy-Item -Recurse -Force (Join-Path $src $d) $to
}
Get-ChildItem $dst -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
foreach ($f in 'README.md', 'LICENSE') {
    if (Test-Path (Join-Path $src $f)) { Copy-Item -Force (Join-Path $src $f) (Join-Path $dst $f) }
}
$dstFwd = $dst -replace '\\', '/'
Write-Host "Installed files : $dst"

# 2) Maya: module file (the module's userSetup.py loads the plug-in at startup).
#    Every version found -> one shared file in Documents\maya\modules; some versions -> Documents\maya\<ver>\modules.
Write-Step 'maya'
$mayaDir = Join-Path $docs 'maya'
$mayaWant = @(Get-WantVersions 'maya')
$mayaAll = @(Get-SpuMayaVersions)
$mayaInstalled = @(Get-ChildItem (Join-Path $progFiles 'Autodesk') -Directory -Filter 'Maya20*' -ErrorAction SilentlyContinue).Count -gt 0
$modLine = "+ StockPasteUSD 3.0.0 $dstFwd/maya`r`n"
$mayaShared = ($mayaWant -contains '*') -or ($mayaAll.Count -gt 0 -and @($mayaAll | Where-Object { $mayaWant -notcontains $_ }).Count -eq 0)
if ($mayaWant.Count -eq 0) {
    Write-Host "Maya            : not selected (skipped)"
} elseif ($mayaShared -and ((Test-Path $mayaDir) -or $mayaInstalled)) {
    # Maya has never been started on this PC: the module folder can be created beforehand (Maya reads it on first start)
    $mod = Join-Path $mayaDir 'modules'
    New-Item -ItemType Directory -Force -Path $mod | Out-Null
    [IO.File]::WriteAllText((Join-Path $mod 'stockPasteUSD.mod'), $modLine, $utf8)
    foreach ($v in $mayaAll) {
        $per = Join-Path $mayaDir "$v\modules\stockPasteUSD.mod"
        if (Test-Path $per) { Remove-Item -Force $per -ErrorAction SilentlyContinue }   # the shared file covers it
    }
    Write-Host "Maya            : module registered ($mod\stockPasteUSD.mod)"
} elseif (-not $mayaShared) {
    $shared = Join-Path $mayaDir 'modules\stockPasteUSD.mod'
    if (Test-Path $shared) {
        # the shared file would load it in every version: keep it for the versions that are not selected now
        foreach ($v in $mayaAll | Where-Object { $mayaWant -notcontains $_ }) {
            $m2 = Join-Path $mayaDir "$v\modules"
            New-Item -ItemType Directory -Force -Path $m2 | Out-Null
            Copy-Item -Force $shared (Join-Path $m2 'stockPasteUSD.mod')
        }
        Remove-Item -Force $shared
    }
    foreach ($v in $mayaWant) {
        $m2 = Join-Path $mayaDir "$v\modules"
        New-Item -ItemType Directory -Force -Path $m2 | Out-Null
        [IO.File]::WriteAllText((Join-Path $m2 'stockPasteUSD.mod'), $modLine, $utf8)
        Write-Host "Maya $v       : module registered ($m2\stockPasteUSD.mod)"
    }
} else {
    Write-Host "Maya            : not found (skipped)"
}
if ($mayaWant.Count) {
    Get-ChildItem $mayaDir -Directory -ErrorAction SilentlyContinue | ForEach-Object {
        $old = Join-Path $_.FullName 'plug-ins\stockPasteUSD.py'
        if (Test-Path $old) { Remove-Item -Force $old -ErrorAction SilentlyContinue }
    }
    Get-ChildItem (Join-Path $progFiles 'Autodesk') -Directory -Filter 'Maya*' -ErrorAction SilentlyContinue | ForEach-Object {
        $old = Join-Path $_.FullName 'bin\plug-ins\stockPasteUSD.py'
        if (Test-Path $old) {
            try { Remove-Item -Force $old; Write-Host "Maya            : removed old v1 file $old" }
            catch { Write-Host "NOTE: old v1 file needs manual removal (admin rights): $old" }
        }
    }
}

# 3) 3ds Max: startup script for every installed version / language
Write-Step 'max'
$maxRoot = Join-Path $env:LOCALAPPDATA 'Autodesk\3dsMax'
$maxWant = @(Get-WantVersions 'max')
$maxCount = 0
if ($maxWant.Count -and (Test-Path $maxRoot)) {
    $template = [IO.File]::ReadAllText((Join-Path $dst 'max\stockPasteUSD_startup.ms'), $utf8)
    Get-ChildItem $maxRoot -Directory | Where-Object { Test-WantVersion $maxWant $_.Name } | ForEach-Object {
        Get-ChildItem $_.FullName -Directory | ForEach-Object {
            $scripts = Join-Path $_.FullName 'scripts'
            if (Test-Path $scripts) {
                $startup = Join-Path $scripts 'startup'
                New-Item -ItemType Directory -Force -Path $startup | Out-Null
                [IO.File]::WriteAllText((Join-Path $startup 'stockPasteUSD_startup.ms'), $template.Replace('@INSTALL_DIR@', $dstFwd), $utf8bom)
                $v1 = Join-Path $scripts 'StockPasteUSD'
                if (Test-Path $v1) { Remove-Item -Recurse -Force $v1 -ErrorAction SilentlyContinue }
                $maxCount++
            }
        }
    }
}
Write-Host "3ds Max         : startup script written for $maxCount profile(s)"
if ($maxWant.Count) {
    $maxInstalled = @(Get-ChildItem (Join-Path $progFiles 'Autodesk') -Directory -Filter '3ds Max 20*' -ErrorAction SilentlyContinue)
    foreach ($m in $maxInstalled) {
        $ver = ($m.Name -replace '^3ds Max ', '')
        if (-not (Test-WantVersion $maxWant $ver)) { continue }
        $prof = @(Get-ChildItem $maxRoot -Directory -Filter "$ver*" -ErrorAction SilentlyContinue)
        if ($prof.Count -eq 0) {
            Write-Host "NOTE: 3ds Max $ver has not been started yet on this PC (its user folder does not exist)."
            Write-Host "      Start 3ds Max $ver once, close it, then run the installer again."
        }
    }
}

# 4) Blender: add-on stub for every installed version (enable it in Preferences > Add-ons)
Write-Step 'blender'
$blRoot = Join-Path $env:APPDATA 'Blender Foundation\Blender'
$blWant = @(Get-WantVersions 'blender')
$blCount = 0
$blTemplate = Join-Path $dst 'blender\stock_paste_usd_addon\__init__.py'
if ($blWant.Count) {
    # Installed Blender versions (e.g. "C:\Program Files\Blender Foundation\Blender 5.2\5.2"): prepare their user
    # script folder even if that version has never been started (Blender reads it on first start)
    Get-ChildItem (Join-Path $progFiles 'Blender Foundation') -Directory -ErrorAction SilentlyContinue | ForEach-Object {
        Get-ChildItem $_.FullName -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^\d+\.\d+$' -and (Test-WantVersion $blWant $_.Name) } | ForEach-Object {
            New-Item -ItemType Directory -Force -Path (Join-Path $blRoot ($_.Name + '\scripts\addons')) | Out-Null
        }
    }
    if ((Test-Path $blRoot) -and (Test-Path $blTemplate)) {
        $py = [IO.File]::ReadAllText($blTemplate, $utf8).Replace('@INSTALL_DIR@', $dstFwd)
        Get-ChildItem $blRoot -Directory | Where-Object { Test-WantVersion $blWant $_.Name } | ForEach-Object {
            $addon = Join-Path $_.FullName 'scripts\addons\stock_paste_usd_addon'
            New-Item -ItemType Directory -Force -Path $addon | Out-Null
            [IO.File]::WriteAllText((Join-Path $addon '__init__.py'), $py, $utf8)
            $blCount++
        }
    }
}
Write-Host "Blender         : add-on written for $blCount version(s)"

# 5) Houdini: package file for every houdiniXX.X preference folder
Write-Step 'houdini'
$houWant = @(Get-WantVersions 'houdini')
$houCount = 0
if ($houWant.Count) {
    Get-ChildItem (Join-Path $progFiles 'Side Effects Software') -Directory -Filter 'Houdini *' -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.Name -match '^Houdini (\d+)\.(\d+)') {
            $hv = $Matches[1] + "." + $Matches[2]
            if (Test-WantVersion $houWant $hv) { New-Item -ItemType Directory -Force -Path (Join-Path $docs ("houdini" + $hv)) | Out-Null }
        }
    }
    Get-ChildItem $docs -Directory -Filter 'houdini*' -ErrorAction SilentlyContinue | Where-Object { Test-WantVersion $houWant $_.Name } | ForEach-Object {
        $pk = Join-Path $_.FullName 'packages'
        New-Item -ItemType Directory -Force -Path $pk | Out-Null
        $json = '{"env": [{"STOCK_PASTE_USD_HOME": "' + $dstFwd + '"}], "path": "$STOCK_PASTE_USD_HOME/houdini"}'
        [IO.File]::WriteAllText((Join-Path $pk 'stock_paste_usd.json'), $json, $utf8)
        $houCount++
    }
}
Write-Host "Houdini         : package written for $houCount version(s)"

# 6) Nuke: add one line to ~/.nuke/menu.py (only once; every Nuke version reads the same file)
Write-Step 'nuke'
$nukeDir = Join-Path $env:USERPROFILE '.nuke'
$nukeInstalled = @(Get-ChildItem $progFiles -Directory -Filter 'Nuke*' -ErrorAction SilentlyContinue).Count -gt 0
if (-not (Test-Want 'nuke')) {
    Write-Host "Nuke            : not selected (skipped)"
} else {
    if ($nukeInstalled -and -not (Test-Path $nukeDir)) { New-Item -ItemType Directory -Force -Path $nukeDir | Out-Null }
    if (Test-Path $nukeDir) {
        $menu = Join-Path $nukeDir 'menu.py'
        $line = "exec(open(r'" + $dstFwd + "/nuke/stock_paste_usd_menu.py', encoding='utf-8').read())  # Stock Paste USD"
        $cur = ''
        if (Test-Path $menu) { $cur = [IO.File]::ReadAllText($menu) }
        if ($cur -notmatch 'Stock Paste USD') {
            [IO.File]::AppendAllText($menu, "`r`n" + $line + "`r`n", $utf8)
        } elseif ($cur -notmatch [regex]::Escape($line)) {
            # installed before into another folder: point the line at the new folder
            $lines = [IO.File]::ReadAllLines($menu) | ForEach-Object { if ($_ -match '# Stock Paste USD') { $line } else { $_ } }
            [IO.File]::WriteAllText($menu, (($lines -join "`r`n") + "`r`n"), $utf8)
        }
        Write-Host "Nuke            : menu.py updated ($menu)"
    } else {
        Write-Host "Nuke            : not found (skipped)"
    }
}

# 7) Substance 3D Painter: startup script in Documents\Adobe\Adobe Substance 3D Painter\python\startup
Write-Step 'painter'
$spDocs = Join-Path $docs 'Adobe\Adobe Substance 3D Painter'
$spInstalled = @(Get-ChildItem (Join-Path $progFiles 'Adobe') -Directory -Filter 'Adobe Substance 3D Painter*' -ErrorAction SilentlyContinue).Count -gt 0
if (-not (Test-Want 'painter')) {
    Write-Host "Painter         : not selected (skipped)"
} elseif ($spInstalled -or (Test-Path $spDocs)) {
    $spStartup = Join-Path $spDocs 'python\startup'
    New-Item -ItemType Directory -Force -Path $spStartup | Out-Null
    $spPy = [IO.File]::ReadAllText((Join-Path $dst 'painter\stock_paste_usd_painter.py'), $utf8).Replace('@INSTALL_DIR@', $dst)
    [IO.File]::WriteAllText((Join-Path $spStartup 'stock_paste_usd_painter.py'), $spPy, $utf8)
    Write-Host "Painter         : startup script written ($spStartup)"
    $usdPy = Test-Path (Join-Path $progFiles 'Blender Foundation\Blender *\*\python\bin\python.exe')
    if (-not $usdPy -and -not $env:STOCK_PASTE_USD_PYTHON) {
        Write-Host "NOTE: Painter needs a Python with USD for stock / paste. Install Blender 4.x or later (free),"
        Write-Host "      or set STOCK_PASTE_USD_PYTHON to a python.exe that has the pxr module."
    }
} else {
    Write-Host "Painter         : not found (skipped)"
}

# 8) Unreal: every project loads init_unreal.py from the folders in UE_PYTHONPATH (user environment variable).
Write-Step 'unreal'
if (Test-Want 'unreal') {
    $ueDir = Join-Path $dst 'unreal\startup'
    $cur = [Environment]::GetEnvironmentVariable('UE_PYTHONPATH', 'User')
    $parts = @()
    if ($cur) { $parts = $cur.Split(';') | Where-Object { $_ -and ($_ -notmatch 'StockPasteUSD') } }
    $parts = @($parts) + $ueDir
    if ($env:SPU_INSTALL_TEST) {
        # test run: do not touch the real user environment, write what would be set to a file instead
        [IO.File]::WriteAllText((Join-Path $dst 'UE_PYTHONPATH.test.txt'), ($parts -join ';'), $utf8)
    } else {
        [Environment]::SetEnvironmentVariable('UE_PYTHONPATH', ($parts -join ';'), 'User')
    }
    Write-Host "Unreal Engine   : UE_PYTHONPATH += $ueDir (all projects; needs the Python Editor Script Plugin)"
} else {
    Write-Host "Unreal Engine   : not selected (skipped)"
}
Write-Host "Unity           : per project - drag the project folder onto install_project.bat (or use the Setup window)"
Write-Host ""
Write-Host "Done. Restart Maya / 3ds Max / Painter. The 'Stock USD' menu appears in the main menu bar."
