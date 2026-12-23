# Put an agent's exact resume command at the top of zsh history when its TUI exits.
typeset -g _agent_capture_session_helper=${${(%):-%x}:A:h}/agent-capture-session.py

_agent_add_history() {
  local entry=$1

  # Programmatic history insertion is not reliably imported into the live
  # fc -p stack by per-directory-history. Let the next Up key consume this
  # entry directly; subsequent Up presses retain their normal behavior.
  _agent_pending_resume=$entry

  # The per-directory-history plugin owns both the live history stack and two
  # backing files. Use its hook when loaded so Up sees the entry immediately.
  if (( $+functions[_per-directory-history-addhistory] )); then
    _per-directory-history-addhistory "$entry"
  else
    print -Sr -- "$entry"
  fi
}

_agent_history_up() {
  if [ -n "${_agent_pending_resume:-}" ] && [ -z "$BUFFER" ]; then
    BUFFER=$_agent_pending_resume
    CURSOR=${#BUFFER}
    _agent_pending_resume=
  else
    zle history-substring-search-up
  fi
}
zle -N _agent_history_up

_agent_bind_history_up() {
  bindkey '^[[A' _agent_history_up
  bindkey '^[OA' _agent_history_up
}
autoload -Uz add-zsh-hook
add-zsh-hook precmd _agent_bind_history_up
_agent_bind_history_up

_agent_stat_time() {
  local kind=$1 file=$2 value= bsd_format= gnu_format=

  case "$kind" in
    birth)
      bsd_format='%B'
      gnu_format='%W'
      ;;
    mtime)
      bsd_format='%m'
      gnu_format='%Y'
      ;;
    *)
      return 1
      ;;
  esac

  value=$(stat -f "$bsd_format" "$file" 2>/dev/null)
  case "$value" in
    ''|*[!0-9]*) value=$(stat -c "$gnu_format" "$file" 2>/dev/null) ;;
  esac
  case "$value" in
    ''|*[!0-9]*) return 1 ;;
  esac
  if [ "$kind" = birth ] && [ "$value" -eq 0 ]; then
    _agent_stat_time mtime "$file"
    return
  fi
  printf '%s\n' "$value"
}

