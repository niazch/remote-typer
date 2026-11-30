# Remote Typer

A small Windows program that types text (for example SAS code) into another
window, one key at a time, as if someone typed it on the keyboard. It is for
remote desktops where paste is disabled and typing by hand is slow.

## Get the .exe

**Option A – download it from GitHub (no Python needed)**
Open the **Actions** tab of this repository, click the latest successful
*Build Windows exe* run, and download **RemoteTyper-windows** under *Artifacts*.
It is a .zip that contains `RemoteTyper.exe`. To build again, click
*Run workflow* on the *Build Windows exe* page.

**Option B – build it on a Windows PC with Python**
1. Install Python for Windows from python.org (tick "Add python.exe to PATH").
2. Put `remote_typer.py` and `build_exe.bat` in one folder and double-click `build_exe.bat`.
3. The program is `dist\RemoteTyper.exe`. Copy that one file to the user's PC. Python is not needed there.

## Use

1. Paste the code into the box, or click **Open file…** (.sas, .txt and others).
   To type only part of it, select that part first.
2. Set **Start after (seconds)**, then click **Start typing**.
3. During the countdown, click inside the remote window, at the place where the code should go.
4. Wait. Don't touch the keyboard or mouse while it types.

**Stop:** press **Esc**, or move the mouse to the top-left corner of the screen.
Typing also **pauses** if another window becomes active, or if Ctrl, Alt, Shift or
the Windows key is held down. Click **Resume** to continue from the exact
character where it stopped. Click **Start over** to start again from the beginning.

## Settings

| Setting | What it does |
|---|---|
| Delay between keys | Lower is faster. If characters go missing in the remote session, increase it (try 30–50 ms). |
| Key hold time | How long each key stays pressed. Raise it to 10–20 ms if some keys are dropped. |
| Extra delay after Enter | Gives the remote editor time to process new lines. |
| Scan codes / Unicode | **Scan codes** acts like a real keyboard and works best through Remote Desktop, Citrix and VMware Horizon. Try **Unicode** only if scan codes give wrong characters. |
| Convert tabs to spaces | Tabs can trigger auto-complete or indentation in editors. |
| Replace curly quotes and dashes | Fixes “smart” quotes copied from Word or email, which break SAS code. |
| Remove leading indentation | Use this if the remote editor indents new lines automatically and the code ends up indented twice. |

Settings are saved in `%APPDATA%\RemoteTyper\settings.json`.

## Tips and known limits

- **Test first** in Notepad on the remote machine with a short piece of code.
- **Editor auto-features.** Auto-complete, auto-closing of brackets and quotes,
  and auto-indent in the remote editor can change the typed code (for example,
  an auto-complete pop-up can accept a suggestion when Enter is typed). Turn them
  off in the editor's settings while you use this tool, if the editor allows it.
- **Keyboard layout.** In Scan-code mode the local and remote keyboard layouts
  should be the same (for example both "US"). Otherwise symbols such as `"`, `@`, `\` may come out wrong.
- **Caps Lock** must be off; the program checks this before it starts.
- **Special characters** (é, °, µ …) may not type through some remote clients.
  The program warns you before it starts if the text has any.
- **Administrator windows.** Windows does not let a normal program type into a
  program that runs as administrator. In that case run RemoteTyper.exe as administrator too.
- **Antivirus / IT policy.** Unsigned .exe files built with PyInstaller are
  sometimes flagged by antivirus software or blocked by IT. If that happens, ask IT to approve it.
