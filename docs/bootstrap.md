# Shared bootstrap implementation

All eight platform flows now run Python 3.10+ standard-library code. The old
`bootstrap/*.sh` modules and separate PowerShell provisioning implementation
have been removed. Installed utilities under `util/` and upstream installers
retain their native interpreters.

## Source map

| Source | Responsibility |
| --- | --- |
| `bootstrap.sh` | POSIX one-line bootstrap; prepare Git, clone/update the checkout, and default to `core` |
| `init`, `init.ps1` | Locate source/Python, prepare a runtime if needed, forward argv and exit status; POSIX `init` also routes native SSH commands |
| `bootstrap/main.py` | Shared executable entry |
| `bootstrap/dotfiles/cli.py` | Modes, platform detection/override, category selection |
| `bootstrap/dotfiles/engine.py` | Task progress, log capture, process exit codes, filesystem operations, dry runs |
| `bootstrap/dotfiles/tasks.py` | Common environment, shells, editors, language tools, configuration |
| `bootstrap/dotfiles/platforms.py` | Native packages/settings, Termux and Machine Fabric integration |
| `bootstrap/dotfiles/ish.py` | iSH Alpine clients and the portable subset of shared configuration |
| `bootstrap/dotfiles/maintenance.py` | Kerberos, XDG migration, standalone task compositions |
| `bootstrap/dotfiles/packages.jsonc` | Package groups and descriptions extracted from previous shell/PowerShell arrays |
| `bootstrap/dotfiles/links.json` | Previous declarative links |
| `bootstrap/dotfiles/macos-defaults.json` | macOS preference command arguments |

Old module names remain accepted by `run` for common maintenance commands:

```sh
./init run pkg install_pip_packages core
./init run macos-defaults better_macos_defaults
./init --list-tasks
```

`run` selects registered Python tasks. Arbitrary shell expressions and private
shell helpers are no longer an API. Module names identify the legacy namespace;
platform-specific module names must match the current platform.

## Adding behavior

Register a task with `@task()`, call children with `c.task(name, ...)`, and execute
commands with `c.command(*argv)`. Arguments are passed as data without shell
interpolation. Use `c.link`, `c.write`, `c.download`, and other context methods so
plans and actual runs have the same operation boundaries. Keep terminal output,
stream redirection, and process handling in the engine.

`c.command` checks exit status by default. For an intentionally optional action,
use `check=False` and handle its return value explicitly. Use `Skip` for a step
that does not apply. An unhandled failure stops the run; the summary and JSON
record the failing child and category. Interactive commands must explicitly use
`interactive=True`; their terminal interaction is not captured. Homebrew cask
installs use this mode because package installers can request sudo authentication.
Captured sudo commands retain the controlling terminal's session so they can
reuse the credentials established by interactive authentication.

macOS personalization preferences are optional: each rejected write prints a
`Preference not applied` note and records `SKIP` in `results.json`, while the
remaining preferences continue. Protected settings may require terminal privacy
permissions or manual changes in System Settings. Package installation and
required setup commands still fail the run on error. LaunchServices maintenance
uses garbage collection and app registration refresh; the removed `-kill` option
is no longer used.

A dry run skips effects, including command execution and network access. It
still reads local configuration and evaluates conditions, so a plan is an
inspection of the current environment, not a promise of successful provisioning.

## Deliberate migration changes

- One progress renderer, log format, task runner, and command boundary on all OSes.
- Every run writes `output.log` and UTF-8 `results.json`; required failures stop
  later categories instead of allowing a later successful command to mask them.
- Windows gains configuration-only `basic` and `sync`, uses the actual checkout location,
  and supports the same inspection flags and named tasks as Unix.
- Python is the shared runtime. Unix launchers reuse 3.10+ when available and
  otherwise prepare the latest managed Python with uv. iSH installs Alpine x86 Python with `apk`, like Termux uses
  its native package manager. Windows first installs
  Scoop and uses Scoop-managed Python for provisioning (the latest available
  on first install). Inspection
  does not install a runtime. A standalone Windows launcher can install Git
  through Scoop before retrieving the checkout. Cygwin requires a Cygwin-native
  Python installation.
- When running on Homebrew Python, child commands retain its formula through
  `HOMEBREW_NO_CLEANUP_FORMULAE` for this run (preserving existing exclusions).
  Upgrades can proceed, but cleanup cannot delete the running interpreter's
  standard library. A later ordinary Homebrew cleanup can remove the old keg.
