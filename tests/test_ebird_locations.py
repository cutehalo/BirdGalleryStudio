"""Unit tests for Favorite Birding Locations, eBird Hotspot syncing/search, and DB schema migration."""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

from bird_gallery.db import GalleryDatabase
from bird_gallery.ebird import (
    EBirdLocationService,
    extract_ebird_loc_id,
    haversine_km,
    suggest_short_spot_name,
)
from bird_gallery.models import ExifMetadata, PhotoRecord


def test_legacy_db_migrates_ebird_loc_id_and_new_tables(tmp_path: Path) -> None:
    """Ensure existing user databases without ebird_loc_id migrate cleanly without losing photos."""
    db_file = tmp_path / "legacy_user.db"
    conn = sqlite3.connect(db_file)
    conn.execute(
        """
        CREATE TABLE photos (
            id                      INTEGER PRIMARY KEY AUTOINCREMENT,
            file_path               TEXT NOT NULL UNIQUE,
            folder_path             TEXT NOT NULL DEFAULT '',
            file_name               TEXT NOT NULL,
            file_ext                TEXT NOT NULL,
            file_size               INTEGER NOT NULL,
            file_mtime              REAL NOT NULL,
            file_hash               TEXT,
            is_raw                  INTEGER NOT NULL DEFAULT 0,
            width                   INTEGER NOT NULL DEFAULT 0,
            height                  INTEGER NOT NULL DEFAULT 0,
            thumbnail_path          TEXT,
            taken_at                TEXT,
            taken_date              TEXT,
            manual_date             TEXT,
            camera_make             TEXT,
            camera_model            TEXT,
            lens_model              TEXT,
            focal_length_mm         REAL,
            aperture                REAL,
            shutter_speed           TEXT,
            iso                     INTEGER,
            gps_lat                 REAL,
            gps_lon                 REAL,
            location_name           TEXT NOT NULL DEFAULT '',
            has_bird                INTEGER NOT NULL DEFAULT 0,
            bird_count              INTEGER NOT NULL DEFAULT 0,
            is_blurry               INTEGER NOT NULL DEFAULT 0,
            best_sharpness          REAL NOT NULL DEFAULT 0.0,
            primary_scientific_name TEXT NOT NULL DEFAULT '',
            primary_common_name_cn  TEXT NOT NULL DEFAULT '',
            primary_common_name_en  TEXT NOT NULL DEFAULT '',
            primary_order_cn        TEXT NOT NULL DEFAULT '',
            primary_family_cn       TEXT NOT NULL DEFAULT '',
            primary_confidence      REAL NOT NULL DEFAULT 0.0,
            review_status           TEXT NOT NULL DEFAULT 'unreviewed',
            manual_scientific_name  TEXT,
            manual_common_name_cn   TEXT,
            rating                  INTEGER NOT NULL DEFAULT 0,
            pick_flag               INTEGER NOT NULL DEFAULT 0,
            is_rejected             INTEGER NOT NULL DEFAULT 0,
            notes                   TEXT NOT NULL DEFAULT '',
            scanned_at              TEXT NOT NULL DEFAULT '2026-01-01T00:00:00Z',
            updated_at              TEXT NOT NULL DEFAULT '2026-01-01T00:00:00Z'
        );
        """
    )
    conn.execute(
        """
        INSERT INTO photos (file_path, file_name, file_ext, file_size, file_mtime, location_name, rating)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        ("D:/Birds/IMG_0001.JPG", "IMG_0001.JPG", ".jpg", 1024, 1700000000.0, "深圳湾公园", 5),
    )
    conn.commit()
    conn.close()

    # Opening with GalleryDatabase must auto-migrate ebird_loc_id & create favorite_locations/ebird_hotspots
    db = GalleryDatabase(db_file)
    rec = db.get_photo(1)
    assert rec is not None
    assert rec.location_name == "深圳湾公园"
    assert rec.rating == 5
    assert rec.ebird_loc_id is None

    db.batch_update_attributes([1], ebird_loc_id="L2586431", fallback_lat=22.5212, fallback_lon=113.9921)
    updated = db.get_photo(1)
    assert updated is not None
    assert updated.ebird_loc_id == "L2586431"
    assert updated.exif.gps_lat == 22.5212
    assert updated.exif.gps_lon == 113.9921


def test_ebird_helpers_and_cached_pinyin_search(tmp_path: Path) -> None:
    assert extract_ebird_loc_id("L2586431") == "L2586431"
    assert extract_ebird_loc_id("https://ebird.org/hotspot/L1092384?yr=all") == "L1092384"
    assert extract_ebird_loc_id("⭐ 北京·圆明园 [L1092384]") == "L1092384"
    assert extract_ebird_loc_id("普通公园名称") is None

    assert suggest_short_spot_name("Beijing--Yuanmingyuan Park (圆明园遗址公园)", "CN-11") == "北京·圆明园遗址公园"
    assert suggest_short_spot_name("マイアミ浜 (Miami Beach)", "JP-25") == "マイアミ浜 (Miami Beach)"

    db = GalleryDatabase(tmp_path / "spots.db")
    svc = EBirdLocationService(db)
    svc.set_api_key("test-ebird-token-123")

    mock_payload = [
        {
            "locId": "L100001",
            "locName": "Beijing--Yuanmingyuan Park (圆明园遗址公园)",
            "countryCode": "CN",
            "subnational1Code": "CN-11",
            "lat": 40.0081,
            "lng": 116.2982,
            "numSpeciesAllTime": 298,
            "latestObsDt": "2026-11-20",
        },
        {
            "locId": "L100002",
            "locName": "Beijing--Olympic Forest Park (奥林匹克森林公园)",
            "countryCode": "CN",
            "subnational1Code": "CN-11",
            "lat": 40.0155,
            "lng": 116.3924,
            "numSpeciesAllTime": 315,
            "latestObsDt": "2026-11-22",
        },
        {
            "locId": "L200001",
            "locName": "Shenzhen Bay Park (深圳湾公园)",
            "countryCode": "CN",
            "subnational1Code": "CN-44",
            "lat": 22.5212,
            "lng": 113.9921,
            "numSpeciesAllTime": 265,
            "latestObsDt": "2026-11-23",
        },
    ]

    class _FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    with patch(
        "urllib.request.urlopen",
        side_effect=lambda req, timeout=25: _FakeResp(json.dumps(mock_payload).encode("utf-8")),
    ):
        total, codes = svc.sync_regions("CN")

    assert total == 3
    assert codes == ["CN(3)"]
    assert db.count_ebird_hotspots() == 3

    # 1. Pinyin initials search ('ymy' -> 圆明园遗址公园)
    res_py = svc.search_cached_hotspots("ymy")
    assert len(res_py) >= 1
    assert res_py[0].loc_id == "L100001"

    # 2. Pinyin initials search ('szwgy' -> 深圳湾公园)
    res_sz = svc.search_cached_hotspots("szwgy")
    assert len(res_sz) == 1
    assert res_sz[0].loc_id == "L200001"

    # 3. Direct L-code search
    res_lid = svc.search_cached_hotspots("L100002")
    assert len(res_lid) == 1
    assert "奥林匹克森林公园" in res_lid[0].loc_name

    # 4. GPS Haversine nearby search around Haidian Beijing (offline cache)
    nearby = svc.find_nearby_hotspots(40.0090, 116.3000, dist_km=15.0, try_online=False)
    assert [h.loc_id for h in nearby] == ["L100001", "L100002"]
    assert nearby[0].distance_km is not None and nearby[0].distance_km < 1.0
    assert haversine_km(40.0081, 116.2982, 22.5212, 113.9921) > 1900.0


def test_favorite_location_linking_and_photo_assignment(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "fav_link.db")
    svc = EBirdLocationService(db)

    hotspot = EBirdLocationService._parse_hotspot_dict(
        {
            "locId": "L888999",
            "locName": "Mai Po Nature Reserve (米埔自然保护区)",
            "countryCode": "HK",
            "subnational1Code": "HK",
            "lat": 22.4892,
            "lng": 114.0398,
            "numSpeciesAllTime": 380,
        }
    )
    assert hotspot is not None
    db.upsert_ebird_hotspots([hotspot])

    fav = svc.save_favorite_from_hotspot(hotspot, alias_name="香港·米埔保护区", notes="通行证预约")
    assert fav.name == "香港·米埔保护区"
    assert fav.ebird_loc_id == "L888999"
    assert fav.lat == 22.4892

    # Photo 1 has no EXIF GPS -> should inherit favorite spot's GPS + ebird_loc_id
    pid1 = db.upsert_photo(
        PhotoRecord(
            file_path="D:/Shot1.jpg",
            file_name="Shot1.jpg",
            file_ext=".jpg",
            file_size=100,
            file_mtime=1700000000.0,
            is_raw=False,
        )
    )
    # Photo 2 already has EXIF GPS -> should keep its own exact camera GPS while attaching ebird_loc_id
    pid2 = db.upsert_photo(
        PhotoRecord(
            file_path="D:/Shot2.jpg",
            file_name="Shot2.jpg",
            file_ext=".jpg",
            file_size=100,
            file_mtime=1700000000.0,
            is_raw=False,
            exif=ExifMetadata(gps_lat=22.4950, gps_lon=114.0410),
        )
    )

    resolved_name, resolved_lid = svc.apply_location_to_photos(
        [pid1, pid2],
        "⭐ 香港·米埔保护区 [L888999]",
    )
    assert resolved_name == "香港·米埔保护区"
    assert resolved_lid == "L888999"

    p1 = db.get_photo(pid1)
    p2 = db.get_photo(pid2)
    assert p1 is not None and p2 is not None
    assert p1.location_name == "香港·米埔保护区"
    assert p1.ebird_loc_id == "L888999"
    assert p1.exif.gps_lat == 22.4892 and p1.exif.gps_lon == 114.0398

    assert p2.location_name == "香港·米埔保护区"
    assert p2.ebird_loc_id == "L888999"
    assert p2.exif.gps_lat == 22.4950 and p2.exif.gps_lon == 114.0410

    # Use count must increment so top favorites rise to the top
    fav_after = db.get_favorite_location_by_name("香港·米埔保护区")
    assert fav_after is not None and fav_after.use_count == 1
    assert fav_after.province == "香港"
    assert fav_after.city == "元朗区"


def test_province_city_hierarchy_and_gcj02_precision(tmp_path: Path) -> None:
    from bird_gallery.china_regions import (
        gcj02_to_wgs84,
        infer_province_city,
        list_cities,
        list_provinces,
        search_cities,
        wgs84_to_gcj02,
    )
    from bird_gallery.models import FilterQuery

    assert len(list_provinces()) == 34
    gd_cities = [c.city for c in list_cities("广东省")]
    assert "深圳市" in gd_cities and "湛江市" in gd_cities

    # Pinyin search on prefecture cities
    yc = search_cities("yc")
    assert any(c.city == "盐城市" and c.province == "江苏" for c in yc)

    # Offline GPS -> (province, prefecture/district) reverse lookup
    assert infer_province_city(22.5212, 113.9921) == ("广东", "深圳市")
    assert infer_province_city(40.0081, 116.2982) == ("北京", "海淀区")
    assert infer_province_city(24.4320, 98.5850) == ("云南", "德宏傣族景颇族自治州")

    # WGS-84 <-> GCJ-02 round-trip precision (< 0.1 meter)
    orig_lat, orig_lng = 31.230416, 121.473701
    gcj_lat, gcj_lng = wgs84_to_gcj02(orig_lat, orig_lng)
    assert abs(gcj_lat - orig_lat) > 0.001  # Shifted in Shanghai
    back_lat, back_lng = gcj02_to_wgs84(gcj_lat, gcj_lng)
    assert abs(back_lat - orig_lat) < 1e-6
    assert abs(back_lng - orig_lng) < 1e-6

    # Verify DB 3-level location hierarchy & province/city filtering + GPS override adjustment
    db = GalleryDatabase(tmp_path / "city_tree.db")
    svc = EBirdLocationService(db)
    pid = db.upsert_photo(
        PhotoRecord(
            file_path="D:/Yancheng_Spoonbill.jpg",
            file_name="Yancheng_Spoonbill.jpg",
            file_ext=".jpg",
            file_size=200,
            file_mtime=1700000000.0,
            is_raw=False,
            exif=ExifMetadata(gps_lat=32.0000, gps_lon=120.0000),  # Rough initial GPS
        )
    )
    # Fine-tune coordinates via override_gps=True to Tiaozini (Yancheng, Jiangsu)
    svc.apply_location_to_photos(
        [pid],
        "条子泥湿地",
        province="江苏",
        city="盐城市",
        fallback_lat=32.7685,
        fallback_lon=120.9652,
        override_gps=True,
    )
    rec = db.get_photo(pid)
    assert rec is not None
    assert rec.location_province == "江苏"
    assert rec.location_city == "盐城市"
    assert abs((rec.exif.gps_lat or 0.0) - 32.7685) < 1e-6
    assert abs((rec.exif.gps_lon or 0.0) - 120.9652) < 1e-6

    assert len(db.query_photos(FilterQuery(location_province="江苏"))) == 1
    assert len(db.query_photos(FilterQuery(location_province="江苏", location_city="盐城市"))) == 1
    assert len(db.query_photos(FilterQuery(location_province="广东"))) == 0

    tree, unloc = db.get_location_hierarchy()
    assert unloc == 0
    assert tree[0][0] == "江苏"
    assert tree[0][2][0][0] == "盐城市"
    assert tree[0][2][0][2][0][0] == "条子泥湿地"


def test_china_region_combo_linker_pinyin_and_two_way_cascade() -> None:
    from PySide6.QtWidgets import QApplication, QComboBox

    from bird_gallery.gui.region_selector import ChinaRegionComboLinker, search_provinces

    app = QApplication.instance() or QApplication([])
    assert app is not None

    # 1. Province fuzzy / Pinyin search (autonomous regions show full official names)
    assert search_provinces("gd")[0] == "广东"
    assert search_provinces("guangdong")[0] == "广东"
    assert search_provinces("云南")[0] == "云南"
    assert search_provinces("xj")[0] == "新疆维吾尔自治区"
    assert search_provinces("nmg")[0] == "内蒙古自治区"
    assert search_provinces("gx")[0] == "广西壮族自治区"
    assert search_provinces("xz")[0] == "西藏自治区"
    assert search_provinces("nx")[0] == "宁夏回族自治区"

    prov_combo = QComboBox()
    city_combo = QComboBox()
    events: list[tuple[str, str, float | None, float | None]] = []
    linker = ChinaRegionComboLinker(
        prov_combo,
        city_combo,
        on_changed=lambda p, c, lat, lng: events.append((p, c, lat, lng)),
    )

    # Verify autonomous region displays full name in combo while canonical value stays normalized
    linker.set_region("新疆", "乌鲁木齐市", emit=False)
    assert prov_combo.currentText() == "新疆维吾尔自治区"
    assert linker.current_province() == "新疆"
    assert linker.current_city() == "乌鲁木齐市"

    # Full-textbox click response: calling _open_prov_dropdown / _open_city_dropdown populates full list
    linker._open_prov_dropdown()
    assert "新疆维吾尔自治区" in linker._prov_model.stringList()
    assert len(linker._prov_model.stringList()) == 34
    linker._open_city_dropdown()
    assert "乌鲁木齐市" in linker._city_model.stringList()

    # 2. 1st -> 2nd cascade via Pinyin initials ("gd" -> 广东 -> cities populated)
    assert prov_combo.lineEdit() is not None
    prov_combo.lineEdit().setText("gd")
    linker._commit_typed_province()
    assert linker.current_province() == "广东"
    assert linker.current_city() == ""
    assert city_combo.findData("深圳市") >= 0
    assert events and events[-1][0] == "广东" and events[-1][1] == ""
    assert events[-1][2] is not None and events[-1][2] > 20.0

    # 3. 2nd -> 1st reverse linkage: clear province, type "盐城" -> auto-fills parent province
    linker.set_region("", "", emit=False)
    assert linker.current_province() == ""
    assert city_combo.lineEdit() is not None
    city_combo.lineEdit().setText("盐城")
    linker._commit_typed_city()
    assert linker.current_province() == "江苏"
    assert linker.current_city() == "盐城市"
    assert events[-1][0] == "江苏"
    assert events[-1][1] == "盐城市"
    assert events[-1][2] is not None and 32.0 < events[-1][2] < 35.0

    # 4. Programmatic set_region with Beijing district
    linker.set_region("北京市", "海淀区", emit=False)
    assert linker.current_province() == "北京"
    assert linker.current_city() == "海淀区"


def test_ebird_checklist_sync_handles_empty_hotspot_response_for_personal_location(tmp_path: Path) -> None:
    from bird_gallery.checklists import PersonalChecklistService

    db = GalleryDatabase(tmp_path / "ebird_personal.db")
    cl_svc = PersonalChecklistService(db)
    cl_svc.ebird_svc.set_api_key("dummy-token")

    checklist_payload = {
        "subId": "S99887766",
        "obsDt": "2026-11-28 08:15",
        "locId": "L99999999",
        "subnational1Code": "CN-11",
        "loc": {
            "locId": "L99999999",
            "locName": "My Personal Backyard Park",
            "latitude": 40.0155,
            "longitude": 116.3924,
            "subnational1Code": "CN-11",
        },
        "obs": [
            {"speciesCode": "eurmag1", "howManyStr": "3"},
        ],
    }

    class _FakeResp(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def _fake_urlopen(req, timeout=25):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "/product/checklist/view/S99887766" in url:
            return _FakeResp(json.dumps(checklist_payload).encode("utf-8"))
        if "/ref/hotspot/info/L99999999" in url:
            # Personal (non-hotspot) eBird locations return empty 200 body!
            return _FakeResp(b"")
        return _FakeResp(b"[]")

    with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
        synced = cl_svc.sync_ebird_checklists("https://ebird.org/checklist/S99887766")

    assert len(synced) == 1
    assert synced[0].external_id == "S99887766"
    assert synced[0].obs_date == "2026-11-28"
    assert synced[0].province == "北京"
    assert "My Personal Backyard Park" in synced[0].location_name
    assert synced[0].species_count == 1


def test_list_all_known_spots_and_merge_syncs_photos_and_checklists(tmp_path: Path) -> None:
    from bird_gallery.models import ChecklistItem

    db = GalleryDatabase(tmp_path / "merge_spots.db")

    # 1. Saved favorite spot
    fav = db.upsert_favorite_location(
        "北京·奥森北园",
        province="北京",
        city="朝阳区",
        ebird_loc_id="L100002",
        lat=40.0155,
        lng=116.3924,
    )
    # 2. A checklist using a different spot name
    cl = db.upsert_checklist(
        "2026-11-28",
        [ChecklistItem(common_name_cn="喜鹊", scientific_name="Pica pica", count_num=2, count_str="2")],
        source="birdreport",
        external_id="BR001",
        location_name="奥林匹克森林公园北园",
        province="北京",
        city="朝阳区",
    )
    # 3. Three photos tagged with 3 different names for the same real-world spot
    pids: list[int] = []
    for idx, loc_name in enumerate(("北京·奥森北园", "奥林匹克森林公园北园", "奥森")):
        pid = db.upsert_photo(
            PhotoRecord(
                file_path=f"D:/aosen_{idx}.jpg",
                file_name=f"aosen_{idx}.jpg",
                file_ext=".jpg",
                file_size=100,
                file_mtime=1700000000.0 + idx,
                is_raw=False,
                location_name=loc_name,
            )
        )
        pids.append(pid)

    spots_before = db.list_all_known_spots()
    names_before = {str(s["name"]): str(s["source"]) for s in spots_before}
    assert names_before == {
        "北京·奥森北园": "favorite",
        "奥林匹克森林公园北园": "checklist",
        "奥森": "photo",
    }

    upd_photos, upd_cl, _removed = db.merge_birding_spots(
        ["北京·奥森北园", "奥林匹克森林公园北园", "奥森"],
        "北京·奥森北园",
        target_province="北京",
        target_city="朝阳区",
        target_ebird_loc_id="L100002",
        target_lat=40.0155,
        target_lng=116.3924,
        source_fav_ids=[fav.fav_id],
        keep_fav_id=fav.fav_id,
    )
    assert upd_photos == 3
    assert upd_cl == 1

    # Verify all 3 photos are synced to the merged spot
    for pid in pids:
        rec = db.get_photo(pid)
        assert rec is not None
        assert rec.location_name == "北京·奥森北园"
        assert rec.location_province == "北京"
        assert rec.location_city == "朝阳区"
        assert rec.ebird_loc_id == "L100002"
        assert rec.exif.gps_lat is not None and abs(rec.exif.gps_lat - 40.0155) < 1e-4

    # Verify checklist is synced
    cls = db.list_checklists(obs_date="2026-11-28")
    assert len(cls) == 1
    assert cls[0].checklist_id == cl.checklist_id
    assert cls[0].location_name == "北京·奥森北园"
    assert cls[0].ebird_loc_id == "L100002"

    # Verify unified spot list collapsed to 1 spot with photo_count == 3
    spots_after = db.list_all_known_spots()
    assert len(spots_after) == 1
    assert spots_after[0]["name"] == "北京·奥森北园"
    assert spots_after[0]["photo_count"] == 3


def test_inspector_location_search_overwrites_non_empty_province_city(tmp_path: Path) -> None:
    """Selecting a birding spot via search/autocomplete MUST overwrite existing non-empty province/city,
    matching the behavior of clicking a favorite spot button, while manual combo edits still work."""
    import os

    from PySide6.QtWidgets import QApplication

    from bird_gallery.catalog import CatalogService
    from bird_gallery.gui.inspector_panel import InspectorPanel

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    db = GalleryDatabase(tmp_path / "loc_search_overwrite.db")
    cat = CatalogService(db)
    svc = EBirdLocationService(db)

    # Seed: 1 favorite in Beijing/Haidian, 1 cached eBird hotspot in Zhejiang/Hangzhou, 1 historical DB photo in Yunnan/Dehong
    db.upsert_favorite_location(
        "北京·圆明园",
        province="北京",
        city="海淀区",
        ebird_loc_id="L100001",
        lat=40.0081,
        lng=116.2982,
    )
    hs_hz = EBirdLocationService._parse_hotspot_dict(
        {
            "locId": "L300001",
            "locName": "Hangzhou--Xixi Wetland Park (西溪湿地)",
            "countryCode": "CN",
            "subnational1Code": "CN-33",
            "lat": 30.2741,
            "lng": 120.0650,
            "numSpeciesAllTime": 210,
        }
    )
    assert hs_hz is not None
    db.upsert_ebird_hotspots([hs_hz])

    db.upsert_photo(
        PhotoRecord(
            file_path="D:/history_yingjiang.jpg",
            file_name="history_yingjiang.jpg",
            file_ext=".jpg",
            file_size=128,
            file_mtime=1700000001.0,
            is_raw=False,
            location_name="盈江犀鸟谷",
            location_province="云南",
            location_city="德宏傣族景颇族自治州",
        )
    )

    # Target photo starts with non-empty Guangdong / Shenzhen
    target_pid = db.upsert_photo(
        PhotoRecord(
            file_path="D:/target_bird.jpg",
            file_name="target_bird.jpg",
            file_ext=".jpg",
            file_size=128,
            file_mtime=1700000002.0,
            is_raw=False,
            location_name="深圳湾公园",
            location_province="广东",
            location_city="深圳市",
        )
    )

    panel = InspectorPanel(cat)
    try:
        rec0 = db.get_photo(target_pid)
        assert rec0 is not None
        panel.set_selected_photos([rec0])
        assert panel._region_linker.current_province() == "广东"
        assert panel._region_linker.current_city() == "深圳市"

        # 1. Pick favorite from search dropdown -> MUST overwrite Guangdong/Shenzhen with Beijing/Haidian
        panel._on_location_completer_activated("⭐ 北京·圆明园 [L100001]")
        app.processEvents()
        rec1 = db.get_photo(target_pid)
        assert rec1 is not None
        assert rec1.location_name == "北京·圆明园"
        assert rec1.location_province == "北京"
        assert rec1.location_city == "海淀区"
        assert panel._region_linker.current_province() == "北京"
        assert panel._region_linker.current_city() == "海淀区"

        # 2. Pick cached eBird hotspot from search dropdown -> MUST overwrite Beijing/Haidian with Zhejiang/Hangzhou
        panel._on_location_completer_activated("🧭 浙江·西溪湿地 [L300001 · 210种]")
        app.processEvents()
        rec2 = db.get_photo(target_pid)
        assert rec2 is not None
        assert rec2.ebird_loc_id == "L300001"
        assert rec2.location_province == "浙江"
        assert rec2.location_city == "杭州市"
        assert panel._region_linker.current_province() == "浙江"
        assert panel._region_linker.current_city() == "杭州市"

        # 3. Pick historical DB location from search dropdown -> MUST overwrite Zhejiang/Hangzhou with Yunnan/Dehong
        panel._on_location_completer_activated("📍 盈江犀鸟谷")
        app.processEvents()
        rec3 = db.get_photo(target_pid)
        assert rec3 is not None
        assert rec3.location_name == "盈江犀鸟谷"
        assert rec3.location_province == "云南"
        assert rec3.location_city == "德宏傣族景颇族自治州"
        assert panel._region_linker.current_province() == "云南"
        assert panel._region_linker.current_city() == "德宏傣族景颇族自治州"

        # 4. Manual province/city override by user -> Save MUST respect manual combo selection
        panel._region_linker.set_region("江苏", "盐城市", emit=True)
        panel._apply_location()
        rec4 = db.get_photo(target_pid)
        assert rec4 is not None
        assert rec4.location_province == "江苏"
        assert rec4.location_city == "盐城市"
    finally:
        panel.close()
        app.processEvents()




