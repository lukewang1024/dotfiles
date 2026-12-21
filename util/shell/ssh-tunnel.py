"""Named background forwards; ssh-connect owns authentication and retry policy."""
import argparse
import contextlib
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit


class TunnelError(RuntimeError):
    pass


def worker_environment():
    env = dict(os.environ)
    for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY'):
        value = env.get(name) or env.get(name.lower())
        if value is not None:
            env[name] = env[name.lower()] = value
    # A Widget process can start without shell initialization. Find installed
    # credential helpers without changing the precedence of caller tools.
    paths = os.get_exec_path(env)
    local_bin = str(Path.home() / '.local/bin')
    if local_bin not in paths:
        env['PATH'] = os.pathsep.join([*paths, local_bin])
    return env


def process_token(pid):
    """Bind ownership to the process start time, never a reusable PID alone."""
    try:
        if Path('/proc/self/stat').exists():
            fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
            return None if fields[0] == 'Z' else fields[19]
        result = subprocess.run(
            ['ps', '-p', str(pid), '-o', 'lstart=', '-o', 'stat='],
            env=dict(os.environ, LC_ALL='C'), capture_output=True, text=True,
            timeout=3, check=False)
        start, state = result.stdout.strip().rsplit(None, 1)
        return start if result.returncode == 0 and not state.startswith('Z') else None
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def write_json(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, sort_keys=True) + '\n')
    temporary.replace(path)


class Tunnel:
    def __init__(self, name):
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}', name):
            raise TunnelError('Name must use letters, digits, underscore, dot or dash.')
        self.name = name
        state = Path(os.environ.get('XDG_STATE_HOME', Path.home() / '.local/state'))
        self.directory = state / 'ssh-tunnel' / name
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.directory.chmod(0o700)
        self.profile_path = self.directory / 'profile.json'
        self.worker_path = self.directory / 'worker.json'
        self.log = self.directory / 'ssh.log'

    @contextlib.contextmanager
    def locked(self):
        with (self.directory / 'lock').open('a') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            yield

    def owned_pid(self):
        record = read_json(self.worker_path)
        if not isinstance(record, dict):
            return None
        pid, token = record.get('pid'), record.get('start')
        if not isinstance(pid, int) or pid <= 1 or not token:
            return None
        if process_token(pid) != token:
            return None
        try:
            return pid if os.getpgid(pid) == pid else None
        except ProcessLookupError:
            return None

    def stop(self):
        pid = self.owned_pid()
        if pid is not None:
            try:
                os.killpg(pid, signal.SIGTERM)
                deadline = time.monotonic() + 3
                while self.owned_pid() == pid and time.monotonic() < deadline:
                    time.sleep(.05)
                if self.owned_pid() == pid:
                    os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.worker_path.unlink(missing_ok=True)

    def profile(self):
        profile = read_json(self.profile_path)
        if not isinstance(profile, dict):
            raise TunnelError(f'No saved profile for {self.name}; run ensure first.')
        return profile

    def status(self):
        profile = read_json(self.profile_path)
        pid = self.owned_pid()
        return {'name': self.name, 'running': pid is not None, 'pid': pid,
                'ready': pid is not None and bool(profile) and ready(profile),
                'profile': profile, 'log': str(self.log)}

    def start(self, profile):
        if listening(profile['local_port']):
            raise TunnelError(f"Local port {profile['local_port']} is already in use; refusing to replace its listener.")
        env = worker_environment()
        config = subprocess.run(['ssh', '-G', profile['host']], env=env,
                                capture_output=True, text=True, timeout=15)
        if config.returncode:
            raise TunnelError('Cannot inspect SSH host settings: ' + config.stderr.strip())
        # A named tunnel owns only its requested forward. Keep routing/authentication
        # settings, including ProxyJump, without inheriting other host forwards.
        lines = [line for line in config.stdout.splitlines()
                 if line.split() and line.split()[0].lower() not in
                 ('localforward', 'remoteforward', 'dynamicforward')]
        config_path = self.directory / 'ssh.conf'
        config_path.write_text('\n'.join(lines) + '\n')
        write_json(self.profile_path, profile)
        if self.log.exists() and self.log.stat().st_size > 1024 * 1024:
            self.log.replace(self.log.with_suffix('.log.old'))
        remote = profile['remote_host']
        if ':' in remote:
            remote = '[' + remote + ']'
        forward = f"127.0.0.1:{profile['local_port']}:{remote}:{profile['remote_port']}"
        entry = Path(__file__).resolve().with_name('ssh-connect')
        command = ['sh', str(entry), 'connect', profile['host'], '--tunnel', '--',
                   '-F', str(config_path), '-L', forward]
        with self.log.open('a') as output:
            output.write(time.strftime('%Y-%m-%d %H:%M:%S ') + 'starting tunnel\n')
            output.flush()
            child = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                     stdout=output, stderr=output, env=env,
                                     start_new_session=True)
        token = process_token(child.pid)
        if not token:
            child.wait(timeout=3)
            raise TunnelError(f'SSH worker exited during startup; see {self.log}.')
        try:
            write_json(self.worker_path, {'pid': child.pid, 'start': token})
        except OSError:
            os.killpg(child.pid, signal.SIGTERM)
            child.wait(timeout=3)
            raise

    def ensure(self, profile, retry_now=False):
        pid = self.owned_pid()
        if pid is not None:
            if self.profile() != profile:
                raise TunnelError('This name already has a different running profile; stop it first.')
            if not retry_now or ready(profile):
                return
            self.stop()
        self.start(profile)

    def kerberos_refresh_failed(self):
        try:
            with self.log.open('rb') as stream:
                stream.seek(max(0, stream.seek(0, os.SEEK_END) - 8192))
                output = stream.read(8192)
        except OSError:
            return False
        # Logs are reused. An earlier worker's error must not fail a new attempt.
        _, _, attempt = output.rpartition(b'starting tunnel\n')
        return any(line.startswith(b'FAIL Cannot refresh the configured TGT unattended;')
                   for line in attempt.splitlines())

    def wait(self, timeout):
        deadline = time.monotonic() + timeout
        while True:
            status = self.status()
            if status['ready']:
                print(f"{self.name}: ready (pid {status['pid']})")
                return 0
            if not status['running']:
                raise TunnelError(f'SSH worker stopped; see {self.log}.')
            if time.monotonic() >= deadline:
                if self.kerberos_refresh_failed():
                    host = status['profile']['host']
                    print(f'{self.name}: Kerberos ticket could not be renewed yet. Automatic retries continue. '
                          f'Check access to the Kerberos server. If sign-in is needed, run '
                          f'ssh-connect connect {host}. See {self.log}.', file=sys.stderr)
                else:
                    print(f'{self.name}: connecting; automatic retries continue. '
                          f'See {self.log}; use ssh-tunnel reconnect {self.name} to retry now.', file=sys.stderr)
                return 75
            time.sleep(.1)


