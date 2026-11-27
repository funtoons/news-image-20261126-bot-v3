#!/usr/bin/env python3
"""The World in One Day - Thursday 26 November 2026.

One-page newspaper, 1024x1024, drawn from scratch with the Python
standard library only: a pure-Python TrueType parser, a framebuffer
with geometric primitives, flat drawn scenes, a dotted world map and
a struct+zlib PNG encoder. No network, no randomness, no clock.
Deterministic: two runs write byte-identical files.
"""
import os
import struct
import zlib

BASE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")

W, H = 1024, 1024
PAPER = (247, 243, 232)
INK = (17, 17, 17)
DARKRED = (139, 26, 26)
GREY = (90, 88, 80)
LIGHT = (233, 228, 216)
MIDGREY = (120, 118, 110)

# ---------------------------------------------------------------- fonts
# Pure-Python TrueType parsing, written from the TrueType spec:
# offset table -> table directory -> cmap (format 4) -> head/hhea/maxp/
# hmtx/loca/glyf. Simple glyphs are flattened quadratic outlines;
# composite glyphs are expanded recursively. No system font paths:
# fonts live in fonts/ next to this file.


def _u16(b, o):
    return struct.unpack_from(">H", b, o)[0]


def _s16(b, o):
    return struct.unpack_from(">h", b, o)[0]


def _u32(b, o):
    return struct.unpack_from(">I", b, o)[0]


class Font:
    def __init__(self, path):
        with open(path, "rb") as f:
            self.data = f.read()
        d = self.data
        ntab = _u16(d, 4)
        self.tables = {}
        for i in range(ntab):
            o = 12 + 16 * i
            tag = d[o:o + 4].decode("latin-1")
            self.tables[tag] = (_u32(d, o + 8), _u32(d, o + 12))
        head = self._table("head")
        self.upem = _u16(head, 18)
        self.loc_fmt = _s16(head, 50)
        maxp = self._table("maxp")
        self.nglyphs = _u16(maxp, 4)
        hhea = self._table("hhea")
        self.nhmtx = _u16(hhea, 34)
        self._cmap = self._parse_cmap()
        self._glyph_cache = {}
        self._bitmap_cache = {}

    def _table(self, tag):
        off, ln = self.tables[tag]
        return self.data[off:off + ln]

    def _parse_cmap(self):
        cmap = self._table("cmap")
        nsub = _u16(cmap, 2)
        best = None
        for i in range(nsub):
            plat, enc = _u16(cmap, 4 + 8 * i), _u16(cmap, 6 + 8 * i)
            off = _u32(cmap, 8 + 8 * i)
            fmt = _u16(cmap, off)
            if fmt != 4:
                continue
            if (plat, enc) == (3, 1):
                best = off
                break
            if best is None:
                best = off
        if best is None:
            return {}
        o = best
        seg2 = _u16(cmap, o + 6)
        seg = seg2 // 2
        end_base = o + 14
        start_base = end_base + 2 * seg + 2
        delta_base = start_base + 2 * seg
        range_base = delta_base + 2 * seg
        glyph_base = range_base + 2 * seg
        m = {}
        for i in range(seg):
            end = _u16(cmap, end_base + 2 * i)
            start = _u16(cmap, start_base + 2 * i)
            delta = _s16(cmap, delta_base + 2 * i)
            ro = _u16(cmap, range_base + 2 * i)
            if start == 0xFFFF and end == 0xFFFF:
                continue
            for c in range(start, end + 1):
                if ro == 0:
                    gid = (c + delta) % 65536
                else:
                    pos = range_base + 2 * i + ro + 2 * (c - start)
                    gid = _u16(cmap, pos)
                    if gid:
                        gid = (gid + delta) % 65536
                m[c] = gid
        return m

    def glyph_id(self, ch):
        return self._cmap.get(ord(ch), 0)

    def advance(self, gid):
        hmtx = self._table("hmtx")
        if gid < self.nhmtx:
            return _u16(hmtx, gid * 4)
        return _u16(hmtx, (self.nhmtx - 1) * 4)

    def _glyph_offset(self, gid):
        loca = self._table("loca")
        if self.loc_fmt == 0:
            a = _u16(loca, gid * 2) * 2
            b = _u16(loca, gid * 2 + 2) * 2
        else:
            a = _u32(loca, gid * 4)
            b = _u32(loca, gid * 4 + 4)
        return a, b

    def outline(self, gid, depth=0):
        """Return list of contours; each contour is a list of
        (x, y, on_curve) points in font units."""
        if gid in self._glyph_cache:
            return self._glyph_cache[gid]
        if depth > 4:
            return []
        glyf = self._table("glyf")
        a, b = self._glyph_offset(gid)
        if b <= a:
            self._glyph_cache[gid] = []
            return []
        ncont = _s16(glyf, a)
        if ncont < 0:
            contours = self._composite(glyf, a, depth)
            self._glyph_cache[gid] = contours
            return contours
        if ncont == 0:
            self._glyph_cache[gid] = []
            return []
        ends = [_u16(glyf, a + 10 + 2 * i) for i in range(ncont)]
        npts = ends[-1] + 1
        ilen = _u16(glyf, a + 10 + 2 * ncont)
        p = a + 10 + 2 * ncont + 2 + ilen
        flags = []
        while len(flags) < npts:
            fl = glyf[p]
            p += 1
            flags.append(fl)
            if fl & 0x08:
                rep = glyf[p]
                p += 1
                flags.extend([fl] * rep)
        xs = []
        x = 0
        for fl in flags:
            if fl & 0x02:
                dx = glyf[p]
                p += 1
                x += dx if (fl & 0x10) else -dx
            elif fl & 0x10:
                pass
            else:
                x += _s16(glyf, p)
                p += 2
            xs.append(x)
        ys = []
        y = 0
        for fl in flags:
            if fl & 0x04:
                dy = glyf[p]
                p += 1
                y += dy if (fl & 0x20) else -dy
            elif fl & 0x20:
                pass
            else:
                y += _s16(glyf, p)
                p += 2
            ys.append(y)
        pts = [(xs[i], ys[i], bool(flags[i] & 0x01)) for i in range(npts)]
        contours = []
        start = 0
        for e in ends:
            contours.append(pts[start:e + 1])
            start = e + 1
        self._glyph_cache[gid] = contours
        return contours

    def _composite(self, glyf, a, depth):
        p = a + 10
        contours = []
        while True:
            flags = _u16(glyf, p)
            comp = _u16(glyf, p + 2)
            p += 4
            if flags & 0x0001:
                ax = _s16(glyf, p)
                ay = _s16(glyf, p + 2)
                p += 4
            else:
                ax = glyf[p]
                ay = glyf[p + 1]
                p += 2
                if ax > 127:
                    ax -= 256
                if ay > 127:
                    ay -= 256
            if flags & 0x0002:
                dx, dy = ax, ay
            else:
                dx = dy = 0  # args are point numbers, not offsets
            sx = sy = 1.0
            x01 = y01 = 0.0
            if flags & 0x0008:
                sx = sy = _s16(glyf, p) / 16384.0
                p += 2
            elif flags & 0x0040:
                sx = _s16(glyf, p) / 16384.0
                sy = _s16(glyf, p + 2) / 16384.0
                p += 4
            elif flags & 0x0080:
                sx = _s16(glyf, p) / 16384.0
                x01 = _s16(glyf, p + 2) / 16384.0
                y01 = _s16(glyf, p + 4) / 16384.0
                sy = _s16(glyf, p + 6) / 16384.0
                p += 8
            for cont in self.outline(comp, depth + 1):
                moved = []
                for (px, py, on) in cont:
                    nx = px * sx + py * x01 + dx
                    ny = px * y01 + py * sy + dy
                    moved.append((nx, ny, on))
                contours.append(moved)
            if not (flags & 0x0020):
                break
        return contours


