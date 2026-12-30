"""OS-specific operations under the shared Python task/command runner."""
from __future__ import annotations

import hashlib
import json
import platform as host_platform
from pathlib import Path
import re
import sys

from .engine import Failure, Skip
from .tasks import DATA, PACKAGES, install, links, packages, platform_packages, sequence, task


@task()
def apply_linux_app_configs(c):
    c.task('apply_nix_app_configs')
    links(c, 'linux/apply_linux_app_configs')
    for unit in (c.repo / 'config/systemd/user').iterdir():
        if unit.is_file():
            c.link(unit, c.config / 'systemd/user' / unit.name)
    c.mkdir(c.cache / 'polipo')
    c.mkdir(c.home / 'Recordings')
    custom = c.repo / 'config/x/.Xresources.d/custom'
    if not custom.exists():
        c.write(custom, '')
    for desktop in ('i3-systemd', 'xfce-systemd'):
        c.copy(c.repo / 'config/xsessions' / (desktop + '.desktop'), Path('/usr/share/xsessions') / (desktop + '.desktop'), privileged=True)
    c.command('fc-cache', '-f', '-v')


@task()
def fix_ENOSPC(c):
    target = Path('/etc/sysctl.d/40-max-user-watches.conf')
    # Parallel agents need separate instances as well as enough watched paths.
    c.write(target, 'fs.inotify.max_user_watches=524288\nfs.inotify.max_user_instances=1024\n',
            mode=0o644, privileged=True)
    c.command('sudo', 'sysctl', '--load', str(target))


@task()
def fix_locale(c):
    locale_source = Path('/usr/share/i18n/locales/en_US')
    utf8_charmap = Path('/usr/share/i18n/charmaps/UTF-8.gz')
    if not locale_source.is_file() or not utf8_charmap.is_file():
        c.command('sudo', 'apt', 'update')
        c.command('sudo', 'apt', 'install', '-y', 'locales')
    c.command('sudo', 'localedef', '-i', 'en_US', '-f', 'UTF-8', 'en_US.UTF-8')


@task()
def install_st(c):
    dest = c.cache / 'dotfiles/st'
    c.sync_repo(dest, 'https://github.com/lukewang1024/st')
    c.command('sudo', 'make', 'install', cwd=dest)


@task()
def install_flatpak_packages(c):
    raise Skip('The Flatpak package list is empty')


@task()
def config_pacman(c):
    c.command('timedatectl', 'set-ntp', 'true')
    c.command('sudo', 'pacman-mirrors', '-c', 'Hong_Kong,Taiwan')


@task()
def set_default_apps(c):
    for mime in ('text/html', 'x-scheme-handler/http', 'x-scheme-handler/https'):
        c.command('xdg-mime', 'default', 'firefox.desktop', mime)
    c.command('xdg-mime', 'default', 'Thunar.desktop', 'inode/directory')


@task()
def setup_fcitx_rime(c):
    install(c, 'apt', packages('debian/setup_fcitx_rime'))
    c.command('im-config', '-n', 'fcitx')
    c.command('systemctl', '--user', 'daemon-reload')
    c.command('systemctl', '--user', 'enable', 'fcitx.service')
    c.note('Log out and back in to activate fcitx-rime.')


@task()
def debian_add_PPAs(c, *ppas):
    for ppa in ppas or packages('debian/prepare_debian_env_gui_extra', 'ppas'):
        c.command('sudo', 'add-apt-repository', '-y', ppa)


WINC_VERSION = '0.4.0'
WINC_DEBS = {
    'amd64': ('x64', 'b41f2f9d15b7cf090285f8a7755f0ee30917716e0a0eb7cd38a6a937068a4834'),
    'arm64': ('arm64', 'a47736f88c5cccdde5e934e643a658629de4a58f3d2072622b2f2c04d23d7f64'),
}


