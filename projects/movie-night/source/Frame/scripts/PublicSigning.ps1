# PowerShell 7 on Windows x64. No login, submission or signing on import.
function Get-JujuPublisherTools {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$Kit,[string]$SignTool)
    $ErrorActionPreference = 'Stop'
    if (!$IsWindows -or ![Environment]::Is64BitProcess) { throw 'Use 64-bit PowerShell 7 on Windows.' }
    $kitPath = (Resolve-Path -LiteralPath $Kit).Path
    if (!$SignTool) {
        $windowsBins = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Windows Kits\10\bin'
        $SignTool = Get-ChildItem -LiteralPath $windowsBins -Directory |
            Where-Object { $_.Name -match '^10\.0\.\d+\.\d+$' -and (Test-Path -LiteralPath "$($_.FullName)\x64\signtool.exe") } |
            Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1 |
            ForEach-Object { Join-Path $_.FullName 'x64\signtool.exe' }
    }
    if (!$SignTool) { throw 'Install the x64 Windows SDK signing tools first.' }
    $signer = (Get-Item -LiteralPath $SignTool)
    if ($signer.Name -ine 'signtool.exe' -or $signer.Directory.Name -ine 'x64' -or
        $signer.VersionInfo.OriginalFilename -ine 'signtool.exe' -or
        [version]$signer.VersionInfo.ProductVersion -lt [version]'10.0.22621.0') {
        throw 'Use the Microsoft x64 SDK SignTool from Windows 11 SDK 22621 or newer.'
    }
    $dlib = Join-Path $kitPath 'Client\bin\x64\Azure.CodeSigning.Dlib.dll'
    $runtime = Join-Path $kitPath 'Runtime'
    foreach ($candidate in @($signer.FullName,$dlib,"$runtime\dotnet.exe","$runtime\host\fxr\10.0.16\hostfxr.dll","$runtime\shared\Microsoft.NETCore.App\10.0.16\coreclr.dll")) {
        if ($candidate -match '["$\r\n]') { throw 'Unsafe path for Inno command substitution.' }
        $auth = Get-AuthenticodeSignature -LiteralPath $candidate
        if ($auth.Status -ne 'Valid' -or $auth.SignerCertificate.Subject -notmatch '(^|, )O=Microsoft Corporation(,|$)') {
            throw 'Expected a trusted Microsoft signature on each signing component.'
        }
    }
    # Compare ALL client dependencies against the exact Microsoft-signed package.
    $source = Join-Path $kitPath 'Microsoft.ArtifactSigning.Client.1.0.151.nupkg'
    if ((Get-FileHash -LiteralPath $source).Hash -ne '35375A4BC4E1102DA729FC3D8D9925F774C3BAAE6B8B7FF6398D948CA9AB0D8A') {
        throw 'Signing client package digest changed.'
    }
    $bundle = [IO.Compression.ZipFile]::OpenRead($source)
    try {
        $files = @($bundle.Entries | Where-Object { $_.FullName -like 'bin/x64/*' -and $_.Name })
        if ($files.Count -ne 41 -or @(Get-ChildItem -LiteralPath (Split-Path $dlib) -Force).Count -ne $files.Count) {
            throw 'Unexpected signing client layout.'
        }
        foreach ($entry in $files) {
            $stream=$entry.Open()
            try { $hash=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($stream)) }
            finally { $stream.Dispose() }
            if ((Get-FileHash -LiteralPath (Join-Path $kitPath ('Client/'+$entry.FullName))).Hash -ne $hash) {
                throw 'Signing client content mismatch.'
            }
        }
    } finally { $bundle.Dispose() }
    [pscustomobject]@{ SignTool=$signer.FullName; Dlib=$dlib; Runtime=$runtime }
}

