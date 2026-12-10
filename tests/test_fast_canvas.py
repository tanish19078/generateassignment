import io
import pytest
from PIL import Image, ImageFont

from fast_canvas import FastCanvas, GlyphAtlas, Palette, get_atlas, make_ramp_sprite


def _test_font(size=18):
    for candidate in (
        'arial.ttf',
        'C:/Windows/Fonts/arial.ttf',
        '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
        '/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf',
    ):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def test_palette_colors_ramps_and_overflow():
    pal = Palette()
    bg = pal.add_color('bg', '#ffffff')
    ink = pal.add_color('ink', (15, 23, 42))
    assert bg == 0
    assert ink == 1
    base, lut = pal.add_ramp('text', '#ffffff', '#0f172a', steps=16)
    assert base == 2
    assert len(lut) == 256
    assert lut[0] == base
    assert lut[255] == base + 15
    assert len(pal.bytes) == 768
    assert pal.size == 18

    # Filling beyond 256 slots must raise ValueError.
    for i in range(256 - pal.size):
        pal.add_color(f'c{i}', (i % 256, 0, 0))
    assert pal.size == 256
    with pytest.raises(ValueError):
        pal.add_color('overflow', '#000000')

    pal2 = Palette()
    pal2.add_ramp('r1', '#000000', '#ffffff', steps=250)
    with pytest.raises(ValueError):
        pal2.add_ramp('r2', '#000000', '#ffffff', steps=10)


def test_glyph_atlas_ascii_unicode_fit_and_clipping():
    pal = Palette()
    pal.add_color('bg', '#ffffff')
    pal.add_ramp('ink', '#ffffff', '#111827', steps=16)
    font = _test_font(18)
    atlas = get_atlas(font, pal, 'ink')
    assert isinstance(atlas, GlyphAtlas)

    # ASCII + lazy Unicode width and drawing
    assert atlas.text_width('Hello') > 0
    assert atlas.text_width('€→λ') > 0
    assert atlas.fit_text('short', 500) == 'short'
    clipped = atlas.fit_text('A very long attribute label that cannot fit', 90)
    assert clipped.endswith('...')
    assert atlas.text_width(clipped) <= 90
    assert atlas.fit_text('tiny', 4) == ''

    # Out-of-bounds clipping should never raise and should paint visible portion
    cv = FastCanvas(80, 30, pal, 0)
    cv.text(font, 'ink', -10, -4, 'Clipped Left/Top')
    cv.text(font, 'ink', 65, 10, 'Clipped Right')
    cv.text(font, 'ink', 10, 24, 'Clipped Bottom')
    assert any(b != 0 for b in cv.buf)
    cv.im.close()


def test_glyph_atlas_preserves_ink_on_negative_bearing():
    pal = Palette()
    pal.add_color('bg', '#ffffff')
    base, lut = pal.add_ramp('ink', '#ffffff', '#000000', steps=16)
    font = _test_font(16)
    atlas = GlyphAtlas(font, base, lut)

    # Inject a synthetic negative-bearing glyph whose left pixel is bg and right pixel is fg.
    fg = base + 15
    atlas._glyphs['X'] = (4, 2, 1, -1, 0, (bytes([base, fg]),))
    buf = bytearray([base] * 20)
    buf[4] = fg  # Existing ink right before gx = 5 + (-1) = 4
    atlas.draw_text(buf, 20, 1, 5, 0, 'X', anchor='lt')
    assert buf[4] == fg  # Previous ink was NOT overwritten by bg pixel
    assert buf[5] == fg  # New glyph ink was stamped


def test_fast_canvas_zero_copy_draw_sprite_and_png():
    pal = Palette()
    bg = pal.add_color('bg', '#ffffff')
    line = pal.add_color('line', '#1e40af')
    pal.add_ramp('ink', '#ffffff', '#0f172a', steps=16)
    pal.add_ramp('sprite', '#ffffff', '#1e40af', steps=16)

    cv = FastCanvas(240, 120, pal, bg)
    cv.draw.rectangle((10, 10, 230, 110), outline=line, width=2)
    cv.text(_test_font(18), 'ink', 120, 60, 'Zero-Copy P-Mode', anchor='mm')

    gray = Image.new('L', (16, 16), 0)
    for i in range(16):
        gray.putpixel((i, i), 255)
    sprite = make_ramp_sprite(gray, pal, 'sprite')
    cv.im.paste(sprite, (20, 20))
    gray.close()
    sprite.close()

    png_bytes = cv.to_png(compress_level=1)
    cv.im.close()

    with Image.open(io.BytesIO(png_bytes)) as im:
        assert im.size == (240, 120)
        assert im.mode == 'P'
        colors = im.getcolors()
        assert colors is not None
        assert 2 < len(colors) <= 256
