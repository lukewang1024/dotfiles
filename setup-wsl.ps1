#requires -Version 5.1
[CmdletBinding()]
param(
  [string]$Distribution,
  [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._/-]*$')]
  [string]$Branch = 'main',
  [string]$RepositoryUrl = 'https://github.com/lukewang1024/dotfiles',
  [switch]$Elevated
)

$ErrorActionPreference = 'Stop'
$script:WslPath = Join-Path $env:WINDIR 'System32\wsl.exe'
if (!(Test-Path -LiteralPath $script:WslPath)) {
  throw 'wsl.exe was not found. Use a supported Windows 10 or Windows 11 build and install WSL first.'
}
if ($RepositoryUrl -notmatch '^https://[A-Za-z0-9._:/-]+$') {
  throw 'RepositoryUrl must be a plain HTTPS URL without spaces or shell characters.'
}
if ($Distribution -and $Distribution -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$') {
  throw 'Distribution must be a WSL distribution name without spaces or shell characters.'
}
if ($Branch -match '(^|/)\.\.?(/|$)') {
  throw 'Branch cannot contain dot path segments.'
}

function Test-IsAdministrator {
  $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
  $principal = [Security.Principal.WindowsPrincipal]::new($identity)
  return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Start-ElevatedRerun {
  $engine = (Get-Process -Id $PID).Path
  $argumentLine = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -Distribution {1} -Branch {2} -RepositoryUrl {3} -Elevated' -f $PSCommandPath, $Distribution, $Branch, $RepositoryUrl
  $child = Start-Process -FilePath $engine -Verb RunAs -ArgumentList $argumentLine -Wait -PassThru
  exit $child.ExitCode
}

function Get-RegisteredDistributions {
  $lines = @(& $script:WslPath --list --quiet 2>$null)
  $exitCode = $LASTEXITCODE
  if ($exitCode -ne 0) { return @() }
  $names = @()
  foreach ($line in $lines) {
    $name = ([string]$line).Replace([string][char]0, '').Trim()
    if ($name -match '^[A-Za-z0-9][A-Za-z0-9._-]*$') { $names += $name }
  }
  return $names
}

function Invoke-WslChecked {
  param([string[]]$WslArgs, [string]$Purpose)
  & $script:WslPath @WslArgs
  $exitCode = $LASTEXITCODE
  if ($exitCode -ne 0) { throw "$Purpose failed with exit code $exitCode." }
}

function Update-Wsl {
  & $script:WslPath --update
  $exitCode = $LASTEXITCODE
  if ($exitCode -ne 0 -and !(Test-IsAdministrator) -and !$Elevated) {
    Write-Host 'Administrator permission is needed to update WSL.'
    Start-ElevatedRerun
  }
  if ($exitCode -ne 0) { throw "WSL update failed with exit code $exitCode." }
}

function Invoke-WslScript {
  param([string]$ScriptText, [switch]$AsRoot, [string]$Purpose)
  $normalized = $ScriptText.Replace("`r`n", "`n")
  $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($normalized))
  $command = 'tmp=$(mktemp /tmp/dotfiles-wsl-setup.XXXXXX) || exit 1; trap ''rm -f "$tmp"'' 0 HUP INT TERM; printf %s ' + $encoded + ' | base64 -d > "$tmp" || exit 1; /bin/sh "$tmp"'
  $wslArgs = @('--distribution', $script:Distribution)
  if ($AsRoot) { $wslArgs += @('--user', 'root') }
  $wslArgs += @('--exec', '/bin/sh', '-lc', $command)
  Invoke-WslChecked -WslArgs $wslArgs -Purpose $Purpose
}

$registered = @(Get-RegisteredDistributions)
if (!$Distribution) {
  $defaultLines = @(& $script:WslPath --get-default 2>$null)
  $defaultExitCode = $LASTEXITCODE
  $defaultName = ''
  if ($defaultExitCode -eq 0) {
    $defaultName = (@($defaultLines) -join '').Replace([string][char]0, '').Trim()
  }
  if ($defaultName -and $defaultName -notmatch '^docker-desktop') {
    $Distribution = $defaultName
  } else {
    $candidate = @($registered | Where-Object { $_ -notmatch '^docker-desktop' } | Select-Object -First 1)
    if ($candidate.Count -gt 0) { $Distribution = [string]$candidate[0] } else { $Distribution = 'Debian' }
  }
  Write-Host "Using WSL distribution: $Distribution"
}
if ($Distribution -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$') {
  throw 'The selected WSL distribution name contains unsupported characters.'
}
$distributionExists = @($registered | Where-Object { $_ -ieq $Distribution }).Count -gt 0
$needsFirstLaunch = $false
if (!$distributionExists) {
  if (!(Test-IsAdministrator) -and !$Elevated) {
    Write-Host 'Administrator permission is needed to install WSL and the Linux distribution.'
    Start-ElevatedRerun
  }
  $helpText = @(& $script:WslPath --help 2>&1) -join "`n"
  $noLaunchSupported = $helpText -match '--no-launch'
  $installArgs = @('--install', '-d', $Distribution)
  if ($noLaunchSupported) {
    $installArgs += '--no-launch'
    $needsFirstLaunch = $true
  }
  Write-Host "Installing WSL distribution $Distribution..."
  & $script:WslPath @installArgs
  $installExitCode = $LASTEXITCODE
  $registered = @(Get-RegisteredDistributions)
  $distributionExists = @($registered | Where-Object { $_ -ieq $Distribution }).Count -gt 0
  if ($installExitCode -ne 0 -and !$distributionExists) {
    throw "WSL could not install $Distribution (exit code $installExitCode). Check the WSL installation requirements and try again."
  }
  if (!$distributionExists) {
    Write-Host 'Windows must restart to finish enabling WSL. Restart Windows, then run setup-wsl.ps1 again.'
    exit 3010
  }
}