def _flatten_contour(cont):
    """Expand a contour into a polyline of (x, y) font-unit points."""
    if not cont:
        return []
    # rotate so we start at an on-curve point
    pts = list(cont)
    if not pts[0][2]:
        if pts[-1][2]:
            pts = pts[-1:] + pts[:-1]
        else:
            mx = (pts[0][0] + pts[-1][0]) / 2.0
            my = (pts[0][1] + pts[-1][1]) / 2.0
            pts = [(mx, my, True)] + pts
    out = [(pts[0][0], pts[0][1])]
    i = 1
    n = len(pts)
    while i < n:
        x0, y0 = out[-1]
        px, py, on = pts[i]
        if on:
            out.append((px, py))
            i += 1
        else:
            if i + 1 < n:
                nx, ny, non = pts[i + 1]
            else:
                nx, ny, non = pts[0][0], pts[0][1], True
            if non:
                ex, ey = nx, ny
                nxt = i + 2
            else:
                ex = (px + nx) / 2.0
                ey = (py + ny) / 2.0
                nxt = i + 1
            # quadratic bezier (x0,y0)->(px,py)->(ex,ey), 8 steps
            for s in range(1, 9):
                t = s / 8.0
                mt = 1.0 - t
                bx = mt * mt * x0 + 2 * mt * t * px + t * t * ex
                by = mt * mt * y0 + 2 * mt * t * py + t * t * ey
                out.append((bx, by))
            i = nxt
    return out

# ------------------------------------------------------- glyph rendering
# Outlines are flattened, scanline-filled at 2x and downsampled, then
# cached per (font, size, char). Alpha-blended onto the framebuffer.

SS = 2  # supersample factor


def _fill_polys(segments, w, h):
    """Scanline even-odd fill. segments: list of (x0,y0,x1,y1) in pixel
    coords. Returns a bytearray alpha buffer w*h (0..255)."""
    alpha = bytearray(w * h)
    if not segments:
        return alpha
    for y in range(h):
        yc = y + 0.5
        xs = []
        for (x0, y0, x1, y1) in segments:
            if y0 == y1:
                continue
            if (y0 <= yc < y1) or (y1 <= yc < y0):
                xs.append(x0 + (yc - y0) * (x1 - x0) / (y1 - y0))
        if not xs:
            continue
        xs.sort()
        row = y * w
        for i in range(0, len(xs) - 1, 2):
            xa = int(xs[i] + 0.5)
            xb = int(xs[i + 1] + 0.5)
            if xb < 0 or xa >= w:
                continue
            xa = max(xa, 0)
            xb = min(xb, w)
            for x in range(xa, xb):
                alpha[row + x] = 255
    return alpha


