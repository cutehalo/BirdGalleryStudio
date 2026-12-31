"""Bird taxonomy mapping (11,000+ global species & 1,400+ China species) with Pinyin-initials fuzzy search."""

from __future__ import annotations

import csv
import gzip
import json
import marshal
import re
import sys
from dataclasses import dataclass
from pathlib import Path

_TAXONOMY_CACHE_MAGIC = b"BGT1"

TAXONOMY_STANDARD_AVILIST = "avilist"
TAXONOMY_STANDARD_ZHENG4 = "zheng4"
TAXONOMY_STANDARD_SETTING_KEY = "taxonomy_display_standard"

_PLATFORM_BUNDLE_CACHE: tuple[dict[str, dict[str, str]], dict[str, str], dict[str, str]] | None = None
_AVILIST_PINYIN_CACHE: dict[str, tuple[str, str]] = {}


def normalize_taxonomy_standard(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if raw in (TAXONOMY_STANDARD_ZHENG4, "z4", "birdreport", "cn4"):
        return TAXONOMY_STANDARD_ZHENG4
    return TAXONOMY_STANDARD_AVILIST


def _load_platform_taxonomy_bundle() -> tuple[dict[str, dict[str, str]], dict[str, str], dict[str, str]]:
    """Lazily load `(species_map, z4_alias_sci, z4_alias_cn)` from bundled platform_taxonomy_map.json.gz."""
    global _PLATFORM_BUNDLE_CACHE
    if _PLATFORM_BUNDLE_CACHE is not None:
        return _PLATFORM_BUNDLE_CACHE
    sp_map: dict[str, dict[str, str]] = {}
    sci_map: dict[str, str] = {}
    cn_map: dict[str, str] = {}
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "data" / "platform_taxonomy_map.json.gz")
    candidates.append(Path(__file__).resolve().parents[2] / "data" / "platform_taxonomy_map.json.gz")
    for cand in candidates:
        if cand.is_file():
            try:
                with gzip.open(cand, "rb") as gz:
                    raw = json.loads(gz.read().decode("utf-8"))
                if isinstance(raw, dict):
                    sp_raw = raw.get("species")
                    if isinstance(sp_raw, dict):
                        sp_map = {str(k).strip().lower(): v for k, v in sp_raw.items() if isinstance(v, dict)}
                    s_raw = raw.get("z4_alias_sci")
                    if isinstance(s_raw, dict):
                        sci_map = {str(k).strip().lower(): str(v).strip().lower() for k, v in s_raw.items() if k and v}
                    c_raw = raw.get("z4_alias_cn")
                    if isinstance(c_raw, dict):
                        cn_map = {str(k).strip(): str(v).strip().lower() for k, v in c_raw.items() if k and v}
            except Exception:
                pass
            break
    _PLATFORM_BUNDLE_CACHE = (sp_map, sci_map, cn_map)
    return _PLATFORM_BUNDLE_CACHE


def _load_z4_aliases() -> tuple[dict[str, str], dict[str, str]]:
    _sp, sci_map, cn_map = _load_platform_taxonomy_bundle()
    return sci_map, cn_map

_RARE_BIRD_SYLLABLES: dict[str, str] = {
    "䴙": "pi", "䴘": "ti", "䴕": "lie", "䴓": "shi", "䳭": "ji", "䳍": "gong",
    "鸻": "heng", "鹀": "wu", "鹨": "liu", "鹎": "bei", "鳽": "yan", "鸺": "xiu",
    "鹠": "liu", "鸮": "xiao", "鵟": "kuang", "鹞": "yao", "鹫": "jiu", "鹬": "yu",
    "鹱": "hu", "鹲": "meng", "鲣": "jian", "鸬": "lu", "鹚": "ci", "鹮": "huan",
    "鸨": "bao", "鹑": "chun", "雉": "zhi", "鹇": "xian", "鸠": "jiu", "鴗": "li",
    "鵙": "ju", "鹩": "liao", "鹛": "mei", "鸲": "qu", "鸫": "dong", "鹟": "weng",
    "鹡": "ji", "鸰": "ling", "椋": "liang", "鳾": "shi", "鷉": "ti", "塚": "zhong",
}

