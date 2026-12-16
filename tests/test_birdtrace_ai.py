"""Tests for optional BirdTrace-FastViT-MA36 offline AI bird ID, custom crop box, and strict Loupe-only visibility."""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery.birdtrace_ai import (
    BIRDTRACE_CLASSES_FILENAME,
    BIRDTRACE_MIN_ONNX_BYTES,
    BIRDTRACE_MODEL_FILENAME,
    BirdTraceClassifier,
    BirdTracePrediction,
    get_birdtrace_status,
    get_province_species_count,
    import_birdtrace_from_folder,
    load_china_province_birds,
    prepare_birdtrace_tensor,
    resolve_birdtrace_model_dir,
    uninstall_birdtrace_model,
)
from bird_gallery.china_regions import list_provinces
from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.theme import build_stylesheet, set_active_theme, set_active_ui_style
from bird_gallery.gui.ui_style_profile import UIStyleProfile
from bird_gallery.models import PhotoRecord
from bird_gallery.taxonomy import TaxonomyMapper


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_quadrant_image(path: Path) -> Path:
    """Create a 400x400 image with Red top-left, Green top-right, Blue bottom-left, White bottom-right."""
    img = Image.new("RGB", (400, 400))
    px = img.load()
    for y in range(400):
        for x in range(400):
            if x < 200 and y < 200:
                px[x, y] = (240, 20, 20)
            elif x >= 200 and y < 200:
                px[x, y] = (20, 230, 20)
            elif x < 200 and y >= 200:
                px[x, y] = (20, 40, 240)
            else:
                px[x, y] = (245, 245, 245)
    img.save(path, format="PNG")
    return path


def _install_dummy_model_pack(source_dir: Path, data_dir: Path) -> None:
    source_dir.mkdir(parents=True, exist_ok=True)
    # Create a dummy model.onnx > BIRDTRACE_MIN_ONNX_BYTES + valid classes.json
    (source_dir / BIRDTRACE_MODEL_FILENAME).write_bytes(b"\x00" * (BIRDTRACE_MIN_ONNX_BYTES + 16))
    classes = [
        {"index": 0, "species_id": "0", "species_name": "Blue-tailed_Bee-eater"},
        {"index": 1, "species_id": "1", "species_name": "Common_Kingfisher"},
        {"index": 2, "species_id": "2", "species_name": "Zone-tailed_Hawk"},
        {"index": 3, "species_id": "3", "species_name": "Abbotts_Booby"},
    ]
    (source_dir / BIRDTRACE_CLASSES_FILENAME).write_text(
        json.dumps(classes, ensure_ascii=False),
        encoding="utf-8",
    )
    import_birdtrace_from_folder(source_dir, data_dir=data_dir)


def test_prepare_birdtrace_tensor_range_and_custom_crop(tmp_path: Path) -> None:
    img_path = _make_quadrant_image(tmp_path / "quad.png")
    with Image.open(img_path) as im:
        # Whole image tensor must stay strictly in [0.0, 1.0] (NO external ImageNet mean/std!)
        full_t = prepare_birdtrace_tensor(im)
        assert full_t.shape == (1, 3, 384, 384)
        assert full_t.dtype == np.float32
        assert float(full_t.min()) >= 0.0
        assert float(full_t.max()) <= 1.0

        # Custom crop on bottom-left BLUE quadrant (x: 0.05..0.45, y: 0.55..0.95)
        crop_t = prepare_birdtrace_tensor(im, crop_box_norm=(0.05, 0.55, 0.45, 0.95))
        assert crop_t.shape == (1, 3, 384, 384)
        mean_r = float(crop_t[0, 0].mean())
        mean_g = float(crop_t[0, 1].mean())
        mean_b = float(crop_t[0, 2].mean())
        assert mean_b > 0.85 and mean_r < 0.15 and mean_g < 0.25


