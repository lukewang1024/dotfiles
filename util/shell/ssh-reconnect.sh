#!/bin/sh
# Shared SSH session retry policy for interactive clients and persistent tunnels.
# The entrypoint supplies connection callbacks and resolved authentication policy.
# shellcheck disable=SC2154

restore_retry_terminal()
{
  [ -z "${retry_tty_state:-}" ] || stty "$retry_tty_state" 2>/dev/null || :
}

reset_connection_terminal_modes()
{
  [ -t 0 ] && [ -t 2 ] || return 0
  # A disconnected remote tmux may leave mouse tracking enabled in our pane.
  printf '\033[?1000l\033[?1002l\033[?1003l\033[?1006l\033[?1015l' >&2
}

cleanup_retry_session()
{
  restore_retry_terminal
  [ -z "$retry_error_log" ] || rm -f "$retry_error_log"
  [ -z "$retry_debug_log" ] || rm -f "$retry_debug_log"
  if [ -n "$retry_ssh_wrapper_dir" ]; then
    rm -f "$retry_ssh_wrapper_dir/ssh"
    rmdir "$retry_ssh_wrapper_dir" 2>/dev/null || :
  fi
}

invoke_connection_attempt()
{
  if [ -n "$retry_ssh_wrapper_dir" ]; then
    PATH="$retry_ssh_wrapper_dir:$PATH" \
      SSH_CONNECT_REAL_SSH="$retry_ssh_bin" \
      SSH_CONNECT_DEBUG_LOG="$retry_debug_log" \
      "$@"
  else
    "$@"
  fi
}

run_connection_attempt()
{
  [ -z "$retry_debug_log" ] || : >"$retry_debug_log"
  # A detached tunnel can outlive its TGT or start while the KDC is offline.
  # Keep failed unattended refreshes inside the same retry policy.
  if [ "$attach_tunnel" -eq 1 ] && [ "$kerberos_enabled" = 1 ]; then
    if (require_tgt); then :; else
      connection_status=255
      return "$connection_status"
    fi
  fi
  connection_attempt_started_at=''
  if [ -n "$retry_debug_log" ] && { [ "$attach_workbench" -eq 1 ] || [ "$attach_tunnel" -eq 1 ]; }; then
    connection_attempt_started_at=$(date +%s)
  fi
  if [ -n "$retry_error_log" ]; then
    : >"$retry_error_log"
    if invoke_connection_attempt "$@" 2>"$retry_error_log"; then
      connection_status=0
    else
      connection_status=$?
    fi
    reset_connection_terminal_modes
    if [ -s "$retry_error_log" ]; then
      printf 'ssh-connect: workbench diagnostics:\n' >&2
      sed 's/^/  /' "$retry_error_log" >&2
    fi
  elif invoke_connection_attempt "$@"; then
    reset_connection_terminal_modes
    connection_status=0
  else
    connection_status=$?
    reset_connection_terminal_modes
  fi
  if [ "$attach_tunnel" -eq 1 ] && [ -s "$retry_debug_log" ]; then
    tail -n 12 "$retry_debug_log" >&2
  fi

  # SSH tmux resets after authentication. Workbench and persistent forwards
  # must stay connected for 10 seconds so brief authenticated failures cannot
  # repeatedly reset their backoff.
  if [ -n "$retry_debug_log" ] &&
     grep -E 'Authenticated to |mux_client_request_session: master session id:' \
       "$retry_debug_log" >/dev/null 2>&1; then
    if [ "$attach_workbench" -ne 1 ] && [ "$attach_tunnel" -ne 1 ]; then
      retry_count=0
      retry_delay=1
    else
      connection_attempt_ended_at=$(date +%s)
      if [ "$((connection_attempt_ended_at - connection_attempt_started_at))" -ge 10 ]; then
        retry_count=0
        retry_delay=1
      fi
    fi
  fi
  return "$connection_status"
}

wait_for_retry_input()
{
  if [ "$1" -eq 0 ]; then
    # No timer in manual mode: leave an ordinary line prompt, with Ctrl-C.
    stty icanon echo isig icrnl -igncr -inlcr intr '^C' || return 1
    if IFS= read -r _retry_line; then
      restore_retry_terminal
      return 0
    fi
    restore_retry_terminal
    return 1
  fi

  # POSIX read has no timeout option. VMIN=0/VTIME=10 makes dd's one-byte
  # read wake on a key or after one second, without a background timer.
  stty -icanon -echo isig icrnl -igncr -inlcr intr '^C' min 0 time 10 || return 1
  while [ "$(date +%s)" -lt "$1" ]; do
    # The trailing dot preserves a newline through command substitution.
    retry_key=$(dd bs=1 count=1 2>/dev/null && printf '.') || {
      restore_retry_terminal
      return 1
    }
    case $retry_key in
      '
.') break ;;
    esac
  done
  restore_retry_terminal
}

