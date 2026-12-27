param([switch]$Test, [switch]$LocalArt)
$ErrorActionPreference = 'Stop'
$msbuild = Get-Command MSBuild.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source
if (!$msbuild) {
    $vswhere = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft Visual Studio\Installer\vswhere.exe'
    $msbuild = & $vswhere -latest -products '*' -requires Microsoft.Component.MSBuild -find 'MSBuild\**\Bin\MSBuild.exe' | Select-Object -First 1
}
if (!$msbuild) { throw 'MSBuild and .NET Framework 4.8 targeting pack are required.' }
$project = Join-Path $PSScriptRoot 'EmberAtlas.csproj'
function Invoke-AtlasBuild([string]$Configuration) {
    # WPF pass 2 may encounter a short sharing violation just after compiling
    # its temporary assembly. Never terminate applications or retry code errors.
    for ($attempt=1; $attempt -le 3; $attempt++) {
        $output = & $msbuild $project /nologo /verbosity:minimal "/p:Configuration=$Configuration" /nr:false
        $code = $LASTEXITCODE
        if ($code -eq 0) { $output; return }
        if ($attempt -eq 3 -or !($output -match 'MC2000:.*0x80070020')) {
            $output
            exit $code
        }
        Write-Output "WPF temporary assembly in use, retrying $Configuration."
        Start-Sleep -Milliseconds (700 * $attempt)
    }
}
function Copy-AtlasBanner {
    # Optional local Steam library image only. No download or screenshot data.
    $art = Join-Path $PSScriptRoot 'bin\Release\Art'
    $target = Join-Path $art 'library_hero.jpg'
    if (Test-Path -LiteralPath $target) { return }
    foreach ($part in @('bin','bin\Release','bin\Release\Art')) {
        $dir = Join-Path $PSScriptRoot $part
        if ((Test-Path -LiteralPath $dir) -and ((Get-Item -LiteralPath $dir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Linked artwork folder.'
        }
    }
    $locations = @(
        (Get-ItemProperty -LiteralPath 'HKCU:\Software\Valve\Steam' -Name SteamPath -ErrorAction SilentlyContinue).SteamPath
        (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\WOW6432Node\Valve\Steam' -Name InstallPath -ErrorAction SilentlyContinue).InstallPath
    )
    foreach ($location in $locations) {
        if ($location -notmatch '^[A-Za-z]:[\\/]') { continue }
        $file = Join-Path $location 'appcache\librarycache\374320\library_hero.jpg'
        if (!(Test-Path -LiteralPath $file -PathType Leaf)) { continue }
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash -ne '695A2F66F740578A784085C6C653D5A6BA60F43FD18D060075C507C5B6B02275') { continue }
        $null = [IO.Directory]::CreateDirectory($art)
        [IO.File]::Copy($file,$target,$false)
        Write-Output 'Installed the local Steam library banner.'
        return
    }
}
Invoke-AtlasBuild Release
if ($LocalArt) { Copy-AtlasBanner }
if ($Test) {
    Invoke-AtlasBuild Tests
    & (Join-Path $PSScriptRoot 'bin\Tests\AtlasTests.exe')
    exit $LASTEXITCODE
}
