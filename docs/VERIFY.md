# Как проверить загрузку ArbDesk

Релиз состоит из установщика (`ArbDesk-<версия>-mac-<arch>.dmg`, `ArbDesk-<версия>-windows-x64-setup.exe`),
файла `SHA256SUMS` и подписи `SHA256SUMS.sig` (Ed25519). Проверяйте до первого запуска.

## 1. SHA256 файла
```sh
# macOS / Linux
shasum -a 256 -c SHA256SUMS --ignore-missing
```
```powershell
# Windows
(Get-FileHash .\ArbDesk-<версия>-windows-x64-setup.exe -Algorithm SHA256).Hash   # сравните со строкой в SHA256SUMS
```

## 2. Подпись списка сумм (Ed25519)
Публичный ключ издателя — файл `arbdesk-release.pub` (тот же ключ зашит в приложение; значение сверяйте по сайту и README).
```sh
# SHA256SUMS.sig — base64; нужен OpenSSL 3+ (не LibreSSL из /usr/bin на Mac)
openssl base64 -d -A -in SHA256SUMS.sig -out SHA256SUMS.sig.bin
openssl pkeyutl -verify -pubin -inkey arbdesk-release.pub -rawin -in SHA256SUMS -sigfile SHA256SUMS.sig.bin
# ожидаемо: Signature Verified Successfully
```

## 3. Подпись ОС
macOS:
```sh
codesign --verify --deep --strict --verbose=2 /Applications/ArbDesk.app
codesign -dv /Applications/ArbDesk.app 2>&1 | grep TeamIdentifier   # должен совпасть с Team ID издателя
spctl -a -vv /Applications/ArbDesk.app                               # source=Notarized Developer ID
xcrun stapler validate ArbDesk-<версия>-mac-<arch>.dmg
```
Windows (PowerShell):
```powershell
signtool verify /pa /v .\ArbDesk-<версия>-windows-x64-setup.exe
Get-AuthenticodeSignature .\ArbDesk-<версия>-windows-x64-setup.exe | Format-List Status, SignerCertificate
```

## Пока сертификатов нет
Сборки подписаны ad-hoc (macOS) или не подписаны (Windows): система покажет предупреждение — это ожидаемо.
Тогда обязательны шаги 1 и 2. Проверка ad-hoc: `codesign --verify --deep --strict ArbDesk.app` проходит, `spctl` отклоняет.

## Самообновление
Приложение перед открытием загруженного образа проверяет по порядку: подпись Ed25519 у `SHA256SUMS` → SHA256 файла →
подпись ОС и Team ID (macOS) / Authenticode и отпечаток издателя (Windows). Любое несовпадение — файл отбрасывается.
