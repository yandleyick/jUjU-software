# Release verification for FRAME and movie night

The release folder holds five signed downloads, an extracted Windows portable folder and a `Verification` directory. The plain-text guide beside the downloads explains how to check them before opening anything.

## Recheck this release

From the project root in PowerShell 7 on Windows, set `$output` to the release folder. Use a trusted copy of these tests and check the public key fingerprint via an independent channel first. The tests require Node.js 20 or later, Python 3.11 or later and the .NET 10 SDK.

```powershell
.\Verification\Test-Release.ps1 -OutputDirectory $output
.\Verification\Test-Evidence.ps1 -OutputDirectory $output
python .\Verification\test_folders.py $output
python .\MovieNight\Packaging\verify_release.py $output
```

The first test verifies the five signed files and rejects damaged copies. The second checks the records, receipt chains and Windows signatures, including a changed executable and a mismatched timestamp. It uses Windows system trust for timestamp issuers and checks the application signer against the signed certificate record. For FRAME 0.5.1, it also requires a valid Windows trust result, the expected common name and the Microsoft Artifact Signing profile identifier. Legacy 0.5.0 remains pinned to its original self-signed certificate. Online revocation checks may make network requests. Neither test installs a certificate or launches the apps.

The folder test uses temporary copies. On Windows it treats six ZIP entries as Mac link targets for testing, and confirms that replacing the links with ordinary files fails. Apple notarization, Gatekeeper and a native playback session require separate verification on a Mac.

## Key continuity

- The browser checker and offline verifier pin the SHA-256 digest of the DER-encoded P-256 public key. The key for this release is `c829a113f1ce01434eb9f04a24f19e752292f76b47c5dc75934a0188c61bd58f`.
- The private release key is protected by Windows DPAPI for the current account, outside the checkout. For FRAME 0.5.1 the Windows code-signing key is managed by Microsoft Artifact Signing. The legacy self-signed Authenticode key is separate from the public certificate and the independent release key. No trusted root is required for these tests.
- Keep the current Windows profile and keys available for future signatures. The public PEM cannot restore a lost private key. If a signer is replaced, document key rotation and distribute the new fingerprint through a trusted channel. Keep previous signed releases intact.
- Never include a private key, certificate backup, local profile, OAuth secret or credential file in either app or its source ZIP.

## Preparing another build

1. Use a fresh output directory. Finish both app builds and the two matching source ZIPs before signing the release list. The Windows build accepts `-SigningThumbprint` and `-SignTool`. Its self-signed mode also requires `-AllowSelfSigned`. For the public build use `-UsePublicSigning`, an installed `-PublisherKit` and a private `-PublisherProfile` matching a verified Microsoft Public Trust profile. The Mac build needs separate Developer ID signing and Apple notarization for verified public distribution.
2. Run the app tests and extract the Windows installer in portable mode. Compare every file with the portable ZIP. Rebuild from each source ZIP. Verify the Mac app's code seals, framework links, resource hashes and upstream inputs. Run malware scans on the final bytes and dependencies. Keep partial scans and size alerts visible until coverage has been checked.
3. Use `Sign-Release.ps1` with the final five paths, versioned `-Series` and a new `-OutputDirectory` for proof files. The script uses PowerShell 7.5 or later on Windows. Copy the reviewed `verify.mjs` alongside those files. Use `make_inventory.py` with the parent release directory to derive an inventory directly from the signed app ZIPs. Review and sign the checksum list, inventory and reports with `Sign-Release.ps1 -Report`.
4. Build `Native/ReleaseChecks.csproj` and use `stamp` on each DER signature once. It submits an RFC 3161 SHA-256 message imprint to DigiCert. Use `verify-stamp` for existing receipts. The separate `release.sig` is a base64 Web Crypto signature for the browser. It is distinct from the DER signature in `release.json.sig`.
5. Repeat all checks above. The versioned test fixtures, component pins, scan report and signer fingerprint need review for each new release. Any change to a signed file requires updated evidence. Verify the public checker against the same bytes before sharing a download.

The scan record is a publisher statement. The timestamp proves the existence of a signature at a particular time. It does not validate a publisher identity or guarantee safety.
