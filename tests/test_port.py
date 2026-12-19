import gzip
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import inputs
import probe
import verify


def pinned_manifest():
    manifest = ET.Element("manifest")
    for pin in inputs.pins():
        ET.SubElement(manifest, "project", pin.attrib)
    return manifest


def cpio(entries):
    buf = bytearray()
    for n, (name, data) in enumerate([*entries.items(), ("TRAILER!!!", b"")]):
        key = name.encode() + b"\0"
        mode = 0o120777 if name == "init" else 0o100755
        fields = [n, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(key), 0]
        buf.extend(b"070701" + "".join(f"{v:08x}" for v in fields).encode())
        for chunk in (key, data):
            buf.extend(chunk)
            buf.extend(b"\0" * (-len(buf) % 4))
    return bytes(buf)


def payload():
    files = {key: (verify.OVERLAY / key).read_bytes() for key in verify.CHECK_FILES}
    files["init"] = b"/system/bin/init"
    files["vendor_file_contexts"] = (verify.POLICY / "file_contexts").read_bytes()
    files["sepolicy"] = verify.POLICY_MAGIC + b"\0".join(
        (verify.POLICY / name).read_bytes() for name in ("file.te", "genfs_contexts"))
    files["prop.default"] = "".join(f"{k}={v}\n" for k, v in verify.PROPERTIES.items()).encode()
    for name in verify.RESOURCES:
        files[name] = name.encode()
    elf = b"\x7fELF\x02\x01\x01" + bytes(11) + b"\xb7\0" + bytes(44)
    for name in verify.BINARIES + verify.LIBRARIES:
        files[name] = elf
    files["system/bin/recovery"] += probe.MARKER.encode()
    files["system/lib64/libgui2.so"] += "YARP · DIAG".encode()
    return files


def fake(kernel, files, compress=gzip.compress):
    ramdisk = compress(cpio(files))
    out = bytearray(4096)
    struct.pack_into("<8s4I16xI", out, 0, b"ANDROID!", len(kernel), len(ramdisk), 0, 1580, 3)
    cmdline = " ".join(verify.CMDLINE).encode()
    out[44:44+len(cmdline)] = cmdline
    for part in (kernel, ramdisk):
        out.extend(part)
        out.extend(b"\0" * (-len(out) % 4096))
    return out


