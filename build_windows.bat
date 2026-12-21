@echo off
setlocal
cd /d "%~dp0"

python -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo Installing PyInstaller...
    python -m pip install pyinstaller
    if errorlevel 1 exit /b 1
)

python -m PyInstaller --clean --noconfirm --onefile --hidden-import pymongo --name FreshersJobDigest job_digest.py
if errorlevel 1 exit /b 1
copy /Y sources.json dist\sources.json >nul
copy /Y .env.example dist\.env.example >nul
copy /Y README.md dist\README.md >nul
echo.
echo Build complete: dist\FreshersJobDigest.exe
echo Copy .env.example to dist\.env and configure SMTP_HOST=smtp.gmail.com + App Password before scheduling email.