def listening(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=.3):
            return True
    except OSError:
        return False


def ready(profile):
    url = profile.get('http_url')
    if not url:
        return listening(profile['local_port'])
    parsed = urlsplit(url)
    connection = http.client.HTTPConnection('127.0.0.1', profile['local_port'], timeout=1)
    try:
        connection.request('GET', (parsed.path or '/') + ('?' + parsed.query if parsed.query else ''),
                           headers={'Host': parsed.netloc})
        connection.getresponse().close()
        return True
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def port_number(value):
    number = int(value)
    if not 1 <= number <= 65535:
        raise argparse.ArgumentTypeError('Port must be between 1 and 65535.')
    return number


def wait_seconds(value):
    number = float(value)
    if not 0 <= number <= 300:
        raise argparse.ArgumentTypeError('Wait must be between 0 and 300 seconds.')
    return number


def make_profile(args):
    for value in (args.host, args.remote_host):
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.:-]*', value):
            raise TunnelError('Hosts must be SSH aliases, hostnames or IP addresses.')
    if args.http_url:
        parsed = urlsplit(args.http_url)
        if (parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1')
                or parsed.port != args.local_port or parsed.username or parsed.password
                or parsed.fragment):
            raise TunnelError('--http-url must be an HTTP loopback URL using the local port.')
    return {'host': args.host, 'local_port': args.local_port,
            'remote_host': args.remote_host, 'remote_port': args.remote_port or args.local_port,
            'http_url': args.http_url}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    ensure = actions.add_parser('ensure', aliases=['start'], help='Start or reuse a named tunnel.')
    ensure.add_argument('name')
    ensure.add_argument('--host', required=True)
    ensure.add_argument('--local-port', required=True, type=port_number)
    ensure.add_argument('--remote-host', default='127.0.0.1')
    ensure.add_argument('--remote-port', type=port_number)
    ensure.add_argument('--http-url', help='Check an HTTP response through the tunnel before returning ready.')
    ensure.add_argument('--wait', type=wait_seconds, default=25)
    ensure.add_argument('--retry-now', action='store_true', help='Restart an owned, unready tunnel immediately.')
    reconnect = actions.add_parser('reconnect', help='Immediately restart the saved profile.')
    reconnect.add_argument('name')
    reconnect.add_argument('--wait', type=wait_seconds, default=25)
    status = actions.add_parser('status')
    status.add_argument('name')
    status.add_argument('--json', action='store_true')
    stop = actions.add_parser('stop')
    stop.add_argument('name')
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        tunnel = Tunnel(args.name)
        if args.action == 'status':
            result = tunnel.status()
            if args.json:
                print(json.dumps(result, sort_keys=True))
            else:
                state = 'ready' if result['ready'] else 'connecting' if result['running'] else 'stopped'
                print(f'{args.name}: {state}; log: {tunnel.log}')
            return 0 if result['ready'] else 1
        with tunnel.locked():
            if args.action == 'stop':
                tunnel.stop()
                print(f'{args.name}: stopped')
                return 0
            if args.action == 'reconnect':
                profile = tunnel.profile()
                tunnel.stop()
                tunnel.start(profile)
            else:
                tunnel.ensure(make_profile(args), retry_now=args.retry_now)
        # Do not hold the mutation lock while waiting: stop/reconnect must remain usable.
        return tunnel.wait(args.wait)
    except (TunnelError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f'ssh-tunnel: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
