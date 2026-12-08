"""Assemble one signed release on Forgejo and mirror its exact contents."""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZIP_STORED, ZipFile


FINGERPRINT = "7D6EF134D851C8DA0862D97494F31AF374E2EE3C"
MIRROR = "firebadnofire/cloudflare-ddns-rust"
STAGING = "release-staging.zip"


class ReleaseError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise ReleaseError(message)


class AssetRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require(urlsplit(newurl).scheme == "https", "Asset redirect requires HTTPS")
        redirect = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirect and urlsplit(req.full_url).netloc != urlsplit(newurl).netloc:
            redirect.remove_header("Authorization")
        return redirect


class Forge:
    def __init__(self, platform, api, repository, token):
        self.platform = platform
        self.github = platform == "GitHub"
        self.endpoint = f"{api}/repos/{repository}/releases"
        self.token = token
        self.opener = build_opener(AssetRedirect())
        require(token, f"Missing {platform} release credential")

    def request(self, url, method="GET", data=None, content_type=None, dest=None, missing=False):
        headers = {
            "User-Agent": "cloudflare-ddns-rust-release",
            "Accept": "application/octet-stream" if dest else "application/json",
            "Authorization": f"Bearer {self.token}" if self.github else f"token {self.token}",
        }
        if content_type:
            headers["Content-Type"] = content_type
        try:
            request = Request(url, data=data, headers=headers, method=method)
            with self.opener.open(request, timeout=120) as response:
                if dest:
                    with dest.open("wb") as output:
                        shutil.copyfileobj(response, output)
                    return
                body = response.read()
                return json.loads(body) if body else None
        except HTTPError as exc:
            if missing and exc.code == 404:
                return None
            route = urlsplit(url).path
            raise ReleaseError(f"{self.platform} {method} {route} returned HTTP {exc.code}") from None

    def write(self, url, method, payload):
        return self.request(url, method, json.dumps(payload).encode(), "application/json")

    def find(self, tag):
        release = self.request(f"{self.endpoint}/tags/{quote(tag, safe='')}", missing=True)
        if release:
            require(release["tag_name"] == tag, f"{self.platform} returned a different tag")
            return release
        # Tag lookup can omit drafts. Listing with write credentials includes them.
        for page in range(1, 10001):
            query = {"page": page, "per_page": 50} if self.github else {
                "page": page, "limit": 50, "draft": "true",
            }
            releases = self.request(f"{self.endpoint}?{urlencode(query)}")
            for release in releases:
                if release["tag_name"] == tag:
                    return release
            if not releases:
                return None
        raise ReleaseError(f"{self.platform} release listing exceeded the page limit")

    def assets(self, release):
        if not release:
            return {}
        assets = self.request(f"{self.endpoint}/{release['id']}/assets")
        by_name = {asset["name"]: asset for asset in assets}
        require(len(by_name) == len(assets), f"Duplicate asset names on {self.platform}")
        return by_name

    def download(self, asset, dest):
        url = asset["url"] if self.github else asset["browser_download_url"]
        expected = urlsplit(self.endpoint if self.github else os.environ["GITHUB_SERVER_URL"])
        parsed = urlsplit(url)
        require(
            parsed.scheme == expected.scheme and parsed.netloc == expected.netloc,
            f"Unexpected {self.platform} asset origin",
        )
        if not self.github:
            require(asset.get("type", "attachment") == "attachment", "External Forgejo release asset")
        self.request(url, dest=dest)

    def upload(self, release, path):
        if self.github:
            url = release["upload_url"].split("{", 1)[0]
            require(urlsplit(url).netloc == "uploads.github.com" and url.startswith("https://"),
                    "Unexpected GitHub upload origin")
        else:
            url = f"{self.endpoint}/{release['id']}/assets"
        with path.open("rb") as stream:
            asset = self.request(
                f"{url}?{urlencode({'name': path.name})}", "POST", stream.read(), "application/octet-stream",
            )
        require(asset["name"] == path.name, f"{self.platform} changed an uploaded asset name")
        return asset

    def delete_asset(self, release, asset):
        self.request(f"{self.endpoint}/{release['id']}/assets/{asset['id']}", "DELETE")


def git(*arguments, env=None):
    return subprocess.check_output(["git", *arguments], env=env, text=True).strip()


def mirror_tag(ref, original, token):
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    env = {
        **os.environ,
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {auth}",
        "GIT_CONFIG_KEY_1": "http.followRedirects",
        "GIT_CONFIG_VALUE_1": "false",
        "GIT_TERMINAL_PROMPT": "0",
    }
    url = f"https://github.com/{MIRROR}.git"
    expected = f"{original}\t{ref}"
    current = git("ls-remote", "--refs", url, ref, env=env)
    require(current in ("", expected), "GitHub contains a conflicting tag object")
    if not current:
        git("push", url, f"{original}:{ref}", env=env)
    require(git("ls-remote", "--refs", url, ref, env=env) == expected,
            "GitHub tag object verification failed")