# Mainland China BirdReport (Zheng Guangmei 4th Ed.) <-> IOC/eBird synonym mappings
BIRDREPORT_SYNONYM_TO_SCI: dict[str, str] = {
    "黄斑苇鳽": "botaurus sinensis",
    "须浮鸥": "chlidonias hybrida",
    "雉鸡": "phasianus colchicus",
    "ixobrychus sinensis": "botaurus sinensis",
    "ixobrychus cinnamomeus": "botaurus cinnamomeus",
    "ixobrychus eurhythmus": "botaurus eurhythmus",
    "ixobrychus flavicollis": "botaurus flavicollis",
    "ixobrychus minutus": "botaurus minutus",
    "白额燕尾": "enicurus sinensis",
    "东亚石䳭": "saxicola stejnegeri",
    "小鸊鷉": "tachybaptus ruficollis",
    "凤头鸊鷉": "podiceps cristatus",
    "黑颈鸊鷉": "podiceps nigricollis",
    "角鸊鷉": "podiceps auritus",
    "赤颈鸊鷉": "podiceps grisegena",
}


def compute_pinyin_fields(name_cn: str) -> tuple[str, str]:
    """Compute (pinyin_initials, pinyin_full) at runtime when loading custom CSV entries."""
    if not name_cn:
        return "", ""
    cleaned = re.sub(r"[^\u3400-\u9fff]", "", name_cn)
    if not cleaned:
        return "", ""
    try:
        from pypinyin import Style, lazy_pinyin
    except ImportError:
        return "", ""

    syllables: list[str] = []
    for ch in cleaned:
        if ch in _RARE_BIRD_SYLLABLES:
            syllables.append(_RARE_BIRD_SYLLABLES[ch])
        elif ch == "长":
            syllables.append("chang")
        elif ch == "重":
            syllables.append("chong")
        elif ch == "奇":
            syllables.append("qi")
        elif ch == "雀":
            syllables.append("que")
        else:
            py = lazy_pinyin(ch, style=Style.NORMAL, errors="ignore")
            if py and py[0]:
                syllables.append(py[0].lower().replace("ü", "v"))

    return "".join(s[0] for s in syllables if s), "".join(syllables)


def _is_subsequence(needle: str, haystack: str) -> bool:
    """Return True if all characters of `needle` appear in order inside `haystack`."""
    if not needle or len(needle) > len(haystack):
        return False
    it = iter(haystack)
    return all(ch in it for ch in needle)


@dataclass(slots=True, frozen=True)
class TaxonEntry:
    scientific_name: str
    common_name_cn: str
    common_name_en: str = ""
    order_name: str = ""
    order_cn: str = ""
    family_name: str = ""
    family_cn: str = ""
    pinyin_initials: str = ""
    pinyin_full: str = ""
    in_china: bool = True


def _default_taxonomy_path() -> Path:
    if getattr(sys, "frozen", False):
        beside_exe = Path(sys.executable).resolve().parent / "data" / "taxonomy_cn.csv"
        if beside_exe.exists():
            return beside_exe
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "data" / "taxonomy_cn.csv"
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parents[2] / "data" / "taxonomy_cn.csv"