def test_birdtrace_classifier_taxonomy_alignment_and_china_priority(tmp_path: Path) -> None:
    model_dir = resolve_birdtrace_model_dir(tmp_path)
    _install_dummy_model_pack(tmp_path / "src_pack", tmp_path)

    clf = BirdTraceClassifier(model_dir, taxonomy=TaxonomyMapper())
    raw_classes = json.loads((model_dir / BIRDTRACE_CLASSES_FILENAME).read_text(encoding="utf-8"))
    clf._build_taxonomy_alignment(raw_classes)

    class _FakeSession:
        def __init__(self, logits: np.ndarray) -> None:
            self._logits = logits

        def run(self, _outputs, _feeds):
            return [self._logits]

    # Tie between Zone-tailed Hawk (foreign, idx 2) and Blue-tailed Bee-eater (China, idx 0)
    clf._session = _FakeSession(np.array([[4.0, 2.0, 4.2, 0.5]], dtype=np.float32))
    clf._input_name = "image"

    sample = Image.new("RGB", (200, 200), (60, 120, 80))
    res_cn = clf.predict_pil(sample, top_k=3, region="china")
    assert res_cn.predictions[0].common_name_cn == "栗喉蜂虎"
    assert res_cn.predictions[0].in_china is True
    assert res_cn.predictions[0].in_selected_region is True
    assert res_cn.predictions[0].region_badge == "中国"
    assert res_cn.predictions[0].scientific_name != ""

    res_global = clf.predict_pil(sample, top_k=3, region="world")
    assert res_global.predictions[0].raw_species_name == "Zone-tailed Hawk"
    assert res_global.predictions[0].region_badge == ""


def test_province_bird_db_and_regional_ranking(tmp_path: Path) -> None:
    prov_db = load_china_province_birds()
    all_provs = list_provinces()
    assert len(prov_db) == len(all_provs)
    for prov in ("北京", "福建", "云南", "广东", "四川", "香港", "澳门", "台湾"):
        assert prov in prov_db
        assert get_province_species_count(prov) >= 150

    # Blue-tailed Bee-eater (栗喉蜂虎) is in 福建 but NOT in 黑龙江; Common Kingfisher (普通翠鸟) is in both
    assert "栗喉蜂虎" in prov_db["福建"]
    assert "普通翠鸟" in prov_db["福建"]
    assert "普通翠鸟" in prov_db["北京"]

    model_dir = resolve_birdtrace_model_dir(tmp_path)
    _install_dummy_model_pack(tmp_path / "src_pack", tmp_path)
    clf = BirdTraceClassifier(model_dir, taxonomy=TaxonomyMapper())
    raw_classes = json.loads((model_dir / BIRDTRACE_CLASSES_FILENAME).read_text(encoding="utf-8"))
    clf._build_taxonomy_alignment(raw_classes)

    class _FakeSession:
        def __init__(self, logits: np.ndarray) -> None:
            self._logits = logits

        def run(self, _outputs, _feeds):
            return [self._logits]

    # Slightly favor Blue-tailed Bee-eater (idx 0) over Common Kingfisher (idx 1) in raw logits
    clf._session = _FakeSession(np.array([[4.2, 3.8, 4.1, 0.5]], dtype=np.float32))
    clf._input_name = "image"
    sample = Image.new("RGB", (200, 200), (60, 120, 80))

    # In 福建: both 栗喉蜂虎 and 普通翠鸟 are 本省分布 -> 栗喉蜂虎 stays #1 with 本省分布
    res_fj = clf.predict_pil(sample, top_k=4, region="福建")
    assert res_fj.region_label == "福建"
    assert res_fj.predictions[0].common_name_cn == "栗喉蜂虎"
    assert res_fj.predictions[0].in_selected_region is True
    assert res_fj.predictions[0].region_badge == "本省分布"

    # In 黑龙江 (where 栗喉蜂虎 does not occur, 普通翠鸟 does): 普通翠鸟 jumps to #1 as 本省分布, 栗喉蜂虎 marked 国内其他
    res_hlj = clf.predict_pil(sample, top_k=4, region="黑龙江")
    assert res_hlj.region_label == "黑龙江"
    assert res_hlj.predictions[0].common_name_cn == "普通翠鸟"
    assert res_hlj.predictions[0].in_selected_region is True
    assert res_hlj.predictions[0].region_badge == "本省分布"
    bee_eater = next(p for p in res_hlj.predictions if p.common_name_cn == "栗喉蜂虎")
    assert bee_eater.in_china is True
    assert bee_eater.in_selected_region is False
    assert bee_eater.region_badge == "国内其他"
    hawk = next(p for p in res_hlj.predictions if p.raw_species_name == "Zone-tailed Hawk")
    assert hawk.in_china is False
    assert hawk.region_badge == "域外"


