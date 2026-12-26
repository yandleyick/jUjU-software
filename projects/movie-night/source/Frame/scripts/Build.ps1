[CmdletBinding()]
param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot '../dist'),
    [string]$Dotnet = 'dotnet',
    [string]$Iscc,
    [string]$Cache = (Join-Path $PSScriptRoot '../.build-cache'),
    [switch]$PublishOnly,
    [ValidatePattern('^[A-Fa-f0-9]{40}$')][string]$SigningThumbprint,
    [string]$SignTool,
    [switch]$AllowSelfSigned,
    [switch]$UsePublicSigning,
    [string]$PublisherKit,
    [string]$PublisherProfile
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Dependencies.ps1')
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$out = [IO.Path]::GetFullPath($OutputDirectory)
$Cache = [IO.Path]::GetFullPath($Cache)
$publish = Join-Path $out 'Frame-win-x64'
$stage = Join-Path $Cache ('run-' + [guid]::NewGuid().ToString('N'))
$snapshot = Join-Path $stage 'Frame-source'
$manifest = Read-FrameManifest
$isLocal = $false
$signArguments = @()
$publicContext = $null
if ($UsePublicSigning) {
    if ($AllowSelfSigned -or $SigningThumbprint -or !$PublisherKit -or !$PublisherProfile) {
        throw 'For public signing, supply only the publisher kit and validated profile. Local signing is separate.'
    }
    if ((Test-Path -LiteralPath $out) -and @(Get-ChildItem -LiteralPath $out -Force).Count) {
        throw 'Use a fresh output directory. Previously signed releases must stay intact.'
    }
    $configPath=(Resolve-Path -LiteralPath $PublisherProfile).Path
    if ($configPath.StartsWith(($root+[IO.Path]::DirectorySeparatorChar),[StringComparison]::OrdinalIgnoreCase)) {
        throw 'Store the private publisher configuration outside the project.'
    }
    . (Join-Path $PSScriptRoot 'PublicSigning.ps1')
    $tools=Get-JujuPublisherTools -Kit $PublisherKit -SignTool $SignTool
    $publicContext=New-JujuPublisherContext -Tools $tools -Config $configPath -Work $stage
} elseif ($PublisherKit -or $PublisherProfile) {
    throw 'To request Microsoft signing explicitly, use -UsePublicSigning with the publisher kit and profile.'
} elseif ($SigningThumbprint) {
    if (!$SignTool) { $SignTool = (Get-Command signtool.exe -ErrorAction Stop).Source }
    $SignTool = (Resolve-Path -LiteralPath $SignTool).Path
    $toolIdentity = Get-AuthenticodeSignature -FilePath $SignTool
    if ($toolIdentity.Status -ne 'Valid' -or $toolIdentity.SignerCertificate.Subject -notlike 'CN=Microsoft Corporation,*' -or
        $SignTool -match '["$]') { throw 'Use the Microsoft Windows SDK SignTool.' }
    $signer = Get-Item -LiteralPath ("Cert:\CurrentUser\My\" + $SigningThumbprint)
    if (!$signer.HasPrivateKey -or $signer.NotAfter -lt (Get-Date) -or $signer.NotBefore -gt (Get-Date) -or
        $signer.EnhancedKeyUsageList.ObjectId -notcontains '1.3.6.1.5.5.7.3.3') { throw 'Choose a current code-signing certificate with a private key.' }
    $isLocal = $signer.Issuer -eq $signer.Subject
    if ($isLocal -and !$AllowSelfSigned) { throw 'Self-signed test builds require -AllowSelfSigned.' }
    # Only the signature imprint is sent to the timestamp authority.
    $signArguments = @('sign','/sha1',$SigningThumbprint,'/fd','SHA256','/tr','http://timestamp.digicert.com','/td','SHA256')
} elseif ($SignTool -or $AllowSelfSigned) { throw 'Supply -SigningThumbprint to sign this build.' }
function Confirm-FrameSigner([string]$File) {
    $result = Get-AuthenticodeSignature -FilePath $File
    if ($result.SignerCertificate.Thumbprint -ne $SigningThumbprint -or !$result.TimeStamperCertificate -or
        (!$isLocal -and $result.Status -ne 'Valid') -or $result.Status -in @('HashMismatch','NotSigned')) {
        throw "Missing or incorrect publisher signature or timestamp on $File."
    }
}
$appProject = [xml](Get-Content (Join-Path $root 'src/Frame.App/Frame.App.csproj') -Raw)
$version = [string]($appProject.Project.PropertyGroup | Where-Object Version | Select-Object -First 1).Version
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Frame.App.csproj must specify a three-part release version.' }
$sourceName = "Frame-source-$version.zip"
$setupName = "Frame-Setup-$version.exe"
$portableName = "Frame-win-x64-$version.zip"
$archive = Join-Path $out $sourceName
[IO.Directory]::CreateDirectory($out) | Out-Null
[IO.Directory]::CreateDirectory($snapshot) | Out-Null
$topLevel = @('src','tests','scripts','docs','installer','README.md','THIRD-PARTY-NOTICES.txt','LICENSE','global.json','.gitignore')
foreach ($name in $topLevel) {
    $item = Get-Item -Force -LiteralPath (Join-Path $root $name) -ErrorAction Stop
    $files = if ($item.PSIsContainer) { Get-ChildItem -LiteralPath $item.FullName -File -Recurse -Force } else { $item }
    foreach ($file in $files) {
        $relative = $file.FullName.Substring($root.Length + 1)
        if ($relative -match '(^|[\\/])(bin|obj|\.vs|\.git|TestResults|browser|User Data)([\\/]|$)' -or
            $relative -match '\.(exe|dll|pdb|wpfproj|user|suo|log|db|sqlite|cookies|nupkg|key|pem|torrent|mkv|mp4)$' -or
            $relative -match '_wpftmp\.') { continue }
        $target = Join-Path $snapshot $relative
        [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target)) | Out-Null
        Copy-Item -LiteralPath $file.FullName -Destination $target
    }
}
# A checkout shares these files with the Mac app. A source ZIP is also a standalone build tree.
$shared = Join-Path $root 'Shared'
if (-not (Test-Path -LiteralPath (Join-Path $shared 'Watch/WatchHub.cs'))) {
    $shared = Join-Path (Split-Path -Parent $root) 'Shared'
}
$sharedFiles = @('Web/together.html', 'Web/together.css', 'Web/together.js', 'YouTubeTools/README.md')
$sharedFiles += Get-ChildItem -LiteralPath (Join-Path $shared 'Watch') -File -Filter '*.cs' | ForEach-Object { 'Watch/' + $_.Name }
foreach ($name in $sharedFiles) {
    $target = Join-Path $snapshot "Shared/$name"
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target)) | Out-Null
    Copy-Item -LiteralPath (Join-Path $shared $name) -Destination $target
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
function Add-FrameArchiveFile($Zip, [string]$Source, [string]$Name) {
    $entry = $Zip.CreateEntry($Name, 'Optimal')
    $entry.LastWriteTime = [DateTimeOffset]::new(2026,12,26,0,0,0,[TimeSpan]::Zero)
    $inputFile = [IO.File]::OpenRead($Source)
    try {
        $outputFile = $entry.Open()
        try { $inputFile.CopyTo($outputFile) } finally { $outputFile.Dispose() }
    } finally { $inputFile.Dispose() }
}
$zipPath = Join-Path $stage $sourceName
$zip = [IO.Compression.ZipFile]::Open($zipPath, 'Create')
try {
    foreach ($f in (Get-ChildItem $snapshot -File -Recurse -Force | Sort-Object FullName)) {
        $rel = $f.FullName.Substring($snapshot.Length + 1).Replace('\','/')
        Add-FrameArchiveFile $zip $f.FullName "Frame-source/$rel"
    }
} finally { $zip.Dispose() }
# Compile from the exact snapshot in the source archive. This also isolates WPF's intermediate files.
$stagedPublish = Join-Path $stage 'publish'
Push-Location $snapshot
try {
    & $Dotnet publish src/Frame.App/Frame.App.csproj -c Release -r win-x64 --self-contained true -o $stagedPublish -p:DebugType=None -p:DebugSymbols=false -p:ContinuousIntegrationBuild=true --nologo
    if ($LASTEXITCODE -ne 0) { throw 'dotnet publish failed.' }
} finally { Pop-Location }
if ($publicContext) {
    foreach ($ourFile in @('Frame.exe','Frame.dll','Frame.Core.dll')) {
        Invoke-JujuPublicSignature $publicContext (Join-Path $stagedPublish $ourFile)
    }
} elseif ($SigningThumbprint) {
    foreach ($ourFile in @('Frame.exe','Frame.dll','Frame.Core.dll')) {
        $target = Join-Path $stagedPublish $ourFile
        & $SignTool @signArguments $target
        if ($LASTEXITCODE -ne 0) { throw "Signing failed for $ourFile." }
        Confirm-FrameSigner $target
    }
}
foreach ($name in @('docs','README.md','THIRD-PARTY-NOTICES.txt','LICENSE')) {
    Copy-Item -LiteralPath (Join-Path $snapshot $name) -Destination $stagedPublish -Recurse -Force
}
$guide = [IO.File]::ReadAllText((Join-Path $snapshot 'Shared/YouTubeTools/README.md'))
[IO.File]::WriteAllText((Join-Path $stagedPublish 'docs/YouTube.md'), $guide.Replace('../Watch/YouTubeTools.cs', 'YouTubeTools.cs.txt'))
Copy-Item -LiteralPath (Join-Path $snapshot 'Shared/Watch/YouTubeTools.cs') -Destination (Join-Path $stagedPublish 'docs/YouTubeTools.cs.txt')
[IO.Directory]::CreateDirectory((Join-Path $stagedPublish 'scripts')) | Out-Null
Copy-Item -LiteralPath (Join-Path $snapshot 'scripts/dependencies.json') -Destination (Join-Path $stagedPublish 'scripts/dependencies.json')
& (Join-Path $PSScriptRoot 'Get-Native.ps1') -Destination (Join-Path $stagedPublish 'native') -Cache $Cache
# Publish into an empty directory on the first run; preserve any existing build until verification succeeds.
foreach ($name in @('Frame.exe','Frame.dll','coreclr.dll','PresentationFramework.dll','e_sqlite3.dll','WebView2Loader.dll','native/qbittorrent/qbittorrent.exe','native/mpv/libmpv-2.dll','native/mpv/PROVENANCE.txt','native/qbittorrent/COPYING','docs/YouTube.md')) {
    if (-not (Test-Path -LiteralPath (Join-Path $stagedPublish $name))) { throw "Required release file is missing: $name" }
}
# The portable archive carries the same app and exact matching source as the installer.
$portablePath = Join-Path $stage $portableName
$zip = [IO.Compression.ZipFile]::Open($portablePath, 'Create')
try {
    foreach ($f in (Get-ChildItem -LiteralPath $stagedPublish -File -Recurse -Force | Sort-Object FullName)) {
        $rel = $f.FullName.Substring($stagedPublish.Length + 1).Replace('\','/')
        Add-FrameArchiveFile $zip $f.FullName "Frame-win-x64/$rel"
    }
    Add-FrameArchiveFile $zip $zipPath "Frame-win-x64/source/$sourceName"
} finally { $zip.Dispose() }
if (-not $PublishOnly) {
    if (-not $Iscc) {
        $compilerCommand = Get-Command ISCC.exe -ErrorAction SilentlyContinue
        if ($compilerCommand) { $Iscc = $compilerCommand.Source }
        else { throw 'Pass -Iscc with the path to Inno Setup 6.7.4 ISCC.exe, or use -PublishOnly.' }
    }
    $webview = Get-FrameDownload $manifest.Webview $Cache
    $signature = Get-AuthenticodeSignature -FilePath $webview
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'CN=Microsoft Corporation(,|$)') {
        throw 'The Microsoft signature on the WebView2 bootstrapper did not validate.'
    }
    $defines = foreach ($key in @('Decoder','Qbit','Mpv','Webview')) {
        $part = $manifest.$key
        foreach ($prop in $part.psobject.Properties) {
            $field = switch ($prop.Name) { 'url' {'Url'} 'file' {'File'} 'sha256' {'Hash'} 'outputHash' {'OutputHash'} 'libraryHash' {'LibraryHash'} 'configHash' {'ConfigHash'} default { $null } }
            if ($field) { '#define ' + $key + $field + ' "' + $prop.Value + '"' }
        }
    }
    $include = Join-Path $stage 'manifest.iss'
    [IO.File]::WriteAllLines($include, [string[]]$defines)
    $signOptions = @()
    if ($publicContext) {
        $signOptions = @('/DFrameSigning=1',('/SFrameRelease=' + $publicContext.InnoCommand))
    } elseif ($SigningThumbprint) {
        $command = '$q' + $SignTool + '$q ' + ($signArguments -join ' ') + ' $f'
        $signOptions = @('/DFrameSigning=1',('/SFrameRelease=' + $command))
    }
    $compilerArgs = @('/Qp') + $signOptions + @("/DFrameVersion=$version","/DManifestInclude=$include","/DOutputDirectory=$stage","/DPublishDirectory=$stagedPublish","/DSourceZip=$zipPath","/DBootstrapPath=$webview",(Join-Path $snapshot 'installer/Frame.iss'))
    if ($publicContext) {
        Invoke-JujuSdkTool $publicContext $Iscc $compilerArgs
        Confirm-JujuPublicSignature $publicContext (Join-Path $stage $setupName)
    } else {
        & $Iscc @compilerArgs
        if ($LASTEXITCODE -ne 0) { throw 'Inno Setup compilation failed.' }
    }
    if ($SigningThumbprint) { Confirm-FrameSigner (Join-Path $stage $setupName) }
    Copy-Item -LiteralPath (Join-Path $stage $setupName) -Destination $out -Force
}
if (Test-Path -LiteralPath $publish) {
    $previous = Join-Path $stage 'previous-publish'
    $resolvedPublish = (Resolve-Path -LiteralPath $publish).Path
    if ($resolvedPublish -ne (Join-Path $out 'Frame-win-x64')) { throw 'Unexpected previous release directory.' }
    Move-Item -LiteralPath $resolvedPublish -Destination $previous -ErrorAction Stop
}
if ((Resolve-Path -LiteralPath $stagedPublish).Path -ne (Join-Path $stage 'publish') -or
    [IO.Path]::GetFullPath($publish) -ne (Join-Path $out 'Frame-win-x64')) { throw 'Unexpected release path.' }
Move-Item -LiteralPath $stagedPublish -Destination $publish
Copy-Item -LiteralPath $zipPath -Destination $archive -Force
Copy-Item -LiteralPath $portablePath -Destination (Join-Path $out $portableName) -Force
$releaseFiles = @($archive,(Join-Path $out $portableName))
if (-not $PublishOnly) { $releaseFiles += (Join-Path $out $setupName) }
$lines = foreach ($path in $releaseFiles) {
    (Get-FileHash $path -Algorithm SHA256).Hash.ToLowerInvariant() + '  ' + [IO.Path]::GetFileName($path)
}
[IO.File]::WriteAllLines((Join-Path $out 'Frame-SHA256.txt'), [string[]]$lines)
