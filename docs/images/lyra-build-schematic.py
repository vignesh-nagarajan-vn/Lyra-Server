"""Isometric, to-scale schematic of Lyra in the NZXT H5 Flow (2024).

World coords in mm: d = rear->front (0..D), w = glass side->board side (0..W), h = up.
Viewer looks from the glass side and the front, so visible box faces are w=min, h=max, d=max.
Usage: lyra-build-schematic.py OUT.svg [--single]   (--single: one MI25, fans zip-tied to the card, no duct)
"""
import sys

SINGLE = "--single" in sys.argv[2:]

S = 0.9                      # px per mm
X0, Y0 = 520.0, 610.0        # screen point of (d=0, w=0, h=0)
C, SN = 0.8660254 * S, 0.5 * S
D, W, H = 430, 225, 465      # H5 Flow 2024 outer size
WIDTH, HEIGHT = 1577, 860

out = []


def P(d, w, h):
    return (X0 + C * d + C * w, Y0 + SN * d - SN * w - S * h)


def pts(*ps):
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in ps)


def poly(ps, fill, stroke="#2b2b2b", sw=1.0, extra=""):
    out.append(f'<polygon points="{pts(*ps)}" fill="{fill}" stroke="{stroke}" '
               f'stroke-width="{sw}" stroke-linejoin="round" {extra}/>')


def line(a, b, stroke, sw=1.0, extra=""):
    out.append(f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{b[0]:.1f}" y2="{b[1]:.1f}" '
               f'stroke="{stroke}" stroke-width="{sw}" {extra}/>')


def box(d0, d1, w0, w1, h0, h1, side, top, front, stroke="#2b2b2b"):
    poly([P(d1, w0, h0), P(d0, w0, h0), P(d0, w0, h1), P(d1, w0, h1)], side, stroke)
    poly([P(d1, w0, h1), P(d0, w0, h1), P(d0, w1, h1), P(d1, w1, h1)], top, stroke)
    poly([P(d1, w0, h0), P(d1, w1, h0), P(d1, w1, h1), P(d1, w0, h1)], front, stroke)


def fan_d(d0, d1, w0, w1, h0, h1):
    """Fan blowing along d (face on the d=max side)."""
    box(d0, d1, w0, w1, h0, h1, "#44484c", "#55595d", "#3a3d40")
    cw, ch, r = (w0 + w1) / 2, (h0 + h1) / 2, (w1 - w0) / 2 - 6
    import math
    ring = [P(d1, cw + r * math.cos(t / 24 * 2 * math.pi), ch + r * math.sin(t / 24 * 2 * math.pi))
            for t in range(24)]
    poly(ring, "none", "#8a9097", 0.9)


def fan_h(d0, d1, w0, w1, h0, h1):
    """Fan blowing along h (face on top)."""
    box(d0, d1, w0, w1, h0, h1, "#44484c", "#55595d", "#3a3d40")
    import math
    cd, cw, r = (d0 + d1) / 2, (w0 + w1) / 2, (d1 - d0) / 2 - 6
    ring = [P(cd + r * math.cos(t / 24 * 2 * math.pi), cw + r * math.sin(t / 24 * 2 * math.pi), h1)
            for t in range(24)]
    poly(ring, "none", "#8a9097", 0.9)


def arrow(a, b, color, mid):
    line(a, b, "#fff", 7.5, 'stroke-linecap="round" marker-end="url(#ah-halo)"')
    line(a, b, color, 3.5, f'marker-end="url(#{mid})"')


# ---- layout (mm) ----
TRAY = 200                        # board plane (w)
BOARD = dict(d0=12, d1=256, h0=135, h1=440)       # ATX 244 x 305
PITCH = 20.32


def slot_h(k):                    # connector height for ATX slot position k (1 = top)
    return BOARD["h0"] + 12 + (7 - k) * PITCH


