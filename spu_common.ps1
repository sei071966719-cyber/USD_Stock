# Stock Paste USD - shared helpers for install.ps1 / uninstall.ps1 / StockPasteUSD_Setup.exe (ASCII on purpose).
# Finds the DCC versions and their user folders on this PC. Every path comes from environment variables, so a test can
# point them at a dummy folder (ProgramFiles, ProgramData, PUBLIC, LOCALAPPDATA, APPDATA, USERPROFILE, HOME,
# SPU_DOCUMENTS, MAYA_APP_DIR, HOUDINI_USER_PREF_DIR, BLENDER_USER_SCRIPTS, BLENDER_USER_RESOURCES,
# SUBSTANCE_PAINTER_PLUGINS_PATH). With SPU_INSTALL_TEST set the registry is not read; SPU_TEST_APPS can then name a
# text file with "DisplayName|DisplayVersion|InstallLocation" lines that stands in for the installed-programs list.

$spuDocs = $env:SPU_DOCUMENTS
if (-not $spuDocs) { $spuDocs = [Environment]::GetFolderPath('MyDocuments') }
if (-not $spuDocs) { $spuDocs = Join-Path $env:USERPROFILE 'Documents' }
$spuProgFiles = $env:ProgramFiles
if ($env:ProgramW6432 -and -not $env:SPU_INSTALL_TEST) { $spuProgFiles = $env:ProgramW6432 }   # 64-bit folder even from a 32-bit PowerShell

function Get-SpuProgRoots {
    # "Program Files" folders to look in: the system one, and the same folder name on the other local drives
    # (DCCs installed on D:\ etc.)
    $r = @($spuProgFiles)
    if (-not $env:SPU_INSTALL_TEST) {
        try {
            foreach ($d in [IO.DriveInfo]::GetDrives()) {
                if ($d.DriveType -ne 'Fixed' -or -not $d.IsReady) { continue }
                foreach ($n in 'Program Files', 'Program Files (x86)') {
                    $p = Join-Path $d.RootDirectory.FullName $n
                    if (Test-Path $p) { $r += $p }
                }
            }
        } catch { }
    }
    return @($r | Where-Object { $_ } | Select-Object -Unique)
}
$spuProgRoots = @(Get-SpuProgRoots)

$script:spuApps = $null
function Get-SpuApps {
    # installed programs (Windows "Apps & features" list): DisplayName, DisplayVersion, InstallLocation
    if ($null -ne $script:spuApps) { return $script:spuApps }
    $out = @()
    if ($env:SPU_INSTALL_TEST) {
        if ($env:SPU_TEST_APPS -and (Test-Path $env:SPU_TEST_APPS)) {
            foreach ($l in [IO.File]::ReadAllLines($env:SPU_TEST_APPS)) {
                $p = $l.Split('|')
                if ($p.Count -ge 3) { $out += [pscustomobject]@{ Name = $p[0]; Version = $p[1]; Location = $p[2] } }
            }
        }
    } else {
        $keys = @()
        try {
            foreach ($view in 'Registry64', 'Registry32') {
                foreach ($hive in 'LocalMachine', 'CurrentUser') {
                    try {
                        $base = [Microsoft.Win32.RegistryKey]::OpenBaseKey($hive, $view)
                        $k = $base.OpenSubKey('SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall')
                        if ($k) { foreach ($n in $k.GetSubKeyNames()) { $s = $k.OpenSubKey($n); if ($s) { $keys += $s } } }
                    } catch { }
                }
            }
        } catch { }
        foreach ($s in $keys) {
            try {
                $name = [string]$s.GetValue('DisplayName')
                if (-not $name) { continue }
                $loc = [string]$s.GetValue('InstallLocation')
                if (-not $loc) {
                    # some installers only give the icon / uninstaller path
                    $icon = ([string]$s.GetValue('DisplayIcon')).Split(',')[0].Trim('"')
                    if ($icon -and (Test-Path $icon -PathType Leaf)) { $loc = Split-Path -Parent $icon }
                }
                $out += [pscustomobject]@{ Name = $name; Version = [string]$s.GetValue('DisplayVersion'); Location = $loc }
            } catch { }
        }
    }
    $script:spuApps = $out
    return $out
}
function Get-SpuAppMatches($pattern) {
    # installed programs whose name matches $pattern (regex); first capture group = version when there is one
    $res = @()
    foreach ($a in Get-SpuApps) {
        if ($a.Name -match $pattern) {
            $v = ''
            if ($Matches.Count -gt 1) { $v = $Matches[1] }
            $res += [pscustomobject]@{ Name = $a.Name; Version = $v; DisplayVersion = $a.Version; Location = $a.Location }
        }
    }
    return $res
}

