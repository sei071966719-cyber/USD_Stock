# Stock Paste USD - shared helpers for install.ps1 / uninstall.ps1 / StockPasteUSD_Setup.exe (ASCII on purpose).
# Finds the DCC versions on this PC. Every path comes from environment variables, so a test can point them at a
# dummy folder (ProgramFiles, ProgramData, LOCALAPPDATA, APPDATA, USERPROFILE, SPU_DOCUMENTS).

$spuDocs = $env:SPU_DOCUMENTS
if (-not $spuDocs) { $spuDocs = [Environment]::GetFolderPath('MyDocuments') }
$spuProgFiles = $env:ProgramFiles

function Get-SpuSubDirs($path, $pattern) {
    # names of the sub folders of $path that match $pattern (regex); first capture group if there is one
    $out = @()
    Get-ChildItem $path -Directory -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.Name -match $pattern) {
            if ($Matches.Count -gt 1) { $out += $Matches[1] } else { $out += $_.Name }
        }
    }
    return $out
}

function Get-SpuVersions($list) {
    # unique, sorted by number ("4.2" < "4.10" < "5.0")
    $u = @($list | Where-Object { $_ } | Select-Object -Unique)
    return @($u | Sort-Object { $p = $_.Split('.'); [int]$p[0] * 1000 + $(if ($p.Count -gt 1) { [int]$p[1] } else { 0 }) })
}

function Get-SpuMayaVersions {
    $v = @(Get-SpuSubDirs (Join-Path $spuProgFiles 'Autodesk') '^Maya(20\d\d)$')
    $v += Get-SpuSubDirs (Join-Path $spuDocs 'maya') '^(20\d\d)$'
    return Get-SpuVersions $v
}
function Get-SpuMaxVersions {
    $v = @(Get-SpuSubDirs (Join-Path $spuProgFiles 'Autodesk') '^3ds Max (20\d\d)$')
    $v += Get-SpuSubDirs (Join-Path $env:LOCALAPPDATA 'Autodesk\3dsMax') '^(20\d\d)\b'
    return Get-SpuVersions $v
}
function Get-SpuBlenderVersions {
    $v = @()
    Get-ChildItem (Join-Path $spuProgFiles 'Blender Foundation') -Directory -ErrorAction SilentlyContinue | ForEach-Object {
        $v += Get-SpuSubDirs $_.FullName '^(\d+\.\d+)$'
    }
    $v += Get-SpuSubDirs (Join-Path $env:APPDATA 'Blender Foundation\Blender') '^(\d+\.\d+)$'
    return Get-SpuVersions $v
}
function Get-SpuHoudiniVersions {
    $v = @(Get-SpuSubDirs (Join-Path $spuProgFiles 'Side Effects Software') '^Houdini (\d+\.\d+)')
    $v += Get-SpuSubDirs $spuDocs '^houdini(\d+\.\d+)$'
    return Get-SpuVersions $v
}
function Get-SpuNukeVersions { return Get-SpuVersions (Get-SpuSubDirs $spuProgFiles '^Nuke(\d+)') }
function Get-SpuUnrealVersions {
    $v = @(Get-SpuSubDirs (Join-Path $spuProgFiles 'Epic Games') '^UE_(\d+\.\d+)$')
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
    $items += [pscustomobject]@{ Key = 'nuke'; Label = ('Nuke ' + ($nv -join ' / ')).Trim(); Found = ($nv.Count -gt 0 -or (Test-Path (Join-Path $env:USERPROFILE '.nuke'))) }
    $sp = @(Get-ChildItem (Join-Path $spuProgFiles 'Adobe') -Directory -Filter 'Adobe Substance 3D Painter*' -ErrorAction SilentlyContinue).Count -gt 0
    $items += [pscustomobject]@{ Key = 'painter'; Label = 'Painter'; Found = ($sp -or (Test-Path (Join-Path $spuDocs 'Adobe\Adobe Substance 3D Painter'))) }
    $uv = @(Get-SpuUnrealVersions)
    $items += [pscustomobject]@{ Key = 'unreal'; Label = ('Unreal ' + ($uv -join ' / ')).Trim(); Found = ($uv.Count -gt 0) }
    return $items
}

function Test-SpuSafeHome($dir) {
    # only a folder named StockPasteUSD may be created / deleted as a whole
    return ($dir -and ((Split-Path -Leaf $dir.TrimEnd('\', '/')) -eq 'StockPasteUSD'))
}
