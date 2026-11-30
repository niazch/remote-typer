@echo off
REM Builds RemoteTyper.exe (single file, no console window) with PyInstaller.
REM Needs Python 3.9+ for Windows from python.org (tkinter is included).
cd /d "%~dp0"
py -m pip install --upgrade pyinstaller || goto :error
py -m PyInstaller --onefile --windowed --name RemoteTyper remote_typer.py || goto :error
echo.
echo Done: %~dp0dist\RemoteTyper.exe
pause
exit /b 0
:error
echo Build failed.
pause
exit /b 1
