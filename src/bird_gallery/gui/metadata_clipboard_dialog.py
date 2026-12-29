"""Compact, theme-matched Lightroom-style Copy Metadata picker dialog (Ctrl+Shift+C)."""

from __future__ import annotations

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

from bird_gallery.gui.theme import get_active_theme
from bird_gallery.metadata_clipboard import (
    ALL_METADATA_FIELDS,
    FIELD_LABELS,
    METADATA_FIELD_ALBUMS,
    METADATA_FIELD_TAGS,
    PhotoMetadataPayload,
)
from bird_gallery.taxonomy import TaxonomyMapper


class CopyMetadataDialog(QDialog):
    """Let the user pick exactly which metadata fields to copy from a template photo."""

    def __init__(
        self,
        parent: QWidget | None,
        payload: PhotoMetadataPayload,
        *,
        taxonomy: TaxonomyMapper | None = None,
        preferred_fields: set[str] | None = None,
        default_replace_tags: bool = False,
        default_replace_albums: bool = False,
    ) -> None:
        super().__init__(parent)
        self._payload = payload
        self._taxonomy = taxonomy
        self._checkboxes: dict[str, QCheckBox] = {}
        self._chk_replace_tags: QCheckBox | None = None
        self._chk_replace_albums: QCheckBox | None = None

        self.setWindowTitle("复制照片元数据")
        self.setModal(True)
        self.setMinimumWidth(460)
        self.setMaximumWidth(560)

        tok = get_active_theme()
        self.setStyleSheet(
            f"""
            QDialog {{
                background: {tok.chrome_bg};
                color: {tok.text_primary};
            }}
            QFrame#MetaRowCard {{
                background: {tok.card_bg};
                border: 1px solid {tok.border_card};
                border-radius: 10px;
            }}
            QFrame#MetaRowCard[empty="true"] {{
                background: {tok.stage_bg};
                border: 1px dashed {tok.border_subtle};
            }}
            QLabel#MetaTitle {{
                font-size: 15px;
                font-weight: 700;
                color: {tok.text_primary};
            }}
            QLabel#MetaSubtitle {{
                font-size: 12px;
                color: {tok.text_secondary};
            }}
            QLabel#MetaValue {{
                font-size: 12px;
                color: {tok.text_secondary};
                padding-left: 24px;
            }}
            QLabel#MetaValue[empty="true"] {{
                color: {tok.text_disabled};
            }}
            QCheckBox#FieldCheck {{
                font-size: 13px;
                font-weight: 600;
                color: {tok.text_primary};
                spacing: 8px;
            }}
            QCheckBox#ModeCheck {{
                font-size: 11px;
                color: {tok.text_muted};
                spacing: 5px;
            }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        # Header
        lbl_title = QLabel("复制照片元数据")
        lbl_title.setObjectName("MetaTitle")
        root.addWidget(lbl_title)

        lbl_sub = QLabel(
            f"样片：{payload.source_file_name}  ·  勾选要复制的项目，之后选中任意目标照片按 Ctrl+Shift+V 即可一键粘贴"
        )
        lbl_sub.setObjectName("MetaSubtitle")
        lbl_sub.setWordWrap(True)
        root.addWidget(lbl_sub)

        # Quick select helpers
        quick_row = QHBoxLayout()
        quick_row.setContentsMargins(0, 2, 0, 2)
        quick_row.setSpacing(8)

        btn_non_empty = QPushButton("全选有值项")
        btn_non_empty.setObjectName("CompactActionBtn")
        btn_non_empty.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_non_empty.clicked.connect(self._select_non_empty)

        btn_clear_all = QPushButton("取消全选")
        btn_clear_all.setObjectName("CompactActionBtn")
        btn_clear_all.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear_all.clicked.connect(self._select_none)

        quick_row.addWidget(btn_non_empty)
        quick_row.addWidget(btn_clear_all)
        quick_row.addStretch(1)
        root.addLayout(quick_row)

        # 5 Field Rows
        for key in ALL_METADATA_FIELDS:
            has_val = payload.has_field_value(key)
            card = QFrame()
            card.setObjectName("MetaRowCard")
            card.setProperty("empty", "false" if has_val else "true")
            card_lay = QVBoxLayout(card)
            card_lay.setContentsMargins(12, 9, 12, 9)
            card_lay.setSpacing(3)

            top_line = QHBoxLayout()
            top_line.setContentsMargins(0, 0, 0, 0)
            top_line.setSpacing(8)

            cb = QCheckBox(FIELD_LABELS[key])
            cb.setObjectName("FieldCheck")
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            # Pre-check non-empty fields respecting last preference; never auto-check empty fields
            if has_val:
                cb.setChecked(True if preferred_fields is None else (key in preferred_fields))
            else:
                cb.setChecked(False)
            cb.toggled.connect(self._sync_ok_state)
            self._checkboxes[key] = cb
            top_line.addWidget(cb)
            top_line.addStretch(1)

            if key == METADATA_FIELD_TAGS:
                chk_rep = QCheckBox("覆盖原标签（默认合并追加）")
                chk_rep.setObjectName("ModeCheck")
                chk_rep.setCursor(Qt.CursorShape.PointingHandCursor)
                chk_rep.setChecked(bool(default_replace_tags))
                chk_rep.setEnabled(cb.isChecked())
                cb.toggled.connect(chk_rep.setEnabled)
                self._chk_replace_tags = chk_rep
                top_line.addWidget(chk_rep)
            elif key == METADATA_FIELD_ALBUMS:
                chk_rep = QCheckBox("覆盖原相册（默认追加加入）")
                chk_rep.setObjectName("ModeCheck")
                chk_rep.setCursor(Qt.CursorShape.PointingHandCursor)
                chk_rep.setChecked(bool(default_replace_albums))
                chk_rep.setEnabled(cb.isChecked())
                cb.toggled.connect(chk_rep.setEnabled)
                self._chk_replace_albums = chk_rep
                top_line.addWidget(chk_rep)

            card_lay.addLayout(top_line)

            val_lbl = QLabel(payload.field_preview(key, taxonomy=taxonomy))
            val_lbl.setObjectName("MetaValue")
            val_lbl.setProperty("empty", "false" if has_val else "true")
            val_lbl.setWordWrap(True)
            card_lay.addWidget(val_lbl)
            root.addWidget(card)

        # Fallback: if preferred_fields left everything unchecked while some fields have values, check all non-empty
        if not any(cb.isChecked() for cb in self._checkboxes.values()):
            self._select_non_empty()

        # Bottom action buttons
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 6, 0, 0)
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("SecondaryActionBtn")
        btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)

        self.btn_copy = QPushButton("复制选中项")
        self.btn_copy.setObjectName("PrimaryActionBtn")
        self.btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy.setDefault(True)
        self.btn_copy.clicked.connect(self.accept)

        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(self.btn_copy)
        root.addLayout(btn_row)

        self._sync_ok_state()

    def _select_non_empty(self) -> None:
        for key, cb in self._checkboxes.items():
            cb.setChecked(self._payload.has_field_value(key))
        self._sync_ok_state()

    def _select_none(self) -> None:
        for cb in self._checkboxes.values():
            cb.setChecked(False)
        self._sync_ok_state()

    def _sync_ok_state(self) -> None:
        selected_cnt = sum(1 for cb in self._checkboxes.values() if cb.isChecked())
        self.btn_copy.setEnabled(selected_cnt > 0)
        self.btn_copy.setText(f"复制选中项 ({selected_cnt})" if selected_cnt > 0 else "请至少勾选 1 项")

    def build_selected_payload(self) -> PhotoMetadataPayload:
        """Apply dialog checkbox selections to the payload and return it."""
        self._payload.selected_fields = {
            key for key, cb in self._checkboxes.items() if cb.isChecked()
        }
        self._payload.replace_tags = bool(
            self._chk_replace_tags is not None and self._chk_replace_tags.isChecked()
        )
        self._payload.replace_albums = bool(
            self._chk_replace_albums is not None and self._chk_replace_albums.isChecked()
        )
        return self._payload
