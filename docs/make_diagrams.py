"""Draws the README diagrams (light and dark) as SVG files next to this script.

    python docs/make_diagrams.py          # writes docs/how-it-works*.svg and docs/run-states*.svg
    python docs/make_diagrams.py --html   # also writes HTML pages for previewing them
"""
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent
WRITE_HTML = "--html" in sys.argv

THEMES = {
    "light": dict(paper="#FFFFFF", ink="#1C1F24", muted="#585E69", accent="#2F5BD3",
                  tint="rgba(47,91,211,0.07)", zfill="rgba(28,31,36,0.02)",
                  zline="rgba(28,31,36,0.14)", lead="rgba(28,31,36,0.40)",
                  tag="rgba(88,94,105,0.45)", tagacc="rgba(47,91,211,0.5)"),
    "dark": dict(paper="#0D1117", ink="#E6EDF3", muted="#9198A1", accent="#6E9BFF",
                 tint="rgba(110,155,255,0.12)", zfill="rgba(230,237,243,0.03)",
                 zline="rgba(230,237,243,0.16)", lead="rgba(230,237,243,0.45)",
                 tag="rgba(145,152,161,0.5)", tagacc="rgba(110,155,255,0.55)"),
}
SANS = "Inter, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
SERIF = "'Crimson Text', Georgia, 'Times New Roman', serif"


def markers(t):
    return (f'<marker id="arrow" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
            f'<polygon points="0 0, 8 3, 0 6" fill="{t["muted"]}"/></marker>'
            f'<marker id="arrow-accent" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
            f'<polygon points="0 0, 8 3, 0 6" fill="{t["accent"]}"/></marker>'
            f'<marker id="arrow-link" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
            f'<polygon points="0 0, 8 3, 0 6" fill="{t["accent"]}"/></marker>')


def label(t, cx, y, text, color=None, w=None):
    """Arrow label: paper mask (top at y) and text."""
    w = w or int(len(text) * 6.6 + 12)
    return (f'<rect x="{cx - w // 2}" y="{y}" width="{w}" height="14" rx="2" fill="{t["paper"]}"/>'
            f'<text x="{cx}" y="{y + 11}" fill="{color or t["muted"]}" font-size="10" font-weight="600" '
            f'font-family="{SANS}" text-anchor="middle" letter-spacing="0.08em">{text}</text>')


def node(t, x, y, w, h, tag, name, subs, focal=False):
    stroke = t["accent"] if focal else t["muted"]
    fill = t["tint"] if focal else t["paper"]
    tagw = int(len(tag or "") * 6 + 12)
    cx = x + w // 2
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{t["paper"]}"/>',
           f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" stroke="{stroke}" '
           f'stroke-width="{1.4 if focal else 1}"/>']
    if tag:
        out += [f'<rect x="{x + 8}" y="{y + 8}" width="{tagw}" height="14" rx="2" fill="none" '
                f'stroke="{t["tagacc"] if focal else t["tag"]}" stroke-width="0.8"/>',
                f'<text x="{x + 8 + tagw / 2}" y="{y + 18}" fill="{stroke}" font-size="8" font-family="{SANS}" '
                f'text-anchor="middle" letter-spacing="0.08em">{tag}</text>']
    top = y + h / 2 + (6 if subs else 4) - 7 * len(subs)
    out.append(f'<text x="{cx}" y="{top:.0f}" fill="{t["ink"]}" font-size="15" font-weight="600" '
               f'font-family="{SANS}" text-anchor="middle">{name}</text>')
    for i, s in enumerate(subs):
        out.append(f'<text x="{cx}" y="{top + 19 + 15 * i:.0f}" fill="{t["muted"]}" font-size="11" '
                   f'font-family="{SANS}" text-anchor="middle">{s}</text>')
    return "".join(out)