Write-Host 'Updating WSL...'
Update-Wsl
Invoke-WslChecked -WslArgs @('--set-default-version', '2') -Purpose 'Setting WSL 2 as the default version'

if ($needsFirstLaunch) {
  Write-Host "Starting $Distribution. Create a regular Linux username and password when prompted, then exit the Linux shell to continue."
  & $script:WslPath --distribution $Distribution
  if ($LASTEXITCODE -ne 0) { throw "The first launch of $Distribution failed with exit code $LASTEXITCODE." }
}

Invoke-WslChecked -WslArgs @('--set-version', $Distribution, '2') -Purpose "Converting $Distribution to WSL 2"
Invoke-WslChecked -WslArgs @('--set-default', $Distribution) -Purpose "Setting $Distribution as the default WSL distribution"

$defaultUserLines = @(& $script:WslPath --distribution $Distribution --exec /usr/bin/id -un 2>&1)
$defaultUserExitCode = $LASTEXITCODE
if ($defaultUserExitCode -ne 0) { throw "Could not inspect the default Linux user (exit code $defaultUserExitCode)." }
$defaultUser = (@($defaultUserLines) -join '').Replace([string][char]0, '').Trim()
if (!$defaultUser -or $defaultUser -ieq 'root') {
  Write-Host "The default WSL account for $Distribution is root. Launch the distribution, create or select a regular Linux user, and rerun this script."
  throw "A regular Linux account is required so the checkout stays in that user's WSL home."
}

$prepareTools = @'
set -eu
if command -v git >/dev/null 2>&1 && command -v curl >/dev/null 2>&1; then
  exit 0
fi
if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y git curl ca-certificates
elif command -v pacman >/dev/null 2>&1; then
  pacman -Sy --needed --noconfirm git curl ca-certificates
elif command -v apk >/dev/null 2>&1; then
  apk add --no-cache git curl ca-certificates
elif command -v dnf >/dev/null 2>&1; then
  dnf install -y git curl ca-certificates
elif command -v yum >/dev/null 2>&1; then
  yum install -y git curl ca-certificates
elif command -v zypper >/dev/null 2>&1; then
  zypper --non-interactive install git curl ca-certificates
else
  printf '%s\n' 'Unsupported WSL distribution: install git, curl, and CA certificates with its package manager.' >&2
  exit 1
fi
'@
Invoke-WslScript -ScriptText $prepareTools -AsRoot -Purpose 'Installing WSL bootstrap tools'

$cloneAndInitialize = @'
set -eu
config_root=${XDG_CONFIG_HOME:-$HOME/.config}
repo=$config_root/dotfiles
url='__REPOSITORY_URL__'
branch='__BRANCH__'
mkdir -p "$config_root"
if [ -e "$repo" ] || [ -L "$repo" ]; then
  [ ! -L "$repo" ] || { printf '%s\n' 'The WSL dotfiles path is a symlink; refusing to use it.' >&2; exit 1; }
  [ -d "$repo/.git" ] || { printf 'The WSL dotfiles path exists but is not a Git checkout: %s\n' "$repo" >&2; exit 1; }
  remote=$(git -C "$repo" remote get-url origin)
  remote=${remote%.git}
  expected=${url%.git}
  [ "$remote" = "$expected" ] || { printf 'The WSL checkout has a different origin: %s\n' "$remote" >&2; exit 1; }
  current_branch=$(git -C "$repo" branch --show-current)
  [ "$current_branch" = "$branch" ] || { printf 'The WSL checkout is on branch %s; expected %s.\n' "$current_branch" "$branch" >&2; exit 1; }
  [ -z "$(git -C "$repo" status --porcelain)" ] || { printf '%s\n' 'The WSL checkout has local changes. Commit or stash them before rerunning setup.' >&2; exit 1; }
  git -C "$repo" pull --ff-only origin "$branch"
else
  git clone --branch "$branch" --single-branch "$url" "$repo"
fi
printf 'Using the WSL checkout at %s\n' "$repo"
exec "$repo/init" core
'@
$cloneAndInitialize = $cloneAndInitialize.Replace('__REPOSITORY_URL__', $RepositoryUrl).Replace('__BRANCH__', $Branch)
Invoke-WslScript -ScriptText $cloneAndInitialize -Purpose 'Cloning and initializing dotfiles inside WSL'
Write-Host 'WSL dotfiles setup completed.'
