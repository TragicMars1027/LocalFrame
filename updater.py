"""Portable drag-and-drop updater for LocalFrame.

The running application stages a trusted update zip (showing extraction
progress), then launches a PowerShell helper.  The helper owns a small WPF
progress window, waits for the GUI process to exit, swaps only
``LocalFrame.exe`` and ``_internal`` in place, starts the new executable, and
never touches ``LocalFrameData`` (settings, catalogs, face database) or photos.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

from app_storage import application_dir

APP_NAME = "LocalFrame"
EXE_NAME = "LocalFrame.exe"
PAYLOAD_NAMES = (EXE_NAME, "_internal")
META_NAME = "update.json"
DATA_DIR_NAME = "LocalFrameData"


class UpdatePackageError(Exception):
    """Raised when a dropped file is not a valid LocalFrame update package."""


def version_tuple(value: object) -> tuple[int, ...]:
    """Parse numeric version parts such as 1.0.2 / v1.0.2; empty when unknown."""
    parts = re.findall(r"\d+", str(value or ""))
    return tuple(int(part) for part in parts[:4]) if parts else ()


@dataclass(frozen=True)
class UpdateInfo:
    zip_path: Path
    prefix: str
    version: str
    author: str
    file_count: int
    payload_bytes: int = 0


@dataclass(frozen=True)
class StagedUpdate:
    stage_dir: Path
    work_dir: Path
    info: UpdateInfo


@dataclass(frozen=True)
class UpdatePlan:
    script_path: Path
    log_path: Path
    backup_dir: Path
    progress_path: Path | None = None


def _normalized_names(zf: zipfile.ZipFile) -> list[str]:
    return [info.filename.replace("\\", "/") for info in zf.infolist()]


def _package_prefix(names: list[str]) -> str:
    if EXE_NAME in names:
        return ""
    candidates = set()
    for name in names:
        parts = name.split("/")
        if len(parts) == 2 and parts[1] == EXE_NAME:
            candidates.add(parts[0] + "/")
    if len(candidates) == 1:
        return candidates.pop()
    raise UpdatePackageError("压缩包内未找到 LocalFrame.exe，可能不是 LocalFrame 更新包。")


def _relative_safe(relative: str) -> str:
    relative = relative.replace("\\", "/").lstrip("/")
    if not relative:
        raise UpdatePackageError("更新包包含空路径。")
    if len(relative) >= 2 and relative[1] == ":":
        raise UpdatePackageError(f"更新包包含非法绝对路径：{relative}")
    parts = PurePosixPath(relative).parts
    if any(part in ("", ".", "..") for part in parts):
        raise UpdatePackageError(f"更新包包含非法路径：{relative}")
    return "/".join(parts)


def inspect_update_package(zip_path: str | Path) -> UpdateInfo:
    path = Path(zip_path).expanduser().absolute()
    if path.suffix.lower() != ".zip":
        raise UpdatePackageError("请拖入 .zip 格式的 LocalFrame 更新包。")
    if not path.is_file():
        raise UpdatePackageError(f"找不到更新包：{path}")
    try:
        with zipfile.ZipFile(path) as zf:
            names = _normalized_names(zf)
            prefix = _package_prefix(names)
            relatives: list[tuple[str, int]] = []
            for item in zf.infolist():
                name = item.filename.replace("\\", "/")
                if not name.startswith(prefix):
                    raise UpdatePackageError(f"更新包包含不在同一根目录的文件：{name}")
                relative = name[len(prefix):]
                if not relative or relative.endswith("/"):
                    continue
                relatives.append((_relative_safe(relative), max(0, int(item.file_size))))
            relative_names = [rel for rel, _size in relatives]
            if EXE_NAME not in relative_names:
                raise UpdatePackageError("压缩包内未找到 LocalFrame.exe。")
            if not any(rel.startswith("_internal/") for rel in relative_names):
                raise UpdatePackageError("压缩包内未找到 _internal 运行目录。")
            version, author = "", "TragicMars"
            meta_name = prefix + META_NAME
            if meta_name in names:
                try:
                    meta = json.loads(zf.read(meta_name).decode("utf-8-sig"))
                except (ValueError, UnicodeError) as exc:
                    raise UpdatePackageError(f"更新信息文件无效：{exc}") from exc
                if not isinstance(meta, dict):
                    raise UpdatePackageError("更新信息文件格式无效。")
                app = str(meta.get("app") or APP_NAME)
                if app != APP_NAME:
                    raise UpdatePackageError(f"更新包属于其他应用：{app}")
                version = str(meta.get("version") or "").strip()
                author = str(meta.get("author") or "TragicMars").strip()
            payload_count = sum(1 for rel, _size in relatives if rel == EXE_NAME or rel.startswith("_internal/"))
            payload_bytes = sum(size for rel, size in relatives if rel == EXE_NAME or rel.startswith("_internal/"))
            if not payload_count:
                raise UpdatePackageError("更新包没有可安装的程序文件。")
            return UpdateInfo(path, prefix, version or "未知版本", author or "TragicMars",
                              payload_count, payload_bytes)
    except zipfile.BadZipFile as exc:
        raise UpdatePackageError("压缩包已损坏或格式不受支持。") from exc


def stage_update_package(zip_path: str | Path, work_dir: str | Path, info: UpdateInfo | None = None,
                         progress=None) -> StagedUpdate:
    """Extract only the program payload into work_dir/payload; never extract LocalFrameData."""
    info = info or inspect_update_package(zip_path)
    work = Path(work_dir).absolute()
    stage = work / "payload"
    if work.exists():
        shutil.rmtree(work)
    stage.mkdir(parents=True, exist_ok=True)
    total = max(1, info.payload_bytes)
    done = 0
    try:
        with zipfile.ZipFile(info.zip_path) as zf:
            if info.payload_bytes <= 0:
                total = max(1, sum(
                    max(0, int(item.file_size)) for item in zf.infolist()
                    if not item.is_dir() and item.filename.replace("\\", "/").startswith(info.prefix)
                    and (item.filename.replace("\\", "/")[len(info.prefix):] == EXE_NAME
                         or item.filename.replace("\\", "/")[len(info.prefix):].startswith("_internal/"))
                ))
            for zinfo in zf.infolist():
                name = zinfo.filename.replace("\\", "/")
                if not name.startswith(info.prefix) or zinfo.is_dir() or name.endswith("/"):
                    continue
                relative = _relative_safe(name[len(info.prefix):])
                if relative != EXE_NAME and not relative.startswith("_internal/"):
                    # Ignore any LocalFrameData*, README, or unrelated extra files in the archive.
                    continue
                target = (stage / relative).resolve()
                stage_root = stage.resolve()
                try:
                    target.relative_to(stage_root)
                except ValueError as exc:
                    raise UpdatePackageError(f"更新包路径越界：{relative}") from exc
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(zinfo) as source, open(target, "wb") as destination:
                    while True:
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break
                        destination.write(chunk)
                        done += len(chunk)
                        if progress is not None:
                            progress(min(done, total), total, relative)
                if done >= total and progress is not None:
                    progress(total, total, relative)
        if not (stage / EXE_NAME).is_file():
            raise UpdatePackageError("解压后缺少 LocalFrame.exe。")
        if not (stage / "_internal").is_dir() or not any((stage / "_internal").iterdir()):
            raise UpdatePackageError("解压后缺少 _internal 运行目录。")
        return StagedUpdate(stage, work, info)
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise


def _ps(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


_UPDATE_SCRIPT_TEMPLATE = r'''param([switch]$NoStart)
$ErrorActionPreference = 'Stop'
$target = __TARGET__
$stage = __STAGE__
$stageRoot = Split-Path -Parent $stage
$backup = __BACKUP__
$log = __LOG__
$progressFile = __PROGRESS__
$payload = @(__PAYLOAD__)
$parentPid = __PID__
$useGui = -not $NoStart
$script:allowClose = $false
$script:window = $null
$script:statusLabel = $null
$script:bar = $null
$script:percentLabel = $null
$script:detailLabel = $null
$script:closeButton = $null
$script:brushConverter = $null

function Write-Log([string]$message) {
    try {
        $dir = Split-Path -Parent $log
        if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        Add-Content -LiteralPath $log -Value ("[" + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + "] " + $message) -Encoding UTF8
    } catch {}
}

function Set-Stage {
    param([int]$percent, [string]$status, [string]$detail = '', [string]$tone = '#eef2f8')
    $percent = [Math]::Max(0, [Math]::Min(100, $percent))
    try {
        Set-Content -LiteralPath $progressFile -Value ('{0}|{1}|{2}' -f $percent, $status, $detail) -Encoding UTF8
    } catch {}
    Write-Log ('[{0}%] {1} {2}' -f $percent, $status, $detail)
    if ($useGui -and $script:window) {
        try {
            $script:statusLabel.Text = $status
            $script:statusLabel.Foreground = $script:brushConverter.ConvertFromString($tone)
            $script:bar.Value = $percent
            $script:percentLabel.Text = ('{0}%' -f $percent)
            $script:detailLabel.Text = $detail
            [void]$script:window.Dispatcher.Invoke([System.Action]{}, [System.Windows.Threading.DispatcherPriority]::Render)
        } catch {}
    }
}

function Close-UpdateWindow {
    if ($useGui -and $script:window) {
        try {
            $script:allowClose = $true
            $script:window.Close()
        } catch {}
    }
}

function Move-WithRetry {
    param([string]$source, [string]$destination, [int]$attempts = 24)
    for ($i = 0; $i -lt $attempts; $i++) {
        try {
            Move-Item -LiteralPath $source -Destination $destination -Force -ErrorAction Stop
            return
        } catch {
            if ($i -eq ($attempts - 1)) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
}

function Remove-Staging {
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    if ((Split-Path -Leaf $stage) -eq 'payload' -and (Split-Path -Leaf $stageRoot) -like '.localframe-update-*') {
        Remove-Item -LiteralPath $stageRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Log "Update started for target=$target (old pid=$parentPid)"

if ($useGui) {
    try {
        Add-Type -AssemblyName PresentationFramework
        Add-Type -AssemblyName PresentationCore
        Add-Type -AssemblyName WindowsBase
        $script:brushConverter = New-Object System.Windows.Media.BrushConverter
        $script:window = New-Object System.Windows.Window
        $script:window.Title = 'LocalFrame 更新'
        $script:window.Width = 520
        $script:window.Height = 248
        $script:window.WindowStartupLocation = [System.Windows.WindowStartupLocation]::CenterScreen
        $script:window.ResizeMode = [System.Windows.ResizeMode]::NoResize
        $script:window.Topmost = $true
        $script:window.Background = $script:brushConverter.ConvertFromString('#10141c')
        $script:window.Foreground = $script:brushConverter.ConvertFromString('#eef2f8')
        $script:window.FontFamily = New-Object System.Windows.Media.FontFamily -ArgumentList 'Microsoft YaHei UI'

        $panel = New-Object System.Windows.Controls.StackPanel
        $panel.Margin = New-Object System.Windows.Thickness -ArgumentList 28
        $script:window.Content = $panel

        $title = New-Object System.Windows.Controls.TextBlock
        $title.Text = '正在更新 LocalFrame'
        $title.FontSize = 21
        $title.FontWeight = [System.Windows.FontWeights]::SemiBold
        $title.Foreground = $script:brushConverter.ConvertFromString('#f2f5fb')
        $panel.Children.Add($title) | Out-Null

        $script:statusLabel = New-Object System.Windows.Controls.TextBlock
        $script:statusLabel.Text = '正在准备更新'
        $script:statusLabel.FontSize = 14
        $script:statusLabel.Margin = New-Object System.Windows.Thickness -ArgumentList 0,16,0,0
        $script:statusLabel.Foreground = $script:brushConverter.ConvertFromString('#eef2f8')
        $panel.Children.Add($script:statusLabel) | Out-Null

        $script:bar = New-Object System.Windows.Controls.ProgressBar
        $script:bar.Height = 10
        $script:bar.Minimum = 0
        $script:bar.Maximum = 100
        $script:bar.Value = 0
        $script:bar.Margin = New-Object System.Windows.Thickness -ArgumentList 0,14,0,0
        $script:bar.Foreground = $script:brushConverter.ConvertFromString('#7484ff')
        $script:bar.Background = $script:brushConverter.ConvertFromString('#252c3a')
        $script:bar.BorderThickness = New-Object System.Windows.Thickness -ArgumentList 0
        $panel.Children.Add($script:bar) | Out-Null

        $script:detailLabel = New-Object System.Windows.Controls.TextBlock
        $script:detailLabel.Text = ''
        $script:detailLabel.FontSize = 12
        $script:detailLabel.Margin = New-Object System.Windows.Thickness -ArgumentList 0,12,0,0
        $script:detailLabel.Foreground = $script:brushConverter.ConvertFromString('#97a3b6')
        $script:detailLabel.TextTrimming = 'CharacterEllipsis'
        $script:detailLabel.TextWrapping = 'NoWrap'
        $panel.Children.Add($script:detailLabel) | Out-Null

        $script:percentLabel = New-Object System.Windows.Controls.TextBlock
        $script:percentLabel.Text = '0%'
        $script:percentLabel.FontSize = 13
        $script:percentLabel.Margin = New-Object System.Windows.Thickness -ArgumentList 0,8,0,0
        $script:percentLabel.HorizontalAlignment = 'Right'
        $script:percentLabel.Foreground = $script:brushConverter.ConvertFromString('#c8d2e4')
        $panel.Children.Add($script:percentLabel) | Out-Null

        $script:closeButton = New-Object System.Windows.Controls.Button
        $script:closeButton.Content = '关闭'
        $script:closeButton.HorizontalAlignment = 'Right'
        $script:closeButton.Margin = New-Object System.Windows.Thickness -ArgumentList 0,14,0,0
        $script:closeButton.Padding = New-Object System.Windows.Thickness -ArgumentList 20,7,20,7
        $script:closeButton.Visibility = [System.Windows.Visibility]::Collapsed
        $script:closeButton.Background = $script:brushConverter.ConvertFromString('#7484ff')
        $script:closeButton.Foreground = $script:brushConverter.ConvertFromString('#ffffff')
        $script:closeButton.BorderThickness = New-Object System.Windows.Thickness -ArgumentList 0
        $script:closeButton.Add_Click({
            $script:allowClose = $true
            if ($script:window) { $script:window.Close() }
        })
        $panel.Children.Add($script:closeButton) | Out-Null

        $script:window.Add_Closing({
            param($sender, $args)
            if (-not $script:allowClose) { $args.Cancel = $true }
        })
        $script:window.Show()
        $script:window.Activate() | Out-Null
        [void]$script:window.Dispatcher.Invoke([System.Action]{}, [System.Windows.Threading.DispatcherPriority]::Render)
    } catch {
        Write-Log ('Progress GUI unavailable: ' + $_.Exception.Message)
        $useGui = $false
        $script:window = $null
    }
}

Set-Stage 5 '正在准备更新' '等待当前 LocalFrame 窗口关闭…'
$waitStart = Get-Date
$lastWaitPct = -1
while (((Get-Date) - $waitStart).TotalSeconds -lt 60) {
    $proc = Get-Process -Id $parentPid -ErrorAction SilentlyContinue
    if (-not $proc) { break }
    $pct = [int][Math]::Min(16, 6 + ((Get-Date) - $waitStart).TotalSeconds * 1.2)
    if ($pct -ne $lastWaitPct) {
        Set-Stage $pct '等待 LocalFrame 关闭' '当前窗口退出后会自动替换程序文件'
        $lastWaitPct = $pct
    }
    Start-Sleep -Milliseconds 200
}
if (Get-Process -Id $parentPid -ErrorAction SilentlyContinue) {
    Write-Log 'Parent process did not exit in time'
    Set-Stage 100 '无法开始更新' '等待当前 LocalFrame 退出超时，请关闭软件后重试。' '#ff9b9b'
    if ($useGui -and $script:window) {
        $script:closeButton.Visibility = [System.Windows.Visibility]::Visible
        while ($script:window.IsVisible) { Start-Sleep -Milliseconds 100 }
    }
    exit 1
}
$parentGone = $true
Start-Sleep -Milliseconds 350

$movedOld = @()
$movedNew = @()
try {
    Set-Stage 20 '正在校验更新文件' '确认新版程序文件完整…'
    foreach ($name in $payload) {
        if (-not (Test-Path -LiteralPath (Join-Path $stage $name))) {
            throw "更新包中缺少程序文件：$name"
        }
    }

    if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Path $backup -Force | Out-Null

    Set-Stage 30 '正在备份当前版本' '保留旧版程序以便失败时自动回滚…'
    foreach ($name in $payload) {
        $current = Join-Path $target $name
        if (Test-Path -LiteralPath $current) {
            Move-WithRetry $current (Join-Path $backup $name)
            $movedOld += $name
        }
    }

    Set-Stage 52 '正在安装新版本' '替换 LocalFrame.exe 与 _internal…'
    foreach ($name in $payload) {
        Move-WithRetry (Join-Path $stage $name) (Join-Path $target $name)
        $movedNew += $name
    }

    if (-not $NoStart) {
        Set-Stage 88 '正在重启 LocalFrame' '新版本正在启动…'
        $started = Start-Process -FilePath (Join-Path $target 'LocalFrame.exe') -WorkingDirectory $target -PassThru
        Write-Log ('Restarted LocalFrame pid=' + $started.Id)
    }

    Set-Stage 100 '更新完成' 'LocalFrame 已重新启动，正在关闭更新窗口…' '#8ee6b0'
    Start-Sleep -Milliseconds 1100
    Write-Log 'Payload replaced successfully'
    Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Staging
    Write-Log 'Update finished'
    Close-UpdateWindow
    exit 0
}
catch {
    $reason = $_.Exception.Message
    Write-Log ('Update failed: ' + $reason)
    foreach ($name in $movedNew) {
        $installed = Join-Path $target $name
        if (Test-Path -LiteralPath $installed) { Remove-Item -LiteralPath $installed -Recurse -Force -ErrorAction SilentlyContinue }
    }
    foreach ($name in $movedOld) {
        $saved = Join-Path $backup $name
        if (Test-Path -LiteralPath $saved) { Move-Item -LiteralPath $saved -Destination (Join-Path $target $name) -Force -ErrorAction SilentlyContinue }
    }
    if (-not $NoStart -and $parentGone -and (Test-Path -LiteralPath (Join-Path $target 'LocalFrame.exe'))) {
        try {
            Start-Process -FilePath (Join-Path $target 'LocalFrame.exe') -WorkingDirectory $target | Out-Null
            Write-Log 'Restarted previous LocalFrame after rollback'
        } catch {
            Write-Log ('Could not restart previous LocalFrame: ' + $_.Exception.Message)
        }
    }
    Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Staging
    Set-Stage 100 '更新失败' ('已恢复原版本。' + $reason) '#ff9b9b'
    if ($useGui -and $script:window) {
        try { $script:closeButton.Visibility = [System.Windows.Visibility]::Visible } catch {}
        while ($script:window.IsVisible) { Start-Sleep -Milliseconds 100 }
    } else {
        Start-Sleep -Milliseconds 300
    }
    if ($reason.StartsWith('更新包中缺少程序文件')) { exit 2 }
    exit 1
}
'''


def build_update_script(stage_dir: Path, target_dir: Path, parent_pid: int,
                        backup_dir: Path, log_path: Path,
                        progress_path: Path | None = None) -> str:
    progress = Path(progress_path) if progress_path is not None else Path(log_path).with_suffix(".progress")
    script = _UPDATE_SCRIPT_TEMPLATE
    replacements = {
        "__TARGET__": _ps(target_dir),
        "__STAGE__": _ps(stage_dir),
        "__BACKUP__": _ps(backup_dir),
        "__LOG__": _ps(log_path),
        "__PROGRESS__": _ps(progress),
        "__PAYLOAD__": ", ".join(_ps(name) for name in PAYLOAD_NAMES),
        "__PID__": str(int(parent_pid)),
    }
    for marker, value in replacements.items():
        script = script.replace(marker, value)
    return script


def launch_update_helper(staged: StagedUpdate, target_dir: str | Path, parent_pid: int | None = None) -> UpdatePlan:
    if os.name != "nt":
        raise OSError("拖拽自动更新仅支持 Windows。")
    target = Path(target_dir).absolute()
    if not (target / EXE_NAME).is_file():
        raise UpdatePackageError(f"目标目录没有 LocalFrame.exe：{target}")
    pid = os.getpid() if parent_pid is None else int(parent_pid)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    temp_root = Path(tempfile.gettempdir()) / "LocalFrameUpdate"
    temp_root.mkdir(parents=True, exist_ok=True)
    script_path = temp_root / f"apply-update-{stamp}-{pid}.ps1"
    log_path = temp_root / f"apply-update-{stamp}-{pid}.log"
    progress_path = temp_root / f"apply-update-{stamp}-{pid}.progress"
    backup_dir = target / f".localframe-update-backup-{stamp}-{pid}"
    script = build_update_script(staged.stage_dir, target, pid, backup_dir, log_path, progress_path)
    script_path.write_text(script, encoding="utf-8-sig")
    powershell = shutil.which("powershell.exe") or r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
    if not Path(powershell).is_file():
        raise OSError("找不到 Windows PowerShell，无法启动更新。")
    # DETACHED_PROCESS makes Windows PowerShell exit immediately without running
    # the script on some Windows 10/11 builds; CREATE_NO_WINDOW hides the
    # console while keeping the WPF progress window visible.
    creationflags = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                     | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    subprocess.Popen(
        [powershell, "-Sta", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(script_path)],
        cwd=str(temp_root),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=creationflags,
        close_fds=True,
    )
    return UpdatePlan(script_path, log_path, backup_dir, progress_path)
