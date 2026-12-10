"""Zero-copy 8-bit paletted anti-aliased canvas & pre-baked glyph atlas engine.

Eliminates per-string FreeType shaping overhead and RGB->P octree quantization
by rendering directly into a shared bytearray wrapped by a P-mode Pillow Image
with precomputed smooth anti-aliasing color ramps.
"""

import io
from functools import lru_cache

from PIL import Image, ImageDraw


_WARM_CHARS = [chr(c) for c in range(32, 127)] + ['·', '—', '…', '•', '→', '–']


def _parse_rgb(color):
    if isinstance(color, tuple):
        return (int(color[0]), int(color[1]), int(color[2]))
    s = str(color).strip()
    if s.startswith('#'):
        s = s[1:]
        if len(s) == 3:
            s = ''.join(ch * 2 for ch in s)
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    raise ValueError(f'Unsupported color format: {color!r}')


class Palette:
    """Deterministic <=256-slot RGB palette supporting solid colors and AA ramps."""

    def __init__(self):
        self._colors = []
        self._named = {}
        self._ramps = {}  # name -> (bg_index, fg_index, lut_bytes)
        self._bytes_cache = None

    def add_color(self, name, color):
        rgb = _parse_rgb(color)
        if len(self._colors) >= 256:
            raise ValueError('Palette exceeded 256 color slots.')
        idx = len(self._colors)
        self._colors.append(rgb)
        self._named[name] = idx
        self._bytes_cache = None
        return idx

    def add_ramp(self, name, bg_color, fg_color, steps=16):
        if steps < 2:
            raise ValueError('Ramp steps must be at least 2.')
        if len(self._colors) + steps > 256:
            raise ValueError(f'Palette exceeded 256 slots while adding ramp {name!r}.')
        bg = _parse_rgb(bg_color)
        fg = _parse_rgb(fg_color)
        base = len(self._colors)
        denom = steps - 1
        for i in range(steps):
            t = i / denom
            self._colors.append((
                int(round(bg[0] * (1.0 - t) + fg[0] * t)),
                int(round(bg[1] * (1.0 - t) + fg[1] * t)),
                int(round(bg[2] * (1.0 - t) + fg[2] * t)),
            ))
        lut = bytes(base + (i * denom + 127) // 255 for i in range(256))
        self._ramps[name] = (base, base + denom, lut)
        self._bytes_cache = None
        return base, lut

    def color(self, name):
        return self._named[name]

    def ramp(self, name):
        return self._ramps[name]

    def lut(self, name):
        return self._ramps[name][2]

    @property
    def size(self):
        return len(self._colors)

    @property
    def bytes(self):
        if self._bytes_cache is None:
            flat = bytearray(768)
            for idx, (r, g, b) in enumerate(self._colors):
                o = idx * 3
                flat[o] = r
                flat[o + 1] = g
                flat[o + 2] = b
            self._bytes_cache = bytes(flat)
        return self._bytes_cache


class GlyphAtlas:
    """Pre-baked per-character anti-aliased bitmaps translated to a palette ramp."""

    def __init__(self, font, bg_index, lut):
        self.font = font
        self.bg_index = bg_index
        self.lut = lut
        self._glyphs = {}
        try:
            bbox = font.getbbox('Hg')
            self.line_height = max(1, bbox[3] - bbox[1])
            self.mid_offset = (bbox[1] + bbox[3]) / 2.0
        except Exception:
            self.line_height = 14
            self.mid_offset = 7.0
        for ch in _WARM_CHARS:
            self._bake(ch)

    def _bake(self, ch):
        adv = int(round(self.font.getlength(ch)))
        mask, (dx, dy) = self.font.getmask2(ch)
        mw, mh = mask.size
        if mw > 0 and mh > 0:
            mapped = bytes(mask).translate(self.lut)
            rows = tuple(mapped[r * mw:(r + 1) * mw] for r in range(mh))
        else:
            rows = ()
        entry = (adv, mw, mh, int(dx), int(dy), rows)
        self._glyphs[ch] = entry
        return entry

    def get(self, ch):
        entry = self._glyphs.get(ch)
        if entry is None:
            entry = self._bake(ch)
        return entry

    def text_width(self, text):
        glyphs = self._glyphs
        total = 0
        for ch in text:
            entry = glyphs.get(ch)
            if entry is None:
                entry = self._bake(ch)
            total += entry[0]
        return total

    def fit_text(self, text, max_width):
        value = ' '.join(str(text).split())
        if max_width <= 8:
            return ''
        if self.text_width(value) <= max_width:
            return value
        ellipsis_w = self.text_width('...')
        budget = max_width - ellipsis_w
        if budget <= 0:
            return ''
        acc = 0
        cut = 0
        for idx, ch in enumerate(value):
            w = self.get(ch)[0]
            if acc + w > budget:
                break
            acc += w
            cut = idx + 1
        return value[:cut].rstrip() + '...'

    def draw_text(self, buf, canvas_w, canvas_h, x, y, text, anchor='lt'):
        text = str(text or '')
        if not text:
            return int(x), int(y), 0, self.line_height
        total_w = self.text_width(text)
        h_align = anchor[0]
        v_align = anchor[1] if len(anchor) > 1 else 't'

        if h_align == 'm':
            start_x = int(round(x - total_w / 2.0))
        elif h_align == 'r':
            start_x = int(round(x - total_w))
        else:
            start_x = int(round(x))

        if v_align == 'm':
            start_y = int(round(y - self.mid_offset))
        else:
            start_y = int(round(y))

        cx = start_x
        bg = self.bg_index
        glyphs = self._glyphs

        for ch in text:
            entry = glyphs.get(ch)
            if entry is None:
                entry = self._bake(ch)
            adv, mw, mh, dx, dy, rows = entry
            if rows:
                gx = cx + dx
                gy = start_y + dy
                if gx >= canvas_w:
                    cx += adv
                    continue
                # Fast path: completely inside horizontal bounds and non-negative left bearing.
                if dx >= 0 and gx >= 0 and gx + mw <= canvas_w:
                    for r_idx, row in enumerate(rows):
                        ry = gy + r_idx
                        if 0 <= ry < canvas_h:
                            off = ry * canvas_w + gx
                            buf[off:off + mw] = row
                else:
                    # Clipped or negative-bearing glyph: preserve previous non-bg ink.
                    x0 = max(0, -gx)
                    x1 = min(mw, canvas_w - gx)
                    if x0 < x1:
                        for r_idx, row in enumerate(rows):
                            ry = gy + r_idx
                            if 0 <= ry < canvas_h:
                                base = ry * canvas_w + gx
                                for px in range(x0, x1):
                                    val = row[px]
                                    if val != bg:
                                        buf[base + px] = val
            cx += adv

        return start_x, start_y, total_w, self.line_height


@lru_cache(maxsize=128)
def _cached_atlas(font, bg_index, lut):
    return GlyphAtlas(font, bg_index, lut)


def get_atlas(font, palette, ramp_name):
    bg_index, _, lut = palette.ramp(ramp_name)
    return _cached_atlas(font, bg_index, lut)


def make_ramp_sprite(grayscale_im, palette, ramp_name):
    """Translate an 'L' grayscale image into a P-mode sprite matching `palette`."""
    lut = palette.lut(ramp_name)
    raw = grayscale_im.tobytes().translate(lut)
    sprite = Image.frombytes('P', grayscale_im.size, raw)
    sprite.putpalette(palette.bytes)
    return sprite


class FastCanvas:
    """Zero-copy P-mode canvas sharing a single bytearray between ImageDraw and glyph stamping."""

    def __init__(self, width, height, palette, bg_index=0):
        self.width = int(width)
        self.height = int(height)
        self.palette = palette
        if bg_index == 0:
            self.buf = bytearray(self.width * self.height)
        else:
            self.buf = bytearray([bg_index]) * (self.width * self.height)
        self.im = Image.frombuffer('P', (self.width, self.height), self.buf, 'raw', 'P', 0, 1)
        self.im.readonly = 0
        self.im.putpalette(palette.bytes)
        self.draw = ImageDraw.Draw(self.im)

    def text(self, font, ramp_name, x, y, value, anchor='lt'):
        atlas = get_atlas(font, self.palette, ramp_name)
        return atlas.draw_text(self.buf, self.width, self.height, x, y, value, anchor=anchor)

    def text_width(self, font, ramp_name, value):
        return get_atlas(font, self.palette, ramp_name).text_width(str(value or ''))

    def fit_text(self, font, ramp_name, value, max_width):
        return get_atlas(font, self.palette, ramp_name).fit_text(value, max_width)

    def to_png(self, compress_level=1):
        with io.BytesIO() as out:
            self.im.save(out, format='PNG', compress_level=compress_level)
            return out.getvalue()