def test_ai_card_strictly_hidden_until_installed_and_loupe_mode_only(tmp_path: Path) -> None:
    _ensure_qapp()
    db_path = tmp_path / "bird_gallery.db"
    thumbs = tmp_path / ".bird_gallery_cache" / "thumbs"
    img_path = _make_quadrant_image(tmp_path / "DSC1001.PNG")

    db = GalleryDatabase(db_path)
    db.upsert_photo(
        PhotoRecord(
            file_path=str(img_path),
            file_name=img_path.name,
            file_ext=".png",
            is_raw=False,
            file_size=img_path.stat().st_size,
            file_mtime=img_path.stat().st_mtime,
        )
    )

    # 1. Model NOT installed -> hidden in Grid, Loupe, AND Field Guide
    assert not get_birdtrace_status(tmp_path).installed
    win = MainWindow(db_path=db_path, thumbnail_dir=thumbs)
    try:
        win.show()
        assert not win.inspector.card_ai_id.isVisible()

        win._switch_center_mode(1)  # Enter Loupe (查看界面)
        assert not win.inspector.card_ai_id.isVisible()

        win._switch_center_mode(2)  # Field Guide
        assert not win.inspector.card_ai_id.isVisible()

        # 2. Install model pack -> still hidden in Grid & Field Guide, visible ONLY in Loupe!
        _install_dummy_model_pack(tmp_path / "src_pack", tmp_path)
        assert get_birdtrace_status(tmp_path).installed
        win._on_ai_model_changed()

        win._switch_center_mode(0)  # Grid
        assert not win.inspector.card_ai_id.isVisible()

        win._switch_center_mode(2)  # Field Guide
        assert not win.inspector.card_ai_id.isVisible()

        win._switch_center_mode(1)  # Loupe (查看界面)
        assert win.inspector.card_ai_id.isVisible()

        # 3. Custom crop box toggle & region propagation
        win.inspector.btn_ai_crop.setChecked(True)
        assert win.loupe_widget.canvas.is_crop_mode() is True

        win.loupe_widget.canvas.set_crop_box_norm((0.1, 0.2, 0.5, 0.6))
        assert win.inspector.btn_ai_identify.text() == "识别框选区域"
        assert win.inspector.btn_ai_clear_crop.isVisible()

        win.inspector._on_ai_clear_crop_clicked()
        assert win.loupe_widget.current_ai_crop_region() is None
        assert win.inspector.btn_ai_identify.text() == "识别整图"

        # 4. Leaving Loupe hides AI card and turns off crop mode
        win._switch_center_mode(0)
        assert not win.inspector.card_ai_id.isVisible()
        assert win.loupe_widget.canvas.is_crop_mode() is False

        # 5. Uninstalling model hides AI card even inside Loupe
        win._switch_center_mode(1)
        assert win.inspector.card_ai_id.isVisible()
        assert uninstall_birdtrace_model(tmp_path) is True
        win._on_ai_model_changed()
        assert not win.inspector.card_ai_id.isVisible()
    finally:
        win.close()


