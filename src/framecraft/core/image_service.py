"""Unified single-worker priority image service (preview > import > prefetch > thumbnails) with 0 Qt cross-thread calls."""

from __future__ import annotations

import itertools
import queue
import re
import threading
import time
from pathlib import Path
from typing import Any

from framecraft.core.renderer import inspect_photo_metadata, load_preview_rgb_payload
from framecraft.logging_setup import get_logger

logger = get_logger("framecraft.image_service")

SUPPORTED_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
_EXPORTED_STEM_RE = re.compile(r"_水印版(?:_\d+)?$")

# Strict priority levels (lower = higher priority):
# Active preview > import > adjacent prefetch > background list thumbnails
PRIO_PREVIEW = 0
PRIO_IMPORT = 1
PRIO_PREFETCH = 2
PRIO_THUMB = 3


def _is_under_any(path: Path, excluded_roots: list[Path]) -> bool:
    if not excluded_roots:
        return False
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path.absolute()
    for root in excluded_roots:
        try:
            if resolved == root or root in resolved.parents:
                return True
        except OSError:
            continue
    return False


def collect_image_files(
    paths: list[Path],
    *,
    exclude_dirs: list[Path] | None = None,
) -> list[Path]:
    """Collect image files recursively, excluding default & custom export dirs and generated *_水印版 files."""
    excluded_roots: list[Path] = []
    for d in (exclude_dirs or []):
        if d and str(d).strip():
            try:
                excluded_roots.append(Path(d).resolve())
            except OSError:
                excluded_roots.append(Path(d).absolute())

    found: list[Path] = []
    seen: set[str] = set()
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if "输出_水印版" in child.parts:
                    continue
                if _is_under_any(child, excluded_roots):
                    continue
                if child.is_file() and child.suffix.lower() in SUPPORTED_EXTS:
                    if _EXPORTED_STEM_RE.search(child.stem):
                        continue
                    key = str(child.absolute()).lower()
                    if key not in seen:
                        seen.add(key)
                        found.append(child)
        elif p.is_file() and p.suffix.lower() in SUPPORTED_EXTS:
            key = str(p.absolute()).lower()
            if key not in seen:
                seen.add(key)
                found.append(p)
    return found


