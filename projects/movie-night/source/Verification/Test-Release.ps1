# Local test only. Keeps the real signed artifacts read-only and offline.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$OutputDirectory)
$ErrorActionPreference="Stop"
$root=(Resolve-Path -LiteralPath $OutputDirectory).Path
$checks=Join-Path $root 'Verification'
$verify=Join-Path $checks 'verify.mjs'
$node=(Get-Command node).Source
& $node $verify
if($LASTEXITCODE -ne 0){throw 'Release verification failed.'}
$test=Join-Path ([IO.Path]::GetTempPath()) ("FrameIntegrity-"+[guid]::NewGuid().ToString('N'))
[IO.Directory]::CreateDirectory($test)|Out-Null
try {
    $manifest=Get-Content -Raw -LiteralPath (Join-Path $checks 'release.json') | ConvertFrom-Json
    $small=($manifest.files | Sort-Object bytes | Select-Object -First 1).name
    $renamed=Join-Path $test 'renamed.zip'
    Copy-Item -LiteralPath (Join-Path $root $small) -Destination $renamed
    $copy=Join-Path $test 'verify.mjs'
    foreach ($file in @('verify.mjs','release.json','release.sig','release.json.sig','release-key.pem',($small+'.sig'))) {
        Copy-Item -LiteralPath (Join-Path $checks $file) -Destination $test
    }
    & $node $copy $renamed
    if($LASTEXITCODE -ne 0){throw 'Could not identify a renamed release.'}
    function Test-Rejection([string]$path,[string]$reason) {
        $original=[IO.File]::ReadAllBytes($path)
        $different=[byte[]]$original.Clone()
        $different[5]=$different[5] -bxor 1
        [IO.File]::WriteAllBytes($path,$different)
        try {
            $lines=& $node $copy $renamed 2>&1
            if($LASTEXITCODE -eq 0){throw "Accepted changed $reason."}
            Write-Output "Rejected altered $reason."
        } finally {
            [IO.File]::WriteAllBytes($path,$original)
        }
    }
    Test-Rejection $renamed 'file with the original size'
    Test-Rejection (Join-Path $test 'release.json') 'release list'
    Test-Rejection (Join-Path $test 'release.sig') 'signature'
    Test-Rejection (Join-Path $test 'release.json.sig') 'OpenSSL manifest signature'
    Test-Rejection (Join-Path $test ($small+'.sig')) 'individual archive signature'
    Test-Rejection (Join-Path $test 'release-key.pem') 'public key'
    & $node $copy $renamed | Out-Null
    if($LASTEXITCODE -ne 0){throw 'Restored control sample failed.'}
    Write-Output 'All positive and negative integrity checks passed.'
} finally {
    $actual=(Resolve-Path -LiteralPath $test).Path
    if ([IO.Path]::GetDirectoryName($actual) -eq [IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetTempPath()) -and
        [IO.Path]::GetFileName($actual) -match '^FrameIntegrity-[a-f0-9]{32}$') {
        Remove-Item -Recurse -LiteralPath $actual -Force
    }
}