def test_inspector_region_selector_and_no_horizontal_overflow(tmp_path: Path) -> None:
    app = _ensure_qapp()
    # Apply Softo airy profile (widest padding) to stress-test narrow right sidebar fit
    prof = UIStyleProfile.from_dict({"preset_id": "softo", "control_density": "airy"})
    set_active_theme("dark")
    set_active_ui_style(prof)
    app.setStyleSheet(build_stylesheet())

    db_path = tmp_path / "bird_gallery.db"
    thumbs = tmp_path / ".bird_gallery_cache" / "thumbs"
    _install_dummy_model_pack(tmp_path / "src_pack", tmp_path)

    win = MainWindow(db_path=db_path, thumbnail_dir=thumbs)
    try:
        win._switch_center_mode(1)  # Loupe
        insp = win.inspector
        assert not hasattr(insp, "chk_ai_prefer_china")
        assert insp.combo_ai_region.count() == 2 + len(list_provinces())

        fj_idx = insp.combo_ai_region.findData("福建")
        assert fj_idx >= 0
        insp.combo_ai_region.setCurrentIndex(fj_idx)
        assert insp.current_ai_region() == "福建"
        assert win.catalog.db.get_setting("ai_birdtrace_region") == "福建"

        preds = [
            BirdTracePrediction(
                rank=1,
                class_index=0,
                raw_species_name="Common_Kingfisher",
                common_name_cn="普通翠鸟",
                scientific_name="Alcedo atthis",
                common_name_en="Common Kingfisher",
                order_cn="佛法僧目",
                family_cn="翠鸟科",
                in_china=True,
                confidence=0.88,
                in_selected_region=True,
                region_badge="本省分布",
            ),
            BirdTracePrediction(
                rank=2,
                class_index=1,
                raw_species_name="Blue_eared_Kingfisher",
                common_name_cn="蓝耳翠鸟",
                scientific_name="Alcedo meninting",
                common_name_en="Blue-eared Kingfisher",
                order_cn="佛法僧目",
                family_cn="翠鸟科",
                in_china=True,
                confidence=0.07,
                in_selected_region=False,
                region_badge="国内其他",
            ),
            BirdTracePrediction(
                rank=3,
                class_index=2,
                raw_species_name="Belted_Kingfisher",
                common_name_cn="带鱼狗",
                scientific_name="Megaceryle alcyon",
                common_name_en="Belted Kingfisher",
                order_cn="佛法僧目",
                family_cn="翠鸟科",
                in_china=False,
                confidence=0.02,
                in_selected_region=False,
                region_badge="域外",
            ),
        ]
        win.resize(1280, 800)
        win.show()
        for _ in range(5):
            app.processEvents()

        # Simulate clicking Identify while MainWindow is already laid out and visible
        insp._render_ai_predictions(preds)
        for _ in range(5):
            app.processEvents()

        container = insp.widget()
        assert container is not None
        vp_w = insp.viewport().width()
        assert vp_w >= 260
        assert container.minimumSizeHint().width() <= vp_w
        assert container.width() <= vp_w
        assert insp.card_ai_id.width() <= vp_w

        # Zero-percent candidates (0.0 and 0.0004 which rounds to 0.0%) MUST be hidden from UI
        preds_with_zeros = [
            preds[0],  # 88.0% -> visible
            BirdTracePrediction(
                rank=2,
                class_index=10,
                raw_species_name="Tiny_Prob_Bird",
                common_name_cn="极低概率鸟",
                scientific_name="Alcedo minor",
                common_name_en="Tiny Prob Bird",
                order_cn="佛法僧目",
                family_cn="翠鸟科",
                in_china=True,
                confidence=0.001,  # 0.1% -> visible
            ),
            BirdTracePrediction(
                rank=3,
                class_index=11,
                raw_species_name="Round_Zero_Bird",
                common_name_cn="舍入零概率鸟",
                scientific_name="Alcedo zero",
                common_name_en="Round Zero Bird",
                order_cn="佛法僧目",
                family_cn="翠鸟科",
                in_china=True,
                confidence=0.0004,  # 0.04% -> displays as 0.0% -> MUST be hidden
            ),
            BirdTracePrediction(
                rank=4,
                class_index=12,
                raw_species_name="Exact_Zero_Bird",
                common_name_cn="完全零概率鸟",
                scientific_name="Alcedo nil",
                common_name_en="Exact Zero Bird",
                order_cn="佛法僧目",
                family_cn="翠鸟科",
                in_china=False,
                confidence=0.0,  # 0.0% -> MUST be hidden
            ),
        ]
        insp._render_ai_predictions(preds_with_zeros)
        app.processEvents()
        assert insp.ai_results_layout.count() == 2
        assert insp.ai_results_box.isVisible()

        # If ALL candidates round to 0.0%, results box stays hidden
        insp._render_ai_predictions(preds_with_zeros[2:])
        app.processEvents()
        assert insp.ai_results_layout.count() == 0
        assert not insp.ai_results_box.isVisible()
    finally:
        win.close()


