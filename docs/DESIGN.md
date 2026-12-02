# Remote Typer design guide

The look of Remote Typer 2.2 and later. All values live in `remote_typer_app.py`
(`BASE_TOKENS`, `METRICS`, `make_tokens`, `font_sizes`, `build_style`); this page explains them.
Change the code and this page together.

## Direction: a quiet native utility

Remote Typer is a small tool that people open, set up once and then use while their attention is
on another window (the remote desktop). So the window stays calm and gets out of the way:

- one accent colour, used only for the main action, the current selection, focus and progress;
- the system font, system light/dark setting and system accent colour, so it feels at home on
  macOS and on Windows;
- no gradients, shadows or emoji; simple line icons (Lucide);
- the one bold element is the **Start** button and the status next to it.

## Colour tokens

Text colours meet WCAG 2.1 AA (4.5:1) on every background they are used on; control borders
and focus rings meet 3:1. `make_tokens` darkens or lightens the system accent automatically
until these ratios are met.

| Token | Light | Dark | Used for |
|---|---|---|---|
| `bg` | #F2F2F5 (Mac) / #F3F3F3 (Windows) | #1E1E21 / #202020 | Window background |
| `surface` | #FFFFFF | #29292D | Panels, action bar, buttons |
| `field` | #FFFFFF | #202023 | Text boxes, number boxes, lists |
| `sunken` | #F4F4F7 | #242427 | Method switch track, progress track |
| `text` | #1C1F24 | #EDEDF0 | Body text |
| `muted` | #585E69 | #A8ACB5 | Hints, captions, icons |
| `line` | #DCDEE3 | #3B3C41 | Panel edges, dividers |
| `line_strong` | #8B919B | #7C808A | Borders of controls and checkboxes (≥ 3:1) |
| `accent` | system accent, else #2F5BD3 | same | Start button, checked boxes, progress |
| `accent_text` | accent, darkened to 4.5:1 | accent, lightened to 4.5:1 | Selected tab and method, focus ring |
| `success` | #1C7A3A | #5CC27C | "Finished" status |
| `warning` | #8F5200 | #E4A84A | "Paused" and warning status |
| `danger` | #B8322A | #F27A6F | Error status, Stop text |
| `danger_fill` | #B8322A | #C4372E | Stop button while sending |

## Type

The system font (SF Pro on macOS, Segoe UI on Windows) at the size the system uses, so text
settings carry over. On Windows the classic 9 pt default is scaled to 10.5 pt (14 px, the Windows
11 body size). Code uses SF Mono or Menlo on macOS, Cascadia Mono or Consolas on Windows.

| Role | Size | Weight |
|---|---|---|
| Title | body × 1.55 | Semibold |
| Section heading (Code, Method, Options) | body × 1.08 | Semibold, sentence case |
| Body, labels, buttons | body | Regular / Medium |
| Hints, statistics, footer | body × 0.92 | Regular, `muted` |

## Spacing and shape

A 4-pixel grid: 4, 8, 12, 16, 20 px. Panels have 16 px padding and 12 px between them.
Controls are at least 32 px tall on both systems: the app is an accessibility aid, and larger
targets help people with limited motor control.

| | macOS | Windows |
|---|---|---|
| Control corner radius | 7 px | 5 px |
| Panel corner radius | 10 px | 8 px |
| Control height (approx.) | 32 px | 32 px |
| Number-box arrow buttons | 24 px wide | 24 px wide |
| Checkbox size | 16 px | 16 px |

## Components and states

| Component | States |
|---|---|
| **Start** (primary) | Accent fill, white text. Disabled (no code, or sending): neutral, readable label such as "Pasting…". |
| **Stop** | Idle: outline, greyed out (disabled). While sending: filled red, white text, the most prominent button. |
| Secondary buttons | Surface with a `line_strong` border; hover and pressed darken; disabled fades. |
| Quiet buttons (Clear) | No border until hovered; greyed out when there is nothing to clear. |
| Checkbox | 16 px box; checked = accent fill with a white tick. The focus ring surrounds the whole row, so it is clear on checked boxes too. |
| Options tabs | The tab area keeps the height of its tallest page, so switching tabs does not move anything. |
| Method switch | Two segments on a `sunken` track; the chosen one is raised with `accent_text`. |
| Status | Semibold text with an icon and colour: busy (accent), finished (green), paused/warning (amber), error (red). Never colour alone. When idle it says whether code is loaded. |
| Progress | Shown only while sending or paused; keeps its space so the window does not jump. |

## Layout

```
[logo] Remote Typer                                   [appearance] [about]
       Sends your code to a remote desktop…
┌ Code ───────────────────────────────── [Recent] [Snippets] ┐
│ [file path ……………………………] [Load] [Browse…] [Reload]          │
│ ┌ code ───────────────────────────────────────────────┐    │
│ └─────────────────────────────────────────────────────┘    │
│ 16 lines, 319 characters. Ready: …        example.sas Clear │
└────────────────────────────────────────────────────────────┘
┌ Method ─────────────────────┐ ┌ Options ──────────────────┐
│ [Paste in chunks|Type keys] │ │ Run · Blocks · Shortcut…  │
└─────────────────────────────┘ └───────────────────────────┘
═══════════════ fixed action bar (always visible) ═══════════════
[▶ Start] [■ Stop] [↺ Start over]   (icon) status message
▬▬▬▬▬▬▬▬▬▬▬▬ progress ▬▬▬▬▬▬▬▬▬▬▬▬
Stop anytime: press Esc, or move the pointer…              Version
```

The window opens wide and tall enough to show everything when the screen allows it (this depends
on the system font size: about 1020 × 860 on macOS, 1070 × 930 on Windows). When the Method and
Options panels would not fit next to each other, they stack. On small screens the page scrolls;
nothing is ever cut off.

## Accessibility rules

- Contrast: text ≥ 4.5:1, control borders and focus rings ≥ 3:1 (checked in light and dark, and
  for accent text on the soft accent background of selected tabs; tested with blue, graphite,
  yellow and pink system accents).
- Every control can be reached with Tab and shows a 2 px focus ring. Buttons take focus from the
  keyboard only, so the ring does not appear after a mouse click.
- In the code box, Tab types a tab; **Ctrl+Tab** moves to the next control (no keyboard trap).
- Icon-only buttons have accessible names (Appearance, About Remote Typer).
- Status is shown with an icon and words, not colour alone.
- Text sizes follow the system font size.

## Appearance setting

Stored as `appearance` = `system` (default), `light` or `dark`. With Qt 6.8 or later the
title bar and native dialogs follow the choice too.

## Icons

[Lucide](https://lucide.dev) line icons (ISC License, see `THIRD_PARTY_NOTICES.md`), embedded in
`ICONS` and drawn in the theme colours at 2× resolution. Add new icons from the same set only.
