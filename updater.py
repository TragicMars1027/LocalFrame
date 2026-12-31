"""Portable drag-and-drop updater for LocalFrame.

The running application only stages a trusted update zip and launches a tiny
PowerShell helper.  The helper waits for the GUI process to exit, swaps only
``LocalFrame.exe`` and ``_internal`` in place, starts the new executable, and
never touches ``LocalFrameData`` (settings, catalogs, face database) or photos.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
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


@dataclass(frozen=True)
class UpdateInfo:
    zip_path: Path
    prefix: str
    version: str
    author: str
    file_count: int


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
            relatives: list[str] = []
            for name in names:
                if not name.startswith(prefix):
                    raise UpdatePackageError(f"更新包包含不在同一根目录的文件：{name}")
                relative = name[len(prefix):]
                if not relative or relative.endswith("/"):
                    continue
                relatives.append(_relative_safe(relative))
            if EXE_NAME not in relatives:
                raise UpdatePackageError("压缩包内未找到 LocalFrame.exe。")
            if not any(rel.startswith("_internal/") for rel in relatives):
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
            payload_count = sum(1 for rel in relatives if rel == EXE_NAME or rel.startswith("_internal/"))
            if not payload_count:
                raise UpdatePackageError("更新包没有可安装的程序文件。")
            return UpdateInfo(path, prefix, version or "未知版本", author or "TragicMars", payload_count)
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
    total = max(1, info.file_count)
    done = 0
    try:
        with zipfile.ZipFile(info.zip_path) as zf:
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
                    shutil.copyfileobj(source, destination, length=1024 * 1024)
                done += 1
                if progress is not None:
                    progress(done, total, relative)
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


def build_update_script(stage_dir: Path, target_dir: Path, parent_pid: int,
                        backup_dir: Path, log_path: Path) -> str:
    return f"""param([switch]$NoStart)
$ErrorActionPreference = 'Stop'
$target = {_ps(target_dir)}
$stage = {_ps(stage_dir)}
$stageRoot = Split-Path -Parent $stage
$backup = {_ps(backup_dir)}
$log = {_ps(log_path)}
$payload = @({', '.join(_ps(name) for name in PAYLOAD_NAMES)})

function Write-Log([string]$message) {{
    try {{
        $dir = Split-Path -Parent $log
        if ($dir -and -not (Test-Path -LiteralPath $dir)) {{ New-Item -ItemType Directory -Path $dir -Force | Out-Null }}
        Add-Content -LiteralPath $log -Value ("[" + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + "] " + $message) -Encoding UTF8
    }} catch {{}}
}}

Write-Log "Update started for target=$target (old pid={parent_pid})"
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $deadline) {{
    $proc = Get-Process -Id {parent_pid} -ErrorAction SilentlyContinue
    if (-not $proc) {{ break }}
    Start-Sleep -Milliseconds 200
}}
Start-Sleep -Milliseconds 300

foreach ($name in $payload) {{
    if (-not (Test-Path -LiteralPath (Join-Path $stage $name))) {{
        Write-Log "Missing staged payload: $name"
        if (-not $NoStart -and (Test-Path -LiteralPath (Join-Path $target 'LocalFrame.exe'))) {{
            Start-Process -FilePath (Join-Path $target 'LocalFrame.exe') -WorkingDirectory $target | Out-Null
        }}
        exit 2
    }}
}}

if (Test-Path -LiteralPath $backup) {{ Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue }}
New-Item -ItemType Directory -Path $backup -Force | Out-Null
$movedOld = @()
$movedNew = @()
try {{
    foreach ($name in $payload) {{
        $current = Join-Path $target $name
        if (Test-Path -LiteralPath $current) {{
            Move-Item -LiteralPath $current -Destination (Join-Path $backup $name) -Force
            $movedOld += $name
        }}
    }}
    foreach ($name in $payload) {{
        Move-Item -LiteralPath (Join-Path $stage $name) -Destination (Join-Path $target $name) -Force
        $movedNew += $name
    }}
    if (-not $NoStart) {{
        $started = Start-Process -FilePath (Join-Path $target 'LocalFrame.exe') -WorkingDirectory $target -PassThru
        Write-Log ("Restarted LocalFrame pid=" + $started.Id)
    }}
    Write-Log "Payload replaced successfully"
}}
catch {{
    Write-Log ("Update failed: " + $_.Exception.Message)
    foreach ($name in $movedNew) {{
        $installed = Join-Path $target $name
        if (Test-Path -LiteralPath $installed) {{ Remove-Item -LiteralPath $installed -Recurse -Force -ErrorAction SilentlyContinue }}
    }}
    foreach ($name in $movedOld) {{
        $saved = Join-Path $backup $name
        if (Test-Path -LiteralPath $saved) {{ Move-Item -LiteralPath $saved -Destination (Join-Path $target $name) -Force -ErrorAction SilentlyContinue }}
    }}
    if (-not $NoStart -and (Test-Path -LiteralPath (Join-Path $target 'LocalFrame.exe'))) {{
        Start-Process -FilePath (Join-Path $target 'LocalFrame.exe') -WorkingDirectory $target | Out-Null
    }}
    Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    if ((Split-Path -Leaf $stage) -eq 'payload') {{ Remove-Item -LiteralPath $stageRoot -Recurse -Force -ErrorAction SilentlyContinue }}
    exit 1
}}

Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
if ((Split-Path -Leaf $stage) -eq 'payload') {{ Remove-Item -LiteralPath $stageRoot -Recurse -Force -ErrorAction SilentlyContinue }}
Write-Log "Update finished"
exit 0
"""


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
    backup_dir = target / f".localframe-update-backup-{stamp}-{pid}"
    script = build_update_script(staged.stage_dir, target, pid, backup_dir, log_path)
    script_path.write_text(script, encoding="utf-8-sig")
    powershell = shutil.which("powershell.exe") or r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
    if not Path(powershell).is_file():
        raise OSError("找不到 Windows PowerShell，无法启动更新。")
    creationflags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                     | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                     | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    subprocess.Popen(
        [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-WindowStyle", "Hidden", "-File", str(script_path)],
        cwd=str(temp_root),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=creationflags,
        close_fds=True,
    )
    return UpdatePlan(script_path, log_path, backup_dir)