class Face:
    """One font file at one pixel size."""

    def __init__(self, font, size):
        self.font = font
        self.size = float(size)
        self.scale = self.size / font.upem

    def glyph_bitmap(self, ch):
        key = (id(self.font), self.size, ch)
        cache = self.font._bitmap_cache
        if key in cache:
            return cache[key]
        gid = self.font.glyph_id(ch)
        contours = self.font.outline(gid)
        adv = self.font.advance(gid) * self.scale
        if not contours:
            res = (0, 0, 0, 0, adv, bytearray())
            cache[key] = res
            return res
        polys = []
        minx = miny = 1e18
        maxx = maxy = -1e18
        for cont in contours:
            pts = _flatten_contour(cont)
            sp = [(x * self.scale * SS, -y * self.scale * SS)
                  for (x, y) in pts]
            for (x, y) in sp:
                minx = min(minx, x)
                miny = min(miny, y)
                maxx = max(maxx, x)
                maxy = max(maxy, y)
            polys.append(sp)
        ox = int(minx // SS) - 1
        oy = int(miny // SS) - 1
        bw = int(maxx // SS) - ox + 2
        bh = int(maxy // SS) - oy + 2
        if bw <= 0 or bh <= 0:
            res = (0, 0, 0, 0, adv, bytearray())
            cache[key] = res
            return res
        segs = []
        for sp in polys:
            shifted = [(x - ox * SS, y - oy * SS) for (x, y) in sp]
            for i in range(len(shifted)):
                x0, y0 = shifted[i]
                x1, y1 = shifted[(i + 1) % len(shifted)]
                segs.append((x0, y0, x1, y1))
        hi = _fill_polys(segs, bw * SS, bh * SS)
        small = bytearray(bw * bh)
        for yy in range(bh):
            for xx in range(bw):
                tot = 0
                for dy in range(SS):
                    base = (yy * SS + dy) * bw * SS + xx * SS
                    for dx in range(SS):
                        tot += hi[base + dx]
                small[yy * bw + xx] = (tot + 2) // 4
        # ox/oy are the bitmap's top-left in glyph space (y up from
        # baseline is -oy, since oy is negative of the top).
        res = (bw, bh, ox, oy, adv, small)
        cache[key] = res
        return res

    def text_width(self, text):
        tot = 0.0
        for ch in text:
            tot += self.font.advance(self.font.glyph_id(ch)) * self.scale
        return tot

    def draw(self, cv, x, y_base, text, color):
        """Draw text with baseline at y_base; x is the left pen.
        Returns the pen x after the text."""
        pen = float(x)
        for ch in text:
            bw, bh, ox, oy, adv, bmp = self.glyph_bitmap(ch)
            if bw and bh:
                # glyph-space y is up; bitmap row 0 is the top.
                # top of bitmap in screen coords = y_base + oy
                cv.blit_alpha(bmp, bw, bh,
                              int(round(pen)) + ox,
                              int(round(y_base)) + oy, color)
            pen += adv
        return pen


def load_faces():
    f = {}
    f["serif"] = Font(os.path.join(BASE, "fonts", "DejaVuSerif.ttf"))
    f["serif_b"] = Font(os.path.join(BASE, "fonts", "DejaVuSerif-Bold.ttf"))
    f["sans"] = Font(os.path.join(BASE, "fonts", "DejaVuSans.ttf"))
    f["sans_b"] = Font(os.path.join(BASE, "fonts", "DejaVuSans-Bold.ttf"))
    faces = {}
    for name, font in f.items():
        faces[name] = {}
    return f, faces


_FONTS, _FACES = None, None


def face(name, size):
    global _FONTS, _FACES
    if _FONTS is None:
        _FONTS, _FACES = load_faces()
    key = (name, float(size))
    if key not in _FACES:
        _FACES[key] = Face(_FONTS[name], size)
    return _FACES[key]


def wrap_text(fname, size, text, max_w):
    """Greedy word wrap; returns list of lines fitting max_w."""
    fc = face(fname, size)
    lines = []
    for para in text.split("\n"):
        words = para.split(" ")
        cur = ""
        for wd in words:
            trial = wd if not cur else cur + " " + wd
            if fc.text_width(trial) <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = wd
        if cur or not lines:
            lines.append(cur)
    return lines


def truncate(fname, size, text, max_w):
    fc = face(fname, size)
    if fc.text_width(text) <= max_w:
        return text
    ell = "..."
    ew = fc.text_width(ell)
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fc.text_width(text[:mid]) + ew <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ell


# ---------------------------------------------------------------- canvas

class Canvas:
    def __init__(self, w, h, bg):
        self.w = w
        self.h = h
        self.pix = bytearray(w * h * 3)
        self.fill_rect(0, 0, w, h, bg)

    def _idx(self, x, y):
        return (y * self.w + x) * 3

    def set_px(self, x, y, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = self._idx(x, y)
            self.pix[i] = c[0]
            self.pix[i + 1] = c[1]
            self.pix[i + 2] = c[2]

    def fill_rect(self, x, y, w, h, c):
        x0 = max(0, int(x))
        y0 = max(0, int(y))
        x1 = min(self.w, int(x + w))
        y1 = min(self.h, int(y + h))
        if x1 <= x0 or y1 <= y0:
            return
        r, g, b = c
        for yy in range(y0, y1):
            i = self._idx(x0, yy)
            for xx in range(x0, x1):
                self.pix[i] = r
                self.pix[i + 1] = g
                self.pix[i + 2] = b
                i += 3

    def rect(self, x, y, w, h, c, t=1):
        self.fill_rect(x, y, w, t, c)
        self.fill_rect(x, y + h - t, w, t, c)
        self.fill_rect(x, y, t, h, c)
        self.fill_rect(x + w - t, y, t, h, c)

    def hline(self, x, y, w, c, t=1):
        self.fill_rect(x, y, w, t, c)

    def vline(self, x, y, h, c, t=1):
        self.fill_rect(x, y, t, h, c)

    def line(self, x0, y0, x1, y1, c, t=1):
        dx = abs(x1 - x0)
        dy = -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        x, y = x0, y0
        half = t // 2
        while True:
            self.fill_rect(x - half, y - half, t, t, c)
            if x == x1 and y == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x += sx
            if e2 <= dx:
                err += dx
                y += sy

    def circle(self, cx, cy, r, c):
        r = int(r)
        for yy in range(cy - r, cy + r + 1):
            dy = yy - cy
            dx = int((r * r - dy * dy) ** 0.5) if r * r >= dy * dy else 0
            self.fill_rect(cx - dx, yy, 2 * dx + 1, 1, c)

    def ellipse(self, cx, cy, rx, ry, c):
        for yy in range(cy - ry, cy + ry + 1):
            dy = (yy - cy) / float(ry) if ry else 0
            if abs(dy) > 1:
                continue
            dx = int(rx * (1 - dy * dy) ** 0.5)
            self.fill_rect(cx - dx, yy, 2 * dx + 1, 1, c)

    def polygon(self, pts, c):
        if len(pts) < 3:
            return
        segs = []
        for i in range(len(pts)):
            x0, y0 = pts[i]
            x1, y1 = pts[(i + 1) % len(pts)]
            segs.append((float(x0), float(y0), float(x1), float(y1)))
        ymin = max(0, int(min(p[1] for p in pts)))
        ymax = min(self.h - 1, int(max(p[1] for p in pts)))
        for y in range(ymin, ymax + 1):
            yc = y + 0.5
            xs = []
            for (x0, y0, x1, y1) in segs:
                if y0 == y1:
                    continue
                if (y0 <= yc < y1) or (y1 <= yc < y0):
                    xs.append(x0 + (yc - y0) * (x1 - x0) / (y1 - y0))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                xa = int(xs[i] + 0.5)
                xb = int(xs[i + 1] + 0.5)
                if xb > xa:
                    self.fill_rect(xa, y, xb - xa, 1, c)

    def blit_alpha(self, bmp, bw, bh, dx, dy, color):
        r, g, b = color
        for yy in range(bh):
            sy = dy + yy
            if sy < 0 or sy >= self.h:
                continue
            row = yy * bw
            base = (sy * self.w + dx) * 3
            for xx in range(bw):
                sx = dx + xx
                if sx < 0 or sx >= self.w:
                    continue
                a = bmp[row + xx]
                if a == 0:
                    continue
                i = base + xx * 3
                if a == 255:
                    self.pix[i] = r
                    self.pix[i + 1] = g
                    self.pix[i + 2] = b
                else:
                    self.pix[i] = (r * a + self.pix[i] * (255 - a)) // 255
                    self.pix[i + 1] = (g * a + self.pix[i + 1] * (255 - a)) // 255
                    self.pix[i + 2] = (b * a + self.pix[i + 2] * (255 - a)) // 255

# ------------------------------------------------------------------- data

REGIONS = {
    "NORTH AMERICA": (31, 78, 121),
    "EUROPE": (106, 61, 154),
    "SOUTH ASIA": (211, 84, 0),
    "EAST ASIA": (176, 58, 46),
    "AFRICA": (30, 132, 73),
    "MIDDLE EAST": (17, 122, 101),
    "SE ASIA": (154, 125, 10),
    "LATIN AMERICA": (142, 68, 173),
    "WORLD & SPACE": (93, 109, 126),
}

BADGE_COLOR = {
    "OFFICIAL": (30, 132, 73),
    "CONFIRMED": (31, 78, 121),
    "REPORTED": (154, 125, 10),
    "CLAIM": (176, 58, 46),
}

# (region, place, topic, headline, summary, why, source, badge)
LEADS = [
    ("MIDDLE EAST", "RAS TANURA", "CONFLICT",
     "Houthis claim strike on Saudi refinery",
     "Yahya Saree says the group hit Ras Tanura, the kingdom's "
     "largest refinery (550,000 bpd), and Riyadh's financial "
     "district; Brent tops $94.",
     "A first direct hit on the kingdom's oil heartland.",
     "Reuters", "CLAIM"),
    ("NORTH AMERICA", "WASHINGTON", "TRADE",
     "US proposes tariffs on 14 partners",
     "USTR plan: China up to 20% (40% if the truce fails), "
     "Vietnam 35%, India 25%, EU/Japan/S. Korea/Taiwan/ "
     "Switzerland 15%; hearings 25 Jan 2027.",
     "The widest tariff plan of the year - talks come first.",
     "USTR/Reuters", "OFFICIAL"),
    ("EAST ASIA", "SEOUL", "ECONOMY",
     "Bank of Korea lifts rate to 3.25%",
     "Third hike since July as an AI chip boom keeps growth "
     "brisk and inflation above target; 2026 growth forecast "
     "raised to 3.9%.",
     "Chip exports, not prices, are setting the pace.",
     "Reuters/Yonhap", "OFFICIAL"),
    ("AFRICA", "CAPE TOWN", "POLITICS",
     "Ramaphosa wins Phala Phala case",
     "Western Cape High Court scraps the report that found he "
     "may have broken the law over $580,000 stolen from his "
     "farm; impeachment falls away.",
     "", "Sowetan", "CONFIRMED"),
    ("AFRICA", "DAMAZIN", "CONFLICT",
     "Sudan drone strikes kill 19",
     "RSF drones hit three residential areas in Damazin, Blue "
     "Nile state, killing 19 including six women; 20 wounded.",
     "", "Reuters/Al Jazeera", "CONFIRMED"),
    ("NORTH AMERICA", "WASHINGTON", "SPACE",
     "FCC clears SpaceX 'StarMind'",
     "First US authorisation for up to 1 million orbital "
     "data-centre satellites; first launch due by Nov 2033.",
     "", "FCC/Reuters", "OFFICIAL"),
    ("NORTH AMERICA", "NEW YORK", "WEATHER",
     "Macy's 100th parade postponed",
     "A nor'easter brings 50-60 mph gusts to New York; the "
     "Thanksgiving parade moves to Saturday - a first in "
     "100 years.",
     "", "AP", "CONFIRMED"),
    ("NORTH AMERICA", "WASHINGTON", "LAW",
     "Second judge blocks birthright order",
     "Judge Christopher Cooper issues a preliminary injunction "
     "in a class action; a Maryland judge blocked the August "
     "order in September.",
     "", "AP", "CONFIRMED"),
    ("AFRICA", "CAIRO", "DISASTER",
     "Cairo tanker fire kills 30",
     "A fuel tanker overturns on the Greater Cairo ring road; "
     "fire above a tunnel in Giza's Al-Warraq district, "
     "15+ injured.",
     "", "AP", "CONFIRMED"),
    ("EAST ASIA", "JIUQUAN", "SPACE",
     "Shenzhou-24 docks at Tiangong",
     "Pakistan's Muhammad Zeeshan Ali becomes the first "
     "foreign astronaut on China's station and the first "
     "Pakistani in orbit.",
     "", "Xinhua", "OFFICIAL"),
    ("SE ASIA", "KUALA LUMPUR", "TECH",
     "Malaysia sues Google for $146M",
     "Regulator files two suits over YouTube's failure to "
     "curb gambling, scam and fraud content; 74,703 reports "
     "sent this year.",
     "", "Reuters", "OFFICIAL"),
    ("SOUTH ASIA", "DHAKA", "LABOUR",
     "Bangladesh raises garment wage 36%",
     "Minimum wage up to Tk 17,000 (~$136-139) after weeks "
     "of protests; smallest rise in over a decade, from 1 Dec.",
     "", "Reuters", "CONFIRMED"),
    ("MIDDLE EAST", "KLEIAT", "TRANSPORT",
     "Lebanon to open second airport",
     "Kleiat (Rene Mouawad) airport opens next month with "
     "flights to Turkey, Egypt and Jordan; private sector "
     "invests $5-6M.",
     "", "Reuters", "CONFIRMED"),
    ("EUROPE", "MOSCOW", "WAR",
     "Russian war dead near 500,000",
     "Leaked Rosstat records analysed by BBC Russian show at "
     "least 490,334 military deaths since Feb 2022.",
     "", "BBC Russian", "REPORTED"),
]

# (region, place, headline, source, badge)
ALSO = [
    ("EAST ASIA", "PYONGYANG", "N. Korea expels Swiss envoy; office shut in 48 hours", "Yonhap", "REPORTED"),
    ("MIDDLE EAST", "GAZA", "Israel kills two Hamas security chiefs in 24 hours; ceasefire strains", "AP", "REPORTED"),
    ("EUROPE", "SAVASLEYKA", "Ukraine says it damaged 5 Russian warplanes at base", "Reuters", "REPORTED"),
    ("EUROPE", "KYIV", "Russia hits Ukraine energy sites; power cut in five regions", "Reuters", "CONFIRMED"),
    ("AFRICA", "NIGER STATE", "Nigeria militants kill at least 30", "AP", "REPORTED"),
    ("AFRICA", "LAGOS", "Nigeria smashes $227m meth lab; five Mexicans arrested", "Reuters", "CONFIRMED"),
    ("LATIN AMERICA", "BOGOTA", "Colombia police free 20 hostages after 17-hour supermarket siege", "AP", "CONFIRMED"),
    ("EUROPE", "WARSAW", "Poland to create no-fly zone along Ukraine border", "Reuters", "CONFIRMED"),
    ("EUROPE", "FRANKFURT", "Cards overtake cash in eurozone shops for the first time, 45% vs 44%", "ECB", "OFFICIAL"),
    ("EUROPE", "BRUSSELS", "EU summit opens: budget, Ukraine, ECB succession", "Euronews", "CONFIRMED"),
    ("EUROPE", "GENEVA", "World Chess Championship game 3: Gukesh vs Sindarov", "FIDE", "OFFICIAL"),
    ("SOUTH ASIA", "NEW DELHI", "India marks Constitution Day; 18 years since 26/11 Mumbai attacks", "PTI", "OFFICIAL"),
    ("SOUTH ASIA", "NEW DELHI", "India announces Rs 15,000 crore package for Nepal", "PTI", "OFFICIAL"),
    ("SOUTH ASIA", "MUMBAI", "Cricket: Sooryavanshi, 15, hits fastest List A double century, 204 off 53", "Cricinfo", "CONFIRMED"),
    ("SOUTH ASIA", "MUMBAI", "IPL 2027 auction draws 1,220 registrations", "PTI", "CONFIRMED"),
    ("WORLD & SPACE", "DARMSTADT", "ESA's Hera images reveal crater DART struck on Dimorphos", "ESA", "OFFICIAL"),
    ("NORTH AMERICA", "NEW YORK", "Thanksgiving Day, USA: storms threaten East Coast travel", "AP", "CONFIRMED"),
    ("NORTH AMERICA", "WASHINGTON", "Nvidia faces Senate antitrust questions over Huang's return", "Reuters", "REPORTED"),
    ("MIDDLE EAST", "RIYADH", "Houthi drone hits Riyadh's tallest tower again; 11 wounded", "Reuters", "REPORTED"),
    ("EUROPE", "LONDON", "UK RAF moves jets to hangars over drone threat", "Reuters/Sky", "REPORTED"),
    ("SE ASIA", "JAKARTA", "Indonesia: illegal gold mine floods; 9 dead, 17 trapped", "AP", "CONFIRMED"),
    ("NORTH AMERICA", "WASHINGTON", "US Justice Dept never probed Nvidia's Huang before return, sources say", "Reuters", "REPORTED"),
    ("SOUTH ASIA", "NEW DELHI", "India: IITs to add 6,000 seats in robotics, AI and space from 2027", "PTI", "CONFIRMED"),
    ("SOUTH ASIA", "NEW DELHI", "India condemns Riyadh tower attack; two Indians injured", "PTI", "CONFIRMED"),
    ("EAST ASIA", "TAIPEI", "Taiwan faces proposed 15% US tariff; shares fell 1,927 points", "Reuters", "CONFIRMED"),
    ("LATIN AMERICA", "BRASILIA", "US proposes 10% duty on Brazilian Embraer jets", "Reuters", "CONFIRMED"),
    ("NORTH AMERICA", "DES MOINES", "US Army detonates lead-explosives stockpile in Iowa, 5 tons", "AP", "CONFIRMED"),
    ("NORTH AMERICA", "WASHINGTON", "Melania Trump reunites seventh group of Ukrainian, Russian children", "AP", "CONFIRMED"),
    ("EAST ASIA", "OKINAWA", "US Air Force unveils F-15EX fighters at Kadena", "AP", "CONFIRMED"),
    ("EAST ASIA", "SHANGHAI", "Xi graft probe hits Shanghai party chief Chen Jining", "Reuters", "REPORTED"),
]

BIG_NUMBERS = [
    ("14", "economies in US tariff plan"),
    ("3.25%", "Bank of Korea's new rate"),
    ("1M", "StarMind satellites cleared"),
    ("$146M", "Malaysia sues Google"),
    ("36%", "Bangladesh garment wage rise"),
    ("500,000", "Russian war dead near"),
]

REGION_CHIPS = [
    ("NORTH AMERICA", 9), ("EUROPE", 8), ("SOUTH ASIA", 7),
    ("EAST ASIA", 6), ("AFRICA", 5), ("MIDDLE EAST", 4),
    ("SE ASIA", 2), ("LATIN AMERICA", 2), ("WORLD & SPACE", 1),
]

UTC_LINES = [
    "25 Nov 03:56 UTC  Shenzhou-24 docks  |  25 Nov 23:08 UTC  Macy's postpones parade  |  26 Nov 01:00 UTC  Bank of Korea hikes",
    "26 Nov 08:00 UTC  EU summit opens  |  26 Nov 13:00 UTC  Chess game 3, Geneva  |  26 Nov 17:00 UTC  Thanksgiving Day, USA",
]

DATE_CHECK = ("DATE CHECK — LEFT OUT, OTHER DAYS' NEWS:  Saudi kidnapping in "
              "Niger (21-22 Nov)  -  Qatar F1 decision (~10 Nov)  -  Huang resigns "
              "from Nvidia (11-12 Nov)  -  Norway oil licence verdict (13 Nov)  -  "
              "Kenya Ebola (11 Nov)  -  Lagarde resigns (29 Oct)  -  US midterms "
              "(early Nov)  -  Ghana banknotes (12 Nov)  -  Sao Tome PM (14 Nov)  -  "
              "Hera first photo (5 Nov).")

LEAD_PINS = [  # (lon, lat, number)
    (47, 26, 1), (-77, 39, 2), (127, 37.5, 3), (18.4, -33.9, 4),
    (34.5, 11.8, 5), (-100, 32, 6), (-74, 40.7, 7), (-77, 38.9, 8),
    (31.2, 30, 9), (100, 40, 10), (101.7, 3.1, 11), (90.4, 23.8, 12),
    (35.9, 34.6, 13),
]

CONTINENTS = {
    "NA": [(-168, 66), (-140, 70), (-125, 72), (-110, 73), (-95, 80),
           (-85, 80), (-75, 72), (-65, 60), (-55, 52), (-60, 47),
           (-70, 42), (-75, 35), (-80, 25), (-85, 20), (-90, 15),
           (-95, 18), (-100, 20), (-110, 25), (-120, 35), (-125, 45),
           (-140, 60), (-155, 58), (-165, 60)],
    "SA": [(-80, 10), (-75, 5), (-70, 0), (-60, -5), (-50, -5),
           (-40, -10), (-35, -15), (-40, -25), (-50, -30), (-60, -35),
           (-65, -45), (-70, -55), (-75, -50), (-75, -40), (-75, -30),
           (-80, -20), (-80, -10)],
    "AF": [(-17, 15), (-10, 30), (0, 35), (10, 37), (20, 32), (30, 31),
           (35, 28), (40, 20), (43, 12), (48, 11), (51, 10), (45, 0),
           (40, -10), (35, -20), (30, -30), (20, -35), (15, -30),
           (12, -18), (10, -5), (8, 4), (0, 5), (-8, 5), (-15, 10)],
    "EU": [(-10, 36), (-9, 43), (-2, 48), (0, 50), (5, 55), (8, 58),
           (12, 60), (18, 62), (25, 65), (30, 70), (35, 68), (40, 65),
           (30, 60), (25, 55), (20, 50), (15, 45), (12, 44), (8, 44),
           (3, 42), (-2, 37)],
    "AS": [(40, 65), (50, 70), (60, 72), (70, 72), (80, 73), (90, 75),
           (100, 77), (110, 75), (120, 73), (130, 72), (140, 70),
           (150, 68), (160, 66), (170, 66), (178, 65), (170, 60),
           (160, 55), (155, 50), (150, 45), (140, 40), (135, 35),
           (130, 30), (125, 25), (120, 20), (110, 15), (105, 10),
           (100, 5), (95, 10), (90, 20), (85, 25), (80, 15), (75, 10),
           (70, 20), (65, 25), (60, 25), (55, 27), (50, 30), (45, 30),
           (40, 35), (35, 36), (30, 36)],
    "OC": [(113, -22), (114, -30), (115, -35), (120, -35), (125, -32),
           (130, -32), (135, -35), (140, -38), (145, -38), (150, -35),
           (153, -30), (150, -25), (146, -20), (142, -15), (140, -12),
           (135, -12), (130, -13), (125, -15), (120, -20), (115, -20)],
}


def point_in_poly(lon, lat, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > lat) != (yj > lat)):
            xint = xi + (lat - yi) * (xj - xi) / (yj - yi)
            if lon < xint:
                inside = not inside
        j = i
    return inside


def on_land(lon, lat):
    for poly in CONTINENTS.values():
        if point_in_poly(lon, lat, poly):
            return True
    return False

# ------------------------------------------------------------------ scenes

def draw_badge(cv, x, y, text):
    fc = face("sans_b", 8)
    w = int(fc.text_width(text)) + 8
    cv.fill_rect(x, y, w, 13, BADGE_COLOR[text])
    fc.draw(cv, x + 4, y + 10, text, (255, 255, 255))
    return w


def scene(cv, idx, x, y, w, h):
    """Flat geometric scene for lead story idx (1-based)."""
    cx = x + w // 2
    if idx == 1:  # refinery at night
        cv.fill_rect(x, y, w, h, (43, 43, 58))
        cv.fill_rect(x, y + h - 6, w, 6, (30, 30, 40))
        for i, tw in enumerate((16, 22, 14)):
            tx = x + 12 + i * (w // 3)
            cv.fill_rect(tx, y + h - 22 - tw, tw, tw + 16, (90, 90, 105))
            cv.polygon([(tx + 2, y + h - 22 - tw),
                        (tx + tw - 2, y + h - 22 - tw),
                        (tx + tw // 2, y + h - 34 - tw)], (255, 140, 40))
        cv.circle(x + w - 18, y + 12, 5, (200, 200, 210))
        cv.circle(x + w - 18, y + 12, 3, (160, 160, 175))
    elif idx == 2:  # tariff bar chart
        cv.fill_rect(x, y, w, h, (238, 240, 244))
        vals = [("CHN", 20), ("VNM", 35), ("IND", 25), ("EU", 15)]
        bw = w // 6
        for i, (lab, v) in enumerate(vals):
            bx = x + 10 + i * (bw + 6)
            bh = int((h - 22) * v / 40.0)
            cv.fill_rect(bx, y + h - 14 - bh, bw, bh, DARKRED)
            face("sans_b", 8).draw(cv, bx + 1, y + h - 16 - bh, str(v),
                                   DARKRED)
            face("sans", 7).draw(cv, bx, y + h - 2, lab, GREY)
        cv.hline(x + 4, y + h - 14, w - 8, INK, 1)
    elif idx == 3:  # Seoul skyline + rising arrow
        cv.fill_rect(x, y, w, h, (214, 228, 240))
        hs = [18, 30, 24, 38, 26, 33]
        bw = w // 7
        for i, hh in enumerate(hs):
            cv.fill_rect(x + 6 + i * (bw + 2), y + h - 6 - hh, bw, hh,
                         (70, 90, 120))
        cv.polygon([(x + 8, y + h - 30), (x + w // 2, y + 10),
                    (x + w - 14, y + h - 34), (x + w - 14, y + h - 22),
                    (x + w // 2, y + 20), (x + 8, y + h - 18)],
                   (176, 58, 46))
        face("sans_b", 13).draw(cv, x + w - 62, y + 18, "3.25%", DARKRED)
    elif idx == 4:  # courthouse
        cv.fill_rect(x, y, w, h, (232, 226, 210))
        cv.polygon([(x + 6, y + 16), (cx, y + 2), (x + w - 6, y + 16)],
                   (90, 70, 50))
        for i in range(4):
            colx = x + 14 + i * ((w - 28) // 3)
            cv.fill_rect(colx, y + 18, 8, h - 26, (245, 240, 225))
        cv.fill_rect(x + 6, y + h - 8, w - 12, 6, (90, 70, 50))
    elif idx == 5:  # drone at dusk
        cv.fill_rect(x, y, w, h, (240, 150, 60))
        cv.circle(cx, y + h // 2, 7, (40, 40, 45))
        cv.fill_rect(cx - 26, y + h // 2 - 2, 52, 4, (40, 40, 45))
        for dx in (-24, 24):
            cv.fill_rect(cx + dx - 10, y + h // 2 - 8, 20, 3, (40, 40, 45))
            cv.circle(cx + dx, y + h // 2 - 8, 3, (40, 40, 45))
        cv.fill_rect(cx - 3, y + h // 2 + 7, 6, 8, (40, 40, 45))
    elif idx == 6:  # satellite
        cv.fill_rect(x, y, w, h, (16, 24, 48))
        for (sx, sy) in ((14, 10), (w - 20, 14), (w // 2, 8), (30, h - 12),
                         (w - 34, h - 16)):
            cv.circle(x + sx, y + sy, 1, (255, 255, 255))
        cv.fill_rect(cx - 26, y + h // 2 - 4, 16, 8, (60, 110, 180))
        cv.fill_rect(cx + 10, y + h // 2 - 4, 16, 8, (60, 110, 180))
        cv.fill_rect(cx - 9, y + h // 2 - 7, 18, 14, (200, 200, 210))
        cv.circle(cx, y + h // 2, 3, DARKRED)
    elif idx == 7:  # parade balloon
        cv.fill_rect(x, y, w, h, (180, 215, 235))
        cv.ellipse(cx, y + h // 3, w // 5, h // 4, (200, 40, 40))
        cv.fill_rect(cx - 1, y + h // 3 + h // 4, 2, 8, (120, 120, 120))
        cv.fill_rect(x + 6, y + h - 16, w // 4, 16, (110, 110, 125))
        cv.fill_rect(x + w - 6 - w // 4, y + h - 20, w // 4, 20,
                     (90, 90, 105))
        cv.ellipse(x + 16, y + 10, 12, 4, (255, 255, 255))
        cv.ellipse(x + w - 26, y + 14, 12, 4, (255, 255, 255))
    elif idx == 8:  # gavel and book
        cv.fill_rect(x, y, w, h, (226, 214, 190))
        cv.fill_rect(x + w // 4, y + 8, w // 2, 12, (120, 80, 40))
        cv.fill_rect(cx - 3, y + 20, 6, h // 2, (100, 65, 30))
        cv.fill_rect(x + 10, y + h - 16, w - 20, 12, (139, 26, 26))
        cv.fill_rect(x + 10, y + h - 16, w - 20, 3, (255, 255, 255))
    elif idx == 9:  # tanker fire
        cv.fill_rect(x, y, w, h, (235, 225, 205))
        cv.fill_rect(x + 8, y + h // 2 - 6, w - 30, 16, (200, 120, 30))
        cv.ellipse(x + 8, y + h // 2 + 10, 7, 7, (40, 40, 45))
        cv.ellipse(cx + 10, y + h // 2 + 10, 7, 7, (40, 40, 45))
        cv.polygon([(x + w - 34, y + 6), (x + w - 22, y + 6),
                    (x + w - 28, y + h // 2 - 4)], (255, 140, 40))
        cv.polygon([(x + w - 52, y + 12), (x + w - 42, y + 12),
                    (x + w - 47, y + h // 2 - 4)], (255, 90, 20))
    elif idx == 10:  # rocket and station
        cv.fill_rect(x, y, w, h, (14, 20, 44))
        cv.fill_rect(cx - 5, y + 8, 10, h // 2, (240, 240, 245))
        cv.polygon([(cx - 5, y + 8), (cx + 5, y + 8), (cx, y + 1)],
                   (200, 40, 40))
        cv.polygon([(cx - 4, y + 8 + h // 2), (cx + 4, y + 8 + h // 2),
                    (cx, y + 16 + h // 2)], (255, 170, 40))
        cv.fill_rect(x + 8, y + h - 14, w // 3, 8, (150, 150, 165))
        cv.fill_rect(x + w - 8 - w // 3, y + h - 14, w // 3, 8,
                     (150, 150, 165))
        cv.circle(x + w - 16, y + 12, 2, (255, 255, 255))
        cv.circle(x + 18, y + 16, 1, (255, 255, 255))
    elif idx == 11:  # glass tower + section sign
        cv.fill_rect(x, y, w, h, (205, 225, 238))
        cv.fill_rect(x + 10, y + 10, w // 3, h - 16, (60, 110, 180))
        cv.fill_rect(x + 14 + w // 3, y + 20, w // 4, h - 26, (90, 140, 200))
        for r in range(3):
            cv.hline(x + 12, y + 16 + r * 10, w // 3 - 4, (255, 255, 255), 1)
        face("serif_b", 26).draw(cv, x + w - 40, y + h - 6, "§", DARKRED)
    elif idx == 12:  # factory + gear
        cv.fill_rect(x, y, w, h, (228, 222, 200))
        cv.fill_rect(x + 8, y + h - 22, w // 2, 22, (150, 90, 50))
        cv.fill_rect(x + 10, y + 6, 8, h - 28, (120, 70, 40))
        cv.fill_rect(x + w - 30, y + h - 30, 22, 30, (90, 90, 100))
        gx, gy = x + w - 19, y + h - 15
        cv.circle(gx, gy, 9, (70, 70, 80))
        cv.circle(gx, gy, 4, (228, 222, 200))
        for a in range(0, 360, 60):
            import math as _m
            cv.line(gx, gy, int(gx + 12 * _m.cos(_m.radians(a))),
                    int(gy + 12 * _m.sin(_m.radians(a))), (70, 70, 80), 2)
    else:  # 13: runway + plane
        cv.fill_rect(x, y, w, h, (190, 210, 225))
        cv.polygon([(x + 4, y + h - 8), (x + w - 4, y + 10),
                    (x + w - 4, y + 18), (x + 4, y + h - 2)], (90, 90, 100))
        cv.polygon([(cx - 16, y + h // 3), (cx + 16, y + h // 3),
                    (cx + 22, y + h // 3 + 6), (cx - 10, y + h // 3 + 6)],
                   (255, 255, 255))
        cv.polygon([(cx + 8, y + h // 3 - 8), (cx + 14, y + h // 3 - 8),
                    (cx + 12, y + h // 3 + 2), (cx + 6, y + h // 3 + 2)],
                   (200, 40, 40))
        cv.circle(cx - 18, y + h // 3 + 3, 2, (40, 40, 45))


def _source_line(cv, x, y, source, badge, width):
    fc = face("sans", 9)
    fc.draw(cv, x, y, "Source: " + source, GREY)
    bw = draw_badge(cv, x + width - 62, y - 10, badge)
    return bw


def big_card(cv, x, y, w, h, num, story):
    region, place, topic, head, summ, why, source, badge = story
    cv.fill_rect(x, y, w, h, (255, 255, 255))
    cv.rect(x, y, w, h, (180, 175, 160), 1)
    scene(cv, num, x + 1, y + 1, w - 2, 86)
    ty = y + 86 + 15
    rc = REGIONS[region]
    face("sans_b", 10).draw(cv, x + 8, ty, str(num), rc)
    kicker = place + "  -  " + topic
    face("sans_b", 10).draw(cv, x + 8 + 18, ty, kicker, rc)
    ty += 20
    head_lines = wrap_text("serif_b", 16, head, w - 16)[:2]
    summ_lines = wrap_text("sans", 11, summ, w - 16)[:2]
    # keep WHY + source inside the card: drop the 2nd summary line
    # when the stack would run past the source line
    end = ty + 20 * len(head_lines) + 2 + 14 * len(summ_lines)
    if why:
        end += 6  # WHY baseline sits 3px below the summary, ~3px tall
    if end > y + h - 14 and len(summ_lines) == 2:
        summ_lines = summ_lines[:1]
    for ln in head_lines:
        face("serif_b", 16).draw(cv, x + 8, ty, ln, INK)
        ty += 20
    ty += 2
    for ln in summ_lines:
        face("sans", 11).draw(cv, x + 8, ty, ln, INK)
        ty += 14
    if why:
        ty += 3
        wl = truncate("sans_b", 10, "WHY IT MATTERS: " + why, w - 16)
        face("sans_b", 10).draw(cv, x + 8, ty, wl, DARKRED)
        ty += 13
    _source_line(cv, x + 8, y + h - 8, source, badge, w - 16)


def small_card(cv, x, y, w, h, num, story):
    region, place, topic, head, summ, why, source, badge = story
    cv.fill_rect(x, y, w, h, (255, 255, 255))
    cv.rect(x, y, w, h, (180, 175, 160), 1)
    scene(cv, num, x + 1, y + 1, w - 2, 28)
    ty = y + 28 + 12
    rc = REGIONS[region]
    nf = face("sans_b", 9)
    nf.draw(cv, x + 6, ty, str(num), rc)
    kicker = truncate("sans_b", 9, place + "  -  " + topic, w - 24)
    face("sans_b", 9).draw(cv, x + 6 + int(nf.text_width(str(num))) + 5,
                           ty, kicker, rc)
    ty += 13
    for ln in wrap_text("sans_b", 11, head, w - 12)[:2]:
        face("sans_b", 11).draw(cv, x + 6, ty, ln, INK)
        ty += 13
    for ln in wrap_text("sans", 10, summ, w - 12)[:2]:
        if ty + 6 > y + h - 14:
            break
        face("sans", 10).draw(cv, x + 6, ty, ln, INK)
        ty += 12
    fc = face("sans", 8)
    fc.draw(cv, x + 6, y + h - 5, "Source: " + source, GREY)
    draw_badge(cv, x + w - 60, y + h - 15, badge)

# ------------------------------------------------------------------ layout

def build():
    cv = Canvas(W, H, PAPER)
    # --- top strip
    cv.fill_rect(0, 0, W, 22, (0, 0, 0))
    face("sans_b", 13).draw(cv, 10, 16, "THE WORLD IN ONE DAY",
                            (255, 255, 255))
    right = "44 STORIES  -  9 REGIONS  -  EVERY ONE FIRST REPORTED THU 26 NOV 2026"
    rw = face("sans", 10).text_width(right)
    face("sans", 10).draw(cv, W - 10 - rw, 15, right, (255, 255, 255))
    # --- giant date: "Thursday " + red "26" + " November 2026"
    df = face("serif_b", 62)
    y = 96
    px = df.draw(cv, 10, y, "Thursday ", INK)
    px = df.draw(cv, px, y, "26", DARKRED)
    df.draw(cv, px, y, " November 2026", INK)
    # --- sub-headline
    face("serif", 17).draw(
        cv, 10, 124,
        "Trump unveils tariffs on 14 partners  -  Russia's missiles hit "
        "Kyiv  -  Congo's Ebola toll passes 12,000 cases", INK)
    # --- big numbers strip
    y0, y1 = 130, 186
    cv.fill_rect(0, y0, W, y1 - y0, (255, 255, 255))
    cv.hline(0, y0, W, (180, 175, 160), 1)
    cv.hline(0, y1 - 1, W, (180, 175, 160), 1)
    cw = W // 6
    for i, (num, cap) in enumerate(BIG_NUMBERS):
        x = i * cw
        if i:
            cv.vline(x, y0 + 6, y1 - y0 - 12, (200, 195, 180), 1)
        nf = face("serif_b", 28)
        nw = nf.text_width(num)
        nf.draw(cv, x + (cw - nw) / 2, y0 + 26, num, DARKRED)
        for j, ln in enumerate(wrap_text("sans", 10, cap, cw - 16)[:2]):
            lw = face("sans", 10).text_width(ln)
            face("sans", 10).draw(cv, x + (cw - lw) / 2, y0 + 39 + j * 11,
                                  ln, GREY)
    # --- region chips
    y0, y1 = 186, 206
    total = 0
    widths = []
    for name, n in REGION_CHIPS:
        label = name + " " + str(n)
        wch = int(face("sans_b", 11).text_width(label)) + 16
        widths.append(wch)
        total += wch
    gap = (W - 20 - total) // (len(REGION_CHIPS) - 1)
    x = 10
    for (name, n), wch in zip(REGION_CHIPS, widths):
        cv.fill_rect(x, y0 + 4, wch, 15, REGIONS[name])
        face("sans_b", 11).draw(cv, x + 8, y0 + 15, name + " " + str(n),
                                (255, 255, 255))
        x += wch + gap
    # --- UTC strip (two lines)
    cv.fill_rect(0, 206, W, 20, (0, 0, 0))
    uf = face("sans", 8.5)
    for j, ln in enumerate(UTC_LINES):
        lw = uf.text_width(ln)
        uf.draw(cv, (W - lw) / 2, 213 + j * 10, ln, (255, 255, 255))
    # --- big cards 1-3
    for i in range(3):
        big_card(cv, 10 + i * 336, 228, 328, 198, i + 1, LEADS[i])
    # --- small cards 4-13
    for r in range(2):
        for c in range(5):
            num = 4 + r * 5 + c
            small_card(cv, 10 + c * 202, 430 + r * 105, 196, 101,
                       num, LEADS[num - 1])
    # --- map (left) + ALSO ON (right)
    map_x, map_y, map_w, map_h = 10, 662, 328, 186
    face("sans_b", 12).draw(cv, map_x, 652,
                            "WHERE IT HAPPENED - the 13 pictured stories",
                            INK)
    cv.fill_rect(map_x, map_y, map_w, map_h, (233, 236, 240))
    cv.rect(map_x, map_y, map_w, map_h, (180, 175, 160), 1)
    step = 9.0
    lon = -180.0
    while lon < 180:
        lat = -60.0
        while lat <= 84:
            if on_land(lon, lat):
                px = map_x + (lon + 180.0) / 360.0 * map_w
                py = map_y + (90.0 - lat) / 180.0 * map_h
                cv.fill_rect(int(px), int(py), 2, 2, (110, 110, 115))
            lat += step
        lon += step
    nudges = {2: (-13, -6), 7: (2, -12), 8: (13, 7), 1: (14, -8),
              9: (-12, 8), 13: (12, 2), 5: (-2, 13), 10: (10, -8),
              12: (-10, 8)}
    for (lo, la, num) in LEAD_PINS:
        px = map_x + (lo + 180.0) / 360.0 * map_w
        py = map_y + (90.0 - la) / 180.0 * map_h
        dx, dy = nudges.get(num, (0, 0))
        px += dx
        py += dy
        cv.circle(int(px), int(py), 8, DARKRED)
        cv.circle(int(px), int(py), 8, (255, 255, 255))
        cv.circle(int(px), int(py), 7, DARKRED)
        nf = face("sans_b", 8)
        s = str(num)
        nf.draw(cv, px - nf.text_width(s) / 2, py + 3, s, (255, 255, 255))
    # legend HOW SURE under the map
    ly = 862
    face("sans_b", 10).draw(cv, map_x, ly, "HOW SURE:", INK)
    legend = [("OFFICIAL", "authority's own word"),
              ("CONFIRMED", "two or more major outlets"),
              ("REPORTED", "one outlet"),
              ("CLAIM", "one side's account")]
    for j, (b, txt) in enumerate(legend):
        yy = ly + 15 + j * 14
        bw = draw_badge(cv, map_x, yy - 10, b)
        face("sans", 9).draw(cv, map_x + bw + 6, yy, "= " + txt, GREY)
    # --- ALSO ON (stories 14-44, 31 items, 3 columns x 11 rows)
    ax, ay = 348, 636
    face("sans_b", 13).draw(
        cv, ax, ay + 16,
        "ALSO ON THURSDAY - 31 MORE STORIES, NUMBERED AND "
        "COLOUR-MATCHED BY REGION", INK)
    also_items = [("EUROPE", "MOSCOW",
                   "Russian war dead near 500,000", "BBC Russian",
                   "REPORTED")]
    also_items += list(ALSO)
    col_w = 222
    row_h = 23
    top = ay + 30
    for k, (region, place, head, source, badge) in enumerate(also_items):
        col = k // 11
        row = k % 11
        ix = ax + col * col_w
        iy = top + row * row_h
        num = 14 + k
        rc = REGIONS[region]
        cv.fill_rect(ix, iy, 18, 14, rc)
        nf = face("sans_b", 9)
        s = str(num)
        nf.draw(cv, ix + (18 - nf.text_width(s)) / 2, iy + 11, s,
                (255, 255, 255))
        full = place + ": " + head + " (" + source + " - " + badge + ")"
        txt = truncate("sans", 10, full, col_w - 24)
        face("sans", 10).draw(cv, ix + 22, iy + 11, txt, INK)
    # --- DATE CHECK bar
    y0, y1 = 928, 984
    cv.fill_rect(0, y0, W, y1 - y0, (255, 255, 255))
    cv.hline(0, y0, W, DARKRED, 3)
    face("sans_b", 12).draw(cv, 10, y0 + 16, "DATE CHECK", DARKRED)
    ty = y0 + 34
    for ln in wrap_text("sans", 11, DATE_CHECK, W - 20):
        face("sans", 11).draw(cv, 10, ty, ln, INK)
        ty += 14
    # --- footer
    foot = ("Sources: Reuters, AP, AFP, BBC, Al Jazeera, Euronews, Yonhap, "
            "USTR. Every story happened, or was first reported, on Thursday "
            "26 November 2026. Scenes are drawn illustrations, not photos. "
            "HOW SURE: OFFICIAL = authority's own word  -  CONFIRMED = two or "
            "more major outlets  -  REPORTED = one outlet  -  CLAIM = one "
            "side's account.")
    ty = 998
    for ln in wrap_text("sans", 9, foot, W - 20):
        face("sans", 9).draw(cv, 10, ty, ln, GREY)
        ty += 11
    return cv


# --------------------------------------------------------------------- PNG

def png_bytes(cv):
    raw = bytearray()
    stride = cv.w * 3
    prev = bytes(stride)
    for y in range(cv.h):
        row = bytes(cv.pix[y * stride:(y + 1) * stride])
        # filter Up: each byte stored minus the byte above it, mod 256
        # (PNG filters are subtractive, not XOR); first row is raw.
        if y == 0:
            raw.append(0)
            raw += row
        else:
            raw.append(2)
            raw += bytes((a - b) & 0xFF for a, b in zip(row, prev))
        prev = row

    def chunk(typ, data):
        c = struct.pack(">I", len(data)) + typ + data
        return c + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", cv.w, cv.h, 8, 2, 0, 0, 0)
    out = b"\x89PNG\r\n\x1a\n"
    out += chunk(b"IHDR", ihdr)
    out += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    out += chunk(b"IEND", b"")
    return out


def main():
    cv = build()
    data = png_bytes(cv)
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, "entry.png")
    with open(path, "wb") as f:
        f.write(data)


if __name__ == "__main__":
    main()