def zone(t, x, y, w, h, name, dashed=False):
    lw = int(len(name) * 8 + 20)
    d = ' stroke-dasharray="5,4"' if dashed else ""
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{t["zfill"]}" '
            f'stroke="{t["zline"]}" stroke-width="0.8"{d}/>'
            f'<rect x="{x + 16}" y="{y + 4}" width="{lw}" height="16" rx="2" fill="{t["paper"]}"/>'
            f'<text x="{x + 16 + lw / 2}" y="{y + 16}" fill="{t["muted"]}" font-size="10" font-weight="600" '
            f'font-family="{SANS}" text-anchor="middle" letter-spacing="0.12em">{name}</text>')


def callout(t, lines, x, y, anchor="start"):
    return "".join(f'<text x="{x}" y="{y + 18 * i}" fill="{t["ink"]}" font-size="15" font-style="italic" '
                   f'font-family="{SERIF}" text-anchor="{anchor}">{s}</text>' for i, s in enumerate(lines))


def svg(slug, title, desc, w, h, t, body):
    return (f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-labelledby="{slug}-title {slug}-desc">'
            f'<title id="{slug}-title">{title}</title><desc id="{slug}-desc">{desc}</desc>'
            f'<defs>{markers(t)}</defs><rect width="100%" height="100%" fill="{t["paper"]}"/>'
            f'{body}</svg>')


def how_it_works(t, slug):
    b = []
    b.append(zone(t, 20, 40, 420, 200, "YOUR COMPUTER"))
    b.append(zone(t, 540, 40, 200, 200, "REMOTE DESKTOP", dashed=True))
    # arrows before nodes
    b.append(f'<line x1="188" y1="140" x2="262" y2="140" stroke="{t["muted"]}" stroke-width="1.4" marker-end="url(#arrow)"/>')
    b.append(label(t, 224, 116, "LOAD", w=40))
    b.append(f'<line x1="416" y1="140" x2="562" y2="140" stroke="{t["accent"]}" stroke-width="2" marker-end="url(#arrow-accent)"/>')
    b.append(label(t, 490, 116, "KEYS OR PASTE", t["accent"], w=100))
    b.append(node(t, 44, 92, 144, 96, "INPUT", "Your code", ["SAS, Python or R", "file or pasted text"]))
    b.append(node(t, 264, 92, 152, 96, "APP", "Remote Typer", ["pastes in chunks or", "types key by key"], focal=True))
    b.append(node(t, 564, 92, 152, 96, "REMOTE", "Remote window", ["Citrix, VMware, RDP", "or a browser"]))
    # callouts
    b.append(f'<path d="M 244 274 Q 332 262 340 196" fill="none" stroke="{t["lead"]}" stroke-width="1" stroke-dasharray="4,3"/>')
    b.append(f'<circle cx="340" cy="194" r="2.4" fill="{t["ink"]}"/>')
    b.append(callout(t, ["Stop anytime: press Esc, or move", "the pointer to the top-left corner."], 28, 284))
    b.append(f'<path d="M 578 274 Q 496 250 490 146" fill="none" stroke="{t["lead"]}" stroke-width="1" stroke-dasharray="4,3"/>')
    b.append(f'<circle cx="490" cy="140" r="3" fill="{t["ink"]}"/>')
    b.append(callout(t, ["One way only: nothing is read", "back from the remote computer."], 732, 284, "end"))
    return svg(slug, "How Remote Typer works",
               "Code on your computer is loaded into Remote Typer, which pastes it in chunks or types it key by "
               "key into a remote desktop window; nothing is read back, and Esc or the top-left screen corner "
               "stops it at any time.", 760, 328, t, "".join(b))


