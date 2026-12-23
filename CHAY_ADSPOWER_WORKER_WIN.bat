@echo off
chcp 65001 >nul 2>&1
title Windows AdsPower Worker - Port 5000 (Ket Noi May Mac)

echo ======================================================================
echo   WINDOWS ADSPOWER WORKER - SIEU NHE (KHONG WEB UI)
echo   Cong lang nghe: http://0.0.0.0:5000
echo   Ho tro tu dong khoi dong lai qua API /api/worker_restart
echo ======================================================================
echo.

if not exist "C:\Affiliate\python311\python.exe" (
    echo [LOI] Khong tim thay Python tai C:\Affiliate\python311\python.exe
    pause
    exit /b 1
)

cd /d "C:\Affiliate"
set WORKER_AUTO_RESTART_LOOP=1

:START_WORKER
"C:\Affiliate\python311\python.exe" -u "C:\Affiliate\post1\windows_adspower_worker.py" --port 5000
if %errorlevel% equ 42 (
    echo.
    echo ======================================================================
    echo   [RESTART] Dang khoi dong lai Windows AdsPower Worker tu dong...
    echo ======================================================================
    timeout /t 1 /nobreak >nul
    goto :START_WORKER
)
pause
