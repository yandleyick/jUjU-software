[CmdletBinding()]
param(
    [string]$Destination = (Join-Path $PSScriptRoot '../src/Frame.App/native'),
    [string]$Cache = (Join-Path $PSScriptRoot '../.build-cache')
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Dependencies.ps1')
$manifest = Read-FrameManifest
$Destination = [IO.Path]::GetFullPath($Destination)
$Cache = [IO.Path]::GetFullPath($Cache)
$decoderDir = Join-Path $Cache 'decoder'
$qbitDir = Join-Path $Destination 'qbittorrent'
$mpvDir = Join-Path $Destination 'mpv'
[IO.Directory]::CreateDirectory($decoderDir) | Out-Null
[IO.Directory]::CreateDirectory($qbitDir) | Out-Null
[IO.Directory]::CreateDirectory($mpvDir) | Out-Null
$qbitExe = Join-Path $qbitDir 'qbittorrent.exe'
$qtConf = Join-Path $qbitDir 'qt.conf'
$libmpv = Join-Path $mpvDir 'libmpv-2.dll'
if ((Test-FrameHash $qbitExe $manifest.Qbit.outputHash) -and
    (Test-FrameHash $qtConf $manifest.Qbit.configHash) -and
    (Test-FrameHash $libmpv $manifest.Mpv.outputHash)) { return }
$decoder = Get-FrameDownload $manifest.Decoder $Cache
$qbit = Get-FrameDownload $manifest.Qbit $Cache
$mpv = Get-FrameDownload $manifest.Mpv $Cache
& "$env:SystemRoot/System32/tar.exe" -xf $decoder -C $decoderDir 7z.exe 7z.dll
if ($LASTEXITCODE -ne 0) { throw 'Windows tar could not extract 7-Zip.' }
$sevenZip = Join-Path $decoderDir '7z.exe'
Confirm-FrameHash $sevenZip $manifest.Decoder.outputHash
Confirm-FrameHash (Join-Path $decoderDir '7z.dll') $manifest.Decoder.libraryHash
& $sevenZip x -y -bso0 "-o$qbitDir" $qbit qbittorrent.exe qt.conf
if ($LASTEXITCODE -ne 0) { throw 'Could not extract qBittorrent.' }
& $sevenZip x -y -bso0 "-o$mpvDir" $mpv libmpv-2.dll
if ($LASTEXITCODE -ne 0) { throw 'Could not extract libmpv.' }
Confirm-FrameHash $qbitExe $manifest.Qbit.outputHash
Confirm-FrameHash $qtConf $manifest.Qbit.configHash
Confirm-FrameHash $libmpv $manifest.Mpv.outputHash