@task()
def install_debian_winc(c):
    if c.platform != 'debian':
        raise Skip('Winc deb packages require Debian or Ubuntu')
    arch = c.command('dpkg', '--print-architecture', capture=True).strip()
    if c.dry_run:
        arch = 'arm64' if host_platform.machine().lower() in ('aarch64', 'arm64') else 'amd64'
    if arch not in WINC_DEBS:
        raise Skip(f'No Winc deb for {arch}')
    installed = c.command('dpkg-query', '-W', '-f=${Status} ${Version}', 'winc',
                          capture=True, check=False).strip()
    if ' ok installed ' in installed and c.command(
            'dpkg', '--compare-versions', installed.split()[-1], 'ge', WINC_VERSION, check=False) == 0:
        raise Skip('Keeping the installed Winc version')
    cpu, digest = WINC_DEBS[arch]
    name = f'Winc-{WINC_VERSION}-linux-{cpu}.deb'
    deb = c.cache / 'dotfiles' / name
    if c.dry_run or not _sha256_matches(deb, digest):
        c.download(f'https://github.com/DEEIX-AI/Winc/releases/download/v{WINC_VERSION}/{name}', deb)
        if not c.dry_run and not _sha256_matches(deb, digest):
            raise Failure('Winc package checksum mismatch')
    if c.command('dpkg-deb', '--info', deb, check=False):
        raise Skip('Cannot read the Winc package. Use a dpkg build with zstd support.')
    c.command('sudo', 'apt', 'install', '-y', deb)


def linux_category(c, platform, tier):
    group = platform + '/prepare_' + platform + '_env_' + tier
    if platform == 'debian' and tier == 'gui_extra':
        c.task('debian_add_PPAs')
        key = c.download('https://download.sublimetext.com/sublimehq-pub.gpg', c.cache / 'dotfiles/sublimehq-pub.asc')
        c.command('sudo', 'mkdir', '-p', '/etc/apt/keyrings')
        c.copy(key, '/etc/apt/keyrings/sublimehq-pub.asc', privileged=True)
        c.write('/etc/apt/sources.list.d/sublime-text.sources',
                'Types: deb\nURIs: https://download.sublimetext.com/\nSuites: apt/stable/\nSigned-By: /etc/apt/keyrings/sublimehq-pub.asc\n',
                mode=0o644, privileged=True)
    selected = packages(group)
    if platform == 'arch' and tier == 'gui_core' and c.command('pacman', '-Si', 'winc', check=False):
        c.note('Skipping Winc because it is unavailable in the configured pacman repositories.')
        selected = [name for name in selected if name != 'winc']
    install(c, 'apt' if platform == 'debian' else 'pacman', selected)
    if platform == 'debian' and tier == 'gui_core':
        c.task('install_debian_winc')
    if platform == 'arch':
        if tier.startswith('cli'):
            c.command('yay', '--save', '--nocleanmenu', '--nodiffmenu', '--noupgrademenu', '--noremovemake')
        install(c, 'aur', packages(group, index=1))
    if tier == 'cli_core':
        c.task('install_linuxbrew')
        c.task('install_linux_brew_core_packages' if platform == 'debian' else 'install_nix_brew_runtimes')
        sequence(c, 'core_env_setup')
        if not c.wsl:
            c.task('apply_linux_app_configs')
        c.task('fix_ENOSPC')
    elif tier == 'cli_extra':
        if platform == 'debian':
            c.task('install_linux_brew_extra_packages')
        c.task('extra_env_setup')
        if platform == 'arch':
            c.command('sudo', 'systemctl', 'enable', '--now', 'snapd.socket')
    elif tier == 'gui_core':
        if platform == 'debian':
            c.task('setup_fcitx_rime')
        else:
            sequence(c, 'install_st', 'set_default_apps')
    elif platform == 'debian':
        c.task('install_st')


@task()
def setup_arch_gaming(c):
    install(c, 'pacman', packages('arch/setup_arch_gaming'))
    install(c, 'aur', packages('arch/setup_arch_gaming', index=1))


@task()
def prepare_chromeos(c):
    if not c.exists('crew'):
        c.installer('https://git.io/vddgY', 'bash')
    c.command('crew', 'update')
    c.command('crew', 'upgrade')
    install(c, 'crew', packages('chromeos/prepare_chromeos'))
    c.task('env_setup')


