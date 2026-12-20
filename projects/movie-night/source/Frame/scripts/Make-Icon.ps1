$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$destination = Join-Path $PSScriptRoot '../src/Frame.App/Assets/Frame.ico'
$images = foreach ($size in @(16, 20, 24, 32, 48, 64, 128, 256)) {
    $bitmap = [Drawing.Bitmap]::new($size, $size)
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    $graphics.SmoothingMode = 'AntiAlias'
    $graphics.ScaleTransform(($size / 64.0), ($size / 64.0))
    $gold = [Drawing.SolidBrush]::new([Drawing.ColorTranslator]::FromHtml('#EAC17A'))
    $ink = [Drawing.SolidBrush]::new([Drawing.ColorTranslator]::FromHtml('#211B14'))
    $path = [Drawing.Drawing2D.GraphicsPath]::new()
    foreach ($arc in @(@(2,2,180),@(42,2,270),@(42,42,0),@(2,42,90))) {
        $path.AddArc($arc[0],$arc[1],20,20,$arc[2],90)
    }
    $path.CloseFigure()
    $graphics.FillPath($gold,$path)
    $graphics.FillRectangle($ink, 18, 14, 8, 36)
    $graphics.FillRectangle($ink, 23, 14, 24, 8)
    $graphics.FillRectangle($ink, 23, 29, 18, 7)
    $buffer = [IO.MemoryStream]::new()
    $bitmap.Save($buffer, [Drawing.Imaging.ImageFormat]::Png)
    [pscustomobject]@{Size=$size; Bytes=$buffer.ToArray()}
    $buffer.Dispose(); $path.Dispose(); $ink.Dispose(); $gold.Dispose(); $graphics.Dispose(); $bitmap.Dispose()
}
$file = [IO.File]::Create([IO.Path]::GetFullPath($destination))
$writer = [IO.BinaryWriter]::new($file)
try {
    $writer.Write([uint16]0); $writer.Write([uint16]1); $writer.Write([uint16]$images.Count)
    $offset = 6 + 16 * $images.Count
    foreach ($image in $images) {
        $dimension = [byte]($image.Size % 256)
        $writer.Write($dimension); $writer.Write($dimension); $writer.Write([uint16]0)
        $writer.Write([uint16]1); $writer.Write([uint16]32)
        $writer.Write([uint32]$image.Bytes.Length); $writer.Write([uint32]$offset)
        $offset += $image.Bytes.Length
    }
    foreach ($image in $images) { $writer.Write([byte[]]$image.Bytes) }
} finally { $writer.Dispose(); $file.Dispose() }
