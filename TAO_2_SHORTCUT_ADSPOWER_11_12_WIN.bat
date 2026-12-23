@echo off
chcp 65001 >nul 2>&1
title Tao 2 Shortcut AdsPower - Nick 11 va Nick 12 tren Desktop Windows

echo ======================================================================
echo   TAO 2 APP SHORTCUT ADSPOWER MOI TREN DESKTOP WINDOWS (NICK 11 & 12)
echo ======================================================================
echo.

if not exist "C:\AdsPower_Data11" mkdir "C:\AdsPower_Data11"
if not exist "C:\AdsPower_Data12" mkdir "C:\AdsPower_Data12"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; " ^
  "$desk = [Environment]::GetFolderPath('Desktop'); " ^
  "$exe = 'C:\Program Files\AdsPower Global\AdsPower Global.exe'; " ^
  "foreach ($n in 11, 12) { " ^
  "  $lnk = Join-Path $desk ('AdsPower - Nick ' + $n + '.lnk'); " ^
  "  $s = $ws.CreateShortcut($lnk); " ^
  "  $s.TargetPath = $exe; " ^
  "  $s.Arguments = '--user-data-dir=\"C:\AdsPower_Data' + $n + '\"'; " ^
  "  $s.WorkingDirectory = 'C:\Program Files\AdsPower Global'; " ^
  "  $s.IconLocation = $exe + ',0'; " ^
  "  $s.Save(); " ^
  "  Write-Host ('[OK] Da tao shortcut: ' + $lnk); " ^
  "}"

echo.
echo [HOAN TAT] Da tao xong 2 shortcut 'AdsPower - Nick 11' va 'AdsPower - Nick 12' tren Desktop!
pause
