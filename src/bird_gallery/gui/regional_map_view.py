"""BirdReport-inspired interactive China -> Province -> Prefecture/City choropleth map & regional stats view."""

from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QIcon,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from collections import OrderedDict
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QMenu,
    QPushButton,
    QSplitter,
    QTableWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.catalog import CatalogService
from bird_gallery.china_regions import format_province_display_name
from bird_gallery.gui.field_guide_renderer import AsyncSpeciesCoverLoader, ResponsiveGridLayoutController
from bird_gallery.gui.table_utils import SortableTableWidgetItem, configure_modern_table
from bird_gallery.gui.motion import RippleGridDelegate
from bird_gallery.gui.theme import get_active_theme, render_species_guide_pixmap
from bird_gallery.models import FieldGuideSpeciesCard
from bird_gallery.paths import resolve_best_preview_path
from bird_gallery.regional_stats import (
    RegionStatSummary,
    RegionalBirdStats,
    build_regional_bird_stats,
    load_china_admin_geo,
)


def _interpolate_heat_color(ratio: float) -> QColor:
    """BirdReport-inspired teal -> jade -> warm gold -> amber -> vermilion choropleth ramp."""
    t = max(0.0, min(1.0, float(ratio)))
    stops: list[tuple[float, tuple[int, int, int]]] = [
        (0.00, (80, 163, 186)),   # #50A3BA teal (low)
        (0.28, (128, 191, 122)),  # #80BF7A jade
        (0.58, (234, 199, 54)),   # #EAC736 warm gold
        (0.82, (230, 134, 62)),   # #E6863E amber
        (1.00, (217, 78, 93)),    # #D94E5D vermilion (high)
    ]
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t <= t1:
            local = (t - t0) / max(1e-6, t1 - t0)
            r = int(round(c0[0] + (c1[0] - c0[0]) * local))
            g = int(round(c0[1] + (c1[1] - c0[1]) * local))
            b = int(round(c0[2] + (c1[2] - c0[2]) * local))
            return QColor(r, g, b)
    return QColor(217, 78, 93)


