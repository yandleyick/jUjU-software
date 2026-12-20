function Read-FrameManifest {
    Get-Content (Join-Path $PSScriptRoot 'dependencies.json') -Raw | ConvertFrom-Json
}
function Test-FrameHash([string]$Path, [string]$Hash) {
    (Test-Path -LiteralPath $Path -PathType Leaf) -and ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -eq $Hash)
}
function Confirm-FrameHash([string]$Path, [string]$Hash) {
    if (-not (Test-FrameHash $Path $Hash)) { throw "SHA-256 verification failed for $Path." }
}
function Get-FrameDownload($Item, [string]$Cache) {
    [IO.Directory]::CreateDirectory($Cache) | Out-Null
    $path = Join-Path $Cache $Item.file
    if (Test-FrameHash $path $Item.sha256) { return $path }
    $temp = Join-Path $Cache ([guid]::NewGuid().ToString() + '.part')
    try {
        & curl.exe --fail --location --silent --show-error --retry 3 --output $temp $Item.url
        if ($LASTEXITCODE -ne 0) { throw "Could not download $($Item.file)." }
        Confirm-FrameHash $temp $Item.sha256
        Move-Item -LiteralPath $temp -Destination $path -Force
    } finally {
        if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp }
    }
    return $path
}
