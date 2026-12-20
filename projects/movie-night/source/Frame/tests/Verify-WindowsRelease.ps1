[CmdletBinding()]
param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot '../dist'),
    [switch]$TestInstaller,
    [string]$Scratch = (Join-Path ([IO.Path]::GetTempPath()) 'Frame-release-checks')
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$out = (Resolve-Path -LiteralPath $OutputDirectory).Path
$app = Join-Path $out 'Frame-win-x64'
$project = [xml](Get-Content -LiteralPath (Join-Path $root 'src/Frame.App/Frame.App.csproj') -Raw)
$version = [string]($project.Project.PropertyGroup | Where-Object Version | Select-Object -First 1).Version
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid Frame version.' }
$source = "Frame-source-$version.zip"
$portable = "Frame-win-x64-$version.zip"
$setup = "Frame-Setup-$version.exe"
$expected = @($source, $portable)
if ($TestInstaller) { $expected += $setup }
$hashes = @{}
foreach ($line in (Get-Content -LiteralPath (Join-Path $out 'Frame-SHA256.txt'))) {
    if ($line -notmatch '^([A-Fa-f0-9]{64})  ([A-Za-z0-9_.-]+)$') { throw 'Invalid digest record.' }
    $name = $Matches[2]
    $digest = $Matches[1]
    if ($hashes.ContainsKey($name) -or $name -notin @($source, $portable, $setup) -or
        (Get-FileHash -LiteralPath (Join-Path $out $name)).Hash -ne $digest) { throw "Release digest mismatch for $name" }
    $hashes[$name] = $digest
    Write-Output "Verified $name $digest"
}
foreach ($name in $expected) { if (-not $hashes.ContainsKey($name)) { throw "Missing digest for $name" } }

$shared = Join-Path $root 'Shared'
if (-not (Test-Path -LiteralPath (Join-Path $shared 'Watch/WatchHub.cs'))) { $shared = Join-Path (Split-Path -Parent $root) 'Shared' }
$published = @{}
foreach ($f in (Get-ChildItem -LiteralPath $app -Recurse -Force -File)) {
    $relative = $f.FullName.Substring($app.Length+1).Replace('\','/')
    $published[$relative] = (Get-FileHash -LiteralPath $f.FullName).Hash
}
foreach ($name in @('Frame.exe','Frame.dll','native/mpv/libmpv-2.dll','native/qbittorrent/qbittorrent.exe','docs/YouTube.md')) {
    if (-not $published.ContainsKey($name)) { throw "Missing published file $name" }
}
$published["source/$source"] = $hashes[$source]
Add-Type -AssemblyName System.IO.Compression.FileSystem
foreach ($name in @($source, $portable)) {
    $isSource = $name -eq $source
    $prefix = if ($isSource) { 'Frame-source/' } else { 'Frame-win-x64/' }
    $entries = @{}
    $zip = [IO.Compression.ZipFile]::OpenRead((Join-Path $out $name))
    try {
        foreach ($entry in $zip.Entries) {
            if (-not $entry.FullName.StartsWith($prefix)) { throw "Bad prefix in $name" }
            $rel = $entry.FullName.Substring($prefix.Length)
            if ($entries.ContainsKey($rel) -or $rel -match '(^/|\\|:|(^|/)\.\.(/|$)|(^|/)(User Data|browser|\.git|\.vs)/|\.(db|sqlite|key|log|torrent|mkv|mp4)$)') {
                throw "Unexpected archive entry $rel"
            }
            if ($isSource) {
                if ($rel -match '(^|/)(obj|bin)/|\.(exe|dll|pdb|nupkg)$') { throw "Generated source entry $rel" }
                $file = if ($rel.StartsWith('Shared/')) { Join-Path $shared $rel.Substring(7) } else { Join-Path $root $rel }
                $expectedDigest = (Get-FileHash -LiteralPath $file).Hash
            } else { $expectedDigest = $published[$rel] }
            $stream = $entry.Open()
            try { $actual = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($stream)) }
            finally { $stream.Dispose() }
            if ($actual -ne $expectedDigest) { throw "Byte mismatch in $name for $rel" }
            $entries[$rel] = $actual
        }
        if ($isSource) {
            foreach ($rel in @('Shared/Watch/WatchHub.cs','Shared/Web/together.html','Shared/Web/together.css','Shared/Web/together.js','Shared/YouTubeTools/README.md','src/Frame.App/WatchTogether.cs','scripts/Build.ps1')) {
                if (-not $entries.ContainsKey($rel)) { throw "Missing source archive file $rel" }
            }
        } elseif ($entries.Count -ne $published.Count) { throw 'The portable ZIP is incomplete.' }
        Write-Output "Verified $($entries.Count) file contents in $name"
    } finally { $zip.Dispose() }
}
if (-not $TestInstaller) { return }
# Use the installer's existing extraction mode. No Start menu entry, uninstall registration or app launch.
$dest = Join-Path ([IO.Path]::GetFullPath($Scratch)) ('extract-' + [guid]::NewGuid().ToString('N'))
[IO.Directory]::CreateDirectory($dest) | Out-Null
$log = "$dest.log"
$parameters = @('/VERYSILENT','/NORESTART','/NOICONS','/SUPPRESSMSGBOXES','/PORTABLE=1',('/DIR="'+$dest+'"'),('/LOG="'+$log+'"'))
$proc = Start-Process -FilePath (Join-Path $out $setup) -WorkingDirectory $dest -ArgumentList $parameters -PassThru -Wait -WindowStyle Hidden
if ($proc.ExitCode -ne 0) { throw "Setup exited with code $($proc.ExitCode). See $log" }
$files = Get-ChildItem -LiteralPath $dest -File -Recurse -Force
if ($files.Count -ne $published.Count) { throw "Unexpected installer payload. See $log" }
foreach ($f in $files) {
    $rel = $f.FullName.Substring($dest.Length+1).Replace('\','/')
    if ((Get-FileHash -LiteralPath $f.FullName).Hash -ne $published[$rel]) { throw "Installation mismatch for $rel" }
}
Write-Output "Installer returned 0. All $($files.Count) extracted files match the portable ZIP."
Write-Output "Extraction log $log"
