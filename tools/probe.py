#!/usr/bin/env python3
"""Read a fixed set of non-identifying properties from a running diagnostic build."""
import argparse
import json
import re
import stat
import subprocess

from inputs import MARKER, PARTITIONS

KERNEL = "4.19.325-cip136-st20-perf-ga67e83add1fa"
PROTECTED = ("/data", "/metadata", "/mnt/vendor/persist", "/persist")
PANEL = "/sys/class/backlight/panel0-backlight"
BATTERY = "/sys/class/power_supply/battery"


def mounted_paths(mountinfo):
    """Retain only the protected mount points, never paths from the phone."""
    if not mountinfo:
        return None
    found, has_root = set(), False
    for line in mountinfo.splitlines():
        fields = line.split()
        # mountinfo has six required fields, optional tags, then "- fs source options".
        if (len(fields) < 10 or fields[-4] != "-" or not fields[0].isdigit()
                or not fields[1].isdigit() or not re.fullmatch(r"[0-9]+:[0-9]+", fields[2])
                or not fields[3].startswith("/") or not fields[4].startswith("/")):
            return None
        has_root |= fields[4] == "/"
        for path in PROTECTED:
            if fields[4] == path or fields[4].startswith(path + "/"):
                found.add(path)
    return sorted(found) if has_root else None


def probe(read, expected_slot=None):
    if read("get-state") != "recovery":
        raise SystemExit("ADB must report recovery, stopping")
    if read("shell", "cat", "/system/etc/yarp-alioth.id") != MARKER:
        raise SystemExit("wrong recovery marker, stopping")
    if read("shell", "getprop", "ro.product.device") != "alioth":
        raise SystemExit("unexpected product, stopping")
    slot = read("shell", "getprop", "ro.boot.slot_suffix")
    if slot not in ("_a", "_b"):
        raise SystemExit("unknown A/B slot, stopping")
    if expected_slot and slot != "_" + expected_slot:
        raise SystemExit("active slot differs from pre-boot record, stopping")
    if (read("shell", "getprop", "init.svc.recovery") != "running"
            or read("shell", "cat", "/tmp/recovery/yarp-alioth.ready") != MARKER):
        raise SystemExit("diagnostic startup not ready, stopping")

    def sample(*command):
        try:
            return read("shell", *command) or None
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, UnicodeError):
            return None

    def number(*command):
        value = sample(*command)
        return int(value) if value and re.fullmatch(r"[0-9]{1,16}", value) else None

    issues = []
    mounts = mounted_paths(sample("cat", "/proc/self/mountinfo"))
    result = {"marker": MARKER, "slot": slot, "protected_mounts": mounts, "issues": issues}
    if mounts is None or mounts:
        issues.append("mounts unknown" if mounts is None else "unexpected protected mount")
        return result

    for key, expected, command in (
        ("kernel", KERNEL, ("uname", "-r")),
        ("usb", "adb", ("getprop", "sys.usb.state")),
        ("controller", "a600000.dwc3", ("getprop", "sys.usb.controller")),
        ("configfs", "1", ("getprop", "sys.usb.configfs")),
        ("ffs_ready", "1", ("getprop", "sys.usb.ffs.ready")),
    ):
        value = sample(*command)
        result[key] = value if value == expected else ("unexpected" if value else None)
        if value != expected:
            issues.append(f"check {key}")

    result["brightness"] = number("cat", PANEL + "/brightness")
    result["max_brightness"] = number("cat", PANEL + "/max_brightness")
    result["battery_percent"] = number("cat", BATTERY + "/capacity")
    if result["max_brightness"] != 2047 or result["brightness"] is None or result["brightness"] > 2047:
        issues.append("check panel backlight")
    if result["battery_percent"] is None or result["battery_percent"] > 100:
        issues.append("check battery capacity")
    devices = sample("cat", "/proc/bus/input/devices")
    touch = r"^N: Name=.*(?:fts|focaltech|touchscreen)"
    result["touch_input"] = bool(re.search(touch, devices, re.I | re.M)) if devices else None
    if not result["touch_input"]:
        issues.append("check touch input manually")

    result["boot_nodes"] = boot_nodes(sample, number, issues)
    return result


