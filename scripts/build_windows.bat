@echo off
setlocal
cd /d "%~dp0\.."
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean nvr.spec
if not exist dist\OnvifNvr-windows.zip (
  powershell -Command "Compress-Archive -Path dist\OnvifNvr\* -DestinationPath dist\OnvifNvr-windows.zip -Force"
) else (
  del dist\OnvifNvr-windows.zip
  powershell -Command "Compress-Archive -Path dist\OnvifNvr\* -DestinationPath dist\OnvifNvr-windows.zip -Force"
)
echo Готово: dist\OnvifNvr\OnvifNvr.exe
echo Архив: dist\OnvifNvr-windows.zip
endlocal
