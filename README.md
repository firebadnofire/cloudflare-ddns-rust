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
