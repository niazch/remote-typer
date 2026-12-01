# Remote Typer — by Niaz

Sends code (SAS, Python, …) into a remote desktop window where typing by hand
is slow. There are two programs:

| | Windows (`RemoteTyper.exe`) | Mac (`Remote Typer.app`, Apple silicon) |
|---|---|---|
| Source | `remote_typer.py` | `remote_typer_mac.py` |
| Methods | Type key by key | **Paste in chunks** (default) or type key by key |
| Load code | Paste, Open file… | Paste, file path, Browse…, drag and drop |
| Build | *Build Windows exe* workflow | *Build Mac app* workflow |

## Get the programs

Open the **Actions** tab, click the latest successful run of
*Build Windows exe* or *Build Mac app*, and download the file under *Artifacts*
(a .zip). To build again, click *Run workflow* on that workflow's page.

## Mac app

### First start (one time)
1. Unzip `RemoteTyper-mac.zip` and move **Remote Typer** to *Applications*.
2. Open it. macOS blocks it because it is not signed by a paid Apple developer
   account. Open **System Settings › Privacy & Security**, scroll down and click
   **Open Anyway**.
3. Allow keyboard control: click **Open Settings** in the orange banner and turn on
   **Remote Typer** under *Accessibility*. Quit and reopen the app.
   After installing a new build, you may need to switch this off and on again.

### Use
1. Load the code: drag a file onto the window, type or paste its path and press
   **Load**, click **Browse…**, or paste the code into the box. Select some lines
   to send only those. If the loaded file changes on disk, **Start** uses the
   newest version (unless you edited the code in the box).
2. Choose the method:
   - **Paste in chunks** copies *N* lines at a time to the clipboard and presses ⌘V.
     Same as the old AppleScript: 20 lines, 0.5 s wait after copying, 0.8 s between
     chunks, Return (CR) line breaks. Your clipboard is put back afterwards.
   - **Type key by key** presses one key per character. Use it where paste is blocked.
3. Press **Start**, then click inside the remote window during the countdown.
4. With *Press Shift+Enter at the end* ticked, it runs the Jupyter cell when finished.

## Windows program

1. Paste the code into the box, or click **Open file…**. To type only part of it,
   select that part first.
2. Set **Start after (seconds)**, then click **Start typing**.
3. During the countdown, click inside the remote window where the code should go.
4. Wait. Don't touch the keyboard or mouse while it types.

To build it yourself on a Windows PC with Python: put `remote_typer.py` and
`build_exe.bat` in one folder and double-click `build_exe.bat`. The program is
`dist\RemoteTyper.exe`.

## Stopping (both programs)

Press **Esc**, or move the pointer to the **top-left corner** of the screen.
It also **pauses** if another window or app becomes active, or if
Ctrl/Alt/Shift/Cmd/Option is held down. **Resume** continues from where it
stopped; **Start over** starts from the beginning.

## Settings (typing)

| Setting | What it does |
|---|---|
| Delay between keys | Lower is faster. If characters go missing, increase it (try 30–50 ms). |
| Key hold time | How long each key stays pressed. Raise it to 10–20 ms if keys are dropped. |
| Extra delay after Enter | Gives the remote editor time to process new lines. |
| Convert tabs to spaces | Tabs can trigger auto-complete or indentation in editors. |
| Replace curly quotes and dashes | Fixes “smart” quotes copied from Word or email, which break code. |
| Remove leading indentation | Use this if the remote editor indents new lines itself. |

## Tips and known limits

- **Test first** in a plain text editor on the remote machine with a short piece of code.
- **Editor auto-features.** Auto-complete, auto-closing brackets/quotes and
  auto-indent in the remote editor can change typed code. Turn them off while
  typing, if the editor allows it. (Pasting is not affected.)
- **Keyboard layout.** When typing, the local and remote keyboard layouts should
  match (for example both "US"). Otherwise symbols such as `"`, `@`, `\` may come out wrong.
- **Caps Lock** must be off for typing; both programs check this.
- **Special characters** (é, °, µ …) may not type through some remote clients.
  Both programs warn you before typing if the text has any.
- **Windows: administrator windows.** Windows does not let a normal program type
  into a program that runs as administrator. Run RemoteTyper.exe as administrator too.
- **Antivirus / IT policy.** Unsigned programs are sometimes flagged or blocked.
  If that happens, ask IT to approve them.
