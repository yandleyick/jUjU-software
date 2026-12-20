# December 20, 2026 release checks

[Downloads](https://yandleyick.com/movie-night/#downloads) · [Browser file checker](https://frame-movie-night.jpodjuju.chatgpt.site/) · [Offline verification kit](https://yandleyick.com/movie-night/downloads/2026-12-20/FRAME-verification-2026-12-20.zip) · [Verifier source](../source/Verification/verify.mjs)

The [signed release list](release.json) covers the Windows installer, portable Windows app, Mac app and both source archives. The attached signatures verify file integrity against the project’s public key. A match does not establish a verified publisher or guarantee safety.

- **Windows** uses a self-signed certificate. You may see an unknown-publisher warning.
- **Mac** uses an ad hoc signature. The app has no Apple notarization and native playback on macOS has yet to be tested. Gatekeeper may block it.
- **Scans** are documented in the [application report](application-scan.txt) and [full verification record](verification-record.txt). The latter documents an initial Mac source archive size limit and the completed follow-up scans.

Leave system protections enabled. If a file fails a check or its origin is in doubt, keep it closed.

## Verify a file

1. Compare your download with [SHA256SUMS.txt](SHA256SUMS.txt). The browser checker can do this locally.
2. For an offline check, extract the kit beside the file. It contains a `Verification` folder with the public key, signed lists, original signatures, timestamp receipts and an inventory for extracted apps.
3. Review the verifier and compare the public key fingerprint through a separate trusted channel before relying on the result. With Node.js 20 or later, run the command for your file from the parent directory.

```sh
node Verification/verify.mjs "Frame-Setup-0.5.0.exe"
node Verification/verify.mjs "Frame-win-x64-0.5.0.zip"
node Verification/verify.mjs "movie night - Apple silicon.zip"
node Verification/verify.mjs --reports
```

[Public key](release-key.pem) fingerprint, SHA-256 of DER SubjectPublicKeyInfo

```text
c829a113f1ce01434eb9f04a24f19e752292f76b47c5dc75934a0188c61bd58f
```

The distribution ZIP for these checks is separate from the five signed downloads. Its SHA-256 is `00df554ffb05f8b297e9c171d3b4c4e260cf1c0e6569509e64a3ea16ca97179e`. Detailed OpenSSL and extracted-folder instructions are in `Verification/README.txt` inside the kit.
