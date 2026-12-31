"""GitHub Releases update checker, cross-platform asset selector, and self-updater."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from bird_gallery.net_ssl import urlopen_resilient

APP_VERSION = "1.4.0"
GITHUB_OWNER = "cutehalo"
GITHUB_REPO = "BirdGalleryStudio"
GITHUB_LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases"
GITHUB_LATEST_RELEASE_WEB_URL = f"{GITHUB_RELEASES_URL}/latest"
GITHUB_EXPANDED_ASSETS_TPL = f"{GITHUB_RELEASES_URL}/expanded_assets/{{tag}}"
UPDATE_SKIPPED_TAG_KEY = "update_skipped_tag"
AUTO_CHECK_UPDATES_KEY = "auto_check_updates"

_VERSION_RE = re.compile(
    r"^\s*[vV]?(\d+(?:\.\d+)*)(?:[-._]?(alpha|beta|rc|pre|dev)[._-]?(\d*))?\s*$",
    re.IGNORECASE,
)


class UpdateCancelledError(RuntimeError):
    """Raised when the user cancels an in-progress update download."""


@dataclass(frozen=True)
class ReleaseInfo:
    """Normalized metadata for a GitHub Release."""

    tag_name: str
    version: str
    title: str
    body: str
    html_url: str
    published_at: str
    asset_name: str = ""
    download_url: str = ""
    asset_size: int = 0
    is_prerelease: bool = False


@dataclass(frozen=True)
class UpdateCheckResult:
    """Result of checking GitHub Releases against the installed version."""

    current_version: str
    has_update: bool
    release: ReleaseInfo | None = None
    error: str = ""


def format_bytes(num_bytes: int) -> str:
    """Format byte size into a readable string (e.g. '231.7 MB')."""
    if num_bytes <= 0:
        return "未知大小"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024.0 or unit == "GB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


def normalize_version_text(raw: str) -> str:
    """Strip leading 'v'/'V' and whitespace from a version string."""
    text = (raw or "").strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    return text.strip()


def parse_version(raw: str) -> tuple[tuple[int, ...], int, int, int]:
    """Parse a semver-like tag into a comparable tuple.

    Trailing zero components in the numeric portion are normalized so
    ``v1.1`` and ``1.1.0`` compare equal, while ``v1.1.1`` > ``1.1.0``.
    Final releases sort higher than pre-releases of the same base version.
    """
    text = (raw or "").strip()
    match = _VERSION_RE.match(text)
    if not match:
        nums = [int(x) for x in re.findall(r"\d+", text)]
        if not nums:
            return ((0,), 1, 0, 0)
        while len(nums) > 1 and nums[-1] == 0:
            nums.pop()
        return (tuple(nums), 1, 0, 0)

    nums = [int(p) for p in match.group(1).split(".")]
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()

    pre_label = (match.group(2) or "").lower()
    pre_num = int(match.group(3)) if match.group(3) else 0
    if not pre_label:
        return (tuple(nums), 1, 0, 0)

    pre_rank = {"dev": 0, "alpha": 1, "beta": 2, "pre": 3, "rc": 4}.get(pre_label, 1)
    return (tuple(nums), 0, pre_rank, pre_num)


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    """Return True iff *latest* is strictly newer than *current*."""
    latest_clean = (latest or "").strip()
    current_clean = (current or "").strip()
    if not latest_clean:
        return False
    return parse_version(latest_clean) > parse_version(current_clean)


def select_platform_asset(
    assets: list[dict[str, Any]],
    *,
    platform_name: str | None = None,
    machine: str | None = None,
) -> tuple[str, str, int]:
    """Select the best release asset `(name, browser_download_url, size)` for this OS/arch."""
    plat = (platform_name or sys.platform).lower()
    arch = (machine or platform.machine()).lower()

    candidates: list[tuple[int, str, str, int]] = []
    for item in assets or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or "").strip()
        size = int(item.get("size") or 0)
        if not name or not url:
            continue
        low = name.lower()
        if low.endswith(".sha256") or "source" in low:
            continue

        score = 0
        if plat.startswith("win"):
            if "win" in low and low.endswith(".zip"):
                score = 100
            elif "win" in low and low.endswith(".exe"):
                score = 95
            elif low.endswith(".exe"):
                score = 80
            elif low.endswith(".zip") and "mac" not in low and "linux" not in low:
                score = 60
        elif plat == "darwin":
            is_arm = any(tok in arch for tok in ("arm64", "aarch64"))
            if is_arm:
                if "arm64" in low and low.endswith(".dmg"):
                    score = 100
                elif "arm64" in low and low.endswith(".zip"):
                    score = 90
                elif "mac" in low and "intel" not in low and low.endswith(".dmg"):
                    score = 75
                elif "mac" in low and "intel" not in low and low.endswith(".zip"):
                    score = 70
            else:
                if ("intel" in low or "x64" in low or "x86_64" in low) and "mac" in low and low.endswith(".dmg"):
                    score = 100
                elif ("intel" in low or "x64" in low or "x86_64" in low) and "mac" in low and low.endswith(".zip"):
                    score = 90
                elif "mac" in low and "arm64" not in low and low.endswith(".dmg"):
                    score = 75
                elif "mac" in low and "arm64" not in low and low.endswith(".zip"):
                    score = 70
        else:
            if "linux" in low and (low.endswith(".appimage") or low.endswith(".tar.gz") or low.endswith(".zip")):
                score = 90

        if score > 0:
            candidates.append((score, name, url, size))

    if not candidates:
        return ("", "", 0)
    candidates.sort(key=lambda row: row[0], reverse=True)
    _, best_name, best_url, best_size = candidates[0]
    return (best_name, best_url, best_size)


def parse_release_payload(
    payload: dict[str, Any],
    *,
    platform_name: str | None = None,
    machine: str | None = None,
) -> ReleaseInfo:
    """Convert a GitHub Releases API JSON dict into a structured `ReleaseInfo`."""
    tag_name = str(payload.get("tag_name") or "").strip()
    version = normalize_version_text(tag_name)
    title = str(payload.get("name") or tag_name or "新版本").strip()
    body = str(payload.get("body") or "").strip()
    html_url = str(payload.get("html_url") or GITHUB_RELEASES_URL).strip()
    published_raw = str(payload.get("published_at") or "").strip()
    published_at = published_raw[:10] if len(published_raw) >= 10 else published_raw
    is_prerelease = bool(payload.get("prerelease", False))
    assets = payload.get("assets") if isinstance(payload.get("assets"), list) else []
    asset_name, download_url, asset_size = select_platform_asset(
        assets,
        platform_name=platform_name,
        machine=machine,
    )
    return ReleaseInfo(
        tag_name=tag_name,
        version=version,
        title=title,
        body=body,
        html_url=html_url,
        published_at=published_at,
        asset_name=asset_name,
        download_url=download_url,
        asset_size=asset_size,
        is_prerelease=is_prerelease,
    )


def _check_for_update_via_web_fallback(
    *,
    current_version: str,
    timeout: float,
    platform_name: str | None = None,
    machine: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> UpdateCheckResult | None:
    """Rate-limit-free fallback via github.com `/releases/latest` redirect + `/expanded_assets/<tag>`.

    Used automatically whenever `api.github.com` returns HTTP 403/429 (common on shared proxy/VPN IPs).
    """
    headers = {
        "User-Agent": f"BirdGalleryStudio/{current_version}",
        "Accept": "text/html,application/xhtml+xml",
    }
    try:
        req = urllib.request.Request(GITHUB_LATEST_RELEASE_WEB_URL, headers=headers)
        with urlopen_resilient(req, timeout=timeout, opener=opener) as resp:
            final_url = str(getattr(resp, "geturl", lambda: "")() or "")
            page_html = resp.read().decode("utf-8", errors="replace")
    except Exception:
        return None

    m_tag = re.search(r"/releases/tag/([^/?#\"'<>]+)", final_url)
    if not m_tag:
        m_tag = re.search(r"/releases/tag/([^/?#\"'<>]+)", page_html)
    if not m_tag:
        return None
    tag_name = urllib.parse.unquote(m_tag.group(1)).strip()
    if not tag_name:
        return None

    version = normalize_version_text(tag_name)
    html_url = f"{GITHUB_RELEASES_URL}/tag/{urllib.parse.quote(tag_name, safe='.-_+')}"
    published_at = ""
    m_date = re.search(r'<relative-time[^>]+datetime="(\d{4}-\d{2}-\d{2})', page_html)
    if m_date:
        published_at = m_date.group(1)

    # Fetch unthrottled asset listing HTML fragment for this release tag
    assets: list[dict[str, Any]] = []
    try:
        assets_url = GITHUB_EXPANDED_ASSETS_TPL.format(tag=urllib.parse.quote(tag_name, safe=".-_+"))
        a_req = urllib.request.Request(assets_url, headers=headers)
        with urlopen_resilient(a_req, timeout=timeout, opener=opener) as a_resp:
            assets_html = a_resp.read().decode("utf-8", errors="replace")
        seen_urls: set[str] = set()
        dl_prefix = f"/{GITHUB_OWNER}/{GITHUB_REPO}/releases/download/"
        for rel_href in re.findall(r'href="([^"]+)"', assets_html):
            if not rel_href.startswith(dl_prefix):
                continue
            full_url = f"https://github.com{rel_href}"
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)
            fname = urllib.parse.unquote(rel_href.rsplit("/", 1)[-1]).strip()
            if fname:
                assets.append({"name": fname, "browser_download_url": full_url, "size": 0})
    except Exception:
        pass

    asset_name, download_url, asset_size = select_platform_asset(
        assets,
        platform_name=platform_name,
        machine=machine,
    )
    release = ReleaseInfo(
        tag_name=tag_name,
        version=version,
        title=f"鸟羽集 · Bird Gallery Studio {tag_name}",
        body=f"检测到新版本 {tag_name}（已通过 GitHub 网页加速通道获取；点击下方按钮可直接下载更新，或前往发布页查看完整更新说明）。",
        html_url=html_url,
        published_at=published_at,
        asset_name=asset_name,
        download_url=download_url,
        asset_size=asset_size,
        is_prerelease=False,
    )
    return UpdateCheckResult(
        current_version=current_version,
        has_update=is_newer_version(release.tag_name, current_version),
        release=release,
    )


def check_for_update(
    *,
    current_version: str = APP_VERSION,
    api_url: str = GITHUB_LATEST_RELEASE_API,
    timeout: float = 8.0,
    platform_name: str | None = None,
    machine: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> UpdateCheckResult:
    """Query GitHub Releases API for the latest release and compare with *current_version*."""
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"BirdGalleryStudio/{current_version}",
        },
    )
    try:
        with urlopen_resilient(req, timeout=timeout, opener=opener) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            fallback = _check_for_update_via_web_fallback(
                current_version=current_version,
                timeout=timeout,
                platform_name=platform_name,
                machine=machine,
                opener=opener,
            )
            if fallback is not None:
                return fallback
            return UpdateCheckResult(
                current_version=current_version,
                has_update=False,
                error="GitHub API 请求频率受限（HTTP 403），请稍后再试或直接前往发布页查看。",
            )
        if exc.code == 404:
            return UpdateCheckResult(
                current_version=current_version,
                has_update=False,
                error="暂未在 GitHub 上找到已发布的正式版本。",
            )
        return UpdateCheckResult(
            current_version=current_version,
            has_update=False,
            error=f"检查更新失败（HTTP {exc.code}），请稍后重试。",
        )
    except urllib.error.URLError as exc:
        return UpdateCheckResult(
            current_version=current_version,
            has_update=False,
            error=f"无法连接到 GitHub（{exc.reason}），请检查网络或代理设置。",
        )
    except Exception as exc:
        return UpdateCheckResult(
            current_version=current_version,
            has_update=False,
            error=f"检查更新时发生异常：{exc}",
        )

    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("unexpected JSON root")
    except Exception:
        return UpdateCheckResult(
            current_version=current_version,
            has_update=False,
            error="GitHub 返回的更新信息格式无法解析，请稍后再试。",
        )

    if payload.get("draft"):
        return UpdateCheckResult(current_version=current_version, has_update=False)

    release = parse_release_payload(payload, platform_name=platform_name, machine=machine)
    if not release.tag_name:
        return UpdateCheckResult(
            current_version=current_version,
            has_update=False,
            error="未获取到最新版本号。",
        )

    has_update = is_newer_version(release.tag_name, current_version)
    return UpdateCheckResult(
        current_version=current_version,
        has_update=has_update,
        release=release,
    )


def download_release_asset(
    download_url: str,
    dest_path: Path,
    *,
    expected_size: int = 0,
    timeout: float = 30.0,
    chunk_size: int = 128 * 1024,
    on_progress: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    opener: Callable[..., Any] | None = None,
) -> Path:
    """Stream-download a release asset atomically to *dest_path* with progress & cancel support."""
    dest_path = dest_path.resolve()
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest_path.with_suffix(dest_path.suffix + ".part")

    req = urllib.request.Request(
        download_url,
        headers={"User-Agent": f"BirdGalleryStudio/{APP_VERSION}"},
    )
    downloaded = 0
    try:
        with urlopen_resilient(req, timeout=timeout, opener=opener) as resp:
            content_len = 0
            headers = getattr(resp, "headers", None)
            if headers is not None:
                raw_len = headers.get("Content-Length")
                if raw_len and str(raw_len).isdigit():
                    content_len = int(raw_len)
            total = content_len or max(0, int(expected_size))
            if on_progress is not None:
                on_progress(0, total)

            with part_path.open("wb") as fh:
                while True:
                    if should_cancel is not None and should_cancel():
                        raise UpdateCancelledError("用户已取消下载")
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total)

        if should_cancel is not None and should_cancel():
            raise UpdateCancelledError("用户已取消下载")
        if dest_path.exists():
            dest_path.unlink()
        part_path.replace(dest_path)
        return dest_path
    except BaseException:
        try:
            if part_path.exists():
                part_path.unlink()
        except OSError:
            pass
        raise


def can_self_replace_windows_exe(
    *,
    frozen: bool | None = None,
    platform_name: str | None = None,
    executable: Path | None = None,
) -> bool:
    """Return True when running as a packaged Windows `.exe` eligible for in-place replacement."""
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    plat = (platform_name or sys.platform).lower()
    exe_path = Path(executable or sys.executable)
    return is_frozen and plat.startswith("win") and exe_path.suffix.lower() == ".exe"


def stage_windows_exe_from_archive(downloaded_path: Path, staging_dir: Path) -> Path:
    """Extract or copy the updated Windows `.exe` (and `_internal/` for `--onedir` bundles) into *staging_dir*."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged_exe = staging_dir / "BirdGalleryStudio.exe.new"
    staged_internal = staging_dir / "_internal.new"
    if staged_exe.exists():
        staged_exe.unlink()
    if staged_internal.exists():
        shutil.rmtree(staged_internal, ignore_errors=True)

    suffix = downloaded_path.suffix.lower()
    if suffix == ".zip":
        with zipfile.ZipFile(downloaded_path, "r") as zf:
            exe_members = [
                info
                for info in zf.infolist()
                if not info.is_dir() and info.filename.lower().endswith(".exe")
            ]
            if not exe_members:
                raise ValueError("下载的压缩包中未找到可执行的 .exe 程序文件。")
            preferred = next(
                (m for m in exe_members if Path(m.filename).name.lower() == "birdgallerystudio.exe"),
                exe_members[0],
            )
            with zf.open(preferred, "r") as src, staged_exe.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)

            # Detect --onedir `_internal/` directory beside the exe in the zip archive
            exe_prefix = preferred.filename.rsplit("/", 1)[0] + "/" if "/" in preferred.filename else ""
            internal_prefix = f"{exe_prefix}_internal/"
            internal_members = [
                info
                for info in zf.infolist()
                if not info.is_dir() and info.filename.startswith(internal_prefix)
            ]
            if internal_members:
                staged_internal.mkdir(parents=True, exist_ok=True)
                internal_root = staged_internal.resolve()
                for info in internal_members:
                    rel_str = info.filename[len(internal_prefix) :]
                    if not rel_str or rel_str.startswith(("/", "\\")):
                        continue
                    rel_path = Path(rel_str)
                    if rel_path.is_absolute() or rel_path.drive or ".." in rel_path.parts:
                        continue
                    if any(":" in part for part in rel_path.parts):
                        continue
                    dest_file = (staged_internal / rel_path).resolve()
                    if not dest_file.is_relative_to(internal_root):
                        continue
                    dest_file.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, dest_file.open("wb") as dst:
                        shutil.copyfileobj(src, dst, length=1024 * 1024)
    elif suffix == ".exe":
        shutil.copy2(downloaded_path, staged_exe)
    else:
        raise ValueError(f"不支持的 Windows 更新包格式：{downloaded_path.name}")

    with staged_exe.open("rb") as fh:
        magic = fh.read(2)
    if magic != b"MZ":
        staged_exe.unlink(missing_ok=True)
        if staged_internal.exists():
            shutil.rmtree(staged_internal, ignore_errors=True)
        raise ValueError("解压后的更新程序校验失败（非有效的 Windows 可执行文件）。")
    return staged_exe