- Existing backup files are retained; replacements get a unique backup name.
- SSH uses a private regular `~/.ssh/config` entrypoint on Unix and Windows.
  Bootstrap places its managed Include block at the end while preserving third-party
  additions and existing local content. It backs up legacy symlinks before
  replacing them, so CloudIDE and similar tools can no longer write through to
  the repository. Existing `~/.ssh/config.local` contents are merged into the
  entrypoint, then the old file is backed up; it is no longer created or included.
  Put local hosts and overrides before the shared `config/ssh/config` Include,
  since SSH uses the first value. One `Host *` before the Include resets the
  scope of preceding Host/Match blocks; no trailing reset is needed at EOF.
  The legacy link inventory is retained, but SSH entries dispatch to this setup.
  To migrate or refresh just SSH, run `./init run shell ssh_setup`.
- SSH client key generation is a separate `./init ssh-keys` task on every
  platform. It preserves existing pairs and creates missing Ed25519 and RSA
  3072-bit pairs through interactive `ssh-keygen` prompts. Passphrases stay out
  of command arguments and logs. This replaces Termux core's previous automatic
  unencrypted Ed25519 generation; SSH services still start during core setup.
- Linux inotify settings use a dedicated sysctl drop-in with 524288 watched
  paths and 1024 instances per user, covering concurrent agents and dev servers.
  The task loads only that drop-in. macOS Launchpad reset
  uses its reset preference instead of deleting system cache trees.
- XDG migration is implemented in Python. `util/dotfiles/migrate-xdg` is only a
  compatibility launcher. Interrupted migrations retain the compatibility link.

## Winc desktop editor