function Get-SpuSubDirs($path, $pattern) {
    # names of the sub folders of $path that match $pattern (regex); first capture group if there is one
    $out = @()
    if (-not $path) { return $out }
    Get-ChildItem $path -Directory -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.Name -match $pattern) {
            if ($Matches.Count -gt 1) { $out += $Matches[1] } else { $out += $_.Name }
        }
    }
    return $out
}
function Get-SpuProgSubDirs($rel, $pattern) {
    $out = @()
    foreach ($r in $spuProgRoots) { $out += Get-SpuSubDirs (Join-Path $r $rel) $pattern }
    return $out
}

function Get-SpuVersions($list) {
    # unique, sorted by number ("4.2" < "4.10" < "5.0")
    $u = @($list | Where-Object { $_ -and ($_ -match '^\d+(\.\d+)?$') } | Select-Object -Unique)
    return @($u | Sort-Object { $p = $_.Split('.'); [int]$p[0] * 1000 + $(if ($p.Count -gt 1) { [int]$p[1] } else { 0 }) })
}
function ConvertTo-SpuMajorMinor($v) {
    if ($v -match '^(\d+)\.(\d+)') { return $Matches[1] + '.' + $Matches[2] }
    return ''
}

# ---------- user folders (where each DCC reads its start-up files) ----------
function Get-SpuMayaAppDirs {
    # MAYA_APP_DIR replaces Documents\maya when it is set; with HOME set, Maya may use %HOME%\maya instead
    if ($env:MAYA_APP_DIR) { return @($env:MAYA_APP_DIR.Split(';')[0]) }
    $r = @(Join-Path $spuDocs 'maya')
    if ($env:HOME) {
        $h = Join-Path $env:HOME 'maya'
        if ((Test-Path $h) -and @(Get-SpuSubDirs $h '^20\d\d$').Count) { $r += $h }
    }
    return @($r | Select-Object -Unique)
}
function Get-SpuNukeDirs {
    # Nuke uses %HOME%\.nuke when HOME is set, otherwise %USERPROFILE%\.nuke
    $r = @()
    if ($env:HOME) { $r += (Join-Path $env:HOME '.nuke') }
    $r += (Join-Path $env:USERPROFILE '.nuke')
    return @($r | Select-Object -Unique)
}
function Get-SpuHoudiniBases {
    # houdiniXX.X preference folders live in %HOME% when it is set, otherwise in Documents
    $r = @()
    if ($env:HOME) { $r += $env:HOME }
    $r += $spuDocs
    return @($r | Select-Object -Unique)
}
function Get-SpuHoudiniPrefDirs($ver) {
    # preference folders of one Houdini version that exist or should exist
    $r = @()
    if ($env:HOUDINI_USER_PREF_DIR) { $r += $env:HOUDINI_USER_PREF_DIR.Replace('__HVER__', $ver) }
    foreach ($b in Get-SpuHoudiniBases) {
        $p = Join-Path $b ("houdini" + $ver)
        if (Test-Path $p) { $r += $p }
    }
    if ($r.Count -eq 0) {
        $first = @(Get-SpuHoudiniBases)[0]
        $r += (Join-Path $first ("houdini" + $ver))
    }
    return @($r | Select-Object -Unique)
}
function Get-SpuBlenderExtraAddonDirs {
    # BLENDER_USER_SCRIPTS / BLENDER_USER_RESOURCES replace the per-version script folder for every version
    $r = @()
    if ($env:BLENDER_USER_SCRIPTS) { $r += (Join-Path $env:BLENDER_USER_SCRIPTS 'addons') }
    if ($env:BLENDER_USER_RESOURCES) { $r += (Join-Path $env:BLENDER_USER_RESOURCES 'scripts\addons') }
    return $r
}
function Get-SpuPainterPythonDirs {
    # Painter's python folder in Documents, and the folders in SUBSTANCE_PAINTER_PLUGINS_PATH
    $r = @(Join-Path $spuDocs 'Adobe\Adobe Substance 3D Painter\python')
    if ($env:SUBSTANCE_PAINTER_PLUGINS_PATH) {
        $r += @($env:SUBSTANCE_PAINTER_PLUGINS_PATH.Split(';') | Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() })
    }
    return @($r | Select-Object -Unique)
}