def checksum(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def manifest(directory, archives):
    return "".join(f"{checksum(directory / name)}  {name}\n" for name in archives).encode()


class SigningKey:
    def __init__(self, home):
        self.home = home
        encoded_key = os.environ.pop("CI_KEY_B64")
        self.passphrase = os.environ.pop("CI_KEY_PASSPHRASE")
        raw_key = base64.b64decode("".join(encoded_key.split()), validate=True)
        self.gpg("--import", data=raw_key)
        listing = self.gpg("--with-colons", "--fingerprint", "--list-secret-keys").decode()
        primary = []
        lines = listing.splitlines()
        for line, next_line in zip(lines, lines[1:]):
            if line.startswith("sec:") and next_line.startswith("fpr:"):
                primary.append(next_line.split(":")[9])
        require(primary == [FINGERPRINT], "Imported primary signing key fingerprint differs")

    def gpg(self, *args, data=None):
        result = subprocess.run(
            ["gpg", "--batch", "--no-tty", *args],
            env={**os.environ, "GNUPGHOME": str(self.home)},
            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        require(result.returncode == 0, f"GPG operation failed: {next(arg for arg in args if arg.startswith('--'))}")
        return result.stdout

    def sign(self, path):
        self.gpg("--detach-sign", "--pinentry-mode", "loopback", "--passphrase-fd", "0",
                 "--local-user", FINGERPRINT, "--output", str(path) + ".sig", str(path),
                 data=(self.passphrase + "\n").encode())

    def verify(self, directory, archives, files):
        require((directory / "SHA256SUMS").read_bytes() == manifest(directory, archives),
                "SHA256SUMS differs from the expected archive hashes")
        for name in files:
            path = directory / name
            status = self.gpg("--verify", "--status-fd", "1", str(path) + ".sig", str(path)).decode()
            valid = [line.split() for line in status.splitlines() if line.startswith("[GNUPG:] VALIDSIG ")]
            good = any(line.startswith("[GNUPG:] GOODSIG ") for line in status.splitlines())
            require(good and len(valid) == 1 and valid[0][-1] == FINGERPRINT,
                    f"Signature primary fingerprint differs for {name}")


def download_set(forge, assets, directory, names):
    directory.mkdir()
    for name in names:
        forge.download(assets[name], directory / name)


def release_body(tag, tag_object, existing):
    instructions = Path(__file__).with_name("release-notes.md").read_text(encoding="utf-8").strip()
    notes = (existing.get("body") or "").strip() if existing else ""
    if not existing and git("cat-file", "-t", f"refs/tags/{tag}") == "tag":
        notes = git("for-each-ref", "--format=%(contents:subject)%0a%0a%(contents:body)", f"refs/tags/{tag}")
    marker = "<!-- release-verification -->"
    object_marker = f"<!-- release-tag-object: {tag_object} -->"
    notes = notes.split(marker, 1)[0].rstrip()
    return "\n\n".join(part for part in (notes, marker, object_marker, instructions) if part)


def check_assets(forge, assets, source, directory, key, archives, files, names):
    require(set(assets) == set(names), f"{forge.platform} release does not have the expected eight assets")
    download_set(forge, assets, directory, names)
    key.verify(directory, archives, files)
    for name in names:
        require(checksum(source / name) == checksum(directory / name),
                f"{forge.platform} asset differs from the signed source: {name}")


def publish(forge, release, metadata, source, work, key, archives, files, names, stage=False):
    if not release:
        release = forge.write(forge.endpoint, "POST", {**metadata, "draft": True})

    url = f"{forge.endpoint}/{release['id']}"
    assets = forge.assets(release)
    allowed = set(names) | ({STAGING} if stage and release["draft"] else set())
    require(set(assets) <= allowed, f"Unexpected assets on the {forge.platform} release")
    if release["draft"]:
        for name in assets.keys() & set(names):
            asset = assets[name]
            if asset.get("state") == "starter" and asset.get("size") == 0:
                # GitHub can leave an empty placeholder after a failed upload.
                forge.delete_asset(release, assets.pop(name))
                continue
        if stage and STAGING not in assets and set(assets) != set(names):
            # Persist the tag object alongside the bundle before any upload can need recovery.
            if release.get("body") != metadata["body"]:
                release = forge.write(url, "PATCH", {**metadata, "draft": True})
            bundle = work / STAGING
            with ZipFile(bundle, "w", compression=ZIP_STORED) as archive:
                for name in names:
                    archive.write(source / name, name)
            assets[STAGING] = forge.upload(release, bundle)

        for name in names:
            if name not in assets:
                forge.upload(release, source / name)
        assets = forge.assets(release)
        staging = assets.pop(STAGING, None)
        require(set(assets) == set(names), f"{forge.platform} draft is missing release assets")
        if staging:
            forge.delete_asset(release, staging)
        # Forgejo hides draft attachment downloads from the Actions token and returns 404.
        # Make the signed, complete asset set public before reading it back for byte verification.
        release = forge.write(url, "PATCH", metadata)

    require(all(release.get(field) == value for field, value in metadata.items()),
            f"{forge.platform} public release metadata differs from the expected release")
    check_assets(forge, forge.assets(release), source, work / forge.platform, key, archives, files, names)


def asset_tag(tag):
    # Release names must be portable basenames. The escape prefix cannot occur in a raw v/V tag.
    return tag if re.fullmatch(r"[vV][A-Za-z0-9._-]*", tag) else f"_hex_{os.fsencode(tag).hex()}"


def main():
    recovery_tag = os.environ.get("RECOVERY_TAG")
    ref = f"refs/tags/{recovery_tag}" if recovery_tag else os.environ["GITHUB_REF"]
    require(ref.startswith("refs/tags/"), "Release workflows require a tag")
    git("check-ref-format", ref)
    tag = ref.removeprefix("refs/tags/")
    require(tag.startswith(("v", "V")), "Expected a v* or V* tag")
    if sys.argv[1] == "asset-tag":
        print(asset_tag(tag))
        return
    archives = [
        f"cloudflare-ddns-rust-{asset_tag(tag)}-{platform}"
        for platform in ("linux-x86_64.tar.gz", "linux-aarch64.tar.gz", "macos-aarch64.zip")
    ]
    files = archives + ["SHA256SUMS"]
    names = files + [name + ".sig" for name in files]
    forge = Forge("Forgejo", os.environ["GITHUB_API_URL"], os.environ["GITHUB_REPOSITORY"],
                  os.environ.get("FORGEJO_TOKEN") or os.environ["GITHUB_TOKEN"])
    release = forge.find(tag)
    existing = forge.assets(release)
    # Forgejo hides draft attachment downloads from the Actions token. Rebuild drafts
    # from this run's artifacts, then replace their inaccessible attachments.
    reuse = bool(release and not release["draft"])
    require(not recovery_tag or reuse, "Mirror recovery requires an already public Forgejo release")
    if sys.argv[1] == "inspect":
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"reuse={str(reuse).lower()}\n")
        return

    # Checkout can install a lightweight local ref from the event's commit SHA.
    git("fetch", "--no-tags", "origin", f"+{ref}:{ref}")
    tag_object = git("rev-parse", "--verify", ref)
    tag_commit = git("rev-parse", f"{ref}^{{commit}}")
    require(recovery_tag or tag_commit == git("rev-parse", "HEAD"),
            "Checked-out commit differs from the Forgejo tag")
    if reuse:
        body = release.get("body") or ""
        marker = re.search(r"^<!-- release-tag-object: ([0-9a-f]+) -->$", body, re.MULTILINE)
        require(marker and marker[1] in (tag_object, tag_commit),
                "Published Forgejo assets refer to a different or unrecorded tag")
    with tempfile.TemporaryDirectory(prefix="ddns-release-") as directory:
        work = Path(directory)
        home = work / "gpg"
        home.mkdir(mode=0o700)
        try:
            key = SigningKey(home)
            source = work / "source"
            if reuse:
                require(set(existing) == set(names), "Forgejo release assets are incomplete or unexpected")
                download_set(forge, existing, source, names)
            else:
                source.mkdir()
                for name in archives:
                    shutil.copyfile(Path("dist") / name, source / name)
                (source / "SHA256SUMS").write_bytes(manifest(source, archives))
                for name in files:
                    key.sign(source / name)
            key.verify(source, archives, files)
            metadata = {
                "tag_name": tag, "name": (release or {}).get("name") or tag,
                "body": release["body"] if reuse else release_body(tag, tag_object, release),
                "draft": False, "prerelease": False,
            }
            if release and release["draft"]:
                if release.get("body") != metadata["body"]:
                    release = forge.write(
                        f"{forge.endpoint}/{release['id']}", "PATCH", {**metadata, "draft": True},
                    )
                for asset in existing.values():
                    forge.delete_asset(release, asset)
                existing.clear()
            publish(forge, release, metadata, source, work, key, archives, files, names, stage=True)
            print(f"Forgejo release verified for {tag}")
            try:
                token = os.environ.pop("GH_KEY")
                mirror = Forge("GitHub", "https://api.github.com", MIRROR, token)
                mirror_tag(ref, tag_object, token)
                publish(mirror, mirror.find(tag), metadata, source, work, key, archives, files, names)
            except Exception:
                print("Partial publication: Forgejo is complete. Rerun to verify and resume GitHub.", file=sys.stderr)
                raise
            print(f"GitHub mirror verified for {tag}")
        finally:
            subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "gpg-agent"], check=False)


if __name__ == "__main__":
    try:
        main()
    except (ReleaseError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"Release failed: {error}")
