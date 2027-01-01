# December 26, 2026 release checks

[Downloads](https://yandleyick.com/movie-night/#downloads) · [Browser file checker](https://frame-movie-night.jpodjuju.chatgpt.site/) · [Offline verification kit](https://yandleyick.com/movie-night/downloads/2026-12-26/FRAME-verification-2026-12-26.zip) · [Verifier source](../source/Verification/verify.mjs)

This release covers **FRAME 0.5.1 for Windows** and **movie night 1.1.0 for Apple silicon**. The two Mac archives are unchanged from December 20. The names and byte counts below come from the [release manifest](release.json).

| File | Bytes |
| --- | ---: |
| `Frame-Setup-0.5.1.exe` | 69,538,304 |
| `Frame-win-x64-0.5.1.zip` | 151,943,014 |
| `Frame-source-0.5.1.zip` | 298,454 |
| `movie night - Apple silicon.zip` | 85,999,502 |
| `movie night - source.zip` | 329,633,054 |

## Windows publisher

**Julian McLendon** is the verified individual publisher for FRAME 0.5.1 from ^jUjU software. Microsoft Artifact Signing issued the certificates. Windows reported valid signatures and Microsoft timestamps on the installer, `Frame.exe`, `Frame.dll` and `Frame.Core.dll`. The portable ZIP carries a separate project signature.

Before launching the installer or extracted player, open **Properties → Digital Signatures → Julian McLendon → Details**. Check that Windows says the signature is OK. In PowerShell, from the folder containing the download, you can also run

```powershell
$s = Get-AuthenticodeSignature -LiteralPath ".\Frame-Setup-0.5.1.exe"
$s.Status
$s.SignerCertificate.Subject
$s.TimeStamperCertificate.Subject
```

Look for `Valid`, the expected name and a Microsoft timestamp. Check the [verification record](verification-record.txt) for the exact certificate fingerprints. SmartScreen can still warn about a new file. Keep system protections enabled.

## Download checks

The [signed release list](release.json) covers both Windows packages, the Mac app and both source archives. [ClamAV reported zero detections](application-scan.txt) in all five downloads and in 516 files extracted from the Windows portable ZIP on December 26 UTC. A scan can miss threats. If a check fails or you are unsure about a file, keep it closed.

**Mac** · movie night 1.1.0 has an ad hoc signature and has yet to be tested on macOS. Apple has not notarized it. Gatekeeper may block the app.

For older downloads, use the [December 20 records](https://github.com/yandleyick/jUjU-software/tree/5f2c8c97ced09fc35798a70c2b89701bf0daf4db/projects/movie-night/release). FRAME 0.5.0 was self-signed.

## Verify a file

1. Compare your download with [SHA256SUMS.txt](SHA256SUMS.txt). The browser checker can do this locally.
2. For an offline check, extract the kit beside the file. It contains a `Verification` folder with the public key, signed lists, original signatures, timestamp receipts and an inventory for extracted apps. Keep those files together.
3. Review the verifier and compare the public key fingerprint through a separate trusted channel before relying on the result. With Node.js 20 or later, run the command for your file from the folder containing `Verification`. If your browser renamed the file, pass the name it saved.

```sh
node Verification/verify.mjs "Frame-Setup-0.5.1.exe"
node Verification/verify.mjs "Frame-win-x64-0.5.1.zip"
node Verification/verify.mjs "movie night - Apple silicon.zip"
```

Look for **Signature OK** and a **MATCH** for your file. To check a fresh portable extraction, point `--folder` at the directory containing `Frame.exe`. The `--reports` command checks the signed release records. It runs offline and performs no new malware scan.

```sh
node Verification/verify.mjs --folder "Frame-win-x64"
node Verification/verify.mjs --reports
```

[Public key](release-key.pem) fingerprint, SHA-256 of DER SubjectPublicKeyInfo

```text
c829a113f1ce01434eb9f04a24f19e752292f76b47c5dc75934a0188c61bd58f
```

The distribution ZIP for these checks is separate from the five signed downloads. Its SHA-256 is `424f9f2c711cc4bb7471181806a12b620cbda24573a0288724f7f8d2ff2eb0d1`. Detailed OpenSSL and extracted-folder instructions are in `Verification/README.txt` inside the kit.
