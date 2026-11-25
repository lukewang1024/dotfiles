# Shared SSH connections and tunnels

`ssh-connect` uses `util/shell/ssh-kerberos.sh` for ticket validation and repair,
and `util/shell/ssh-reconnect.sh` for retry timing and manual input. Interactive
SSH/tmux, Workbench routes (including Mac routes), and detached tunnels use these
same helpers. Device launchers supply a host, ports and an application to open;
they do not implement another credential or reconnect loop.

Install the commands with the normal core/sync setup. `ssh-connect` and its shared
helpers require only a POSIX shell; the background manager `ssh-tunnel` also uses
Python 3.10+ from core setup. SSH aliases must be in `ssh-connect hosts list`.
Configure Kerberos mappings and trusted host keys as described in
[Termux SSH setup](platforms/termux.md#kerberos-ssh).

## Named background tunnels

The aliases, principals and ports in these examples are placeholders. Keep real
targets and credentials in machine-local configuration outside the checkout.
For a web service on a configured `demo-host` alias:

```sh
ssh-tunnel ensure demo-web --host demo-host --local-port 8080 \
  --remote-port 8080 --http-url http://localhost:8080/ --retry-now
ssh-tunnel status demo-web
ssh-tunnel reconnect demo-web     # immediately restart using the saved profile
ssh-tunnel stop demo-web
```

`ensure` starts a detached `ssh-connect --tunnel` process or reuses the matching
running tunnel. `--retry-now` restarts it only when it is unready, so another
shortcut click skips any pending backoff without disrupting a healthy tunnel.
`reconnect` always restarts it immediately. Starting with the same name and a
different live profile is rejected; stop the old profile before changing it.

The local listener binds to `127.0.0.1`. The destination defaults to
`127.0.0.1` at the SSH server and the same port; `--remote-host` and
`--remote-port` can override these. Routing and authentication come from the
effective SSH configuration. Other local, remote and dynamic forwards from that
host are excluded so each named tunnel manages only its requested forward.
An occupied port is reported without replacing its listener.

By default, readiness checks the local TCP listener. Supply `--http-url` for a
loopback HTTP service to require a response through the forward (any HTTP status
counts). This probe bypasses HTTP proxies. The default startup wait is 25 seconds;
`--wait` changes it. Exit status 75 means it is still connecting and **background
retries continue**. Other command errors return 1; `status` returns 0 only when
ready, and `status --json` reports the worker PID, profile and log path.

Profiles, logs, locks and worker ownership records live in
`$XDG_STATE_HOME/ssh-tunnel/NAME` (default `~/.local/state/ssh-tunnel/NAME`).
The manager checks the process start time and its separate process group before
signalling it. It normalizes configured proxy variables into both uppercase and
lowercase forms in the detached worker's actual environment.

For a Termux Widget, keep the device script in its existing shortcut location
and invoke the generic manager before the device's PWA launch command:

```sh
ssh-tunnel ensure demo-web --host demo-host --local-port 8080 \
  --http-url http://localhost:8080/ --retry-now || exit "$?"
# Launch the installed PWA using its device-specific Android component.
```

## Retry and credential policy

Interactive `ssh-connect --tmux` and `--workbench` keep five automatic retries
with delays of 1, 2, 4, 8 and 16 seconds, then wait for Enter. Enter also skips a
pending wait; Ctrl-C exits. Workbench requires an authenticated connection lasting
at least 10 seconds to reset this budget; SSH/tmux resets it after authentication.
Normal exit/detach ends an interactive connection. Plain SSH and `--check` remain
single attempts; `--no-reconnect` disables retries.

`ssh-connect connect demo-host --tunnel -- -L 127.0.0.1:8080:127.0.0.1:8080`
is the foreground building block used by the manager. It also runs without a TTY
and retries indefinitely at 1, 2, 4, 8, 16, 30, 30… second intervals. An
authenticated connection lasting at least 10 seconds resets the delay. Since a
forward is intended to persist, any SSH exit, including status 0, triggers retry;
stop the manager or send a termination signal to end it. It uses SSH heartbeats
every 5 seconds with 3 missed replies, a 10-second connection timeout, batch
authentication, strict trusted-host checks, and no connection sharing.

For a Kerberos host, every tunnel attempt first checks a valid TGT with the
configured principal. Repair uses the existing
`kinit-auto-login renew --principal PRINCIPAL` (keytab/keychain), then `kinit -R`
only for the same identity. Supply a full principal such as `user@EXAMPLE.COM`;
the renewal helper reads the configured or cached principal and never assumes an
organization's realm. Failed or wrong-identity refreshes cannot bypass TGT
validation. Without a terminal, it never asks for a password: it logs the failure
and retries later. Obtain the ticket interactively if unattended repair cannot
recover it. An established SSH connection is not restarted merely because the
local TGT expires.

These are user processes, not boot services. A network outage is recoverable while
the worker remains alive; OS process termination or a reboot requires launching
the shortcut again.