@task()
def check_admin(c):
    groups = c.command('id', '-G', capture=True)
    if not c.dry_run and not ({'544', '0'} & set(groups.split())):
        raise Failure('Run Cygwin from an administrator terminal')


@task()
def setup_cygwin_env(c):
    dest = Path('/etc/fstab')
    if dest.exists():
        text = dest.read_text(encoding='utf-8').replace('none /cygdrive cygdrive binary,posix=0,user 0 0', 'none / cygdrive binary,posix=0,user 0 0')
        c.backup(dest)
        c.write(dest, text, mode=0o644)
    links(c, 'cygwin/setup_cygwin_env')
    win_home = c.command('cygpath', '-H', capture=True).strip()
    passwd = c.command('mkpasswd', '-l', '-d', '-p', win_home or '<windows-home>', capture=True)
    group = c.command('mkgroup', '-l', '-d', capture=True)
    c.write('/etc/passwd', passwd, mode=0o644)
    c.write('/etc/group', group, mode=0o644)


@task()
def install_sage(c):
    dest = c.data / 'sage'
    c.sync_repo(dest, 'https://github.com/svnpenn/sage')
    c.link(dest, c.home / '.sage')
    c.command(dest / 'install.sh')


@task()
def install_cygwin_packages(c):
    c.command('sage', 'update')
    install(c, 'sage', packages('cygwin/install_cygwin_packages'))


def macos_category(c, tier):
    group = 'macos/prepare_macos_env_' + tier
    if tier == 'cli_core':
        sequence(c, 'install_homebrew', 'install_nix_brew_runtimes', 'install_nix_brew_core_packages')
    elif tier == 'cli_extra':
        c.task('install_nix_brew_extra_packages')
    if tier == 'gui_extra':
        c.command('mas', 'install', *platform_packages(c, group, 'masApps'))
        c.command('mas', 'upgrade')
    for variable, flags in [('pkgs', []), ('casks', ['--cask']), ('no_quarantined_casks', ['--cask', '--no-quarantine'])]:
        if variable in PACKAGES[group]:
            install(c, 'brew', platform_packages(c, group, variable), *flags)
    if tier == 'cli_core':
        c.task('core_env_setup')
    elif tier == 'cli_extra':
        c.task('extra_env_setup')
    elif tier == 'gui_core':
        sequence(c, 'rime_setup', 'set_macos_configs')


@task()
def set_macos_configs(c):
    c.task('apply_nix_app_configs')
    links(c, 'macos/set_macos_configs')
    c.command('defaults', 'write', 'org.hammerspoon.Hammerspoon', 'MJConfigFile', c.config / 'hammerspoon/workbench-init.lua')
    c.copy(c.repo / 'config/RectangleApp/RectangleConfig.json', c.home / 'Library/Application Support/Rectangle/RectangleConfig.json')
    c.command(sys.executable, c.repo / 'config/hyper/migrate_rectangle.py', '--apply')
    c.command(c.repo / 'util/macos/setup-launchagent', '--label', 'com.lukew.rust-target-prune', '--command', str(c.bin / 'rust-target-prune') + ' --apply', '--hours', '3')
    sequence(c, 'setup_alfred_prefs', 'retire_peon_relay_agent', 'brew_multi_user_permission',
             'fix_battery_drain_over_sleep', 'better_macos_defaults')


@task()
def setup_storage_maintenance(c):
    links(c, 'macos/setup_storage_maintenance')
    c.command(c.repo / 'util/macos/setup-launchagent',
              '--label', 'dev.dotfiles.storage-maintain',
              '--command', str(c.bin / 'storage-maintain') + ' --apply',
              '--hours', ','.join(str(hour) for hour in range(24)))


@task()
def setup_alfred_prefs(c):
    if c.command(c.repo / 'util/macos/alfred-prefs-folder', check=False):
        c.note('Open Alfred once, then rerun alfred-prefs-folder.')


