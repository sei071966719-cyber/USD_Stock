@echo off
rem Builds StockPasteUSD_Setup.exe into the parent folder (next to install.ps1). Needs only Windows' own .NET Framework 4.x.
set CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe
if not exist "%CSC%" set CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe
"%CSC%" /nologo /target:winexe /platform:anycpu /optimize+ /codepage:65001 /win32manifest:"%~dp0app.manifest" /out:"%~dp0..\StockPasteUSD_Setup.exe" /r:System.Windows.Forms.dll /r:System.Drawing.dll "%~dp0StockPasteUSD_Setup.cs"
