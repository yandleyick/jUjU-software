# Repeatable release audit. This checks for the expected signer without installing
# it as a root. Verifying the timestamp authorities can contact their CRL servers.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$OutputDirectory,
    [string]$DotNet = 'dotnet'
)
$ErrorActionPreference = "Stop"
if (!$IsWindows -or $PSVersionTable.PSVersion.Major -lt 7) { throw 'Run on Windows using PowerShell 7.' }
$root = (Resolve-Path -LiteralPath $OutputDirectory).Path
$proof = Join-Path $root 'Verification'
$verifier = Join-Path $proof 'verify.mjs'
$node = (Get-Command node -CommandType Application | Select-Object -First 1).Source
$pin = 'e1b2310b78ba69f1d557e58c57caab9a545f71e361c504e9f332a69bf8a2945c'
$checks = Join-Path $PSScriptRoot 'Native\bin\Release\net10.0\ReleaseChecks.dll'
if ((Get-FileHash -LiteralPath $verifier).Hash -ne (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot 'verify.mjs')).Hash) {
    throw 'The verifier does not match the audited source.'
}
& $DotNet build (Join-Path $PSScriptRoot 'Native\ReleaseChecks.csproj') -c Release --nologo
if ($LASTEXITCODE) {throw 'Could not build native signature checker.'}
& $node $verifier
if ($LASTEXITCODE) {throw 'Release signature or archive mismatch.'}
& $node $verifier --reports
if ($LASTEXITCODE) {throw 'Evidence did not match signed release.'}
$app = Join-Path $root 'Frame-win-x64'
& $node $verifier --folder $app
if ($LASTEXITCODE) {throw 'Incorrect Windows app folder.'}
$manifest = Get-Content -Raw -LiteralPath (Join-Path $proof 'release.json') | ConvertFrom-Json
$names = @($manifest.files.name) + @('release.json','application-scan.txt','SHA256SUMS.txt','installed-files.txt','verification-record.txt')
foreach($name in $names) {
    Write-Output "Timestamp for $name"
    & $DotNet $checks verify-stamp (Join-Path $proof ($name+'.sig'))
    if ($LASTEXITCODE) { throw "Timestamp failed for $name." }
}
$exe = @($manifest.files.name | Where-Object { $_ -like 'Frame-Setup-*.exe' })
if ($exe.Count -ne 1) {throw 'Expected a single installer.'}
& $DotNet $checks authenticode $pin "$app\Frame.exe" "$app\Frame.dll" "$app\Frame.Core.dll" (Join-Path $root $exe[0])
if ($LASTEXITCODE) {throw 'Windows signature check failed.'}
# Alter disposable copies only. No launch, installer execution or trust changes.
$tmp = [IO.Directory]::CreateDirectory((Join-Path ([IO.Path]::GetTempPath()) ("FrameRecords-"+[guid]::NewGuid().ToString('N')))).FullName
try {
    $files = @('release.json','release.sig','release.json.sig','release-key.pem','SHA256SUMS.txt','installed-files.txt','application-scan.txt','verification-record.txt','verify.mjs')
    foreach($name in $files) {
        Copy-Item -LiteralPath (Join-Path $proof $name) -Destination $tmp
        if ($name.EndsWith('.txt')) { Copy-Item -LiteralPath (Join-Path $proof "$name.sig") -Destination $tmp }
    }
    $copy = Join-Path $tmp 'verify.mjs'
    & $node $copy --reports | Out-Null
    if ($LASTEXITCODE) {throw 'Invalid report control sample.'}
    foreach($name in @('SHA256SUMS.txt','installed-files.txt','application-scan.txt','verification-record.txt','verification-record.txt.sig')) {
        $item = Join-Path $tmp $name
        $raw = [IO.File]::ReadAllBytes($item)
        $raw[3] = $raw[3] -bxor 1
        [IO.File]::WriteAllBytes($item,$raw)
        $message = & $node $copy --reports 2>&1
        if (!$LASTEXITCODE -or "$message" -notmatch 'Invalid signature') {throw "Failed rejection test for $name."}
        Write-Output "Rejected changed $name"
        Copy-Item -LiteralPath (Join-Path $proof $name) -Destination $item -Force
    }
    $sig = Join-Path $tmp 'application-scan.txt.sig'
    Copy-Item -LiteralPath (Join-Path $proof 'release.json.sig.tsr') -Destination ($sig+'.tsr')
    $message = & $DotNet $checks verify-stamp $sig 2>&1
    if (!$LASTEXITCODE -or "$message" -notmatch 'timestamp do not match') {throw 'Failed swapped timestamp test.'}
    Write-Output "Rejected a timestamp from a different signature."
    $changed = Join-Path $tmp 'Frame.exe'
    $raw = [IO.File]::ReadAllBytes("$app\Frame.exe")
    $raw[1024] = $raw[1024] -bxor 1
    [IO.File]::WriteAllBytes($changed,$raw)
    $message = & $DotNet $checks authenticode $pin $changed 2>&1
    if (!$LASTEXITCODE -or "$message" -notmatch 'digest mismatch') {throw 'Failed executable-integrity rejection test.'}
    Write-Output 'Rejected changed executable content under the original signature.'
} finally {
    $actual=(Resolve-Path -LiteralPath $tmp).Path
    if ([IO.Path]::GetDirectoryName($actual) -eq [IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetTempPath()) -and
        [IO.Path]::GetFileName($actual) -match '^FrameRecords-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $actual -Recurse -Force
    }
}
Write-Output "All $($names.Count) detached timestamps and four embedded timestamps verified."
Write-Output 'Release signatures and content match. Public publisher identity remains unverified.'
