"""Unified single-worker priority image service (preview > import > thumbnails > prefetch) with 0 Qt cross-thread calls."""

from __future__ import annotations

import itertools
import queue
import threading
import time
from pathlib import Path
from typing import Any

from framecraft.core.renderer import inspect_photo_metadata, load_preview_rgb_payload

SUPPORTED_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}

# Strict priority levels (lower = higher priority)
PRIO_PREVIEW = 0
PRIO_IMPORT = 1
PRIO_THUMB = 2
PRIO_PREFETCH = 3


def collect_image_files(paths: list[Path]) -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if "输出_水印版" in child.parts:
                    continue
                if child.is_file() and child.suffix.lower() in SUPPORTED_EXTS:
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
    """Single daemon thread with strict PriorityQueue: active photo preview ALWAYS preempts thumbnails & prefetch.

    Zero Qt objects or signals are ever touched on the worker thread.
    """

    def __init__(self) -> None:
        self._tasks: queue.PriorityQueue[tuple[int, int, str, Any]] = queue.PriorityQueue()
        self.preview_results: queue.SimpleQueue[tuple[int, str, int, int, bytes | None]] = queue.SimpleQueue()
        self.results: queue.SimpleQueue[tuple[str, Any]] = queue.SimpleQueue()
        self._seq = itertools.count()
        self._stop_event = threading.Event()
        self._latest_preview_req = 0
        self._thumb_gen = 0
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
        gen = self._thumb_gen
        self._tasks.put((PRIO_PREFETCH, next(self._seq), "prefetch", (gen, path, max_edge)))

    def request_thumb(self, path: Path, size: int = 112) -> None:
        gen = self._thumb_gen
        self._tasks.put((PRIO_THUMB, next(self._seq), "thumb", (gen, path, size)))

    def reset_thumb_generation(self) -> int:
        with self._lock:
            self._thumb_gen += 1
            return self._thumb_gen

    def request_import(self, raw_paths: list[Path], existing_keys: set[str]) -> None:
        self._tasks.put((PRIO_IMPORT, next(self._seq), "import", (list(raw_paths), set(existing_keys))))

    def shutdown(self) -> None:
        self._stop_event.set()
        self._tasks.put((-1, next(self._seq), "stop", None))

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
                # Drop obsolete rapid clicks instantly without touching disk!
                if req_id != self._latest_preview_req:
                    continue
                try:
                    w, h, raw = load_preview_rgb_payload(path, max_edge=max_edge)
                    if req_id == self._latest_preview_req:
                        self.preview_results.put((req_id, str(path), w, h, raw))
                except Exception:
                    if req_id == self._latest_preview_req:
                        self.preview_results.put((req_id, str(path), 0, 0, None))

            elif kind == "import":
                raw_paths, existing = payload
                files = collect_image_files(raw_paths)
                to_read = [f for f in files if str(f.absolute()).lower() not in existing]
                total = len(to_read)
                added = 0
                failed: list[str] = []
                chunk = []
                for idx, f in enumerate(to_read, start=1):
                    if self._stop_event.is_set():
                        break
                    try:
                        item = inspect_photo_metadata(f)
                        chunk.append(item)
                        existing.add(str(f.absolute()).lower())
                        added += 1
                    except Exception as exc:
                        failed.append(f"{f.name}: {exc}")
                    if len(chunk) >= 6 or idx == total:
                        if chunk:
                            self.results.put(("import_batch", (list(chunk), idx, total)))
                            chunk.clear()
                        time.sleep(0.001)
                self.results.put(("import_done", (added, failed)))

            elif kind == "thumb":
                gen, path, size = payload
                if gen != self._thumb_gen:
                    continue
                try:
                    w, h, raw = load_preview_rgb_payload(path, max_edge=size)
                    if gen == self._thumb_gen:
                        self.results.put(("thumb", (gen, str(path), w, h, raw)))
                except Exception:
                    pass
                time.sleep(0.001)

            elif kind == "prefetch":
                gen, path, max_edge = payload
                if gen != self._thumb_gen:
                    continue
                try:
                    w, h, raw = load_preview_rgb_payload(path, max_edge=max_edge)
                    if gen == self._thumb_gen:
                        self.results.put(("prefetch", (gen, str(path), w, h, raw)))
                except Exception:
                    if gen == self._thumb_gen:
                        self.results.put(("prefetch", (gen, str(path), 0, 0, None)))
                time.sleep(0.002)
