#!/bin/sh
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
stage=$1
root=$2
mode=${3:---dry-run}
case "$root" in /*) : ;; *) printf '%s\n' 'Remote install root must be an absolute path' >&2; exit 1 ;; esac
[ "$root" != / ] || { printf '%s\n' 'Remote install root cannot be /' >&2; exit 1; }
case "$root" in *[!a-zA-Z0-9_./-]*) printf '%s\n' 'Remote install root contains unsupported characters' >&2; exit 1 ;; esac
case "$root" in *'/../'*|*'/..'|*'/./'*|*'/.' ) printf '%s\n' 'Remote install root cannot contain dot segments' >&2; exit 1 ;; esac
[ ! -L "$root" ] || { printf '%s\n' 'Remote install root cannot be a symlink' >&2; exit 1; }
case "$mode" in --apply|--dry-run) : ;; *) printf '%s\n' 'Expected --apply or --dry-run' >&2; exit 2 ;; esac
printf 'Install missing WOL sender and registry under %s; existing differing files are never overwritten.\n' "$root"
[ "$mode" = --apply ] || exit 0
umask 077
mkdir -p "$root"
[ ! -L "$root/devices.d" ] || { printf '%s\n' 'Device profile directory cannot be a symlink' >&2; exit 1; }
for file in wol-sender wol-device; do
  if [ -e "$root/$file" ] || [ -L "$root/$file" ]; then
    [ ! -L "$root/$file" ] && cmp -s "$stage/$file" "$root/$file" || { printf 'Refusing to overwrite %s\n' "$root/$file" >&2; exit 1; }
  fi
done
for file in wol-sender wol-device; do
  [ -e "$root/$file" ] || (set -C; cat "$stage/$file" > "$root/$file")
  chmod 700 "$root/$file"
done
mkdir -p "$root/devices.d"
chmod 700 "$root" "$root/devices.d"
printf '%s\n' 'WOL registry is ready. Existing profiles were not changed.'
