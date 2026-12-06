# Stock Paste USD - per-project setup for Unity / Unreal Engine (ASCII messages on purpose).
# Unity : copies the editor script. On the next editor start it adds Unity's official USD package
#         through the Package Manager by itself (2023.1+: com.unity.importer.usd,
#         2019.4-2022.3: com.unity.formats.usd).
# Unreal: enables the "USD Importer" and "Python Editor Script Plugin" plug-ins in the .uproject
#         (a backup is kept) and adds one line to Content/Python/init_unreal.py.
# -InstallDir "D:\Tools\StockPasteUSD": the program files folder chosen at install time (default: ProgramData / Public / LOCALAPPDATA)
[CmdletBinding(PositionalBinding = $false)]
param([string]$InstallDir = '', [Parameter(Position = 0, ValueFromRemainingArguments = $true)][string[]]$Projects)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $here 'spu_common.ps1')
$utf8 = New-Object Text.UTF8Encoding($false)

# Program files: use the installed copy if install.bat was already run, otherwise install now.
$homes = @()
if ($InstallDir) {
    $d = $InstallDir.Trim().Trim('"').TrimEnd('\', '/')
    if ((Split-Path -Leaf $d) -ne 'StockPasteUSD') { $d = Join-Path $d 'StockPasteUSD' }
    $homes += $d
}
$homes += @(Get-SpuHomeCandidates)
$spHome = $null
foreach ($h in $homes) { if (Test-Path (Join-Path $h 'stock_paste_usd')) { $spHome = $h; break } }
if (-not $spHome) {
    Write-Host "Stock Paste USD is not installed yet - running install.ps1 first..."
    if ($InstallDir) { & (Join-Path $here 'install.ps1') -InstallDir $InstallDir } else { & (Join-Path $here 'install.ps1') }
    foreach ($h in $homes) { if (Test-Path (Join-Path $h 'stock_paste_usd')) { $spHome = $h; break } }
    if (-not $spHome) { Write-Host "ERROR: the program files could not be installed (see the lines above)."; exit 2 }
}
$spFwd = $spHome -replace '\\', '/'

if (-not $Projects -or $Projects.Count -eq 0) {
    $p = Read-Host "Unity or Unreal project folder"
    $Projects = @($p.Trim('"'))
}

foreach ($proj in $Projects) {
    $proj = $proj.Trim('"')
    if (-not (Test-Path $proj)) { Write-Host "NOT FOUND: $proj"; continue }
    if ((Get-Item $proj).PSIsContainer -eq $false) { $proj = Split-Path -Parent $proj }
    $uproject = Get-ChildItem -Path $proj -Filter '*.uproject' -File -ErrorAction SilentlyContinue | Select-Object -First 1

    if ($uproject) {
        Write-Host "[Unreal] $proj"
        $raw = [IO.File]::ReadAllText($uproject.FullName)
        $json = $raw | ConvertFrom-Json
        if (-not ($json.PSObject.Properties.Name -contains 'Plugins')) {
            $json | Add-Member -NotePropertyName Plugins -NotePropertyValue @()
        }
        $changed = $false
        foreach ($name in 'PythonScriptPlugin', 'USDImporter') {
            $entry = $json.Plugins | Where-Object { $_.Name -eq $name } | Select-Object -First 1
            if (-not $entry) {
                $json.Plugins = @($json.Plugins) + (New-Object PSObject -Property @{ Name = $name; Enabled = $true })
                $changed = $true
            } elseif (-not $entry.Enabled) {
                $entry.Enabled = $true
                $changed = $true
            }
        }
        if ($changed) {
            $bak = $uproject.FullName + '.bak_stockpaste'
            if (-not (Test-Path $bak)) { Copy-Item $uproject.FullName $bak }
            [IO.File]::WriteAllText($uproject.FullName, ($json | ConvertTo-Json -Depth 20), $utf8)
            Write-Host "    plug-ins enabled (backup: $bak)"
        } else {
            Write-Host "    plug-ins already enabled"
        }
        $pyDir = Join-Path $proj 'Content\Python'
        New-Item -ItemType Directory -Force -Path $pyDir | Out-Null
        $init = Join-Path $pyDir 'init_unreal.py'
        $cur = ''
        if (Test-Path $init) { $cur = [IO.File]::ReadAllText($init) }
        if ($cur -notmatch 'stock_paste_usd_init') {
            $line = "`n# Stock Paste USD`n_SPU_HOME = r`"$spFwd`"`nexec(open(_SPU_HOME + `"/unreal/stock_paste_usd_init.py`", encoding=`"utf-8`").read())`n"
            [IO.File]::AppendAllText($init, $line, $utf8)
            Write-Host "    init_unreal.py updated"
        } else {
            Write-Host "    init_unreal.py already set up"
        }
        Write-Host "    Restart the Unreal Editor. The 'Stock USD' menu appears in the main menu bar."
    }
    elseif (Test-Path (Join-Path $proj 'Assets')) {
        Write-Host "[Unity] $proj"
        $dst = Join-Path $proj 'Assets\Editor\StockPasteUSD'
        New-Item -ItemType Directory -Force -Path $dst | Out-Null
        Get-ChildItem (Join-Path $spHome 'unity') -File | Where-Object { $_.Extension -in '.cs', '.shader', '.asmdef' } | ForEach-Object { Copy-Item -Force $_.FullName (Join-Path $dst $_.Name) }
        Write-Host "    editor script copied to $dst"
        # com.unity.importer.usd 1.0.0-pre.2 does not compile on Unity 6000.6+ (removed API). If the project already
        # has it (the editor would open in Safe Mode), embed the package into Packages/ and fix that one line.
        $ver = ''
        $pv = Join-Path $proj 'ProjectSettings\ProjectVersion.txt'
        if (Test-Path $pv) { $m = Select-String -Path $pv -Pattern 'm_EditorVersion:\s*(\d+)\.(\d+)' | Select-Object -First 1; if ($m) { $ver = $m.Matches[0] } }
        $embedded = Join-Path $proj 'Packages\com.unity.importer.usd.stockpaste'
        if ($ver -and [int]$ver.Groups[1].Value -ge 6000 -and ([int]$ver.Groups[1].Value -gt 6000 -or [int]$ver.Groups[2].Value -ge 6) -and -not (Test-Path $embedded) -and -not (Test-Path (Join-Path $proj 'Packages\com.unity.importer.usd\package.json'))) {
            $cache = Get-ChildItem (Join-Path $proj 'Library\PackageCache') -Directory -Filter 'com.unity.importer.usd@*' -ErrorAction SilentlyContinue | Select-Object -First 1
            $rel = 'Unity.Importer.Editor\Inspector\IGraphValueUtility.cs'
            $bad = 'if (AssetDatabase.TryGetGUIDAndLocalFileIdentifier(instanceID, out var guid, out long _))'
            if ($cache -and (Test-Path (Join-Path $cache.FullName $rel)) -and ([IO.File]::ReadAllText((Join-Path $cache.FullName $rel)).Contains($bad))) {
                Copy-Item -Recurse -Force $cache.FullName $embedded
                Get-ChildItem $embedded -Recurse -File | ForEach-Object { $_.IsReadOnly = $false }
                $f = Join-Path $embedded $rel
                $code = [IO.File]::ReadAllText($f).Replace($bad, 'string guid = null; /* StockPasteUSD patch: the int overload was removed in Unity 6000.6 */ if (guid != null)')
                [IO.File]::WriteAllText($f, $code, (New-Object Text.UTF8Encoding($true)))
                Write-Host "    USD Importer package embedded and patched for Unity 6000.6+ (it did not compile)"
            }
        }
        Write-Host "    Switch to Unity. It compiles the script and adds the official USD package automatically"
        Write-Host "    (2023.1+: com.unity.importer.usd / 2019.4-2022.3: com.unity.formats.usd). Menu: Stock USD"
    }
    else {
        Write-Host "[skip] $proj  (no .uproject and no Assets folder - not a Unity / Unreal project)"
    }
}
Write-Host ""
Write-Host "Done."
