## Downloads

- **Windows:** `RemoteTyper-<version>-windows.exe`, a single program; no installation needed.
- **Mac (Apple silicon):** `RemoteTyper-<version>-mac.zip`; unzip it and move **Remote Typer** to *Applications*.

## First start

**Windows.** If "Windows protected your PC" appears, click **More info → Run anyway**.
The program is not signed with a paid certificate, so Windows warns about it the first time.

**Mac.**
1. Open the app. macOS blocks it the first time because it is not signed by a paid
   Apple developer account. Go to **System Settings › Privacy & Security** and click **Open Anyway**.
2. Click **Open Settings** in the orange banner and turn on **Remote Typer** under
   *Accessibility*, then quit and reopen the app. After installing a new version you may
   need to switch this setting off and on again.

## What's new in 2.3

Help for **Type key by key** in code editors, which often change typed code (extra indentation,
extra closing brackets). Everything new is optional and off by default, in the new
**Exact typing** tab. If you do not turn an option on, the app types exactly as before.

- **Fix editor auto-indent.** After each Enter the app presses Shift+Home, so your own indentation
  replaces the indentation that the editor added. For editors on Windows and Linux remote
  desktops (for example JupyterLab, VS Code, RStudio). Do not use it in a terminal or when typing
  into a Mac app.
- **At the end, delete everything after the cursor.** Removes closing brackets that the editor
  added by itself (Ctrl+Shift+End, then Delete). Use it only in an empty file or at the end of a file.
- **Type into a file in a Linux terminal.** The app types `cat > file`, your code, and
  `sha256sum file`. A terminal does not change what is typed, so the file is an exact copy, and
  the SHA-256 shown in the terminal must be the same as the one shown in the app.
- **Warning for Python** when *Remove indentation* is on: without its indentation, Python code
  can run without an error and still do something different.
- Fixed: after a pause in the short moment between the last key of a block and its Shift+Enter,
  Resume showed an error.

## What's in 2.2.1

- Fixed: on Mac, unticking **Keep this window on top** made the window disappear, and the Dock
  or ⌘Tab could not bring it back. The window now stays visible when you switch this option,
  and if it is ever hidden while the app is running, it comes back by itself.

## What's in 2.2

A visual redesign. Everything works as before; only the look changed.

- **Light and dark appearance.** Follows the system by default; choose Match system, Light or
  Dark from the new appearance button at the top right. The accent colour follows the one set
  in macOS or Windows settings.
- A cleaner, quieter look on both systems: the system font, one accent colour, simple line icons
  instead of emoji, and no gradients. New flat app icon.
- **Start, Stop and the status are always visible** at the bottom of the window. While sending,
  Stop becomes the prominent button. Paused, finished and error messages each have their own
  colour and icon.
- **Easier to read and to use with the keyboard:** stronger text contrast, a visible focus ring on
  every control, text sizes that follow the system font size, and **Ctrl+Tab** moves out of the
  code box (Tab still types a tab in the code).
- **Larger click targets:** controls are at least 32 px tall, and the arrow buttons of number
  boxes are wider.
- The *Method* and *Options* panels stack in narrow windows instead of scrolling sideways, and
  switching tabs or methods no longer moves the layout.
- Smaller fixes: Start is greyed out until there is code; Reload and Clear are greyed out when
  there is nothing to reload or clear; the speed preset shows *Standard* when the values match it;
  the *Extras* tab is now called *Shortcut and test*.

## What's in 2.1.1

- The window fits smaller screens (for example 1366×768 laptops): it opens at a size that
  fits and scrolls when needed, instead of squeezing the controls.
- Released under the MIT License.

## What's in 2.1

- One app for Windows and Mac, with the same window and settings.
- **Paste in chunks** (Ctrl+V / ⌘V) or **Type key by key**. Default: paste on Mac, typing on Windows.
- Load code by file path, Browse…, drag and drop, or paste; Recent files and Snippets menus.
- Optional extras (all off by default):
  - Start with a keyboard shortcut (Ctrl+Alt+P on Windows, ⌃⌥P on Mac) instead of a countdown.
  - Split the code into SAS steps (`run;` / `quit;`) or Jupyter cells (`# %%`), send one
    block per Start, and press Shift+Enter after each block.
  - Send a test line to check the keyboard layout and speed.
  - Speed presets: Careful, Standard, Quick.
- Stop anytime with Esc or by moving the pointer to the top-left corner of the screen.
