"""Build a compact offline simplified China + 34-Province + Prefecture/District GeoJSON bundle.

Downloads standard China administrative division boundaries (adcode 100000 + 34 provincial adcodes)
from Alibaba DataV GeoAtlas (`geo.datav.aliyun.com/areas_v3/bound/`), applies Douglas-Peucker
simplification, and saves a single compact gzipped JSON (`data/china_admin_geo.json.gz`) for
60 FPS native QPainter choropleth rendering inside BirdGalleryStudio's Field Guide.
"""

from __future__ import annotations

import gzip
import json
import math
import time
import urllib.request
from pathlib import Path

from bird_gallery.china_regions import normalize_province_name

# Standard GB/T 2260 6-digit adcodes for all 34 provincial-level divisions
PROVINCE_ADCODES: dict[str, int] = {
    "北京": 110000,
    "天津": 120000,
    "河北": 130000,
    "山西": 140000,
    "内蒙古": 150000,
    "辽宁": 210000,
    "吉林": 220000,
    "黑龙江": 230000,
    "上海": 310000,
    "江苏": 320000,
    "浙江": 330000,
    "安徽": 340000,
    "福建": 350000,
    "江西": 360000,
    "山东": 370000,
    "河南": 410000,
    "湖北": 420000,
    "湖南": 430000,
    "广东": 440000,
    "广西": 450000,
    "海南": 460000,
    "重庆": 500000,
    "四川": 510000,
    "贵州": 520000,
    "云南": 530000,
    "西藏": 540000,
    "陕西": 610000,
    "甘肃": 620000,
    "青海": 630000,
    "宁夏": 640000,
    "新疆": 650000,
    "台湾": 710000,
    "香港": 810000,
    "澳门": 820000,
}


