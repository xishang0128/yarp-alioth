#!/usr/bin/env python3
"""Inspect the Android boot v3 payload. Do not extract ramdisk files to disk."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zlib
from inputs import HARDWARE, MANIFEST, MARKER, OVERLAY, PARTITIONS, ROOT, check_pins, hashes, sha

PAGE = 4096
LIMIT = PARTITIONS["boot"]
MAX_RAMDISK = 512 * 1024 * 1024
ARTIFACT_INPUTS = {
    "hardware.sha256": ROOT / "prebuilt/SHA256SUMS",
    "bootstrap.sha256": ROOT / "ci/inputs.sha256",
    "diagnostic.patch": ROOT / "ci/diagnostic.patch",
}
KERNEL_SHA = hashes(ARTIFACT_INPUTS["hardware.sha256"])["Image"]
YARP = ROOT / "yarp"
POLICY = ROOT / "sepolicy/recovery"
POLICY_MAGIC = b"\x8c\xff\x7c\xf9\x08\0\0\0SE Linux"
CHECK_FILES = ("system/etc/twrp.flags", "system/etc/yarp-alioth.id", "system/etc/recovery.fstab",
               "init.recovery.usb.rc", "init.recovery.qcom.rc")
CMDLINE = ("twrpfastboot=1", "printk.devkmsg=on", "androidboot.boot_devices=soc/1d84000.ufshc")
BINARIES = ("system/bin/init", "system/bin/adbd", "system/bin/recovery")
LIBRARIES = ("system/lib64/libgui2.so", "system/lib64/liblvgl_twrp.so")
RESOURCES = {
    "system/etc/init/hw/init.rc": "48af9784781b3b552afab1c736237921438eae15fa8f688ba147566597ebe3fd",
    "res/fonts/wqy-microhei.ttf": "e4bca8df123ce01b104780f576ea1a58b9a5ff1662a91124b6d3180cb6c88212",
    "res/fonts/DroidSansMono.ttf": "8a8ff76cbda445f08ba3552598085089883f9d594cd7716e90f3411a8b82f8a0",
}
PROPERTIES = {
    "ro.product.vendor.device": "alioth",
    "ro.debuggable": "1",
    "ro.virtual_ab.enabled": "true",
    "ro.recovery.usb.vid": "18D1",
    "ro.recovery.usb.adb.pid": "D001",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def align(n, base):
    return (n + base - 1) // base * base


def unpack(data):
    if data.startswith(b"\x1f\x8b"):
        compression = "gzip"
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as f:
            raw = f.read(MAX_RAMDISK + 1)
    elif data[:4] in (b"\x02\x21\x4c\x18", b"\x04\x22\x4d\x18"):
        compression = "lz4"
        with tempfile.TemporaryFile(dir="/tmp") as src:
            src.write(data)
            src.seek(0)
            with subprocess.Popen(["lz4", "-dc"], stdin=src, stdout=subprocess.PIPE) as p:
                raw = p.stdout.read(MAX_RAMDISK + 1)
                if len(raw) > MAX_RAMDISK:
                    p.kill()
                require(p.wait() == 0, "lz4 decompression failed or ramdisk too large")
    else:
        compression, raw = "newc", data
    require(len(raw) <= MAX_RAMDISK, "oversize ramdisk")
    return compression, raw


def parse_cpio(raw):
    files = {}
    pos = 0
    while True:
        hdr = raw[pos:pos+110]
        require(len(hdr) == 110 and hdr[:6] in (b"070701", b"070702"), "bad newc header")
        require(re.fullmatch(b"[a-fA-F0-9]+", hdr[6:]), "bad newc fields")
        mode, size, namesize = (int(hdr[i:i+8], 16) for i in (14, 54, 94))
        pos += 110
        require(0 < namesize <= 4096 and pos+namesize <= len(raw), "bad cpio name")
        name = raw[pos:pos+namesize]
        require(name[-1] == 0 and b"\0" not in name[:-1], "bad cpio string")
        name = name[:-1].decode().removeprefix("./")
        pos = align(pos+namesize, 4)
        if name == "TRAILER!!!":
            require(size == 0 and pos <= len(raw) and not any(raw[pos:]), "bad cpio trailer")
            return files
        require((name == "." and stat.S_ISDIR(mode)) or
                not {"", ".", ".."}.intersection(name.split("/")), "bad cpio path")
        require(pos+size <= len(raw) and name not in files, "short or duplicate cpio entry")
        data = memoryview(raw)[pos:pos+size]
        if hdr[:6] == b"070702":
            require(sum(data) & 0xffffffff == int(hdr[102:], 16), "bad cpio checksum")
        files[name] = mode, data
        pos = align(pos+size, 4)


def check_policy(binary, contexts):
    # A packaging check, not a replacement for the policy compiler or an AVC audit.
    require(binary.startswith(POLICY_MAGIC), "missing SELinux policy header")
    for line in (POLICY / "file.te").read_text().splitlines():
        if line.startswith("type "):
            label = line.split()[1].rstrip(",")
            require(label.encode() in binary, f"missing SELinux type: {label}")
    for line in (POLICY / "genfs_contexts").read_text().splitlines():
        if line.startswith("genfscon "):
            path = line.split()[2]
            require(path.encode() in binary, f"missing sysfs label: {path}")
    rules = {tuple(line.split()) for line in contexts.decode().splitlines()}
    for line in (POLICY / "file_contexts").read_text().splitlines():
        if line and not line.startswith("#"):
            require(tuple(line.split()) in rules, "missing DRM file context")


def check_ramdisk(files):
    def regular(name):
        require(name in files and stat.S_ISREG(files[name][0]), f"wrong or missing {name}")
        return files[name][1]

    for name in CHECK_FILES:
        require(regular(name) == (OVERLAY / name).read_bytes(), f"wrong {name}")
    for name, digest in RESOURCES.items():
        require(hashlib.sha256(regular(name)).hexdigest() == digest, f"wrong {name}")
    check_policy(bytes(regular("sepolicy")), bytes(regular("vendor_file_contexts")))
    for name in ("system/etc/twrp.fstab", "system/bin/fastbootd"):
        require(name not in files, f"unexpected {name}")
    require("init" in files and stat.S_ISLNK(files["init"][0]) and
            files["init"][1] == b"/system/bin/init", "wrong init symlink")
    for name in BINARIES + LIBRARIES:
        elf = regular(name)
        require(len(elf) >= 64 and elf[:7] == b"\x7fELF\x02\x01\x01" and
                elf[18:20] == b"\xb7\0", f"not AArch64 ELF: {name}")
        if name in BINARIES:
            require(files[name][0] & stat.S_IXUSR, f"not executable: {name}")
    require(MARKER.encode() in bytes(regular("system/bin/recovery")), "diagnostic startup missing")
    require("YARP · DIAG".encode() in bytes(regular("system/lib64/libgui2.so")),
            "diagnostic GUI2 missing")
    lines = bytes(regular("prop.default")).decode().splitlines()
    for key, expected in PROPERTIES.items():
        values = {line.split("=", 1)[1] for line in lines if line.startswith(key + "=")}
        require(values == {expected}, f"wrong or missing {key}")


def inspect(image):
    require(PAGE <= len(image) <= LIMIT and image[:8] == b"ANDROID!", "not an alioth boot image")
    ks, rs, _, hs = struct.unpack_from("<4I", image, 8)
    version, = struct.unpack_from("<I", image, 40)
    require(version == 3 and hs == 1580, "expected Android boot header v3")
    cmd = image[44:1580].split(b"\0", 1)[0].decode()
    for expected in CMDLINE:
        prefix = expected.split("=")[0] + "="
        require([arg for arg in cmd.split() if arg.startswith(prefix)] == [expected],
                f"expected exactly one {expected} in recovery cmdline")
    offset = PAGE + align(ks, PAGE)
    require(ks > 0 and rs > 0 and offset+align(rs, PAGE) <= len(image), "truncated boot image")
    digest = hashlib.sha256(image[PAGE:PAGE+ks]).hexdigest()
    require(digest == KERNEL_SHA, "kernel differs from pinned alioth Image")
    compression, raw = unpack(image[offset:offset+rs])
    files = parse_cpio(raw)
    check_ramdisk(files)
    return dict(device="alioth", scope="diagnostic, untested on hardware", header=version,
                bytes=len(image), kernel_sha256=digest, cmdline=cmd, ramdisk_bytes=rs,
                compression=compression, uncompressed_bytes=len(raw),
                diagnostic_patch_sha256=sha(ARTIFACT_INPUTS["diagnostic.patch"]),
                diagnostic_sources=source_hashes(),
                cpio_entries=len(files), boot_sha256=hashlib.sha256(image).hexdigest(),
                hardware_commit=HARDWARE, manifest_commit=MANIFEST)


def source_hashes():
    return {str(src.relative_to(YARP)): sha(src) for src in sorted(YARP.rglob("*")) if src.is_file()}


def check_sources(recovery):
    for path, digest in source_hashes().items():
        require(sha(recovery / path) == digest, f"wrong diagnostic source: {path}")
    for name, digest in RESOURCES.items():
        path = "etc/init.rc" if name.endswith("/init.rc") else "gui2/resources/fonts/" + Path(name).name
        require(sha(recovery / path) == digest, f"pinned recovery source mismatch: {path}")


def inspect_file(image):
    require(image.is_file() and image.stat().st_size <= LIMIT, "invalid or oversize boot image")
    return inspect(image.read_bytes())


def inspect_artifact(folder, commit):
    expected = {"boot.img", "manifest-pinned.xml", "device-commit.txt", "inspection.json", *ARTIFACT_INPUTS}
    sums = folder / "SHA256SUMS"
    require(not sums.is_symlink() and sums.is_file() and sums.stat().st_size <= 4096,
            "missing or invalid checksum file")
    digests = hashes(sums)
    require(set(digests) == expected and
            {p.name for p in folder.iterdir()} == expected | {sums.name},
            "unexpected artifact checksum list or contents")
    for name, digest in digests.items():
        path = folder / name
        size_limit = LIMIT if name == "boot.img" else 16 * 1024 * 1024
        require(not path.is_symlink() and path.is_file() and path.stat().st_size <= size_limit
                and sha(path) == digest,
                f"artifact checksum mismatch: {name}")
    require((folder / "device-commit.txt").read_text().strip() == commit, "wrong device commit")
    for name, source in ARTIFACT_INPUTS.items():
        require(digests[name] == sha(source), f"wrong artifact input: {name}")
    check_pins(folder / "manifest-pinned.xml", all_revisions=True)
    result = inspect_file(folder / "boot.img")
    require(result == json.loads((folder / "inspection.json").read_text()), "stale inspection report")
    return result


def git(*command):
    return subprocess.check_output(["git", "-C", ROOT, *command], text=True).strip()


def main():
    ap = argparse.ArgumentParser()
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("image", nargs="?", type=Path)
    group.add_argument("--sources", type=Path, help="patched bootable/recovery checkout")
    group.add_argument("--artifact", type=Path, help="unpacked artifact for the current clean commit")
    args = ap.parse_args()
    if args.sources:
        return check_sources(args.sources)
    if args.artifact:
        require(not git("status", "--porcelain"), "verify artifacts from a clean checkout")
        report = inspect_artifact(args.artifact, git("rev-parse", "HEAD"))
    else:
        report = inspect_file(args.image)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, EOFError, ET.ParseError, zlib.error, subprocess.SubprocessError) as exc:
        raise SystemExit(f"verification failed: {exc}") from None
