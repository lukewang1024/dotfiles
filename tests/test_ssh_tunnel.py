"""Exercise detached tunnel ownership and recovery with a local fake SSH server."""
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'util/shell/ssh-tunnel'
SPEC = importlib.util.spec_from_file_location('ssh_tunnel', SCRIPT.with_suffix('.py'))
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


@unittest.skipUnless(os.name == 'posix', 'POSIX process groups required')
class SSHTunnelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.bin = self.home / 'bin'
        self.bin.mkdir()
        (self.home / 'config/ssh').mkdir(parents=True)
        (self.home / 'config/ssh/hosts').write_text('devbox\n')
        self.env = dict(os.environ, HOME=str(self.home), TEST_HOME=str(self.home),
                        XDG_CONFIG_HOME=str(self.home / 'config'),
                        XDG_DATA_HOME=str(self.home / 'data'),
                        XDG_STATE_HOME=str(self.home / 'state'),
                        XDG_CACHE_HOME=str(self.home / 'cache'),
                        PATH=str(self.bin) + os.pathsep + os.environ['PATH'])
        for name in ('ISH_CONFIG_DIR', 'SSH_CONNECT_HOSTS_FILE', 'SSH_CONNECT_SSH_DIR',
                     'SSH_CONNECT_KERBEROS_FILE'):
            self.env.pop(name, None)
        self.ssh = self.bin / 'ssh'
        self.ssh.write_text(f'#!{sys.executable}\n' + '''
import http.server, json, os, pathlib, sys
h = pathlib.Path(os.environ['TEST_HOME'])
args = sys.argv[1:]
if '-G' in args:
    print('hostname fake.invalid\\ngssapiauthentication no\\nlocalforward /tmp/unrelated.sock /tmp/other.sock\\nremoteforward 8081 127.0.0.1:8081\\ndynamicforward 1080')
    sys.exit(0)
with (h/'attempts').open('a') as stream:
    stream.write(json.dumps({'pid': os.getpid(), 'args': args, 'proxies': {
        name: bool(os.environ.get(name)) for name in ('HTTP_PROXY', 'http_proxy', 'HTTPS_PROXY', 'https_proxy',
        'ALL_PROXY', 'all_proxy', 'NO_PROXY', 'no_proxy')}}) + '\\n')
if (h/'offline').exists(): sys.exit(255)
if '-E' in args:
    pathlib.Path(args[args.index('-E') + 1]).write_text('Authenticated to fake\\n')
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'ready')
    def log_message(self, *args): pass
class Server(http.server.HTTPServer):
    allow_reuse_address = True
port = int(args[args.index('-L') + 1].split(':')[1])
with Server(('127.0.0.1', port), Handler) as server:
    server.serve_forever(poll_interval=.1)
''')
        self.ssh.chmod(0o755)
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            self.port = listener.getsockname()[1]
        self.profile = ['--host', 'devbox', '--local-port', str(self.port),
                        '--http-url', f'http://localhost:{self.port}/']
        self.addCleanup(self.stop_all)

    def run_tunnel(self, *args, expected=0):
        result = subprocess.run(['sh', str(SCRIPT), *args], env=self.env,
                                stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=12)
        if expected is not None:
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def stop_all(self):
        root = self.home / 'state/ssh-tunnel'
        if root.exists():
            for path in root.iterdir():
                self.run_tunnel('stop', path.name)

    def status(self, name='web'):
        return json.loads(self.run_tunnel('status', name, '--json', expected=None).stdout)

    def attempts(self):
        path = self.home / 'attempts'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def await_condition(self, predicate):
        deadline = time.monotonic() + 8
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail(str(self.status()))
            time.sleep(.05)

    def test_ensure_reuses_owned_worker_and_isolates_forward_and_environment(self):
        for name in ('http_proxy', 'https_proxy', 'all_proxy', 'no_proxy'):
            self.env.pop(name.upper(), None)
            self.env[name] = 'http://unused.invalid:1' if name != 'no_proxy' else 'localhost'
        self.run_tunnel('ensure', 'web', *self.profile, '--wait', '5')
        original = self.status()['pid']
        self.run_tunnel('ensure', 'web', *self.profile, '--retry-now', '--wait', '1')
        self.assertEqual(self.status()['pid'], original)
        self.assertEqual(len(self.attempts()), 1)
        self.assertTrue(all(self.attempts()[0]['proxies'].values()))
        directory = self.home / 'state/ssh-tunnel/web'
        config = (directory / 'ssh.conf').read_text()
        self.assertNotIn('forward', config)
        self.assertIn('hostname fake.invalid', config)
        args = self.attempts()[0]['args']
        self.assertEqual(args.count('-L'), 1)
        self.assertIn(f'127.0.0.1:{self.port}:127.0.0.1:{self.port}', args)
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual((directory / 'worker.json').stat().st_mode & 0o777, 0o600)
        self.run_tunnel('stop', 'web')
        self.assertFalse(self.status()['running'])
        self.await_condition(lambda: MODULE.process_token(original) is None)
        self.await_condition(lambda: MODULE.process_token(self.attempts()[0]['pid']) is None)

    def test_pwa_cli_starts_and_stops_a_headless_tunnel(self):
        config = self.home / 'config/ssh-tunnel/launchers/workbench.json'
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps(dict(ssh_host='devbox', local_port=self.port,
                                          remote_host='127.0.0.1', remote_port=8000)))
        command = ['sh', str(SCRIPT.with_name('pwa-tunnel'))]
        for action in (['open', 'workbench', '--no-open'], ['status', 'workbench'], ['stop', 'workbench']):
            subprocess.run([*command, *action], env=self.env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, check=True, timeout=12)
        forward = f'127.0.0.1:{self.port}:127.0.0.1:8000'
        self.assertIn(forward, self.attempts()[0]['args'])
        self.assertFalse(self.status('workbench')['running'])

    def test_killed_ssh_child_reconnects_without_restarting_supervisor(self):
        self.run_tunnel('ensure', 'web', *self.profile, '--wait', '5')
        supervisor = self.status()['pid']
        os.kill(self.attempts()[0]['pid'], signal.SIGKILL)
        self.await_condition(lambda: len(self.attempts()) >= 2 and self.status()['ready'])
        self.assertEqual(self.status()['pid'], supervisor)

    def test_widget_path_recovers_expired_kerberos_ticket_with_local_helper(self):
        self.env['PATH'] = os.pathsep.join(
            path for path in self.env['PATH'].split(os.pathsep) if path != str(Path.home() / '.local/bin'))
        (self.home / 'config/ssh/kerberos').write_text('devbox user@EXAMPLE.COM\n')
        helpers = self.home / '.local/bin'
        helpers.mkdir(parents=True)
        scripts = {
            self.bin / 'klist': """#!/bin/sh
if [ "$1" = -s ]; then test -f "$TEST_HOME/ticket"; exit; fi
printf 'Default principal: user@EXAMPLE.COM\nkrbtgt/EXAMPLE.COM@EXAMPLE.COM\n'
""",
            self.bin / 'kinit': '#!/bin/sh\nexit 1\n',
            helpers / 'kinit-auto-login': """#!/bin/sh
[ "$*" = 'renew --principal user@EXAMPLE.COM' ] || exit 1
if [ ! -f "$TEST_HOME/attempted-renewal" ]; then
    touch "$TEST_HOME/attempted-renewal"
    exit 1
fi
touch "$TEST_HOME/ticket"
""",
        }
        for path, script in scripts.items():
            path.write_text(script)
            path.chmod(0o755)

        self.run_tunnel('ensure', 'web', *self.profile, '--wait', '5')

        self.assertTrue((self.home / 'ticket').exists())
        self.assertTrue(self.status()['ready'])
        self.assertIn('PreferredAuthentications=gssapi-with-mic', self.attempts()[0]['args'])

    def test_kerberos_error_is_reported_from_current_worker_only(self):
        with patch.dict(os.environ, self.env):
            tunnel = MODULE.Tunnel('web')
        failure = 'FAIL Cannot refresh the configured TGT unattended; run ssh-connect interactively to obtain it.\n'
        tunnel.log.write_text('starting tunnel\n' + failure + 'starting tunnel\n')
        self.assertFalse(tunnel.kerberos_refresh_failed())
        with tunnel.log.open('a') as stream:
            stream.write(failure)
        status = {'ready': False, 'running': True, 'profile': {'host': 'devbox'}}
        with (patch.object(tunnel, 'status', return_value=status),
              patch.object(sys, 'stderr', new_callable=io.StringIO) as stderr):
            self.assertEqual(tunnel.wait(0), 75)
            self.assertIn('Kerberos ticket could not be renewed yet', stderr.getvalue())
            self.assertIn('ssh-connect connect devbox', stderr.getvalue())

    def test_timeout_leaves_background_retries_and_manual_reconnect_is_immediate(self):
        (self.home / 'offline').touch()
        self.run_tunnel('ensure', 'web', *self.profile, '--wait', '.1', expected=75)
        self.await_condition(lambda: len(self.attempts()) >= 2)
        old_pid = self.status()['pid']
        self.assertTrue(self.status()['running'])
        self.assertFalse(self.status()['ready'])
        (self.home / 'offline').unlink()
        before = time.monotonic()
        self.run_tunnel('reconnect', 'web', '--wait', '5')
        self.assertLess(time.monotonic() - before, 2)
        self.assertNotEqual(self.status()['pid'], old_pid)
        self.assertTrue(self.status()['ready'])

    def test_retry_now_restarts_an_unready_owned_tunnel(self):
        (self.home / 'offline').touch()
        self.run_tunnel('ensure', 'web', *self.profile, '--wait', '.1', expected=75)
        log = self.home / 'state/ssh-tunnel/web/ssh.log'
        self.await_condition(lambda: log.exists() and 'tunnel disconnected' in log.read_text())
        old_pid = self.status()['pid']
        (self.home / 'offline').unlink()
        self.run_tunnel('ensure', 'web', *self.profile, '--retry-now', '--wait', '5')
        self.assertNotEqual(self.status()['pid'], old_pid)

    def test_occupied_port_is_preserved_and_profile_changes_are_rejected(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', self.port))
            listener.listen()
            result = self.run_tunnel('ensure', 'web', *self.profile, expected=1)
            self.assertIn('already in use', result.stderr)
            self.assertFalse(self.status()['running'])
            self.assertFalse(self.attempts())
        self.run_tunnel('ensure', 'web', *self.profile, '--wait', '5')
        original = self.status()['pid']
        result = self.run_tunnel('ensure', 'web', *self.profile, '--remote-port', '1234', expected=1)
        self.assertIn('different running profile', result.stderr)
        self.assertEqual(self.status()['pid'], original)

    def test_stale_pid_or_nonleader_is_never_signalled(self):
        unrelated = subprocess.Popen(['sleep', '30'], start_new_session=True)
        self.addCleanup(unrelated.wait)
        self.addCleanup(unrelated.terminate)
        self.status()
        record = self.home / 'state/ssh-tunnel/web/worker.json'
        record.write_text(json.dumps({'pid': unrelated.pid, 'start': 'stale'}))
        self.run_tunnel('stop', 'web')
        self.assertIsNone(unrelated.poll())
        child = subprocess.Popen(['sleep', '30'])
        self.addCleanup(child.wait)
        self.addCleanup(child.terminate)
        record.write_text(json.dumps({'pid': child.pid, 'start': MODULE.process_token(child.pid)}))
        self.run_tunnel('stop', 'web')
        self.assertIsNone(child.poll())
        self.assertFalse(record.exists())

    def test_http_readiness_requires_response_through_the_tunnel(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', self.port))
            listener.listen()
            profile = {'local_port': self.port, 'http_url': None}
            self.assertTrue(MODULE.ready(profile))
            profile['http_url'] = f'http://localhost:{self.port}/'
            self.assertFalse(MODULE.ready(profile))

    def test_mac_process_identity_uses_start_time_and_ignores_zombies(self):
        from unittest import mock
        with mock.patch.object(MODULE.Path, 'exists', return_value=False), \
                mock.patch.object(MODULE.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, 'Wed Nov 25 10:01:02 2026 S\n')
            self.assertEqual(MODULE.process_token(123), 'Wed Nov 25 10:01:02 2026')
            run.return_value = subprocess.CompletedProcess([], 0, 'Wed Nov 25 10:01:02 2026 Z\n')
            self.assertIsNone(MODULE.process_token(123))


if __name__ == '__main__':
    unittest.main()
