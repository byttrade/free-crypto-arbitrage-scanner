# How to verify an ArbDesk download

A release consists of the installer (`ArbDesk-<version>-mac-<arch>.dmg`, `ArbDesk-<version>-windows-x64-setup.exe`),
a `SHA256SUMS` file and its Ed25519 signature `SHA256SUMS.sig`. Verify before the first launch.

## 1. File SHA256
```sh
# macOS / Linux
shasum -a 256 -c SHA256SUMS --ignore-missing
```
```powershell
# Windows
(Get-FileHash .\ArbDesk-<version>-windows-x64-setup.exe -Algorithm SHA256).Hash   # compare with the line in SHA256SUMS
```

## 2. Checksum-list signature (Ed25519)
The publisher's public key is `arbdesk-release.pub` (the same key is embedded in the app; compare it with the website and README).
```sh
# SHA256SUMS.sig is base64; needs OpenSSL 3+ (not LibreSSL from /usr/bin on Mac)
openssl base64 -d -A -in SHA256SUMS.sig -out SHA256SUMS.sig.bin
openssl pkeyutl -verify -pubin -inkey arbdesk-release.pub -rawin -in SHA256SUMS -sigfile SHA256SUMS.sig.bin
# expected: Signature Verified Successfully
```

## 3. OS signature
macOS:
```sh
codesign --verify --deep --strict --verbose=2 /Applications/ArbDesk.app
codesign -dv /Applications/ArbDesk.app 2>&1 | grep TeamIdentifier   # must match the publisher's Team ID
spctl -a -vv /Applications/ArbDesk.app                               # source=Notarized Developer ID
xcrun stapler validate ArbDesk-<version>-mac-<arch>.dmg
```
Windows (PowerShell):
```powershell
signtool verify /pa /v .\ArbDesk-<version>-windows-x64-setup.exe
Get-AuthenticodeSignature .\ArbDesk-<version>-windows-x64-setup.exe | Format-List Status, SignerCertificate
```

## While no certificates exist
Builds are ad-hoc signed (macOS) or unsigned (Windows): the OS will warn — this is expected.
Steps 1 and 2 are then mandatory. Ad-hoc check: `codesign --verify --deep --strict ArbDesk.app` passes, `spctl` rejects.

## Self-update
Before opening a downloaded image the app checks in order: the Ed25519 signature of `SHA256SUMS` → the file's SHA256 →
the OS signature and Team ID (macOS) / Authenticode and publisher thumbprint (Windows). Any mismatch discards the file.
