"""Configure and launch a Chrome PWA through a local Termux SSH tunnel."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile


def port(prompt, default):
    value = int(input(f'{prompt} [{default}]: ').strip() or default)
    if 1 <= value <= 65535:
        return value
    raise ValueError('端口必须在 1–65535 之间')


def write_private(path, content, mode):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.close()
            temporary.chmod(mode)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def install():
    if not shutil.which('ssh'):
        raise RuntimeError('请先在 Termux 安装 openssh（pkg install openssh）')
    ssh_host = input('SSH 主机或 ~/.ssh/config 中的别名: ').strip()
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.@-]*', ssh_host):
        raise ValueError('请输入有效的 SSH 主机名或别名')
    local_port = port('手机本地端口', 7080)
    remote_host = input('SSH 主机侧的服务地址 [127.0.0.1]: ').strip() or '127.0.0.1'
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', remote_host):
        raise ValueError('请输入远端服务的主机名或 IPv4 地址')
    remote_port = port('远端服务端口', local_port)

    name = f'pwa-tunnel-{local_port}'
    config_root = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    profile = config_root / 'ssh-tunnel' / 'launchers' / f'{name}.json'
    shortcut = Path.home() / '.shortcuts' / name
    command = shlex.join((sys.executable, str(Path(__file__).resolve()), 'open', str(profile)))
    shell = Path(sys.executable).parent / 'sh'
    bin_dir = shlex.quote(str(shell.parent))
    shortcut_text = f'#!{shell}\nexport PATH={bin_dir}:$PATH\nexec {command}\n'
    if shortcut.exists() and shortcut.read_text() != shortcut_text:
        raise RuntimeError(f'已有不同的快捷方式：{shortcut}')
    settings = dict(ssh_host=ssh_host, local_port=local_port, remote_host=remote_host, remote_port=remote_port)
    write_private(profile, json.dumps(settings, indent=2) + '\n', 0o600)
    write_private(shortcut, shortcut_text, 0o700)
    print(f'已安装 Termux:Widget 快捷方式 {name}。首次点击后，在 Chrome 中安装该 PWA。')


def open_pwa(url, selection):
    user = os.environ.get('TERMUX__USER_ID') or str(os.getuid() // 100000)
    package_manager = ['cmd', 'package']
    result = subprocess.run(
        [*package_manager, 'query-activities', '--brief', '--user', user,
         '-a', 'android.intent.action.VIEW', '-c', 'android.intent.category.BROWSABLE',
         '-d', url], capture_output=True, text=True, check=True, timeout=10)
    packages = set(re.findall(r'^\s*(org\.chromium\.webapk\.[A-Za-z0-9_.]+)/',
                              result.stdout, re.MULTILINE))
    if not packages:
        subprocess.run(
            ['termux-open-url', url], check=True, timeout=10)
        print('首次使用请在 Chrome 中打开该地址并选择「安装应用」。')
        return
    package = selection.read_text().strip() if selection.is_file() else ''
    if package not in packages:
        candidates = sorted(packages)
        if len(candidates) == 1:
            package = candidates[0]
        else:
            print(f'多个已安装的 PWA 匹配 {url}。可在 Chrome 的 chrome://webapks 核对包名。')
            for index, candidate in enumerate(candidates, 1):
                print(f'{index}. {candidate}')
            choice = int(input('选择要打开的 PWA（首次选择后会记住）: '))
            if not 1 <= choice <= len(candidates):
                raise ValueError('请选择列表中的编号')
            package = candidates[choice - 1]
            write_private(selection, package + '\n', 0o600)
    result = subprocess.run(
        [*package_manager, 'resolve-activity', '--brief', '--user', user,
         '-a', 'android.intent.action.MAIN', '-c', 'android.intent.category.LAUNCHER',
         '-p', package], capture_output=True, text=True, check=True, timeout=10)
    component = re.search(r'^\s*(' + re.escape(package) + r'/[\w.$]+)\s*$', result.stdout, re.MULTILINE)
    if not component:
        raise RuntimeError(f'无法找到 {package} 的启动入口')
    result = subprocess.run(
        ['am', 'start', '-W', '--user', user, '-a', 'android.intent.action.MAIN',
         '-c', 'android.intent.category.LAUNCHER', '-n', component[1], '-f', '0x10000000'],
        capture_output=True, text=True, timeout=25)
    output = result.stdout + result.stderr
    if result.returncode or re.search(r'error:|exception|denied|status: timeout', output, re.I):
        raise RuntimeError('Android 启动 PWA 失败，请检查 Termux 的后台弹出界面权限。\n' + output)


def launch(profile):
    settings = json.loads(profile.read_text())
    local_port = str(settings['local_port'])
    url = f'http://localhost:{local_port}/'
    helper = Path(__file__).resolve().parents[1] / 'shell' / 'ssh-tunnel.py'
    result = subprocess.run(
        [sys.executable, '-B', str(helper), 'ensure', profile.stem,
         '--host', settings['ssh_host'], '--local-port', local_port,
         '--remote-host', settings['remote_host'], '--remote-port', str(settings['remote_port']),
         '--http-url', url, '--retry-now'], timeout=40)
    if result.returncode == 0:
        open_pwa(url, profile.with_suffix('.webapk'))
    return result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('install')
    commands.add_parser('open').add_argument('profile', type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'install':
            install()
            return 0
        return launch(args.profile)
    except (EOFError, OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'PWA 隧道：{exc or "配置已取消"}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
