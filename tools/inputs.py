#!/usr/bin/env python3
"""Resolve prebuilt and repo inputs without accepting unverified downloads."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "recovery/root"
MARKER = (OVERLAY / "system/etc/yarp-alioth.id").read_text().strip()
PARTITIONS = {"boot": 192 << 20, "vendor_boot": 96 << 20, "dtbo": 32 << 20}

HARDWARE = "fa553b9afb35075da5f7843c54316fdf887b37aa"
MANIFEST = "814b553116ceedde197f70389cff9661d81d8337"
RAW = "https://raw.githubusercontent.com"
BOARD = f"{RAW}/AERA-Recovery-Alioth/android_device_xiaomi_alioth-AERA/{HARDWARE}/prebuilt"
SOURCE = f"{RAW}/TWRP-Test/platform_manifest_twrp_aosp/{MANIFEST}"
REPO = "https://storage.googleapis.com/git-repo-downloads/repo-2.54"


def hashes(path):
    entries = {}
    for line in path.read_text().splitlines():
        digest, name = line.split()
        if (name in entries or not re.fullmatch("[a-f0-9]{64}", digest)
                or {"", ".", ".."}.intersection(name.split("/"))):
            raise ValueError(f"invalid or duplicate checksum entry in {path.name}")
        entries[name] = digest
    if not entries:
        raise ValueError(f"empty checksum file: {path.name}")
    return entries


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(dst, digest, url, offline):
    if dst.is_file() and sha(dst) == digest:
        print("verified", dst.name)
        return
    if offline:
        raise SystemExit(f"missing or failed SHA-256: {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        partial = Path(tmp) / "download"
        subprocess.run(["curl", "-fsSL", "--proto", "=https", "--retry", "4",
                        "--connect-timeout", "30", "--max-time", "480",
                        "-o", str(partial), url], check=True)
        if sha(partial) != digest:
            raise SystemExit(f"SHA-256 mismatch: {url}")
        partial.replace(dst)
    print("downloaded and verified", dst.name)


def pins():
    return ET.parse(ROOT / "ci/critical.xml").findall("extend-project")


def check_pins(file, resolved=True, *, checkout=None, all_revisions=False):
    rows = {}
    for project in ET.parse(file).iter("project"):
        path = project.get("path", project.get("name"))
        if path in rows:
            raise SystemExit(f"duplicate manifest project: {path}")
        if all_revisions and not re.fullmatch("[a-f0-9]{40}", project.get("revision", "")):
            raise SystemExit(f"unresolved manifest project: {path}")
        rows[path] = project
    for pin in pins():
        path = pin.get("path")
        if path not in rows or rows[path].get("name") != pin.get("name"):
            raise SystemExit(f"unexpected manifest project: {path}")
        if resolved and rows[path].get("revision") != pin.get("revision"):
            raise SystemExit(f"wrong manifest revision: {path}")
        if checkout is not None:
            actual = subprocess.check_output(
                ["git", "-C", checkout / path, "rev-parse", "HEAD"], text=True).strip()
            if actual != pin.get("revision"):
                raise SystemExit(f"wrong checkout revision: {path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--bootstrap", type=Path, help="directory for hardware, repo and manifests")
    ap.add_argument("--resolved", type=Path, help="check a resolved repo manifest")
    ap.add_argument("--checkout", type=Path, help="verify the actual project HEADs as well")
    ap.add_argument("--all-revisions", action="store_true", help="require a fully pinned manifest")
    ap.add_argument("--projects", action="store_true", help="list the pinned project paths")
    args = ap.parse_args()
    if (args.checkout or args.all_revisions) and not args.resolved:
        ap.error("--checkout and --all-revisions require --resolved")
    if args.projects:
        for pin in pins():
            print(pin.get("path"))
        return
    if not (args.bootstrap or args.resolved):
        if args.offline:
            ap.error("specify the existing --bootstrap directory for offline verification")
        args.bootstrap = Path(tempfile.mkdtemp(prefix="yarp-alioth.", dir="/tmp"))
        print("bootstrap", args.bootstrap, flush=True)
    if args.bootstrap:
        for name, digest in hashes(ROOT / "prebuilt/SHA256SUMS").items():
            fetch(args.bootstrap / "prebuilt" / name, digest, f"{BOARD}/{name}", args.offline)
        for name, digest in hashes(ROOT / "ci/inputs.sha256").items():
            url = REPO if name == "repo" else f"{SOURCE}/{Path(name).name}"
            fetch(args.bootstrap / name, digest, url, args.offline)
        check_pins(args.bootstrap / "manifest/twrp-default.xml", resolved=False)
        if not args.offline:
            (args.bootstrap / "repo").chmod(0o755)
    if args.resolved:
        check_pins(args.resolved, checkout=args.checkout, all_revisions=args.all_revisions)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"input verification failed: {exc}") from None
