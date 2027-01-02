"""Left navigation sidebar: Multi-dimensional Catalog Tree + Zero-Hang Lazy Disk Browser."""

from __future__ import annotations

import ctypes
import os
import re
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, QThread, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.catalog import CatalogService
from bird_gallery.gui.icons import get_svg_icon
from bird_gallery.gui.motion import attach_sidebar_row_bloom, install_tactile_button_motion
from bird_gallery.gui.motion_preview_18 import attach_smooth_tree_branch, trigger_gentle_shake
from bird_gallery.gui.stickers import StickerIconProvider
from bird_gallery.gui.theme import get_active_theme, get_active_ui_style
from bird_gallery.models import FilterQuery
from bird_gallery.repository import REPOSITORY_CONFIG_SETTING_KEY, RepositoryConfig

_DUMMY_ROLE = Qt.ItemDataRole.UserRole + 10
_LOADED_ROLE = Qt.ItemDataRole.UserRole + 11
_ICON_KIND_ROLE = Qt.ItemDataRole.UserRole + 12
_COUNT_SUFFIX_RE = re.compile(r"^(.*?)(?:\s+·\s+(\d+)|\s+\((\d+(?:\s*(?:目|种))?)\))$")


class _ModernNavTreeDelegate(QStyledItemDelegate):
    """Editorial sidebar tree delegate: clean rounded pill selection + right-aligned count pills."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        tok = get_active_theme()
        prof = get_active_ui_style()

        raw_text = opt.text or ""
        is_selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        is_hovered = bool(opt.state & QStyle.StateFlag.State_MouseOver)
        is_selectable = bool(index.flags() & Qt.ItemFlag.ItemIsSelectable)
        use_floating_pill = prof.nav_active_style == "floating_pill"

        label_text = raw_text
        count_badge = ""
        m = _COUNT_SUFFIX_RE.match(raw_text)
        if m:
            label_text = m.group(1).strip()
            count_badge = (m.group(2) or m.group(3) or "").strip()

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        row_rect = QRectF(opt.rect).adjusted(2.0, 1.5, -4.0, -1.5)
        rad = min(float(tok.radius_item), row_rect.height() / 2.0)
        bloom_ctrl = getattr(self.parent(), "_row_bloom_ctrl", None)
        gliding_hover = bool(bloom_ctrl is not None and bloom_ctrl.has_gliding_hover())
        if is_selected and is_selectable:
            path = QPainterPath()
            path.addRoundedRect(row_rect, rad, rad)
            if use_floating_pill:
                painter.fillPath(path, QColor(tok.card_bg))
                if prof.border_softness != "borderless":
                    painter.setPen(QColor(tok.border_card))
                    painter.drawPath(path)
            else:
                painter.fillPath(path, QColor(tok.primary_container))
        elif is_hovered and is_selectable and not gliding_hover:
            hov_bg = QColor(255, 255, 255, 14) if tok.is_dark else QColor(15, 23, 42, 12)
            path = QPainterPath()
            path.addRoundedRect(row_rect, rad, rad)
            painter.fillPath(path, hov_bg)

        if bloom_ctrl is not None and is_selectable:
            bloom_ctrl.paint_row_ink_bloom(painter, row_rect, rad, index, tok)

        left_x = int(row_rect.left()) + 10
        right_limit = int(row_rect.right()) - 8

        # Right-aligned count pill
        if count_badge:
            badge_font = QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold)
            painter.setFont(badge_font)
            bm = painter.fontMetrics()
            bw = max(22, bm.horizontalAdvance(count_badge) + 12)
            bh = min(18, int(row_rect.height()) - 6)
            bx = right_limit - bw
            by = int(row_rect.top() + (row_rect.height() - bh) / 2.0)
            b_rect = QRectF(float(bx), float(by), float(bw), float(bh))
            b_path = QPainterPath()
            b_path.addRoundedRect(b_rect, bh / 2.0, bh / 2.0)
            if is_selected and is_selectable:
                if use_floating_pill:
                    b_bg = QColor(tok.primary)
                    b_fg = QColor(tok.on_primary)
                else:
                    b_bg = QColor(tok.primary)
                    b_bg.setAlpha(45)
                    b_fg = QColor(tok.on_primary_container)
            else:
                b_bg = QColor(255, 255, 255, 18) if tok.is_dark else QColor(15, 23, 42, 14)
                b_fg = QColor(tok.text_muted)
            painter.fillPath(b_path, b_bg)
            painter.setPen(b_fg)
            painter.drawText(b_rect, Qt.AlignmentFlag.AlignCenter, count_badge)
            right_limit = bx - 6

        # Optional icon (sticker or linear SVG) with subtle spring pop on click
        if not opt.icon.isNull():
            icon_sz = min(20, max(14, int(row_rect.height()) - 8))
            iy = int(row_rect.top() + (row_rect.height() - icon_sz) / 2.0)
            sc = bloom_ctrl.icon_scale_for(index) if bloom_ctrl is not None else 1.0
            if abs(sc - 1.0) > 0.005:
                painter.save()
                cx = left_x + icon_sz / 2.0
                cy = iy + icon_sz / 2.0
                painter.translate(cx, cy)
                painter.scale(sc, sc)
                painter.translate(-cx, -cy)
                opt.icon.paint(painter, QRect(left_x, iy, icon_sz, icon_sz), Qt.AlignmentFlag.AlignCenter)
                painter.restore()
            else:
                opt.icon.paint(painter, QRect(left_x, iy, icon_sz, icon_sz), Qt.AlignmentFlag.AlignCenter)
            left_x += icon_sz + 6

        # Elided title text
        text_font = QFont(opt.font)
        if is_selected and is_selectable:
            text_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(text_font)
        if not is_selectable:
            text_col = QColor(tok.text_muted)
        elif is_selected:
            text_col = QColor(tok.text_primary if use_floating_pill else tok.on_primary_container)
        else:
            text_col = QColor(tok.text_primary)
        painter.setPen(text_col)
        avail_w = max(24, right_limit - left_x)
        elided = painter.fontMetrics().elidedText(label_text, Qt.TextElideMode.ElideRight, avail_w)
        painter.drawText(
            QRect(left_x, int(row_rect.top()), avail_w, int(row_rect.height())),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided,
        )
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        sz = super().sizeHint(option, index)
        return QSize(sz.width(), max(28, sz.height() + 4))


def _norm_disk_path(path_str: str) -> str:
    s = (path_str or "").strip()
    if not s:
        return ""
    try:
        return os.path.normcase(os.path.normpath(s))
    except Exception:
        return s.lower()


def _list_roots_fast() -> list[tuple[str, str, str]]:
    """List quick folders and drive letters as (label, path, icon_kind) without invoking Windows Shell."""
    if os.name == "nt":
        roots: list[tuple[str, str, str]] = []
        home = Path.home()
        for label, sub, kind in (
            ("桌面", home / "Desktop", "desktop"),
            ("图片", home / "Pictures", "pictures"),
            ("下载", home / "Downloads", "download"),
        ):
            if sub.exists():
                roots.append((label, str(sub), kind))

        try:
            bitmask = ctypes.windll.kernel32.GetLogicalDrives()
            for idx in range(26):
                if bitmask & (1 << idx):
                    drive = f"{chr(65 + idx)}:\\"
                    roots.append((f"本地磁盘 ({drive[:2]})", drive, "drive"))
        except Exception:
            roots.append(("本地磁盘 (C:)", "C:\\", "drive"))
        return roots

    home = Path.home()
    posix_roots: list[tuple[str, str, str]] = []
    for label, sub, kind in (
        ("桌面", home / "Desktop", "desktop"),
        ("图片", home / "Pictures", "pictures"),
        ("下载", home / "Downloads", "download"),
    ):
        if sub.exists():
            posix_roots.append((label, str(sub), kind))
    posix_roots.append(("个人主目录", str(home), "folder"))
    if sys.platform == "darwin":
        volumes = Path("/Volumes")
        if volumes.is_dir():
            try:
                for vol in sorted(volumes.iterdir()):
                    if not vol.name.startswith("."):
                        posix_roots.append((f"存储卷 ({vol.name})", str(vol), "drive"))
            except OSError:
                pass
    posix_roots.append(("根目录 (/)", "/", "drive"))
    return posix_roots


class _CleanNavTreeWidget(QTreeWidget):
    """QTreeWidget with zero branch-gutter selection square, crisp chevrons, and fluid nav rail passes."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ModernNavTree")

    def paintEvent(self, event) -> None:  # noqa: N802
        ctrl = getattr(self, "_row_bloom_ctrl", None)
        if ctrl is not None:
            p_under = QPainter(self.viewport())
            ctrl.paint_underlay(p_under, event.rect())
            p_under.end()
        super().paintEvent(event)
        if ctrl is not None:
            p_over = QPainter(self.viewport())
            ctrl.paint_overlay(p_over, event.rect())
            p_over.end()

    def drawBranches(self, painter: QPainter, rect: QRect, index) -> None:
        if not self.model().hasChildren(index):
            return
        tok = get_active_theme()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(tok.text_muted), 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        cx = float(rect.right()) - 7.5
        cy = float(rect.center().y()) + 0.5
        bctrl = getattr(self, "_smooth_branch_ctrl", None)
        deg = bctrl.chevron_angle_for(index, self.isExpanded(index)) if bctrl is not None else (90.0 if self.isExpanded(index) else 0.0)
        painter.translate(cx, cy)
        painter.rotate(deg)
        painter.drawPolyline([QPointF(-1.7, -3.4), QPointF(1.9, 0.0), QPointF(-1.7, 3.4)])
        painter.restore()


