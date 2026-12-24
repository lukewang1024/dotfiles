# Windows setup

Windows uses the same Python bootstrap as macOS and Linux. `init.ps1` only
locates the source and Python runtime; package managers, Windows settings,
linking, progress, and logs are implemented under `bootstrap/dotfiles/`.

## Design

Package selections live in `packages.jsonc`, configuration links in `links.json`,
and Windows operations in `platforms.py`. Scoop and WinGet remain the Windows
package managers. PowerShell snippets are used for Windows APIs and vendor
installers; they do not duplicate the task graph or reporter.

| Mode | Includes |
| --- | --- |
| `basic`, `sync` | Supported application links and repository hook configuration |
| `core` | Core CLI and GUI packages, then Windows configuration |
| `cli` | Core plus extended CLI packages |
| `gui` | Core plus extended GUI packages, then Windows configuration |
| `all` | Extended CLI and GUI flows |
| `game` | Gaming-specific packages |

## WSL-only setup

The launcher requires PowerShell 5.1 or PowerShell 7. To keep the checkout only
inside WSL, run this one-line command. It downloads the launcher to a temporary
file, runs it, then removes that file:

```powershell
$p=Join-Path $env:TEMP 'setup-wsl.ps1'; try { Invoke-WebRequest -UseBasicParsing 'https://raw.githubusercontent.com/lukewang1024/dotfiles/main/setup-wsl.ps1' -OutFile $p; powershell.exe -NoProfile -ExecutionPolicy Bypass -File $p; if ($LASTEXITCODE -ne 0) { throw "setup-wsl.ps1 exited with code $LASTEXITCODE" } } finally { Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue }
```

The launcher uses the current default WSL distribution when one is installed;
otherwise it installs Debian. It enables WSL 2, sets that distribution as the
default, installs Git and curl inside Linux when needed, clones or fast-forward
updates the checkout at `${XDG_CONFIG_HOME:-$HOME/.config}/dotfiles`, and runs
`init core` inside the distribution. Pass `-Distribution` to choose another
WSL distribution. It requests elevation through UAC when Windows needs
permission to install WSL or a distribution. If Windows reports that a restart
is required, restart and rerun the command.

On the distribution's first launch, create a regular Linux username and
password, then exit the Linux shell so setup can continue. The Linux account
needs sudo access for `init core`. The launcher stops if the checkout already
exists with local changes, a different origin, or a different branch; it never
resets those changes. Use `-Distribution`, `-RepositoryUrl`, or `-Branch` to
select another WSL distribution or repository.

The checkout and all initialized configuration live in WSL. This flow does not
run the native Windows bootstrap or create a Windows-side checkout.

## Native Windows one-line setup

PowerShell has no POSIX `sh`, so use this equivalent one-liner for a native
Windows checkout. It downloads `init.ps1` to a temporary file, runs the default
`core` mode, and removes the file afterward:

```powershell
$p=Join-Path $env:TEMP 'dotfiles-init.ps1'; try { Invoke-WebRequest -UseBasicParsing 'https://raw.githubusercontent.com/lukewang1024/dotfiles/main/init.ps1' -OutFile $p; powershell.exe -NoProfile -ExecutionPolicy Bypass -File $p core; if ($LASTEXITCODE -ne 0) { throw "init.ps1 exited with code $LASTEXITCODE" } } finally { Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue }
```

The launcher installs Git and Scoop-managed Python when needed, clones the
checkout into `%USERPROFILE%\.config\dotfiles` (or the configured
`XDG_CONFIG_HOME`), and runs `core`.

## Install a new machine

Use PowerShell 5.1 or 7. The launcher ensures Scoop is available, installs Git
through Scoop when a standalone checkout needs it, and installs Scoop's latest
Python package before handing control to `bootstrap/main.py`.

```powershell
$configRoot = $env:XDG_CONFIG_HOME
if (!$configRoot) { $configRoot = Join-Path $env:USERPROFILE '.config' }
$repo = Join-Path $configRoot 'dotfiles'
git clone https://github.com/lukewang1024/dotfiles $repo
Set-Location $repo
.\init.ps1 core --dry-run
.\init.ps1 core
```

If the machine needs an HTTP proxy during bootstrap, pass it explicitly. The
launcher does not detect or require a particular proxy client:

```powershell
.\init.ps1 --proxy http://proxy.example:8118 core
```

The proxy flag is consumed by `init.ps1`, applied to Scoop, and omitted from
the arguments forwarded to `bootstrap/main.py`. Without the flag, no proxy is
configured by the launcher.

Alternatively, download `init.ps1` into a temporary directory. With Git available,
it clones the source into the same config location. It refuses to overwrite an
incomplete destination. Inspection commands require a complete checkout and an
existing Python runtime.

Application links use the actual checkout path, including existing legacy
checkouts; they no longer assume `%USERPROFILE%\.dotfiles`. Configuration may
request elevation, enable Developer Mode, and configure the OpenSSH agent.
Symbolic links require Developer Mode or an elevated session.

## Update and reconcile

```powershell
Set-Location $repo
git pull
.\init.ps1 sync
```

`sync` refreshes links and the repository hook without package installation,
prompts, or elevation. Existing linked content changes take effect immediately.
It requires the symlink permissions already established by initial provisioning.

## Verify

```powershell
python -B -m unittest discover -s tests -v
.\init.ps1 --dry-run --json all
Get-Command scoop
Get-Command winget
Get-Item $env:APPDATA\alacritty
Get-Item $env:USERPROFILE\Documents\PowerShell
Get-Item $env:LOCALAPPDATA\Packages\Microsoft.WindowsTerminal_8wekyb3d8bbwe\LocalState\settings.json
Get-Service ssh-agent
```

Also verify Git's Windows OpenSSH setting and the Rime, SSH, and Tig links.
Detailed output and `results.json` use `$XDG_STATE_HOME/dotfiles/bootstrap/`, or
`$LOCALAPPDATA/State/dotfiles/bootstrap/` when XDG state is unset.

## Backups

The shared linker moves an existing file/directory to a sibling ending in `~`.
If that backup already exists, it uses a unique `.backup-<timestamp>` sibling.
Inspect these files before restoring a destination. An already-correct symlink
is left in place.
