#!/bin/sh
# Read-only Linux and WOL capability summary; never prints configuration files.
set -u
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
section() { printf '\n[%s]\n' "$1"; }
section system
uname -srm
if [ -r /etc/os-release ]; then sed -n '/^NAME=/p; /^VERSION_ID=/p' /etc/os-release; fi
section interfaces
if command -v ip >/dev/null 2>&1; then
  ip link show
else
  for interface in /sys/class/net/*; do
    [ -e "$interface" ] || continue
    printf '%s: ' "${interface##*/}"
    [ ! -r "$interface/address" ] || cat "$interface/address"
  done
fi
section available-tools
for cmd in ip tcpdump; do
  if command -v "$cmd" >/dev/null 2>&1; then printf '%s: %s\n' "$cmd" "$(command -v "$cmd")"; else printf '%s: unavailable\n' "$cmd"; fi
done
section storage
df -h "${HOME:-/root}" 2>/dev/null || :