# ---------- installed versions ----------
function Get-SpuMayaVersions {
    $v = @(Get-SpuProgSubDirs 'Autodesk' '^Maya(20\d\d)$')
    foreach ($d in Get-SpuMayaAppDirs) { $v += Get-SpuSubDirs $d '^(20\d\d)$' }
    $v += @(Get-SpuAppMatches '^Autodesk Maya (20\d\d)\b' | ForEach-Object { $_.Version })
    return Get-SpuVersions $v
}
function Test-SpuMayaInstalled {
    return (@(Get-SpuProgSubDirs 'Autodesk' '^Maya20\d\d$').Count -gt 0) -or (@(Get-SpuAppMatches '^Autodesk Maya 20\d\d\b').Count -gt 0)
}
function Get-SpuMaxVersions {
    $v = @(Get-SpuProgSubDirs 'Autodesk' '^3ds Max (20\d\d)$')
    $v += Get-SpuSubDirs (Join-Path $env:LOCALAPPDATA 'Autodesk\3dsMax') '^(20\d\d)\b'
    $v += @(Get-SpuAppMatches '^Autodesk 3ds Max (20\d\d)\b' | ForEach-Object { $_.Version })
    return Get-SpuVersions $v
}
function Get-SpuBlenderVersions {
    $v = @()
    foreach ($r in $spuProgRoots) {
        Get-ChildItem (Join-Path $r 'Blender Foundation') -Directory -ErrorAction SilentlyContinue | ForEach-Object {
            $v += Get-SpuSubDirs $_.FullName '^(\d+\.\d+)$'
        }
    }
    $v += Get-SpuSubDirs (Join-Path $env:APPDATA 'Blender Foundation\Blender') '^(\d+\.\d+)$'
    foreach ($a in Get-SpuAppMatches '^Blender\b') {
        $mm = ConvertTo-SpuMajorMinor $a.DisplayVersion
        if ($mm) { $v += $mm }
        if ($a.Location) { $v += Get-SpuSubDirs $a.Location '^(\d+\.\d+)$' }
    }
    return Get-SpuVersions $v
}
function Get-SpuBlenderPythons {
    # python.exe of the installed Blenders (they have the USD Python module), newest first
    $c = @()
    foreach ($r in $spuProgRoots) { $c += @(Get-ChildItem (Join-Path $r 'Blender Foundation\*\*\python\bin\python.exe') -ErrorAction SilentlyContinue) }
    foreach ($a in Get-SpuAppMatches '^Blender\b') {
        if ($a.Location) { $c += @(Get-ChildItem (Join-Path $a.Location '*\python\bin\python.exe') -ErrorAction SilentlyContinue) }
    }
    return @($c | ForEach-Object { $_.FullName } | Select-Object -Unique)
}
function Get-SpuHoudiniVersions {
    $v = @(Get-SpuProgSubDirs 'Side Effects Software' '^Houdini (\d+\.\d+)')
    foreach ($b in Get-SpuHoudiniBases) { $v += Get-SpuSubDirs $b '^houdini(\d+\.\d+)$' }
    $v += @(Get-SpuAppMatches '^Houdini (\d+\.\d+)' | ForEach-Object { $_.Version })
    return Get-SpuVersions $v
}
function Get-SpuNukeVersions {
    $v = @()
    foreach ($r in $spuProgRoots) { $v += Get-SpuSubDirs $r '^Nuke(\d+)' }
    $v += @(Get-SpuAppMatches '^Nuke\s*(\d+)' | ForEach-Object { $_.Version })
    return Get-SpuVersions $v
}
function Test-SpuPainterInstalled {
    foreach ($r in $spuProgRoots) {
        if (@(Get-ChildItem (Join-Path $r 'Adobe') -Directory -Filter 'Adobe Substance 3D Painter*' -ErrorAction SilentlyContinue).Count) { return $true }
    }
    return (@(Get-SpuAppMatches 'Substance 3D Painter|Substance Painter').Count -gt 0)
}
function Get-SpuUnrealVersions {
    $v = @(Get-SpuProgSubDirs 'Epic Games' '^UE_(\d+\.\d+)$')
    if (-not $env:SPU_INSTALL_TEST) {
        # engines installed on another drive by the Epic launcher (read only)
        Get-ChildItem 'HKLM:\SOFTWARE\EpicGames\Unreal Engine' -ErrorAction SilentlyContinue | ForEach-Object {
            if ($_.PSChildName -match '^(\d+\.\d+)$') { $v += $Matches[1] }
        }
    }
    return Get-SpuVersions $v
}