class _DiskNavTreeDelegate(QStyledItemDelegate):
    """Refined disk browser delegate with crisp SVG folder/drive icons and unmistakable active-directory highlight."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:  # noqa: N802
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        tok = get_active_theme()
        prof = get_active_ui_style()
        use_floating_pill = prof.nav_active_style == "floating_pill"

        label_text = opt.text or ""
        path_str = str(index.data(Qt.ItemDataRole.UserRole) or "")
        icon_kind = str(index.data(_ICON_KIND_ROLE) or "folder")
        is_selectable = bool(index.flags() & Qt.ItemFlag.ItemIsSelectable)
        is_hovered = bool(opt.state & QStyle.StateFlag.State_MouseOver)
        is_selected = bool(opt.state & QStyle.StateFlag.State_Selected)

        tree = self.parent()
        active_norm = getattr(tree, "_active_path_norm", "") if tree is not None else ""
        is_active_dir = bool(active_norm and path_str and _norm_disk_path(path_str) == active_norm)
        is_highlighted = (is_active_dir or is_selected) and is_selectable
        is_expanded = isinstance(tree, QTreeWidget) and tree.isExpanded(index)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        row_rect = QRectF(opt.rect).adjusted(2.0, 1.5, -4.0, -1.5)
        rad = min(float(tok.radius_item), row_rect.height() / 2.0)
        bloom_ctrl = getattr(tree, "_row_bloom_ctrl", None) if tree is not None else None
        gliding_hover = bool(bloom_ctrl is not None and bloom_ctrl.has_gliding_hover())

        if is_highlighted:
            path = QPainterPath()
            path.addRoundedRect(row_rect, rad, rad)
            if use_floating_pill:
                painter.fillPath(path, QColor(tok.card_bg))
                painter.setPen(QPen(QColor(tok.primary_border), 1.2))
                painter.drawPath(path)
            else:
                painter.fillPath(path, QColor(tok.primary_container))
                painter.setPen(QPen(QColor(tok.primary_border), 1.0))
                painter.drawPath(path)
        elif is_hovered and is_selectable and not gliding_hover:
            hov_bg = QColor(255, 255, 255, 16) if tok.is_dark else QColor(15, 23, 42, 13)
            path = QPainterPath()
            path.addRoundedRect(row_rect, rad, rad)
            painter.fillPath(path, hov_bg)

        if bloom_ctrl is not None and is_selectable:
            bloom_ctrl.paint_row_ink_bloom(painter, row_rect, rad, index, tok)

        left_x = int(row_rect.left()) + 10
        right_limit = int(row_rect.right()) - 8

        # Theme-tinted 1.5px vector icon with subtle spring pop on click
        if is_selectable:
            eff_kind = "folder_open" if (icon_kind == "folder" and (is_highlighted or is_expanded)) else icon_kind
            icon_color = tok.primary if is_highlighted else tok.text_secondary
            ic = get_svg_icon(eff_kind, color=icon_color, size=15)
            icon_sz = 15
            iy = int(row_rect.top() + (row_rect.height() - icon_sz) / 2.0)
            sc = bloom_ctrl.icon_scale_for(index) if bloom_ctrl is not None else 1.0
            if abs(sc - 1.0) > 0.005:
                painter.save()
                cx = left_x + icon_sz / 2.0
                cy = iy + icon_sz / 2.0
                painter.translate(cx, cy)
                painter.scale(sc, sc)
                painter.translate(-cx, -cy)
                ic.paint(painter, QRect(left_x, iy, icon_sz, icon_sz), Qt.AlignmentFlag.AlignCenter)
                painter.restore()
            else:
                ic.paint(painter, QRect(left_x, iy, icon_sz, icon_sz), Qt.AlignmentFlag.AlignCenter)
            left_x += icon_sz + 7

        # Crisp elided folder name
        text_font = QFont(opt.font)
        if is_highlighted:
            text_font.setWeight(QFont.Weight.Bold)
        painter.setFont(text_font)
        if not is_selectable:
            text_col = QColor(tok.text_muted)
        elif is_highlighted:
            text_col = QColor(tok.text_primary if use_floating_pill else tok.on_primary_container)
        else:
            text_col = QColor(tok.text_primary)
        painter.setPen(text_col)

        avail_w = max(24, right_limit - left_x)
        elided = painter.fontMetrics().elidedText(label_text, Qt.TextElideMode.ElideRight, avail_w)
        painter.drawText(
            QRect(left_x, int(row_rect.top()), avail_w, int(row_rect.height())),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided,
        )
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # noqa: N802
        sz = super().sizeHint(option, index)
        return QSize(sz.width(), max(30, sz.height() + 6))


class LazyDiskTreeWidget(_CleanNavTreeWidget):
    """Ultra-fast folder tree powered by os.scandir with on-demand subfolder arrows and clear active highlight."""

    folder_clicked = Signal(str)
    folder_delete_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None, *, allow_context_delete: bool = False) -> None:
        super().__init__(parent)
        self._allow_context_delete = bool(allow_context_delete)
        self.setHeaderHidden(True)
        self.setIndentation(16)
        self.setUniformRowHeights(True)
        self.setAnimated(True)
        self.setItemDelegate(_DiskNavTreeDelegate(self))
        attach_sidebar_row_bloom(self, show_accent_bar=False)
        attach_smooth_tree_branch(self)
        self.itemClicked.connect(self._on_item_clicked)
        self.itemDoubleClicked.connect(self._on_item_double_clicked)
        if self._allow_context_delete:
            self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.customContextMenuRequested.connect(self._on_disk_context_menu)
        self._populated = False
        self._active_path_norm: str = ""

    def set_active_folder_path(self, path_str: str) -> None:
        self._active_path_norm = _norm_disk_path(path_str)
        ctrl = getattr(self, "_row_bloom_ctrl", None)
        if ctrl is not None and self._active_path_norm:
            cur = self.currentItem()
            if cur is not None:
                p = str(cur.data(0, Qt.ItemDataRole.UserRole) or "")
                if _norm_disk_path(p) == self._active_path_norm:
                    ctrl.sync_active_index(self.indexFromItem(cur), animate=self.isVisible())
        self.viewport().update()

    def ensure_roots_loaded(self) -> None:
        if self._populated:
            return
        self._populated = True
        self.clear()
        for label, path_str, icon_kind in _list_roots_fast():
            node = QTreeWidgetItem(self, [label])
            node.setData(0, Qt.ItemDataRole.UserRole, path_str)
            node.setData(0, _LOADED_ROLE, False)
            node.setData(0, _ICON_KIND_ROLE, icon_kind)
            node.setToolTip(0, path_str)

    def drawBranches(self, painter: QPainter, rect: QRect, index) -> None:  # noqa: N802
        # Only draw chevron arrow AFTER a folder has been opened AND confirmed to have subdirectories
        item = self.itemFromIndex(index)
        if item is None or not bool(item.data(0, _LOADED_ROLE)) or item.childCount() <= 0:
            return
        tok = get_active_theme()
        path_str = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
        is_active = bool(self._active_path_norm and path_str and _norm_disk_path(path_str) == self._active_path_norm)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(tok.primary if is_active else tok.text_muted), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        cx = float(rect.right()) - 7.5
        cy = float(rect.center().y()) + 0.5
        bctrl = getattr(self, "_smooth_branch_ctrl", None)
        deg = bctrl.chevron_angle_for(index, self.isExpanded(index)) if bctrl is not None else (90.0 if self.isExpanded(index) else 0.0)
        painter.translate(cx, cy)
        painter.rotate(deg)
        painter.drawPolyline([QPointF(-1.7, -3.4), QPointF(1.9, 0.0), QPointF(-1.7, 3.4)])
        painter.restore()

    def load_subdirectories_for_item(self, item: QTreeWidgetItem) -> int:
        """Scan immediate subdirectories on demand; returns subdir count (arrow appears iff count > 0)."""
        if bool(item.data(0, _LOADED_ROLE)):
            return item.childCount()
        item.setData(0, _LOADED_ROLE, True)
        folder_str = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
        if not folder_str:
            return 0

        subdirs: list[tuple[str, str]] = []
        try:
            with os.scandir(folder_str) as it:
                for entry in it:
                    try:
                        if entry.name.startswith(".") or entry.name.startswith("$"):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            subdirs.append((entry.name, entry.path))
                    except OSError:
                        continue
        except OSError:
            return 0

        subdirs.sort(key=lambda x: x[0].lower())
        for name, full_path in subdirs[:1000]:
            child = QTreeWidgetItem(item, [name])
            child.setData(0, Qt.ItemDataRole.UserRole, full_path)
            child.setData(0, _LOADED_ROLE, False)
            child.setData(0, _ICON_KIND_ROLE, "folder")
            child.setToolTip(0, full_path)

        if subdirs:
            item.setExpanded(True)
        self.viewport().update()
        return len(subdirs)

    def _on_item_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        path_str = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
        if not path_str:
            return
        self.set_active_folder_path(path_str)
        self.load_subdirectories_for_item(item)
        self.folder_clicked.emit(path_str)

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        if bool(item.data(0, _LOADED_ROLE)) and item.childCount() > 0:
            item.setExpanded(not item.isExpanded())
            self.viewport().update()

    @staticmethod
    def is_protected_root(path_str: str, icon_kind: str = "") -> bool:
        """Return True for drive roots (C:\\, /) or top-level OS user folders that must not be deleted."""
        if icon_kind in ("drive", "desktop", "pictures", "download"):
            return True
        try:
            p = Path(path_str).resolve()
            if p.parent == p:
                return True
        except Exception:
            return True
        return False

    def _on_disk_context_menu(self, pos) -> None:
        item = self.itemAt(pos)
        if item is None:
            return
        path_str = str(item.data(0, Qt.ItemDataRole.UserRole) or "").strip()
        if not path_str:
            return
        icon_kind = str(item.data(0, _ICON_KIND_ROLE) or "folder")

        menu = QMenu(self)
        act_reveal = QAction("📂 在资源管理器中打开", self)
        act_reveal.triggered.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(path_str)))
        menu.addAction(act_reveal)

        menu.addSeparator()
        act_delete = QAction("🗑 删除文件夹（移入回收站）", self)
        if self.is_protected_root(path_str, icon_kind):
            act_delete.setEnabled(False)
            act_delete.setToolTip("系统驱动器或常用根目录不可直接删除")
        else:
            act_delete.triggered.connect(lambda _c=False, p=path_str: self.folder_delete_requested.emit(p))
        menu.addAction(act_delete)

        menu.exec(self.viewport().mapToGlobal(pos))

    def remove_folder_node(self, path_str: str) -> bool:
        """Remove the tree item matching *path_str* (and any descendants) after deleting a folder."""
        target_norm = _norm_disk_path(path_str)
        if not target_norm:
            return False

        def _walk(parent: QTreeWidgetItem | None) -> bool:
            count = self.topLevelItemCount() if parent is None else parent.childCount()
            removed = False
            for i in range(count - 1, -1, -1):
                node = self.topLevelItem(i) if parent is None else parent.child(i)
                if node is None:
                    continue
                node_norm = _norm_disk_path(str(node.data(0, Qt.ItemDataRole.UserRole) or ""))
                if node_norm == target_norm:
                    if parent is None:
                        self.takeTopLevelItem(i)
                    else:
                        parent.takeChild(i)
                    removed = True
                elif _walk(node):
                    removed = True
            return removed

        changed = _walk(None)
        if changed:
            if self._active_path_norm == target_norm or self._active_path_norm.startswith(target_norm + os.sep):
                self._active_path_norm = ""
            self.viewport().update()
        return changed


class FastFolderPickerDialog(QDialog):
    """Instant, Shell-extension-free dark folder picker dialog with direct path input."""

    def __init__(self, parent: QWidget | None, title: str = "选择文件夹") -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 480)

        layout = QVBoxLayout(self)
        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("路径:"))
        self.edit_path = QLineEdit()
        self.edit_path.setPlaceholderText("点击下方文件夹，或直接粘贴文件夹路径（如 D:\\鸟片）")
        path_row.addWidget(self.edit_path, 1)
        layout.addLayout(path_row)

        self.disk_tree = LazyDiskTreeWidget(self)
        self.disk_tree.ensure_roots_loaded()
        self.disk_tree.folder_clicked.connect(self.edit_path.setText)
        layout.addWidget(self.disk_tree, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定选择")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _validate_and_accept(self) -> None:
        raw = self.edit_path.text().strip().strip('"')
        if not raw or not os.path.isdir(raw):
            QMessageBox.warning(self, "无效目录", "请选择或输入一个存在的文件夹路径。")
            return
        self.edit_path.setText(raw)
        self.accept()

    def selected_folder(self) -> str:
        return self.edit_path.text().strip()


class _StickerAtlasPrewarmWorker(QThread):
    """Decodes the bundled bird sticker sprite sheet off the UI thread so startup never stalls."""

    atlas_ready = Signal()

    def __init__(self, provider: StickerIconProvider, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider = provider
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        if self._cancelled:
            return
        self._provider.prewarm_atlas()
        if not self._cancelled:
            self.atlas_ready.emit()


class NavigatorPanel(QWidget):
    """Lightroom-style left sidebar with Catalog Collections/Trees and Direct Disk File Browser."""

    filter_selected = Signal(object, str)  # (FilterQuery, view_title)
    open_field_guide_requested = Signal()
    open_location_manager_requested = Signal()
    open_checklist_manager_requested = Signal()
    disk_folder_selected = Signal(str)  # folder_path for live disk preview
    disk_folder_delete_requested = Signal(str)  # folder_path to move to OS Recycle Bin
    import_disk_folder_requested = Signal(str)  # folder_path to import into catalog
    albums_changed = Signal()

    def __init__(self, catalog: CatalogService) -> None:
        super().__init__()
        self.catalog = catalog
        self._stickers = StickerIconProvider()
        self._sticker_prewarm_worker: _StickerAtlasPrewarmWorker | None = None
        self._pending_species_nodes: list[tuple[QTreeWidgetItem, str, str, int]] = []
        self._refresh_generation = 0
        self._current_disk_path: str = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(True)
        layout.addWidget(self.tabs)

        # ---- Tab 1: 图库与相册导航 ----
        cat_tab = QWidget()
        cat_layout = QVBoxLayout(cat_tab)
        cat_layout.setContentsMargins(8, 8, 8, 6)
        cat_layout.setSpacing(6)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self.btn_new_album = QPushButton("新建相册")
        self.btn_new_album.setObjectName("SubtleActionBtn")
        self.btn_new_album.setIconSize(QSize(13, 13))
        self.btn_new_album.clicked.connect(self._create_album_dialog)
        install_tactile_button_motion(self.btn_new_album, primary=False)
        self.btn_open_guide = QPushButton("鸟种图鉴")
        self.btn_open_guide.setObjectName("SubtleActionBtn")
        self.btn_open_guide.setIconSize(QSize(13, 13))
        self.btn_open_guide.clicked.connect(self.open_field_guide_requested.emit)
        install_tactile_button_motion(self.btn_open_guide, primary=False)
        btn_row.addWidget(self.btn_new_album, 1)
        btn_row.addWidget(self.btn_open_guide, 1)
        cat_layout.addLayout(btn_row)

        self.tree = _CleanNavTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.setIconSize(QSize(20, 20))
        self.tree.setItemDelegate(_ModernNavTreeDelegate(self.tree))
        attach_sidebar_row_bloom(self.tree, show_accent_bar=True)
        attach_smooth_tree_branch(self.tree)
        self.tree.itemClicked.connect(self._on_tree_item_clicked)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._on_tree_context_menu)
        cat_layout.addWidget(self.tree, 1)

        self.tabs.addTab(cat_tab, "图库导航")

        # ---- Tab 2: 浏览磁盘（零阻塞目录树） ----
        disk_tab = QWidget()
        disk_layout = QVBoxLayout(disk_tab)
        disk_layout.setContentsMargins(8, 8, 8, 6)
        disk_layout.setSpacing(6)

        jump_row = QHBoxLayout()
        jump_row.setSpacing(6)
        self.edit_quick_path = QLineEdit()
        self.edit_quick_path.setPlaceholderText("输入或粘贴目录路径回车直达...")
        self.edit_quick_path.setClearButtonEnabled(True)
        self.edit_quick_path.returnPressed.connect(self._on_quick_path_entered)
        jump_row.addWidget(self.edit_quick_path, 1)
        disk_layout.addLayout(jump_row)

        self.btn_import_current = QPushButton("导入当前目录到图库")
        self.btn_import_current.setObjectName("PrimaryButton")
        self.btn_import_current.setMinimumWidth(0)
        self.btn_import_current.setIconSize(QSize(14, 14))
        self.btn_import_current.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_import_current.setEnabled(False)
        self.btn_import_current.clicked.connect(self._on_import_current_disk_folder)
        install_tactile_button_motion(self.btn_import_current, primary=True)
        disk_layout.addWidget(self.btn_import_current)

        self.fs_tree = LazyDiskTreeWidget(self, allow_context_delete=True)
        self.fs_tree.folder_clicked.connect(self._on_disk_folder_clicked)
        self.fs_tree.folder_delete_requested.connect(self.disk_folder_delete_requested.emit)
        disk_layout.addWidget(self.fs_tree, 1)

        self.tabs.addTab(disk_tab, "浏览磁盘")
        self.tabs.currentChanged.connect(self._on_tab_switched)

    def _on_tab_switched(self, tab_idx: int) -> None:
        if tab_idx == 1:
            self.fs_tree.ensure_roots_loaded()

    def _on_quick_path_entered(self) -> None:
        p = self.edit_quick_path.text().strip().strip('"')
        if p and os.path.isdir(p):
            self._on_disk_folder_clicked(p)
        else:
            trigger_gentle_shake(self.edit_quick_path)

    def refresh(self) -> None:
        """Rebuild all catalog navigation sections with up-to-date counts."""
        self._refresh_generation += 1
        self._pending_species_nodes = []
        stats = self.catalog.db.get_stats()
        self.tree.setUpdatesEnabled(False)
        self.tree.clear()

        tok = get_active_theme()
        self.btn_new_album.setIcon(get_svg_icon("plus", color=tok.text_primary, size=13))
        self.btn_open_guide.setIcon(get_svg_icon("book", color=tok.text_primary, size=13))
        self.btn_import_current.setIcon(get_svg_icon("import_folder", color=tok.on_primary, size=14))
        self.fs_tree.viewport().update()
        bold_font = QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold)
        sec_color = QColor(tok.text_muted)
        muted_color = QColor(tok.text_disabled)
        icon_col = tok.text_secondary

        def _make_section(title: str, expanded: bool = True) -> QTreeWidgetItem:
            sec = QTreeWidgetItem(self.tree, [title])
            sec.setFont(0, bold_font)
            sec.setForeground(0, sec_color)
            sec.setFlags(Qt.ItemFlag.ItemIsEnabled)
            sec.setExpanded(expanded)
            return sec

        def _add_leaf(
            parent: QTreeWidgetItem,
            label: str,
            query: FilterQuery,
            view_title: str,
            *,
            extra_role: tuple[str, object] | None = None,
        ) -> QTreeWidgetItem:
            node = QTreeWidgetItem(parent, [label])
            node.setData(0, Qt.ItemDataRole.UserRole, (query, view_title))
            if extra_role:
                node.setData(0, Qt.ItemDataRole.UserRole + 1, extra_role)
            return node

        # 1. Quick Smart Views
        sec_overview = _make_section("智能视图", expanded=True)
        n_all = _add_leaf(
            sec_overview,
            f"全部照片  ·  {stats['active_photos']}",
            FilterQuery(),
            "全部照片",
        )
        n_all.setIcon(0, get_svg_icon("sparkles", color=icon_col, size=15))
        n_birds = _add_leaf(
            sec_overview,
            f"已归类鸟片  ·  {stats['with_birds']}",
            FilterQuery(has_bird=True),
            "已归类鸟片",
        )
        n_birds.setIcon(0, get_svg_icon("bird", color=icon_col, size=15))
        n_un = _add_leaf(
            sec_overview,
            f"待归类照片  ·  {stats['unassigned_photos']}",
            FilterQuery(unassigned_species_only=True),
            "待归类鸟种照片",
        )
        n_un.setIcon(0, get_svg_icon("tag", color=icon_col, size=15))

        repo_cfg = RepositoryConfig.from_json(
            self.catalog.db.get_setting(REPOSITORY_CONFIG_SETTING_KEY, "")
        )
        if repo_cfg.is_configured:
            outside_cnt = self.catalog.db.count_photos_outside_folder(
                repo_cfg.root_dir,
                classified_only=repo_cfg.skip_unclassified and repo_cfg.uses_taxonomy_tokens,
            )
            outside_q = FilterQuery(
                has_bird=True if (repo_cfg.skip_unclassified and repo_cfg.uses_taxonomy_tokens) else None,
                exclude_folder_prefix=repo_cfg.root_dir,
            )
            n_out = _add_leaf(
                sec_overview,
                f"待入仓照片  ·  {outside_cnt}",
                outside_q,
                f"待入仓照片（仓库：{repo_cfg.root_dir}）",
            )
            n_out.setIcon(0, get_svg_icon("archive", color=icon_col, size=15))
        # 暂时隐藏淘汰回收站入口

        # 2. Custom Virtual Albums
        albums = self.catalog.list_albums()
        sec_albums = _make_section(f"个人相册  ({len(albums)})", expanded=True)
        if not albums:
            placeholder = QTreeWidgetItem(sec_albums, ["暂无相册（点上方新建）"])
            placeholder.setForeground(0, muted_color)
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
        else:
            for alb in albums:
                alb_node = _add_leaf(
                    sec_albums,
                    f"{alb.name}  ·  {alb.photo_count}",
                    FilterQuery(album_id=alb.album_id),
                    f"相册：{alb.name}",
                    extra_role=("album", alb.album_id),
                )
                alb_node.setIcon(0, get_svg_icon("album", color=icon_col, size=15))

        # 3. Bird Species Tree (按图鉴鸟种：目 -> 科 -> 种)
        sp_tree = self.catalog.get_photographed_species_tree()
        sec_species = _make_section(f"按鸟种查看  ({len(sp_tree)} 目)", expanded=True)
        if not sp_tree:
            empty_sp = QTreeWidgetItem(sec_species, ["归类照片后自动生成分类树"])
            empty_sp.setForeground(0, muted_color)
            empty_sp.setFlags(Qt.ItemFlag.NoItemFlags)
        else:
            for ord_cn, ord_cnt, fam_list in sp_tree:
                ord_node = _add_leaf(
                    sec_species,
                    f"{ord_cn}  ({ord_cnt})",
                    FilterQuery(exact_order_cn=ord_cn),
                    f"鸟种分类：{ord_cn}",
                )
                ord_node.setExpanded(True)
                for fam_cn, fam_cnt, sp_list in fam_list:
                    fam_node = _add_leaf(
                        ord_node,
                        f"{fam_cn}  ({fam_cnt})",
                        FilterQuery(exact_family_cn=fam_cn),
                        f"鸟种分类：{ord_cn} > {fam_cn}",
                    )
                    fam_node.setExpanded(True)
                    atlas_ready = self._stickers.is_atlas_cached()
                    for sp_cn, sp_cnt in sp_list:
                        taxon = self.catalog.taxonomy.lookup_by_cn(sp_cn)
                        sci_name = taxon.scientific_name if taxon else ""
                        sp_aliases = self.catalog.taxonomy.aliases_for_cn(sp_cn)
                        sp_query = FilterQuery(exact_species_cn=sp_cn, exact_species_aliases=sp_aliases)
                        if atlas_ready:
                            sticker_icon = self._stickers.get_species_icon(sp_cn, sci_name)
                            if sticker_icon is not None:
                                sp_node = _add_leaf(
                                    fam_node,
                                    f"{sp_cn}  ·  {sp_cnt}",
                                    sp_query,
                                    f"鸟种：{sp_cn}",
                                )
                                sp_node.setIcon(0, sticker_icon)
                            else:
                                _add_leaf(
                                    fam_node,
                                    f"🐦 {sp_cn}  ·  {sp_cnt}",
                                    sp_query,
                                    f"鸟种：{sp_cn}",
                                )
                        else:
                            # Defer WebP atlas decode off the UI thread; populate icons on next tick
                            sp_node = _add_leaf(
                                fam_node,
                                f"{sp_cn}  ·  {sp_cnt}",
                                sp_query,
                                f"鸟种：{sp_cn}",
                            )
                            self._pending_species_nodes.append((sp_node, sp_cn, sci_name, sp_cnt))

        # 4. Date Timeline (按日期：年 -> 月 -> 日)
        date_tree, undated_cnt = self.catalog.get_date_hierarchy()
        sec_dates = _make_section("时间轴", expanded=True)
        for yr, yr_cnt, ym_list in date_tree:
            yr_node = _add_leaf(
                sec_dates,
                f"{yr} 年  ({yr_cnt})",
                FilterQuery(date_prefix=yr),
                f"日期：{yr} 年",
            )
            yr_node.setExpanded(True)
            for ym, ym_cnt, day_list in ym_list:
                ym_node = _add_leaf(
                    yr_node,
                    f"{ym}  ({ym_cnt})",
                    FilterQuery(date_prefix=ym),
                    f"日期：{ym}",
                )
                for ymd, d_cnt in day_list:
                    _add_leaf(
                        ym_node,
                        f"{ymd}  ·  {d_cnt}",
                        FilterQuery(date_prefix=ymd),
                        f"日期：{ymd}",
                    )
        if undated_cnt > 0:
            _add_leaf(
                sec_dates,
                f"未知日期  ·  {undated_cnt}",
                FilterQuery(undated_only=True),
                "日期：未知日期",
            )

        # 4b. Personal Birding Checklists
        checklists = self.catalog.db.list_checklists(limit=80)
        sec_cls = _make_section(f"观鸟报告  ({len(checklists)})", expanded=len(checklists) > 0)
        if not checklists:
            empty_cl = QTreeWidgetItem(sec_cls, ["未导入报告（点顶栏观鸟报告同步）"])
            empty_cl.setForeground(0, muted_color)
            empty_cl.setFlags(Qt.ItemFlag.NoItemFlags)
        else:
            for cl in checklists:
                loc_txt = f" · {cl.location_name}" if cl.location_name else (f" · {cl.admin_label}" if cl.admin_label else "")
                node_cl = _add_leaf(
                    sec_cls,
                    f"●  {cl.obs_date}{loc_txt}  ({cl.species_count}种)",
                    FilterQuery(date_prefix=cl.obs_date),
                    f"观鸟记录日：{cl.obs_date}{loc_txt}（记录 {cl.species_count} 种）",
                    extra_role=("checklist", cl.checklist_id),
                )
                node_cl.setToolTip(0, f"点击查看 {cl.obs_date} 当天拍摄的全部照片，右侧边栏自动关联该报告的 {cl.species_count} 种鸟类")

        # 5. Location / Birding Hotspots
        loc_tree, unlocated_cnt = self.catalog.get_location_hierarchy()
        sec_locs = _make_section("地理足迹（省 / 市 / 鸟点）", expanded=True)

        if not loc_tree and unlocated_cnt == 0:
            empty_loc = QTreeWidgetItem(sec_locs, ["设置观鸟点或含 GPS 照片后生成"])
            empty_loc.setForeground(0, muted_color)
            empty_loc.setFlags(Qt.ItemFlag.NoItemFlags)
        else:
            for prov_name, prov_cnt, city_list in loc_tree:
                prov_node = _add_leaf(
                    sec_locs,
                    f"{prov_name}  ({prov_cnt})",
                    FilterQuery(location_province=prov_name),
                    f"地区：{prov_name}",
                )
                prov_node.setExpanded(True)
                for city_name, city_cnt, spot_list in city_list:
                    city_node = _add_leaf(
                        prov_node,
                        f"{city_name}  ({city_cnt})",
                        FilterQuery(location_province=prov_name, location_city=city_name),
                        f"地区：{prov_name} · {city_name}",
                    )
                    city_node.setExpanded(True)
                    for loc_key, disp_label, spot_cnt, lid, is_fav in spot_list:
                        icon = "★" if is_fav else "·"
                        ebird_tag = f" [{lid}]" if lid else ""
                        _add_leaf(
                            city_node,
                            f"{icon}  {disp_label}{ebird_tag}  ·  {spot_cnt}",
                            FilterQuery(location_key=loc_key),
                            f"观鸟点：{prov_name}·{city_name} · {disp_label}",
                            extra_role=("location", (loc_key, lid, prov_name, city_name)),
                        )

            if unlocated_cnt > 0:
                _add_leaf(
                    sec_locs,
                    f"未设置地点  ·  {unlocated_cnt}",
                    FilterQuery(location_key="__unlocated__"),
                    "地点：未设置地点",
                    extra_role=("location", ("__unlocated__", None, "", "")),
                )

        self.tree.setUpdatesEnabled(True)

        if self._pending_species_nodes:
            self._start_sticker_prewarm(self._refresh_generation)

    def _start_sticker_prewarm(self, generation: int) -> None:
        self._prewarm_target_gen = generation
        if self._sticker_prewarm_worker is not None and self._sticker_prewarm_worker.isRunning():
            return
        worker = _StickerAtlasPrewarmWorker(self._stickers, parent=self)
        worker.atlas_ready.connect(self._on_sticker_prewarm_ready)
        self._sticker_prewarm_worker = worker
        worker.start()

    def _on_sticker_prewarm_ready(self) -> None:
        self._apply_deferred_species_stickers(getattr(self, "_prewarm_target_gen", self._refresh_generation))

    def _apply_deferred_species_stickers(self, generation: int) -> None:
        if generation != self._refresh_generation or not self._pending_species_nodes:
            return
        pending = self._pending_species_nodes
        self._pending_species_nodes = []
        self.tree.setUpdatesEnabled(False)
        for sp_node, sp_cn, sci_name, sp_cnt in pending:
            try:
                sticker_icon = self._stickers.get_species_icon(sp_cn, sci_name)
                if sticker_icon is not None:
                    sp_node.setIcon(0, sticker_icon)
                else:
                    sp_node.setText(0, f"🐦 {sp_cn}  ·  {sp_cnt}")
            except RuntimeError:
                break
        self.tree.setUpdatesEnabled(True)

    def stop_background_workers(self) -> None:
        worker = self._sticker_prewarm_worker
        if worker is not None and worker.isRunning():
            worker.cancel()
            worker.wait(800)
        self._sticker_prewarm_worker = None

    def _on_tree_item_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        payload = item.data(0, Qt.ItemDataRole.UserRole)
        if payload is not None:
            query, title = payload
            self.filter_selected.emit(query, title)

    def _on_disk_folder_clicked(self, path: str) -> None:
        if path and os.path.isdir(path):
            self._current_disk_path = path
            self.fs_tree.set_active_folder_path(path)
            self.edit_quick_path.setText(path)
            self.btn_import_current.setEnabled(True)
            folder_label = Path(path).name or path
            short_lbl = folder_label if len(folder_label) <= 9 else folder_label[:8] + "…"
            self.btn_import_current.setText(f"导入「{short_lbl}」到图库")
            self.btn_import_current.setToolTip(f"将目录「{path}」导入图库")
            self.disk_folder_selected.emit(path)

    def clear_deleted_disk_folder(self, deleted_path: str) -> None:
        """Clear active disk folder selection & import button if it points to or inside *deleted_path*."""
        if not self._current_disk_path or not deleted_path:
            return
        norm_del = os.path.normcase(os.path.normpath(deleted_path))
        prefix = norm_del if norm_del.endswith(os.sep) else norm_del + os.sep
        norm_cur = os.path.normcase(os.path.normpath(self._current_disk_path))
        if norm_cur == norm_del or norm_cur.startswith(prefix):
            self._current_disk_path = ""
            self.fs_tree.set_active_folder_path("")
            self.edit_quick_path.clear()
            self.btn_import_current.setEnabled(False)
            self.btn_import_current.setText("导入当前目录到图库")
            self.btn_import_current.setToolTip("请先在上方磁盘目录中选择一个文件夹")

    def _on_import_current_disk_folder(self) -> None:
        if self._current_disk_path:
            self.import_disk_folder_requested.emit(self._current_disk_path)

    def _create_album_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, "新建自定义相册", "请输入相册名称（如：2026精选、飞版合集、圆明园春迁）：")
        if ok and name.strip():
            self.catalog.db.create_album(name.strip())
            self.refresh()
            self.albums_changed.emit()

    def _on_tree_context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        extra = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if not extra:
            return

        if extra[0] == "checklist":
            menu = QMenu(self)
            act_cl_mgr = QAction("📋 打开个人观鸟记录同步与管理...", self)
            act_cl_mgr.triggered.connect(self.open_checklist_manager_requested.emit)
            menu.addAction(act_cl_mgr)
            menu.exec(self.tree.viewport().mapToGlobal(pos))
            return

        if extra[0] == "location":
            loc_key, lid, prov_n, city_n = extra[1]  # type: ignore[misc]
            menu = QMenu(self)
            if lid:
                act_web = QAction(f"🌐 在 eBird 查看该鸟点主页 ({lid})", self)
                act_web.triggered.connect(
                    lambda: QDesktopServices.openUrl(QUrl(f"https://ebird.org/hotspot/{lid}"))
                )
                menu.addAction(act_web)
            if loc_key != "__unlocated__":
                act_add_fav = QAction(f"⭐ 将「{loc_key}」加入常用观鸟点", self)
                p_val = "" if prov_n == "其他地区" else str(prov_n or "")
                c_val = "" if city_n == "未分地市" else str(city_n or "")
                act_add_fav.triggered.connect(
                    lambda: (
                        self.catalog.db.upsert_favorite_location(str(loc_key), province=p_val, city=c_val),
                        self.refresh(),
                        self.albums_changed.emit(),
                    )
                )
                menu.addAction(act_add_fav)
            act_mgr = QAction("⚙ 打开常用观鸟点 & 地图选点管理...", self)
            act_mgr.triggered.connect(self.open_location_manager_requested.emit)
            menu.addAction(act_mgr)
            menu.exec(self.tree.viewport().mapToGlobal(pos))
            return

        if extra[0] != "album":
            return

        album_id = int(extra[1])
        menu = QMenu(self)
        act_rename = QAction("✏ 重命名相册", self)
        act_delete = QAction("🗑 删除相册（不删照片）", self)

        def _do_rename() -> None:
            import sqlite3

            new_name, ok = QInputDialog.getText(self, "重命名相册", "新相册名称：")
            if ok and new_name.strip():
                try:
                    self.catalog.db.rename_album(album_id, new_name.strip())
                except sqlite3.IntegrityError:
                    QMessageBox.warning(
                        self,
                        "相册名称已存在",
                        f"已存在名为「{new_name.strip()}」的自定义相册，请换一个名称。",
                    )
                    return
                self.refresh()
                self.albums_changed.emit()

        def _do_delete() -> None:
            ans = QMessageBox.question(
                self,
                "确认删除相册",
                "删除自定义相册不会删除任何原照片文件，确定继续吗？",
            )
            if ans == QMessageBox.StandardButton.Yes:
                self.catalog.db.delete_album(album_id)
                self.refresh()
                self.albums_changed.emit()
                self.filter_selected.emit(FilterQuery(), "全部照片")

        act_rename.triggered.connect(_do_rename)
        act_delete.triggered.connect(_do_delete)
        menu.addAction(act_rename)
        menu.addAction(act_delete)
        menu.exec(self.tree.viewport().mapToGlobal(pos))
