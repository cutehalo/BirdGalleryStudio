"""Tests for unified table beautification, borderless pixel-aligned headers, column resizing, and type-aware sorting."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHeaderView, QTableWidget

from bird_gallery.checklists import PersonalChecklistService
from bird_gallery.db import GalleryDatabase
from bird_gallery.ebird import EBirdLocationService
from bird_gallery.gui.checklist_dialog import ChecklistManagerDialog
from bird_gallery.gui.table_utils import (
    CrispTableHeaderView,
    configure_modern_table,
    make_table_item,
)
from bird_gallery.gui.theme import build_stylesheet, get_active_theme
from bird_gallery.models import ChecklistItem


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_table_qss_removes_header_outer_border_and_aligns_columns() -> None:
    qss = build_stylesheet(get_active_theme())
    assert "QHeaderView {" in qss
    # QHeaderView must explicitly reset QAbstractItemView's outer border & padding to 0
    hdr_block = qss.split("QHeaderView {", 1)[1].split("}", 1)[0]
    assert "border: none;" in hdr_block
    assert "padding: 0px;" in hdr_block

    tbl_block = qss.split("QTableWidget, QTableView {", 1)[1].split("}", 1)[0]
    assert "padding: 0px;" in tbl_block
    assert "gridline-color:" in tbl_block


def test_configure_modern_table_date_number_text_sorting_and_interactive_resize() -> None:
    _ensure_qapp()
    tbl = QTableWidget(0, 4)
    tbl.setHorizontalHeaderLabels(["✓", "观测日期", "鸟种数", "观鸟点"])
    ctrl = configure_modern_table(
        tbl,
        column_types=("text", "date", "number", "text"),
        initial_widths=(None, 110, 80, 180),
        fixed_columns={0: 36},
        non_sortable_columns=(0,),
        stretch_last=True,
    )

    hdr = tbl.horizontalHeader()
    assert isinstance(hdr, CrispTableHeaderView)
    assert hdr.sectionResizeMode(0) == QHeaderView.ResizeMode.Fixed
    assert hdr.sectionResizeMode(1) == QHeaderView.ResizeMode.Interactive
    assert hdr.sectionResizeMode(2) == QHeaderView.ResizeMode.Interactive
    assert hdr.sectionResizeMode(3) == QHeaderView.ResizeMode.Interactive
    assert hdr.stretchLastSection() is True

    rows = [
        ("2025-4-9", "9 种", "⭐ 圆明园"),
        ("2026-11-02", "102 种", "📍 奥森公园"),
        ("2025-12-01", "25 种", "⭐ 北京植物园"),
        ("-", "-", "📍 深圳湾"),
    ]
    tbl.setRowCount(len(rows))
    for r, (dt, cnt, spot) in enumerate(rows):
        tbl.setItem(r, 0, make_table_item("☐", sort_type="text"))
        tbl.setItem(r, 1, make_table_item(dt, sort_type="date"))
        tbl.setItem(r, 2, make_table_item(cnt, sort_type="number"))
        tbl.setItem(r, 3, make_table_item(spot, sort_type="text"))

    # 1. Clicking non-sortable checkbox col 0 does nothing
    ctrl.on_section_clicked(0)
    assert ctrl.active_column == -1

    # 2. Clicking Date col 1 defaults to Descending (newest first, '-' last)
    ctrl.on_section_clicked(1)
    assert [tbl.item(r, 1).text() for r in range(4)] == ["2026-11-02", "2025-12-01", "2025-4-9", "-"]
    # Second click toggles to Ascending
    ctrl.on_section_clicked(1)
    assert [tbl.item(r, 1).text() for r in range(4)] == ["-", "2025-4-9", "2025-12-01", "2026-11-02"]

    # 3. Clicking Number col 2 defaults to Descending (102 > 25 > 9 > '-', NOT string '9' > '25' > '102'!)
    ctrl.on_section_clicked(2)
    assert [tbl.item(r, 2).text() for r in range(4)] == ["102 种", "25 种", "9 种", "-"]
    ctrl.on_section_clicked(2)
    assert [tbl.item(r, 2).text() for r in range(4)] == ["-", "9 种", "25 种", "102 种"]

    # 4. Clicking Text col 3 strips decorative emoji & sorts Chinese Pinyin A->Z (奥森 aosen < 北京 beijing < 深圳 shenzhen < 圆明园 yuanmingyuan)
    ctrl.on_section_clicked(3)
    assert [tbl.item(r, 3).text() for r in range(4)] == [
        "📍 奥森公园",
        "⭐ 北京植物园",
        "📍 深圳湾",
        "⭐ 圆明园",
    ]
    ctrl.on_section_clicked(3)
    assert [tbl.item(r, 3).text() for r in range(4)] == [
        "⭐ 圆明园",
        "📍 深圳湾",
        "⭐ 北京植物园",
        "📍 奥森公园",
    ]

    # 5. User can interactively adjust column width
    tbl.setColumnWidth(1, 165)
    assert tbl.columnWidth(1) == 165


def test_checklist_dialog_sorting_keeps_selection_and_deletion_mapped_correctly(tmp_path: Path) -> None:
    app = _ensure_qapp()
    db = GalleryDatabase(tmp_path / "cl_sort.db")
    svc = PersonalChecklistService(db)

    # Save 3 checklists with different dates and species counts
    id_a = db.upsert_checklist(
        "2025-03-10",
        [ChecklistItem(common_name_cn="普通翠鸟", scientific_name="Alcedo atthis", count_str="2")],
        location_name="奥森公园",
        source="manual",
    ).checklist_id
    id_b = db.upsert_checklist(
        "2026-05-20",
        [
            ChecklistItem(common_name_cn="黑脸琵鹭", scientific_name="Platalea minor", count_str="12"),
            ChecklistItem(common_name_cn="白鹭", scientific_name="Egretta garzetta", count_str="3"),
            ChecklistItem(common_name_cn="苍鹭", scientific_name="Ardea cinerea", count_str="1"),
        ],
        location_name="圆明园",
        source="manual",
    ).checklist_id
    id_c = db.upsert_checklist(
        "2025-11-01",
        [
            ChecklistItem(common_name_cn="黑脸琵鹭", scientific_name="Platalea minor", count_str="5"),
            ChecklistItem(common_name_cn="红嘴鸥", scientific_name="Chroicocephalus ridibundus", count_str="20"),
        ],
        location_name="深圳湾",
        source="manual",
    ).checklist_id

    dlg = ChecklistManagerDialog(None, svc)
    try:
        # Sort by species count ascending: 1 (id_a) -> 2 (id_c) -> 3 (id_b)
        dlg._cl_sort.sort_by(3, Qt.SortOrder.AscendingOrder)
        app.processEvents()
        assert [dlg.cl_table.item(r, 3).text() for r in range(3)] == ["1 种", "2 种", "3 种"]

        # Selecting visual row 0 after sorting MUST map to id_a (1 species), NOT the original index 0 (id_b)!
        dlg.cl_table.clearSelection()
        dlg.cl_table.selectRow(0)
        app.processEvents()
        chosen = dlg.selected_checklists()
        assert len(chosen) == 1
        assert chosen[0].checklist_id == id_a
        assert dlg.items_table.rowCount() == 1

        # Selecting visual row 2 MUST map to id_b (3 species), and sorting items_table by count works numerically
        dlg.cl_table.clearSelection()
        dlg.cl_table.selectRow(2)
        app.processEvents()
        assert dlg.selected_checklists()[0].checklist_id == id_b
        dlg._items_sort.sort_by(2, Qt.SortOrder.DescendingOrder)
        assert [dlg.items_table.item(r, 2).text() for r in range(3)] == ["12", "3", "1"]

        # Deleting visual row 2 deletes ONLY id_b!
        assert dlg._delete_selected_checklists(confirm=False) == 1
        remaining_ids = {c.checklist_id for c in db.list_checklists()}
        assert remaining_ids == {id_a, id_c}
    finally:
        dlg.close()
        app.processEvents()