def run_states(t, slug):
    b = []
    m, a = t["muted"], t["accent"]
    # SHORTCUT (optional): Ready top -> over the row -> Sending top
    b.append(f'<path d="M 116,84 V 52 Q 116,44 124,44 H 588 Q 596,44 596,52 V 82" fill="none" stroke="{m}" '
             f'stroke-width="1.2" stroke-dasharray="5,4" marker-end="url(#arrow)"/>')
    b.append(label(t, 356, 22, "SHORTCUT, NO COUNTDOWN", w=168))
    # START: Ready -> Countdown (upper lane)
    b.append(f'<line x1="192" y1="108" x2="282" y2="108" stroke="{m}" stroke-width="1.4" marker-end="url(#arrow)"/>')
    b.append(label(t, 236, 86, "START", w=48))
    # CANCEL: Countdown -> Ready (lower lane, dashed)
    b.append(f'<line x1="284" y1="132" x2="194" y2="132" stroke="{m}" stroke-width="1.2" stroke-dasharray="5,4" marker-end="url(#arrow)"/>')
    b.append(label(t, 238, 140, "STOP", w=40))
    # TIME UP: Countdown -> Sending
    b.append(f'<line x1="432" y1="120" x2="522" y2="120" stroke="{m}" stroke-width="1.4" marker-end="url(#arrow)"/>')
    b.append(label(t, 476, 98, "TIME UP", w=60))
    # DONE: Sending -> Finished
    b.append(f'<line x1="672" y1="120" x2="762" y2="120" stroke="{m}" stroke-width="1.4" marker-end="url(#arrow)"/>')
    b.append(label(t, 716, 98, "DONE", w=40))
    # STOP OR PAUSE: Sending bottom -> down -> left into Waiting right edge
    b.append(f'<path d="M 640,156 V 268 Q 640,276 632,276 H 574" fill="none" stroke="{m}" stroke-width="1.4" marker-end="url(#arrow)"/>')
    b.append(label(t, 698, 208, "STOP OR PAUSE", w=100))
    # RESUME: Waiting top -> Countdown bottom (accent: the path back)
    b.append(f'<line x1="408" y1="240" x2="408" y2="158" stroke="{a}" stroke-width="2" marker-end="url(#arrow-accent)"/>')
    b.append(label(t, 368, 192, "RESUME", a, w=56))
    # START OVER: Waiting left -> left -> up into Ready bottom
    b.append(f'<path d="M 370,276 H 124 Q 116,276 116,268 V 158" fill="none" stroke="{m}" stroke-width="1.4" marker-end="url(#arrow)"/>')
    b.append(label(t, 244, 252, "START OVER", w=84))
    # nodes
    b.append(node(t, 40, 84, 152, 72, None, "Ready", ["button: Start"]))
    b.append(node(t, 284, 84, 148, 72, None, "Countdown", ["click remote window"]))
    b.append(node(t, 524, 84, 148, 72, None, "Sending", ["pasting or typing"], focal=True))
    b.append(node(t, 764, 84, 156, 72, None, "Finished", ["the whole code is sent"]))
    b.append(node(t, 372, 240, 200, 72, None, "Waiting", ["stopped, paused or block sent", "button: Resume or Next block"]))
    # callout
    b.append(callout(t, ["Pauses by itself if another window becomes", "active or a modifier key is held down."], 920, 336, "end"))
    return svg(slug, "Start, stop and resume in Remote Typer",
               "Start leads to a countdown and then sending; Esc, the top-left corner, another active window or the "
               "Stop button moves to Waiting, from which Resume continues and Start over begins again; the optional "
               "shortcut starts sending without a countdown.", 960, 368, t, "".join(b))


HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title><style>*{{box-sizing:border-box;margin:0;padding:0}}body{{background:{paper};padding:1rem}}
.diagram-container{{width:100%;overflow-x:auto}}svg{{width:100%;min-width:{w}px;height:auto;display:block}}
@media print{{.diagram-container{{overflow-x:visible}}svg{{min-width:0}}}}</style></head>
<body><div class="diagram-container">{svg}</div></body></html>"""

for name, fn, w, title in (("how-it-works", how_it_works, 760, "How Remote Typer works"),
                           ("run-states", run_states, 960, "Start, stop and resume")):
    for scheme, t in THEMES.items():
        stem = name if scheme == "light" else f"{name}-dark"
        s = fn(t, stem)
        (OUT / f"{stem}.svg").write_text(s + "\n", encoding="utf-8")
        if WRITE_HTML:
            (OUT / f"{stem}.html").write_text(HTML.format(title=title, paper=t["paper"], w=w, svg=s), encoding="utf-8")
print("Diagrams written to", OUT)