The GUI core tier installs [Winc](https://github.com/DEEIX-AI/Winc) through
Homebrew Cask on macOS, WinGet on Windows and pacman where available on Arch.
Debian and Ubuntu use the official amd64 or arm64 release, cached under
`$XDG_CACHE_HOME/dotfiles` and verified against its pinned SHA-256 before
installation. Update `WINC_VERSION` and both `WINC_DEBS` digests together.
Older dpkg builds without zstd support skip Winc. To retry just this step,
run `./init run debian install_debian_winc`. CLI-only installs keep their
existing editors and no file associations are changed by the bootstrap.

## WSL behavior

WSL keeps its Linux distribution identity for package selection: Debian uses
APT and Arch uses pacman/AUR. WSL is detected separately from the kernel release
or WSL environment markers. Its `core` mode runs only `cli_core`; `all` runs
the CLI tiers and skips GUI tiers. An explicit `gui` mode remains available for
WSLg. The default WSL core also skips desktop application configuration links.
On Windows, `setup-wsl.ps1` installs or prepares a WSL distribution, clones the
checkout inside the Linux user's XDG config directory, and runs `init core`.

Inspect WSL plans from another Linux host with:

```sh
./init --dry-run --json --platform debian --wsl core
./init --dry-run --json --platform arch --wsl all
./init --dry-run --json --platform debian --no-wsl core
```

The preserved package and link inventory is checked against
`tests/fixtures/bootstrap-inventory.json`, updated through upstream `768c9bf`.
The migration includes the newer Hyper Linux dependencies/links and macOS
Rectangle shortcut migration. This verifies data preservation;
external package availability and installer behavior still need platform testing.

## Verification

```sh
python3 -B -m unittest discover -s tests -v
/bin/sh -n init
/bin/sh -n util/dotfiles/migrate-xdg
./init --dry-run --json --platform macos all
```

On Windows, run the same suite with `python`. It additionally verifies `.cmd`
and `.ps1` failure propagation and both installed PowerShell launcher versions.
Tests use temporary directories and never install application packages. A real
full provisioning run is a separate acceptance check on a disposable machine.

### Migration verification

Validated on Linux with Python 3.14, on Windows with Python 3.12 and
PowerShell 5.1/7.6, and on an arm64 Mac (macOS 26.6.2) with
Homebrew Python 3.14.7. All three hosts passed their applicable shared tests,
including isolated file/link operations. The Mac run passed 23 tests and skipped
5 Windows-only tests. It also exercised native `defaults` and `PlistBuddy` on a
temporary plist and launcher discovery with a minimal PATH and no LANG.
The launcher now finds Homebrew Python even when the system Python is too old. The original seven platform
`basic`, `core`, `all`, and `sync` plans were checked without effects. POSIX
launchers passed `sh -n` and ShellCheck.

This validation did not install the full application sets or exercise a fresh
machine's Python download. Full application provisioning and system preference
changes were not applied to the Mac. Arch, ChromeOS, Termux, and Cygwin still
need live acceptance on their respective systems.

On 2026-09-17, a full `./init core` acceptance run on macOS 26.6.2 completed
with exit status 0: CLI core, GUI core, and Homebrew cleanup all passed.
Of 221 personalization writes, 170 succeeded and 51 were rejected and recorded
as `SKIP` (Safari 36, Mail 9, universal access 5, Address Book 1). This confirms
installation completion, not that every preference took effect. The system's
`cfprefsd` log identified the universal-access rejection as missing sandbox
write access. Granting terminal privacy permissions or applying settings
manually remains necessary for those protected preferences.

## Agent CLI installers

`core` includes Antigravity CLI (`agy`), the Hakimi CLI patch tool, OpenCode,
Pi, and DeepSeek Harness (`dsh`) on macOS, Debian, Arch, Windows, and Termux. They can also be installed
individually:

```sh
./init run pkg install_agy
./init run pkg install_agy_hakimi_patch
./init run pkg install_opencode
./init run pkg install_pi
./init run pkg install_dsh
```

Antigravity uses Google's native installer. OpenCode uses official standalone downloads on Windows, macOS, and Linux,
and the Android package on Termux. Pi uses its upstream pnpm package with
lifecycle scripts disabled; `PI_CODING_AGENT_DIR` points to `$XDG_DATA_HOME/pi/agent`.
Existing `~/.pi` data is preserved, but is not migrated automatically. iSH and
Cygwin skip these installers because compatible native runtimes are not provided
by this flow. Installers verify the resulting commands with `--version`.

DeepSeek Harness uses the pinned npm package `@deepseek-ai/dsh@0.3.0-rc.4`
through pnpm, with dependency lifecycle scripts disabled. `DSH_HOME` defaults to
`$XDG_DATA_HOME/dsh`; existing `~/.dsh` data is not migrated. On Android arm64,
the installer builds missing Node addons, enables kernel flock and atomic
exclusive session publication, compiles the PTY addon, and installs sharp's
WebAssembly fallback. It tests these capabilities locally. The addon sources
and package versions are pinned; unsupported versions fail the install instead
of applying an unverified patch. This does not configure a model or credentials.

Hakimi installs only the standalone Python CLI patch tool from
[antigravity-hakimi](https://github.com/cli117/antigravity-hakimi), exposed as
`agy-hakimi-patch`. This does not build the macOS desktop app or modify AGY.
To explicitly apply it to the bootstrap-installed AGY binary:

```sh
./init run pkg apply_agy_hakimi_patch
```

Upstream supports macOS ARM64 and Linux x86-64/ARM64 ELF binaries. On
2026-12-21, the Termux Android ARM64 acceptance test passed against official
AGY 1.6.1: dry-run left the test binary unchanged, applying the patch changed
its hash, the patched binary ran `--version` and `--help` successfully, and
reapplying the patch was idempotent. Testing used a disposable binary copy;
the installed AGY remained unchanged. This verifies local patch/startup
compatibility, not account eligibility, login, or online model access.
Native Windows skips the patch task; it is not a PE patcher.

Termux OpenCode/Pi acceptance on 2026-12-21 passed: OpenCode 2.6.6 and Pi
1.10.0 both reported their versions, printed help, rendered their interactive
interfaces, and exited cleanly. OpenCode used `--standalone`; Pi used
`--no-session --no-tools`. Pi has no model provider configured, so online
inference was not tested. The Pi task prepares OpenSSL/npm/Git, preserves an
existing Node installation, and bootstraps pnpm 10's JavaScript CLI (the pnpm 12
native installer failed on Android). New Node installations require current
OpenSSL; the package manager retains OpenSSL 3 compatibility libraries and local
configuration. The Termux context removes only the inherited private library
path from the legacy npm Codex launcher, preserving unrelated library paths.
OpenCode refreshes package indexes before installing its Android package.

Windows uses the same Python tasks, logs, dry-run mechanism, and task registry.
`init.ps1` is only the source/runtime launcher: it prepares Scoop/Git/Python
when needed, handles bootstrap proxy settings, and forwards arguments and exit
status to `bootstrap/main.py`. Keep provisioning changes in Python. With an
existing Python 3.10+ runtime and complete checkout, it can be bypassed:

```powershell
python -B bootstrap/main.py core
.\init.ps1 run pkg install_agy
.\init.ps1 --dry-run --json --platform windows core
```

### Optional Magpie gateway

On macOS, Debian, or Arch with a user service manager, preview the setup
before installing the local model gateway.

```sh
./init --dry-run --json run pkg setup_magpie
./init run pkg setup_magpie
```

This task installs Magpie if it is missing from `PATH`, sets up its user
service if needed, and checks the gateway's health. It preserves existing
service configuration. Configure providers and routing separately on each
machine. The default `core` setup skips this task.

## Interactive SSH device commands

```sh
./init sshd                     # Alpine/iSH server, foreground, default port 2222
./init pair ipad-ish 192.168.1.50  # POSIX client: copy key, verify, save alias
./init sshd --key-only          # Optional; restart server without password access
```

The POSIX launcher delegates these commands before Python discovery. Their
interactive password/key prompts and foreground SSHD logs stay on the terminal.
They do not provision Python or use the task reporter. Pairing never changes
server password policy automatically, so more computers can be paired later.
The existing helper commands remain available. These are not native PowerShell
commands; Windows users need a POSIX environment with OpenSSH client tools.
