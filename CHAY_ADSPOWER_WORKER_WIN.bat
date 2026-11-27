@echo off
chcp 65001 >nul 2>&1
title Windows AdsPower Worker - Port 5000 (Ket Noi May Mac)

echo ======================================================================
echo   WINDOWS ADSPOWER WORKER - SIEU NHE (KHONG WEB UI)
echo   Cong lang nghe: http://0.0.0.0:5000
echo   Chi nhan video tu may Mac va tu dong mo AdsPower Windows de dang
echo ======================================================================
echo.

if not exist "C:\Affiliate\python311\python.exe" (
    echo [LOI] Khong tim thay Python tai C:\Affiliate\python311\python.exe
    pause
    exit /b 1
)

cd /d "C:\Affiliate"
"C:\Affiliate\python311\python.exe" -u "C:\Affiliate\post1\windows_adspower_worker.py" --port 5000
pause