@task()
def retire_peon_relay_agent(c):
    if (c.home / 'Library/LaunchAgents/com.lukew.peon-relay.plist').exists():
        c.command(c.repo / 'util/macos/setup-launchagent', '--uninstall', '--label', 'com.lukew.peon-relay')
    for local in (c.home / '.ssh/config', c.home / '.ssh/config.local'):
        if not local.exists() or local.resolve() == (c.repo / 'config/ssh/config').resolve():
            continue
        old = local.read_text(encoding='utf-8')
        new = re.sub(r'^\s*RemoteForward\s+(?:localhost:)?19998(?:\s[^\n]*)?\n?', '', old, flags=re.M)
        if old != new:
            c.write(local, new)


@task()
def brew_multi_user_permission(c):
    values = list(Path('/usr/local').glob('*'))
    if values:
        c.command('sudo', 'chmod', '-R', 'g+w', *values)


@task()
def fix_battery_drain_over_sleep(c):
    c.command('sudo', 'pmset', '-b', 'tcpkeepalive', '0')


@task()
def apply_macos_preference(c, *argv):
    argv = [c.expand(arg) if arg.startswith('~/') or '${HOME}' in arg else arg for arg in argv]
    if c.command(*argv, check=False):
        detail = 'Preference not applied: ' + ' '.join(argv)
        c.note(detail + '; check macOS privacy permissions or set it in System Settings.')
        raise Skip(detail)


@task()
def better_macos_defaults(c):
    c.command('osascript', '-e', 'tell application "System Preferences" to quit')
    c.command('sudo', 'nvram', 'StartupMute=%00')
    # Current macOS removed -kill; compact and refresh app registrations instead.
    c.command('/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister',
              '-gc', '-r', '-apps', 'local,system,user')
    for argv in json.loads((DATA / 'macos-defaults.json').read_text(encoding='utf-8')):
        c.task('apply_macos_preference', *argv)
    c.command('chflags', 'nohidden', c.home / 'Library')
    # Use the supported reset preference rather than deleting OS cache trees.
    c.command('defaults', 'write', 'com.apple.dock', 'ResetLaunchPad', '-bool', 'true')
    c.command('/System/Library/PrivateFrameworks/SystemAdministration.framework/Resources/activateSettings', '-u')
    for app in ('Activity Monitor', 'Address Book', 'Calendar', 'cfprefsd', 'Contacts', 'Dock', 'Finder',
                'Google Chrome Canary', 'Google Chrome', 'Mail', 'Messages', 'Opera', 'Photos', 'Safari', 'SystemUIServer'):
        c.command('killall', app, check=False)
    c.note('Some macOS settings require logout or restart.')


@task()
def install_mac_wechat_plugin(c):
    dest = c.cache / 'dotfiles/WeChatPlugin-MacOS'
    c.sync_repo(dest, 'https://github.com/TKkk-iOSer/WeChatPlugin-MacOS')
    c.command(dest / 'Other/Install.sh', interactive=True)


@task()
def backup_automator_stuff(c):
    for source, target in [('Library/Services', 'Services'), ('Applications/Automator', 'Applications')]:
        c.command('rsync', '-au', str(c.home / source) + '/', c.home / 'Dropbox/Sync/Automator' / target, '--progress')


@task()
def setup_macos_gaming(c):
    install(c, 'brew', platform_packages(c, 'macos/setup_macos_gaming', 'casks'), '--cask')
    c.task('brew_cleanup')


@task()
def install_scoop(c):
    if c.exists('scoop'):
        c.command('scoop', 'update')
    else:
        c.ps('Set-ExecutionPolicy RemoteSigned -Scope CurrentUser -Force')
        c.installer('https://get.scoop.sh', 'powershell', interactive=True)
        c.refresh_path()
    c.command('scoop', 'install', 'git')
    scoop_root = Path(c.env.get('SCOOP') or c.home / 'scoop')
    for bucket in packages('windows/install_scoop', 'buckets'):
        if c.dry_run or not (scoop_root / 'buckets' / bucket).is_dir():
            c.command('scoop', 'bucket', 'add', bucket)
    if c.dry_run or not (scoop_root / 'buckets' / 'customize').is_dir():
        c.command('scoop', 'bucket', 'add', 'customize', 'https://github.com/ChinLong/scoop-customize.git')


