# Package the unmodified inventory artwork from the DS3 PC manual for local use.
# Input: out/local-art/inventory-menu.png. No download or installation.
$ErrorActionPreference = 'Stop'
$folder = Join-Path $PSScriptRoot 'out\local-art'
$file = Join-Path $folder 'inventory-menu.png'
if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne '4E3EA4C80056A4801B9FD706555D74CF8EAC482001C978F49560B3D71B1321F5') {
    throw 'Unexpected menu artwork.'
}
Add-Type -AssemblyName PresentationCore
$image = [Windows.Media.Imaging.BitmapFrame]::Create([Uri]::new($file))
$sizes = @(16,20,24,32,40,48,64,96,128,256)
$frames = foreach ($size in $sizes) {
    $scale = $size / $image.PixelWidth
    $bitmap = [Windows.Media.Imaging.TransformedBitmap]::new($image,[Windows.Media.ScaleTransform]::new($scale,$scale))
    $png = [Windows.Media.Imaging.PngBitmapEncoder]::new()
    $rgba = [Windows.Media.Imaging.FormatConvertedBitmap]::new($bitmap,[Windows.Media.PixelFormats]::Bgra32,$null,0)
    $png.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($rgba))
    $stream = [IO.MemoryStream]::new()
    try {
        $png.Save($stream)
        [pscustomobject]@{ Size = $size; Bytes = $stream.ToArray() }
    } finally { $stream.Dispose() }
}
# ICONDIR and one ICONDIRENTRY per embedded PNG. 256 is represented by zero.
$buffer = [IO.MemoryStream]::new()
$writer = [IO.BinaryWriter]::new($buffer)
try {
    $writer.Write([uint16]0)
    $writer.Write([uint16]1)
    $writer.Write([uint16]$frames.Count)
    $offset = 6 + 16 * $frames.Count
    foreach ($frame in $frames) {
        $writer.Write([byte]($frame.Size % 256))
        $writer.Write([byte]($frame.Size % 256))
        $writer.Write([uint16]0)
        $writer.Write([uint16]1)
        $writer.Write([uint16]32)
        $writer.Write([int]$frame.Bytes.Length)
        $writer.Write([int]$offset)
        $offset += $frame.Bytes.Length
    }
    foreach ($frame in $frames) { $writer.Write([byte[]]$frame.Bytes) }
    $writer.Flush()
    $buffer.Position = 0
    $icons = [Windows.Media.Imaging.IconBitmapDecoder]::new($buffer,0,[Windows.Media.Imaging.BitmapCacheOption]::OnLoad)
    if (($icons.Frames.PixelWidth -join ',') -ne ($sizes -join ',')) { throw 'Missing icon size.' }
    [IO.File]::WriteAllBytes((Join-Path $folder 'Inventory.ico'),$buffer.ToArray())
    Write-Output "Inventory.ico: $sizes"
} finally { $writer.Dispose(); $buffer.Dispose() }