def test_ai_prediction_cards_checklist_highlight_gradient_border_and_stickers(tmp_path: Path) -> None:
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QLabel

    from bird_gallery.gui.inspector_panel import compute_ai_prediction_card_colors
    from bird_gallery.gui.theme import QINGCI_THEME, SONGYAN_THEME, XUANMO_THEME, XUANZHI_THEME
    from bird_gallery.models import BirdingChecklist, ChecklistItem

    app = _ensure_qapp()

    # 1. Verify monotonic probability border color depth across all 4 themes (Light & Dark)
    for tok in (QINGCI_THEME, XUANZHI_THEME):
        cols = [
            QColor(compute_ai_prediction_card_colors(p, is_checklist_match=False, tok=tok)[0])
            for p in (0.05, 0.30, 0.65, 0.95)
        ]
        # Higher probability -> strictly darker/deeper stroke on light backgrounds
        assert cols[0].lightnessF() > cols[1].lightnessF() > cols[2].lightnessF() > cols[3].lightnessF()
        hl_hex = compute_ai_prediction_card_colors(0.10, is_checklist_match=True, tok=tok)[0]
        assert hl_hex == "#E07000"
        assert hl_hex != cols[3].name().upper()

    for tok in (SONGYAN_THEME, XUANMO_THEME):
        base = QColor(tok.card_bg)
        dists = []
        for p in (0.05, 0.30, 0.65, 0.95):
            c = QColor(compute_ai_prediction_card_colors(p, is_checklist_match=False, tok=tok)[0])
            d = ((c.red() - base.red()) ** 2 + (c.green() - base.green()) ** 2 + (c.blue() - base.blue()) ** 2) ** 0.5
            dists.append(d)
        assert dists[0] < dists[1] < dists[2] < dists[3]
        hl_hex = compute_ai_prediction_card_colors(0.10, is_checklist_match=True, tok=tok)[0]
        assert hl_hex == "#FFA726"

    # 2. End-to-end Inspector UI test with light theme (青瓷)
    set_active_theme(skin="studio", mode="light")
    app.setStyleSheet(build_stylesheet())

    db_path = tmp_path / "bird_gallery.db"
    thumbs = tmp_path / ".bird_gallery_cache" / "thumbs"
    _install_dummy_model_pack(tmp_path / "src_pack", tmp_path)
    img_hit = _make_quadrant_image(tmp_path / "DSC_HIT.PNG")
    img_other = _make_quadrant_image(tmp_path / "DSC_OTHER.PNG")

    db = GalleryDatabase(db_path)
    for img_p, dt in ((img_hit, "2026-12-15"), (img_other, "2026-12-10")):
        db.upsert_photo(
            PhotoRecord(
                file_path=str(img_p),
                file_name=img_p.name,
                file_ext=".png",
                is_raw=False,
                file_size=img_p.stat().st_size,
                file_mtime=img_p.stat().st_mtime,
                taken_date=dt,
                location_name="福州森林公园",
            )
        )

    # Seed a BirdReport checklist for 2026-12-15 using Zheng 4th name '黄斑苇鳽'
    db.upsert_checklist(
        "2026-12-15",
        [
            ChecklistItem(common_name_cn="黄斑苇鳽", scientific_name="Ixobrychus sinensis", count_num=2, count_str="2"),
        ],
        location_name="福州森林公园",
        province="福建",
        city="福州",
        source="birdreport",
    )

    win = MainWindow(db_path=db_path, thumbnail_dir=thumbs)
    try:
        set_active_theme(skin="studio", mode="light")
        win.inspector.apply_theme()
        win._switch_center_mode(1)  # Loupe
        insp = win.inspector
        photo_hit = win.db.get_photo_by_path(str(img_hit))
        assert photo_hit is not None
        insp.set_selected_photos([photo_hit])
        app.processEvents()

        preds = [
            BirdTracePrediction(
                rank=1,
                class_index=0,
                raw_species_name="Yellow_Bittern",
                common_name_cn="黄苇鳽",  # AviList name matching Zheng 4th '黄斑苇鳽' in today's checklist!
                scientific_name="Botaurus sinensis",
                common_name_en="Yellow Bittern",
                order_cn="鹈形目",
                family_cn="鹭科",
                in_china=True,
                confidence=0.85,
                in_selected_region=True,
                region_badge="本省分布",
            ),
            BirdTracePrediction(
                rank=2,
                class_index=1,
                raw_species_name="White-throated_Kingfisher",
                common_name_cn="白胸翡翠",
                scientific_name="Halcyon smyrnensis",
                common_name_en="White-throated Kingfisher",
                order_cn="佛法僧目",
                family_cn="翠鸟科",
                in_china=True,
                confidence=0.60,
                in_selected_region=True,
                region_badge="本省分布",
            ),
            BirdTracePrediction(
                rank=3,
                class_index=2,
                raw_species_name="Black-capped_Kingfisher",
                common_name_cn="蓝翡翠",
                scientific_name="Halcyon pileata",
                common_name_en="Black-capped Kingfisher",
                order_cn="佛法僧目",
                family_cn="翠鸟科",
                in_china=True,
                confidence=0.15,
                in_selected_region=True,
                region_badge="本省分布",
            ),
            BirdTracePrediction(
                rank=4,
                class_index=3,
                raw_species_name="Common_Ostrich",
                common_name_cn="非洲鸵鸟",  # Not in China sticker atlas -> MUST NOT add any icon widget!
                scientific_name="Struthio camelus",
                common_name_en="Common Ostrich",
                order_cn="鸵鸟目",
                family_cn="鸵鸟科",
                in_china=False,
                confidence=0.03,
                in_selected_region=False,
                region_badge="域外",
            ),
        ]
        insp._render_ai_predictions(preds)
        app.processEvents()

        assert insp.ai_results_layout.count() == 4
        cards = [insp.ai_results_layout.itemAt(i).widget() for i in range(4)]

        # Card 0 (黄苇鳽): matches today's checklist -> highlight override border + 当日记录 badge + sticker icon
        assert cards[0].property("ai_checklist_match") is True
        assert cards[0].property("ai_border_color") == "#E07000"
        assert "border: 2px solid #E07000;" in cards[0].styleSheet()
        badge0 = cards[0].findChild(QLabel, "AiChecklistMatchBadge")
        assert badge0 is not None and badge0.text() == "当日记录"
        icon0 = cards[0].findChild(QLabel, "AiSpeciesStickerIcon")
        assert icon0 is not None and icon0.pixmap() is not None and not icon0.pixmap().isNull()

        # Cards 1..3: NOT in checklist -> probability depth gradient border (strictly lighter as conf drops)
        prob_colors = []
        for idx in (1, 2, 3):
            assert cards[idx].property("ai_checklist_match") is False
            assert cards[idx].findChild(QLabel, "AiChecklistMatchBadge") is None
            bhex = str(cards[idx].property("ai_border_color"))
            assert bhex != "#E07000"
            assert f"border: 2px solid {bhex};" in cards[idx].styleSheet()
            prob_colors.append(QColor(bhex))
        assert prob_colors[0].lightnessF() < prob_colors[1].lightnessF() < prob_colors[2].lightnessF()

        # Sticker icons: present for China birds (cards 1 & 2), ABSENT for Ostrich (card 3)
        icon1 = cards[1].findChild(QLabel, "AiSpeciesStickerIcon")
        icon2 = cards[2].findChild(QLabel, "AiSpeciesStickerIcon")
        icon3 = cards[3].findChild(QLabel, "AiSpeciesStickerIcon")
        assert icon1 is not None and icon1.pixmap() is not None and not icon1.pixmap().isNull()
        assert icon2 is not None and icon2.pixmap() is not None and not icon2.pixmap().isNull()
        assert icon3 is None

        # Switching to a photo on a date WITHOUT a checklist removes the highlight override
        photo_other = win.db.get_photo_by_path(str(img_other))
        assert photo_other is not None
        insp.set_selected_photos([photo_other])
        insp._render_ai_predictions(preds)
        app.processEvents()
        card0_other = insp.ai_results_layout.itemAt(0).widget()
        assert card0_other.property("ai_checklist_match") is False
        assert card0_other.property("ai_border_color") != "#E07000"
        assert card0_other.findChild(QLabel, "AiChecklistMatchBadge") is None
    finally:
        win.close()