_agent_session_id_from_jsonl() {
  local root=$1 marker=$2 session_cwd=$3 file file_cwd mtime marker_mtime newest_mtime=0 newest=
  local -a files

  [ -d "$root" ] || return 1
  session_cwd=${session_cwd:A}
  marker_mtime=$(_agent_stat_time mtime "$marker") || return 1
  files=("${(@f)$(find "$root" -type f -name 'rollout-*.jsonl' -newer "$marker" -print 2>/dev/null)}")
  for file in "${files[@]}"; do
    [ -n "$file" ] || continue
    file_cwd=$(head -n 1 "$file" | jq -r '.payload.cwd // empty' 2>/dev/null)
    [ -n "$file_cwd" ] && [ "${file_cwd:A}" = "$session_cwd" ] || continue
    # Resuming an existing session updates its rollout in place, so its birth
    # time can predate the marker by hours or days. `find -newer` above already
    # proves that this invocation touched it; use mtime only to choose between
    # multiple matching rollouts.
    mtime=$(_agent_stat_time mtime "$file") || continue
    [ "$mtime" -ge "$marker_mtime" ] || continue
    if [ "$mtime" -ge "$newest_mtime" ]; then
      newest_mtime=$mtime
      newest=${file:t:r}
      newest=${newest##*-}
      # A UUID contains hyphens, so take it from the session metadata instead.
      newest=$(head -n 1 "$file" | jq -r '.payload.session_id // .payload.id // empty' 2>/dev/null)
    fi
  done
  [ -n "$newest" ] && printf '%s\n' "$newest"
}

_agent_claude_session_id() {
  local marker=$1 session_cwd=$2 file file_cwd mtime marker_mtime newest_mtime=0 newest=
  local -a files

  [ -d "$HOME/.claude/projects" ] || return 1
  session_cwd=${session_cwd:A}
  marker_mtime=$(_agent_stat_time mtime "$marker") || return 1
  files=("${(@f)$(find "$HOME/.claude/projects" -mindepth 2 -maxdepth 2 -type f -name '*.jsonl' -newer "$marker" -print 2>/dev/null)}")
  for file in "${files[@]}"; do
    [ -n "$file" ] || continue
    file_cwd=$(tail -n 40 "$file" | jq -r 'select(.cwd != null) | .cwd' 2>/dev/null | tail -n 1)
    [ -n "$file_cwd" ] && [ "${file_cwd:A}" = "$session_cwd" ] || continue
    mtime=$(_agent_stat_time mtime "$file") || continue
    [ "$mtime" -ge "$marker_mtime" ] || continue
    if [ "$mtime" -ge "$newest_mtime" ]; then
      newest_mtime=$mtime
      newest=${file:t:r}
    fi
  done
  [ -n "$newest" ] && printf '%s\n' "$newest"
}

# Optional data-only clipboard integration. Never execute an installer or source
# the environment file: it contains literal DISPLAY/XAUTHORITY values only.
_agent_exec_with_clipboard_env() (
  local env_file=${AGENT_CLIPBOARD_ENV_FILE-${XDG_CONFIG_HOME:-$HOME/.config}/machine-fabric/clipboard-env}
  if [ ! -r "$env_file" ] && [ -z "${AGENT_CLIPBOARD_ENV_FILE+x}" ]; then
    local legacy_env_file=${XDG_CONFIG_HOME:-$HOME/.config}/distributed-workbench/clipboard-env
    [ -r "$legacy_env_file" ] && env_file=$legacy_env_file
  fi
  local line clipboard_display= clipboard_authority= valid=1
  if [ -n "$env_file" ] && [ -r "$env_file" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      case "$line" in
        DISPLAY=*) clipboard_display=${line#DISPLAY=} ;;
        XAUTHORITY=*) clipboard_authority=${line#XAUTHORITY=} ;;
        '') ;;
        *) valid=0 ;;
      esac
    done < "$env_file"
    if [ "$valid" = 1 ] && [ -n "$clipboard_display" ] && [ -n "$clipboard_authority" ]; then
      export DISPLAY="$clipboard_display" XAUTHORITY="$clipboard_authority"
      unset WAYLAND_DISPLAY
    fi
  fi
  exec "$@"
)