CARD_D0, CARD_D1 = 12, 279        # 267 mm card from the rear bracket
CARD_W0 = TRAY - 111
cards = []
for k in ((1,) if SINGLE else (4, 1)):   # draw the lower card first
    top = slot_h(k) + 2
    cards.append((k, top - 40, top))
c2, c1 = cards[0], cards[-1]
DUCT0, DUCT1 = (CARD_D1, CARD_D1) if SINGLE else (CARD_D1, CARD_D1 + 45)
gap_mid = (c2[2] + c1[1]) / 2
span_mid = (c2[1] + c1[2]) / 2
FW0, FW1 = TRAY - 120, TRAY
FH0, FH1 = span_mid - 60, span_mid + 60
F1 = (DUCT1, DUCT1 + 25)
F2 = (DUCT1 + 25, DUCT1 + 50)
FRONT_FAN = (D - 30, D - 5)

# ---- svg ----
out.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
           f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="Roboto, Arial, Helvetica, sans-serif" '
           f'font-size="21" fill="#202124">')
out.append('<defs>'
           '<marker id="ah-1a73e8" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="4" markerHeight="4" '
           'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#1a73e8"/></marker>'
           '<marker id="ah-halo" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="3.2" markerHeight="3.2" '
           'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#fff"/></marker>'
           '<marker id="ah-e53935" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="4" markerHeight="4" '
           'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#e53935"/></marker>'
           f'<clipPath id="front"><polygon points="{pts(P(D,0,0),P(D,W,0),P(D,W,H),P(D,0,H))}"/></clipPath>'
           '</defs>')
out.append(f'<rect x="0.5" y="0.5" width="{WIDTH-1}" height="{HEIGHT-1}" rx="12" fill="#ffffff" stroke="#dadce0"/>')

# walls: floor, rear, board side
poly([P(D, 0, 0), P(0, 0, 0), P(0, W, 0), P(D, W, 0)], "#e9ecef", "#9aa0a6")
poly([P(0, 0, 0), P(0, W, 0), P(0, W, H), P(0, 0, H)], "#e3e6ea", "#9aa0a6")
poly([P(D, W, 0), P(0, W, 0), P(0, W, H), P(D, W, H)], "#edf0f2", "#9aa0a6")

# rear expansion slot covers (7)
for k in range(1, 8):
    hk = slot_h(k)
    poly([P(0.5, 112, hk - 16), P(0.5, 192, hk - 16), P(0.5, 192, hk), P(0.5, 112, hk)],
         "#d6d9dd", "#a0a6ac", 0.8)

# motherboard
b = BOARD
box(b["d0"], b["d1"], TRAY - 4, TRAY, b["h0"], b["h1"], "#2c5a47", "#2c5a47", "#2c5a47")
poly([P(b["d1"], TRAY - 4, b["h0"]), P(b["d0"], TRAY - 4, b["h0"]),
      P(b["d0"], TRAY - 4, b["h1"]), P(b["d1"], TRAY - 4, b["h1"])], "#1f4a3a")
# PCIe slots on the board (full-length at 1, 4, 6; x1 at 2, 3, 5)
for k, full in ((1, True), (2, False), (3, False), (4, True), (5, False), (6, True)):
    hk = slot_h(k)
    d_end = 30 + (89 if full else 25)
    poly([P(d_end, TRAY - 5, hk - 3), P(30, TRAY - 5, hk - 3), P(30, TRAY - 5, hk + 3), P(d_end, TRAY - 5, hk + 3)],
         "#c9cdd2" if full else "#16382b", "#16382b", 0.6)
# chipset heatsink
poly([P(200, TRAY - 5, 150), P(165, TRAY - 5, 150), P(165, TRAY - 5, 200), P(200, TRAY - 5, 200)],
     "#3c6a56", "#16382b", 0.8)

# PSU (TX750 160 x 150 x 86) bottom rear, and empty bottom fan mount
box(10, 170, 35, 185, 3, 89, "#3a3d40", "#4a4e52", "#2f3235")
poly([P(320, 50, 0.5), P(200, 50, 0.5), P(200, 170, 0.5), P(320, 170, 0.5)], "none", "#8a9097", 1.2,
     'stroke-dasharray="5 4"')
