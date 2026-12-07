### Binary downloads

- Linux x86_64 and Linux AArch64 each have a `.tar.gz` archive.
- macOS AArch64 (Apple silicon) has a `.zip` archive.

### Release verification

All three binary archives and the `SHA256SUMS` manifest have detached OpenPGP signatures.

**Release signing key fingerprint**

`7D6E F134 D851 C8DA 0862 D974 94F3 1AF3 74E2 EE3C`

Import the release public key from a trusted source and check that its full primary fingerprint matches the fingerprint above.

```sh
gpg --fingerprint 7D6EF134D851C8DA0862D97494F31AF374E2EE3C
gpg --verify SHA256SUMS.sig SHA256SUMS
```

After verifying the manifest signature, check all three archives from the download directory.

```sh
# Linux
sha256sum -c SHA256SUMS

# macOS
shasum -a 256 -c SHA256SUMS
```

For a single download, use its detached signature. Set `archive` to the exact downloaded filename.

```sh
gpg --verify "$archive.sig" "$archive"
```

### macOS installation

The GPG signature authenticates the download. Apple code signing and notarization are unavailable for this binary. After verifying its signature and extracting the ZIP, remove the quarantine attribute if macOS requires it.

```sh
xattr -d com.apple.quarantine ./cloudflare-ddns-rust
```
