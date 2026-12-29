"""Verify complete small Chinese menu labels against locally rendered Windows fonts."""
from collections import Counter
import ctypes as c
from ctypes import wintypes as w
from functools import lru_cache

from . import capture_dual as cap

_gdi = c.WinDLL("gdi32")
_gdi.CreateFontW.argtypes = [c.c_int] * 13 + [w.LPCWSTR]
_gdi.CreateFontW.restype = w.HANDLE
_gdi.GetGlyphIndicesW.argtypes = [w.HDC, w.LPCWSTR, c.c_int, c.POINTER(w.WORD), w.DWORD]
_gdi.GetGlyphIndicesW.restype = w.DWORD
_gdi.TextOutW.argtypes = [w.HDC, c.c_int, c.c_int, w.LPCWSTR, c.c_int]

_CONTEXT = ("打开微信", "显示微信", "锁定", "锁定微信", "关闭声音", "设置", "意见反馈",
            "帮助与反馈", "迁移与备份", "聊天记录管理", "静音", "打开主面板")
_LABELS = ("退出微信",) + _CONTEXT


def _trim(rows):
    while rows and not rows[0]:
        rows.pop(0)
    while rows and not rows[-1]:
        rows.pop()
    if not rows:
        return ()
    left = min((v & -v).bit_length()-1 for v in rows if v)
    return tuple(row >> left for row in rows)


@lru_cache(maxsize=192)
def _samples(font, size, quality):
    # Cache only labels rendered here, never the user's popup.
    width, height = 256, 48
    dc, bitmap, bits = cap._create_dib(width, height * len(_LABELS))
    pen = _gdi.CreateFontW(-size, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, quality, 0, font)
    previous = cap.gdi32.SelectObject(dc, pen) if pen else None
    try:
        if not previous:
            return {}
        c.memset(bits, 255, width * height * len(_LABELS) * 4)
        for index, label in enumerate(_LABELS):
            # Reject fonts that render Chinese as identical missing-glyph boxes.
            indices = (w.WORD * len(label))()
            if (_gdi.GetGlyphIndicesW(dc, label, len(label), indices, 1) != len(label)
                    or 0xffff in indices or 0 in indices or len(set(indices)) < len(set(label))):
                continue
            if not _gdi.TextOutW(dc, 0, index * height, label, len(label)):
                return {}
        cap.gdi32.GdiFlush()
        samples = {}
        table = bytes(int(i < 150) for i in range(256))
        for index, label in enumerate(_LABELS):
            data = c.string_at(bits.value + index*width*height*4, width*height*4)[1::4].translate(table)
            rows = _trim([sum(1 << x for x, v in enumerate(data[i:i+width]) if v)
                          for i in range(0, len(data), width)])
            if rows:
                samples[label] = rows
        return samples
    finally:
        if previous:
            cap.gdi32.SelectObject(dc, previous)
        if pen:
            cap.gdi32.DeleteObject(pen)
        cap.gdi32.DeleteDC(dc)
        cap.gdi32.DeleteObject(bitmap)


def _bands(values, gap):
    start = end = None
    for i, value in enumerate(values):
        if not value:
            continue
        if end is None or i-end > gap:
            if start is not None:
                yield start, end
            start = i
        end = i + 1
    if start is not None:
        yield start, end


def _labels(raw, width, height):
    # Split on blank rows, then on gaps wider than the space between characters.
    # No sliding over prefixes or accepting a substring of a longer label.
    grey = raw[1::4]
    rows = []
    for i in range(0, len(grey), width):
        line = grey[i:i+width]
        bg = Counter(line).most_common(1)[0][0]
        row = sum(1 << x for x in range(3, width-3) if abs(line[x]-bg) >= 96)
        rows.append(row)
    for top, bottom in _bands(rows, 1):
        height_px = bottom-top
        if not 9 <= height_px <= 35:
            continue
        mask = 0
        for row in rows[top:bottom]:
            mask |= row
        runs = list(_bands(((mask >> x) & 1 for x in range(width)), max(3, height_px//3)))
        for index, (left, right) in enumerate(runs):
            # Allow an icon to the left, but not a longer sentence or suffix.
            if index != len(runs)-1 or index > 1 or (index and runs[0][1]-runs[0][0] > height_px*1.6):
                continue
            if not 1.45*height_px <= right-left <= 7*height_px:
                continue
            clip = (1 << (right-left))-1
            glyphs = _trim([(v >> left) & clip for v in rows[top:bottom]])
            if glyphs:
                yield glyphs, left, top, right, bottom


def _matches(rows, sample, length):
    if not sample or len(rows) != len(sample):
        return False
    width = max(rows).bit_length()
    if width != max(sample).bit_length():
        return False
    # Compare every character separately so "退出" cannot carry the score.
    for i in range(length):
        mask = (1 << ((i+1)*width//length)) - (1 << (i*width//length))
        same = sum((a & b & mask).bit_count() for a, b in zip(rows, sample))
        total = sum((v & mask).bit_count() for v in rows + sample)
        if not total or 2*same < .91*total:
            return False
    return True


def recognize(raw, width, height):
    """Return exact labels and local bounds. Fail closed on oversized or invalid input."""
    if not 60 <= width <= 640 or not 28 <= height <= 1200 or len(raw) != width*height*4:
        return []
    found = []
    for count, (rows, left, top, right, bottom) in enumerate(_labels(raw, width, height)):
        if count >= 24:
            return []
        labels = set()
        for size in range(max(10, len(rows)-1), min(33, len(rows)+6)):
            possible = [label for label in _LABELS if abs(size*len(label)-(right-left)) <= 4]
            if not possible:
                continue
            for font, quality in (("SimSun", 3), ("Microsoft YaHei UI", 5), ("Microsoft YaHei", 4)):
                samples = _samples(font, size, quality)
                for label in possible:
                    if _matches(rows, samples.get(label), len(label)):
                        labels.add(label)
        if len(labels) == 1:
            label = labels.pop()
            if label == "退出微信" and right > width - 5:
                continue
            found.append((label, left, top, right-left, bottom-top))
    return found
