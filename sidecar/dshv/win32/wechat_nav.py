"""Find a painted three-line menu icon in the bottom of Weixin's left rail."""
import ctypes as c

from . import capture_dual as cap


def _strip(hwnd, width, height, top):
    # Clip rendering to the navigation strip. Never save or OCR the chat pane.
    if top < 0 or top + height > 8192:
        return None
    dc, bitmap, bits = cap._create_dib(width, top + height)
    try:
        if not cap.user32.PrintWindow(hwnd, dc, cap.PW_RENDERFULLCONTENT):
            return None
        cap.gdi32.GdiFlush()
        return c.string_at(bits.value + top * width * 4, width * height * 4)
    finally:
        cap.gdi32.DeleteDC(dc)
        cap.gdi32.DeleteObject(bitmap)


def _bars(raw, width, height, scale):
    """Require an isolated, evenly spaced stack with matching ends and contrast."""
    if not raw or len(raw) != width * height * 4:
        return None
    grey = raw[1::4]
    low, high = int(10 * scale), int(28 * scale)
    groups = []
    for y in range(height):
        row = grey[y*width:(y+1)*width]
        x = 2
        while x < width-low-2:
            bg = row[x-2]
            if abs(row[x]-bg) < 48 or abs(row[x-1]-bg) > 35:
                x += 1
                continue
            end = x+1
            sign = 1 if row[x] > bg else -1
            while end < width and (row[end]-bg)*sign >= 38:
                end += 1
            if (low <= end-x <= high and x >= low//2 and end+1 < width and abs(row[end+1]-bg) <= 16
                    and abs(row[x]-row[end+1]) >= 48
                    and abs(row[x-low//2]-bg) <= 16 and end+low//2 < width
                    and abs(row[end+low//2]-bg) <= 16
                    and 18*scale <= (x+end)/2 <= 55*scale):
                if (groups and groups[-1][3] == y-1 and abs(groups[-1][0]-x) <= 1
                        and abs(groups[-1][1]-end) <= 1 and groups[-1][4] == sign):
                    groups[-1][3] = y
                else:
                    groups.append([x, end, y, y, sign])
            x += 1
    candidates = []
    for a, b, d in zip(groups, groups[1:], groups[2:]):
        length = a[1]-a[0]
        gap = b[2]-a[2]
        if (not .21*length <= gap <= .5*length or abs(d[2]-b[2]-gap) > 1
                or not 10*scale <= height-d[3] <= 125*scale):
            continue
        if any(abs(g[0]-a[0]) > 1 or abs(g[1]-a[1]) > 1 or g[4] != a[4]
               or g[3]-g[2]+1 > min(gap-1, 3*scale) for g in (a, b, d)):
            continue
        if a[2] < 3 or d[3]+3 >= height:
            continue
        # Reject text, grid cells and other icons with vertical strokes.
        blank = [a[2]-3, (a[3]+b[2]+1)//2, (b[3]+d[2]+1)//2, d[3]+3]
        rows = [grey[y*width+a[0]-2:y*width+a[1]+2] for y in blank]
        if all(max(row)-min(row) < 28 for row in rows):
            candidates.append(((a[0]+a[1])//2, (b[2]+b[3])//2))
    return candidates[0] if len(candidates) == 1 else None


def menu_point(hwnd, rect):
    l, t, r, b = rect
    dpi = getattr(cap.user32, "GetDpiForWindow", None)
    scale = max(1, min(3, (dpi(c.c_void_p(hwnd)) if dpi else 96)/96))
    if r-l < 600*scale or b-t < 400*scale:
        return None
    width, height = round(72*scale), round(160*scale)
    top = b-t-height
    point = _bars(_strip(hwnd, width, height, top), width, height, scale)
    if point and point == _bars(_strip(hwnd, width, height, top), width, height, scale):
        return l+point[0], t+top+point[1]
    return None
