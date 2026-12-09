@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv
    if errorlevel 1 exit /b 1
)

call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt
if errorlevel 1 exit /b 1

python -m unittest discover -s tests -v
if errorlevel 1 exit /b 1

python -m PyInstaller --noconfirm --clean Win2Linux.spec
if errorlevel 1 exit /b 1

echo.
echo Build complete: %CD%\dist\Win2Linux.exe
endlocal
