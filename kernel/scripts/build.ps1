<#
.SYNOPSIS
Build the Quest 2 kernel from Windows, through WSL2.

.DESCRIPTION
The kernel cannot be compiled by a Windows toolchain: its build needs a POSIX shell, symlinks and a
case-sensitive file system, and Windows cannot even check the tree out (it contains a file called
aux.c). This script does the one part that is faster on Windows, exporting the pinned commit from a
local clone on an NTFS drive, and hands the rest to build.sh in a WSL2 distribution. The clone is only
read.

.EXAMPLE
.\kernel\scripts\build.ps1 -Check
.\kernel\scripts\build.ps1 -Clang <NDK_CLANG_DIR>
.\kernel\scripts\build.ps1 -Stage dtbs -BuildArgs '--any-clang','--clang','/usr/lib/llvm-21'
#>
[CmdletBinding()]
param(
    [string]$Clone = $env:LUMINUS_KERNEL_CLONE,
    [string]$Commit,
    # Where to keep the exported source (1.1 GB). Put it on a fast drive.
    [string]$ArchiveDir,
    [string]$Out,
    [string]$Clang,
    [ValidateSet('source', 'config', 'dtbs', 'all')][string]$Stage = 'all',
    [string]$Distro,
    [switch]$StockConfig,
    [switch]$DebugConfig,
    [switch]$Check,
    [string[]]$BuildArgs = @()
)
$ErrorActionPreference = 'Stop'

$kernelDir = Split-Path -Parent $PSScriptRoot
$repo = Split-Path -Parent $kernelDir
$pins = @{}
foreach ($line in Get-Content (Join-Path $kernelDir 'kernel.env')) {
    if ($line -match '^(\w+)=(.*)$') { $pins[$Matches[1]] = $Matches[2].Trim('"') }
}
if (-not $Commit) { $Commit = $pins.KERNEL_COMMIT }
if (-not $Out) { $Out = Join-Path $repo 'artifacts\kernel\hollywood' }
if (-not $ArchiveDir) { $ArchiveDir = Join-Path $repo 'artifacts\kernel\source' }
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { throw 'WSL is not installed.' }

function ConvertTo-WslPath([string]$Path) {
    $full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
    if ($full -notmatch '^([A-Za-z]):\\(.*)$') { throw "$full is not on a drive that WSL mounts." }
    '/mnt/{0}/{1}' -f $Matches[1].ToLower(), $Matches[2].Replace('\', '/')
}

$arguments = @()
if ($Distro) { $arguments += '-d', $Distro }
$arguments += '--', 'bash', (ConvertTo-WslPath (Join-Path $PSScriptRoot 'build.sh'))
$arguments += '--commit', $Commit
if ($Clang) { $arguments += '--clang', $Clang }

if ($Check) {
    & wsl.exe @arguments --check @BuildArgs
    exit $LASTEXITCODE
}

$archive = Join-Path $ArchiveDir "kernel-$Commit.tar"
if (Test-Path $archive) {
    Write-Host "==> using $archive"
} else {
    if (-not $Clone) {
        throw 'No local kernel clone configured; set LUMINUS_KERNEL_CLONE or run kernel/scripts/build.sh under WSL2.'
    }
    if (-not (Test-Path (Join-Path $Clone '.git'))) {
        throw "$Clone is not a clone of $($pins.KERNEL_REMOTE). Without one, run build.sh in WSL; it fetches the commit itself."
    }
    Write-Host "==> exporting $Commit from $Clone (several minutes on a hard disk)"
    New-Item -ItemType Directory -Force (Split-Path -Parent $archive) | Out-Null
    # protectNTFS would reject aux.c, and autocrlf would convert the exported files.
    & git --no-optional-locks -c core.protectNTFS=false -c core.autocrlf=false -c core.eol=lf -C $Clone `
        archive --format=tar -o "$archive.tmp" $Commit
    if ($LASTEXITCODE -ne 0) { throw "git archive failed. If $Commit is missing, fetch $($pins.KERNEL_BRANCH) in the clone." }
    Move-Item "$archive.tmp" $archive
}

$arguments += '--source-tar', (ConvertTo-WslPath $archive), '--out', (ConvertTo-WslPath $Out), '--stage', $Stage
if ($StockConfig) { $arguments += '--stock-config' }
if ($DebugConfig) { $arguments += '--debug' }
& wsl.exe @arguments @BuildArgs
exit $LASTEXITCODE