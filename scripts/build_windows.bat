@echo off
setlocal
cd /d "%~dp0\.."
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean nvr.spec
if errorlevel 1 exit /b 1
if not exist dist\OnvifNvr.exe (
  echo Не найден dist\OnvifNvr.exe
  exit /b 1
)
echo Готово: dist\OnvifNvr.exe
endlocal
