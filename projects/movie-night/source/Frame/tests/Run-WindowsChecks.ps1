[CmdletBinding()]
param(
    [string]$Dotnet = 'dotnet',
    [string]$Ffmpeg = 'ffmpeg',
    [string]$Cache = (Join-Path $PSScriptRoot '../.build-cache'),
    [string]$OutputDirectory = (Join-Path ([IO.Path]::GetTempPath()) 'Frame-checks'),
    [string]$TestRelay,
    [string]$SintelWithMac,
    [switch]$SkipPanel
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$scratch = Join-Path ([IO.Path]::GetFullPath($OutputDirectory)) ([guid]::NewGuid().ToString('N'))
$artifacts = Join-Path $scratch 'artifacts'
[IO.Directory]::CreateDirectory($scratch) | Out-Null
Write-Output "Isolated Windows checks in $scratch"

# Generate untagged, silent and multi-track fixtures. No real browser profile, account or media is used.
& $Ffmpeg -nostdin -v error -f lavfi -i 'testsrc2=size=384x216:rate=24' -f lavfi -i 'anullsrc=sample_rate=48000:channel_layout=stereo' -t 45 -c:v libx264 -preset ultrafast -g 180 -crf 31 -c:a aac -b:a 64k (Join-Path $scratch 'test.mp4')
if ($LASTEXITCODE -ne 0) { throw 'Could not generate the playback fixture.' }
& $Ffmpeg -nostdin -v error -f lavfi -i 'smptebars=size=384x216:rate=24' -t 45 -c:v libx264 -preset ultrafast -crf 31 (Join-Path $scratch 'different.mp4')
if ($LASTEXITCODE -ne 0) { throw 'Could not generate the second fixture.' }
& $Ffmpeg -nostdin -v error -i (Join-Path $scratch 'test.mp4') -map 0:v -map 0:a -map 0:a -metadata:s:a:0 language=eng -metadata:s:a:1 language=spa -c copy (Join-Path $scratch 'import.mkv')
if ($LASTEXITCODE -ne 0) { throw 'Could not generate the MKV fixture.' }
Copy-Item -LiteralPath (Join-Path $scratch 'test.mp4') -Destination (Join-Path $scratch 'other name.mp4')

Push-Location $root
try {
    & $Dotnet build tests/Frame.WindowsChecks/Frame.WindowsChecks.csproj -c Release --artifacts-path $artifacts --nologo
    if ($LASTEXITCODE -ne 0) { throw 'Windows checks did not build.' }
    $binary = Join-Path $artifacts 'bin/Frame.WindowsChecks/release_win-x64'
    & ./scripts/Get-Native.ps1 -Cache $Cache -Destination (Join-Path $binary 'native')
    & $Dotnet (Join-Path $binary 'Frame.WindowsChecks.dll') --startup-assets
    if ($LASTEXITCODE -ne 0) { throw 'Production startup resources failed validation.' }
    $options = @($scratch)
    if ($TestRelay) { $options += @('--relay', $TestRelay) }
    if ($SintelWithMac) { $options += @('--sintel-with-mac', (Resolve-Path -LiteralPath $SintelWithMac).Path) }
    if ($SkipPanel) { $options += '--skip-panel' }
    & $Dotnet (Join-Path $binary 'Frame.WindowsChecks.dll') @options
    if ($LASTEXITCODE -ne 0) { throw 'Windows checks failed.' }
} finally { Pop-Location }
