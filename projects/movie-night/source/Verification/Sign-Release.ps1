# PowerShell 7. The release key is independent of Windows and Apple publishing certificates.
[CmdletBinding()]
param(
    [switch]$Initialize,
    [string[]]$Files,
    [string]$Report,
    [string]$OutputDirectory,
    [string]$Series = "FRAME 0.5.0 and movie night 1.1.0"
)
$ErrorActionPreference = "Stop"
if (!$IsWindows) { throw 'Run only on the Windows release machine.' }
$keyFolder = Join-Path $env:LOCALAPPDATA 'FrameReleaseSigning'
$secretFile = Join-Path $keyFolder 'manifest-v1.dpapi'
$publicFile = Join-Path $PSScriptRoot 'release-key.pem'
$hash = [Security.Cryptography.HashAlgorithmName]::SHA256
$scope = [Security.Cryptography.DataProtectionScope]::CurrentUser
$signer = [Security.Cryptography.ECDsa]::Create([Security.Cryptography.ECCurve+NamedCurves]::nistP256)
try {
    if ($Initialize -and !(Test-Path -LiteralPath $secretFile)) {
        if (Test-Path -LiteralPath $publicFile) { throw 'Published key already exists. Recover its private key first.' }
        [IO.Directory]::CreateDirectory($keyFolder) | Out-Null
        $raw = $signer.ExportPkcs8PrivateKey()
        try { $protected = [Security.Cryptography.ProtectedData]::Protect($raw,$null,$scope) }
        finally { [Array]::Clear($raw,0,$raw.Length) }
        $handle = [IO.File]::Open($secretFile, [IO.FileMode]::CreateNew)
        try { $handle.Write($protected) } finally { $handle.Dispose() }
        [IO.File]::WriteAllText($publicFile, $signer.ExportSubjectPublicKeyInfoPem()+[Environment]::NewLine)
    }
    $raw = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($secretFile),$null,$scope)
    try { $n = 0; $signer.ImportPkcs8PrivateKey($raw,[ref]$n) }
    finally { [Array]::Clear($raw,0,$raw.Length) }
    if ($signer.ExportSubjectPublicKeyInfoPem().Trim() -cne [IO.File]::ReadAllText($publicFile).Trim()) { throw "Release key mismatch." }
    $fp = [Convert]::ToHexStringLower([Security.Cryptography.SHA256]::HashData($signer.ExportSubjectPublicKeyInfo()))
    Write-Output "Release key fingerprint $fp"
    if ($Report) {
        if ($Files -or $Initialize -or $OutputDirectory) { throw 'Sign evidence separately from the release.' }
        $reportFile = Get-Item -LiteralPath $Report
        if ($reportFile.Extension -ine '.txt' -or $reportFile.Length -gt 131072 -or !$reportFile.Length) { throw 'Expected a short text report.' }
        $content = [IO.File]::ReadAllBytes($reportFile.FullName)
        $format = [Security.Cryptography.DSASignatureFormat]::Rfc3279DerSequence
        $proof = $signer.SignData($content,$hash,$format)
        if (!$signer.VerifyData($content,$proof,$hash,$format)) { throw 'Report signature self-check failed.' }
        $file=[IO.File]::Open($reportFile.FullName+'.sig',[IO.FileMode]::CreateNew,[IO.FileAccess]::Write)
        try { $file.Write($proof) } finally { $file.Dispose() }
        return
    }
    if (!$Files) { if($Initialize){return}; throw 'Provide the release files.' }
    if (!$OutputDirectory) { throw 'Provide an output directory.' }
    $seen = @{}
    $individual = @{}
    $der = [Security.Cryptography.DSASignatureFormat]::Rfc3279DerSequence
    $release = [ordered]@{schema=1;title=$Series;published=[DateTime]::UtcNow.ToString('yyyy-MM-dd');files=@(
        foreach ($file in $Files) {
            $info = Get-Item -LiteralPath $file
            if (!$info.Length -or $seen[$info.Name] -or $info.Name -notmatch '^[a-z0-9][a-z0-9 ._()+-]{0,199}$') { throw 'Use unique, nonempty release files with simple names.' }
            $seen[$info.Name] = $true
            $stream = [IO.File]::OpenRead($info.FullName)
            try {
                $digest = [Security.Cryptography.SHA256]::HashData($stream)
                $proof = $signer.SignHash($digest,$der)
                if (!$signer.VerifyHash($digest,$proof,$der)) { throw "Individual signature failed." }
                $individual[$info.Name] = $proof
                [ordered]@{name=$info.Name;bytes=$stream.Length;sha256=[Convert]::ToHexStringLower($digest);signature=[Convert]::ToBase64String($proof)}
            } finally { $stream.Dispose() }
        }
    )}
    [IO.Directory]::CreateDirectory($OutputDirectory) | Out-Null
    $bytes = [Text.Encoding]::UTF8.GetBytes(($release | ConvertTo-Json -Depth 6 -Compress))
    $sig = $signer.SignData($bytes,$hash,[Security.Cryptography.DSASignatureFormat]::IeeeP1363FixedFieldConcatenation)
    if (!$signer.VerifyData($bytes,$sig,$hash)) { throw "Signature self-check failed." }
    foreach ($key in $individual.Keys) {
        [IO.File]::WriteAllBytes((Join-Path $OutputDirectory ($key+'.sig')),$individual[$key])
    }
    [IO.File]::WriteAllBytes((Join-Path $OutputDirectory 'release.json'),$bytes)
    [IO.File]::WriteAllText((Join-Path $OutputDirectory 'release.sig'),[Convert]::ToBase64String($sig))
    [IO.File]::WriteAllBytes((Join-Path $OutputDirectory 'release.json.sig'),$signer.SignData($bytes,$hash,$der))
    Copy-Item -LiteralPath $publicFile -Destination $OutputDirectory -Force
    [IO.File]::WriteAllLines((Join-Path $OutputDirectory 'SHA256SUMS.txt'),[string[]]($release.files | ForEach-Object { $_.sha256 + '  ' + $_.name }))
} finally { $signer.Dispose() }
