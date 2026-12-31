"""Non-destructive two-level photo stacking: JPG + RAW pairing and camera-native burst grouping."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import os
from pathlib import Path

from bird_gallery.models import PhotoRecord

STACK_JPG_RAW_SETTING_KEY = "stack_jpg_raw_pairs"
STACK_BURST_SETTING_KEY = "stack_burst_groups"
STACK_BURST_GAP_MS_SETTING_KEY = "stack_burst_gap_ms"
DEFAULT_BURST_GAP_MS = 1000
UNGROUPED_STACK_TOKEN = "ungrouped"


@dataclass(slots=True)
class PhotoStack:
    """A visual card item representing a single photo, a JPG+RAW pair, a collapsed burst stack,
    or an expanded member of a burst stack.
    """

    primary: PhotoRecord
    members: list[PhotoRecord]
    frames: list["PhotoStack"] = field(default_factory=list)
    stack_id: str = ""
    stack_source: str = ""  # "" | "manual" | "camera" | "sequence" | "time"
    is_expanded: bool = False
    burst_count: int = 1
    burst_index: int = 0  # 1-based index when expanded inside a burst group

    @property
    def is_jpg_raw_pair(self) -> bool:
        if self.is_burst_stack:
            # For collapsed burst stacks, reflect whether the cover frame (or group) includes RAW+JPG
            cover_frame = self._cover_frame()
            if cover_frame is not None:
                return cover_frame.is_jpg_raw_pair
        return len(self.members) > 1 and any(m.is_raw for m in self.members) and any(
            not m.is_raw for m in self.members
        )

    @property
    def is_burst_stack(self) -> bool:
        """True when this card represents a collapsed multi-frame burst stack."""
        return bool(self.stack_id) and self.burst_count > 1 and not self.is_expanded

    @property
    def is_in_burst_group(self) -> bool:
        """True for both a collapsed burst stack and any expanded member of a burst group."""
        return bool(self.stack_id) and self.burst_count > 1

    @property
    def pair_badge(self) -> str:
        return "JPG+RAW" if self.is_jpg_raw_pair else ""

    @property
    def burst_badge(self) -> str:
        if self.is_burst_stack:
            return f"⧉ {self.burst_count}"
        if self.is_expanded and self.burst_count > 1 and self.burst_index > 0:
            return f"{self.burst_index}/{self.burst_count}"
        return ""

    @property
    def member_paths(self) -> tuple[str, ...]:
        return tuple(m.file_path for m in self.members)

    @property
    def group_all_members(self) -> list[PhotoRecord]:
        """All underlying PhotoRecords across the entire burst group (works for collapsed & expanded)."""
        if self.frames:
            out: list[PhotoRecord] = []
            seen: set[str] = set()
            for fr in self.frames:
                for m in fr.members:
                    if m.file_path not in seen:
                        seen.add(m.file_path)
                        out.append(m)
            return out
        return list(self.members)

    def _cover_frame(self) -> "PhotoStack | None":
        for fr in self.frames:
            if fr.primary.file_path == self.primary.file_path:
                return fr
        return self.frames[0] if self.frames else None


def _pair_group_key(photo: PhotoRecord) -> tuple[str, str]:
    folder = photo.folder_path or os.path.dirname(photo.file_path)
    stem, _ext = os.path.splitext(photo.file_name)
    return (folder.lower(), stem.lower())


def _prefer_standard_key(photo: PhotoRecord) -> tuple[int, int, str]:
    """Order members so the non-RAW standard image (JPG/HEIC/PNG/WebP) becomes the fast visual primary."""
    ext = photo.file_ext.lower()
    ext_rank = 0 if ext in (".jpg", ".jpeg") else (1 if not photo.is_raw else 2)
    return (1 if photo.is_raw else 0, ext_rank, photo.file_name.lower())


def group_jpg_raw_stacks(
    photos: list[PhotoRecord],
    *,
    enabled: bool = True,
) -> list[PhotoStack]:
    """Group matching same-folder, same-stem JPG + RAW pairs into single frame-level stacks.

    Preserves the input order of the first occurrence of each stack. Non-paired photos
    remain single-member stacks with zero overhead.
    """
    if not enabled or len(photos) < 2:
        return [PhotoStack(primary=p, members=[p]) for p in photos]

    buckets: dict[tuple[str, str], list[PhotoRecord]] = {}
    order: list[tuple[str, str]] = []
    for photo in photos:
        key = _pair_group_key(photo)
        if key not in buckets:
            buckets[key] = [photo]
            order.append(key)
        else:
            buckets[key].append(photo)

    stacks: list[PhotoStack] = []
    for key in order:
        group = buckets[key]
        if len(group) == 1:
            stacks.append(PhotoStack(primary=group[0], members=group))
            continue

        has_raw = any(m.is_raw for m in group)
        has_std = any(not m.is_raw for m in group)
        if has_raw and has_std:
            ordered = sorted(group, key=_prefer_standard_key)
            stacks.append(PhotoStack(primary=ordered[0], members=ordered))
        else:
            for m in group:
                stacks.append(PhotoStack(primary=m, members=[m]))
    return stacks


_NAIVE_EPOCH = datetime(1970, 1, 1)


def _frame_timestamp_ms(frame: PhotoStack) -> int | None:
    """Return exact millisecond offset from 1970-01-01 using EXIF taken_at + taken_at_ms, or None."""
    for m in frame.members:
        ta = m.exif.taken_at
        if not ta or len(ta) < 19:
            continue
        try:
            dt = datetime.fromisoformat(ta[:19])
            ms = int(m.exif.taken_at_ms or 0)
            return int((dt - _NAIVE_EPOCH).total_seconds() * 1000) + ms
        except (ValueError, OSError, OverflowError):
            continue
    return None


def _frame_manual_stack_id(frame: PhotoStack) -> str | None:
    for m in frame.members:
        if m.manual_stack_id:
            return m.manual_stack_id.strip()
    return None


def _frame_burst_group_id(frame: PhotoStack) -> str | None:
    for m in frame.members:
        if m.exif.burst_group_id:
            return m.exif.burst_group_id.strip()
    return None


def _frame_burst_seq(frame: PhotoStack) -> int | None:
    for m in frame.members:
        if m.exif.burst_seq is not None and m.exif.burst_seq > 0:
            return int(m.exif.burst_seq)
    return None


def _frame_release_mode(frame: PhotoStack) -> str:
    for m in frame.members:
        if m.exif.release_mode:
            return m.exif.release_mode.strip().lower()
    return ""


def _frame_camera_key(frame: PhotoStack) -> tuple[str, str]:
    p = frame.primary
    raw_folder = p.folder_path or os.path.dirname(p.file_path)
    folder = os.path.normcase(os.path.normpath(raw_folder)) if raw_folder else ""
    model = (p.exif.camera_model or "").strip().lower()
    make = (p.exif.camera_make or "").strip().lower()
    cam = model or make
    return folder, cam


def _is_continuous_mode(rel_mode: str) -> bool:
    if not rel_mode:
        return False
    return any(tok in rel_mode for tok in ("cont", "burst", "speed", "high", "low", "bracket"))


def _frame_sort_within_burst_key(frame: PhotoStack) -> tuple[int, int, str]:
    ts = _frame_timestamp_ms(frame)
    seq = _frame_burst_seq(frame)
    return (
        ts if ts is not None else 0,
        seq if seq is not None else 0,
        frame.primary.file_name.lower(),
    )


def _choose_burst_cover(frames: list[PhotoStack]) -> PhotoStack:
    """Pick the best cover frame for a burst stack:
    1. Explicit user-pinned stack cover (`is_stack_cover=True`)
    2. Highest-rated picked (`pick_flag > 0`) frame
    3. First frame in chronological/sequence order
    """
    for fr in frames:
        if any(m.is_stack_cover for m in fr.members):
            return fr

    picked = [fr for fr in frames if any(m.pick_flag > 0 for m in fr.members)]
    if picked:
        picked.sort(
            key=lambda fr: (
                -max(m.rating for m in fr.members),
                _frame_sort_within_burst_key(fr),
            )
        )
        return picked[0]

    return frames[0]


def build_gallery_stacks(
    photos: list[PhotoRecord],
    *,
    stack_jpg_raw: bool = True,
    stack_bursts: bool = True,
    expanded_stack_ids: set[str] | None = None,
    burst_gap_ms: int = DEFAULT_BURST_GAP_MS,
) -> tuple[list[PhotoStack], int, int]:
    """Build display-ready stacks applying Level-1 (JPG+RAW) and Level-2 (Burst) stacking.

    Returns:
        (display_stacks, jpg_raw_pair_count, burst_group_count)
    """
    frames = group_jpg_raw_stacks(photos, enabled=stack_jpg_raw)
    pair_count = sum(1 for fr in frames if fr.is_jpg_raw_pair)

    if not stack_bursts or len(frames) < 2:
        return frames, pair_count, 0

    expanded = expanded_stack_ids or set()
    n = len(frames)
    # Map frame index -> (stack_id, source)
    frame_group: list[tuple[str, str] | None] = [None] * n

    # Pre-cache per-frame metadata ONCE to avoid repeated datetime.fromisoformat & path parsing
    ts_cache: list[int | None] = [None] * n
    ts_computed: list[bool] = [False] * n
    seq_cache: list[int | None] = [_frame_burst_seq(fr) for fr in frames]
    cam_key_cache: list[tuple[str, str] | None] = [None] * n
    sort_key_cache: list[tuple[int, int, str] | None] = [None] * n

    def _get_ts(idx: int) -> int | None:
        if not ts_computed[idx]:
            ts_cache[idx] = _frame_timestamp_ms(frames[idx])
            ts_computed[idx] = True
        return ts_cache[idx]

    def _get_cam_key(idx: int) -> tuple[str, str]:
        ck = cam_key_cache[idx]
        if ck is None:
            ck = _frame_camera_key(frames[idx])
            cam_key_cache[idx] = ck
        return ck

    def _get_sort_key(idx: int) -> tuple[int, int, str]:
        sk = sort_key_cache[idx]
        if sk is None:
            ts = _get_ts(idx)
            sq = seq_cache[idx]
            sk = (
                ts if ts is not None else 0,
                sq if sq is not None else 0,
                frames[idx].primary.file_name.lower(),
            )
            sort_key_cache[idx] = sk
        return sk

    # Tier 1: Manual stacks (highest priority) & explicit ungrouped exclusions
    ungrouped_indices: set[int] = set()
    for i, fr in enumerate(frames):
        msid = _frame_manual_stack_id(fr)
        if msid == UNGROUPED_STACK_TOKEN:
            ungrouped_indices.add(i)
        elif msid:
            frame_group[i] = (f"manual:{msid}", "manual")

    # Tier 2: Camera-native BurstUUID (e.g. Sony MakerNote 0x203C, Apple BurstUUID)
    # Only claim frames when >=2 frames share the same BurstUUID; single-frame UUIDs stay free
    # so they never split surrounding Tier 4 time-gap bursts (e.g. edited N & N+2 skipping N+1).
    cam_candidates: dict[str, list[int]] = {}
    cam_meta: dict[str, tuple[str, str, bool]] = {}
    for i, fr in enumerate(frames):
        if frame_group[i] is not None or i in ungrouped_indices:
            continue
        bgid = _frame_burst_group_id(fr)
        if bgid:
            folder, cam = _get_cam_key(i)
            raw_bucket = bool(fr.primary.is_raw) if not stack_jpg_raw else False
            raw_part = "|raw" if raw_bucket else ""
            sid = f"cam:{folder}|{bgid}{raw_part}"
            cam_candidates.setdefault(sid, []).append(i)
            if sid not in cam_meta or (not cam_meta[sid][1] and cam):
                cam_meta[sid] = (folder, cam, raw_bucket)

    active_cam_spans: dict[tuple[str, bool], list[tuple[str, str, int, int]]] = {}
    for sid, idxs in cam_candidates.items():
        if len(idxs) < 2:
            continue
        for i in idxs:
            frame_group[i] = (sid, "camera")
        ts_vals = [t for i in idxs if (t := _get_ts(i)) is not None]
        if ts_vals:
            folder, cam, raw_bucket = cam_meta[sid]
            active_cam_spans.setdefault((folder, raw_bucket), []).append((sid, cam, min(ts_vals), max(ts_vals)))

    # Pre-index timestamps of all frames that carry their own BurstUUID (including 1-frame bursts)
    # so Tier 2.5 never steals an edited derivative away from a closer same-timestamp original shot.
    own_bgid_ts_by_bucket: dict[tuple[str, bool], list[tuple[int, str]]] = {}
    for sid, idxs in cam_candidates.items():
        folder, _cam, raw_bucket = cam_meta[sid]
        for i in idxs:
            t = _get_ts(i)
            if t is not None:
                own_bgid_ts_by_bucket.setdefault((folder, raw_bucket), []).append((t, sid))

    # Tier 2.5: Bridge ungrouped middle/adjacent frames that lack BurstUUID (e.g. stripped MakerNote
    # or un-backfilled frame N+1 sitting chronologically inside/beside a Tier 2 burst of N & N+2).
    gap_ms = max(150, int(burst_gap_ms))
    if active_cam_spans:
        for i, fr in enumerate(frames):
            if frame_group[i] is not None or i in ungrouped_indices:
                continue
            if _frame_burst_group_id(fr) is not None:
                continue
            ts = _get_ts(i)
            if ts is None:
                continue
            folder, cam = _get_cam_key(i)
            raw_bucket = bool(fr.primary.is_raw) if not stack_jpg_raw else False
            spans = active_cam_spans.get((folder, raw_bucket))
            if not spans:
                continue
            best_sid: str | None = None
            best_dist = gap_ms + 1
            for sid, g_cam, min_ts, max_ts in spans:
                if cam and g_cam and cam != g_cam:
                    continue
                if min_ts <= ts <= max_ts:
                    dist = 0
                elif ts < min_ts:
                    dist = min_ts - ts
                else:
                    dist = ts - max_ts
                if dist <= gap_ms and dist < best_dist:
                    best_dist = dist
                    best_sid = sid
            if best_sid is not None:
                # If not strictly inside the cam burst span, do not steal from a closer frame with its own BurstUUID
                if best_dist > 0:
                    closer_other = any(
                        o_sid != best_sid and abs(ts - o_ts) < best_dist
                        for o_ts, o_sid in own_bgid_ts_by_bucket.get((folder, raw_bucket), ())
                    )
                    if closer_other:
                        continue
                frame_group[i] = (best_sid, "camera")

    # Tier 3: Camera continuous SequenceNumber (legacy bodies without BurstUUID)
    seq_candidates: dict[tuple[str, str, bool], list[int]] = {}
    for i, fr in enumerate(frames):
        if frame_group[i] is not None or i in ungrouped_indices:
            continue
        seq = seq_cache[i]
        rel = _frame_release_mode(fr)
        if seq is not None and _is_continuous_mode(rel):
            folder, cam = _get_cam_key(i)
            raw_bucket = bool(fr.primary.is_raw) if not stack_jpg_raw else False
            seq_candidates.setdefault((folder, cam, raw_bucket), []).append(i)

    for (folder, _cam, _raw_bucket), idxs in seq_candidates.items():
        if len(idxs) < 2:
            continue
        idxs.sort(key=_get_sort_key)
        run: list[int] = [idxs[0]]
        for idx in idxs[1:]:
            prev_idx = run[-1]
            prev_seq = seq_cache[prev_idx] or 0
            cur_seq = seq_cache[idx] or 0
            prev_ts = _get_ts(prev_idx)
            cur_ts = _get_ts(idx)
            within_dt = (
                prev_ts is not None and cur_ts is not None and 0 <= (cur_ts - prev_ts) <= 3000
            ) or (prev_ts is None or cur_ts is None)
            same_frame_deriv = (
                cur_seq == prev_seq
                and prev_ts is not None
                and cur_ts is not None
                and cur_ts == prev_ts
            )
            if (cur_seq == prev_seq + 1 and within_dt) or same_frame_deriv:
                run.append(idx)
            else:
                if len(run) >= 2:
                    sid = f"seq:{folder}|{frames[run[0]].primary.file_path}"
                    for r_i in run:
                        frame_group[r_i] = (sid, "sequence")
                run = [idx]
        if len(run) >= 2:
            sid = f"seq:{folder}|{frames[run[0]].primary.file_path}"
            for r_i in run:
                frame_group[r_i] = (sid, "sequence")

    # Tier 4: Millisecond-accurate time-interval clustering fallback for cameras without burst tags
    time_candidates: dict[tuple[str, str, bool], list[int]] = {}
    for i, fr in enumerate(frames):
        if frame_group[i] is not None or i in ungrouped_indices:
            continue
        if _get_ts(i) is not None:
            folder, cam = _get_cam_key(i)
            raw_bucket = bool(fr.primary.is_raw) if not stack_jpg_raw else False
            time_candidates.setdefault((folder, cam, raw_bucket), []).append(i)

    for (folder, _cam, _raw_bucket), idxs in time_candidates.items():
        if len(idxs) < 2:
            continue
        idxs.sort(key=_get_sort_key)
        run = [idxs[0]]
        first_bgid = _frame_burst_group_id(frames[idxs[0]])
        run_bgids: set[str] = {first_bgid} if first_bgid else set()
        prev_ts = _get_ts(idxs[0])
        for idx in idxs[1:]:
            cur_ts = _get_ts(idx)
            cur_bgid = _frame_burst_group_id(frames[idx])
            bgid_conflict = bool(cur_bgid and run_bgids and cur_bgid not in run_bgids)
            if (
                not bgid_conflict
                and prev_ts is not None
                and cur_ts is not None
                and 0 <= (cur_ts - prev_ts) <= gap_ms
            ):
                run.append(idx)
                if cur_bgid:
                    run_bgids.add(cur_bgid)
            else:
                if len(run) >= 2:
                    sid = f"time:{folder}|{frames[run[0]].primary.file_path}"
                    for r_i in run:
                        frame_group[r_i] = (sid, "time")
                run = [idx]
                run_bgids = {cur_bgid} if cur_bgid else set()
            prev_ts = cur_ts
        if len(run) >= 2:
            sid = f"time:{folder}|{frames[run[0]].primary.file_path}"
            for r_i in run:
                frame_group[r_i] = (sid, "time")

    # Aggregate frame indices per stack_id while preserving first-occurrence display order
    grouped_indices: dict[str, list[int]] = {}
    grouped_source: dict[str, str] = {}
    for i, entry in enumerate(frame_group):
        if entry is None:
            continue
        sid, src = entry
        grouped_indices.setdefault(sid, []).append(i)
        grouped_source[sid] = src

    display_stacks: list[PhotoStack] = []
    emitted_groups: set[str] = set()
    burst_group_count = 0

    for i, fr in enumerate(frames):
        entry = frame_group[i]
        if entry is None:
            display_stacks.append(fr)
            continue

        sid, src = entry
        idxs = grouped_indices[sid]
        if len(idxs) < 2:
            # Single-frame burst (e.g. only 1 shot kept from a burst) -> render as normal card
            display_stacks.append(fr)
            continue

        if sid in emitted_groups:
            continue
        emitted_groups.add(sid)
        burst_group_count += 1

        # Order frames chronologically/by sequence inside the burst group using cached sort keys
        ordered_idxs = sorted(idxs, key=_get_sort_key)
        group_frames = [frames[k] for k in ordered_idxs]
        cover_frame = _choose_burst_cover(group_frames)

        if sid in expanded:
            total = len(group_frames)
            for pos, gfr in enumerate(group_frames, start=1):
                display_stacks.append(
                    PhotoStack(
                        primary=gfr.primary,
                        members=list(gfr.members),
                        frames=group_frames,
                        stack_id=sid,
                        stack_source=src,
                        is_expanded=True,
                        burst_count=total,
                        burst_index=pos,
                    )
                )
        else:
            all_members: list[PhotoRecord] = []
            seen_paths: set[str] = set()
            for gfr in group_frames:
                for m in gfr.members:
                    if m.file_path not in seen_paths:
                        seen_paths.add(m.file_path)
                        all_members.append(m)
            display_stacks.append(
                PhotoStack(
                    primary=cover_frame.primary,
                    members=all_members,
                    frames=group_frames,
                    stack_id=sid,
                    stack_source=src,
                    is_expanded=False,
                    burst_count=len(group_frames),
                    burst_index=0,
                )
            )

    return display_stacks, pair_count, burst_group_count


def expand_stacks_to_photos(
    selected_primaries: list[PhotoRecord],
    stack_by_primary_path: dict[str, PhotoStack],
) -> list[PhotoRecord]:
    """Expand selected primary photos into all underlying stack members (deduplicated by file_path)."""
    out: list[PhotoRecord] = []
    seen: set[str] = set()
    for p in selected_primaries:
        st = stack_by_primary_path.get(p.file_path)
        members = st.members if st is not None else [p]
        for m in members:
            if m.file_path not in seen:
                seen.add(m.file_path)
                out.append(m)
    return out
