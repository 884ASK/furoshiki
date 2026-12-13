"""Draw the karakusa (唐草) tile used by the screen.

  python3 scripts/make_karakusa.py "#2d7258" 4.5 > src/furoshiki/web/static/karakusa-dark.svg

A wavy vine with a large curl at each crest and a small leaf curl on the other side; the tile repeats.
"""
import math, sys
W, H, A, R = 120, 64, 9, 17
def d(pts):
    return "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in pts)
def curl(x0, y0, up, r0=R, turns=1.75, back=False):
    s = 1 if not back else -1          # +1: leaves heading +x
    pts = []
    n = 90
    for i in range(n + 1):
        th = i / n * turns * 2 * math.pi
        r = r0 * (1 - 0.8 * th / (turns * 2 * math.pi))
        if up:   # centre above, start at bottom of circle
            cx, cy = x0, y0 - r0; a = math.pi/2 - s*th
        else:
            cx, cy = x0, y0 + r0; a = -math.pi/2 + s*th
        pts.append((cx + r*math.cos(a), cy + r*math.sin(a)))
    return pts
paths = []
y0 = H/2
stem = [(x, y0 - A*math.sin(2*math.pi*x/W)) for x in range(-4, W+5, 2)]
paths.append(stem)
# top crest at x=W/4 (y0-A), bottom at 3W/4
paths.append(curl(W/4, y0 - A, True))
paths.append(curl(3*W/4, y0 + A, False))
# small leaf curls on the far side
paths.append(curl(W/4, y0 - A, False, r0=8, turns=1.0, back=True))
paths.append(curl(3*W/4, y0 + A, True, r0=8, turns=1.0, back=True))
out = []
for dx in (-W, 0, W):
    for dy in (-H, 0, H):
        for p in paths:
            out.append(d([(x+dx, y+dy) for x, y in p]))
stroke = sys.argv[1] if len(sys.argv) > 1 else "#fff"
sw = sys.argv[2] if len(sys.argv) > 2 else "4.5"
print(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}"><g fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round">' + "".join(f'<path d="{p}"/>' for p in out) + "</g></svg>")
