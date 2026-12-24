"""Configure and open a PWA through a local SSH tunnel."""

import argparse
import base64
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile


NAME_PATTERN = r'[A-Za-z0-9_][A-Za-z0-9_-]{0,63}'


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


def config_root():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'ssh-tunnel' / 'launchers'


def profile_path(value):
    if re.fullmatch(NAME_PATTERN, value):
        return config_root() / f'{value}.json'
    if Path(value).suffix == '.json':
        return Path(value).expanduser()
    raise argparse.ArgumentTypeError('請指定已配置的隧道名稱或 JSON 檔案')


def termux():
    return bool(sys.platform == 'android' or os.environ.get('TERMUX_VERSION') or
                os.environ.get('PREFIX') == '/data/data/com.termux/files/usr')


def wsl():
    return bool(os.environ.get('WSL_DISTRO_NAME') or os.environ.get('WSL_INTEROP'))


def windows_executable(name):
    found = shutil.which(name)
    if found:
        return found
    candidates = [Path('/mnt/c/Windows/System32') / name]
    if name.lower() == 'powershell.exe':
        candidates.insert(0, Path('/mnt/c/Windows/System32/WindowsPowerShell/v1.0') / name)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError(f'WSL interop command unavailable: {name}')


def powershell_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def run_powershell(script):
    encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
    result = subprocess.run(
        [windows_executable('powershell.exe'), '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
        capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip() or 'Windows operation failed')
    return result.stdout.strip()


def pwa_command_path():
    return Path.home() / '.local/bin/pwa-tunnel'


def desktop_shortcut(name):
    if termux():
        return None
    if wsl():
        wsl_exe = windows_executable('wsl.exe')
        converted = subprocess.run(['wslpath', '-w', wsl_exe], capture_output=True, text=True, check=True, timeout=10)
        distro = os.environ.get('WSL_DISTRO_NAME')
        if not distro:
            raise RuntimeError('WSL_DISTRO_NAME is unavailable; cannot target the current WSL distribution')
        arguments = subprocess.list2cmdline([
            '--distribution', distro, '--exec', str(pwa_command_path()), 'open', name])
        shortcut_name = f'PWA Tunnel - {name}.lnk'
        script = '\n'.join((
            "$desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)",
            f'$shortcutPath = Join-Path $desktop {powershell_literal(shortcut_name)}',
            '$shell = New-Object -ComObject WScript.Shell',
            f'$targetPath = {powershell_literal(converted.stdout.strip())}',
            f'$arguments = {powershell_literal(arguments)}',
            'if (Test-Path -LiteralPath $shortcutPath) {',
            '  $existing = $shell.CreateShortcut($shortcutPath)',
            '  if ($existing.TargetPath -ne $targetPath -or $existing.Arguments -ne $arguments) {',
            "    throw 'A different shortcut already uses this name.'",
            '  }',
            '}',
            '$shortcut = $shell.CreateShortcut($shortcutPath)',
            '$shortcut.TargetPath = $targetPath',
            '$shortcut.Arguments = $arguments',
            '$shortcut.WorkingDirectory = $env:USERPROFILE',
            f'$shortcut.Description = {powershell_literal("Start the SSH tunnel and open " + name)}',
            '$shortcut.Save()',
            'Write-Output $shortcutPath',
        ))
        return run_powershell(script).splitlines()[-1]
    if sys.platform == 'darwin':
        desktop = Path.home() / 'Desktop'
        shortcut = desktop / f'PWA Tunnel - {name}.command'
        content = ('#!/bin/sh\n# Managed by dotfiles pwa-tunnel.\n'
                   f'exec {shlex.quote(str(pwa_command_path()))} open {shlex.quote(name)}\n')
    else:
        desktop = None
        helper = shutil.which('xdg-user-dir')
        if helper:
            result = subprocess.run([helper, 'DESKTOP'], capture_output=True, text=True, check=False, timeout=10)
            if result.returncode == 0 and result.stdout.strip():
                desktop = Path(result.stdout.strip()).expanduser()
        desktop = desktop or Path.home() / 'Desktop'
        shortcut = desktop / f'PWA Tunnel - {name}.desktop'
        command = ' '.join((desktop_exec_arg(str(pwa_command_path())), 'open', desktop_exec_arg(name)))
        content = ('# Managed by dotfiles pwa-tunnel.\n[Desktop Entry]\nType=Application\n'
                   f'Name=PWA Tunnel - {name}\nComment=Start the SSH tunnel and open the PWA\n'
                   f'Exec={command}\nTerminal=true\nIcon=web-browser\n'
                   'Categories=Network;WebBrowser;\n')
    desktop.mkdir(parents=True, exist_ok=True)
    if shortcut.exists():
        current = shortcut.read_text(encoding='utf-8')
        if 'Managed by dotfiles pwa-tunnel' not in current:
            raise RuntimeError(f'A different desktop shortcut already exists: {shortcut}')
    write_private(shortcut, content, 0o700)
    if sys.platform != 'darwin' and shutil.which('gio'):
        subprocess.run(['gio', 'set', str(shortcut), 'metadata::trusted', 'true'], check=False, timeout=10)
    return str(shortcut)


def desktop_exec_arg(value):
    value = value.replace('%', '%%').replace('\\', '\\\\').replace('"', '\\"')
    value = value.replace('`', '\\`').replace('$', '\\$')
    return '"' + value + '"'


def desktop_app(value):
    app = Path(value).expanduser().resolve()
    if sys.platform == 'darwin':
        if app.suffix != '.app' or not app.is_dir():
            raise ValueError('請輸入已安裝的 PWA .app 路徑')
    elif app.suffix != '.desktop' or not app.is_file():
        raise ValueError('請輸入已安裝的 PWA .desktop 路徑')
    return app


def install(name):
    if not shutil.which('ssh'):
        raise RuntimeError('請先安裝 OpenSSH 客戶端')
    ssh_host = input('SSH 主机或 ~/.ssh/config 中的别名: ').strip()
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', ssh_host):
        raise ValueError('请输入有效的 SSH 主机名或别名')
    local_port = port('本機端口', 7080)
    remote_host = input('SSH 主机侧的服务地址 [127.0.0.1]: ').strip() or '127.0.0.1'
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', remote_host):
        raise ValueError('请输入远端服务的主机名或 IPv4 地址')
    remote_port = port('远端服务端口', local_port)

    name = name or f'pwa-tunnel-{local_port}'
    profile = profile_path(name)
    settings = dict(ssh_host=ssh_host, local_port=local_port, remote_host=remote_host, remote_port=remote_port)
    android = termux()
    if android:
        shortcut, shortcut_text = widget(name, profile)
    else:
        command = 'open' if sys.platform == 'darwin' else 'gio launch'
        value = input(f'已安裝的 PWA 路徑（{command} 可開啟，留空用瀏覽器）: ').strip()
        if value:
            settings['app'] = str(desktop_app(value))
    write_private(profile, json.dumps(settings, indent=2) + '\n', 0o600)
    if android:
        write_private(shortcut, shortcut_text, 0o700)
        print(f'已安裝 Termux:Widget 捷徑 {name}。首次使用請在 Chrome 安裝該 PWA。')
    else:
        print(f'桌面快捷方式已创建：{desktop_shortcut(name)}')
    print(f'啟動隧道及 PWA：pwa-tunnel open {name}')


def widget(name, profile):
    shortcut = Path.home() / '.shortcuts' / name
    entry = Path(__file__).resolve().parents[1] / 'termux' / 'pwa-tunnel.py'
    command = shlex.join((sys.executable, str(entry), 'open', str(profile)))
    shell = Path(sys.executable).parent / 'sh'
    bin_dir = shlex.quote(str(shell.parent))
    shortcut_text = f'#!{shell}\nexport PATH={bin_dir}:$PATH\nexec {command}\n'
    if shortcut.is_symlink() or (shortcut.exists() and shortcut.read_text() != shortcut_text):
        raise RuntimeError(f'已有不同的快捷方式：{shortcut}')
    return shortcut, shortcut_text


def open_android_pwa(url, selection):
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


def open_desktop(url, app):
    if wsl() and not app:
        subprocess.run([windows_executable('cmd.exe'), '/C', 'start', '', url], check=True, timeout=25)
        return
    if app:
        path = str(desktop_app(app))
        command = ['open', path] if sys.platform == 'darwin' else ['gio', 'launch', path]
    else:
        command = ['open' if sys.platform == 'darwin' else 'xdg-open', url]
    subprocess.run(command, check=True, timeout=25)


def tunnel(*args):
    helper = Path(__file__).with_name('ssh-tunnel.py')
    return subprocess.run([sys.executable, '-B', str(helper), *args], timeout=40).returncode


def launch(profile, no_open):
    settings = json.loads(profile.read_text())
    local_port = str(settings['local_port'])
    url = f'http://localhost:{local_port}/'
    status = tunnel(
        'ensure', profile.stem, '--host', settings['ssh_host'], '--local-port', local_port,
        '--remote-host', settings['remote_host'], '--remote-port', str(settings['remote_port']),
        '--http-url', url, '--retry-now')
    if status == 0 and not no_open:
        if termux():
            open_android_pwa(url, profile.with_suffix('.webapk'))
        else:
            open_desktop(url, settings.get('app'))
    return status


def main(*, widget=False):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    setup = commands.add_parser('install')
    setup.add_argument('name', nargs='?')
    launch_parser = commands.add_parser('open')
    launch_parser.add_argument('profile', type=profile_path)
    launch_parser.add_argument('--no-open', action='store_true', help='Start the tunnel without opening the app')
    for action in ('status', 'stop'):
        commands.add_parser(action).add_argument('profile', type=profile_path)
    args = parser.parse_args()
    try:
        if args.command == 'install':
            if args.name and not re.fullmatch(NAME_PATTERN, args.name):
                raise ValueError('隧道名稱須以英數字或底線開頭，最多 64 個字元，可包含連字號')
            install(args.name)
            return 0
        if args.command == 'open':
            if widget:
                print('正在連線，請稍候…', flush=True)
            status = launch(args.profile, args.no_open)
        else:
            status = tunnel(args.command, args.profile.stem)
    except (EOFError, OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'PWA 隧道：{exc or "配置已取消"}', file=sys.stderr)
        status = 1
    if status and widget and args.command == 'open' and sys.stdin.isatty():
        try:
            input('連線或啟動失敗。按 Enter 關閉。')
        except (EOFError, KeyboardInterrupt):
            pass
    return status


if __name__ == '__main__':
    sys.exit(main(widget=globals().get('TERMUX_WIDGET', False)))
