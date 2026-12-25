"""Build the two decorative Jiangnan landscapes from deterministic SVG paths."""

import random
from pathlib import Path


def draw(morning):
    # 使用固定种子，重复生成同一时段的图形时不会随机改变布局。
    r = random.Random(44 if morning else 22)
    sky, water, hills, ink, land, tint, cloud = (
        (
            ["#a5b7df", "#f2bac6", "#ffceab", "#ffe9bf"],
            ["#ffe1bf", "#e4bcc3", "#a9a9c9"],
            ["#d2a1ae", "#bb94b1", "#9085a6", "#6d7099"],
            "#494e71",
            "#686589",
            "#f9eee9",
            "#fff5db",
        )
        if morning
        else (
            ["#f19389", "#ffaf7d", "#ffcf85", "#ffedb5"],
            ["#ffdfa6", "#f5ad81", "#d9857a"],
            ["#ed9776", "#d3796c", "#ad656c", "#915666"],
            "#563f54",
            "#794d5c",
            "#fff1df",
            "#ffdfaa",
        )
    )
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 360" preserveAspectRatio="none"><defs>'
    ]

    def grad(id, colors, attr='x2="0" y2="1"'):
        out.append(f'<linearGradient id="{id}" {attr}>')
        for i, c in enumerate(colors):
            out.append(f'<stop offset="{i / (len(colors) - 1):.2f}" stop-color="{c}"/>')
        out.append("</linearGradient>")

    grad("sky", sky)
    grad("lake", water)
    out.append(f'''<radialGradient id="light"><stop stop-color="#fffabe"/><stop offset=".45" stop-color="#ffdb85" stop-opacity=".64"/><stop offset="1" stop-color="#ffac5a" stop-opacity="0"/></radialGradient>
<linearGradient id="fog"><stop stop-color="{tint}"/><stop offset=".23" stop-color="{tint}" stop-opacity=".97"/><stop offset=".41" stop-color="{tint}" stop-opacity=".85"/><stop offset=".61" stop-color="{tint}" stop-opacity=".16"/><stop offset=".74" stop-color="{tint}" stop-opacity="0"/></linearGradient>
<filter id="grain"><feTurbulence type="fractalNoise" baseFrequency=".72" numOctaves="3" stitchTiles="stitch"/></filter>
</defs><path fill="url(#sky)" d="M0 0h1200v245H0z"/><ellipse cx="860" cy="151" rx="282" ry="228" fill="url(#light)"/>
<circle fill="#fffbda" cx="860" cy="150" r="39"/>''')

    def path(d, c, opacity=1):
        out.append(f'<path d="{d}" fill="{c}" opacity="{opacity:.2f}"/>')

    def jag(a, b, amp):
        x, y = a
        u, v = b
        if u - x < 2.8:
            return f"L{u:.1f} {v:.1f}"
        mid = ((x + u) / 2, (y + v) / 2 + r.uniform(-amp, amp))
        return jag(a, mid, amp * 0.61) + jag(mid, b, amp * 0.61)

    def ridge(pts, c, amp=4, op=1, base=245):
        d = f"M{pts[0][0]} {base}V{pts[0][1]}"
        for a, b in zip(pts, pts[1:], strict=False):
            d += jag(a, b, amp)
        path(d + f"V{base}Z", c, op)

    for _ in range(34):
        x = r.randrange(350, 1210)
        y = r.randint(4, 152)
        w = r.randint(46, 270)
        h = r.uniform(2, 17)
        rise = 0
        ridge(
            [
                (x, y),
                (x + w * 0.36, y - h * 0.4 + rise * 0.4),
                (x + w * 0.69, y - h + rise * 0.7),
                (x + w, y + rise),
            ],
            cloud,
            h * 0.6,
            r.uniform(0.13, 0.51),
            y + rise * 0.5,
        )
    for i, p in enumerate(
        [
            [
                (275, 130),
                (510, 166),
                (615, 124),
                (669, 157),
                (716, 139),
                (753, 161),
                (821, 184),
                (854, 181),
                (895, 186),
                (973, 153),
                (1022, 171),
                (1140, 120),
                (1200, 121),
            ],
            [
                (320, 121),
                (562, 134),
                (605, 164),
                (683, 185),
                (726, 165),
                (794, 204),
                (892, 216),
                (980, 181),
                (1048, 149),
                (1092, 150),
                (1200, 90),
            ],
            [
                (350, 164),
                (530, 145),
                (602, 169),
                (643, 188),
                (674, 181),
                (751, 213),
                (830, 232),
                (936, 218),
                (990, 191),
                (1047, 201),
                (1118, 148),
                (1200, 167),
            ],
            [
                (430, 196),
                (506, 143),
                (633, 203),
                (684, 201),
                (746, 226),
                (796, 234),
                (856, 244),
                (914, 235),
                (983, 222),
                (1054, 196),
                (1100, 190),
                (1200, 146),
            ],
        ]
    ):
        ridge(p, hills[i], 8 - i, 0.82)
    path("M0 242H1200V360H0Z", "url(#lake)")
    for _ in range(470):
        x = r.randrange(390, 1210)
        y = r.uniform(243, 360)
        w = r.uniform(3, 86)
        path(
            f"M{x} {y:.1f}l{w:.1f} -.3 -{w * 0.7:.1f} {r.random() * 1.7:.1f}Z",
            r.choice([ink, "#fff2d6"]),
            r.uniform(0.04, 0.27),
        )
    for _ in range(110):
        y = r.uniform(242, 360)
        x = r.gauss(860, 17 + (y - 242) * 0.18)
        path(
            f"M{x:.1f} {y:.1f}h{r.randint(6, 42)}l-14 {r.uniform(0.4, 2):.1f}Z",
            "#fff8c8",
            r.uniform(0.32, 0.98),
        )

    # Tree-lined causeway, and the eaves of the lakeside pagoda
    def grove(x0, x1, y0, y1, c, n):
        d = f"M{x0} {y0}"
        for k in range(n):
            t = k / n
            x = x0 + (x1 - x0) * t
            y = y0 + (y1 - y0) * t
            h = r.uniform(3, 13) * (0.22 + t * 1.2)
            d += f"L{x:.1f} {y:.1f}q{r.uniform(-3, 2):.1f} -{h:.1f} 3 -{h:.1f}t5 {h:.1f}"
        path(d + f"L{x1} {y0}Z", c)

    ridge(
        [(892, 248), (951, 239), (1004, 216), (1040, 210), (1110, 222), (1200, 174)],
        land,
        4,
        1,
        250,
    )
    grove(892, 1045, 248, 211, land, 64)
    grove(1060, 1200, 229, 181, land, 66)
    path("M1020 219l5-59 5 59Z", ink)
    for i in range(7):
        y = 164 + i * 7
        w = 8 + i * 1.5
        path(
            f"M1025 {y - 6}q{w * 0.7} 7 {w} 4l-2 3 -{w * 0.36} 1v5h-{w * 1.28 - 4}v-5l-{w * 0.36} -1 -2 -3q{w * 0.5} 3 {w} -4",
            ink,
        )
        for x in [1022, 1026]:
            path(f"M{x} {y + 2}h1.4v3h-1.4z", water[0], 0.8)
    path("M1024 160l1-16 1 16z", ink)
    grove(940, 1200, 264, 209, ink, 110)
    grove(1000, 1200, 287, 249, ink, 96)
    ridge([(1000, 287), (1140, 262), (1200, 243)], ink, 4, 1, 288)
    grove(1090, 1200, 324, 265, ink, 60)
    path("M1090 324L1200 310V360L1170 337Z", ink)
    grove(709, 450, 255, 193, land, 90)
    # boat and its reflection
    path(
        "M706 284q26 5 59-2l-8 7h-40ZM734 282l1-56 2 56ZM731 232q-5 29-23 47l23-2ZM739 241q3 26 16 37l-16 2Z",
        ink,
        0.96,
    )
    for i in range(12):
        path(
            f"M{715 + r.randint(-4, 10)} {292 + i * 1.6}h{r.randint(13, 44)}l-16 1Z",
            ink,
            0.34 - i * 0.022,
        )
    for x, y, k in [
        (719, 82, 0.9),
        (750, 70, 0.63),
        (766, 90, 0.47),
        (697, 101, 0.46),
        (749, 100, 0.31),
        (920, 135, 0.36),
    ]:
        out.append(
            f'<path transform="translate({x} {y}) scale({k})" d="M-15 -6Q-5 -6 0 0Q4 -8 15 -9Q6 -6 0 3Q-6 -4 -15 -6" fill="{ink}"/>'
        )
    out.append(
        '<path fill="url(#fog)" d="M0 0H1200V360H0Z"/><rect width="1200" height="360" opacity=".08" filter="url(#grain)"/></svg>'
    )
    name = "sunrise" if morning else "sunset"
    (Path(__file__).resolve().parents[1] / "public" / f"{name}.svg").write_text("".join(out))


if __name__ == "__main__":
    draw(True)
    draw(False)