_agent_run_and_remember() {
  setopt localtraps
  local agent=$1 executable=$2 resume_prefix=$3 session_root=$4
  shift 4
  # Resolve external commands without recursing into these shell functions.
  local command_name=$executable
  executable=$(whence -p "$command_name") || {
    print -u2 -- "$command_name: executable not found in PATH"
    return 127
  }
  local session_cwd=$PWD marker exit_status=0 interrupted=0 session_id= marker_mtime escaped_cwd opencode_db

  _agent_pending_resume=
  marker=$(mktemp "${TMPDIR:-/tmp}/agent-resume.XXXXXX") || return 1
  # Ctrl-C kills the child TUI and would normally abort the rest of this shell
  # function too. Keep the trap local so cleanup and history insertion still run.
  trap 'interrupted=1' INT
  if [[ "$agent" = codex || "$agent" = traex ]] && (( $+commands[python3] )); then
    _agent_exec_with_clipboard_env python3 "$_agent_capture_session_helper" --agent "$agent" "$marker" "$executable" "$@"
  else
    _agent_exec_with_clipboard_env "$executable" "$@"
  fi
  exit_status=$?
  [ "$interrupted" -eq 1 ] && exit_status=130

  case "$agent" in
    codex|traex)
      # Only this process's explicit hint identifies its connected task. Other
      # daemon tasks can keep updating rollouts after their TUI disconnects.
      session_id=$(cat "$marker")
      ;;
    claude)
      session_id=$(_agent_claude_session_id "$marker" "$session_cwd")
      ;;
    opencode)
      marker_mtime=$(_agent_stat_time mtime "$marker")
      escaped_cwd=$(printf '%s' "$session_cwd" | sed "s/'/''/g")
      opencode_db="${XDG_DATA_HOME:-$HOME/.local/share}/opencode/opencode.db"
      session_id=$(sqlite3 "$opencode_db" \
        "select id from session where directory = '$escaped_cwd' and time_updated >= $((marker_mtime * 1000)) order by time_updated desc limit 1;" \
        2>/dev/null)
      ;;
    agy)
      local agy_dir="${ANTIGRAVITY_APP_DATA_DIR:-$HOME/.gemini/antigravity-cli}/conversations"
      if [ -d "$agy_dir" ]; then
        local agy_newest
        agy_newest=$(find "$agy_dir" -maxdepth 1 -type f -name '*.db' -newer "$marker" -print 2>/dev/null | \
          while IFS= read -r f; do
            printf '%s\t%s\n' "$(_agent_stat_time mtime "$f")" "$f"
          done | sort -rn | head -n 1 | cut -f2-)
        [ -n "$agy_newest" ] && session_id=$(basename "$agy_newest" .db)
      fi
      ;;
    *)
      session_id=$(_agent_session_id_from_jsonl "$session_root" "$marker" "$session_cwd")
      ;;
  esac
  rm -f "$marker"

  [ -n "$session_id" ] && _agent_add_history "$resume_prefix $session_id"
  return "$exit_status"
}

