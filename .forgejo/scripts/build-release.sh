#!/usr/bin/env bash
set -euo pipefail

tag=$(python3 .forgejo/scripts/release.py asset-tag)

export PATH="$HOME/.cargo/bin:$PATH"
if ! command -v rustup >/dev/null; then
  curl --proto '=https' --tlsv1.2 -fsS https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain none
fi
rustup toolchain install stable --profile minimal --target "$TARGET"
cargo +stable build --release --locked --target "$TARGET"

binary=target/$TARGET/release/cloudflare-ddns-rust
export LC_ALL=C
description=$(file -b "$binary")
case "$TARGET:$description" in
  x86_64-unknown-linux-gnu:ELF\ 64-bit*,\ x86-64,*|aarch64-unknown-linux-gnu:ELF\ 64-bit*,\ ARM\ aarch64,*)
    # Report the highest glibc symbol version referenced by the executable.
    readelf --version-info "$binary" | awk '/Name: GLIBC_[0-9]/ { for (i=1;i<=NF;i++) if ($i ~ /^GLIBC_[0-9]/) print $i }' | sort -Vu
    ;;
  aarch64-apple-darwin:Mach-O\ 64-bit\ executable\ arm64) ;;
  *) echo "Unexpected executable for $TARGET: $description" >&2; exit 1 ;;
esac

stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
install -m 755 "$binary" "$stage/cloudflare-ddns-rust"
cp LICENSE "$stage/"
mkdir -p dist
archive="$PWD/dist/cloudflare-ddns-rust-$tag-$ASSET"
if [[ "$ASSET" == macos-aarch64 ]]; then
  (cd "$stage" && zip -q "$archive.zip" cloudflare-ddns-rust LICENSE)
  unzip -tq "$archive.zip"
else
  tar -czf "$archive.tar.gz" -C "$stage" cloudflare-ddns-rust LICENSE
  tar -tzf "$archive.tar.gz"
fi
