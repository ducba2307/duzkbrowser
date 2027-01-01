"""Line icons drawn from the icon font that ships with Windows.

Tk cannot mix an icon font and a text font in one button, and emoji come out in uneven
sizes and weights. Each glyph is therefore drawn once into a small transparent image in
the exact colour asked for. Where the font is missing ``icon`` returns None and callers
keep their text label.
"""

from __future__ import annotations

import base64
import ctypes
import os
import struct
import tkinter as tk
import zlib


_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")

GLYPHS: dict[str, int] = {
    "globe": 0xE774,
    "chart": 0xE9D2,
    "shield": 0xEA18,
    "puzzle": 0xEA86,
    "windows": 0xE7C4,
    "code": 0xE943,
    "bolt": 0xE945,
    "lock": 0xE72E,
    "clock": 0xE823,
    "document": 0xE8A5,
    "video": 0xE714,
    "save": 0xE74E,
    "cloud": 0xE753,
    "camera": 0xE722,
    "checklist": 0xE9D5,
    "health": 0xE95E,
    "fingerprint": 0xE928,
    "sync": 0xE895,
    "history": 0xE81C,
    "trash": 0xE74D,
    "people": 0xE716,
    "person": 0xE77B,
    "sign_out": 0xF3B1,
    "search": 0xE721,
    "filter": 0xE71C,
    "more": 0xE712,
    "add": 0xE710,
    "close": 0xE711,
    "check": 0xE73E,
    "chevron_down": 0xE70D,
    "chevron_right": 0xE76C,
    "chevron_left": 0xE76B,
    "sun": 0xE706,
    "moon": 0xE708,
    "panel": 0xE8A0,
}


