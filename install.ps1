# Stock Paste USD installer (Windows). Messages are ASCII on purpose (avoids code page problems).
#   install.ps1                      install for every DCC found (same as install.bat)
#   install.ps1 -List                print the DCCs found ("ITEM|key|label|found"), change nothing
#   install.ps1 -Targets "maya:2025,blender:5.2,nuke"   install only for these (keys from -List)
#   install.ps1 -InstallDir "D:\Tools\StockPasteUSD"     program files folder (default: ProgramData, Public, or LOCALAPPDATA)
# Exit code: 0 = done, 1 = done but some DCC could not be set up (see the ERROR lines), 2 = nothing was installed.
param([string]$Targets = '', [string]$InstallDir = '', [switch]$List, [switch]$Progress)
$ErrorActionPreference = 'Stop'
if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') {
    Write-Host "ERROR: PowerShell runs in '$($ExecutionContext.SessionState.LanguageMode)' mode on this PC (company policy: AppLocker / WDAC)."
    Write-Host "       The installer cannot run here. Ask your IT administrator, or see README 'Manual install'."
    exit 2
}
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $src 'spu_common.ps1')
$utf8 = New-Object Text.UTF8Encoding($false)
$utf8bom = New-Object Text.UTF8Encoding($true)
$docs = $spuDocs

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
$failed = @()
function Write-Step($name) {
    $script:step++
    if ($Progress) { Write-Host ("@@PROGRESS {0} 8 {1}" -f $script:step, $name) }
}
function Get-SpuHint($err) {
    $ex = $err.Exception
    while ($ex.InnerException -and ($ex -is [System.Management.Automation.MethodInvocationException] -or $ex -is [System.Management.Automation.RuntimeException])) { $ex = $ex.InnerException }
    $msg = $ex.Message
    if ($ex -is [UnauthorizedAccessException] -or $ex -is [System.Security.SecurityException] -or $msg -match 'UnauthorizedAccess|denied') {
        return "  hint: Windows Security 'Controlled folder access' (ransomware protection) or another program may block writing"
    }
    if (($ex -is [IO.IOException] -and ($ex.HResult -band 0xFFFF) -in 32, 33) -or $msg -match 'being used by another process') { return "  hint: close the application and run the installer again" }
    return ''
}
function Invoke-SpuStep($name, [scriptblock]$body) {
    # one DCC failing (permissions, a locked file, security software...) must not stop the others
    Write-Step $name
    try { . $body }
    catch {
        $m = $_.Exception.Message
        $script:failed += $name
        Write-Host ("ERROR ({0}): {1}" -f $name, $m)
        $h = Get-SpuHint $_
        if ($h) { Write-Host $h }
    }
}
function Write-SpuText($path, $text, $enc) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $path) | Out-Null
    [IO.File]::WriteAllText($path, $text, $enc)
}

