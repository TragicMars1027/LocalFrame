@echo off
setlocal
cd /d "%~dp0"
python -c "import PySide6, PIL, PyInstaller, cv2, numpy" >nul 2>nul
if errorlevel 1 (echo Runtime/build packages missing. Run: python -m pip install -r requirements.txt& exit /b 1)
python -m PyInstaller --noconfirm --clean --distpath dist-1.0.6 --workpath build-1.0.6 LocalFrame.spec
if errorlevel 1 (echo Build failed.& exit /b 1)
copy /Y "LICENSE" "dist-1.0.6\LocalFrame\LICENSE" >nul
> "dist-1.0.6\LocalFrame\update.json" echo {"version": "1.0.6", "app": "LocalFrame", "author": "TragicMars"}
echo Portable app: dist-1.0.6\LocalFrame\LocalFrame.exe