function New-JujuPublisherContext {
    [CmdletBinding()]
    param([Parameter(Mandatory)]$Tools,[Parameter(Mandatory)][string]$Config,
          [Parameter(Mandatory)][string]$Work)
    $ErrorActionPreference='Stop'
    $c = Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json -AsHashtable
    $allowed = @('Region','Account','Profile','ExpectedPublisher','ProfileEku','ProfileType','Credential')
    if ($c -isnot [Collections.IDictionary] -or @($c.Keys | Where-Object { $_ -cnotin $allowed }).Count) {
        throw 'Only the documented profile fields are accepted. Never include credentials.'
    }
    foreach($item in @('Region','Account','Profile','ExpectedPublisher','ProfileType')) {
        if ($c[$item] -isnot [string] -or [string]::IsNullOrWhiteSpace($c[$item])) {throw "Missing $item in signing profile."}
    }
    if ($c.ProfileType -cne 'PublicTrust') { throw 'Only a production Public Trust profile is allowed.' }
    $regions = @{ EastUS='eus';CentralUS='cus';NorthCentralUS='ncus';SouthCentralUS='scus';WestCentralUS='wcus';WestUS='wus';WestUS2='wus2';WestUS3='wus3' }
    if (!$regions.ContainsKey($c.Region)) { throw 'The signing region must be a supported US region.' }
    if ($c.Account -notmatch '^(?!one)(?!.*--)[a-z][a-z0-9-]{1,22}[a-z0-9]$' -or
        $c.Profile -notmatch '^(?!.*--)[A-Za-z][A-Za-z0-9-]{3,98}[A-Za-z0-9]$') { throw 'Check the Azure account and profile names.' }
    if ($c.ExpectedPublisher -match '[<>\x00-\x1f]' -or $c.ExpectedPublisher.Length -gt 128) {throw 'Use the actual validated publisher CN from Microsoft.'}
    if ($c.ProfileEku -and ($c.ProfileEku -isnot [string] -or $c.ProfileEku -notmatch '^1\.3\.6\.1\.4\.1\.311\.97\.(\d+\.){3,}\d+$')) {
        throw 'Expected a profile-specific Artifact Signing EKU.'
    }
    if ($c.Contains('Credential') -and ($c.Credential -isnot [string] -or $c.Credential -cnotin @('AzureCli','InteractiveBrowser'))) {
        throw 'Choose AzureCli or InteractiveBrowser for the signing credential.'
    }
    $exclude = if($c.Credential -ceq 'AzureCli') {
        if (!(Get-Command az -CommandType Application -ErrorAction SilentlyContinue)) { throw 'Azure CLI is unavailable.' }
        'InteractiveBrowserCredential'
    } else { 'AzureCliCredential' }
    $folder=[IO.Path]::GetFullPath($Work)
    if ($folder -match '["$\r\n]') {throw 'Invalid signing work path.'}
    [void][IO.Directory]::CreateDirectory($folder)
    $json=Join-Path $folder ('request-'+[guid]::NewGuid().ToString('N')+'.json')
    $metadata=[ordered]@{
        Endpoint="https://$($regions[$c.Region]).codesigning.azure.net"
        CodeSigningAccountName=$c.Account
        CertificateProfileName=$c.Profile
        ExcludeCredentials=@('EnvironmentCredential','ManagedIdentityCredential','WorkloadIdentityCredential',
                             'SharedTokenCacheCredential','VisualStudioCredential','VisualStudioCodeCredential',
                             $exclude,'AzurePowerShellCredential','AzureDeveloperCliCredential')
    }
    [IO.File]::WriteAllText($json,($metadata | ConvertTo-Json),[Text.UTF8Encoding]::new($false))
    $arguments=@('sign','/fd','SHA256','/tr','http://timestamp.acs.microsoft.com','/td','SHA256','/dlib',$Tools.Dlib,'/dmdf',$json)
    $inno=(@($Tools.SignTool)+$arguments | ForEach-Object { '$q' + $_ + '$q' }) -join ' '
    [pscustomobject]@{Tools=$Tools; ExpectedPublisher=$c.ExpectedPublisher; ProfileEku=$c.ProfileEku;
                      Metadata=$json; Arguments=$arguments; InnoCommand=($inno+' $f')}
}

function Invoke-JujuSdkTool {
    param([Parameter(Mandatory)]$Context,[Parameter(Mandatory)][string]$Program,
          [Parameter(Mandatory)][string[]]$Arguments)
    $start=[Diagnostics.ProcessStartInfo]::new($Program)
    $start.UseShellExecute=$false
    $start.CreateNoWindow=$true
    $start.Environment['DOTNET_ROOT']=$Context.Tools.Runtime
    $start.Environment['DOTNET_ROOT_X64']=$Context.Tools.Runtime
    foreach ($arg in $Arguments) { $start.ArgumentList.Add($arg) }
    $proc=[Diagnostics.Process]::Start($start)
    try {
        $proc.WaitForExit()
        if ($proc.ExitCode -ne 0) { throw "Microsoft signing or packaging step returned exit code $($proc.ExitCode)." }
    } finally { $proc.Dispose() }
}

function Confirm-JujuPublicSignature {
    param([Parameter(Mandatory)]$Context,[Parameter(Mandatory)][string]$File)
    $status=Get-AuthenticodeSignature -LiteralPath $File
    if ($status.Status -ne 'Valid' -or !$status.TimeStamperCertificate -or !$status.SignerCertificate -or
        $status.SignatureType -ne 'Authenticode') { throw 'Expected trusted, embedded, timestamped Authenticode.' }
    $cert=$status.SignerCertificate
    $oids=@($cert.EnhancedKeyUsageList | ForEach-Object ObjectId)
    if ($cert.GetNameInfo('SimpleName',$false) -cne $Context.ExpectedPublisher -or
        $oids -notcontains '1.3.6.1.5.5.7.3.3' -or $oids -notcontains '1.3.6.1.4.1.311.97.1.0' -or
        ($Context.ProfileEku -and $oids -notcontains $Context.ProfileEku)) {
        throw 'Unexpected publisher or Artifact Signing profile.'
    }
    & $Context.Tools.SignTool verify /pa /all /tw $File
    if ($LASTEXITCODE -ne 0) {throw 'Windows policy or timestamp verification failed.'}
}

function Invoke-JujuPublicSignature {
    param([Parameter(Mandatory)]$Context,[Parameter(Mandatory)][string]$File)
    $item=Get-Item -LiteralPath $File -ErrorAction Stop
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $item.Extension -notin @('.exe','.dll','.msi','.msix','.msixbundle','.appx','.appxbundle')) {
        throw 'Select an explicit Windows application binary or installer.'
    }
    if ((Get-AuthenticodeSignature -LiteralPath $item.FullName).Status -ne 'NotSigned') {
        throw 'Use a fresh, unsigned build. An existing or invalid signature must be reviewed separately.'
    }
    Invoke-JujuSdkTool $Context $Context.Tools.SignTool ($Context.Arguments + @($item.FullName))
    Confirm-JujuPublicSignature $Context $item.FullName
}
