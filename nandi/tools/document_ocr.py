"""Read printed text with the installed Windows OCR engine, using only memory streams."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

IMAGE_TYPES = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff", ".bmp": b"BM"}
MAX_OCR_PAGES = 12


class OcrError(Exception):
    """Safe message for an unavailable or failed local recognizer."""


# Only this fixed command is executed. A byte count, one-based PDF page numbers,
# then the approved bytes travel over stdin. Zero denotes an image, 255 a single
# PDF page to render for vision without running OCR.
_WINDOWS_OCR = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapTransform, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType=WindowsRuntime]
$null = [Windows.Data.Pdf.PdfPageRenderOptions, Windows.Data.Pdf, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$methods = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1
}
$operation = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' }
$action = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' }
function Get-WinResult($Async, [Type]$Type) {
    $task = $operation.MakeGenericMethod($Type).Invoke($null, @($Async))
    return $task.GetAwaiter().GetResult()
}
$pipe = [Console]::OpenStandardInput()
$count = $pipe.ReadByte()
$renderOnly = $count -eq 255
if ($renderOnly) {
    $count = 1
    $limit = 2600
} else {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    if (!$engine) {
        $language = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Select-Object -First 1
        if (!$language) { exit 3 }
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
    }
    if (!$engine) { exit 3 }
    $limit = [Math]::Min(2600, [int][Windows.Media.Ocr.OcrEngine]::MaxImageDimension)
}
function Read-PrintedLines($Stream) {
    $Stream.Seek(0)
    $decoder = Get-WinResult ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($Stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $w = [double]$decoder.PixelWidth
    $h = [double]$decoder.PixelHeight
    if ($w * $h -gt 32000000 -or $decoder.FrameCount -ne 1) { exit 4 }
    $scale = [Math]::Min(2.0, $limit / [Math]::Max($w, $h))
    $transform = [Windows.Graphics.Imaging.BitmapTransform]::new()
    $transform.ScaledWidth = [Math]::Max(1, [int]($w * $scale))
    $transform.ScaledHeight = [Math]::Max(1, [int]($h * $scale))
    $op = $decoder.GetSoftwareBitmapAsync(
        [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,
        [Windows.Graphics.Imaging.BitmapAlphaMode]::Ignore, $transform,
        [Windows.Graphics.Imaging.ExifOrientationMode]::RespectExifOrientation,
        [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)
    $bitmap = Get-WinResult $op ([Windows.Graphics.Imaging.SoftwareBitmap])
    try {
        $result = Get-WinResult ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        foreach ($line in $result.Lines) { $line.Text }
    } finally { $bitmap.Dispose() }
}
$pages = @(for ($i = 0; $i -lt $count; $i++) { $pipe.ReadByte() })
$memory = [System.IO.MemoryStream]::new()
$pipe.CopyTo($memory)
$memory.Position = 0
$source = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($memory)
$results = @{}
if ($count -eq 0) {
    $results['0'] = @(Read-PrintedLines $source)
} else {
    $pdf = Get-WinResult ([Windows.Data.Pdf.PdfDocument]::LoadFromStreamAsync($source)) ([Windows.Data.Pdf.PdfDocument])
    foreach ($number in $pages) {
        $page = $pdf.GetPage($number - 1)
        $stream = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
        try {
            $options = [Windows.Data.Pdf.PdfPageRenderOptions]::new()
            $factor = $limit / [Math]::Max($page.Size.Width, $page.Size.Height)
            $options.DestinationWidth = [Math]::Max(1, [int]($page.Size.Width * $factor))
            $options.DestinationHeight = [Math]::Max(1, [int]($page.Size.Height * $factor))
            $render = $page.RenderToStreamAsync($stream, $options)
            $null = $action.Invoke($null, @($render)).GetAwaiter().GetResult()
            if ($renderOnly) {
                $stream.Seek(0)
                $png = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream)
                $png.CopyTo([Console]::OpenStandardOutput())
                exit 0
            }
            $results[[string]$number] = @(Read-PrintedLines $stream)
        } finally { $stream.Dispose(); $page.Dispose() }
    }
}
$source.Dispose()
$json = ConvertTo-Json -InputObject $results -Compress -Depth 3
if ($json.Length -gt 1000000) { exit 4 }
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::Write($json)
"""


def _windows_reader(data, header, timeout):
    if sys.platform != "win32":
        raise OcrError("Local OCR and PDF rendering require Windows.")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        return subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_OCR],
            input=header + data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        raise OcrError("Local OCR failed to start or timed out.") from None


def render_page(data: bytes, page: int) -> bytes:
    """Return a single PDF page as a PNG. No other page is passed to vision."""
    if not 1 <= page <= 100:
        raise OcrError("Choose a PDF page from 1 to 100.")
    proc = _windows_reader(data, bytes([255, page]), 15)
    if proc.returncode or not proc.stdout.startswith(IMAGE_TYPES[".png"]):
        raise OcrError("I couldn't render that PDF page. Check the page number and file.")
    return proc.stdout


def recognize(data: bytes, pages: tuple[int, ...] = ()) -> dict[int, list[str]]:
    """Return OCR lines by one-based PDF page, or by key 0 for a single image."""
    if len(pages) > MAX_OCR_PAGES or any(not 1 <= p <= 100 for p in pages):
        raise OcrError(f"Choose a PDF with up to {MAX_OCR_PAGES} scanned pages.")
    proc = _windows_reader(data, bytes([len(pages), *pages]), 12 + 3 * len(pages))
    try:
        if proc.returncode == 3:
            raise OcrError("No Windows OCR language is installed.")
        if proc.returncode == 4:
            raise OcrError("Use a single image up to 32 megapixels or a shorter scan.")
        if proc.returncode:
            raise ValueError
        rows = json.loads(proc.stdout.decode("utf-8"))
        if not isinstance(rows, dict) or set(rows) != {str(i) for i in pages or (0,)}:
            raise ValueError
        if any(not isinstance(lines, list) or any(not isinstance(s, str) for s in lines)
               for lines in rows.values()):
            raise ValueError
        return {int(i): lines for i, lines in rows.items()}
    except (ValueError, RecursionError):
        raise OcrError("Local OCR failed. Check the image or Windows OCR language and try again.") from None