wait_to_reconnect()
{
  if [ "$attach_tunnel" -eq 1 ]; then
    retry_wait=$retry_delay
    printf 'ssh-connect: %s tunnel disconnected (exit %s); retry %s in %ss.\n' \
      "$host" "$connection_status" "$((retry_count + 1))" "$retry_wait" >&2
    if [ -n "$retry_tty_state" ]; then
      printf '%s\n' 'Press Enter to retry now; Ctrl-C to exit.' >&2
      wait_for_retry_input "$(($(date +%s) + retry_wait))"
    else
      sleep "$retry_wait"
    fi
    return $?
  fi
  if [ "$retry_count" -lt 5 ]; then
    retry_wait=$retry_delay
    printf 'ssh-connect: %s disconnected (exit %s); retry %s/5 in %ss. Press Enter to retry now; Ctrl-C to exit.\n' \
      "$host" "$connection_status" "$((retry_count + 1))" "$retry_wait" >&2
    wait_for_retry_input "$(($(date +%s) + retry_wait))"
    return $?
  fi
  printf 'ssh-connect: %s disconnected (exit %s); automatic reconnect limit reached (5/5 retries). Press Enter to retry; Ctrl-C to exit.\n' \
    "$host" "$connection_status" >&2
  wait_for_retry_input 0
}

connect_session()
{
  retry_error_log=''
  retry_debug_log=''
  retry_ssh_wrapper_dir=''
  retry_ssh_bin=''
  retry_tty_state=''
  if [ "$reconnect" -eq 0 ] || { [ "$attach_tunnel" -eq 0 ] && [ ! -t 0 ]; }; then
    if run_connection_attempt "$@"; then
      return 0
    else
      connection_status=$?
    fi
    return "$connection_status"
  fi

  if [ -t 0 ]; then
    retry_tty_state=$(stty -g) || return 1
  fi
  trap 'cleanup_retry_session' EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM

  retry_debug_log=$(mktemp "${TMPDIR:-/tmp}/ssh-connect.debug.XXXXXX") || return 1
  if [ "$attach_workbench" -eq 1 ]; then
    retry_ssh_bin=$(command -v ssh) || return 127
    case $retry_ssh_bin in
      /*) ;;
      *)
        retry_ssh_bin=$(cd "$(dirname "$retry_ssh_bin")" && pwd)/$(basename "$retry_ssh_bin") || return 127
        ;;
    esac
    retry_ssh_wrapper_dir=$(mktemp -d "${TMPDIR:-/tmp}/ssh-connect-bin.XXXXXX") || return 1
    cat >"$retry_ssh_wrapper_dir/ssh" <<'EOF'
#!/bin/sh
exec "$SSH_CONNECT_REAL_SSH" -vvv -E "$SSH_CONNECT_DEBUG_LOG" "$@"
EOF
    chmod 700 "$retry_ssh_wrapper_dir/ssh"
    retry_error_log=$(mktemp "${TMPDIR:-/tmp}/ssh-connect.XXXXXX" 2>/dev/null) || retry_error_log=''
  fi
  retry_delay=1
  retry_count=0
  while :; do
    if run_connection_attempt "$@"; then
      if [ "$attach_tunnel" -eq 0 ]; then return 0; fi
      connection_status=0
    else
      connection_status=$?
    fi
    # Workbench collapses errors to 1; OpenSSH reports SSH failures as 255.
    # A persistent tunnel retries every child exit; parent signals still stop it.
    case "$attach_tunnel:$attach_workbench:$connection_status" in
      1:*|0:1:1|0:*:255) ;;
      *) return "$connection_status" ;;
    esac
    while :; do
      wait_to_reconnect || return "$connection_status"
      # A long outage can outlive the TGT. Recheck it after waiting, with the
      # normal terminal settings restored before a possible kinit prompt.
      if [ "$kerberos_enabled" = 1 ] && [ "$attach_tunnel" -eq 0 ]; then
        require_tgt
      fi
      retry_manual=1
      if [ "$attach_tunnel" -eq 1 ] || [ "$retry_count" -lt 5 ]; then
        retry_count=$((retry_count + 1))
        retry_delay=$((retry_delay * 2))
        if [ "$attach_tunnel" -eq 1 ] && [ "$retry_delay" -gt 30 ]; then
          retry_delay=30
        fi
        retry_manual=0
      fi
      if [ -n "$retry_tty_state" ]; then printf '\033[2J\033[H' >&2; fi
      if [ "$retry_manual" -eq 1 ]; then
        printf '%s\n' 'ssh-connect: reconnecting (manual)...' >&2
      elif [ "$attach_tunnel" -eq 1 ]; then
        printf 'ssh-connect: reconnecting tunnel (%s)...\n' "$retry_count" >&2
      else
        printf 'ssh-connect: reconnecting (%s/5)...\n' "$retry_count" >&2
      fi
      break
    done
  done
}
