"""Recover reload delivery even when the palette link is already correct."""
import os
import socket
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'util/termux/termux-system-theme'


class TermuxSystemThemeTests(unittest.TestCase):
    def test_retry_unchanged_palette_after_missed_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.termux').mkdir()
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            palette = root / 'theme-dark.properties'
            palette.write_text('background=#1e1e2e\n')
            target = root / '.termux/colors.properties'
            target.symlink_to(palette)
            am = bin_dir / 'am'
            am.write_text('#!/bin/sh\nprintf "config: port-night-finger\\n"\n')
            am.chmod(0o755)
            reload = bin_dir / 'termux-reload-settings'
            reload.write_text('#!/bin/sh\nprintf "reload\\n" >> "$HOME/reloads"\nexit 1\n')
            reload.chmod(0o755)
            relay = bin_dir / 'theme-push-remotes'
            relay.write_text('#!/bin/sh\nprintf \"%s\\n\" \"$1\" >> \"$HOME/pushes\"\n')
            relay.chmod(0o755)
            fallback = bin_dir / 'tmux-appearance-fallback'
            fallback.write_text(
                '#!/bin/sh\nprintf "%s %s\\n" "$1" "$2" >> "$HOME/local-syncs"\n')
            fallback.chmod(0o755)
            env = dict(os.environ, HOME=str(root), PREFIX=str(root),
                       TERMUX_THEME_DIR=str(root), TERMUX_THEME_AM=str(am))
            for _ in range(2):
                subprocess.run(['sh', str(SCRIPT), '--once'], env=env, check=True)
            self.assertEqual((root / 'reloads').read_text(), 'reload\nreload\n')
            self.assertEqual(target.resolve(), palette.resolve())
            self.assertEqual((root / 'pushes').read_text(), 'dark\ndark\n')
            self.assertEqual((root / 'local-syncs').read_text(), 'dark all\ndark all\n')


    def test_fallback_reaches_tmux_socket_outside_tmp_and_reads_android_mode(self):
        fallback = SCRIPT.parents[1] / 'shell/tmux-appearance-fallback'
        with tempfile.TemporaryDirectory() as directory, socket.socket(socket.AF_UNIX) as listener:
            root = Path(directory)
            socket_dir = root / f'run/tmux-{os.getuid()}'
            socket_dir.mkdir(parents=True)
            socket_path = socket_dir / 'default'
            # Termux temporary paths are long, so bind using a relative path.
            original = Path.cwd()
            try:
                os.chdir(socket_dir)
                listener.bind('default')
            finally:
                os.chdir(original)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            plugin = root / '.local/share/tmux/plugins/tmux-adaptive-theme'
            plugin.mkdir(parents=True)
            commands = {
                bin_dir / 'tmux': '#!/bin/sh\ncase $1 in display-message) printf "%s\\n" "$TEST_TMUX_SOCKET";; esac\n',
                bin_dir / 'termux-system-theme': '#!/bin/sh\n[ "$1" = --print-mode ] && printf "dark\\n"\n',
                plugin / 'set-appearance.sh': '#!/bin/sh\nprintf "%s %s\\n" "$1" "$TMUX" > "$HOME/applied"\n',
            }
            for path, script in commands.items():
                path.write_text(script)
                path.chmod(0o755)
            env = dict(os.environ, HOME=str(root), XDG_STATE_HOME=str(root / 'state'),
                       PATH=str(bin_dir) + os.pathsep + os.environ['PATH'],
                       TEST_TMUX_SOCKET=str(socket_path), TMUX_TMPDIR='')
            subprocess.run(['sh', str(fallback), 'auto', 'all'], env=env, check=True)
            self.assertEqual((root / 'applied').read_text(), f'dark {socket_path},0,0\n')


if __name__ == '__main__':
    unittest.main()