# SSD on the floor at the front
box(330, 430 - 30 - 0, 60, 130, 0, 7, "#bfc3c7", "#d7dadd", "#d7dadd", "#555")

# rear exhaust fan (120, included)
fan_d(1, 26, 40, 160, 300, 420)

# CPU cooler (AX120 R SE: 148 tall, 120 wide, 71 deep with fan)
socket_d, socket_h = 112, 352
box(socket_d - 36, socket_d + 35, TRAY - 148, TRAY - 4, socket_h - 62, socket_h + 62,
    "#5a5f64", "#6b7075", "#4d5257")
for i in range(1, 12):
    hh = socket_h - 62 + i * 10.3
    line(P(socket_d + 35, TRAY - 148, hh), P(socket_d - 36, TRAY - 148, hh), "#80868b", 0.9)

# RAM: two 8 GB sticks (DIMM slots A2 and B2)
for d0 in (178, 197):
    box(d0, d0 + 8, TRAY - 42, TRAY - 4, 300, 433, "#2b2e31", "#1b1d1f", "#1b1d1f", "#111")

# top exhaust fans (2x P12), see-through so the cooler shows
out.append('<g opacity="0.55">')
fan_h(60, 180, 45, 165, H - 27, H - 2)
fan_h(190, 310, 45, 165, H - 27, H - 2)
out.append('</g>')

# cards, lower first
for k, h0, h1 in cards:
    box(CARD_D0, CARD_D1, CARD_W0, TRAY - 4, h0, h1, "#d9372c", "#c62828", "#b71c1c")
    for i in range(1, 16):
        dd = CARD_D1 - i * 16.7
        line(P(dd, CARD_W0, h0 + 3), P(dd, CARD_W0, h1 - 3), "#f07a6e", 0.9)

if not SINGLE:
  # duct: tapers from the two card ends (w CARD_W0..TRAY, h c2.bottom..c1.top) to the 120 mm fan face
  poly([P(DUCT1, FW0, FH0), P(DUCT0, CARD_W0, c2[1]), P(DUCT0, CARD_W0, c1[2]), P(DUCT1, FW0, FH1)], "#f2b233")
  poly([P(DUCT1, FW0, FH1), P(DUCT0, CARD_W0, c1[2]), P(DUCT0, TRAY - 4, c1[2]), P(DUCT1, FW1, FH1)], "#f7c95c")
  line(P(DUCT1, FW0, span_mid), P(DUCT0, CARD_W0, gap_mid), "#8a5a00", 1.4, 'stroke-dasharray="6 4"')

# duct fans in series, then the case's front intake fan
fan_d(F1[0], F1[1], FW0, FW1, FH0, FH1)
fan_d(F2[0], F2[1], FW0, FW1, FH0, FH1)
fan_d(FRONT_FAN[0], FRONT_FAN[1], FW0 - 10, FW1 - 10, FH0, FH1)

# front mesh panel (dots) and case outline
dots = []
for wi in range(0, W + 1, 9):
    for hi in range(0, H + 1, 9):
        x, y = P(D, wi + 3, hi + 3)
        dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="0.9"/>')
out.append('<g fill="#8b5a2b" fill-opacity="0.25" clip-path="url(#front)">' + "".join(dots) + "</g>")
for a, bb in [((D, 0, 0), (D, W, 0)), ((D, 0, 0), (D, 0, H)), ((D, 0, H), (D, W, H)), ((D, W, 0), (D, W, H)),
              ((0, 0, H), (D, 0, H)), ((0, 0, 0), (D, 0, 0)), ((0, 0, H), (0, W, H)), ((0, W, H), (D, W, H))]:
    line(P(*a), P(*bb), "#9aa0a6", 1.0, 'stroke-dasharray="3 3"' if a[1] == 0 and bb[1] == 0 and a[0] != bb[0] else "")