unalias codex codex-yolo codex-budget codex-expert codex-team codex-team-budget codex-team-expert claude traex traex-budget opencode opencode-yolo opencode-team agy agy-yolo agy-team pi pi-yolo pi-team 2>/dev/null
unfunction codex-budget codex-expert codex-team-budget codex-team-expert 2>/dev/null
_agent_codex_run() {
  local executable=$1 command_name=$2
  shift 2
  local arg scene_flag="" scene_options="" requires_embedded=0 explicit_embedded=0 resume_prefix="$command_name resume"
  for arg in "$@"; do
    if [ -n "$scene_flag" ]; then
      scene_options="$scene_options $scene_flag ${(q)arg}"
      scene_flag=""
    fi
    case "$arg" in
      --)
        break
        ;;
      --scene|--adjust)
        scene_flag=$arg
        ;;
      --scene=*|--adjust=*)
        scene_options="$scene_options ${(q)arg}"
        ;;
      -c|--config|--config=*|--enable|--enable=*|--disable|--disable=*|--search)
        requires_embedded=1
        ;;
      --no-daemon)
        explicit_embedded=1
        ;;
      --yolo|--dangerously-bypass-approvals-and-sandbox)
        resume_prefix="$command_name --yolo resume"
        ;;
      --approve-for-me)
        resume_prefix="$command_name --approve-for-me resume"
        ;;
      -a|--ask-for-approval|--ask-for-approval=*)
        resume_prefix="$command_name resume"
        ;;
    esac
  done
  if [ "$requires_embedded" -eq 1 ] && [ "$explicit_embedded" -eq 0 ]; then
    set -- --no-daemon "$@"
  fi
  resume_prefix="${resume_prefix% resume}${scene_options} resume"
  _agent_run_and_remember codex "$executable" "$resume_prefix" "${CODEX_HOME:-$HOME/.codex}/sessions" "$@"
}
codex() {
  _agent_codex_run codex codex "$@"
}
codex-yolo() {
  _agent_codex_run codex-yolo codex-yolo "$@"
}
codex-team() {
  _agent_codex_run codex-team codex-team "$@"
}
claude() {
  local arg permission_mode=auto resume_prefix='claude --permission-mode auto --resume'
  for arg in "$@"; do
    case "$arg" in
      --dangerously-skip-permissions)
        permission_mode=explicit
        resume_prefix='claude --dangerously-skip-permissions --resume'
        ;;
      --permission-mode|--permission-mode=*)
        permission_mode=explicit
        resume_prefix='claude --resume'
        ;;
    esac
  done
  if [ "$permission_mode" = auto ]; then
    set -- --permission-mode auto "$@"
  fi
  _agent_run_and_remember claude claude "$resume_prefix" '' "$@"
}
traex() {
  # TraeX persists its approval reviewer in the session. Injecting a default
  # permission mode during resume conflicts with that persisted configuration.
  local arg resume_prefix='traex resume'
  for arg in "$@"; do
    case "$arg" in
      -y|--yolo|--dangerously-bypass-approvals-and-sandbox)
        resume_prefix='traex --yolo resume'
        ;;
      --permission-mode|--permission-mode=*)
        resume_prefix='traex resume'
        ;;
    esac
  done
  _agent_run_and_remember traex traex "$resume_prefix" "$HOME/.trae/cli/sessions" "$@"
}
traex-budget() {
  _agent_run_and_remember traex traex-budget 'traex-budget resume' "$HOME/.trae/cli/sessions" "$@"
}
opencode() {
  local arg has_auto=0
  for arg in "$@"; do
    [ "$arg" = "--auto" ] && has_auto=1
  done
  if [ "$has_auto" -eq 0 ]; then
    set -- --auto "$@"
  fi
  _agent_run_and_remember opencode opencode 'opencode --auto --session' '' "$@"
}
opencode-yolo() {
  if whence -p opencode-yolo >/dev/null 2>&1; then
    _agent_run_and_remember opencode opencode-yolo 'opencode-yolo --session' '' "$@"
  else
    opencode "$@"
  fi
}
opencode-team() {
  _agent_run_and_remember opencode opencode-team 'opencode-team --session' '' "$@"
}
_agent_agy_is_subcommand() {
  case "$1" in
    acp|agent|agents|changelog|conversations|help|install|login|logout|mcp|mic-serve|models|plugin|plugins|remote-control|update|usage)
      return 0
      ;;
  esac
  return 1
}
agy() {
  local arg permission_mode=yolo is_subcommand=0 resume_prefix='agy --dangerously-skip-permissions --resume'
  if [ $# -gt 0 ] && _agent_agy_is_subcommand "$1"; then
    is_subcommand=1
    permission_mode=explicit
  fi
  for arg in "$@"; do
    case "$arg" in
      --)
        break
        ;;
      -h|--help|--version)
        permission_mode=explicit
        ;;
      --dangerously-skip-permissions)
        permission_mode=explicit
        resume_prefix='agy --dangerously-skip-permissions --resume'
        ;;
      --mode|--mode=*|--sandbox)
        permission_mode=explicit
        resume_prefix='agy --resume'
        ;;
    esac
  done
  if [ "$permission_mode" = yolo ]; then
    set -- --dangerously-skip-permissions "$@"
  fi
  if [ "$is_subcommand" -eq 1 ]; then
    command agy "$@"
    return $?
  fi
  _agent_run_and_remember agy agy "$resume_prefix" '' "$@"
}
agy-yolo() {
  if whence -p agy-yolo >/dev/null 2>&1; then
    _agent_run_and_remember agy agy-yolo 'agy-yolo --resume' '' "$@"
  else
    agy --dangerously-skip-permissions "$@"
  fi
}
agy-team() {
  _agent_run_and_remember agy agy-team 'agy-team --resume' '' "$@"
}
pi() {
  _agent_run_and_remember pi pi 'pi --session' "$HOME/.pi/agent/sessions" "$@"
}
pi-yolo() {
  if whence -p pi-yolo >/dev/null 2>&1; then
    _agent_run_and_remember pi pi-yolo 'pi-yolo --session' "$HOME/.pi/agent/sessions" "$@"
  else
    pi "$@"
  fi
}
pi-team() {
  _agent_run_and_remember pi pi-team 'pi-team --session' "$HOME/.pi/agent/sessions" "$@"
}
