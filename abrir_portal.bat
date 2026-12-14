@echo off
rem Abre el portal de fondos en tu PC (sin login). Dejá esta ventana abierta mientras lo uses; para cerrarlo, cerrá la ventana.
cd /d "%~dp0"
start "" http://localhost:8000
python dev_server.py
pause