class TaxonomyMapper:
    """Fast lookup & Pinyin-initials fuzzy search engine across 11,000+ bird species (AviList & Zheng 4th dual-display)."""

    def __init__(
        self,
        csv_path: str | Path | None = None,
        *,
        display_standard: str = TAXONOMY_STANDARD_AVILIST,
    ) -> None:
        self._display_standard: str = normalize_taxonomy_standard(display_standard)
        self._base_by_scientific: dict[str, TaxonEntry] = {}
        self._by_scientific: dict[str, TaxonEntry] = {}
        self._by_cn: dict[str, TaxonEntry] = {}
        self._alias_sci_to_active: dict[str, str] = {}
        self._alias_cn_to_active: dict[str, str] = {}
        self._active_key_to_all_cns: dict[str, list[str]] = {}

        default_path = _default_taxonomy_path()
        if default_path.exists():
            self.load_csv(default_path, _rebuild=False)

        if csv_path is not None:
            self.load_csv(Path(csv_path), _rebuild=False)

        self._rebuild_active_index()

    @property
    def display_standard(self) -> str:
        return self._display_standard

    def set_display_standard(self, standard: str) -> None:
        """Switch active display taxonomy between `'avilist'` (default) and `'zheng4'` in <2ms."""
        norm = normalize_taxonomy_standard(standard)
        if norm == self._display_standard and self._by_scientific:
            return
        self._display_standard = norm
        self._rebuild_active_index()

    def _ensure_internal_state(self) -> None:
        """Lazily initialize internal dicts for instances created via `__new__`."""
        if not hasattr(self, "_display_standard"):
            self._display_standard = TAXONOMY_STANDARD_AVILIST
        if not hasattr(self, "_base_by_scientific"):
            self._base_by_scientific = {}
        if not hasattr(self, "_by_scientific"):
            self._by_scientific = {}
        if not hasattr(self, "_by_cn"):
            self._by_cn = {}
        if not hasattr(self, "_alias_sci_to_active"):
            self._alias_sci_to_active = {}
        if not hasattr(self, "_alias_cn_to_active"):
            self._alias_cn_to_active = {}
        if not hasattr(self, "_active_key_to_all_cns"):
            self._active_key_to_all_cns = {}

    def _rebuild_active_index(self) -> None:
        self._ensure_internal_state()
        sp_map, z4_sci_aliases, z4_cn_aliases = _load_platform_taxonomy_bundle()
        use_avilist = self._display_standard == TAXONOMY_STANDARD_AVILIST

        by_sci: dict[str, TaxonEntry] = {}
        by_cn: dict[str, TaxonEntry] = {}
        alias_sci: dict[str, str] = {}
        alias_cn: dict[str, str] = {}
        all_cns_by_active: dict[str, list[str]] = {}
        base_key_to_active_key: dict[str, str] = {}

        # Track claimed China CN/SCI names so AviList lumps (e.g. 海南画眉 -> 画眉) never drop 1,508 -> 1,507
        claimed_china_cn: set[str] = set()
        claimed_china_sci: set[str] = set()
        if use_avilist:
            # Reserve canonical primary names first where base entry itself is NOT a split target
            for b_key, base in self._base_by_scientific.items():
                if base.in_china:
                    rec = sp_map.get(b_key)
                    if rec is not None:
                        s_low = self.normalize_scientific(str(rec.get("s") or ""))
                        a_cn = str(rec.get("a") or "").strip()
                        if s_low == b_key and a_cn == base.common_name_cn:
                            claimed_china_cn.add(a_cn)
                            claimed_china_sci.add(b_key)

        for base_key, base in self._base_by_scientific.items():
            entry = base
            active_key = base_key
            if use_avilist and base.in_china:
                rec = sp_map.get(base_key)
                if rec is not None:
                    cand_cn = str(rec.get("a") or "").strip() or base.common_name_cn
                    cand_sci = str(rec.get("s") or "").strip() or base.scientific_name
                    cand_en = str(rec.get("e") or "").strip() or base.common_name_en
                    cand_key = self.normalize_scientific(cand_sci)

                    # Preserve distinctness of all 1,508 China entries if AviList lumps two Zheng 4th species
                    if cand_cn != base.common_name_cn and cand_cn in claimed_china_cn:
                        cand_cn = base.common_name_cn
                    if cand_key != base_key and cand_key in claimed_china_sci:
                        cand_sci = base.scientific_name
                        cand_key = base_key

                    claimed_china_cn.add(cand_cn)
                    claimed_china_sci.add(cand_key)

                    if cand_cn != base.common_name_cn or cand_sci != base.scientific_name or cand_en != base.common_name_en:
                        if cand_cn == base.common_name_cn:
                            ini, full_py = base.pinyin_initials, base.pinyin_full
                        else:
                            cached_py = _AVILIST_PINYIN_CACHE.get(cand_cn)
                            if cached_py is None:
                                cached_py = compute_pinyin_fields(cand_cn)
                                _AVILIST_PINYIN_CACHE[cand_cn] = cached_py
                            ini, full_py = cached_py
                        entry = TaxonEntry(
                            scientific_name=cand_sci,
                            common_name_cn=cand_cn,
                            common_name_en=cand_en,
                            order_name=base.order_name,
                            order_cn=base.order_cn,
                            family_name=base.family_name,
                            family_cn=base.family_cn,
                            pinyin_initials=ini,
                            pinyin_full=full_py,
                            in_china=base.in_china,
                        )
                        active_key = cand_key
                else:
                    claimed_china_cn.add(base.common_name_cn)
                    claimed_china_sci.add(base_key)

            by_sci[active_key] = entry
            base_key_to_active_key[base_key] = active_key
            if entry.common_name_cn:
                existing_cn = by_cn.get(entry.common_name_cn)
                if existing_cn is None or (entry.in_china and not existing_cn.in_china):
                    by_cn[entry.common_name_cn] = entry

            # Track bidirectional aliases between Zheng 4th and AviList for this species
            names = all_cns_by_active.setdefault(active_key, [])
            for nm in (entry.common_name_cn, base.common_name_cn):
                if nm and nm not in names:
                    names.append(nm)
            if base_key != active_key:
                alias_sci.setdefault(base_key, active_key)
            if base.common_name_cn and base.common_name_cn != entry.common_name_cn:
                alias_cn.setdefault(base.common_name_cn, active_key)

        # In Zheng 4th mode, also register AviList names/scientific names as reverse aliases so
        # any photo or checklist tagged under AviList resolves seamlessly without splitting.
        if not use_avilist:
            for b_key, rec in sp_map.items():
                act_k = base_key_to_active_key.get(b_key)
                if not act_k:
                    continue
                av_cn = str(rec.get("a") or "").strip()
                av_sci = self.normalize_scientific(str(rec.get("s") or ""))
                if av_sci and av_sci not in by_sci:
                    alias_sci.setdefault(av_sci, act_k)
                if av_cn:
                    if av_cn not in by_cn:
                        alias_cn.setdefault(av_cn, act_k)
                    names = all_cns_by_active.setdefault(act_k, [])
                    if av_cn not in names:
                        names.append(av_cn)

        # Register bundled Z4 <-> AviList / legacy alias tables pointing to the active key
        for old_sci, z4_sci in z4_sci_aliases.items():
            act_k = base_key_to_active_key.get(z4_sci)
            if act_k and old_sci not in by_sci:
                alias_sci.setdefault(old_sci, act_k)
        for old_cn, z4_sci in z4_cn_aliases.items():
            act_k = base_key_to_active_key.get(z4_sci)
            if act_k:
                if old_cn not in by_cn:
                    alias_cn.setdefault(old_cn, act_k)
                names = all_cns_by_active.setdefault(act_k, [])
                if old_cn not in names:
                    names.append(old_cn)
        # Also attach manual legacy/BirdReport Chinese synonyms so SQLite queries match historical tags
        for syn_key, syn_sci in BIRDREPORT_SYNONYM_TO_SCI.items():
            if not syn_key or syn_key.isascii():
                continue
            act_k = (
                syn_sci
                if syn_sci in by_sci
                else alias_sci.get(syn_sci) or base_key_to_active_key.get(syn_sci)
            )
            if act_k:
                if syn_key not in by_cn:
                    alias_cn.setdefault(syn_key, act_k)
                names = all_cns_by_active.setdefault(act_k, [])
                if syn_key not in names:
                    names.append(syn_key)

        self._by_scientific = by_sci
        self._by_cn = by_cn
        self._alias_sci_to_active = alias_sci
        self._alias_cn_to_active = alias_cn
        self._active_key_to_all_cns = all_cns_by_active

    def __len__(self) -> int:
        return len(self._by_scientific)

    @property
    def china_species_count(self) -> int:
        return sum(1 for e in self._by_scientific.values() if e.in_china)

    @staticmethod
    def normalize_scientific(name: str) -> str:
        """Normalize a Latin name to lowercase 'genus species'."""
        parts = name.strip().replace("_", " ").split()
        if len(parts) >= 2:
            return f"{parts[0].lower()} {parts[1].lower()}"
        return " ".join(parts).lower()

    def _try_load_binary_cache(self, csv_file: Path) -> int | None:
        """Fast-path: load precompiled marshal cache (~5ms vs ~80ms CSV parse) when mtime+size match."""
        self._ensure_internal_state()
        cache_file = csv_file.with_suffix(".cache.bin")
        if not cache_file.is_file():
            return None
        try:
            st = csv_file.stat()
            raw = cache_file.read_bytes()
            if not raw.startswith(_TAXONOMY_CACHE_MAGIC):
                return None
            payload = marshal.loads(raw[len(_TAXONOMY_CACHE_MAGIC) :])
            if not isinstance(payload, tuple) or len(payload) != 3:
                return None
            cached_size, cached_mtime_ns, rows = payload
            # Accept exact size match (also allow bundled frozen cache where mtime may shift on packaging)
            if cached_size != st.st_size:
                return None
            if not getattr(sys, "frozen", False) and cached_mtime_ns != st.st_mtime_ns:
                return None
            base_by_sci = self._base_by_scientific
            entry_cls = TaxonEntry
            for row in rows:
                key, sci, cn, en, ord_name, ord_cn, fam_name, fam_cn, ini, full_py, in_china = row
                base_by_sci[key] = entry_cls(
                    sci, cn, en, ord_name, ord_cn, fam_name, fam_cn, ini, full_py, in_china
                )
            return len(rows)
        except Exception:
            return None

    def save_binary_cache(self, csv_path: str | Path) -> Path:
        """Compile a CSV taxonomy file into a fast-loading `.cache.bin` sibling file."""
        self._ensure_internal_state()
        csv_file = Path(csv_path)
        st = csv_file.stat()
        rows = [
            (
                key,
                e.scientific_name,
                e.common_name_cn,
                e.common_name_en,
                e.order_name,
                e.order_cn,
                e.family_name,
                e.family_cn,
                e.pinyin_initials,
                e.pinyin_full,
                e.in_china,
            )
            for key, e in self._base_by_scientific.items()
        ]
        cache_file = csv_file.with_suffix(".cache.bin")
        cache_file.write_bytes(_TAXONOMY_CACHE_MAGIC + marshal.dumps((st.st_size, st.st_mtime_ns, rows), 4))
        return cache_file

    def load_csv(self, path: str | Path, *, _rebuild: bool = True) -> int:
        """Load taxonomy entries from a UTF-8 CSV file (using precompiled binary cache when fresh)."""
        self._ensure_internal_state()
        csv_file = Path(path)
        if not csv_file.exists():
            raise FileNotFoundError(f"Taxonomy CSV not found: {csv_file}")

        cached_count = self._try_load_binary_cache(csv_file)
        if cached_count is not None:
            if _rebuild:
                self._rebuild_active_index()
            return cached_count

        loaded = 0
        with csv_file.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                sci = (
                    row.get("scientific_name")
                    or row.get("latin_name")
                    or row.get("species")
                    or ""
                ).strip()
                cn = (
                    row.get("common_name_cn")
                    or row.get("chinese_name")
                    or row.get("name_cn")
                    or row.get("cn_name")
                    or ""
                ).strip()
                if not sci:
                    continue

                initials = (row.get("pinyin_initials") or "").strip().lower()
                full_py = (row.get("pinyin_full") or "").strip().lower()
                if not initials and cn:
                    initials, full_py = compute_pinyin_fields(cn)

                in_china_raw = (row.get("in_china") or "").strip()
                # Custom CSVs without an `in_china` column default to True
                in_china = True if in_china_raw == "" else (in_china_raw in ("1", "true", "True", "yes"))

                entry = TaxonEntry(
                    scientific_name=sci,
                    common_name_cn=cn,
                    common_name_en=(row.get("common_name_en") or row.get("english_name") or "").strip(),
                    order_name=(row.get("order_name") or row.get("order") or "").strip(),
                    order_cn=(row.get("order_cn") or "").strip(),
                    family_name=(row.get("family_name") or row.get("family") or "").strip(),
                    family_cn=(row.get("family_cn") or "").strip(),
                    pinyin_initials=initials,
                    pinyin_full=full_py,
                    in_china=in_china,
                )
                key = self.normalize_scientific(sci)
                self._base_by_scientific[key] = entry
                loaded += 1
        if _rebuild:
            self._rebuild_active_index()
        return loaded

    def lookup(self, scientific_name: str) -> TaxonEntry | None:
        if not scientific_name:
            return None
        norm = self.normalize_scientific(scientific_name)
        hit = self._by_scientific.get(norm)
        if hit is not None:
            return hit
        alias_k = self._alias_sci_to_active.get(norm)
        if alias_k:
            hit = self._by_scientific.get(alias_k)
            if hit is not None:
                return hit
        syn_sci = BIRDREPORT_SYNONYM_TO_SCI.get(norm)
        if syn_sci:
            hit = self._by_scientific.get(syn_sci) or self._by_scientific.get(
                self._alias_sci_to_active.get(syn_sci, "")
            )
            if hit is not None:
                return hit
        return None

    def lookup_by_cn(self, common_name_cn: str) -> TaxonEntry | None:
        if not common_name_cn:
            return None
        s = common_name_cn.strip()
        hit = self._by_cn.get(s)
        if hit is not None:
            return hit
        alias_k = self._alias_cn_to_active.get(s)
        if alias_k:
            hit = self._by_scientific.get(alias_k)
            if hit is not None:
                return hit
        syn_sci = BIRDREPORT_SYNONYM_TO_SCI.get(s)
        if syn_sci:
            hit = self._by_scientific.get(syn_sci) or self._by_scientific.get(
                self._alias_sci_to_active.get(syn_sci, "")
            )
            if hit is not None:
                return hit
        return None

    def display_name_for(self, raw_cn: str, scientific_hint: str = "") -> str:
        """Translate any stored species Chinese name to the currently active display standard (AviList or Zheng 4th)."""
        s = (raw_cn or "").strip()
        if not s:
            return ""
        entry = self.lookup_by_cn(s) or (self.lookup(scientific_hint) if scientific_hint else None)
        return entry.common_name_cn if entry is not None and entry.common_name_cn else s

    def aliases_for_cn(self, canonical_cn: str) -> tuple[str, ...]:
        """Return *canonical_cn* plus all Zheng 4th / AviList / legacy Chinese aliases for the same species."""
        s = (canonical_cn or "").strip()
        if not s:
            return ()
        entry = self.lookup_by_cn(s)
        if entry is None:
            return (s,)
        active_key = self.normalize_scientific(entry.scientific_name)
        names = list(self._active_key_to_all_cns.get(active_key, [entry.common_name_cn]))
        if s not in names:
            names.append(s)
        return tuple(names)

    def score_entry(self, entry: TaxonEntry, raw_kw: str, alpha_kw: str, py_alt: str) -> int | None:
        """Score an entry against a search keyword (lower score = higher rank; None = no match)."""
        cn = entry.common_name_cn
        ini = entry.pinyin_initials
        fpy = entry.pinyin_full

        # 0. Exact Chinese name or exact Pinyin initials (e.g., 'ptcn' -> '普通翠鸟')
        if cn == raw_kw or (alpha_kw and ini == alpha_kw):
            return 0

        # 1. Prefix match on Chinese name, Pinyin initials, or Full Pinyin
        if cn.startswith(raw_kw):
            return 1
        if alpha_kw and (ini.startswith(alpha_kw) or fpy.startswith(alpha_kw) or (py_alt and fpy.startswith(py_alt))):
            return 2

        # 2. Contiguous substring match on Chinese name or Pinyin initials
        if raw_kw in cn:
            return 3
        if alpha_kw and len(alpha_kw) >= 2 and alpha_kw in ini:
            return 4

        # 3. Tight fuzzy subsequence on Pinyin initials (e.g. 'hlq' -> 'hzlq' 红嘴蓝鹊)
        if (
            alpha_kw
            and 2 <= len(alpha_kw) <= 6
            and alpha_kw.isalpha()
            and ini.startswith(alpha_kw[0])
            and len(ini) - len(alpha_kw) <= 2
            and _is_subsequence(alpha_kw, ini)
        ):
            return 5

        # 4. Full Pinyin substring or Family/Order Chinese match
        if alpha_kw and len(alpha_kw) >= 2 and (alpha_kw in fpy or (py_alt and py_alt in fpy)):
            return 6
        if raw_kw in entry.family_cn or raw_kw in entry.order_cn:
            return 7

        # 5. Scientific or English name match
        sci_low = entry.scientific_name.lower()
        en_low = entry.common_name_en.lower()
        if raw_kw in sci_low or raw_kw in en_low:
            return 8

        # 6. General fuzzy subsequence on Pinyin initials
        if alpha_kw and 2 <= len(alpha_kw) <= 6 and alpha_kw.isalpha() and _is_subsequence(alpha_kw, ini):
            return 9

        return None

    def search(
        self,
        keyword: str,
        limit: int = 30,
        *,
        china_only: bool = False,
        prefer_china: bool = True,
    ) -> list[TaxonEntry]:
        """Ranked search by Chinese name, Pinyin initials (exact/prefix/substring/fuzzy), full Pinyin, Latin, or English."""
        raw_kw = keyword.strip().lower()
        if not raw_kw:
            items = [e for e in self._by_scientific.values() if (not china_only or e.in_china)]
            if prefer_china:
                items.sort(key=lambda e: (not e.in_china, e.common_name_cn))
            return items[:limit]

        alpha_kw = re.sub(r"[\s\-_']", "", raw_kw)
        py_alt = alpha_kw.replace("lu", "lv") if "lu" in alpha_kw else ""

        scored: list[tuple[int, bool, int, str, TaxonEntry]] = []
        for entry in self._by_scientific.values():
            if china_only and not entry.in_china:
                continue
            tier = self.score_entry(entry, raw_kw, alpha_kw, py_alt)
            if tier is not None:
                effective_score = tier if (not prefer_china or entry.in_china or tier == 0) else (tier + 3)
                china_tiebreak = (not entry.in_china) if prefer_china else False
                scored.append((effective_score, china_tiebreak, len(entry.common_name_cn), entry.common_name_cn, entry))

        scored.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
        return [item[4] for item in scored[:limit]]

    def all_entries(self, *, china_only: bool = False) -> list[TaxonEntry]:
        if china_only:
            return [e for e in self._by_scientific.values() if e.in_china]
        return list(self._by_scientific.values())

    def all_scientific_names(self) -> list[str]:
        return [entry.scientific_name for entry in self._by_scientific.values()]