# 1) Program files go to an ASCII-only folder. Maya cannot load Python plug-ins from a path that
#    contains non-ASCII characters (e.g. a localized "Documents" folder or a Japanese user name).
Write-Step 'files'
function Install-SpuFiles($dst) {
    # Never delete the files we copy from: the installer may run from the install folder itself
    # (zip extracted to D:\Tools\StockPasteUSD and installed there). External review 2026-12-17 No.3.
    $srcFull = [IO.Path]::GetFullPath($src).TrimEnd('\', '/')
    $dstFull = [IO.Path]::GetFullPath($dst).TrimEnd('\', '/')
    if ([string]::Equals($srcFull, $dstFull, [StringComparison]::OrdinalIgnoreCase)) {
        Write-Host "NOTE: the installer runs from the install folder - the program files are already in place"
        return
    }
    foreach ($d in 'stock_paste_usd', 'maya', 'max', 'blender', 'houdini', 'nuke', 'painter', 'unreal', 'unity') {
        $to = (Join-Path $dstFull $d)
        if ([string]::Equals($srcFull, $to, [StringComparison]::OrdinalIgnoreCase) -or
            $srcFull.StartsWith($to + '\', [StringComparison]::OrdinalIgnoreCase)) {
            throw "the installer folder is inside the install folder's '$d' folder, which would be replaced: $srcFull"
        }
    }
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    $probe = Join-Path $dst ('.write_test_' + [guid]::NewGuid().ToString('N'))
    Set-Content -Path $probe -Value 'x'
    Remove-Item -Force $probe
    foreach ($d in 'stock_paste_usd', 'maya', 'max', 'blender', 'houdini', 'nuke', 'painter', 'unreal', 'unity') {
        $to = Join-Path $dst $d
        if (Test-Path $to) { Remove-Item -Recurse -Force $to }
        Copy-Item -Recurse -Force (Join-Path $src $d) $to
    }
    Get-ChildItem $dst -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    foreach ($f in 'README.md', 'LICENSE') {
        if (Test-Path (Join-Path $src $f)) { Copy-Item -Force (Join-Path $src $f) (Join-Path $dst $f) }
    }
    # files from a downloaded zip carry the "downloaded from the internet" mark; some applications refuse such files
    if (Get-Command Unblock-File -ErrorAction SilentlyContinue) {
        Get-ChildItem $dst -Recurse -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue
    }
}
$dst = $null
if ($InstallDir) {
    $want = $InstallDir.Trim().Trim('"').TrimEnd('\', '/')
    if (-not (Test-SpuSafeHome $want)) { $want = Join-Path $want 'StockPasteUSD' }
    if (-not (Test-SpuPlainPath $want)) {
        Write-Host "ERROR: the folder must have only ASCII letters and no quote characters (Maya / Max cannot use it): $want"
        exit 2
    }
    try { Install-SpuFiles $want; $dst = $want }
    catch { Write-Host "ERROR: cannot write the program files to $want : $($_.Exception.Message)"; exit 2 }
} else {
    foreach ($c in Get-SpuHomeCandidates) {
        if (-not (Test-SpuPlainPath $c)) { continue }
        try { Install-SpuFiles $c; $dst = $c; break }
        catch { Write-Host "NOTE: cannot use $c ($($_.Exception.Message)) - trying the next folder" }
    }
    if (-not $dst) {
        Write-Host "ERROR: no folder could be used for the program files. Choose one with -InstallDir (ASCII letters only)."
        exit 2
    }
}
$dstFwd = $dst -replace '\\', '/'
Write-Host "Installed files : $dst"

# 2) Maya: module file (the module's userSetup.py loads the plug-in at startup).
#    Every version found -> one shared file in <maya app dir>\modules; some versions -> <maya app dir>\<ver>\modules.
Invoke-SpuStep 'maya' {
    $mayaWant = @(Get-WantVersions 'maya')
    $mayaAll = @(Get-SpuMayaVersions)
    $mayaInstalled = Test-SpuMayaInstalled
    $modLine = "+ StockPasteUSD 4.3.1 $dstFwd/maya`r`n"
    $mayaShared = ($mayaWant -contains '*') -or ($mayaAll.Count -gt 0 -and @($mayaAll | Where-Object { $mayaWant -notcontains $_ }).Count -eq 0)
    $dirs = @(Get-SpuMayaAppDirs)
    if ($mayaWant.Count -eq 0) {
        Write-Host "Maya            : not selected (skipped)"
        return
    }
    $any = $false
    foreach ($mayaDir in $dirs) {
        if (-not ((Test-Path $mayaDir) -or $mayaInstalled -or $mayaAll.Count)) { continue }
        $any = $true
        $shared = Join-Path $mayaDir 'modules\stockPasteUSD.mod'
        if ($mayaShared) {
            # Maya has never been started on this PC: the module folder can be created beforehand (Maya reads it on first start)
            Write-SpuText $shared $modLine $utf8
            foreach ($v in $mayaAll) {
                $per = Join-Path $mayaDir "$v\modules\stockPasteUSD.mod"
                if (Test-Path $per) { Remove-Item -Force $per -ErrorAction SilentlyContinue }   # the shared file covers it
            }
            Write-Host "Maya            : module registered ($shared)"
        } else {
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
                $f = Join-Path $mayaDir "$v\modules\stockPasteUSD.mod"
                Write-SpuText $f $modLine $utf8
                Write-Host "Maya $v       : module registered ($f)"
            }
        }
        Get-ChildItem $mayaDir -Directory -ErrorAction SilentlyContinue | ForEach-Object {
            $old = Join-Path $_.FullName 'plug-ins\stockPasteUSD.py'
            if (Test-Path $old) { Remove-Item -Force $old -ErrorAction SilentlyContinue }
        }
    }
    if (-not $any) { Write-Host "Maya            : not found (skipped)" }
    foreach ($r in $spuProgRoots) {
        Get-ChildItem (Join-Path $r 'Autodesk') -Directory -Filter 'Maya*' -ErrorAction SilentlyContinue | ForEach-Object {
            $old = Join-Path $_.FullName 'bin\plug-ins\stockPasteUSD.py'
            if (Test-Path $old) {
                try { Remove-Item -Force $old; Write-Host "Maya            : removed old v1 file $old" }
                catch { Write-Host "NOTE: old v1 file needs manual removal (admin rights): $old" }
            }
        }
    }
}

# 3) 3ds Max: startup script for every installed version / language
Invoke-SpuStep 'max' {
    $maxRoot = Join-Path $env:LOCALAPPDATA 'Autodesk\3dsMax'
    $maxWant = @(Get-WantVersions 'max')
    $maxCount = 0
    if ($maxWant.Count -and (Test-Path $maxRoot)) {
        $template = [IO.File]::ReadAllText((Join-Path $dst 'max\stockPasteUSD_startup.ms'), $utf8)
        Get-ChildItem $maxRoot -Directory | Where-Object { Test-WantVersion $maxWant $_.Name } | ForEach-Object {
            Get-ChildItem $_.FullName -Directory | ForEach-Object {
                $scripts = Join-Path $_.FullName 'scripts'
                if (Test-Path $scripts) {
                    Write-SpuText (Join-Path $scripts 'startup\stockPasteUSD_startup.ms') $template.Replace('@INSTALL_DIR@', $dstFwd) $utf8bom
                    $v1 = Join-Path $scripts 'StockPasteUSD'
                    if (Test-Path $v1) { Remove-Item -Recurse -Force $v1 -ErrorAction SilentlyContinue }
                    $maxCount++
                }
            }
        }
    }
    Write-Host "3ds Max         : startup script written for $maxCount profile(s)"
    if ($maxWant.Count) {
        foreach ($ver in Get-SpuMaxVersions) {
            if (-not (Test-WantVersion $maxWant $ver)) { continue }
            $prof = @(Get-ChildItem $maxRoot -Directory -Filter "$ver*" -ErrorAction SilentlyContinue)
            if ($prof.Count -eq 0) {
                Write-Host "NOTE: 3ds Max $ver has not been started yet on this PC (its user folder does not exist)."
                Write-Host "      Start 3ds Max $ver once, close it, then run the installer again."
            }
        }
    }
}

# 4) Blender: add-on stub for every installed version (enable it in Preferences > Add-ons)
Invoke-SpuStep 'blender' {
    $blRoot = Join-Path $env:APPDATA 'Blender Foundation\Blender'
    $blWant = @(Get-WantVersions 'blender')
    $blCount = 0
    $blTemplate = Join-Path $dst 'blender\stock_paste_usd_addon\__init__.py'
    if ($blWant.Count -and (Test-Path $blTemplate)) {
        $py = [IO.File]::ReadAllText($blTemplate, $utf8).Replace('@INSTALL_DIR@', $dstFwd)
        # every installed version gets its user script folder, even if it was never started (Blender reads it on first start)
        foreach ($v in Get-SpuBlenderVersions) {
            if (Test-WantVersion $blWant $v) { New-Item -ItemType Directory -Force -Path (Join-Path $blRoot ($v + '\scripts\addons')) | Out-Null }
        }
        if (Test-Path $blRoot) {
            Get-ChildItem $blRoot -Directory | Where-Object { $_.Name -match '^\d+\.\d+$' -and (Test-WantVersion $blWant $_.Name) } | ForEach-Object {
                Write-SpuText (Join-Path $_.FullName 'scripts\addons\stock_paste_usd_addon\__init__.py') $py $utf8
                $blCount++
            }
        }
        foreach ($d in Get-SpuBlenderExtraAddonDirs) {
            Write-SpuText (Join-Path $d 'stock_paste_usd_addon\__init__.py') $py $utf8
            Write-Host "Blender         : add-on written to $d (BLENDER_USER_SCRIPTS / RESOURCES)"
            $blCount++
        }
    }
    Write-Host "Blender         : add-on written for $blCount folder(s)"
}

# 5) Houdini: package file for every houdiniXX.X preference folder
Invoke-SpuStep 'houdini' {
    $houWant = @(Get-WantVersions 'houdini')
    $houCount = 0
    if ($houWant.Count) {
        $json = '{"env": [{"STOCK_PASTE_USD_HOME": "' + $dstFwd + '"}], "path": "$STOCK_PASTE_USD_HOME/houdini"}'
        foreach ($hv in Get-SpuHoudiniVersions) {
            if (-not (Test-WantVersion $houWant $hv)) { continue }
            foreach ($pd in Get-SpuHoudiniPrefDirs $hv) {
                Write-SpuText (Join-Path $pd 'packages\stock_paste_usd.json') $json $utf8
                $houCount++
            }
        }
    }
    Write-Host "Houdini         : package written for $houCount folder(s)"
}

# 6) Nuke: add one line to .nuke\menu.py (only once; every Nuke version reads the same file)
Invoke-SpuStep 'nuke' {
    if (-not (Test-Want 'nuke')) { Write-Host "Nuke            : not selected (skipped)"; return }
    $nukeInstalled = @(Get-SpuNukeVersions).Count -gt 0
    $dirs = @(Get-SpuNukeDirs)
    $existing = @($dirs | Where-Object { Test-Path $_ })
    if ($existing.Count -eq 0 -and $nukeInstalled) {
        New-Item -ItemType Directory -Force -Path $dirs[0] | Out-Null
        $existing = @($dirs[0])
    }
    if ($existing.Count -eq 0) { Write-Host "Nuke            : not found (skipped)"; return }
    $p = $dstFwd.Replace('\', '\\').Replace("'", "\'")
    $line = "exec(open('" + $p + "/nuke/stock_paste_usd_menu.py', encoding='utf-8').read())  # Stock Paste USD"
    foreach ($nukeDir in $existing) {
        $menu = Join-Path $nukeDir 'menu.py'
        $cur = ''
        if (Test-Path $menu) { $cur = [IO.File]::ReadAllText($menu) }
        if ($cur -notmatch 'Stock Paste USD') {
            [IO.File]::AppendAllText($menu, "`r`n" + $line + "`r`n", $utf8)
        } elseif (-not $cur.Contains($line)) {
            # installed before into another folder: point the line at the new folder
            $lines = [IO.File]::ReadAllLines($menu) | ForEach-Object { if ($_ -match '# Stock Paste USD') { $line } else { $_ } }
            [IO.File]::WriteAllText($menu, ((@($lines) -join "`r`n") + "`r`n"), $utf8)
        }
        Write-Host "Nuke            : menu.py updated ($menu)"
    }
}

# 7) Substance 3D Painter: startup script in <Painter python folder>\startup
Invoke-SpuStep 'painter' {
    if (-not (Test-Want 'painter')) { Write-Host "Painter         : not selected (skipped)"; return }
    $pyDirs = @(Get-SpuPainterPythonDirs)
    $spDocs = Split-Path -Parent $pyDirs[0]
    if (-not ((Test-SpuPainterInstalled) -or (Test-Path $spDocs) -or $pyDirs.Count -gt 1)) { Write-Host "Painter         : not found (skipped)"; return }
    $spPy = [IO.File]::ReadAllText((Join-Path $dst 'painter\stock_paste_usd_painter.py'), $utf8).Replace('@INSTALL_DIR@', $dst)
    foreach ($d in $pyDirs) {
        $f = Join-Path $d 'startup\stock_paste_usd_painter.py'
        Write-SpuText $f $spPy $utf8
        Write-Host "Painter         : startup script written ($f)"
    }
    if (-not @(Get-SpuBlenderPythons).Count -and -not $env:STOCK_PASTE_USD_PYTHON) {
        Write-Host "NOTE: Painter needs a Python with USD for stock / paste. Install Blender 4.x or later (free),"
        Write-Host "      or set STOCK_PASTE_USD_PYTHON to a python.exe that has the pxr module."
    }
}

# 8) Unreal: every project loads init_unreal.py from the folders in UE_PYTHONPATH (user environment variable).
Invoke-SpuStep 'unreal' {
    if (-not (Test-Want 'unreal')) { Write-Host "Unreal Engine   : not selected (skipped)"; return }
    $ueDir = Join-Path $dst 'unreal\startup'
    $cur = [Environment]::GetEnvironmentVariable('UE_PYTHONPATH', 'User')
    $parts = @()
    if ($cur) { $parts = @($cur.Split(';') | Where-Object { $_ -and ($_ -notmatch 'StockPasteUSD') }) }
    $parts = @($parts) + $ueDir
    if ($env:SPU_INSTALL_TEST) {
        # test run: do not touch the real user environment, write what would be set to a file instead
        [IO.File]::WriteAllText((Join-Path $dst 'UE_PYTHONPATH.test.txt'), ($parts -join ';'), $utf8)
    } else {
        [Environment]::SetEnvironmentVariable('UE_PYTHONPATH', ($parts -join ';'), 'User')
    }
    Write-Host "Unreal Engine   : UE_PYTHONPATH += $ueDir (all projects; needs the Python Editor Script Plugin)"
}
Write-Host "Unity           : per project - drag the project folder onto install_project.bat (or use the Setup window)"
Write-Host ""
if ($failed.Count) {
    Write-Host ("Done, but these could not be set up: {0}. See the ERROR lines above." -f ($failed -join ', '))
    exit 1
}
Write-Host "Done. Restart Maya / 3ds Max / Painter. The 'Stock USD' menu appears in the main menu bar."
exit 0