@task()
def install_winget(c):
    if not c.exists('winget'):
        c.ps("Start-Process 'ms-appinstaller:?source=https://aka.ms/getwinget'")
        c.prompt('Finish installing App Installer, then press Enter')
        c.refresh_path()
        if not c.dry_run and not c.exists('winget'):
            raise Failure('winget is still unavailable after installing App Installer')


@task()
def set_windows_links(c):
    links(c, 'windows/set_windows_configs')
    c.task('git_hooks_setup')


@task()
def set_windows_configs(c):
    c.command('sudo', 'reg', 'add', r'HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock',
              '/t', 'REG_DWORD', '/f', '/v', 'AllowDevelopmentWithoutDevLicense', '/d', '1')
    c.command('sudo', *c.powershell_argv("$ErrorActionPreference='Stop'; Set-Service ssh-agent -StartupType Automatic"))
    c.task('set_windows_links')
    c.command('git', 'config', '--global', 'core.sshCommand', 'C:/Windows/System32/OpenSSH/ssh.exe')
    c.ps("[Environment]::SetEnvironmentVariable('GIT_SSH', 'C:/Windows/System32/OpenSSH/ssh.exe', 'User')")


def windows_category(c, tier):
    group = 'windows/prepare_windows_env_' + tier
    if tier == 'cli_core':
        sequence(c, 'install_scoop', 'install_winget')
    install(c, 'scoop', packages(group))
    if 'fonts' in PACKAGES[group]:
        install(c, 'scoop-fonts', packages(group, 'fonts'))
    install(c, 'winget', packages(group, 'wingetPkgs'))
    if tier == 'cli_core':
        sequence(c, 'agent_team_setup', 'install_agent_cli_tools')
    if tier == 'gui_core':
        c.task('set_windows_configs')


@task()
def prepare_windows_gaming(c):
    install(c, 'scoop', packages('windows/prepare_windows_gaming'))


# Public task names remain compatible with `init run <module> <function>`.
for _platform in ('macos', 'debian', 'arch', 'windows'):
    for _tier in ('cli_core', 'cli_extra', 'gui_core', 'gui_extra'):
        def _register(platform, tier):
            @task(f'prepare_{platform}_env_{tier}')
            def category(c):
                if platform == 'macos':
                    macos_category(c, tier)
                elif platform == 'windows':
                    windows_category(c, tier)
                else:
                    linux_category(c, platform, tier)
        _register(_platform, _tier)
    for _mode in ('core', 'cli', 'gui'):
        def _register_group(platform, mode):
            @task(f'prepare_{platform}_env_{mode}')
            def category(c):
                tiers = {'core': ('cli_core', 'gui_core'), 'cli': ('cli_core', 'cli_extra'),
                         'gui': ('gui_core', 'gui_extra')}[mode]
                if c.wsl and mode == 'core':
                    tiers = ('cli_core',)
                for tier in tiers:
                    c.task(f'prepare_{platform}_env_{tier}')
                if platform in ('macos', 'debian') or platform == 'arch' and mode != 'gui':
                    c.task('brew_cleanup')
        _register_group(_platform, _mode)
    def _register_root(platform):
        @task(f'prepare_{platform}_env')
        def root(c, mode='core'):
            if platform == 'arch':
                c.task('config_pacman')
            if mode == 'all':
                if c.wsl:
                    c.task(f'prepare_{platform}_env_cli')
                else:
                    sequence(c, f'prepare_{platform}_env_cli', f'prepare_{platform}_env_gui')
            elif mode in ('core', 'cli', 'gui'):
                c.task(f'prepare_{platform}_env_{mode}')
            elif mode == 'game':
                c.task('prepare_windows_gaming' if platform == 'windows' else f'setup_{platform}_gaming')
            else:
                raise Failure(f'Unsupported {platform} mode: {mode}')
    _register_root(_platform)


TERMUX_PACKAGES = ('ca-certificates codex curl diff-so-fancy fd file fzf git jq krb5 less nano openssh python ripgrep rsync rust '
                   'starship termux-api termux-services tig tmux tree unzip vim which zip zoxide zsh').split()