def png_bytes(width: int, height: int, rgba: bytes) -> bytes:
    """Encode raw RGBA rows as a PNG."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    stride = width * 4
    rows = b"".join(b"\0" + rgba[y * stride : (y + 1) * stride] for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b"")


def _glyph_alpha(text: str, size: int, fonts: tuple[str, ...] = _FONTS, weight: int = 400) -> bytes | None:
    """Return a size*size coverage mask for *text*, or None when no font in *fonts* exists."""
    if os.name != "nt":
        return None
    try:
        gdi = ctypes.WinDLL("gdi32")
        handle, integer, pointer = ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p
        gdi.CreateCompatibleDC.restype = handle
        gdi.CreateCompatibleDC.argtypes = [handle]
        gdi.CreateDIBSection.restype = handle
        gdi.CreateDIBSection.argtypes = [handle, pointer, ctypes.c_uint, pointer, handle, ctypes.c_uint]
        gdi.CreateFontW.restype = handle
        gdi.CreateFontW.argtypes = [integer] * 5 + [ctypes.c_uint] * 8 + [ctypes.c_wchar_p]
        gdi.SelectObject.restype = handle
        gdi.SelectObject.argtypes = [handle, handle]
        gdi.GetTextFaceW.argtypes = [handle, integer, ctypes.c_wchar_p]
        gdi.SetTextColor.argtypes = [handle, ctypes.c_uint]
        gdi.SetBkMode.argtypes = [handle, integer]
        gdi.SetTextAlign.argtypes = [handle, ctypes.c_uint]
        gdi.TextOutW.argtypes = [handle, integer, integer, ctypes.c_wchar_p, integer]
        gdi.GetTextExtentPoint32W.argtypes = [handle, ctypes.c_wchar_p, integer, pointer]
        gdi.DeleteObject.argtypes = [handle]
        gdi.DeleteDC.argtypes = [handle]
    except (AttributeError, OSError):
        return None

    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        return None
    bitmap = font = None
    try:
        info = ctypes.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, size, -size, 1, 32, 0, 0, 0, 0, 0, 0))
        bits = ctypes.c_void_p()
        bitmap = gdi.CreateDIBSection(dc, info, 0, ctypes.byref(bits), None, 0)
        if not bitmap:
            return None
        old_bitmap = gdi.SelectObject(dc, bitmap)
        result = None
        for face in fonts:
            font = gdi.CreateFontW(-size, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, face)
            old_font = gdi.SelectObject(dc, font)
            actual = ctypes.create_unicode_buffer(64)
            gdi.GetTextFaceW(dc, 64, actual)
            if actual.value.casefold() == face.casefold():
                gdi.SetTextColor(dc, 0xFFFFFF)
                gdi.SetBkMode(dc, 1)
                extent = (ctypes.c_long * 2)()
                gdi.GetTextExtentPoint32W(dc, text, len(text), extent)
                gdi.TextOutW(dc, (size - extent[0]) // 2, (size - extent[1]) // 2, text, len(text))
                gdi.GdiFlush()
                result = ctypes.string_at(bits, size * size * 4)[1::4]
            gdi.SelectObject(dc, old_font)
            gdi.DeleteObject(font)
            if result is not None:
                break
        gdi.SelectObject(dc, old_bitmap)
        return result
    finally:
        if bitmap:
            gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)


def _rgb(widget: tk.Misc, color: str) -> tuple[int, int, int]:
    red, green, blue = widget.winfo_rgb(color)
    return red >> 8, green >> 8, blue >> 8


def _photo(widget: tk.Misc, size: int, rgba: bytes, width: int | None = None) -> tk.PhotoImage:
    return tk.PhotoImage(master=widget, data=base64.b64encode(png_bytes(width or size, size, rgba)))


def _cache(widget: tk.Misc) -> dict:
    root = widget._root()
    if not hasattr(root, "_icon_cache"):
        root._icon_cache = {}
    return root._icon_cache


def scaled(widget: tk.Misc, size: int) -> int:
    """Convert a 96-dpi pixel size to the current display scale."""
    return max(size, round(size * float(widget.tk.call("tk", "scaling")) * 72 / 96))


def icon(widget: tk.Misc, name: str, size: int, color: str) -> tk.PhotoImage | None:
    """Return the named icon in *color*, or None when it cannot be drawn."""
    code = GLYPHS.get(name)
    if code is None or not color:
        return None
    size = scaled(widget, size)
    key = (name, size, str(color))
    cache = _cache(widget)
    if key not in cache:
        alpha = _glyph_alpha(chr(code), size)
        if alpha is None:
            return None
        rgb = bytes(_rgb(widget, color))
        cache[key] = _photo(widget, size, b"".join(rgb + alpha[i : i + 1] for i in range(size * size)))
    return cache[key]


def dot(widget: tk.Misc, size: int, color: str) -> tk.PhotoImage:
    """Return a smooth filled circle used as a status marker."""
    size = scaled(widget, size)
    key = ("dot", size, str(color))
    cache = _cache(widget)
    if key not in cache:
        rgb = bytes(_rgb(widget, color))
        centre = (size - 1) / 2
        pixels = bytearray()
        for y in range(size):
            for x in range(size):
                cover = size / 2 - ((x - centre) ** 2 + (y - centre) ** 2) ** 0.5
                pixels += rgb + bytes([round(255 * min(1.0, max(0.0, cover)))])
        cache[key] = _photo(widget, size, bytes(pixels))
    return cache[key]


def check_box(widget: tk.Misc, size: int, fill: str, edge: str, mark: str | None) -> tk.PhotoImage | None:
    """Return a square check box, ticked when *mark* is a colour; None without the icon font."""
    size = scaled(widget, size)
    key = ("check_box", size, fill, edge, mark)
    cache = _cache(widget)
    if key not in cache:
        tick = _glyph_alpha(chr(GLYPHS["check"]), size - 4)
        if tick is None:
            return None
        fill_rgb, edge_rgb, mark_rgb = (_rgb(widget, color) for color in (fill, edge, mark or fill))
        gap = scaled(widget, 6)
        pixels = bytearray()
        for y in range(size):
            for x in range(size + gap):
                if x >= size:  # transparent space before the label
                    pixels += bytes(4)
                    continue
                if x in (0, size - 1) or y in (0, size - 1):
                    color = edge_rgb
                else:
                    inside = mark and 2 <= x < size - 2 and 2 <= y < size - 2
                    ink = tick[(y - 2) * (size - 4) + x - 2] / 255 if inside else 0.0
                    color = tuple(round(a + (b - a) * ink) for a, b in zip(fill_rgb, mark_rgb))
                pixels += bytes(color) + b"\xff"
        cache[key] = _photo(widget, size, bytes(pixels), size + gap)
    return cache[key]


def radio_button(widget: tk.Misc, size: int, fill: str, edge: str, mark: str | None) -> tk.PhotoImage:
    """Return a round option marker with a centre dot when *mark* is a colour."""
    size = scaled(widget, size)
    key = ("radio", size, fill, edge, mark)
    cache = _cache(widget)
    if key not in cache:
        fill_rgb, edge_rgb, mark_rgb = (_rgb(widget, color) for color in (fill, edge, mark or fill))
        centre, gap = (size - 1) / 2, scaled(widget, 6)
        pixels = bytearray()
        for y in range(size):
            for x in range(size + gap):
                distance = ((x - centre) ** 2 + (y - centre) ** 2) ** 0.5
                inner = min(1.0, max(0.0, size / 2 - 1 - distance))
                dot_cover = min(1.0, max(0.0, size * 0.2 + 0.5 - distance))
                ring = [round(e + (f - e) * inner) for e, f in zip(edge_rgb, fill_rgb)]
                color = [round(r + (m - r) * dot_cover) for r, m in zip(ring, mark_rgb)]
                pixels += bytes(color) + bytes([round(255 * min(1.0, max(0.0, size / 2 - distance)))])
        cache[key] = _photo(widget, size, bytes(pixels), size + gap)
    return cache[key]


def app_logo_png(size: int, fill: tuple[int, int, int]) -> bytes:
    """Draw the app mark: a white D on a rounded square."""
    letter = _glyph_alpha("D", size, ("Segoe UI Semibold", "Segoe UI"), 600) if size else None
    radius = size * 0.22
    pixels = bytearray()
    for y in range(size):
        for x in range(size):
            dx = max(radius - x - 0.5, x + 0.5 - (size - radius), 0.0)
            dy = max(radius - y - 0.5, y + 0.5 - (size - radius), 0.0)
            cover = min(1.0, max(0.0, radius - (dx * dx + dy * dy) ** 0.5 + 0.5))
            ink = letter[y * size + x] / 255 if letter else 0.0
            pixels += bytes(round(c + (255 - c) * ink) for c in fill) + bytes([round(255 * cover)])
    return png_bytes(size, size, bytes(pixels))


def set_window_icon(root: tk.Misc, color: str) -> None:
    """Use the app mark for this window and every dialog opened from it."""
    try:
        fill = _rgb(root, color)
        root._app_icons = [
            tk.PhotoImage(master=root, data=base64.b64encode(app_logo_png(size, fill))) for size in (64, 32, 16)
        ]
        root.iconphoto(True, *root._app_icons)
    except tk.TclError:
        pass
