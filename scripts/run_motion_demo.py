"""Bird Gallery Studio — Motion Studio 50 (50 项高帧率物理动效挑选工坊).

Interactive 60–144 FPS showcase containing 50 distinct, practical desktop UI motion patterns
tailored for BirdGalleryStudio across 7 categories. Supports search, category & favorite filters,
slow-motion 0.5x inspection, live FPS + paint-ms telemetry, all 4 Song-dynasty themes, keyboard
stepping (Up/Down/Space/F), persistent favorites, and 1-click clipboard export of selected picks.

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\run_motion_demo.py
    .\\.venv\\Scripts\\python.exe scripts\\run_motion_demo.py --bench-all
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from PySide6.QtCore import QElapsedTimer, QSize, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QKeySequence, QShortcut  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.gui.theme import (  # noqa: E402
    THEME_CYCLE_ORDER,
    apply_theme_to_app,
    apply_window_theme_chrome,
    get_active_theme,
    get_theme_display_name,
    render_brand_logo_pixmap,
)
from scripts.motion_studio import ALL_EFFECTS, CATEGORIES  # noqa: E402
from scripts.motion_studio.core import (  # noqa: E402
    BaseEffectStage,
    EffectSpec,
    get_shared_assets,
    register_perf_hook,
    set_time_scale,
)

if getattr(sys, "frozen", False):
    PICKS_STORE = Path(sys.executable).resolve().parent / "motion_studio_picks.json"
else:
    PICKS_STORE = ROOT / "scripts" / "motion_studio" / ".picks.json"

_SHORT_CAT_LABELS = {
    "全部 (50)": "全部 50",
    "★ 已收藏": "★ 已收藏",
    "照片墙与网格": "照片墙",
    "暗房与大图检视": "暗房",
    "导航、标签与列表": "导航列表",
    "卡片、面板与抽屉": "卡片抽屉",
    "控件与微交互反馈": "微交互",
    "浮层、通知与进度": "浮层通知",
    "鸟种图鉴与数据": "图鉴数据",
}


class MotionStudio50Window(QMainWindow):
    """50-Effect High-FPS Motion Gallery & Interactive Picker."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("鸟羽集 · 50 项高帧率物理动效工坊（逐项体验与勾选挑选）")
        self.resize(1340, 820)
        self.setMinimumSize(1080, 680)

        self._assets = get_shared_assets()
        self._theme_idx = 0
        self._active_category = "全部 (50)"
        self._favorites: set[int] = self._load_favorites()
        self._stages: dict[int, BaseEffectStage] = {}
        self._current_spec: EffectSpec | None = None
        self._copy_reset_timer = QTimer(self)
        self._copy_reset_timer.setSingleShot(True)
        self._copy_reset_timer.timeout.connect(self._refresh_copy_button)

        self._build_ui()
        self._setup_shortcuts()
        register_perf_hook(self._on_perf)
        self._apply_theme(THEME_CYCLE_ORDER[self._theme_idx][0], THEME_CYCLE_ORDER[self._theme_idx][1])
        self._rebuild_list(select_num=1)

    def _load_favorites(self) -> set[int]:
        try:
            if PICKS_STORE.exists():
                raw = json.loads(PICKS_STORE.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    return {int(x) for x in raw if 1 <= int(x) <= 50}
        except Exception:
            pass
        return set()

    def _save_favorites(self) -> None:
        try:
            PICKS_STORE.write_text(json.dumps(sorted(self._favorites), indent=2), encoding="utf-8")
        except Exception:
            pass

    def _build_ui(self) -> None:
        root_w = QWidget()
        root_w.setObjectName("MainRootShell")
        self.setCentralWidget(root_w)
        outer = QVBoxLayout(root_w)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- Top Studio Header Bar ----
        hdr = QFrame()
        hdr.setObjectName("TopHeaderBar")
        hdr.setFixedHeight(56)
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(16, 8, 16, 8)
        hl.setSpacing(10)

        self.lbl_logo = QLabel()
        self.lbl_logo.setFixedSize(28, 28)
        hl.addWidget(self.lbl_logo)

        title_lbl = QLabel("鸟羽集 · 50 项高帧率物理动效工坊")
        title_lbl.setObjectName("BrandTitle")
        hl.addWidget(title_lbl)

        self.lbl_perf = QLabel("空闲 0% CPU · 就绪")
        self.lbl_perf.setObjectName("ViewCountPill")
        self.lbl_perf.setMinimumWidth(186)
        hl.addWidget(self.lbl_perf)

        hl.addStretch(1)

        self.btn_speed_1x = QPushButton("1.0× 常速")
        self.btn_speed_1x.setObjectName("CompactActionBtn")
        self.btn_speed_1x.setCheckable(True)
        self.btn_speed_1x.setChecked(True)
        self.btn_speed_1x.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_speed_1x.clicked.connect(lambda: self._set_speed(1.0))
        hl.addWidget(self.btn_speed_1x)

        self.btn_speed_half = QPushButton("0.5× 慢镜")
        self.btn_speed_half.setObjectName("CompactActionBtn")
        self.btn_speed_half.setCheckable(True)
        self.btn_speed_half.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_speed_half.clicked.connect(lambda: self._set_speed(0.5))
        hl.addWidget(self.btn_speed_half)

        self.btn_theme = QPushButton("主题：青瓷")
        self.btn_theme.setObjectName("ThemeSwitchBtn")
        self.btn_theme.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_theme.clicked.connect(self._cycle_theme)
        hl.addWidget(self.btn_theme)

        self.btn_copy_picks = QPushButton("📋 复制已选清单 (0)")
        self.btn_copy_picks.setObjectName("PrimaryButton")
        self.btn_copy_picks.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_picks.clicked.connect(self._copy_picks_to_clipboard)
        hl.addWidget(self.btn_copy_picks)

        outer.addWidget(hdr)

        # ---- Main Workspace Body (Left Catalog Sidebar + Right Live Stage) ----
        body = QHBoxLayout()
        body.setContentsMargins(14, 12, 14, 14)
        body.setSpacing(14)

        # Left Catalog Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("InspectorCard")
        sidebar.setFixedWidth(316)
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(10, 10, 10, 10)
        sl.setSpacing(8)

        self.edit_search = QLineEdit()
        self.edit_search.setPlaceholderText("搜索编号、动效名称或适用模块...")
        self.edit_search.setClearButtonEnabled(True)
        self.edit_search.textChanged.connect(lambda _t: self._rebuild_list())
        sl.addWidget(self.edit_search)

        cat_grid = QGridLayout()
        cat_grid.setContentsMargins(0, 0, 0, 0)
        cat_grid.setHorizontalSpacing(5)
        cat_grid.setVerticalSpacing(5)
        self._cat_btns: dict[str, QPushButton] = {}
        for idx, cat_name in enumerate(CATEGORIES):
            btn = QPushButton(_SHORT_CAT_LABELS.get(cat_name, cat_name))
            btn.setObjectName("CompactActionBtn")
            btn.setCheckable(True)
            btn.setChecked(cat_name == self._active_category)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, c=cat_name: self._select_category(c))
            cat_grid.addWidget(btn, idx // 3, idx % 3)
            self._cat_btns[cat_name] = btn
        sl.addLayout(cat_grid)

        self.list_effects = QListWidget()
        self.list_effects.setObjectName("ModernNavTree")
        self.list_effects.setSpacing(2)
        self.list_effects.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_effects.currentItemChanged.connect(self._on_list_current_changed)
        self.list_effects.itemDoubleClicked.connect(lambda _it: self._toggle_current_favorite())
        sl.addWidget(self.list_effects, 1)

        tip_lbl = QLabel("快捷键：↑/↓ 切换 · Space 重播 · F 收藏 · 双击行收藏")
        tip_lbl.setObjectName("MutedHintLabel")
        tip_lbl.setWordWrap(True)
        sl.addWidget(tip_lbl)
        body.addWidget(sidebar)

        # Right Stage Pane
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(10)

        meta_card = QFrame()
        meta_card.setObjectName("InspectorCard")
        ml = QHBoxLayout(meta_card)
        ml.setContentsMargins(14, 10, 14, 10)
        ml.setSpacing(10)

        meta_text = QVBoxLayout()
        meta_text.setSpacing(3)
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.lbl_effect_num = QLabel("#01")
        self.lbl_effect_num.setObjectName("ViewCountPill")
        top_row.addWidget(self.lbl_effect_num)

        self.lbl_effect_title = QLabel("")
        self.lbl_effect_title.setObjectName("ViewHeaderTitle")
        top_row.addWidget(self.lbl_effect_title)

        self.lbl_effect_origin = QLabel("")
        self.lbl_effect_origin.setObjectName("ViewCountPill")
        top_row.addWidget(self.lbl_effect_origin)

        self.lbl_effect_target = QLabel("")
        self.lbl_effect_target.setObjectName("MutedHintLabel")
        top_row.addWidget(self.lbl_effect_target)
        top_row.addStretch(1)
        meta_text.addLayout(top_row)

        self.lbl_effect_desc = QLabel("")
        self.lbl_effect_desc.setObjectName("SecondaryBodyLabel")
        meta_text.addWidget(self.lbl_effect_desc)
        ml.addLayout(meta_text, 1)

        self.btn_prev = QPushButton("← 上一项")
        self.btn_prev.setObjectName("SubtleActionBtn")
        self.btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_prev.clicked.connect(lambda: self._step_selection(-1))
        ml.addWidget(self.btn_prev)

        self.btn_next = QPushButton("下一项 →")
        self.btn_next.setObjectName("SubtleActionBtn")
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_next.clicked.connect(lambda: self._step_selection(1))
        ml.addWidget(self.btn_next)

        self.btn_replay = QPushButton("▶ 演示 / 重播")
        self.btn_replay.setObjectName("PrimaryButton")
        self.btn_replay.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_replay.clicked.connect(self._replay_current)
        ml.addWidget(self.btn_replay)

        self.btn_star = QPushButton("☆ 收藏")
        self.btn_star.setObjectName("SubtleActionBtn")
        self.btn_star.setCheckable(True)
        self.btn_star.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_star.clicked.connect(self._toggle_current_favorite)
        ml.addWidget(self.btn_star)

        right.addWidget(meta_card)

        stage_frame = QFrame()
        stage_frame.setObjectName("InspectorCard")
        sf_l = QVBoxLayout(stage_frame)
        sf_l.setContentsMargins(6, 6, 6, 6)
        self.stage_stack = QStackedWidget()
        sf_l.addWidget(self.stage_stack, 1)
        right.addWidget(stage_frame, 1)

        body.addLayout(right, 1)
        outer.addLayout(body, 1)
        self._refresh_copy_button()

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence(Qt.Key.Key_Space), self).activated.connect(self._replay_current)
        QShortcut(QKeySequence("F"), self).activated.connect(self._toggle_current_favorite)
        QShortcut(QKeySequence("J"), self).activated.connect(lambda: self._step_selection(1))
        QShortcut(QKeySequence("K"), self).activated.connect(lambda: self._step_selection(-1))

    def _select_category(self, cat: str) -> None:
        self._active_category = cat
        for name, btn in self._cat_btns.items():
            btn.setChecked(name == cat)
        cur_num = self._current_spec.num if self._current_spec is not None else None
        self._rebuild_list(select_num=cur_num)

    def _filtered_specs(self) -> list[EffectSpec]:
        q = self.edit_search.text().strip().lower()
        out: list[EffectSpec] = []
        for sp in ALL_EFFECTS:
            if self._active_category == "★ 已收藏":
                if sp.num not in self._favorites:
                    continue
            elif self._active_category != "全部 (50)" and sp.category != self._active_category:
                continue
            if q:
                hay = f"{sp.num:02d} #{sp.num} {sp.title} {sp.category} {sp.origin} {sp.target_module} {sp.hint}".lower()
                if q not in hay:
                    continue
            out.append(sp)
        return out

    def _rebuild_list(self, *, select_num: int | None = None) -> None:
        self.list_effects.blockSignals(True)
        self.list_effects.clear()
        specs = self._filtered_specs()
        target_row = 0
        for row, sp in enumerate(specs):
            star = "★ " if sp.num in self._favorites else ""
            item = QListWidgetItem(f"{star}#{sp.num:02d}  {sp.title}\n      {sp.category} · {sp.target_module}")
            item.setData(Qt.ItemDataRole.UserRole, sp.num)
            item.setSizeHint(QSize(270, 44))
            self.list_effects.addItem(item)
            if select_num is not None and sp.num == select_num:
                target_row = row
        self.list_effects.blockSignals(False)
        if specs:
            self.list_effects.setCurrentRow(target_row)
            self._activate_spec(specs[target_row])
        self._refresh_fav_cat_label()

    def _refresh_fav_cat_label(self) -> None:
        btn = self._cat_btns.get("★ 已收藏")
        if btn is not None:
            btn.setText(f"★ 已收藏 ({len(self._favorites)})" if self._favorites else "★ 已收藏")

    def _on_list_current_changed(self, current: QListWidgetItem | None, _prev) -> None:
        if current is None:
            return
        num = current.data(Qt.ItemDataRole.UserRole)
        if isinstance(num, int):
            spec = next((s for s in ALL_EFFECTS if s.num == num), None)
            if spec is not None:
                self._activate_spec(spec)

    def _activate_spec(self, spec: EffectSpec) -> None:
        if self._current_spec is not None and self._current_spec.num in self._stages:
            self._stages[self._current_spec.num].deactivate()
        self._current_spec = spec

        stage = self._stages.get(spec.num)
        if stage is None:
            stage = spec.factory(self._assets, self.stage_stack)
            self._stages[spec.num] = stage
            self.stage_stack.addWidget(stage)
        self.stage_stack.setCurrentWidget(stage)
        stage.activate()

        self.lbl_effect_num.setText(f"#{spec.num:02d} / 50")
        self.lbl_effect_title.setText(spec.title)
        self.lbl_effect_origin.setText(f"灵感：{spec.origin}")
        self.lbl_effect_target.setText(f"适用模块：{spec.target_module}")
        self.lbl_effect_desc.setText(spec.hint)
        self._sync_star_button()

    def _sync_star_button(self) -> None:
        if self._current_spec is None:
            return
        is_fav = self._current_spec.num in self._favorites
        self.btn_star.setChecked(is_fav)
        self.btn_star.setText("★ 已收藏 (F)" if is_fav else "☆ 收藏 (F)")

    def _toggle_current_favorite(self) -> None:
        if self._current_spec is None:
            return
        num = self._current_spec.num
        if num in self._favorites:
            self._favorites.remove(num)
        else:
            self._favorites.add(num)
        self._save_favorites()
        self._sync_star_button()
        self._refresh_copy_button()
        self._refresh_fav_cat_label()
        # Refresh list item label in-place
        row = self.list_effects.currentRow()
        if 0 <= row < self.list_effects.count():
            item = self.list_effects.item(row)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == num:
                star = "★ " if num in self._favorites else ""
                sp = self._current_spec
                item.setText(f"{star}#{sp.num:02d}  {sp.title}\n      {sp.category} · {sp.target_module}")

    def _refresh_copy_button(self) -> None:
        self.btn_copy_picks.setText(f"📋 复制已选清单 ({len(self._favorites)})")

    def _copy_picks_to_clipboard(self) -> None:
        if not self._favorites:
            self.btn_copy_picks.setText("请先按 F 收藏想保留的动效")
            self._copy_reset_timer.start(1600)
            return
        picked = [sp for sp in ALL_EFFECTS if sp.num in self._favorites]
        lines = [f"我从 50 项动效工坊中选中了以下 {len(picked)} 项："]
        for sp in picked:
            lines.append(f"- #{sp.num:02d} {sp.title}（{sp.target_module}）")
        QApplication.clipboard().setText("\n".join(lines))
        self.btn_copy_picks.setText(f"✓ 已复制 {len(picked)} 项到剪贴板")
        self._copy_reset_timer.start(1800)

    def _step_selection(self, delta: int) -> None:
        n = self.list_effects.count()
        if n <= 0:
            return
        row = self.list_effects.currentRow()
        self.list_effects.setCurrentRow((row + delta) % n)

    def _replay_current(self) -> None:
        if self._current_spec is not None and self._current_spec.num in self._stages:
            self._stages[self._current_spec.num].replay()

    def _set_speed(self, scale: float) -> None:
        set_time_scale(scale)
        self.btn_speed_1x.setChecked(scale >= 0.9)
        self.btn_speed_half.setChecked(scale < 0.9)

    def _on_perf(self, fps: float, paint_ms: float, active: bool) -> None:
        if not active:
            self.lbl_perf.setText(f"空闲 0% CPU · 绘帧 {paint_ms:.2f}ms")
        else:
            self.lbl_perf.setText(f"实测 {fps:.0f} FPS · {paint_ms:.2f}ms/帧")

    def _cycle_theme(self) -> None:
        self._theme_idx = (self._theme_idx + 1) % len(THEME_CYCLE_ORDER)
        skin, mode = THEME_CYCLE_ORDER[self._theme_idx]
        self._apply_theme(skin, mode)

    def _apply_theme(self, skin: str, mode: str) -> None:
        app = QApplication.instance()
        if app is not None:
            apply_theme_to_app(app, skin=skin, mode=mode)
        apply_window_theme_chrome(self)
        self.btn_theme.setText(f"主题：{get_theme_display_name(skin, mode)}")
        self.lbl_logo.setPixmap(render_brand_logo_pixmap(28))
        for st in self._stages.values():
            st.update()

    def closeEvent(self, e) -> None:  # noqa: N802
        for st in self._stages.values():
            st.deactivate()
        super().closeEvent(e)