def _perp_dist(pt: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    if dx == 0.0 and dy == 0.0:
        return math.hypot(pt[0] - a[0], pt[1] - a[1])
    t = max(0.0, min(1.0, ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(pt[0] - (a[0] + t * dx), pt[1] - (a[1] + t * dy))


def _rdp(pts: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    if len(pts) <= 3:
        return pts
    # Iterative Douglas-Peucker to avoid recursion limits
    keep = [False] * len(pts)
    keep[0] = True
    keep[-1] = True
    stack: list[tuple[int, int]] = [(0, len(pts) - 1)]
    while stack:
        lo, hi = stack.pop()
        if hi - lo <= 1:
            continue
        max_d = -1.0
        max_i = lo
        a, b = pts[lo], pts[hi]
        for i in range(lo + 1, hi):
            d = _perp_dist(pts[i], a, b)
            if d > max_d:
                max_d = d
                max_i = i
        if max_d > eps and max_i != lo:
            keep[max_i] = True
            stack.append((lo, max_i))
            stack.append((max_i, hi))
    return [pts[i] for i, flag in enumerate(keep) if flag]


def _ring_area(ring: list[tuple[float, float]]) -> float:
    if len(ring) < 3:
        return 0.0
    s = 0.0
    for i in range(len(ring) - 1):
        s += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
    return abs(s) * 0.5


def _simplify_ring(raw_ring: list, eps: float, precision: int = 3) -> list[list[float]]:
    pts = [(float(p[0]), float(p[1])) for p in raw_ring if isinstance(p, (list, tuple)) and len(p) >= 2]
    if len(pts) < 4:
        return []
    simp = _rdp(pts, eps)
    if len(simp) < 4:
        return []
    return [[round(x, precision), round(y, precision)] for x, y in simp]


def _extract_polygons(geom: dict, eps: float, min_area: float, precision: int = 3) -> list[list[list[float]]]:
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    rings: list[list] = []
    if gtype == "Polygon":
        if coords:
            rings.append(coords[0])  # outer ring only
    elif gtype == "MultiPolygon":
        for poly in coords:
            if poly:
                rings.append(poly[0])
    # Always keep the largest ring + any ring exceeding min_area
    scored: list[tuple[float, list[list[float]]]] = []
    for raw in rings:
        pts = [(float(p[0]), float(p[1])) for p in raw if isinstance(p, (list, tuple)) and len(p) >= 2]
        area = _ring_area(pts)
        simp = _simplify_ring(raw, eps=eps, precision=precision)
        if simp:
            scored.append((area, simp))
    if not scored:
        return []
    scored.sort(key=lambda x: x[0], reverse=True)
    kept = [scored[0][1]]
    for area, simp in scored[1:]:
        if area >= min_area:
            kept.append(simp)
    return kept[:18]


def _fetch_geojson(adcode: int, full: bool = True) -> dict:
    suffix = "_full" if full else ""
    url = f"https://geo.datav.aliyun.com/areas_v3/bound/{adcode}{suffix}.json"
    req = urllib.request.Request(url, headers={"User-Agent": "BirdGalleryStudio/1.2"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _feature_center(props: dict, polys: list[list[list[float]]]) -> list[float]:
    c = props.get("centroid") or props.get("center")
    if isinstance(c, list) and len(c) >= 2:
        return [round(float(c[0]), 3), round(float(c[1]), 3)]
    if polys and polys[0]:
        xs = [p[0] for p in polys[0]]
        ys = [p[1] for p in polys[0]]
        return [round((min(xs) + max(xs)) / 2.0, 3), round((min(ys) + max(ys)) / 2.0, 3)]
    return [104.0, 35.0]


def main() -> None:
    print("[1/2] Fetching China national boundary (100000_full.json)...")
    china_raw = _fetch_geojson(100000, full=True)
    china_features: list[dict] = []
    for feat in china_raw.get("features", []):
        props = feat.get("properties") or {}
        raw_name = str(props.get("name") or "").strip()
        if not raw_name:
            continue
        canon = normalize_province_name(raw_name) or raw_name
        geom = feat.get("geometry") or {}
        nat_eps = 0.004 if canon in ("香港", "澳门") else 0.055
        nat_min_area = 0.0001 if canon in ("香港", "澳门") else 0.03
        nat_prec = 3 if canon in ("香港", "澳门") else 2
        polys = _extract_polygons(geom, eps=nat_eps, min_area=nat_min_area, precision=nat_prec)
        if not polys:
            continue
        china_features.append(
            {
                "name": canon,
                "full_name": raw_name,
                "adcode": int(props.get("adcode") or PROVINCE_ADCODES.get(canon, 0)),
                "center": _feature_center(props, polys),
                "polys": polys,
            }
        )
    print(f"  -> Extracted {len(china_features)} provincial polygons.")

    print("[2/2] Fetching 34 provincial sub-division boundaries...")
    provinces_map: dict[str, list[dict]] = {}
    for prov_canon, adcode in PROVINCE_ADCODES.items():
        # Small municipalities / SARs use finer simplification tolerance
        is_small = prov_canon in ("北京", "天津", "上海", "香港", "澳门", "海南", "宁夏", "台湾")
        eps = 0.008 if prov_canon in ("香港", "澳门") else (0.015 if is_small else 0.035)
        min_area = 0.0002 if prov_canon in ("香港", "澳门") else (0.002 if is_small else 0.008)
        prec = 3 if is_small else 2

        raw = None
        try:
            raw = _fetch_geojson(adcode, full=True)
        except Exception:
            try:
                raw = _fetch_geojson(adcode, full=False)
            except Exception as exc:
                print(f"  [WARN] Failed {prov_canon} ({adcode}): {exc}")
                continue

        sub_feats: list[dict] = []
        for feat in raw.get("features", []):
            props = feat.get("properties") or {}
            sub_name = str(props.get("name") or "").strip()
            if not sub_name:
                continue
            geom = feat.get("geometry") or {}
            polys = _extract_polygons(geom, eps=eps, min_area=min_area, precision=prec)
            if not polys:
                continue
            sub_feats.append(
                {
                    "name": sub_name,
                    "adcode": int(props.get("adcode") or 0),
                    "center": _feature_center(props, polys),
                    "polys": polys,
                }
            )
        provinces_map[prov_canon] = sub_feats
        print(f"  -> {prov_canon}: {len(sub_feats)} sub-regions")
        time.sleep(0.08)

    out_path = Path(__file__).resolve().parents[1] / "data" / "china_admin_geo.json.gz"
    payload = {
        "schema": "bird_gallery_china_admin_geo_v1",
        "source": "Alibaba DataV GeoAtlas (simplified for offline rendering)",
        "china": china_features,
        "provinces": provinces_map,
    }
    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with gzip.open(out_path, "wb", compresslevel=9) as gz:
        gz.write(raw_bytes)
    print(f"[DONE] Wrote {out_path} ({out_path.stat().st_size / 1024:.1f} KB gzipped, {len(raw_bytes) / 1024:.1f} KB raw)")


if __name__ == "__main__":
    main()