# airflow
fc_h = span_mid
arrow(P(D + 95, 105, fc_h), P(D + 8, 105, fc_h), "#1a73e8", "ah-1a73e8")
arrow(P(D + 95, 165, fc_h), P(D + 8, 165, fc_h), "#1a73e8", "ah-1a73e8")
for k, h0, h1 in cards:
    arrow(P(-4, 150, (h0 + h1) / 2), P(-85, 150, (h0 + h1) / 2), "#e53935", "ah-e53935")
arrow(P(-4, 100, 360), P(-85, 100, 360), "#e53935", "ah-e53935")
for dd in (120, 250):
    arrow(P(dd, 105, H + 2), P(dd, 105, H + 120), "#e53935", "ah-e53935")

# labels
LX, RX = 430.0, 1150.0


def spread(items, gap=34):
    ys, last = [], -1e9
    for _, (x, y) in items:
        y = max(y + 7, last + gap)
        ys.append(y)
        last = y
    return ys


left = [
    ("2× top exhaust fans", P(185, 45, H - 2)),
    ("Rear exhaust fan (120 mm, included)", P(13, 40, 360)),
    ("CPU cooler + TF4 paste", P(socket_d - 36, TRAY - 148, socket_h + 20)),
    ("Hot air out card brackets", P(-60, 150, (c1[1] + c1[2]) / 2)),
    ("MI25 #1 · slot 1 · 140 W", P(90, CARD_W0, (c1[1] + c1[2]) / 2)),
] + ([("Slot 4 empty until card 2", P(1, 114, slot_h(5) - 8))] if SINGLE else [
    ("MI25 #2 · slot 4 · one-slot air gap", P(90, CARD_W0, (c2[1] + c2[2]) / 2))]) + [
    ("750 W PSU (bottom rear)", P(10, 35, 50)),
    ("Bottom fan mount (spare fan can go here)", P(260, 50, 0.5)),
]
right = [
    ("2× 8 GB DDR4 (from Krish)", P(205, TRAY - 42, 420)),
    ("MSI Z270 Gaming M5, ATX (from Krish)", P(240, TRAY - 4, 420)),
] + ([] if SINGLE else [("Printed duct with divider", P(300, 150, (c1[2] + FH1) / 2))]) + [
    ("2× 120 mm fans zip-tied to the card" if SINGLE else "2× 120 mm fans in series (push)",
     P(F2[1], FW0 + 20, FH1 - 10)),
    ("Cool air in", P(D + 60, 165, fc_h)),
    ("Included 120 mm front intake", P(FRONT_FAN[1], FW0, FH0 + 15)),
    ("Mesh front panel", P(D, W - 5, 60)),
    ("256 GB SSD", P(380, 60, 7)),
]
for group, x, anchor in ((left, LX, "end"), (right, RX, "start")):
    ys = spread(group)
    out.append("<g>")
    for (text, (px, py)), ty in zip(group, ys):
        tx = x + (8 if anchor == "end" else -8)
        out.append(f'<line x1="{tx:.1f}" y1="{ty - 7:.1f}" x2="{px:.1f}" y2="{py:.1f}" stroke="#777" stroke-width="1"/>')
        out.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3" fill="#222" stroke="#fff" stroke-width="1"/>')
        out.append(f'<text x="{x:.1f}" y="{ty:.1f}" text-anchor="{anchor}">{text}</text>')
    out.append("</g>")

out.append(f'<text x="{WIDTH/2:.1f}" y="{HEIGHT-16}" text-anchor="middle" font-size="18" fill="#80868b">'
           + ("Single-GPU build · " if SINGLE else "") + "NZXT H5 Flow (2024), seen through the glass side (front on the right) · parts to scale · "
           "blue = cool intake, red = exhaust</text>")
out.append("</svg>")
open(sys.argv[1], "w", encoding="utf-8", newline="\n").write("\n".join(out) + "\n")
