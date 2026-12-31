"""Unit and GUI tests for GitHub Release update checking, staging, and prompt UI."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import urllib.error
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.theme import build_stylesheet, get_active_theme
from bird_gallery.gui.update_dialog import UpdateAvailableDialog
from bird_gallery.updater import (
    APP_VERSION,
    UPDATE_SKIPPED_TAG_KEY,
    ReleaseInfo,
    UpdateCancelledError,
    UpdateCheckResult,
    check_for_update,
    create_windows_updater_script,
    download_release_asset,
    is_newer_version,
    select_platform_asset,
    stage_windows_exe_from_archive,
)


class _FakeHttpResponse:
    def __init__(self, data: bytes, headers: dict[str, str] | None = None) -> None:
        self._buf = io.BytesIO(data)
        self.headers = headers or {"Content-Length": str(len(data))}

    def read(self, amt: int = -1) -> bytes:
        return self._buf.read(amt)

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *_args) -> None:
        return None


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_version_comparison_and_prerelease_ordering() -> None:
    assert not is_newer_version("v1.1", "1.1.0")
    assert not is_newer_version("1.1.0", "1.1.0")
    assert not is_newer_version("v1.0.9", "1.1.0")
    assert is_newer_version("v1.1.1", "1.1.0")
    assert is_newer_version("v1.2", "1.1.0")
    assert is_newer_version("v2.0.0", "1.1.0")
    assert is_newer_version("v1.2.0-beta.1", "1.1.0")
    assert is_newer_version("v1.2.0", "1.2.0-beta.1")


def test_select_platform_asset_windows_and_macos() -> None:
    assets = [
        {"name": "BirdGalleryStudio-v1.2-source.zip", "browser_download_url": "https://example/src.zip", "size": 100},
        {"name": "BirdGalleryStudio-v1.2-win64.zip.sha256", "browser_download_url": "https://example/win.sha256", "size": 64},
        {"name": "BirdGalleryStudio-v1.2-win64.zip", "browser_download_url": "https://example/win64.zip", "size": 240_000_000},
        {"name": "BirdGalleryStudio-v1.2-macos-arm64.zip", "browser_download_url": "https://example/arm64.zip", "size": 210_000_000},
        {"name": "BirdGalleryStudio-v1.2-macos-arm64.dmg", "browser_download_url": "https://example/arm64.dmg", "size": 205_000_000},
        {"name": "BirdGalleryStudio-v1.2-macos-intel-x64.dmg", "browser_download_url": "https://example/intel.dmg", "size": 215_000_000},
    ]

    win_name, win_url, win_size = select_platform_asset(assets, platform_name="win32", machine="AMD64")
    assert win_name == "BirdGalleryStudio-v1.2-win64.zip"
    assert win_url == "https://example/win64.zip"
    assert win_size == 240_000_000

    arm_name, _, _ = select_platform_asset(assets, platform_name="darwin", machine="arm64")
    assert arm_name == "BirdGalleryStudio-v1.2-macos-arm64.dmg"

    intel_name, _, _ = select_platform_asset(assets, platform_name="darwin", machine="x86_64")
    assert intel_name == "BirdGalleryStudio-v1.2-macos-intel-x64.dmg"


def test_check_for_update_mock_payload_and_errors() -> None:
    payload = {
        "tag_name": "v1.2.0",
        "name": "鸟羽集 v1.2.0",
        "body": "- 新增四套宋韵高对比度主题\n- 新增自动检测更新",
        "html_url": "https://github.com/cutehalo/BirdGalleryStudio/releases/tag/v1.2.0",
        "published_at": "2026-12-03T08:00:00Z",
        "draft": False,
        "prerelease": False,
        "assets": [
            {
                "name": "BirdGalleryStudio-v1.2.0-win64.zip",
                "browser_download_url": "https://example/BirdGalleryStudio-v1.2.0-win64.zip",
                "size": 235_000_000,
            }
        ],
    }

    res = check_for_update(
        current_version="1.1.0",
        platform_name="win32",
        machine="AMD64",
        opener=lambda _req, timeout=8.0: _FakeHttpResponse(json.dumps(payload).encode("utf-8")),
    )
    assert res.has_update is True
    assert res.error == ""
    assert res.release is not None
    assert res.release.tag_name == "v1.2.0"
    assert res.release.published_at == "2026-12-03"
    assert res.release.asset_name == "BirdGalleryStudio-v1.2.0-win64.zip"

    same_res = check_for_update(
        current_version="1.2.0",
        opener=lambda _req, timeout=8.0: _FakeHttpResponse(json.dumps(payload).encode("utf-8")),
    )
    assert same_res.has_update is False

    def _raise_offline(_req, timeout=8.0):
        raise urllib.error.URLError("offline")

    err_res = check_for_update(current_version="1.1.0", opener=_raise_offline)
    assert err_res.has_update is False
    assert "无法连接到 GitHub" in err_res.error


def test_download_staging_and_windows_updater_script(tmp_path: Path) -> None:
    # Build a synthetic portable release zip containing a valid-header exe
    src_zip_bytes = io.BytesIO()
    with zipfile.ZipFile(src_zip_bytes, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("BirdGalleryStudio/BirdGalleryStudio.exe", b"MZ" + b"\x90" * 4096)
        zf.writestr("BirdGalleryStudio/README.md", "# BirdGalleryStudio")
    raw_zip = src_zip_bytes.getvalue()

    progress_events: list[tuple[int, int]] = []
    dest_zip = tmp_path / "downloads" / "BirdGalleryStudio-v1.2-win64.zip"
    saved = download_release_asset(
        "https://example/win64.zip",
        dest_zip,
        chunk_size=128,
        on_progress=lambda d, t: progress_events.append((d, t)),
        opener=lambda _req, timeout=30.0: _FakeHttpResponse(raw_zip),
    )
    assert saved == dest_zip.resolve()
    assert dest_zip.exists()
    assert not dest_zip.with_suffix(".zip.part").exists()
    assert progress_events[-1][0] == len(raw_zip)

    # Cancel cleans up .part file
    cancel_dest = tmp_path / "downloads" / "cancelled.zip"
    try:
        download_release_asset(
            "https://example/win64.zip",
            cancel_dest,
            chunk_size=64,
            should_cancel=lambda: True,
            opener=lambda _req, timeout=30.0: _FakeHttpResponse(raw_zip),
        )
        raise AssertionError("Expected UpdateCancelledError")
    except UpdateCancelledError:
        pass
    assert not cancel_dest.exists()
    assert not cancel_dest.with_suffix(".zip.part").exists()

    # Stage Windows .exe and generate updater script
    staged_exe = stage_windows_exe_from_archive(dest_zip, tmp_path / "stage")
    assert staged_exe.exists()
    assert staged_exe.read_bytes()[:2] == b"MZ"

    fake_current_exe = tmp_path / "dist" / "BirdGalleryStudio.exe"
    fake_current_exe.parent.mkdir(parents=True, exist_ok=True)
    fake_current_exe.write_bytes(b"MZold")

    script_path = create_windows_updater_script(
        current_exe=fake_current_exe,
        new_exe=staged_exe,
        pid=12345,
        script_path=tmp_path / "updater.cmd",
        relaunch=True,
    )
    script_text = script_path.read_text(encoding="utf-8")
    assert "BirdGalleryStudio.exe" in script_text
    assert "12345" in script_text
    assert "bird_gallery.db" not in script_text
    # Regression guard: must never use `find /I` or `timeout` (which stalled Windows updates)
    assert "find /I" not in script_text
    assert "find /i" not in script_text
    assert "timeout " not in script_text.lower()
    assert "if %TRIES% GEQ 45 goto end_fail" in script_text
    assert "EnableDelayedExpansion" not in script_text
    assert '_MEIPASS2=' in script_text

    # On Windows, actually execute a non-relaunch updater script (including Chinese path)
    # to prove atomic swap completes cleanly with zero console hang and preserves bird_gallery.db.
    if sys.platform.startswith("win"):
        cn_dir = tmp_path / "鸟羽集更新测试"
        cn_dir.mkdir(parents=True, exist_ok=True)
        live_exe = cn_dir / "BirdGalleryStudio.exe"
        live_db = cn_dir / "bird_gallery.db"
        live_exe.write_bytes(b"MZ_OLD_VERSION")
        live_db.write_bytes(b"SQLITE_USER_DATA")

        new_payload = b"MZ" + b"\x90" * 2048 + b"NEW_V12"
        new_staged = cn_dir / "stage" / "BirdGalleryStudio.exe.new"
        new_staged.parent.mkdir(parents=True, exist_ok=True)
        new_staged.write_bytes(new_payload)

        exec_script = create_windows_updater_script(
            current_exe=live_exe,
            new_exe=new_staged,
            pid=os.getpid(),
            script_path=tmp_path / "run_updater.cmd",
            relaunch=False,
        )
        completed = subprocess.run(
            [os.environ.get("ComSpec") or "cmd.exe", "/d", "/c", str(exec_script)],
            cwd=str(exec_script.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert completed.returncode == 0
        assert live_exe.read_bytes() == new_payload
        assert live_db.read_bytes() == b"SQLITE_USER_DATA"
        assert not new_staged.exists()
        assert not live_exe.with_name(live_exe.name + ".bak").exists()
        assert not exec_script.exists()


def test_gui_update_dialog_skip_and_header_badge(tmp_path: Path) -> None:
    app = _ensure_qapp()
    db_path = tmp_path / "bird_gallery.db"
    thumbs_dir = tmp_path / "thumbs"
    win = MainWindow(db_path=db_path, thumbnail_dir=thumbs_dir)

    # Hidden by default when no update has been detected
    assert hasattr(win, "btn_check_update")
    assert win.btn_check_update.isHidden() is True
    assert win.btn_check_update.objectName() == "UpdateNowBtn"
    assert win.btn_check_update.text() == "立即更新"

    # Blue background + white text QSS rule is present across themes
    qss = build_stylesheet(get_active_theme())
    assert "QPushButton#UpdateNowBtn" in qss
    assert "background-color: #2563EB;" in qss
    assert "color: #FFFFFF;" in qss

    # No-update check keeps button hidden
    no_update_res = UpdateCheckResult(current_version=APP_VERSION, has_update=False, release=None)
    assert win.handle_update_check_result(no_update_res, silent=True) is False
    assert win.btn_check_update.isHidden() is True

    release = ReleaseInfo(
        tag_name="v1.2.0",
        version="1.2.0",
        title="鸟羽集 v1.2.0",
        body="新增自动更新与主题优化",
        html_url="https://github.com/cutehalo/BirdGalleryStudio/releases/tag/v1.2.0",
        published_at="2026-12-03",
        asset_name="BirdGalleryStudio-v1.2.0-win64.zip",
        download_url="https://example/BirdGalleryStudio-v1.2.0-win64.zip",
        asset_size=240_000_000,
    )
    result = UpdateCheckResult(current_version=APP_VERSION, has_update=True, release=release)

    # Startup check finding an update reveals the blue '立即更新' button
    assert win.handle_update_check_result(result, silent=True) is True
    app.processEvents()
    assert win.btn_check_update.isHidden() is False
    assert win.btn_check_update.text() == "立即更新"
    assert win.btn_check_update.objectName() == "UpdateNowBtn"

    # Dialog displays release notes and supports skipping the version (hides button again)
    dlg = UpdateAvailableDialog(
        win,
        release,
        current_version=APP_VERSION,
        base_dir=tmp_path,
        on_skip_version=win._skip_update_version,
    )
    assert "新增自动更新与主题优化" in dlg.notes_view.toPlainText()
    dlg.btn_skip.click()
    app.processEvents()

    assert dlg.user_choice == "skip"
    assert win.db.get_setting(UPDATE_SKIPPED_TAG_KEY, "") == "v1.2.0"
    assert win.btn_check_update.isHidden() is True

    # Subsequent silent check for the skipped tag keeps button hidden
    shown = win.handle_update_check_result(result, silent=True)
    assert shown is False
    assert win.btn_check_update.isHidden() is True

    win.close()
    app.processEvents()


def test_certifi_ssl_context_and_fallback_behavior(monkeypatch) -> None:
    import ssl
    import urllib.request
    from bird_gallery.net_ssl import build_certifi_ssl_context, urlopen_resilient

    ctx = build_certifi_ssl_context()
    assert ctx is not None
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True

    # Verify SSL error on certifi falls back once to system context, while HTTP 403 does NOT retry
    calls: list[object] = []

    def _fake_urlopen(req, timeout=15.0, context=None):
        calls.append(context)
        if len(calls) == 1:
            raise urllib.error.URLError(ssl.SSLCertVerificationError(1, "custom enterprise CA"))
        return _FakeHttpResponse(b"ok")

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    with urlopen_resilient("https://example.com", timeout=5.0) as resp:
        assert resp.read() == b"ok"
    assert len(calls) == 2


def test_check_for_update_http_403_falls_back_to_web_release_page() -> None:
    class _RedirectFakeResp(_FakeHttpResponse):
        def __init__(self, data: bytes, final_url: str) -> None:
            super().__init__(data)
            self._final_url = final_url

        def geturl(self) -> str:
            return self._final_url

    def _mock_opener(req, timeout=8.0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "api.github.com" in url:
            raise urllib.error.HTTPError(url, 403, "rate limit exceeded", hdrs=None, fp=None)
        if url.endswith("/releases/latest"):
            html = b'<html><body><relative-time datetime="2026-12-27T01:10:00Z"></relative-time></body></html>'
            return _RedirectFakeResp(html, "https://github.com/cutehalo/BirdGalleryStudio/releases/tag/v1.4")
        if "/releases/expanded_assets/v1.4" in url:
            html = (
                b'<a href="/cutehalo/BirdGalleryStudio/releases/download/v1.4/BirdGalleryStudio-v1.4-win64.zip">win</a>'
                b'<a href="/cutehalo/BirdGalleryStudio/releases/download/v1.4/BirdGalleryStudio-v1.4-macos-arm64.dmg">mac</a>'
            )
            return _RedirectFakeResp(html, url)
        raise AssertionError(f"Unexpected URL: {url}")

    win_res = check_for_update(
        current_version="1.2.0",
        platform_name="win32",
        machine="AMD64",
        opener=_mock_opener,
    )
    assert win_res.error == ""
    assert win_res.has_update is True
    assert win_res.release is not None
    assert win_res.release.tag_name == "v1.4"
    assert win_res.release.published_at == "2026-12-27"
    assert win_res.release.asset_name == "BirdGalleryStudio-v1.4-win64.zip"
    assert win_res.release.download_url.endswith("/releases/download/v1.4/BirdGalleryStudio-v1.4-win64.zip")

    mac_res = check_for_update(
        current_version="1.4.0",
        platform_name="darwin",
        machine="arm64",
        opener=_mock_opener,
    )
    assert mac_res.error == ""
    assert mac_res.has_update is False
    assert mac_res.release is not None
    assert mac_res.release.asset_name == "BirdGalleryStudio-v1.4-macos-arm64.dmg"