def create_windows_updater_script(
    current_exe: Path,
    new_exe: Path,
    pid: int,
    *,
    script_path: Path | None = None,
    relaunch: bool = True,
) -> Path:
    """Generate a Windows `.cmd` helper that atomically swaps the `.exe` after exit and relaunches.

    - Never calls `find /I` or `timeout` (both can hang/fail under detached/no-console or non-US PATH).
    - Uses `ping -n 2 127.0.0.1` for safe 1s delays and delayed variable expansion (`!TRIES!`) so retry
      bounds are always honored.
    - Keeps a temporary `.bak` backup during swap so interruption never leaves a broken executable.
    - Clears PyInstaller `_MEIPASS2` / `_PYI_*` variables before relaunching so the new `.exe` boots cleanly.
    - User data (`bird_gallery.db` and `.bird_gallery_cache`) in the same folder is never touched.
    """
    current_exe = current_exe.resolve()
    new_exe = new_exe.resolve()
    if script_path is None:
        tmp_dir = Path(tempfile.gettempdir())
        script_path = tmp_dir / f"bird_gallery_updater_{pid}.cmd"
    else:
        script_path = script_path.resolve()
        script_path.parent.mkdir(parents=True, exist_ok=True)

    staged_internal = new_exe.parent / "_internal.new"
    target_internal = current_exe.parent / "_internal"
    backup_internal = current_exe.parent / "_internal.bak"
    has_internal_update = staged_internal.is_dir()

    relaunch_line = f'start "" /D "{current_exe.parent}" "{current_exe}"' if relaunch else "rem relaunch disabled"
    lines = [
        "@echo off",
        "chcp 65001 >nul 2>&1",
        "setlocal",
        f'set "TARGET={current_exe}"',
        f'set "BACKUP={current_exe}.bak"',
        f'set "SOURCE={new_exe}"',
        f'set "APP_PID={int(pid)}"',
    ]
    if has_internal_update:
        lines.extend([
            f'set "INT_TARGET={target_internal}"',
            f'set "INT_BACKUP={backup_internal}"',
            f'set "INT_SOURCE={staged_internal}"',
        ])
    lines.extend([
        "rem Keep delayed expansion disabled so paths containing '!' are never corrupted",
        "rem Give exiting parent/child PyInstaller processes a brief moment to release locks",
        "ping -n 2 127.0.0.1 >nul",
        "set /a TRIES=0",
        ":swap_loop",
        'if not exist "%SOURCE%" goto end_fail',
        'if exist "%BACKUP%" del /F /Q "%BACKUP%" >nul 2>&1',
        'if not exist "%TARGET%" goto move_new_exe',
        'move /Y "%TARGET%" "%BACKUP%" >nul 2>&1',
        "if not errorlevel 1 goto move_new_exe",
        "set /a TRIES+=1",
        "if %TRIES% GEQ 45 goto end_fail",
        "ping -n 2 127.0.0.1 >nul",
        "goto swap_loop",
        ":move_new_exe",
        'move /Y "%SOURCE%" "%TARGET%" >nul 2>&1',
        "if not errorlevel 1 goto after_exe_swap",
        'copy /Y "%SOURCE%" "%TARGET%" >nul 2>&1',
        "if not errorlevel 1 (",
        '  del /F /Q "%SOURCE%" >nul 2>&1',
        "  goto after_exe_swap",
        ")",
        'if exist "%BACKUP%" move /Y "%BACKUP%" "%TARGET%" >nul 2>&1',
        "set /a TRIES+=1",
        "if %TRIES% GEQ 45 goto end_fail",
        "ping -n 2 127.0.0.1 >nul",
        "goto swap_loop",
        ":after_exe_swap",
    ])
    if has_internal_update:
        lines.extend([
            "set /a INT_TRIES=0",
            ":swap_internal_loop",
            'if exist "%INT_BACKUP%" rmdir /S /Q "%INT_BACKUP%" >nul 2>&1',
            'if not exist "%INT_TARGET%" goto move_new_internal',
            'move /Y "%INT_TARGET%" "%INT_BACKUP%" >nul 2>&1',
            "if not errorlevel 1 goto move_new_internal",
            "set /a INT_TRIES+=1",
            "if %INT_TRIES% GEQ 45 goto end_fail",
            "ping -n 2 127.0.0.1 >nul",
            "goto swap_internal_loop",
            ":move_new_internal",
            'move /Y "%INT_SOURCE%" "%INT_TARGET%" >nul 2>&1',
            "if not errorlevel 1 goto after_internal_swap",
            'xcopy /E /I /H /Y /Q "%INT_SOURCE%" "%INT_TARGET%" >nul 2>&1',
            "if not errorlevel 1 (",
            '  rmdir /S /Q "%INT_SOURCE%" >nul 2>&1',
            "  goto after_internal_swap",
            ")",
            'if exist "%INT_TARGET%" rmdir /S /Q "%INT_TARGET%" >nul 2>&1',
            'if exist "%INT_BACKUP%" move /Y "%INT_BACKUP%" "%INT_TARGET%" >nul 2>&1',
            "set /a INT_TRIES+=1",
            "if %INT_TRIES% GEQ 45 goto end_fail",
            "ping -n 2 127.0.0.1 >nul",
            "goto swap_internal_loop",
            ":after_internal_swap",
            'if exist "%INT_BACKUP%" rmdir /S /Q "%INT_BACKUP%" >nul 2>&1',
        ])
    lines.extend([
        'if exist "%BACKUP%" del /F /Q "%BACKUP%" >nul 2>&1',
        'set "_MEIPASS2="',
        'set "_PYI_ARCHIVE_FILE="',
        'set "_PYI_APPLICATION_HOME_DIR="',
        'set "_PYI_PARENT_PROCESS_LEVEL="',
        'set "_PYI_SPLASH_IPC="',
        relaunch_line,
        '(goto) 2>nul & del /F /Q "%~f0" >nul 2>&1',
        ":end_fail",
        'if exist "%BACKUP%" (',
        '  if exist "%TARGET%" del /F /Q "%TARGET%" >nul 2>&1',
        '  move /Y "%BACKUP%" "%TARGET%" >nul 2>&1',
        ')',
        'if defined INT_TARGET if exist "%INT_BACKUP%" (',
        '  if exist "%INT_TARGET%" rmdir /S /Q "%INT_TARGET%" >nul 2>&1',
        '  move /Y "%INT_BACKUP%" "%INT_TARGET%" >nul 2>&1',
        ')',
        "exit /b 1",
    ])
    script_path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return script_path


def launch_windows_updater_script(script_path: Path) -> None:
    """Spawn the Windows updater `.cmd` script silently without a blocking console window."""
    # Never combine CREATE_NO_WINDOW and DETACHED_PROCESS (Windows API documents them as mutually exclusive).
    creation_flags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )
    cmd_exe = os.environ.get("ComSpec") or "cmd.exe"
    subprocess.Popen(
        [cmd_exe, "/d", "/c", str(script_path)],
        cwd=str(script_path.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creation_flags,
    )


def resolve_default_download_dir(base_dir: Path | None = None) -> Path:
    """Return a writable folder for saving downloaded update installers."""
    if can_self_replace_windows_exe() and base_dir is not None:
        target = base_dir / ".bird_gallery_cache" / "updates"
    else:
        downloads = Path.home() / "Downloads"
        target = downloads if downloads.exists() else (base_dir or Path(tempfile.gettempdir())) / "updates"
    target.mkdir(parents=True, exist_ok=True)
    return target
