# Offline local build step. Never invoke code from the downloaded archive.
param([Parameter(Mandatory=$true)][string]$Archive, [string]$Gestures)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$ffmpeg = (Get-Command ffmpeg.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$revision = 'ce7ff7977be05a2ad3baee3310d4ccae9fd7de2c'
$source = Get-Item -LiteralPath $Archive -ErrorAction Stop
if ($source.Extension -ne '.zip' -or $source.Length -gt 410000000) { throw 'Select the official repository ZIP at the pinned revision.' }
$rows = @(Get-Content -LiteralPath (Join-Path $PSScriptRoot 'Assets\tome.v1.tsv') -Encoding UTF8)
if ($rows.Count -ne 1068) { throw 'Incomplete index.' }
$work = Join-Path $PSScriptRoot ('out\icons-' + [guid]::NewGuid().ToString('N'))
$target = Join-Path $PSScriptRoot 'bin\Release\Art'
foreach ($p in @('out','bin','bin\Release','bin\Release\Art')) {
    $dir = Join-Path $PSScriptRoot $p
    if ((Test-Path -LiteralPath $dir) -and ((Get-Item -LiteralPath $dir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Refusing linked output directory.'
    }
}
$null = [IO.Directory]::CreateDirectory($work)
$files = @()
$sha = [Security.Cryptography.SHA1]::Create()
$zip = [IO.Compression.ZipFile]::OpenRead($source.FullName)
try {
    foreach ($row in $rows) {
        $id,$type,$index,$bytes,$hash = $row.Split([char]9)
        if ($id -cnotmatch '^[0-9a-f]{8}$' -or $type -cnotmatch '^(items|magics|rings|armors|weapons)$' -or
            $index -notmatch '^[0-9]{1,3}$' -or $hash -notmatch '^[a-f0-9]{40}$' -or [int]$bytes -gt 512000) { throw 'Bad manifest.' }
        $path = "DarkSouls-Tome-$revision/public/icons/ds3/$type/$index.webp"
        $entry = $zip.GetEntry($path)
        if ($null -eq $entry -or $entry.Length -ne [int]$bytes) { throw "Unexpected size for $path" }
        $buf = [byte[]]::new([int]$bytes)
        $inputStream = $entry.Open()
        try {
            $i = 0
            while ($i -lt $buf.Length) {
                $n = $inputStream.Read($buf,$i,$buf.Length-$i)
                if (!$n) { throw 'Truncated image.' }
                $i += $n
            }
            if ($inputStream.ReadByte() -ne -1) { throw 'Oversize image.' }
        } finally { $inputStream.Dispose() }
        $prefix = [Text.Encoding]::ASCII.GetBytes('blob ' + $bytes + [char]0)
        $null = $sha.TransformBlock($prefix,0,$prefix.Length,$null,0)
        $null = $sha.TransformFinalBlock($buf,0,$buf.Length)
        if ([BitConverter]::ToString($sha.Hash).Replace('-','').ToLowerInvariant() -ne $hash -or
            [Text.Encoding]::ASCII.GetString($buf,8,4) -ne 'WEBP') { throw "Wrong asset for $path" }
        $sha.Initialize()
        [IO.File]::WriteAllBytes((Join-Path $work ('{0:0000}.webp' -f $files.Length)), $buf)
        $files += $id
    }
} finally { $zip.Dispose(); $sha.Dispose() }
if ($Gestures) {
    $motion = @(Get-Content -LiteralPath (Join-Path $PSScriptRoot 'Assets\gestures.v1.tsv') -Encoding UTF8)
    if ($motion.Count -ne 33) { throw 'Incomplete gesture index.' }
    foreach ($row in $motion) {
        $id,$name,$expected = $row.Split([char]9)
        if ($id -cnotmatch '^600000[0-9a-f]{2}$' -or $name -cnotmatch '^[a-z-]+$') { throw 'Invalid gesture.' }
        $file = Get-Item -LiteralPath (Join-Path $Gestures ($name+'.webp')) -ErrorAction Stop
        if ($file.Length -gt 280000 -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            (Get-FileHash -Algorithm SHA256 -LiteralPath $file.FullName).Hash -ne $expected) { throw "Unverified gesture $name" }
        [IO.File]::Copy($file.FullName,(Join-Path $work ('{0:0000}.webp' -f $files.Length)),$false)
        $files += $id
    }
}
Write-Output "Checked $($files.Count) WebP blobs."
& $ffmpeg -nostdin -hide_banner -loglevel error -xerror -n -f image2 -c:v webp -start_number 0 -i (Join-Path $work '%04d.webp') -vf 'scale=256:256:flags=lanczos,format=rgba' -start_number 0 (Join-Path $work '%04d.png')
if ($LASTEXITCODE -ne 0) { throw 'Image decode failed.' }
$null = [IO.Directory]::CreateDirectory($target)
for ($i=0; $i -lt $files.Count; $i++) {
    $image = Join-Path $work ('{0:0000}.png' -f $i)
    $dest = Join-Path $target ($files[$i]+'.png')
    if (Test-Path -LiteralPath $dest) {
        if ((Get-Item -LiteralPath $dest -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked image.' }
        if ((Get-FileHash -LiteralPath $image).Hash -ne (Get-FileHash -LiteralPath $dest).Hash) { throw "Refusing to overwrite $dest" }
    } else { [IO.File]::Copy($image, $dest, $false) }
}
Write-Output "Imported $($files.Count) icons. Local art and intermediates stay outside version control."