class ImageService:
    """Single daemon thread with strict PriorityQueue: active photo preview ALWAYS preempts imports, prefetch & thumbs.

    Zero Qt objects or signals are ever touched on the worker thread.
    """

    def __init__(self) -> None:
        self._tasks: queue.PriorityQueue[tuple[int, int, str, Any]] = queue.PriorityQueue()
        self.preview_results: queue.SimpleQueue[tuple[int, str, int, int, bytes | None]] = queue.SimpleQueue()
        self.results: queue.SimpleQueue[tuple[str, Any]] = queue.SimpleQueue()
        self._seq = itertools.count()
        self._stop_event = threading.Event()
        self._latest_preview_req = 0
        self._handled_preview_req = 0
        self._thumb_gen = 0
        self._queued_thumbs: set[tuple[int, str]] = set()
        self._queued_prefetches: set[tuple[int, str]] = set()
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._run_loop, name="fc-image-service", daemon=True)
        self._worker.start()

    def request_preview(self, path: Path, max_edge: int = 1200) -> int:
        with self._lock:
            self._latest_preview_req += 1
            req_id = self._latest_preview_req
        self._tasks.put((PRIO_PREVIEW, next(self._seq), "preview", (req_id, path, max_edge)))
        return req_id

    def request_prefetch(self, path: Path, max_edge: int = 1200) -> None:
        key = (self._thumb_gen, str(path.absolute()).lower())
        with self._lock:
            if key in self._queued_prefetches:
                return
            self._queued_prefetches.add(key)
            gen = self._thumb_gen
        self._tasks.put((PRIO_PREFETCH, next(self._seq), "prefetch", (gen, path, max_edge)))

    def request_thumb(self, path: Path, size: int = 112) -> None:
        key = (self._thumb_gen, str(path.absolute()).lower())
        with self._lock:
            if key in self._queued_thumbs:
                return
            self._queued_thumbs.add(key)
            gen = self._thumb_gen
        self._tasks.put((PRIO_THUMB, next(self._seq), "thumb", (gen, path, size)))

    def reset_thumb_generation(self) -> int:
        with self._lock:
            self._thumb_gen += 1
            self._queued_thumbs.clear()
            self._queued_prefetches.clear()
            return self._thumb_gen

    def request_import(
        self,
        raw_paths: list[Path],
        existing_keys: set[str],
        *,
        exclude_dirs: list[Path] | None = None,
    ) -> None:
        self._tasks.put(
            (PRIO_IMPORT, next(self._seq), "import", (list(raw_paths), set(existing_keys), list(exclude_dirs or [])))
        )

    def shutdown(self) -> None:
        self._stop_event.set()
        self._tasks.put((-1, next(self._seq), "stop", None))

    def _has_pending_preview(self) -> bool:
        return self._latest_preview_req > self._handled_preview_req

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                _prio, _seq, kind, payload = self._tasks.get(timeout=0.2)
            except queue.Empty:
                continue

            if kind == "stop" or self._stop_event.is_set():
                break

            if kind == "preview":
                req_id, path, max_edge = payload
                self._handled_preview_req = max(self._handled_preview_req, req_id)
                # Drop obsolete rapid clicks instantly without touching disk!
                if req_id != self._latest_preview_req:
                    continue
                try:
                    w, h, raw = load_preview_rgb_payload(path, max_edge=max_edge)
                    if req_id == self._latest_preview_req:
                        self.preview_results.put((req_id, str(path), w, h, raw))
                except Exception as exc:
                    logger.warning("Preview load failed for %s: %s", path, exc)
                    if req_id == self._latest_preview_req:
                        self.preview_results.put((req_id, str(path), 0, 0, None))

            elif kind == "import":
                raw_paths, existing, exclude_dirs = payload
                files = collect_image_files(raw_paths, exclude_dirs=exclude_dirs)
                to_read = [f for f in files if str(f.absolute()).lower() not in existing]
                self._process_import_slice(to_read, 0, len(to_read), 0, [], existing)

            elif kind == "import_cont":
                to_read, start_idx, total, added, failed, existing = payload
                self._process_import_slice(to_read, start_idx, total, added, failed, existing)

            elif kind == "prefetch":
                gen, path, max_edge = payload
                if gen != self._thumb_gen:
                    continue
                try:
                    w, h, raw = load_preview_rgb_payload(path, max_edge=max_edge)
                    if gen == self._thumb_gen:
                        self.results.put(("prefetch", (gen, str(path), w, h, raw)))
                except Exception as exc:
                    logger.debug("Prefetch failed for %s: %s", path, exc)
                    if gen == self._thumb_gen:
                        self.results.put(("prefetch", (gen, str(path), 0, 0, None)))
                time.sleep(0.002)

            elif kind == "thumb":
                gen, path, size = payload
                if gen != self._thumb_gen:
                    continue
                try:
                    w, h, raw = load_preview_rgb_payload(path, max_edge=size)
                    if gen == self._thumb_gen:
                        self.results.put(("thumb", (gen, str(path), w, h, raw)))
                except Exception as exc:
                    logger.debug("Thumbnail load failed for %s: %s", path, exc)
                time.sleep(0.001)

    def _process_import_slice(
        self,
        to_read: list[Path],
        start_idx: int,
        total: int,
        added: int,
        failed: list[str],
        existing: set[str],
    ) -> None:
        """Process batch import in cooperative slices so active photo previews preempt immediately."""
        chunk = []
        idx = start_idx
        while idx < total:
            if self._stop_event.is_set():
                return
            f = to_read[idx]
            idx += 1
            try:
                item = inspect_photo_metadata(f)
                chunk.append(item)
                existing.add(str(f.absolute()).lower())
                added += 1
            except Exception as exc:
                logger.warning("Import inspect failed for %s: %s", f, exc)
                failed.append(f"{f.name}: {exc}")

            if len(chunk) >= 4 or idx == total:
                if chunk:
                    self.results.put(("import_batch", (list(chunk), idx, total)))
                    chunk.clear()
                # Yield immediately to any pending user preview click!
                if idx < total and self._has_pending_preview():
                    self._tasks.put(
                        (PRIO_IMPORT, next(self._seq), "import_cont", (to_read, idx, total, added, failed, existing))
                    )
                    return
                time.sleep(0.001)

        self.results.put(("import_done", (added, failed)))
