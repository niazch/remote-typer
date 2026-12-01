@echo off
REM Builds RemoteTyper.exe on a Windows PC (the GitHub release workflow does the same).
REM Needs Python 3.10+ for Windows from python.org.
cd /d "%~dp0"
py -m pip install --upgrade pyinstaller PySide6-Essentials pillow || goto :error
py make_icon.py || goto :error
for /f %%v in (VERSION) do set VER=%%v
py release_tools.py winversion %VER% || goto :error
py -m PyInstaller --onefile --windowed --noconfirm --name RemoteTyper --icon icon.png --version-file windows_version_info.txt remote_typer_app.py || goto :error
echo.
echo Done: %~dp0dist\RemoteTyper.exe
pause
exit /b 0
:error
echo Build failed.
pause
exit /b 1
