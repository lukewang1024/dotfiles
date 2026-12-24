# Remote Linux Wake-on-LAN

`router-wol` manages Wake-on-LAN devices on any Linux router or host reachable over SSH. It stores each device as a small data profile and sends a raw Ethernet Magic Packet through the selected interface.

The remote account must be able to inspect network interfaces and send raw Ethernet packets. Run the commands as root, or grant the installed `wol-sender` the required `CAP_NET_RAW` capability. Use a persistent remote directory for `--remote-root` if profiles must survive reboots.

## Install

Run from Linux or WSL with Go installed. The installer detects the remote Linux architecture and cross-compiles the sender locally.

```sh
mkdir -p "$HOME/.local/bin"
ln -s "$PWD/util/linux/router-wol" "$HOME/.local/bin/router-wol"
router-wol --host router install
router-wol --host router install --apply
```

The default SSH target is `router`, which may be an alias in `~/.ssh/config`. The default remote directory is `$HOME/.local/share/router-wol`; override it with `--remote-root /path/to/router-wol`.

Installation refuses to replace files that differ from the bundled versions. It installs `wol-sender`, `wol-device`, and a private `devices.d` directory. It does not change SSH, firewall, network, or startup settings.

## Manage devices

```sh
router-wol --host router probe
router-wol --host router list
router-wol --host router add office-pc 02:11:22:33:44:55 enp2s0
router-wol --host router add office-pc 02:11:22:33:44:55 enp2s0 --apply
router-wol --host router wake office-pc
```

Replace the example MAC and interface with values for the target device and remote Linux host. `add` previews by default. `--apply` writes the profile. Repeating an identical registration is safe; different values for an existing name are rejected.

Profiles contain only a unicast MAC address and an interface name. They are parsed as data, never executed as shell code. Invalid addresses, invalid interface names, symlinks, and path traversal are rejected.

## Verify packet delivery

```sh
router-wol --host router verify office-pc
```

`verify` requires remote `tcpdump` and packet-capture privileges. It captures one packet and checks the Ethernet broadcast destination, WOL EtherType, and full repeated target MAC payload. Captures are stored under `${XDG_STATE_HOME:-$HOME/.local/state}/router-wol` with private permissions. This verifies packet delivery; the tool never suspends or wakes the target device.

`probe` prints Linux version, interface link details, and availability of required tools. It does not print router configuration files, credentials, or device profiles.

## Tests

```sh
python3 -m unittest discover -s util/router-wol/tests -v
/bin/sh -n util/linux/router-wol
/bin/sh -n util/router-wol/wol-device
/bin/sh -n util/router-wol/probe.sh
/bin/sh -n util/router-wol/install-wol.sh
```

The tests cover input validation, profile persistence, symlink rejection, safe command dispatch, and pcap parsing.