# Keep the font binary in XDG cache and pin the upstream file used on this device.
TERMUX_FONT_URL = ('https://raw.githubusercontent.com/romkatv/powerlevel10k-media/'
                   '145eb9fbc2f42ee408dacd9b22d8e6e0e553f83d/MesloLGS%20NF%20Regular.ttf')
TERMUX_FONT_SHA256 = 'd97946186e97f8d7c0139e8983abf40a1d2d086924f2c5dbf1c29bd8f2c6e57d'


def _sha256_matches(path, expected):
    if not path.is_file():
        return False
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest() == expected


@task()
def install_termux_core_packages(c):
    c.command('pkg', 'update', '-y')
    prefix = Path(c.env.get('PREFIX', '/data/data/com.termux/files/usr'))
    legacy_codex = prefix / 'lib/node_modules/@mmmbuto/codex-cli-termux/package.json'
    if legacy_codex.is_file():
        c.command('env', '-u', 'LD_LIBRARY_PATH', 'npm', 'uninstall', '-g', '@mmmbuto/codex-cli-termux')
    install(c, 'pkg', TERMUX_PACKAGES, '-y')


@task()
def termux_font_setup(c):
    font = c.cache / 'termux/fonts/MesloLGS-NF-Regular.ttf'
    if c.dry_run:
        if not _sha256_matches(font, TERMUX_FONT_SHA256):
            c.download(TERMUX_FONT_URL, font)
        c.link(font, c.home / '.termux/font.ttf')
        return

    if not _sha256_matches(font, TERMUX_FONT_SHA256):
        staged = font.with_name(font.name + '.download')
        try:
            c.download(TERMUX_FONT_URL, staged)
            if not _sha256_matches(staged, TERMUX_FONT_SHA256):
                raise Failure('MesloLGS Nerd Font download failed SHA256 verification')
            staged.replace(font)
        finally:
            staged.unlink(missing_ok=True)
    c.link(font, c.home / '.termux/font.ttf')
    c.note('MesloLGS Nerd Font is cached and SHA256 verified')


@task()
def termux_theme_setup(c):
    c.link(c.repo / 'util/termux/termux-system-theme', c.bin / 'termux-system-theme')
    c.command('termux-system-theme', '--local-once')


def _termux_enable_service(c, name):
    prefix = Path(c.env.get('PREFIX', '/data/data/com.termux/files/usr'))
    service_root = prefix / 'var/service'
    service_dir = service_root / name
    if not c.dry_run and not (service_dir / 'run').is_file():
        raise Failure(f'Termux service has no run script: {service_dir}')

    # termux-services adds SVDIR to newly started shells. During first-time
    # bootstrap this shell predates the package, so pass the service root.
    status = c.command('sv-enable', name, env={'SVDIR': str(service_root)}, check=False)
    if status and not c.dry_run:
        down = service_dir / 'down'
        if down.exists() or down.is_symlink():
            raise Failure(f'sv-enable failed and left the service disabled: {name}')
        c.note(
            f'{name} is enabled for autostart but could not start in this shell. '
            f'Open a new Termux shell; if it remains down, inspect sv status {name}.'
        )


@task()
def termux_theme_service_setup(c):
    if c.dry_run or c.exists('sv-enable'):
        service = Path(c.env.get('PREFIX', '/data/data/com.termux/files/usr')) / 'var/service/termux-system-theme/run'
        c.link(c.repo / 'config/termux/system-theme.run', service)
        _termux_enable_service(c, 'termux-system-theme')
    else:
        c.note('termux-services is unavailable; Android theme following was not enabled')


@task()
def termux_continuum_service_setup(c):
    if c.dry_run or c.exists('sv-enable'):
        patcher = c.bin / 'tmux-continuum-termux-fix'
        c.link(c.repo / 'config/termux/tmux-continuum-termux-fix', patcher)
        if c.command(str(patcher), check=False):
            raise Failure('Could not adapt tmux-continuum lock storage for Termux')
        service = Path(c.env.get('PREFIX', '/data/data/com.termux/files/usr')) / 'var/service/tmux-continuum-save/run'
        c.link(c.repo / 'config/termux/tmux-continuum-save.run', service)
        _termux_enable_service(c, 'tmux-continuum-save')
    else:
        c.note('termux-services is unavailable; Continuum periodic saves were not enabled')


