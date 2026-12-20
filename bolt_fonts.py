#!/usr/bin/env python3
"""
TTF-to-Bolt Bitstream FontData generator (with Latin + Cyrillic support!).
Generates 100% compliant Bolt Browser 2.52 FontData blobs (1-bit or 4-bit alpha)
tailored to the phone's screen resolution (<PN,w,h>).
"""
import os
import struct
from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\tahoma.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
]


def _find_ttf() -> str:
    for p in FONT_CANDIDATES:
        if os.path.isfile(p):
            return p
    raise FileNotFoundError("No TrueType font found on system")


# Cache generated font sets by (sizes_tuple, use_4bit)
_FONT_CACHE: dict[tuple, list[tuple[int, bytes]]] = {}


def pick_font_sizes_for_screen(screen_w: int, screen_h: int) -> tuple[int, int, int]:
    """Choose readable (small, medium, large) pixel sizes based on phone screen width."""
    if screen_w <= 140:
        return (9, 10, 12)
    if screen_w <= 190:
        return (10, 12, 14)
    if screen_w <= 260:
        return (11, 13, 16)
    return (12, 15, 18)


def build_bolt_font(font_id: int, px_size: int, use_4bit: bool = True) -> bytes:
    """Render Latin (0..255) + Cyrillic (U+0400..U+045F) into Bolt's binary FontData format."""
    ttf_path = _find_ttf()
    font = ImageFont.truetype(ttf_path, px_size)
    ascent, descent = font.getmetrics()
    # Clamp to signed byte range
    asc_b = max(4, min(120, ascent))
    desc_b = -max(1, min(60, descent))  # Negative! bf.d() = ascent - descent

    # Unicode codepoints > 255 (MUST be sorted ascending for binary search in bf.a(short, int)!)
    # Include Cyrillic U+0401 (Ё), U+0410..U+044F (А-я), U+0451 (ё), plus common punctuation (—, –, «, », …)
    extra_cps = sorted(
        list(range(0x0401, 0x0452)) + [0x2013, 0x2014, 0x2026, 0x2190, 0x2192]
    )
    num_uni = len(extra_cps)
    table_end = 14 + 256 * 2 + num_uni * 4

    glyph_data = bytearray()
    empty_offset: int | None = None

    def render_glyph(ch: str) -> int:
        nonlocal empty_offset
        code = ord(ch)
        if code < 32 or code == 127:
            if empty_offset is not None:
                return empty_offset
            empty_offset = table_end + len(glyph_data)
            # 5-byte header: y_off=0, x_off=0, adv=0, w=0, h=0
            glyph_data.extend(bytes([0, 0, 0, 0, 0]))
            return empty_offset

        # Measure advance
        try:
            adv = int(round(font.getlength(ch)))
        except Exception:
            adv = max(4, px_size // 2)
        adv = max(1, min(127, adv))

        if ch == " ":
            off = table_end + len(glyph_data)
            glyph_data.extend(bytes([0, 0, adv, 0, 0]))
            return off

        # Render glyph onto small canvas with baseline at y = asc_b + 2
        pad = 4
        cw = max(adv + pad * 2, px_size * 2)
        ch_h = asc_b + abs(desc_b) + pad * 2
        img = Image.new("L", (cw, ch_h), 0)
        draw = ImageDraw.Draw(img)
        draw.text((pad, pad), ch, fill=255, font=font)

        bbox = img.getbbox()
        if not bbox:
            off = table_end + len(glyph_data)
            glyph_data.extend(bytes([0, 0, adv, 0, 0]))
            return off

        x0, y0, x1, y1 = bbox
        w = x1 - x0
        h = y1 - y0
        if w > 64 or h > 64:
            w = min(w, 64)
            h = min(h, 64)
            x1 = x0 + w
            y1 = y0 + h

        # Baseline in img is at y = pad + asc_b
        # bf.java draws glyph top at (baseline_y - var_short_a) and left at (pen_x + var_short_b)
        y_off = (pad + asc_b) - y0
        x_off = x0 - pad
        y_off = max(-127, min(127, y_off))
        x_off = max(-127, min(127, x_off))

        off = table_end + len(glyph_data)
        glyph_data.extend(struct.pack("bbBBB", y_off, x_off, adv, w, h))

        crop = img.crop((x0, y0, x1, y1))
        px = list(crop.getdata())
        if use_4bit:
            # 4-bit alpha, 2 pixels per byte (high nibble first)
            for idx in range(0, len(px), 2):
                hi = (px[idx] >> 4) & 0x0F
                lo = ((px[idx + 1] >> 4) & 0x0F) if idx + 1 < len(px) else 0
                glyph_data.append((hi << 4) | lo)
        else:
            # 1-bit monochrome, row-aligned MSB-first
            row_bytes = (w + 7) >> 3
            for r in range(h):
                rbase = r * w
                for rb in range(row_bytes):
                    byte_val = 0
                    for b in range(8):
                        c = rb * 8 + b
                        if c < w and px[rbase + c] >= 110:
                            byte_val |= (128 >> b)
                    glyph_data.append(byte_val)
        return off

    ascii_offsets = []
    for c in range(256):
        # Only render printable ASCII 32..126 + common Latin-1 160..255 to keep RMS tiny & fast!
        if 32 <= c <= 126 or c in (160, 169, 171, 174, 187):
            ascii_offsets.append(render_glyph(chr(c)))
        else:
            ascii_offsets.append(render_glyph("\x00"))

    uni_pairs = []
    for cp in extra_cps:
        uni_pairs.append((cp, render_glyph(chr(cp))))

    # Build font blob
    blob = bytearray(14)
    blob[0] = font_id & 0xFF
    blob[1] = 0  # flags = 0 (5-byte glyph header)
    blob[2] = 0
    blob[3] = 1
    blob[4] = 0
    blob[5] = 255
    blob[6] = 0
    blob[7] = 0
    blob[8] = asc_b & 0xFF
    blob[9] = desc_b & 0xFF
    blob[10] = 2
    blob[11] = 2
    struct.pack_into(">H", blob, 12, num_uni)

    for off in ascii_offsets:
        blob.extend(struct.pack(">H", off))
    for cp, off in uni_pairs:
        blob.extend(struct.pack(">HH", cp, off))
    blob.extend(glyph_data)

    # Outer FontData wrapper: [0, 1, 0, 4, size_hi, size_lo] + blob
    if len(blob) > 65535:
        raise ValueError(f"Font blob too large ({len(blob)} bytes > 65535)")
    return bytes([0, 1, 0, 4]) + struct.pack(">H", len(blob)) + bytes(blob)


def get_fonts_for_device(screen_w: int, screen_h: int, use_4bit: bool) -> list[tuple[int, bytes]]:
    """Return [(8, small_dat), (9, med_dat), (10, large_dat)] cached for this screen & bit depth."""
    sizes = pick_font_sizes_for_screen(screen_w, screen_h)
    key = (sizes, use_4bit)
    if key not in _FONT_CACHE:
        print(f"[FONT] Generating Bitstream fonts for {screen_w}x{screen_h} (sizes={sizes}, 4bit={use_4bit})...")
        result = [
            (8, build_bolt_font(8, sizes[0], use_4bit=use_4bit)),
            (9, build_bolt_font(9, sizes[1], use_4bit=use_4bit)),
            (10, build_bolt_font(10, sizes[2], use_4bit=use_4bit)),
        ]
        _FONT_CACHE[key] = result
        print(f"[FONT] Ready: {[len(d) for _, d in result]} bytes (Latin + Cyrillic!)")
    return _FONT_CACHE[key]


if __name__ == "__main__":
    for w, h, f4 in [(176, 220, False), (240, 320, True)]:
        fonts = get_fonts_for_device(w, h, f4)
        print(f"OK {w}x{h} 4bit={f4}: {[len(b) for _, b in fonts]}")
