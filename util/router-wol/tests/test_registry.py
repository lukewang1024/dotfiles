"""Exercise persistence, hostile inputs and packet capture parsing without SSH."""

import importlib.util
import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1]


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = dict(os.environ, WOL_ROOT=str(self.root / "wol"), WOL_NET_ROOT=str(self.root / "net"))
        nic = self.root / "net" / "lan0"
        nic.mkdir(parents=True)
        (nic / "flags").write_text("0x1003\n")
        (nic / "type").write_text("1\n")
        (nic / "address").write_text("02:00:00:00:00:02\n")

    def run_registry(self, *args, success=True):
        result = subprocess.run(["dash", str(ASSETS / "wol-device"), *args], env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result

    def test_preview_and_independent_devices(self):
        self.run_registry("add", "desktop", "02-11-22-33-44-55", "lan0")
        self.assertFalse((self.root / "wol").exists())
        self.run_registry("add", "desktop", "02-11-22-33-44-55", "lan0", "--apply")
        first = self.root / "wol/devices.d/desktop.conf"
        original = first.read_bytes(), first.stat().st_mtime_ns
        self.run_registry("add", "desktop", "02:11:22:33:44:55", "lan0", "--apply")
        self.assertEqual((first.read_bytes(), first.stat().st_mtime_ns), original)
        self.run_registry("add", "nas", "04:11:22:33:44:66", "lan0", "--apply")
        self.assertEqual(first.read_bytes(), original[0])
        self.assertIn("nas\t04:11:22:33:44:66\tlan0", self.run_registry("list").stdout)
        self.run_registry("add", "desktop", "06:11:22:33:44:77", "lan0", "--apply", success=False)
        self.assertEqual(first.read_bytes(), original[0])

    def test_invalid_input_and_down_interface(self):
        for name, mac, iface in [
            ("../escape", "02:11:22:33:44:55", "lan0"),
            ("x", "ff:ff:ff:ff:ff:ff", "lan0"),
            ("x", "01:00:00:00:00:01", "lan0"),
            ("x", "00:00:00:00:00:00", "lan0"),
            ("x", "02:11:22:33:44:55", "missing"),
            ("x", "02:11:22:33:44:55", "lan0;id"),
        ]:
            self.run_registry("add", name, mac, iface, "--apply", success=False)
        (self.root / "net/lan0/flags").write_text("0x1002\n")
        self.run_registry("add", "x", "02:11:22:33:44:55", "lan0", "--apply", success=False)

    def test_profile_is_not_executable_and_symlink_is_rejected(self):
        profiles = self.root / "wol/devices.d"
        profiles.mkdir(parents=True)
        marker = self.root / "executed"
        (profiles / "evil.conf").write_text(f"mac=$(touch {marker})\ninterface=lan0\n")
        self.run_registry("wake", "evil", success=False)
        self.assertFalse(marker.exists())
        target = self.root / "target"
        target.write_text("do not overwrite")
        (profiles / "alias.conf").symlink_to(target)
        self.run_registry("add", "alias", "02:11:22:33:44:55", "lan0", "--apply", success=False)
        self.assertEqual(target.read_text(), "do not overwrite")

    def test_wake_dispatch_and_no_shell_interpolation(self):
        self.run_registry("add", "desktop", "02:11:22:33:44:55", "lan0", "--apply")
        binary = self.root / "wol/wol-sender"
        binary.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        binary.chmod(0o700)
        self.assertEqual(self.run_registry("wake", "desktop").stdout, "lan0\n02:11:22:33:44:55\n")
        wrapper = ASSETS.parent / "linux/router-wol"
        result = subprocess.run(["dash", str(wrapper), "--remote-root", "/tmp/wol", "wake", "x;touch /tmp/unwanted"], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Unsafe argument", result.stderr)


class CaptureTests(unittest.TestCase):
    def test_pcap_endianness_and_truncation(self):
        spec = importlib.util.spec_from_file_location("verify", ASSETS / "verify.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for endian in ("<", ">"):
            frame = b"\xff" * 6 + b"\x02" * 6 + b"\x08\x42" + b"\xff" * 102
            header = struct.pack(endian + "IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
            record = struct.pack(endian + "IIII", 0, 0, len(frame), len(frame))
            self.assertEqual(list(module.packets(header + record + frame)), [frame])
            with self.assertRaises(ValueError):
                list(module.packets(header + record + frame[:-1]))


if __name__ == "__main__":
    unittest.main()
