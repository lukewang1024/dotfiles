#!/bin/sh
# One-line POSIX bootstrap: get a clean dotfiles checkout, then run its init.
set -eu

fail() { printf '%s\n' "$*" >&2; exit 1; }
run_privileged() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    fail 'Administrator privileges are required to install Git.'
  fi
}
install_git() {
  if [ -n "${TERMUX_VERSION:-}" ] || [ "${PREFIX:-}" = /data/data/com.termux/files/usr ]; then
    command -v pkg >/dev/null 2>&1 || fail 'Termux package manager is unavailable.'
    pkg install -y git ca-certificates
    return
  fi
  case "$(uname -s)" in
    Darwin)
      bootstrap_brew=
      if command -v brew >/dev/null 2>&1; then
        bootstrap_brew=$(command -v brew)
      else
        for candidate in /opt/homebrew/bin/brew /usr/local/bin/brew; do
          if [ -x "$candidate" ]; then bootstrap_brew=$candidate; break; fi
        done
      fi
      if [ -n "$bootstrap_brew" ]; then
        "$bootstrap_brew" install git
      elif command -v xcode-select >/dev/null 2>&1; then
        if ! xcode-select -p >/dev/null 2>&1; then xcode-select --install || :; fi
        fail 'Finish installing Xcode Command Line Tools, then rerun this command.'
      else
        fail 'Install Git or Xcode Command Line Tools, then rerun this command.'
      fi
      ;;
    CYGWIN*)
      fail 'Install the Cygwin Git package with Cygwin Setup, then rerun this command.'
      ;;
    Linux*)
      case "$(uname -r)" in
        *-ish*)
          command -v apk >/dev/null 2>&1 || fail 'The iSH apk package manager is unavailable.'
          run_privileged apk add --no-cache git ca-certificates
          ;;
        *)
          if command -v apt-get >/dev/null 2>&1; then
            run_privileged apt-get update
            run_privileged apt-get install -y git ca-certificates
          elif command -v pacman >/dev/null 2>&1; then
            run_privileged pacman -Sy --needed --noconfirm git ca-certificates
          elif command -v apk >/dev/null 2>&1; then
            run_privileged apk add --no-cache git ca-certificates
          elif command -v dnf >/dev/null 2>&1; then
            run_privileged dnf install -y git ca-certificates
          elif command -v yum >/dev/null 2>&1; then
            run_privileged yum install -y git ca-certificates
          elif command -v zypper >/dev/null 2>&1; then
            run_privileged zypper --non-interactive install git ca-certificates
          else
            fail 'No supported Linux package manager was found. Install Git, then rerun this command.'
          fi
          ;;
      esac
      ;;
    *)
      fail "Unsupported operating system: $(uname -s). Install Git, then rerun this command."
      ;;
  esac
}

mode=core
if [ "$#" -gt 0 ]; then mode=$1; shift; fi
case "$mode" in
  -h|--help)
    printf '%s\n' 'Usage: bootstrap.sh [mode [options]]' 'Default mode: core' 'Example: curl -fsSL URL | sh -s --'
    exit 0
    ;;
esac

if ! command -v git >/dev/null 2>&1 || ! git --version >/dev/null 2>&1; then
  printf '%s\n' 'Preparing Git...'
  install_git
fi
command -v git >/dev/null 2>&1 && git --version >/dev/null 2>&1 || fail 'Git is still unavailable after setup.'

home=${HOME:?HOME must be set}
config_root=${XDG_CONFIG_HOME:-$home/.config}
case "$config_root" in /*) : ;; *) fail 'XDG_CONFIG_HOME must be an absolute path.' ;; esac
repo_dir=$config_root/dotfiles
repo_url=${DOTFILES_REPOSITORY:-https://github.com/lukewang1024/dotfiles}
branch=${DOTFILES_BRANCH:-main}

normalize_url() {
  normalized=$1
  case "$normalized" in *.git) normalized=${normalized%.git} ;; esac
  printf '%s' "$normalized"
}
if [ -e "$repo_dir" ] || [ -L "$repo_dir" ]; then
  [ ! -L "$repo_dir" ] || fail "Refusing to use a symlink at $repo_dir."
  git -C "$repo_dir" rev-parse --is-inside-work-tree >/dev/null 2>&1 || fail "The dotfiles path exists but is not a Git checkout: $repo_dir"
  current_url=$(git -C "$repo_dir" remote get-url origin) || fail 'The existing dotfiles checkout has no origin remote.'
  [ "$(normalize_url "$current_url")" = "$(normalize_url "$repo_url")" ] || fail "The existing dotfiles checkout has a different origin: $current_url"
  current_branch=$(git -C "$repo_dir" branch --show-current)
  [ "$current_branch" = "$branch" ] || fail "The existing checkout is on branch $current_branch; expected $branch."
  [ -z "$(git -C "$repo_dir" status --porcelain)" ] || fail 'The existing dotfiles checkout has local changes. Commit or stash them, then rerun this command.'
  git -C "$repo_dir" pull --ff-only origin "$branch"
else
  mkdir -p "$config_root"
  git clone --branch "$branch" --single-branch "$repo_url" "$repo_dir"
fi

printf 'Using dotfiles checkout at %s\n' "$repo_dir"
printf 'Running init mode: %s\n' "$mode"
if [ -r /dev/tty ]; then
  exec "$repo_dir/init" "$mode" "$@" </dev/tty
fi
exec "$repo_dir/init" "$mode" "$@"