@task()
def termux_shell_setup(c):
    c.task('termux_font_setup')
    for source, target in [('.zshenv', '.zshenv'), ('termux.properties', '.termux/termux.properties'), ('colors.properties', '.termux/colors.properties')]:
        c.link(c.repo / 'config/termux' / source, c.home / target)
    c.task('termux_theme_setup')
    if c.dry_run or c.exists('termux-reload-settings'):
        c.command('termux-reload-settings')


@task()
def termux_basic_setup(c):
    sequence(c, 'basic_env_setup', 'termux_shell_setup', 'termux_continuum_service_setup')


@task()
def termux_default_shell_setup(c):
    c.task('set_default_shell', 'zsh')


def _biometric_build_fingerprint(source, sdk_sha256, signing_key):
    """Only APK inputs belong here; README and CLI edits do not require Java builds."""
    if not signing_key.is_file():
        return None
    digest = hashlib.sha256(b'termux-biometric-apk-v1\0' + sdk_sha256.encode())
    for path in [source / 'AndroidManifest.xml', source / 'build.sh',
                 *sorted((source / 'src').rglob('*.java')),
                 *sorted((source / 'res').rglob('*.xml'))]:
        digest.update(str(path.relative_to(source)).encode() + b'\0')
        digest.update(path.read_bytes())
    digest.update(signing_key.read_bytes())
    return digest.hexdigest()


@task()
def termux_ssh_biometric_setup(c):
    """Optional Android companion and CLI, without collecting any passphrases."""
    if c.platform != 'termux':
        raise Failure('SSH biometric setup requires Termux on Android')
    source = c.repo / 'tools/termux-biometric-ssh'
    build = c.cache / 'termux-biometric-ssh'
    expected = 'ee568219aa3754977207a8fd849fdbf3a299658dd26dd0907d39ca830587f8aa'
    apk = build / 'ssh-biometric.apk'
    stamp = build / 'build.json'
    signing_key = c.state / 'termux-biometric-ssh/signing.p12'
    fingerprint = _biometric_build_fingerprint(source, expected, signing_key)
    try:
        cached = json.loads(stamp.read_text())
    except (OSError, ValueError):
        cached = {}
    reuse = (isinstance(cached, dict) and fingerprint is not None
             and cached.get('fingerprint') == fingerprint
             and _sha256_matches(apk, cached.get('apk_sha256')))
    env = dict(c.env)
    libcxx = Path(env.get('PREFIX', '/data/data/com.termux/files/usr')) / 'lib/libc++_shared.so'
    if libcxx.is_file():
        env['LD_PRELOAD'] = str(libcxx) + (':' + env['LD_PRELOAD'] if env.get('LD_PRELOAD') else '')
    tools = ('python', 'ssh-add', 'termux-open')
    if not reuse:
        tools += ('javac', 'aapt', 'd8', 'apksigner', 'zip')
    missing = c.dry_run or not all(c.exists(tool) for tool in tools)
    if not missing:
        missing = bool(c.command('python', '-c', 'import cryptography', check=False))
    if missing:
        deps = ['python', 'python-cryptography', 'openssh', 'termux-tools']
        if not reuse:
            deps += ['openjdk-21', 'aapt', 'd8', 'apksigner', 'zip']
        c.command('pkg', 'install', '-y', *deps, env=env)
    if reuse:
        c.note('Reusing the verified cached APK; no download or compilation needed.')
    else:
        jar = build / 'android.jar'
        if not _sha256_matches(jar, expected):
            encoded = build / 'android.jar.b64'
            c.download('https://android.googlesource.com/platform/prebuilts/sdk/'
                       '+/3af7c93524be6f51e092b87b17f009f13ee98b43/35/public/android.jar?format=TEXT', encoded)
            c.command('base64', '-d', encoded, output_file=jar)
            if not c.dry_run and not _sha256_matches(jar, expected):
                raise Failure('Android SDK jar failed SHA256 verification')
        c.command('sh', source / 'build.sh', env=env)
        if not c.dry_run:
            c.write(stamp, json.dumps({
                'fingerprint': _biometric_build_fingerprint(source, expected, signing_key),
                'apk_sha256': hashlib.sha256(apk.read_bytes()).hexdigest(),
            }) + '\n')
    for name in ('ssh-add-biometric', 'termux-biometric-askpass'):
        c.link(source / 'bin' / name, c.bin / name)
    c.note('Opening the Android installer. Confirm installation on the phone.')
    c.command('termux-open', '--content-type', 'application/vnd.android.package-archive', apk)
    c.note('Open SSH Biometric Unlock once to save the SSH passphrase. Keep the original in your password manager. '
           'RC waits for Enter before fingerprint authentication; Escape uses the ordinary SSH passphrase prompt.')


