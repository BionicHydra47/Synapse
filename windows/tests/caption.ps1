param([Parameter(Mandatory)][string]$Image)
# A PrintWindow capture of the 1280x800 B03 first screen, with the menu closed.
Add-Type -AssemblyName System.Drawing
$bitmap = [Drawing.Bitmap]::FromFile($Image)
try {
    $bar = $bitmap.GetPixel(450, 19)
    $paper = $bitmap.GetPixel(450, 72)
    "caption=#{0:x6} page=#{1:x6}" -f ($bar.ToArgb() -band 0xffffff), ($paper.ToArgb() -band 0xffffff)
    if ($bar.ToArgb() -ne $paper.ToArgb()) { throw '标题栏与首屏底色不同' }
} finally { $bitmap.Dispose() }