class ImageTests(unittest.TestCase):
    def setUp(self):
        self.kernel = b"fixture" * 900
        self.enterContext(patch.multiple(
            verify, KERNEL_SHA=hashlib.sha256(self.kernel).hexdigest(),
            RESOURCES={name: hashlib.sha256(name.encode()).hexdigest() for name in verify.RESOURCES},
        ))

    def test_v3(self):
        result = verify.inspect(fake(self.kernel, payload()))
        self.assertEqual(result["header"], 3)
        self.assertEqual(result["compression"], "gzip")
        self.assertEqual(verify.inspect(fake(self.kernel, payload(), bytes))["compression"], "newc")

    @unittest.skipUnless(shutil.which("lz4"), "lz4 not installed")
    def test_lz4(self):
        for flags in (["-l"], []):
            def compress(buf):
                return subprocess.check_output(["lz4", *flags, "-c"], input=buf)
            self.assertEqual(verify.inspect(fake(self.kernel, payload(), compress))["compression"], "lz4")

    def test_header_and_payload_corruption(self):
        for index in (0, 20, 40, 44, 4096):
            with self.subTest(index=index):
                image = fake(self.kernel, payload())
                image[index] ^= 1
                with self.assertRaises(ValueError):
                    verify.inspect(image)
        with self.assertRaises(ValueError):
            verify.inspect(fake(self.kernel, payload())[:-4096])
        image = fake(self.kernel, payload())
        end = image.index(0, 44)
        image[end:end+15] = b" twrpfastboot=0"
        with self.assertRaisesRegex(ValueError, "twrpfastboot"):
            verify.inspect(image)
        with patch.object(verify, "MAX_RAMDISK", 64), self.assertRaisesRegex(ValueError, "oversize"):
            verify.inspect(fake(self.kernel, payload()))

    def test_wrong_device_or_binary(self):
        files = payload()
        for key in files:
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify.inspect(fake(self.kernel, {k: v for k, v in files.items() if k != key}))
        for name, data in (("init", b"/wrong/init"), ("system/bin/recovery", b"incorrect ELF"),
                           ("system/bin/recovery", files["system/bin/init"]),
                           ("system/lib64/libgui2.so", files["system/bin/adbd"]),
                           ("prop.default", files["prop.default"] + b"ro.debuggable=0\n"),
                           ("system/etc/init/hw/init.rc", b"service fastbootd"),
                           ("sepolicy", verify.POLICY_MAGIC), ("vendor_file_contexts", b""),
                           ("res/fonts/wqy-microhei.ttf", b"bad font"),
                           ("system/etc/twrp.fstab", b"extra"), ("system/bin/fastbootd", b"extra")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                verify.inspect(fake(self.kernel, {**files, name: data}))

    def test_bad_cpio(self):
        for raw in (b"", cpio({"../oops": b"x"}), cpio({}) + b"bad", cpio({"/init": b"x"}),
                    cpio({"a//b": b"x"}), cpio({"x": b"x", "./x": b"x"}),
                    cpio({"x": b"x"}).replace(b"070701", b"070702", 1)):
            with self.assertRaises(ValueError):
                verify.parse_cpio(raw)

    def test_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name, source in verify.ARTIFACT_INPUTS.items():
                shutil.copy(source, folder / name)
            commit = "a" * 40
            (folder / "device-commit.txt").write_text(commit + "\n")
            image = fake(self.kernel, payload())
            (folder / "boot.img").write_bytes(image)
            report = folder / "inspection.json"
            report.write_text(json.dumps(verify.inspect(image)))
            ET.ElementTree(pinned_manifest()).write(folder / "manifest-pinned.xml")
            sums = folder / "SHA256SUMS"

            def update_checksums():
                sums.write_text("".join(f"{inputs.sha(p)}  {p.name}\n"
                                        for p in folder.iterdir() if p != sums))

            update_checksums()
            self.assertEqual(verify.inspect_artifact(folder, commit)["device"], "alioth")
            original = sums.read_text()
            sums.write_text(original + original.splitlines(keepends=True)[0])
            with self.assertRaisesRegex(ValueError, "duplicate checksum"):
                verify.inspect_artifact(folder, commit)
            update_checksums()
            extra = folder / "unexpected.img"
            extra.touch()
            with self.assertRaisesRegex(ValueError, "unexpected artifact"):
                verify.inspect_artifact(folder, commit)
            extra.unlink()
            boot = folder / "boot.img"
            boot.unlink()
            boot.symlink_to(report)
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                verify.inspect_artifact(folder, commit)
            boot.unlink()
            boot.write_bytes(image)
            with self.assertRaisesRegex(ValueError, "device commit"):
                verify.inspect_artifact(folder, "b" * 40)
            report.write_text("{}")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                verify.inspect_artifact(folder, commit)
            update_checksums()
            with self.assertRaisesRegex(ValueError, "stale inspection"):
                verify.inspect_artifact(folder, commit)


class PortTests(unittest.TestCase):
    def test_config(self):
        board = (ROOT / "BoardConfig.mk").read_text().splitlines()
        for key in ["BOARD_BOOT_HEADER_VERSION := 3", "BOARD_USES_RECOVERY_AS_BOOT := true",
                    "TARGET_OTA_ASSERT_DEVICE := alioth", "TW_SKIP_ADDITIONAL_FSTAB := true",
                    "TW_DEFAULT_LANGUAGE := zh_CN", "TW_EXCLUDE_MTP := true",
                    "TW_EXCLUDE_DEFAULT_USB_INIT := true", "TW_NO_FLASH_CURRENT_TWRP := true",
                    "TW_NO_REBOOT_RECOVERY := true", "TW_MAX_BRIGHTNESS := 2047"]:
            self.assertIn(key, board)
        self.assertFalse(any("--cmdline" in s for s in board if not s.startswith("#")))
        images = ("BOOTIMAGE", "VENDOR_BOOTIMAGE", "DTBOIMG")
        for key, size in zip(images, inputs.PARTITIONS.values(), strict=True):
            self.assertIn(f"BOARD_{key}_PARTITION_SIZE := {size}", board)
        target = (ROOT / "AndroidProducts.mk").read_text().split()[-1]
        self.assertIn(f"lunch {target} && m -j1 bootimage", (ROOT / "ci/build.sh").read_text())
        cfg = verify.OVERLAY / "system/etc"
        for name in ("recovery.fstab", "twrp.flags"):
            rows = [s.split() for s in (cfg / name).read_text().splitlines()
                    if s.strip() and not s.startswith("#")]
            for row, part in zip(rows, inputs.PARTITIONS, strict=True):
                device = "/dev/block/by-name/" + part
                if name == "recovery.fstab":
                    self.assertEqual(row, [device, "/" + part, "emmc", "defaults", "slotselect"])
                else:
                    self.assertEqual(row, ["/" + part, "emmc", device,
                                           "flags=slotselect;flashimg=0;canbewiped=0;wipeingui=0;backup=0"])

    def test_lock(self):
        items = inputs.pins()
        self.assertEqual({i.get("path") for i in items},
                         {"external/lvgl", "build/make", "build/soong", "system/core", "system/sepolicy",
                          "vendor/twrp", "bootable/recovery"})
        for item in items:
            self.assertRegex(item.get("revision"), r"^[a-f0-9]{40}$")
        self.assertEqual(set(inputs.hashes(ROOT / "prebuilt/SHA256SUMS")),
                         {"Image", "dtbs/alioth.dtb", "dtbo.img"})

    def test_recovery_policy(self):
        self.assertIn("BOARD_VENDOR_SEPOLICY_DIRS += $(DEVICE_PATH)/sepolicy/recovery",
                      (ROOT / "BoardConfig.mk").read_text().splitlines())
        policy = (verify.POLICY / "recovery.te").read_text()
        self.assertIn("recovery_only(`", policy)
        self.assertIn("allow recovery vendor_alioth_diag_drm_device:chr_file", policy)
        self.assertIn("allow recovery vendor_alioth_diag_backlight:file", policy)
        self.assertIn("allow init vendor_alioth_diag_usb_mode:file", policy)
        self.assertNotIn("permissive ", policy)
        self.assertNotIn(" sysfs:file", policy)
        self.assertNotIn(":blk_file", policy)

    def test_bad_hardware_input(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Image"
            path.write_bytes(b"wrong")
            with self.assertRaises(SystemExit):
                inputs.fetch(path, verify.KERNEL_SHA, "unused", True)

    def test_wrong_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = pinned_manifest()
            manifest[0].set("revision", "0" * 40)
            path = Path(tmp) / "manifest.xml"
            ET.ElementTree(manifest).write(path)
            with self.assertRaisesRegex(SystemExit, "wrong manifest revision"):
                inputs.check_pins(path)

    def test_full_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.xml"
            manifest = pinned_manifest()
            project = ET.SubElement(manifest, "project", {"name": "other", "revision": "main"})
            ET.ElementTree(manifest).write(path)
            inputs.check_pins(path)
            with self.assertRaisesRegex(SystemExit, "unresolved manifest"):
                inputs.check_pins(path, all_revisions=True)
            project.set("revision", "c" * 40)
            ET.SubElement(manifest, "project", project.attrib)
            ET.ElementTree(manifest).write(path)
            with self.assertRaisesRegex(SystemExit, "duplicate manifest"):
                inputs.check_pins(path, all_revisions=True)

    def test_no_full_sync_in_checkout(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            link = Path(tmp) / "checkout"
            link.symlink_to(ROOT, target_is_directory=True)
            work = link / "invalid"
            process = subprocess.run(["bash", "ci/build.sh", work], cwd=ROOT, capture_output=True)
            self.assertEqual(process.returncode, 2)
            self.assertFalse(work.exists())


class ProbeTests(unittest.TestCase):
    expected = ["recovery", probe.MARKER, "alioth", "_b", "running", probe.MARKER]
    mounts = ("25 1 0:1 / / rw shared:1 - rootfs rootfs rw\n"
              "26 19 0:23 / /tmp rw,nosuid - tmpfs tmpfs rw")

    def test_adb_gate(self):
        for index in range(len(self.expected)):
            iterator = iter(self.expected[:index] + ["wrong"])
            with self.assertRaises(SystemExit):
                probe.probe(lambda *args: next(iterator))
        iterator = iter(self.expected[:4])
        with self.assertRaisesRegex(SystemExit, "pre-boot"):
            probe.probe(lambda *args: next(iterator), "a")

    def simulate(self, overrides=None):
        expected = iter(self.expected)
        values = {"/proc/self/mountinfo": self.mounts, "-r": probe.KERNEL,
                  "sys.usb.state": "adb", "sys.usb.controller": "a600000.dwc3",
                  "sys.usb.configfs": "1", "sys.usb.ffs.ready": "1",
                  probe.PANEL + "/max_brightness": "2047", probe.PANEL + "/brightness": "600",
                  probe.BATTERY + "/capacity": "81",
                  "/proc/bus/input/devices": 'N: Name="fts_ts"\nU: Uniq=private-serial'}
        values.update(overrides or {})
        devices = iter(range(6))

        def mock(*args):
            if args != ("get-state",):
                self.assertEqual(args[0], "shell")
                self.assertIn(args[1], ("cat", "getprop", "toybox", "uname"))
            value = next(expected, None)
            if value is not None:
                return value
            if args[1] == "toybox":
                part = Path(args[-1]).name
                if args[2] == "stat":
                    self.assertEqual(args[3:-1], ("-L", "-c", "%f:%t:%T"))
                    return values.get(part, f"61b0:8:{next(devices)}")
                self.assertEqual(args[2:-1], ("blockdev", "--getsize64"))
                return str(probe.PARTITIONS[part[:-2]])
            if values[args[-1]] is None:
                raise subprocess.TimeoutExpired("adb", 10)
            return values[args[-1]]
        return probe.probe(mock, "b")

    def test_read_only(self):
        data = self.simulate()
        self.assertEqual(data["slot"], "_b")
        self.assertEqual(len(data["boot_nodes"]), 6)
        self.assertEqual(data["issues"], [])
        self.assertNotIn("private-serial", json.dumps(data))

    def test_mounted_or_unknown(self):
        for value in (None, "invalid", self.mounts.splitlines()[-1],
                      self.mounts.replace("0:23", "0-23"), self.mounts + " extra",
                      self.mounts.replace("/tmp", "/data/media/secret"),
                      self.mounts.replace("/tmp", "/mnt/vendor/persist"),
                      self.mounts.replace("/tmp", "/metadata")):
            report = self.simulate({"/proc/self/mountinfo": value})
            self.assertTrue(report["issues"])
            self.assertNotIn("boot_nodes", report)
            self.assertNotIn("secret", json.dumps(report))

    def test_missing_or_duplicate(self):
        report = self.simulate({"boot_b": "61b0:8:0", "dtbo_a": "81a4:8:4", "-r": None})
        self.assertEqual(len(report["issues"]), 3)
        self.assertIsNone(report["kernel"])
        self.assertIsNone(report["boot_nodes"]["boot_b"])


if __name__ == "__main__":
    unittest.main()