@task()
def termux_pwa_tunnel_setup(c):
    if c.platform != 'termux':
        raise Failure('PWA tunnel setup requires Termux on Android')
    c.task('pwa_tunnel_setup')


@task()
def termux_ssh_setup(c):
    c.mkdir(c.home / '.ssh')
    if not c.dry_run:
        (c.home / '.ssh').chmod(0o700)
    _termux_enable_service(c, 'sshd')
    _termux_enable_service(c, 'ssh-agent')


@task()
def prepare_termux_env(c, mode='core'):
    if mode not in ('core', 'all'):
        raise Failure('Termux supports basic, core, all, and sync')
    if mode == 'all':
        c.note('Termux has no extra package set; using core.')
    sequence(c, 'install_termux_core_packages', 'termux_default_shell_setup', 'zinit_install',
             'termux_basic_setup', 'tmux_plugins_setup', 'termux_theme_service_setup', 'agent_team_setup')
    if c.dry_run or c.exists('tmux-agent-workbench'):
        c.command('tmux-agent-workbench', 'client', 'setup', 'termux')
    else:
        c.note('tmux-agent-workbench unavailable; mobile notifications are not configured')
    sequence(c, 'vim_plugins_setup', 'termux_ssh_setup', 'install_agent_cli_tools')
    c.task('setup_machine_fabric', 'optional')
    c.note('Optional fingerprint SSH unlock: ./init ssh-biometric')


@task()
def setup_machine_fabric(c, mode='required'):
    """Install or verify the local Machine Fabric runtime.

    Peer topology is intentionally owned by Machine Fabric's bootstrap-fabric
    tool. Dotfiles only installs the local runtime when an exact version and
    release CDN are supplied, or verifies an existing installation.
    """
    version = c.env.get('MACHINE_FABRIC_VERSION', '')
    base_url = c.env.get('MACHINE_FABRIC_RELEASE_BASE_URL', '')
    if base_url and not version:
        raise Failure('MACHINE_FABRIC_VERSION is required when installing machine-fabric')
    if not version:
        if mode == 'optional' and not c.exists('machine-fabric'):
            c.note('Machine Fabric is not installed; set MACHINE_FABRIC_VERSION and '
                   'MACHINE_FABRIC_RELEASE_BASE_URL to install it with ./init machine-fabric')
            return
        if c.dry_run:
            c.command('machine-fabric', 'status')
            return
        if not c.exists('machine-fabric'):
            raise Failure('machine-fabric is missing; set MACHINE_FABRIC_VERSION and MACHINE_FABRIC_RELEASE_BASE_URL to install it')
        c.command('machine-fabric', 'status')
        return
    if not base_url:
        raise Failure('MACHINE_FABRIC_RELEASE_BASE_URL is required when installing machine-fabric')
    env = {'MACHINE_FABRIC_RELEASE_BASE_URL': base_url}
    if c.platform == 'windows':
        c.installer('https://raw.githubusercontent.com/lukewang1024/machine-fabric/main/scripts/install-from-release.ps1',
                    'powershell', version, env=env)
    elif c.platform in ('macos', 'debian', 'arch', 'chromeos', 'termux'):
        c.installer('https://raw.githubusercontent.com/lukewang1024/machine-fabric/main/scripts/install-from-release.sh',
                    'sh', version, env=env)
    else:
        raise Failure('Machine Fabric is not supported on ' + c.platform)
