"""First-launch Welcome & Onboarding Guide Dialog for 鸟羽集 (BirdGalleryStudio)."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.theme import (
    apply_window_theme_chrome,
    render_brand_logo_pixmap,
)

WELCOME_COMPLETED_KEY = "welcome_completed"


class WelcomeGuideDialog(QDialog):
    """Interactive first-launch onboarding wizard guiding users through spots, checklists, and photo import."""

    def __init__(
        self,
        parent: QWidget | None,
        db: GalleryDatabase,
        *,
        on_open_locations: Callable[[], None],
        on_open_checklists: Callable[[], None],
        on_import_photos: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self.db = db
        self._on_open_locations = on_open_locations
        self._on_open_checklists = on_open_checklists
        self._on_import_photos = on_import_photos

        self.setWindowTitle("欢迎使用 鸟羽集 · 新手引导")
        self.setMinimumWidth(680)
        self.resize(720, 520)
        apply_window_theme_chrome(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(14)

        # ---- Hero Header ----
        hero = QFrame()
        hero.setObjectName("FieldGuideBanner")
        hero_h = QHBoxLayout(hero)
        hero_h.setContentsMargins(16, 14, 16, 14)
        hero_h.setSpacing(14)

        self.lbl_logo = QLabel()
        self.lbl_logo.setPixmap(render_brand_logo_pixmap(44))
        self.lbl_logo.setFixedSize(44, 44)
        hero_h.addWidget(self.lbl_logo, 0, Qt.AlignmentFlag.AlignTop)

        hero_text_v = QVBoxLayout()
        hero_text_v.setSpacing(4)

        lbl_title = QLabel("欢迎使用 鸟羽集")
        lbl_title.setObjectName("BannerHeroTitle")
        hero_text_v.addWidget(lbl_title)

        lbl_sub = QLabel(
            "本地观鸟摄影图库 · 1,416 种中国鸟类个人图鉴 · 观鸟报告与 eBird 热点联动"
        )
        lbl_sub.setObjectName("SecondaryBodyLabel")
        lbl_sub.setWordWrap(True)
        hero_text_v.addWidget(lbl_sub)

        self.lbl_progress = QLabel("")
        self.lbl_progress.setObjectName("AccentPrimaryLabel")
        hero_text_v.addWidget(self.lbl_progress)
        hero_h.addLayout(hero_text_v, 1)

        root.addWidget(hero)

        # ---- Step Cards ----
        cards_v = QVBoxLayout()
        cards_v.setSpacing(10)

        (
            self.card_locations,
            self.lbl_loc_status,
            self.btn_step_locations,
        ) = self._build_step_card(
            step_num="1",
            title="🗺️ 设置常用观鸟点与地图",
            description=(
                "添加你常去的观鸟公园、湿地或保护区，支持关联 eBird 热点与交互式地图标点。"
                "设置后，给照片或观鸟报告填地点时可一键拼音联想。"
            ),
            action_text="去设置观鸟点",
            on_click=self._handle_locations,
        )
        cards_v.addWidget(self.card_locations)

        (
            self.card_checklists,
            self.lbl_cl_status,
            self.btn_step_checklists,
        ) = self._build_step_card(
            step_num="2",
            title="📋 导入观鸟报告数据",
            description=(
                "支持中国观鸟记录中心报告 ID/链接同步、导出 Excel/CSV 批量拆分导入，或 eBird 清单导入。"
                "整理照片时将自动联动当日观鸟报告，置顶推荐当天记录到的鸟种。"
            ),
            action_text="去导入观鸟报告",
            on_click=self._handle_checklists,
        )
        cards_v.addWidget(self.card_checklists)

        (
            self.card_photos,
            self.lbl_photo_status,
            self.btn_step_photos,
        ) = self._build_step_card(
            step_num="3",
            title="📸 导入观鸟照片",
            description=(
                "选择硬盘或存储卡中的鸟片文件夹（支持 JPG / PNG / RAW 原片），"
                "自动提取相机与镜头 EXIF 光学参数、生成高速缩略图，开始整理并点亮个人鸟种图鉴。"
            ),
            action_text="选择文件夹导入",
            on_click=self._handle_import_photos,
        )
        cards_v.addWidget(self.card_photos)

        root.addLayout(cards_v, 1)

        # ---- Footer ----
        footer = QHBoxLayout()
        footer.setSpacing(10)

        self.chk_dont_show_again = QCheckBox("下次启动不再自动弹出（可随时在顶部「工具箱」中重新打开）")
        self.chk_dont_show_again.setChecked(True)
        footer.addWidget(self.chk_dont_show_again, 1)

        self.btn_start = QPushButton("开始使用鸟羽集")
        self.btn_start.setObjectName("PrimaryButton")
        self.btn_start.setMinimumWidth(136)
        self.btn_start.setMinimumHeight(34)
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start.clicked.connect(self.accept)
        footer.addWidget(self.btn_start)

        root.addLayout(footer)

        self.refresh_status()

    def _build_step_card(
        self,
        *,
        step_num: str,
        title: str,
        description: str,
        action_text: str,
        on_click: Callable[[], None],
    ) -> tuple[QFrame, QLabel, QPushButton]:
        card = QFrame()
        card.setObjectName("InspectorCard")
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(12)

        badge = QLabel(step_num)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(28, 28)
        badge.setObjectName("BadgePill")
        row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)

        text_v = QVBoxLayout()
        text_v.setSpacing(4)

        top_line = QHBoxLayout()
        top_line.setSpacing(8)
        lbl_t = QLabel(title)
        lbl_t.setObjectName("CardTitle")
        top_line.addWidget(lbl_t)

        lbl_status = QLabel("未配置")
        lbl_status.setObjectName("MutedHintLabel")
        top_line.addWidget(lbl_status)
        top_line.addStretch(1)
        text_v.addLayout(top_line)

        lbl_desc = QLabel(description)
        lbl_desc.setObjectName("SecondaryBodyLabel")
        lbl_desc.setWordWrap(True)
        text_v.addWidget(lbl_desc)
        row.addLayout(text_v, 1)

        btn = QPushButton(action_text)
        btn.setObjectName("SubtleActionBtn")
        btn.setMinimumWidth(124)
        btn.setMinimumHeight(32)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(on_click)
        row.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)

        return card, lbl_status, btn

    def _handle_locations(self) -> None:
        self._on_open_locations()
        self.refresh_status()

    def _handle_checklists(self) -> None:
        self._on_open_checklists()
        self.refresh_status()

    def _handle_import_photos(self) -> None:
        self._on_import_photos()
        self.refresh_status()

    def refresh_status(self) -> None:
        """Read current DB counts and update step completion indicators."""
        fav_cnt = len(self.db.list_favorite_locations())
        cl_cnt = self.db.count_checklists()
        stats = self.db.get_stats()
        photo_cnt = int(stats.get("total_photos", 0) or 0)

        done = 0
        if fav_cnt > 0:
            done += 1
            self.lbl_loc_status.setText(f"✓ 已设置 {fav_cnt} 个常用鸟点")
            self.lbl_loc_status.setObjectName("AccentPrimaryLabel")
        else:
            self.lbl_loc_status.setText("尚未设置")
            self.lbl_loc_status.setObjectName("MutedHintLabel")

        if cl_cnt > 0:
            done += 1
            self.lbl_cl_status.setText(f"✓ 已导入 {cl_cnt} 篇观鸟报告")
            self.lbl_cl_status.setObjectName("AccentPrimaryLabel")
        else:
            self.lbl_cl_status.setText("尚未导入")
            self.lbl_cl_status.setObjectName("MutedHintLabel")

        if photo_cnt > 0:
            done += 1
            self.lbl_photo_status.setText(f"✓ 图库已有 {photo_cnt} 张照片")
            self.lbl_photo_status.setObjectName("AccentPrimaryLabel")
        else:
            self.lbl_photo_status.setText("尚未导入")
            self.lbl_photo_status.setObjectName("MutedHintLabel")

        for lbl in (self.lbl_loc_status, self.lbl_cl_status, self.lbl_photo_status):
            st = lbl.style()
            if st is not None:
                st.unpolish(lbl)
                st.polish(lbl)

        if done == 3:
            self.lbl_progress.setText("🎉 全部 3 项初始化引导已完成，随时开始整理你的观鸟图库！")
        else:
            self.lbl_progress.setText(f"初始化进度：已完成 {done} / 3 项（可按需跳过，随时在顶部工具栏操作）")

    def done(self, result: int) -> None:
        if self.chk_dont_show_again.isChecked():
            self.db.set_setting(WELCOME_COMPLETED_KEY, "1")
        super().done(result)