class ChinaAdminMapWidget(QWidget):
    """Native 60 FPS offline vector choropleth map supporting China -> Province -> City/District drilldown."""

    province_clicked = Signal(str)  # canonical province name
    city_clicked = Signal(str)      # geo city name (or "" when clicking blank area to clear city filter)
    back_to_china_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(400, 300)

        self._geo = load_china_admin_geo()
        self._level: str = "china"  # "china" | "province"
        self._active_province: str = ""
        self._selected_city: str = ""
        self._counts: dict[str, int] = {}
        self._tooltips: dict[str, str] = {}
        self._max_count: int = 1

        self._hovered_key: str = ""
        # Cached projected paths for current widget size & map level: [(key, display_label, center_pt, QPainterPath)]
        self._rendered_items: list[tuple[str, str, QPointF, QPainterPath]] = []
        self._cache_sig: tuple = ()

        # Floating top-right back button (BirdReport style) shown when drilled into a province
        self.btn_map_back = QPushButton("← 返回全国地图", self)
        self.btn_map_back.setObjectName("PrimaryButton")
        self.btn_map_back.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_map_back.setStyleSheet("padding: 4px 12px; border-radius: 9px; font-size: 12px;")
        self.btn_map_back.setVisible(False)
        self.btn_map_back.clicked.connect(self.back_to_china_requested.emit)

    def set_china_level(self, counts: dict[str, int], tooltips: dict[str, str]) -> None:
        self._level = "china"
        self._active_province = ""
        self._selected_city = ""
        self._counts = dict(counts)
        self._tooltips = dict(tooltips)
        self._max_count = max([1] + [v for v in counts.values() if v > 0])
        self._hovered_key = ""
        self._cache_sig = ()
        self.btn_map_back.setVisible(False)
        self.update()

    def set_province_level(
        self,
        province_canon: str,
        city_counts: dict[str, int],
        tooltips: dict[str, str],
        *,
        selected_city: str = "",
    ) -> None:
        self._level = "province"
        self._active_province = province_canon
        self._selected_city = selected_city
        self._counts = dict(city_counts)
        self._tooltips = dict(tooltips)
        self._max_count = max([1] + [v for v in city_counts.values() if v > 0])
        self._hovered_key = ""
        self._cache_sig = ()
        self.btn_map_back.setVisible(True)
        self._position_floating_controls()
        self.update()

    def set_selected_city(self, city_name: str) -> None:
        self._selected_city = city_name
        self.update()

    def _active_features(self) -> list[dict]:
        if self._level == "china":
            return list(self._geo.get("china") or [])  # type: ignore[arg-type]
        prov_map: dict[str, list[dict]] = self._geo.get("provinces") or {}  # type: ignore[assignment]
        feats = prov_map.get(self._active_province)
        if feats:
            return feats
        # Fallback to single province polygon if sub-divisions missing
        for f in self._geo.get("china") or []:  # type: ignore[union-attr]
            if f.get("name") == self._active_province:
                return [f]
        return []

    def _position_floating_controls(self) -> None:
        if self.btn_map_back.isVisible():
            self.btn_map_back.adjustSize()
            bw = self.btn_map_back.sizeHint().width()
            self.btn_map_back.move(max(12, self.width() - bw - 14), 12)
            self.btn_map_back.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._cache_sig = ()
        self._position_floating_controls()

    def _rebuild_projected_paths(self) -> None:
        sig = (self._level, self._active_province, self.width(), self.height())
        if sig == self._cache_sig:
            return
        self._cache_sig = sig
        self._rendered_items = []

        features = self._active_features()
        if not features or self.width() < 40 or self.height() < 40:
            return

        # Compute bounding box in lon/lat (clip far southern South China Sea reefs in national bbox so mainland stays big)
        xs: list[float] = []
        ys: list[float] = []
        for feat in features:
            for ring in feat.get("polys") or []:
                for pt in ring:
                    lon, lat = float(pt[0]), float(pt[1])
                    if self._level == "china" and lat < 17.5:
                        continue
                    xs.append(lon)
                    ys.append(lat)
        if not xs or not ys:
            for feat in features:
                for ring in feat.get("polys") or []:
                    for pt in ring:
                        xs.append(float(pt[0]))
                        ys.append(float(pt[1]))
        if not xs or not ys:
            return

        min_lon, max_lon = min(xs), max(xs)
        min_lat, max_lat = min(ys), max(ys)
        mid_lat = (min_lat + max_lat) * 0.5
        cos_lat = max(0.35, math.cos(math.radians(mid_lat)))

        span_x = max(0.05, (max_lon - min_lon) * cos_lat)
        span_y = max(0.05, max_lat - min_lat)

        pad_left = 68.0 if self._level == "china" else 58.0
        pad_right = 24.0
        pad_top = 24.0 if self._level == "china" else 42.0
        pad_bottom = 22.0
        avail_w = max(80.0, self.width() - pad_left - pad_right)
        avail_h = max(80.0, self.height() - pad_top - pad_bottom)

        scale = min(avail_w / span_x, avail_h / span_y)
        draw_w = span_x * scale
        draw_h = span_y * scale
        off_x = pad_left + (avail_w - draw_w) * 0.5
        off_y = pad_top + (avail_h - draw_h) * 0.5

        def _proj(lon: float, lat: float) -> QPointF:
            px = off_x + (lon - min_lon) * cos_lat * scale
            py = off_y + (max_lat - lat) * scale
            return QPointF(px, py)

        for feat in features:
            key = str(feat.get("name") or "").strip()
            if not key:
                continue
            path = QPainterPath()
            for ring in feat.get("polys") or []:
                if len(ring) < 3:
                    continue
                if self._level == "china":
                    avg_lat = sum(float(p[1]) for p in ring) / len(ring)
                    if avg_lat < 17.5:
                        continue
                poly = QPolygonF([_proj(float(p[0]), float(p[1])) for p in ring])
                path.addPolygon(poly)
                path.closeSubpath()

            c = feat.get("center") or [0.0, 0.0]
            center_pt = _proj(float(c[0]), float(c[1]))
            # Short display label for map clarity
            disp = key
            if self._level == "province" and len(disp) > 5:
                for suf in (
                    "土家族苗族自治州",
                    "布依族苗族自治州",
                    "苗族侗族自治州",
                    "哈尼族彝族自治州",
                    "壮族苗族自治州",
                    "傣族景颇族自治州",
                    "傈僳族自治州",
                    "藏族羌族自治州",
                    "朝鲜族自治州",
                    "蒙古族自治州",
                    "柯尔克孜自治州",
                    "哈萨克自治州",
                    "白族自治州",
                    "藏族自治州",
                    "彝族自治州",
                    "回族自治州",
                    "傣族自治州",
                    "自治州",
                ):
                    if disp.endswith(suf) and len(disp) > len(suf):
                        disp = disp[: -len(suf)] + "州"
                        break
            self._rendered_items.append((key, disp, center_pt, path))

    def _hit_test(self, pos: QPointF) -> str:
        self._rebuild_projected_paths()
        # Check smaller polygons first (so HK/Macau/Beijing/Tianjin/Shanghai win over surrounding Guangdong/Hebei)
        candidates: list[tuple[float, str]] = []
        for key, _disp, _cpt, path in self._rendered_items:
            if path.contains(pos):
                br = path.boundingRect()
                candidates.append((br.width() * br.height(), key))
        if candidates:
            candidates.sort(key=lambda x: x[0])
            return candidates[0][1]
        return ""

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        hit = self._hit_test(pos)
        if hit != self._hovered_key:
            self._hovered_key = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit else Qt.CursorShape.ArrowCursor)
            self.update()
        if hit:
            tip = self._tooltips.get(hit)
            if not tip:
                cnt = self._counts.get(hit, 0)
                tip = f"{hit}\n已记录鸟种：{cnt} 种" if cnt > 0 else f"{hit}\n暂无归档观鸟记录"
            QToolTip.showText(event.globalPosition().toPoint(), tip, self)
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hovered_key:
            self._hovered_key = ""
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        QToolTip.hideText()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_test(event.position())
            if self._level == "china":
                if hit:
                    self.province_clicked.emit(hit)
            else:
                if hit:
                    self.city_clicked.emit(hit)
                else:
                    self.city_clicked.emit("")
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        self._rebuild_projected_paths()
        tok = get_active_theme()

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        # Clean card-matched canvas backdrop
        p.fillRect(self.rect(), QColor(tok.card_bg))

        unvisited_fill = QColor("#242D38" if tok.is_dark else "#E5ECE8" if tok.skin == "studio" else "#EAE3D5")
        border_col = QColor("#394658" if tok.is_dark else "#FFFFFF")
        hover_border = QColor(tok.primary)

        # 1. Fill & stroke all administrative polygons
        for key, _disp, _cpt, path in self._rendered_items:
            cnt = self._counts.get(key, 0)
            is_hov = key == self._hovered_key
            is_sel = self._level == "province" and key == self._selected_city and bool(key)

            if cnt > 0:
                ratio = math.sqrt(cnt / float(max(1, self._max_count)))
                fill = _interpolate_heat_color(ratio)
                if is_hov:
                    fill = fill.lighter(114)
            else:
                fill = unvisited_fill.lighter(115 if tok.is_dark else 96) if is_hov else unvisited_fill

            p.fillPath(path, fill)
            if is_sel:
                p.setPen(QPen(QColor(tok.primary), 2.4))
            elif is_hov:
                p.setPen(QPen(hover_border, 1.8))
            else:
                p.setPen(QPen(border_col, 0.9))
            p.drawPath(path)

        # Re-stroke hovered or selected polygon cleanly on top so borders never clip underneath neighbors
        for key, _disp, _cpt, path in self._rendered_items:
            is_sel = self._level == "province" and key == self._selected_city and bool(key)
            is_hov = key == self._hovered_key
            if is_sel or is_hov:
                p.setPen(QPen(QColor(tok.primary) if is_sel else QColor("#FFFFFF" if tok.is_dark else tok.text_primary), 2.2 if is_sel else 1.6))
                p.drawPath(path)

        # 2. Draw crisp non-overlapping region labels
        lbl_font = QFont("Microsoft YaHei UI", 8)
        p.setFont(lbl_font)
        fm = QFontMetricsF(lbl_font)
        placed_boxes: list[QRectF] = []

        # Prioritize selected -> hovered -> highest species count -> largest bounding area
        label_order = sorted(
            self._rendered_items,
            key=lambda it: (
                it[0] == self._selected_city,
                it[0] == self._hovered_key,
                self._counts.get(it[0], 0),
                it[3].boundingRect().width() * it[3].boundingRect().height(),
            ),
            reverse=True,
        )
        for key, disp, cpt, path in label_order:
            cnt = self._counts.get(key, 0)
            is_focus = key == self._hovered_key or (self._level == "province" and key == self._selected_city)
            br = path.boundingRect()
            if not is_focus and cnt == 0 and (br.width() < 34 or br.height() < 20):
                continue

            txt = f"{disp} {cnt}" if (cnt > 0 and (is_focus or self._level == "province")) else disp
            tw = fm.horizontalAdvance(txt) + 6.0
            th = fm.height() + 2.0
            box = QRectF(cpt.x() - tw / 2.0, cpt.y() - th / 2.0, tw, th)
            if not is_focus and any(box.intersects(prev) for prev in placed_boxes):
                continue
            placed_boxes.append(box)

            if is_focus:
                pill_bg = QColor(18, 24, 34, 215) if tok.is_dark else QColor(255, 255, 255, 232)
                pill_path = QPainterPath()
                pill_path.addRoundedRect(box.adjusted(-2, -1, 2, 1), 4.0, 4.0)
                p.fillPath(pill_path, pill_bg)
                p.setPen(QColor("#FFFFFF" if tok.is_dark else tok.text_primary))
            elif cnt > 0:
                p.setPen(QColor("#14191F"))
            else:
                p.setPen(QColor(tok.text_muted))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, txt)

        # 3. Vertical visualMap color legend at bottom-left (BirdReport style)
        self._draw_visual_map_legend(p, tok)

        # 4. Crisp South China Sea nine-dash inset box at bottom-right in national view
        if self._level == "china":
            self._draw_south_china_sea_inset(p, tok)

    def _draw_visual_map_legend(self, p: QPainter, tok) -> None:
        bar_w = 12.0
        bar_h = min(130.0, max(76.0, self.height() * 0.34))
        x = 16.0
        y = self.height() - bar_h - 32.0
        if y < 18.0:
            return

        small_f = QFont("Microsoft YaHei UI", 8)
        p.setFont(small_f)
        p.setPen(QColor(tok.text_secondary))
        p.drawText(QRectF(x - 4, y - 18, 52, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "高")
        p.drawText(
            QRectF(x + bar_w + 5, y - 2, 46, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"{self._max_count} 种",
        )

        grad = QLinearGradient(x, y, x, y + bar_h)
        grad.setColorAt(0.00, QColor(217, 78, 93))
        grad.setColorAt(0.30, QColor(234, 199, 54))
        grad.setColorAt(0.70, QColor(128, 191, 122))
        grad.setColorAt(1.00, QColor(80, 163, 186))
        bar_rect = QRectF(x, y, bar_w, bar_h)
        bar_path = QPainterPath()
        bar_path.addRoundedRect(bar_rect, 4.0, 4.0)
        p.fillPath(bar_path, QBrush(grad))
        p.setPen(QPen(QColor(tok.border_card), 0.8))
        p.drawPath(bar_path)

        p.setPen(QColor(tok.text_secondary))
        p.drawText(
            QRectF(x + bar_w + 5, y + bar_h - 14, 46, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "1 种",
        )
        p.drawText(QRectF(x - 4, y + bar_h + 2, 52, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "低")

    def _draw_south_china_sea_inset(self, p: QPainter, tok) -> None:
        iw, ih = 52.0, 68.0
        ix = self.width() - iw - 14.0
        iy = self.height() - ih - 14.0
        if ix < 100.0 or iy < 80.0:
            return
        box = QRectF(ix, iy, iw, ih)
        p.fillRect(box, QColor(tok.list_bg))
        p.setPen(QPen(QColor(tok.border_control), 1.0))
        p.drawRect(box)

        # Stylized Taiwan + Hainan corner hints & nine-dash arc
        dash_pen = QPen(QColor(tok.text_muted), 1.2)
        dash_pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(dash_pen)
        arc = QPainterPath()
        arc.moveTo(ix + iw * 0.22, iy + ih * 0.34)
        arc.cubicTo(ix + iw * 0.20, iy + ih * 0.86, ix + iw * 0.72, iy + ih * 0.90, ix + iw * 0.80, iy + ih * 0.22)
        p.drawPath(arc)

        p.setFont(QFont("Microsoft YaHei UI", 7))
        p.setPen(QColor(tok.text_muted))
        p.drawText(QRectF(ix, iy + ih - 15, iw, 14), Qt.AlignmentFlag.AlignCenter, "南海诸岛")


_UNRESOLVED_REGIONAL_COVER = object()


class _RegionalSpeciesModel(QAbstractListModel):
    """Lightweight virtualized species card model for the active regional scope (zero-stat + async covers)."""

    def __init__(self, parent: QWidget | None = None, thumbnail_dir=None) -> None:
        super().__init__(parent)
        self._thumbnail_dir = thumbnail_dir
        self._cards: list[FieldGuideSpeciesCard] = []
        self._resolved_covers: list[object] = []
        self._icon_cache: OrderedDict[tuple, QIcon] = OrderedDict()
        self._theme_sig: tuple[str, str] = ("", "")
        self.cover_loader = AsyncSpeciesCoverLoader(self, max_cache=320, max_threads=3)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._cards)

    def set_cards(self, cards: list[FieldGuideSpeciesCard]) -> None:
        tok = get_active_theme()
        sig = (tok.skin, tok.mode)
        if sig != self._theme_sig:
            self._icon_cache.clear()
            self._theme_sig = sig
        self.cover_loader.reset_generation(clear_cache=False)
        self.beginResetModel()
        self._cards = list(cards)
        self._resolved_covers = [_UNRESOLVED_REGIONAL_COVER] * len(self._cards)
        self.endResetModel()

    def clear_cache(self) -> None:
        self._icon_cache.clear()
        self._resolved_covers = [_UNRESOLVED_REGIONAL_COVER] * len(self._cards)
        self.cover_loader.reset_generation(clear_cache=True)

    def _resolve_cover_once(self, row: int, card: FieldGuideSpeciesCard) -> str | None:
        cached = self._resolved_covers[row]
        if cached is not _UNRESOLVED_REGIONAL_COVER:
            return cached  # type: ignore[return-value]
        cover_path = None
        if card.cover_crop is not None and card.cover_file_path:
            from pathlib import Path

            orig_p = Path(card.cover_file_path)
            if orig_p.is_file():
                cover_path = orig_p
        if cover_path is None:
            cover_path = resolve_best_preview_path(
                card.cover_thumbnail_path,
                card.cover_file_path,
                thumbnail_dir=self._thumbnail_dir,
            )
        res = str(cover_path) if cover_path is not None else None
        self._resolved_covers[row] = res
        return res

    def fast_card_spec(self, row: int) -> tuple[FieldGuideSpeciesCard, str | None, AsyncSpeciesCoverLoader] | None:
        if not (0 <= row < len(self._cards)):
            return None
        card = self._cards[row]
        return (card, self._resolve_cover_once(row, card), self.cover_loader)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        row = index.row()
        if not index.isValid() or not (0 <= row < len(self._cards)):
            return None
        card = self._cards[row]
        if role == Qt.ItemDataRole.UserRole:
            return card.common_name_cn
        if role == Qt.ItemDataRole.DisplayRole:
            return ""
        if role == Qt.ItemDataRole.DecorationRole:
            cover = self._resolve_cover_once(row, card)
            tok = get_active_theme()
            ckey = (tok.skin, tok.mode, cover, card.cover_crop, card.photo_count, card.common_name_cn, card.family_cn)
            cached = self._icon_cache.get(ckey)
            if cached is not None:
                self._icon_cache.move_to_end(ckey)
                return cached
            pix = render_species_guide_pixmap(
                cover,
                width=178,
                height=168,
                is_lit=True,
                photo_count=card.photo_count,
                species_cn=card.common_name_cn,
                scientific_name=card.scientific_name,
                family_cn=card.family_cn,
                cover_crop=card.cover_crop,
            )
            icon = QIcon(pix)
            self._icon_cache[ckey] = icon
            while len(self._icon_cache) > 120:
                self._icon_cache.popitem(last=False)
            return icon
        if role == Qt.ItemDataRole.ToolTipRole:
            first_seen = f"\n该区首见：{card.first_seen_date}" if card.first_seen_date else ""
            if card.photo_count > 0:
                rec_line = f"该地区收录：{card.photo_count} 张照片{first_seen}"
            else:
                rec_line = f"该地区来源：观鸟记录清单{first_seen}"
            return (
                f"{card.common_name_cn} ({card.scientific_name})\n"
                f"分类：{card.order_cn} > {card.family_cn}\n"
                f"{rec_line}\n"
                f"双击在图库查看该鸟种照片"
            )
        return None


class RegionalBirdStatsView(QWidget):
    """BirdReport-inspired China -> Province -> Prefecture/City regional statistics & lit-species explorer."""

    species_selected = Signal(str)
    cover_picker_requested = Signal(str)

    def __init__(self, catalog: CatalogService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self._stats: RegionalBirdStats | None = None
        self._year_filter: int | None = None
        self._source_mode: str = "all"
        self._current_province: str = ""
        self._current_city: str = ""
        self._updating_ui = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # ---- Top Bar: BirdReport-style "地区记录统计" + Breadcrumb + Year Filter ----
        top_card = QFrame()
        top_card.setObjectName("InspectorCard")
        top_l = QHBoxLayout(top_card)
        top_l.setContentsMargins(14, 9, 14, 9)
        top_l.setSpacing(10)

        bar_accent = QFrame()
        bar_accent.setFixedSize(4, 18)
        bar_accent.setObjectName("PrimaryAccentPill")
        top_l.addWidget(bar_accent)

        lbl_sec = QLabel("地区记录统计")
        lbl_sec.setObjectName("CardTitle")
        top_l.addWidget(lbl_sec)

        # Interactive Breadcrumb: 全国 > 福建省 > 福州市
        self.btn_crumb_china = QPushButton("全国")
        self.btn_crumb_china.setObjectName("CompactActionBtn")
        self.btn_crumb_china.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_crumb_china.clicked.connect(self.go_to_china)
        top_l.addWidget(self.btn_crumb_china)

        self.lbl_sep_prov = QLabel("›")
        self.lbl_sep_prov.setObjectName("MutedHintLabel")
        self.lbl_sep_prov.setVisible(False)
        top_l.addWidget(self.lbl_sep_prov)

        self.btn_crumb_prov = QPushButton("")
        self.btn_crumb_prov.setObjectName("CompactActionBtn")
        self.btn_crumb_prov.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_crumb_prov.setVisible(False)
        self.btn_crumb_prov.clicked.connect(self._on_crumb_prov_clicked)
        top_l.addWidget(self.btn_crumb_prov)

        self.lbl_sep_city = QLabel("›")
        self.lbl_sep_city.setObjectName("MutedHintLabel")
        self.lbl_sep_city.setVisible(False)
        top_l.addWidget(self.lbl_sep_city)

        self.lbl_crumb_city = QLabel("")
        self.lbl_crumb_city.setObjectName("AccentSecondaryLabel")
        self.lbl_crumb_city.setVisible(False)
        top_l.addWidget(self.lbl_crumb_city)

        top_l.addStretch(1)

        from bird_gallery.gui.motion_preview_18 import RadialCompletionRingWidget

        self.region_completion_ring = RadialCompletionRingWidget(diameter=44, parent=top_card)
        self.region_completion_ring.setToolTip("当前地区鸟种名录点亮完成度")
        top_l.addWidget(self.region_completion_ring)

        self.lbl_region_kpi = QLabel("已点亮 0 / 34 省 · 0 地市 · 0 种鸟")
        self.lbl_region_kpi.setObjectName("SecondaryBodyLabel")
        top_l.addWidget(self.lbl_region_kpi)

        lbl_src = QLabel("来源")
        lbl_src.setObjectName("MutedHintLabel")
        top_l.addWidget(lbl_src)

        self.combo_source = QComboBox()
        self.combo_source.setMinimumWidth(104)
        self.combo_source.addItem("全部记录", "all")
        self.combo_source.addItem("仅照片", "photos")
        self.combo_source.addItem("仅观鸟清单", "checklists")
        self.combo_source.currentIndexChanged.connect(self._on_source_changed)
        top_l.addWidget(self.combo_source)

        lbl_yr = QLabel("年份")
        lbl_yr.setObjectName("MutedHintLabel")
        top_l.addWidget(lbl_yr)

        self.combo_year = QComboBox()
        self.combo_year.setMinimumWidth(98)
        self.combo_year.addItem("全部年份", None)
        self.combo_year.currentIndexChanged.connect(self._on_year_changed)
        top_l.addWidget(self.combo_year)

        root.addWidget(top_card)

        # ---- Main Vertical Splitter: Upper (Map + Ranking Table) | Lower (Regional Lit Species Cards) ----
        v_split = QSplitter(Qt.Orientation.Vertical)
        v_split.setChildrenCollapsible(False)

        # Upper H-Splitter: Left 2/3 Vector Choropleth Map + Right 1/3 Ranking Table
        upper_split = QSplitter(Qt.Orientation.Horizontal)
        upper_split.setChildrenCollapsible(False)

        map_card = QFrame()
        map_card.setObjectName("InspectorCard")
        map_lay = QVBoxLayout(map_card)
        map_lay.setContentsMargins(6, 6, 6, 6)
        self.map_widget = ChinaAdminMapWidget(self)
        self.map_widget.province_clicked.connect(self.drill_to_province)
        self.map_widget.city_clicked.connect(self.select_city)
        self.map_widget.back_to_china_requested.connect(self.go_to_china)
        map_lay.addWidget(self.map_widget, 1)
        upper_split.addWidget(map_card)

        table_card = QFrame()
        table_card.setObjectName("InspectorCard")
        tbl_lay = QVBoxLayout(table_card)
        tbl_lay.setContentsMargins(10, 10, 10, 10)
        tbl_lay.setSpacing(6)

        tbl_hdr = QHBoxLayout()
        self.lbl_table_title = QLabel("省级鸟种排行（点击下钻）")
        self.lbl_table_title.setObjectName("CardSectionTitle")
        self.lbl_table_hint = QLabel("共 0 省")
        self.lbl_table_hint.setObjectName("MutedHintLabel")
        tbl_hdr.addWidget(self.lbl_table_title)
        tbl_hdr.addStretch(1)
        tbl_hdr.addWidget(self.lbl_table_hint)
        tbl_lay.addLayout(tbl_hdr)

        self.tbl_regions = QTableWidget(0, 4)
        self.tbl_regions.setHorizontalHeaderLabels(["序号", "地区", "鸟种数", "清单/照片"])
        configure_modern_table(
            self.tbl_regions,
            column_types=("number", "text", "number", "number"),
            initial_widths=(48, 142, 64, 90),
            fixed_columns={0: 48},
            stretch_last=True,
            row_height=30,
        )
        self.tbl_regions.cellClicked.connect(self._on_table_row_clicked)
        tbl_lay.addWidget(self.tbl_regions, 1)
        upper_split.addWidget(table_card)

        upper_split.setSizes([600, 400])
        v_split.addWidget(upper_split)

        # Lower Panel: Lit Species Cards for Currently Selected Scope (National / Province / City)
        sp_card = QFrame()
        sp_card.setObjectName("InspectorCard")
        sp_lay = QVBoxLayout(sp_card)
        sp_lay.setContentsMargins(12, 10, 12, 8)
        sp_lay.setSpacing(6)

        sp_hdr = QHBoxLayout()
        self.lbl_species_title = QLabel("全国已点亮鸟种")
        self.lbl_species_title.setObjectName("CardSectionTitle")
        self.lbl_species_meta = QLabel("")
        self.lbl_species_meta.setObjectName("MutedHintLabel")
        sp_hdr.addWidget(self.lbl_species_title)
        sp_hdr.addStretch(1)
        sp_hdr.addWidget(self.lbl_species_meta)
        sp_lay.addLayout(sp_hdr)

        self._species_model = _RegionalSpeciesModel(self, thumbnail_dir=self.catalog.config.thumbnail_dir)
        self.species_grid = QListView()
        self.species_grid.setObjectName("FieldGuideGrid")
        self.species_grid.setModel(self._species_model)
        self.species_grid.setViewMode(QListView.ViewMode.IconMode)
        self.species_grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.species_grid.setMovement(QListView.Movement.Static)
        self.species_grid.setUniformItemSizes(True)
        self.species_grid.setIconSize(QSize(178, 168))
        self.species_grid.setGridSize(QSize(190, 180))
        self.species_grid.setSpacing(0)
        self.species_grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.species_grid.verticalScrollBar().setSingleStep(36)
        self.species_grid.verticalScrollBar().valueChanged.connect(self._sync_visible_species_window)
        self._species_model.cover_loader.rows_ready.connect(self._on_species_covers_ready)
        self._responsive_species_grid = ResponsiveGridLayoutController(
            self.species_grid,
            ideal_card_w=178,
            min_card_w=154,
            max_card_w=220,
            aspect_h_over_w=0.944,
            cell_pad=12,
            on_layout_changed=self._sync_visible_species_window,
        )
        self._ripple_delegate = RippleGridDelegate(self.species_grid)
        self.species_grid.setItemDelegate(self._ripple_delegate)
        self.species_grid.doubleClicked.connect(self._on_species_double_clicked)
        self.species_grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.species_grid.customContextMenuRequested.connect(self._on_species_context_menu)
        sp_lay.addWidget(self.species_grid, 1)

        v_split.addWidget(sp_card)
        v_split.setSizes([410, 230])
        root.addWidget(v_split, 1)

    # ---------------- Navigation & Refresh ----------------

    def _sync_visible_species_window(self) -> None:
        vp = self.species_grid.viewport()
        if vp is None:
            return
        grid_sz = self.species_grid.gridSize()
        cell_w = max(1, grid_sz.width())
        cell_h = max(1, grid_sz.height())
        cols = max(1, vp.width() // cell_w)
        scroll_y = self.species_grid.verticalScrollBar().value()
        first_row = max(0, (scroll_y // cell_h) * cols - cols * 3)
        vis_rows = (vp.height() // cell_h + 4) * cols
        self._species_model.cover_loader.set_visible_row_range(first_row, first_row + vis_rows + cols * 3)

    def _on_species_covers_ready(self, rows: set[int]) -> None:
        vp = self.species_grid.viewport()
        if vp is None or not rows:
            return
        vp_rect = vp.rect()
        total = self._species_model.rowCount()
        dirty = None
        for r in rows:
            if 0 <= r < total:
                rect = self.species_grid.visualRect(self._species_model.index(r, 0))
                if rect.isValid() and rect.intersects(vp_rect):
                    dirty = rect if dirty is None else dirty.united(rect)
        if dirty is not None:
            vp.update(dirty)

    def refresh(self) -> None:
        """Rebuild statistics from SQLite and repaint map, ranking table, and species grid."""
        self._stats = build_regional_bird_stats(
            self.catalog.db,
            self.catalog.taxonomy,
            year=self._year_filter,
            source_mode=self._source_mode,
        )
        # Sync year dropdown items without re-triggering signal
        self._updating_ui = True
        prev_yr = self._year_filter
        self.combo_year.clear()
        self.combo_year.addItem("全部年份", None)
        for y in self._stats.available_years:
            self.combo_year.addItem(f"{y} 年", y)
        idx = self.combo_year.findData(prev_yr)
        if idx >= 0:
            self.combo_year.setCurrentIndex(idx)
            self._updating_ui = False
        else:
            self.combo_year.setCurrentIndex(0)
            self._updating_ui = False
            if self._year_filter is not None:
                self._year_filter = None
                self._stats = build_regional_bird_stats(
                    self.catalog.db,
                    self.catalog.taxonomy,
                    year=None,
                    source_mode=self._source_mode,
                )

        self._render_current_level()

    def invalidate_cache(self) -> None:
        self._species_model.clear_cache()

    def _on_source_changed(self) -> None:
        if self._updating_ui:
            return
        self._source_mode = str(self.combo_source.currentData() or "all")
        self.refresh()

    def _on_year_changed(self) -> None:
        if self._updating_ui:
            return
        self._year_filter = self.combo_year.currentData()
        self.refresh()

    def go_to_china(self) -> None:
        self._current_province = ""
        self._current_city = ""
        self._render_current_level()

    def drill_to_province(self, province_canon: str) -> None:
        if not province_canon:
            return
        self._current_province = province_canon
        self._current_city = ""
        self._render_current_level()

    def _on_crumb_prov_clicked(self) -> None:
        if self._current_province:
            self._current_city = ""
            self._render_current_level()

    def select_city(self, city_key: str) -> None:
        if not self._current_province:
            return
        # Toggle off if clicking the same city again
        if city_key and city_key == self._current_city:
            self._current_city = ""
        else:
            self._current_city = city_key
        self._render_current_level()

    def _render_current_level(self) -> None:
        if self._stats is None:
            return
        st = self._stats

        # Update top KPI summary
        self.lbl_region_kpi.setText(
            f"已点亮 {st.lit_province_count} / 34 省 · {st.lit_city_count} 地市 · {st.national.species_count} 种鸟"
        )

        # Update Breadcrumb
        in_prov = bool(self._current_province)
        in_city = bool(self._current_province and self._current_city)
        self.lbl_sep_prov.setVisible(in_prov)
        self.btn_crumb_prov.setVisible(in_prov)
        if in_prov:
            self.btn_crumb_prov.setText(format_province_display_name(self._current_province))
        self.lbl_sep_city.setVisible(in_city)
        self.lbl_crumb_city.setVisible(in_city)
        if in_city:
            city_disp = "未分地市" if self._current_city == "__uncategorized__" else self._current_city
            self.lbl_crumb_city.setText(city_disp)

        if not in_prov:
            # ---- Level 1: China National Map ----
            counts = st.province_species_counts()
            tips: dict[str, str] = {}
            for p_canon, p_sum in st.provinces.items():
                ref_part = (
                    f"（占本省名录 {p_sum.species_count / p_sum.reference_species_count * 100:.1f}%）"
                    if p_sum.reference_species_count > 0
                    else ""
                )
                detail_parts: list[str] = []
                if p_sum.checklist_count > 0:
                    detail_parts.append(f"观鸟清单：{p_sum.checklist_count} 份")
                if p_sum.photo_count > 0:
                    detail_parts.append(f"归档照片：{p_sum.photo_count} 张")
                detail_parts.append(f"观鸟点：{p_sum.spot_count} 处")
                tips[p_canon] = (
                    f"{p_sum.display_name}\n"
                    f"已记录鸟种：{p_sum.species_count} 种{ref_part}\n"
                    f"{' · '.join(detail_parts)}\n"
                    f"点击下钻查看地市级分布"
                )
            self.map_widget.set_china_level(counts, tips)

            # Right table: Province ranking
            ranked_provs = sorted(
                st.provinces.values(),
                key=lambda x: (-x.species_count, -(x.checklist_count + x.photo_count), x.display_name),
            )
            self.lbl_table_title.setText("省级鸟种排行（点击下钻）")
            self.lbl_table_hint.setText(f"已点亮 {len(ranked_provs)} / 34 省")
            self._populate_ranking_table(
                [(p.region_key, p.display_name, p.species_count, p.checklist_count, p.photo_count) for p in ranked_provs],
                selected_key="",
            )

            # Bottom species grid: National
            self._update_species_panel(st.national)
            return

        # ---- Level 2 / 3: Province Map & City/District Ranking ----
        prov_canon = self._current_province
        prov_disp = format_province_display_name(prov_canon)
        city_map = st.cities_by_province.get(prov_canon, {})
        city_counts = st.city_species_counts(prov_canon)
        city_tips: dict[str, str] = {}
        for c_key, c_sum in city_map.items():
            if c_key == "__uncategorized__":
                continue
            detail_parts = []
            if c_sum.checklist_count > 0:
                detail_parts.append(f"观鸟清单：{c_sum.checklist_count} 份")
            if c_sum.photo_count > 0:
                detail_parts.append(f"归档照片：{c_sum.photo_count} 张")
            detail_parts.append(f"观鸟点：{c_sum.spot_count} 处")
            city_tips[c_key] = (
                f"{prov_disp} · {c_sum.display_name}\n"
                f"已记录鸟种：{c_sum.species_count} 种\n"
                f"{' · '.join(detail_parts)}\n"
                f"点击查看该地区鸟种详情"
            )
        self.map_widget.set_province_level(
            prov_canon,
            city_counts,
            city_tips,
            selected_city=self._current_city,
        )

        ranked_cities = sorted(
            city_map.values(),
            key=lambda x: (
                x.region_key == "__uncategorized__",
                -x.species_count,
                -(x.checklist_count + x.photo_count),
                x.display_name,
            ),
        )
        self.lbl_table_title.setText(f"{prov_disp} · 地区排行（点击筛选）")
        self.lbl_table_hint.setText(f"共 {len(ranked_cities)} 个地区")
        self._populate_ranking_table(
            [(c.region_key, c.display_name, c.species_count, c.checklist_count, c.photo_count) for c in ranked_cities],
            selected_key=self._current_city,
        )

        # Bottom species grid: Selected City or Whole Province
        if self._current_city:
            city_sum = city_map.get(self._current_city)
            if city_sum is not None:
                self._update_species_panel(city_sum, prefix=f"{prov_disp} · ")
            else:
                empty_city = RegionStatSummary(
                    region_key=self._current_city,
                    display_name=self._current_city,
                    species_count=0,
                    photo_count=0,
                    spot_count=0,
                    visit_days=0,
                )
                self._update_species_panel(empty_city, prefix=f"{prov_disp} · ")
        else:
            prov_sum = st.provinces.get(prov_canon)
            if prov_sum is not None:
                self._update_species_panel(prov_sum)
            else:
                empty_prov = RegionStatSummary(
                    region_key=prov_canon,
                    display_name=prov_disp,
                    species_count=0,
                    photo_count=0,
                    spot_count=0,
                    visit_days=0,
                )
                self._update_species_panel(empty_prov)

    def _populate_ranking_table(
        self,
        rows: list[tuple[str, str, int, int, int]],
        *,
        selected_key: str,
    ) -> None:
        self.tbl_regions.setRowCount(len(rows))
        sel_row = -1
        for idx, (rkey, disp, sp_cnt, cl_cnt, ph_cnt) in enumerate(rows):
            if rkey == selected_key and selected_key:
                sel_row = idx
            it_rank = SortableTableWidgetItem(str(idx + 1), sort_type="number", sort_value=idx + 1)
            it_rank.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_rank.setData(Qt.ItemDataRole.UserRole, rkey)

            it_name = SortableTableWidgetItem(disp, sort_type="text", sort_value=disp)
            it_name.setData(Qt.ItemDataRole.UserRole, rkey)
            it_name.setToolTip(f"{disp} · {sp_cnt} 种鸟 · {cl_cnt} 份清单 · {ph_cnt} 张照片")

            it_sp = SortableTableWidgetItem(str(sp_cnt), sort_type="number", sort_value=sp_cnt)
            it_sp.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            if cl_cnt > 0 and ph_cnt > 0:
                rec_txt = f"{cl_cnt}单/{ph_cnt}照"
            elif cl_cnt > 0:
                rec_txt = f"{cl_cnt}单"
            else:
                rec_txt = f"{ph_cnt}照"
            it_rec = SortableTableWidgetItem(rec_txt, sort_type="number", sort_value=cl_cnt + ph_cnt)
            it_rec.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_rec.setToolTip(f"观鸟清单：{cl_cnt} 份\n归档照片：{ph_cnt} 张")

            self.tbl_regions.setItem(idx, 0, it_rank)
            self.tbl_regions.setItem(idx, 1, it_name)
            self.tbl_regions.setItem(idx, 2, it_sp)
            self.tbl_regions.setItem(idx, 3, it_rec)

        if sel_row >= 0:
            self.tbl_regions.selectRow(sel_row)
        else:
            self.tbl_regions.clearSelection()

    def _on_table_row_clicked(self, row: int, _col: int) -> None:
        it = self.tbl_regions.item(row, 1)
        if it is None:
            return
        rkey = str(it.data(Qt.ItemDataRole.UserRole) or "")
        if not rkey:
            return
        if not self._current_province:
            self.drill_to_province(rkey)
        else:
            self.select_city(rkey)

    def _update_species_panel(self, summary: RegionStatSummary, *, prefix: str = "") -> None:
        title = f"{prefix}{summary.display_name} · 已点亮鸟种"
        self.lbl_species_title.setText(title)
        ref_str = ""
        if summary.reference_species_count > 0:
            pct = (summary.species_count / summary.reference_species_count) * 100.0
            ref_str = f" / {summary.reference_species_count} 种名录 ({pct:.1f}%)"
            self.region_completion_ring.set_progress(summary.species_count / float(summary.reference_species_count))
        else:
            ref_den = max(1, len(self._stats.provinces) if self._stats is not None else 34)
            self.region_completion_ring.set_progress(min(1.0, summary.species_count / float(max(50, ref_den * 12))))
        parts = [f"共 {summary.species_count} 种{ref_str}"]
        if summary.checklist_count > 0:
            parts.append(f"{summary.checklist_count} 份清单")
        if summary.photo_count > 0:
            parts.append(f"{summary.photo_count} 张鸟片")
        parts.append(f"{summary.spot_count} 处观鸟点")
        self.lbl_species_meta.setText(f"{' · '.join(parts)}（双击鸟种查看照片）")
        self._species_model.set_cards(summary.species_cards)
        if summary.species_cards:
            self._ripple_delegate.trigger_ripple()

    def _on_species_double_clicked(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        sp_cn = str(index.data(Qt.ItemDataRole.UserRole) or "")
        if sp_cn:
            self.species_selected.emit(sp_cn)

    def _on_species_context_menu(self, pos: QPoint) -> None:
        idx = self.species_grid.indexAt(pos)
        if not idx.isValid():
            return
        sp_cn = str(idx.data(Qt.ItemDataRole.UserRole) or "")
        if not sp_cn:
            return
        menu = QMenu(self)
        act_view = QAction(f"🔍 查看「{sp_cn}」的所有照片", self)
        act_view.triggered.connect(lambda: self.species_selected.emit(sp_cn))
        menu.addAction(act_view)
        act_cover = QAction(f"🖼️ 更换「{sp_cn}」图鉴封面...", self)
        act_cover.triggered.connect(lambda: self.cover_picker_requested.emit(sp_cn))
        menu.addAction(act_cover)
        menu.exec(self.species_grid.viewport().mapToGlobal(pos))
