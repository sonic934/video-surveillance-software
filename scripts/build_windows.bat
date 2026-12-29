@echo off
setlocal
cd /d "%~dp0\.."
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean nvr.spec
if errorlevel 1 exit /b 1

set "SEVEN=%ProgramFiles%\7-Zip\7z.exe"
if not exist "%SEVEN%" set "SEVEN=%ProgramFiles(x86)%\7-Zip\7z.exe"
if not exist "%SEVEN%" (
  echo 7-Zip не найден. Установите 7-Zip и повторите сборку.
  exit /b 1
)
if exist dist\OnvifNvr-windows.7z del dist\OnvifNvr-windows.7z
"%SEVEN%" a -t7z -mx=9 -m0=lzma2 -md=64m -mfb=64 -ms=on dist\OnvifNvr-windows.7z dist\OnvifNvr
if errorlevel 1 exit /b 1
echo Готово: dist\OnvifNvr\OnvifNvr.exe
echo Архив: dist\OnvifNvr-windows.7z
endlocal
