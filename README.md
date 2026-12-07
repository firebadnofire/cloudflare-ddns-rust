# Cloudflare DDNS

Keep an existing Cloudflare DNS record pointed at your current public IP address. `cloudflare-ddns-rust` runs once per invocation and sends a DNS update only when the record's stored address differs from the detected address.

| Flag | Address family | DNS record |
| --- | --- | --- |
| `-4` | IPv4 | `A` |
| `-6` | IPv6 | `AAAA` |

## Quick start

1. In your Cloudflare zone, create the record you want to maintain, such as an `A` record for `home.example.com`. Each run updates the first record matching the hostname and record type, so use a hostname with a single record of that type.
2. Create an API token scoped to that zone with **Zone Read** and **DNS Edit** permissions. [Zone lookup permissions](https://developers.cloudflare.com/api/resources/zones/methods/list/) · [DNS overwrite permissions](https://developers.cloudflare.com/api/resources/dns/subresources/records/methods/update/)
3. From the repository directory on a Unix-like system with Rust and Cargo installed, build the binary and copy the configuration template.

   ```sh
   cargo build --release --locked
   cp auth.env.example .auth.env
   chmod 600 .auth.env
   ```

4. Edit `.auth.env`. Replace the token placeholder and set `CF_ZONE` to the zone that contains your record.

   ```dotenv
   CF_API_TOKEN=replace_with_your_token
   CF_ZONE=example.com
   ```

5. Run the updater from the same directory. For IPv6, use `-6` and make sure the host can reach the IPv6 lookup endpoint and an `AAAA` record already exists.

   ```sh
   ./target/release/cloudflare-ddns-rust -4 home.example.com
   ```

Each run writes status messages to standard output and appends them to `.ddns.log`. The updater reads `.auth.env` and opens `.ddns.log` in its working directory.

The current native Windows build fails because the timestamp code requires the `time` crate's `formatting` feature.

## Download a release

Pick the archive for Linux x86_64, Linux AArch64, or macOS AArch64. Each archive contains the `cloudflare-ddns-rust` executable and the license. Download the archive and its matching `.sig` file from either release page. [Forgejo releases](https://pubcode.archuser.org/firebadnofire/cloudflare-ddns-rust/releases) · [GitHub releases](https://github.com/firebadnofire/cloudflare-ddns-rust/releases)

Import the release public key from a trusted source. Compare its full primary fingerprint with `7D6E F134 D851 C8DA 0862 D974 94F3 1AF3 74E2 EE3C`. Set `archive` to the downloaded filename and verify it before extracting.

```sh
gpg --fingerprint 7D6EF134D851C8DA0862D97494F31AF374E2EE3C
gpg --verify "$archive.sig" "$archive"
```

To check all three archives together, download `SHA256SUMS` and `SHA256SUMS.sig` to the same directory. Run `gpg --verify SHA256SUMS.sig SHA256SUMS`, then `sha256sum -c SHA256SUMS` on Linux or `shasum -a 256 -c SHA256SUMS` on macOS.

On macOS, the release uses OpenPGP authentication. Apple code signing and notarization are unavailable for this binary. After a successful signature check, extract the ZIP. If macOS blocks the executable because of quarantine, run the following command in the extracted directory.

```sh
xattr -d com.apple.quarantine ./cloudflare-ddns-rust
```

Use the verified executable in place of `./target/release/cloudflare-ddns-rust` in the quick start. Keep it and the configuration in the working directory you use to run the command.

### Linux compatibility

The Linux binaries use glibc and dynamically link against the runner's OpenSSL libraries. The AArch64 runner is intended to provide Ubuntu 22.04, which ships glibc 2.35 and OpenSSL 3. The x86_64 baseline follows the image registered as `ubuntu-latest`. Each build logs the executable's required glibc symbol versions. Use the highest reported version as the executable's minimum, and install the matching OpenSSL runtime libraries. You can inspect the requirements without running the binary using `readelf --version-info ./cloudflare-ddns-rust` and `readelf -d ./cloudflare-ddns-rust`.

### Release workflow

Push a `v*` or `V*` tag to Forgejo to publish a regular release on both forges. The workflow preserves the original Git tag object, and copies only that tag and its release to GitHub. Ordinary version tags appear verbatim in asset filenames. Tags containing characters outside the portable filename set use a reversible `_hex_` encoding in the filename. The workflow lives under `.forgejo/workflows`, so mirrored tags do not invoke it on GitHub.

Each job prepares Node.js before checkout so JavaScript actions can run on fresh Forgejo runners. The Ubuntu jobs use APT to install missing tools and need root or passwordless sudo when provisioning is required. The Mac runner needs the Xcode command line tools, Python 3.9 or newer, and `zip` and `unzip`.

The automatic Forgejo Actions token needs same-repository release and attachment write access. `GH_KEY` is a GitHub token scoped to the mirror repository with **Contents: Read and write**. Its owner must also be allowed to create the mirrored tag under any applicable tag rules.

Build artifacts expire after one day. If publishing fails after Forgejo has saved the signed draft bundle or completed its release, rerun the workflow. It verifies and reuses that asset set, and uploads only missing assets. It verifies the remote bytes before and after publishing and stops on a conflicting tag, asset, or public release. If Forgejo succeeds and GitHub fails, the job reports partial publication. If a build fails before Forgejo saves the signed bundle and the Actions artifacts have expired, rerun all jobs.

## Schedule updates with cron

Add the following line with `crontab -e` to check IPv4 every five minutes. Replace the path with your checkout's absolute path. To keep both record types current, add a second entry with `-6`.

```cron
*/5 * * * * cd /path/to/cloudflare-ddns-rust && ./target/release/cloudflare-ddns-rust -4 home.example.com >/dev/null
```

The `cd` puts the updater in the directory containing `.auth.env`. The redirect suppresses duplicate output while the updater continues to append to `.ddns.log`.

## Configuration

See [auth.env.example](auth.env.example) for a copyable template. A `.auth.env` file is required, and values defined in the file override matching environment variables.

| Variable | Purpose | Default |
| --- | --- | --- |
| `CF_API_TOKEN` | Scoped Cloudflare API token. Omit it entirely to use legacy authentication. | Unset |
| `CF_EMAIL`, `CF_API_KEY` | Cloudflare account email and Global API Key. Provide both for legacy authentication. | Unset |
| `CF_ZONE` | Cloudflare zone name, such as `example.com`. Set it explicitly for zone apex records such as `example.com` or deeper names such as `home.lab.example.com`. | The hostname with its first label removed |
| `CF_TTL` | Record TTL in seconds. Use `1` for automatic TTL. | `120` |
| `CF_PROXIED` | Whether Cloudflare proxies the record. Values `1`, `true`, `yes`, and `on` enable proxying, ignoring case. | `false` |
| `CF_API_BASE` | Cloudflare API base URL. | `https://api.cloudflare.com/client/v4` |
| `IPV4_ENDPOINT` | URL that returns a plain-text IPv4 address. | `https://ipv4.icanhazip.com` |
| `IPV6_ENDPOINT` | URL that returns a plain-text IPv6 address. | `https://ipv6.icanhazip.com` |

When an address changes, the updater overwrites the record using the configured TTL and proxy settings. It skips the write while the address matches, so changing only those settings in `.auth.env` takes effect on the next address update.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Missing `.auth.env` or unable to open `.ddns.log` | Confirm the working directory contains `.auth.env` and the account running the updater can read the configuration and write the log. |
| Zone lookup fails | Check that `CF_ZONE` exactly matches the Cloudflare zone and the token has access to that zone. |
| DNS record lookup fails | Confirm the hostname and the record type selected by `-4` or `-6` already exist in that zone. |
| Public IP detection fails | Check that the host can reach the selected endpoint and that the response contains a plain-text address of the requested family. |
| DNS update fails | Check the Cloudflare error in `.ddns.log`, the token's DNS permission, and the configured TTL and proxy status. |

## License

[GNU Affero General Public License v3.0](LICENSE)
