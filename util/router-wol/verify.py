"""Capture one matching WOL packet. This verifies sending, never physical wake."""

import os
import re
import select
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def packets(raw):
    endian = {b"\xd4\xc3\xb2\xa1": "<", b"\xa1\xb2\xc3\xd4": ">"}.get(raw[:4])
    if not endian or len(raw) < 24:
        raise ValueError("Missing classic pcap header")
    if struct.unpack_from(endian + "I", raw, 20)[0] != 1:
        raise ValueError("Expected Ethernet capture")
    offset = 24
    while offset + 16 <= len(raw):
        size = struct.unpack_from(endian + "I", raw, offset + 8)[0]
        offset += 16
        if offset + size > len(raw):
            raise ValueError("Truncated capture")
        yield raw[offset : offset + size]
        offset += size


def main():
    host, port, remote_root, name, mac, iface, output_dir = sys.argv[1:]
    if not re.fullmatch(r"[a-z0-9_-]{1,48}", name):
        raise ValueError("Invalid device name")
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,15}", iface):
        raise ValueError("Invalid capture interface")
    if not re.fullmatch(r"/[A-Za-z0-9_./-]+", remote_root) or "/../" in remote_root or remote_root.endswith("/.."):
        raise ValueError("Invalid remote root")
    target = bytes.fromhex(mac.replace(":", ""))
    if len(target) != 6:
        raise ValueError("Invalid MAC")
    base = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-p", port, host]
    filter_text = (
        f"ether proto 0x0842 and ether[20:4]=0x{target[:4].hex()} "
        f"and ether[24:2]=0x{target[4:].hex()}"
    )
    command = f"tcpdump -U -nn -i {iface} -c 1 -w - '{filter_text}'"
    fd, path = tempfile.mkstemp(prefix=f"wol-{name}-", suffix=".pcap", dir=output_dir)
    with os.fdopen(fd, "wb") as output:
        cap = subprocess.Popen(base + [command], stdout=output, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                ready, _, _ = select.select([cap.stderr], [], [], 1)
                if ready:
                    line = cap.stderr.readline()
                    if b"listening on" in line:
                        break
                    if not line:
                        raise RuntimeError("tcpdump could not start")
            else:
                raise TimeoutError("Capture did not become ready")
            subprocess.run(base + [f"WOL_ROOT={remote_root} {remote_root}/wol-device wake {name}"], check=True, timeout=10)
            cap.communicate(timeout=15)
            if cap.returncode:
                raise RuntimeError(f"Capture failed ({cap.returncode})")
        finally:
            if cap.poll() is None:
                cap.kill()
                cap.communicate()
    magic = b"\xff" * 6 + target * 16
    if not any(frame[:6] == b"\xff" * 6 and frame[12:14] == b"\x08\x42" and frame[14:116] == magic for frame in packets(Path(path).read_bytes())):
        raise RuntimeError("No correct target magic packet captured")
    print(f"PASS: captured the expected magic packet on {iface}: {path}")
    print("This verifies packet delivery only; it does not suspend or wake the target device.")


if __name__ == "__main__":
    main()