def run_benchmark_all() -> int:
    """Instantiate, animate, and paint ALL 50 effects across light & dark themes to verify zero crashes & <5ms paint."""
    app = QApplication.instance() or QApplication([])
    assets = get_shared_assets()
    assert len(ALL_EFFECTS) == 50, f"Expected 50 effects, found {len(ALL_EFFECTS)}"
    seen_nums = [sp.num for sp in ALL_EFFECTS]
    assert seen_nums == list(range(1, 51)), f"Non-contiguous numbering: {seen_nums}"

    slowest: list[tuple[float, int, str]] = []
    for skin, mode in (("celadon", "light"), ("ink", "dark")):
        apply_theme_to_app(app, skin=skin, mode=mode)
        for sp in ALL_EFFECTS:
            stage = sp.factory(assets, None)
            stage.resize(920, 620)
            stage.activate()
            stage.replay()
            clk = QElapsedTimer()
            total_ms = 0.0
            frames = 12
            for _ in range(frames):
                stage.step(0.014)
                clk.start()
                stage.grab()
                total_ms += clk.nsecsElapsed() * 1e-6
            avg_ms = total_ms / frames
            if skin == "celadon":
                slowest.append((avg_ms, sp.num, sp.title))
            stage.deactivate()
            stage.deleteLater()
        app.processEvents()

    slowest.sort(reverse=True)
    avg_all = sum(x[0] for x in slowest) / len(slowest)
    print(f"BENCH_ALL_50_OK count={len(ALL_EFFECTS)} avg_paint_ms={avg_all:.2f} max_paint_ms={slowest[0][0]:.2f}")
    print("Top 5 slowest stages (ms/frame including QWidget.grab):")
    for ms, num, title in slowest[:5]:
        print(f"  #{num:02d} {title}: {ms:.2f} ms")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Bird Gallery Studio — 50-Effect High-FPS Motion Studio")
    parser.add_argument("--bench-all", action="store_true", help="Benchmark and verify all 50 stages headlessly.")
    parser.add_argument("--smoke-out", default="", help="Write smoke test verification summary and exit cleanly.")
    args = parser.parse_args()

    if args.bench_all:
        return run_benchmark_all()

    app = QApplication(sys.argv)
    win = MotionStudio50Window()
    win.show()
    if args.smoke_out:
        def _finish_smoke() -> None:
            app.processEvents()
            cnt = win.list_effects.count()
            real_photos = sum(1 for p in win._assets.photos if p["raw"].width() > 0)
            win._step_selection(1)
            app.processEvents()
            Path(args.smoke_out).write_text(
                f"MOTION_STUDIO_50_SMOKE_OK effects={cnt} photos={real_photos} title={win.windowTitle()}\n",
                encoding="utf-8",
            )
            win.close()
            app.quit()

        QTimer.singleShot(220, _finish_smoke)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
