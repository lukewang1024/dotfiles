# PWA tunnel

Optional on Termux, macOS and Linux. Install an OpenSSH client and make sure
the SSH host or alias works on this machine before configuring the tunnel.

```sh
./init pwa-tunnel workbench
pwa-tunnel open workbench
pwa-tunnel status workbench
pwa-tunnel stop workbench
```

The installer asks for an SSH host or alias, a local port (default 7080),
and a service address and port as seen from the SSH host (default
`127.0.0.1` and the same port). It saves settings under
`${XDG_CONFIG_HOME:-$HOME/.config}/ssh-tunnel/launchers/`. SSH login,
jump hosts and keys come from the local OpenSSH configuration. Setup creates
a desktop shortcut that starts the named tunnel and opens the PWA after the
HTTP service is reachable.

- **macOS:** enter the full path to the browser-installed PWA's `.app` bundle.
- **Linux:** enter the path to the browser-generated `.desktop` entry
  (typically under `${XDG_DATA_HOME:-$HOME/.local/share}/applications/`).
  Install `gio` if needed to launch the desktop entry.
- **Termux:** use the generated Termux:Widget shortcut. The existing
  `./init termux pwa-tunnel` setup still works and uses a name based on the
  local port. Install the PWA in Chrome at the localhost address first.
- **WSL2:** setup creates a shortcut on the Windows Desktop. It starts the
  selected WSL distribution and opens the URL in the Windows default browser
  after the tunnel is ready. This relies on Windows being able to reach WSL's
  localhost port. Use `--no-open` if you prefer to open it manually.

On macOS and Linux, leave the app path blank to open the URL in a browser on
first use. Install the app at that URL, then rerun setup with the same
profile name and enter the installed app path. Keep the local URL stable
to keep using the same installed PWA. If the SSH destination or ports
change, stop the running profile before opening the new configuration.

The launcher uses the shared SSH tunnel supervisor. It binds to loopback,
refuses to replace an occupied port, retries disconnects in the background,
and waits for an HTTP response through the tunnel before opening the app.
If SSH is still connecting after the initial wait, no browser opens yet; run
`pwa-tunnel open NAME` again once `pwa-tunnel status NAME` reports ready.
Use `--no-open` on any supported system to start only the tunnel.

The installed command points to the dotfiles checkout. After updating that
checkout, including via `tmux-workbench-update` on Workbench machines, the
next launch picks up the updated command. To adopt changes to the tunnel
worker itself, stop and reopen the profile.