function Get-SpuItems {
    # what can be installed: Key (used by -Targets), Label, Found
    $items = @()
    foreach ($v in Get-SpuMayaVersions) { $items += [pscustomobject]@{ Key = "maya:$v"; Label = "Maya $v"; Found = $true } }
    foreach ($v in Get-SpuMaxVersions) { $items += [pscustomobject]@{ Key = "max:$v"; Label = "3ds Max $v"; Found = $true } }
    foreach ($v in Get-SpuBlenderVersions) { $items += [pscustomobject]@{ Key = "blender:$v"; Label = "Blender $v"; Found = $true } }
    foreach ($v in Get-SpuHoudiniVersions) { $items += [pscustomobject]@{ Key = "houdini:$v"; Label = "Houdini $v"; Found = $true } }
    $nv = @(Get-SpuNukeVersions)
    $nukeHome = @(Get-SpuNukeDirs | Where-Object { Test-Path $_ }).Count -gt 0
    $items += [pscustomobject]@{ Key = 'nuke'; Label = ('Nuke ' + ($nv -join ' / ')).Trim(); Found = ($nv.Count -gt 0 -or $nukeHome) }
    $spDocs = @(Get-SpuPainterPythonDirs | Where-Object { Test-Path (Split-Path -Parent $_) }).Count -gt 0
    $items += [pscustomobject]@{ Key = 'painter'; Label = 'Painter'; Found = ((Test-SpuPainterInstalled) -or $spDocs) }
    $uv = @(Get-SpuUnrealVersions)
    $items += [pscustomobject]@{ Key = 'unreal'; Label = ('Unreal ' + ($uv -join ' / ')).Trim(); Found = ($uv.Count -gt 0) }
    return $items
}

# ---------- program files folder ----------
function Test-SpuSafeHome($dir) {
    # only a folder named StockPasteUSD may be created / deleted as a whole
    return ($dir -and ((Split-Path -Leaf $dir.TrimEnd('\', '/')) -eq 'StockPasteUSD'))
}
function Test-SpuPlainPath($dir) {
    # a path every DCC can read from its start-up script: printable ASCII and no quote characters
    return ($dir -match '^[\x20-\x7E]+$') -and ($dir -notmatch "['""``]")
}
function Get-SpuHomeCandidates {
    # default program files folders, best first: shared ProgramData, the Public folder (always ASCII), then the
    # user's LOCALAPPDATA (may contain a non-ASCII user name)
    $r = @()
    foreach ($b in @($env:ProgramData, $env:PUBLIC, $env:LOCALAPPDATA)) { if ($b) { $r += (Join-Path $b 'StockPasteUSD') } }
    return @($r | Select-Object -Unique)
}
