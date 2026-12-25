"""Read a small popup using Windows' local OCR. No files or screen-wide grab."""
import ctypes as c
import json
import os
import subprocess
from . import capture_dual as cap

# Only pixels are passed on stdin. No window text is interpolated into code.
_OCR = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType=WindowsRuntime]
$null=[Windows.Globalization.Language, Windows.Foundation, ContentType=WindowsRuntime]
$lang=[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages |
    Where-Object LanguageTag -match '^zh' | Select-Object -First 1
if (!$lang) { $lang=[Windows.Globalization.Language]::new('en-US') }
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if (!$engine) { throw 'OCR language missing' }
$inputStream=[IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($inputStream)
$buffer=[System.Runtime.InteropServices.WindowsRuntime.WindowsRuntimeBufferExtensions]::AsBuffer($inputStream.ToArray())
$bitmap=[Windows.Graphics.Imaging.SoftwareBitmap]::CreateCopyFromBuffer($buffer,
    [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,WIDTH,HEIGHT,[Windows.Graphics.Imaging.BitmapAlphaMode]::Ignore)
$async=[System.WindowsRuntimeSystemExtensions].GetMethods() |
    Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetGenericArguments().Count -eq 1 } |
    Select-Object -First 1
$task=$async.MakeGenericMethod([Windows.Media.Ocr.OcrResult]).Invoke($null,@($engine.RecognizeAsync($bitmap)))
foreach ($line in $task.GetAwaiter().GetResult().Lines) {
    $words=foreach ($word in $line.Words) {
        $r=$word.BoundingRect
        @{text=$word.Text; x=$r.X; y=$r.Y; w=$r.Width; h=$r.Height}
    }
    ConvertTo-Json -InputObject @($words) -Compress
}
"""


def pixels(hwnd, width, height):
    dc, bitmap, bits = cap._create_dib(width, height)
    try:
        if not cap.user32.PrintWindow(hwnd, dc, cap.PW_RENDERFULLCONTENT):
            raise RuntimeError("popup_capture_failed")
        cap.gdi32.GdiFlush()
        return c.string_at(bits, width * height * 4)
    finally:
        cap.gdi32.DeleteDC(dc)
        cap.gdi32.DeleteObject(bitmap)


def recognize(raw, width, height):
    # HALFTONE interpolation preserves the strokes of small Chinese text.
    scale = min(3, 3200 // max(width, height))
    src, src_bmp, src_bits = cap._create_dib(width, height)
    try:
        c.memmove(src_bits, raw, len(raw))
        dst, dst_bmp, dst_bits = cap._create_dib(width * scale, height * scale)
        try:
            cap.gdi32.SetStretchBltMode(c.c_void_p(dst), 4)
            if not cap.gdi32.StretchBlt(c.c_void_p(dst), 0, 0, width * scale, height * scale,
                                        c.c_void_p(src), 0, 0, width, height, cap.SRCCOPY):
                raise RuntimeError("popup_scale_failed")
            cap.gdi32.GdiFlush()
            raw = c.string_at(dst_bits, width * height * scale * scale * 4)
        finally:
            cap.gdi32.DeleteDC(dst)
            cap.gdi32.DeleteObject(dst_bmp)
    finally:
        cap.gdi32.DeleteDC(src)
        cap.gdi32.DeleteObject(src_bmp)
    script = _OCR.replace("WIDTH", str(width * scale)).replace("HEIGHT", str(height * scale))
    exe = os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    result = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", script],
                            input=raw, capture_output=True, timeout=6, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError("windows_ocr_unavailable")
    return [[(w["text"], w["x"]/scale, w["y"]/scale, w["w"]/scale, w["h"]/scale)
             for w in json.loads(line)] for line in result.stdout.decode("utf-8-sig").splitlines() if line]
