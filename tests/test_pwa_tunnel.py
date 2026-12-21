import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('pwa_tunnel', ROOT / 'util/shell/pwa-tunnel.py')
PWA = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PWA)


class PWATunnelTests(unittest.TestCase):
    def test_widget_leaves_failure_visible_in_its_terminal(self):
        with (patch.object(PWA.sys, 'argv', ['pwa-tunnel', 'open', 'workbench']),
              patch.object(PWA.sys.stdin, 'isatty', return_value=True),
              patch.object(PWA, 'launch', return_value=75),
              patch('builtins.input') as acknowledge):
            self.assertEqual(PWA.main(widget=True), 75)
            acknowledge.assert_called_once_with('連線或啟動失敗。按 Enter 關閉。')

    def test_launch_waits_for_tunnel_before_opening_app(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / 'workbench.json'
            profile.write_text(json.dumps(dict(ssh_host='sample', local_port=7080,
                                               remote_host='127.0.0.1', remote_port=8000,
                                               app='/path/to/workbench')))
            for status, no_open in ((0, False), (0, True), (75, False)):
                with (self.subTest(status=status, no_open=no_open),
                      patch.object(PWA, 'tunnel', return_value=status) as tunnel,
                      patch.object(PWA, 'termux', return_value=False),
                      patch.object(PWA, 'open_desktop') as desktop):
                    self.assertEqual(PWA.launch(profile, no_open), status)
                    tunnel.assert_called_once_with(
                        'ensure', 'workbench', '--host', 'sample', '--local-port', '7080',
                        '--remote-host', '127.0.0.1', '--remote-port', '8000',
                        '--http-url', 'http://localhost:7080/', '--retry-now')
                    if status == 0 and not no_open:
                        desktop.assert_called_once_with('http://localhost:7080/', '/path/to/workbench')
                    else:
                        desktop.assert_not_called()

    def test_desktop_launch_commands_preserve_paths_with_spaces(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / 'Sample App.app'
            app.mkdir()
            entry = Path(directory) / 'Sample App.desktop'
            entry.touch()
            for platform, path, launcher in (
                ('darwin', app, ['open']),
                ('linux', entry, ['gio', 'launch']),
            ):
                with (self.subTest(platform=platform), patch.object(PWA.sys, 'platform', platform),
                      patch.object(PWA.subprocess, 'run') as run):
                    PWA.open_desktop('http://localhost:7080/', str(path))
                    run.assert_called_once_with([*launcher, str(path.resolve())], check=True, timeout=25)

    def test_existing_termux_shortcut_still_resolves_to_shared_entry(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(PWA.Path, 'home', return_value=Path(directory)):
            profile = Path(directory) / 'pwa-tunnel-7080.json'
            shortcut, content = PWA.widget('pwa-tunnel-7080', profile)
            PWA.write_private(shortcut, content, 0o700)
            self.assertEqual(PWA.widget('pwa-tunnel-7080', profile), (shortcut, content))
            result = subprocess.run(
                [PWA.sys.executable, str(ROOT / 'util/termux/pwa-tunnel.py'), '--help'],
                capture_output=True, text=True, check=True)
            self.assertIn('{install,open,status,stop}', result.stdout)

    def test_opt_in_plan_keeps_desktop_and_termux_separate_from_core(self):
        for platform, mode in (
            ('macos', ['pwa-tunnel', 'workbench']),
            ('debian', ['pwa-tunnel', 'workbench']),
            ('termux', ['termux', 'pwa-tunnel']),
        ):
            with self.subTest(platform=platform):
                command = [PWA.sys.executable, str(ROOT / 'bootstrap/main.py'),
                           '--dry-run', '--json', '--platform', platform]
                plan = json.loads(subprocess.check_output([*command, *mode], text=True))
                self.assertEqual(plan['actions'][0]['name'], 'pwa_tunnel_setup')
                core = json.loads(subprocess.check_output([*command, 'core'], text=True))
                self.assertFalse(any(action.get('name') == 'pwa_tunnel_setup' for action in core['actions']))
