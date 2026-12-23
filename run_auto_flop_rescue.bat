@echo off
chcp 65001 >nul
cd /d "C:\Affiliate"
set "FLOP_SCRIPT=C:\Affiliate\post1\auto_rescue_flop.py"
if not exist "%FLOP_SCRIPT%" set "FLOP_SCRIPT=C:\Affiliate\auto_rescue_flop.py"
"C:\Affiliate\python311\python.exe" -u "%FLOP_SCRIPT%" %*