def boot_nodes(sample, number, issues):
    nodes, devices = {}, set()
    for part, expected_size in PARTITIONS.items():
        for suffix in ("_a", "_b"):
            name = part + suffix
            path = "/dev/block/by-name/" + name
            info = sample("toybox", "stat", "-L", "-c", "%f:%t:%T", path)
            nodes[name] = None
            if not info or not re.fullmatch(r"[0-9a-fA-F]{1,8}(:[0-9a-fA-F]{1,8}){2}", info):
                issues.append(f"missing or unreadable {name}")
                continue
            mode, major, minor = (int(field, 16) for field in info.split(":"))
            if not stat.S_ISBLK(mode) or (major, minor) in devices:
                issues.append(f"invalid or duplicate block device {name}")
                continue
            devices.add((major, minor))
            size = number("toybox", "blockdev", "--getsize64", path)
            nodes[name] = {"device": f"{major}:{minor}", "bytes": size}
            if size != expected_size:
                issues.append(f"check {name} size")
    return nodes


def probe_full(read, expected_slot=None):
    """Read-only checks for the complete TWRP build.

    This mode deliberately permits /data and /metadata because storage and
    decryption are part of the full recovery workflow.
    """
    if read("get-state") != "recovery":
        raise SystemExit("ADB must report recovery, stopping")
    if read("shell", "getprop", "ro.product.device") != "alioth":
        raise SystemExit("unexpected product, stopping")
    slot = read("shell", "getprop", "ro.boot.slot_suffix")
    if slot not in ("_a", "_b"):
        raise SystemExit("unknown A/B slot, stopping")
    if expected_slot and slot != "_" + expected_slot:
        raise SystemExit("active slot differs from pre-boot record, stopping")
    if (read("shell", "getprop", "init.svc.recovery") != "running"
            or read("shell", "getprop", "ro.twrp.boot") != "1"
            or "alioth" not in read("shell", "getprop", "ro.twrp.target.devices").split(",")):
        raise SystemExit("full TWRP startup not ready, stopping")

    def sample(*command):
        try:
            return read("shell", *command) or None
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, UnicodeError):
            return None

    def number(*command):
        value = sample(*command)
        return int(value) if value and re.fullmatch(r"[0-9]{1,16}", value) else None

    issues = []
    mounts = mounted_paths(sample("cat", "/proc/self/mountinfo"))
    result = {"mode": "full", "slot": slot, "protected_mounts": mounts, "issues": issues}
    if mounts is None:
        issues.append("mounts unknown")
        return result
    for key, expected, command in (
        ("usb", ("adb", "mtp", "mtp,adb"), ("getprop", "sys.usb.state")),
        ("configfs", "1", ("getprop", "sys.usb.configfs")),
    ):
        value = sample(*command)
        valid = value in expected if isinstance(expected, tuple) else value == expected
        if not valid:
            result[key] = value
            issues.append(f"check {key}")
        else:
            result[key] = value
    result["controller"] = sample("getprop", "sys.usb.controller")
    result["kernel"] = sample("uname", "-r")
    result["brightness"] = number("cat", PANEL + "/brightness")
    result["max_brightness"] = number("cat", PANEL + "/max_brightness")
    result["battery_percent"] = number("cat", BATTERY + "/capacity")
    if result["max_brightness"] != 2047 or result["brightness"] is None or result["brightness"] > 2047:
        issues.append("check panel backlight")
    if result["battery_percent"] is None or result["battery_percent"] > 100:
        issues.append("check battery capacity")
    devices = sample("cat", "/proc/bus/input/devices")
    touch = r"^N: Name=.*(?:fts|focaltech|touchscreen)"
    result["touch_input"] = bool(re.search(touch, devices, re.I | re.M)) if devices else None
    if not result["touch_input"]:
        issues.append("check touch input manually")
    result["boot_nodes"] = boot_nodes(sample, number, issues)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial", required=True, help="exact adb device serial, never logged")
    parser.add_argument("--expected-slot", choices=("a", "b"), help="slot recorded before boot")
    parser.add_argument("--full", action="store_true", help="probe the complete TWRP build")
    args = parser.parse_args()
    if not args.serial.strip():
        parser.error("an explicit serial is required")

    def adb(*command):
        return subprocess.run(["adb", "-s", args.serial, *command], timeout=10, check=True,
                              capture_output=True, text=True).stdout.strip()

    try:
        report = probe_full(adb, args.expected_slot) if args.full else probe(adb, args.expected_slot)
        print(json.dumps(report, indent=2))
        if report["issues"]:
            raise SystemExit(1)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise SystemExit("ADB failed during identity checks. Stop and inspect locally.") from None
