"""Unified interactive canvas element geometry, smart magnetic snapping, and alignment actions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QRectF

from framecraft.core.frame_math import FrameLayout
from framecraft.models.config import AppConfig


@dataclass
class CanvasElement:
    """Single selectable & movable watermark/AI component in canvas pixel coordinates."""

    element_id: str          # "native:brand" | "native:exif" | "native:signature" | "ai:<index>"
    label: str               # Human-readable Chinese label shown on hover/selection
    kind: str                # "brand" | "exif" | "signature" | "text" | "svg" | "rect" | ...
    rect: QRectF             # Visual bounding box in canvas px
    region: str              # "canvas" | "photo" | "frame_bottom" | ...
    region_rect: QRectF      # Parent coordinate space in canvas px
    movable: bool = True
    z_index: int = 0
    ai_index: int | None = None


@dataclass
class SnapGuide:
    """Visual alignment guide line rendered on the preview canvas during dragging."""

    orientation: str         # "vertical" (constant X) | "horizontal" (constant Y)
    position: float          # X (for vertical) or Y (for horizontal) in canvas px
    span_start: float        # Start coordinate along the line
    span_end: float          # End coordinate along the line
    kind: str                # "canvas" | "peer"
    label: str               # e.g. "画布居中" | "水平居中" | "左对齐" | "无缝贴合"
    peer_id: str = ""        # Aligned peer component ID (when kind == "peer")


def _union_rect(rects: list[QRectF]) -> QRectF:
    if not rects:
        return QRectF()
    out = QRectF(rects[0])
    for r in rects[1:]:
        out = out.united(r)
    return out


def compute_smart_snap(
    moving_ids: set[str],
    raw_dx: float,
    raw_dy: float,
    elements: list[CanvasElement],
    layout: FrameLayout,
    *,
    threshold_px: float = 8.0,
    enable_snap: bool = True,
) -> tuple[float, float, list[SnapGuide]]:
    """Compute magnetically snapped (dx, dy) and glowing alignment guides for dragged component(s).

    Automatically snaps against:
    - Canvas center & Photo center/edges & Active region center
    - Every other visible component (center-to-center, edge-to-edge, and flush contact)
    """
    moving = [el for el in elements if el.element_id in moving_ids and el.movable]
    if not moving or not enable_snap:
        return raw_dx, raw_dy, []

    group_rect = _union_rect([el.rect for el in moving]).translated(raw_dx, raw_dy)
    cw = float(max(1, layout.canvas_w))
    ch = float(max(1, layout.canvas_h))
    photo_rect = QRectF(float(layout.left), float(layout.top), float(layout.photo_w), float(layout.photo_h))

    # Candidate X lines on the moving box: (moving_x, point_role)
    mov_x_pts = [
        (group_rect.center().x(), "center"),
        (group_rect.left(), "left"),
        (group_rect.right(), "right"),
    ]
    # Candidate Y lines on the moving box: (moving_y, point_role)
    mov_y_pts = [
        (group_rect.center().y(), "center"),
        (group_rect.top(), "top"),
        (group_rect.bottom(), "bottom"),
    ]

    # Collect target X lines: (target_x, allowed_roles, kind, label, peer_id, span_y1, span_y2, priority)
    x_targets: list[tuple[float, set[str], str, str, str, float, float, int]] = [
        (cw * 0.5, {"center"}, "canvas", "画布水平居中", "", 0.0, ch, 0),
        (photo_rect.center().x(), {"center"}, "canvas", "画面水平居中", "", photo_rect.top(), photo_rect.bottom(), 1),
        (photo_rect.left(), {"left"}, "canvas", "画面左边缘", "", photo_rect.top(), photo_rect.bottom(), 2),
        (photo_rect.right(), {"right"}, "canvas", "画面右边缘", "", photo_rect.top(), photo_rect.bottom(), 2),
    ]
    # Collect target Y lines: (target_y, allowed_roles, kind, label, peer_id, span_x1, span_x2, priority)
    y_targets: list[tuple[float, set[str], str, str, str, float, float, int]] = [
        (ch * 0.5, {"center"}, "canvas", "画布垂直居中", "", 0.0, cw, 0),
        (photo_rect.center().y(), {"center"}, "canvas", "画面垂直居中", "", photo_rect.left(), photo_rect.right(), 1),
        (photo_rect.top(), {"top"}, "canvas", "画面顶边缘", "", photo_rect.left(), photo_rect.right(), 2),
        (photo_rect.bottom(), {"bottom"}, "canvas", "画面底边缘", "", photo_rect.left(), photo_rect.right(), 2),
    ]

    # Region center for single moving element in a frame strip
    if len(moving) == 1:
        rr = moving[0].region_rect
        if rr.width() > 2.0 and rr.height() > 2.0:
            x_targets.append((rr.center().x(), {"center"}, "canvas", "区域水平居中", "", rr.top(), rr.bottom(), 1))
            y_targets.append((rr.center().y(), {"center"}, "canvas", "区域垂直居中", "", rr.left(), rr.right(), 1))

    # Peer component targets (component-to-component automatic alignment!)
    peers = [el for el in elements if el.element_id not in moving_ids]
    for peer in peers:
        pr = peer.rect
        short_lbl = peer.label[:8]
        # X alignments with peer
        x_targets.append((pr.center().x(), {"center"}, "peer", f"与「{short_lbl}」居中对齐", peer.element_id, pr.top(), pr.bottom(), 0))
        x_targets.append((pr.left(), {"left"}, "peer", f"与「{short_lbl}」左对齐", peer.element_id, pr.top(), pr.bottom(), 1))
        x_targets.append((pr.right(), {"right"}, "peer", f"与「{short_lbl}」右对齐", peer.element_id, pr.top(), pr.bottom(), 1))
        x_targets.append((pr.right(), {"left"}, "peer", f"紧贴「{short_lbl}」右侧", peer.element_id, pr.top(), pr.bottom(), 2))
        x_targets.append((pr.left(), {"right"}, "peer", f"紧贴「{short_lbl}」左侧", peer.element_id, pr.top(), pr.bottom(), 2))
        # Y alignments with peer
        y_targets.append((pr.center().y(), {"center"}, "peer", f"与「{short_lbl}」水平对齐", peer.element_id, pr.left(), pr.right(), 0))
        y_targets.append((pr.top(), {"top"}, "peer", f"与「{short_lbl}」顶对齐", peer.element_id, pr.left(), pr.right(), 1))
        y_targets.append((pr.bottom(), {"bottom"}, "peer", f"与「{short_lbl}」底对齐", peer.element_id, pr.left(), pr.right(), 1))
        y_targets.append((pr.bottom(), {"top"}, "peer", f"紧贴「{short_lbl}」下方", peer.element_id, pr.left(), pr.right(), 2))
        y_targets.append((pr.top(), {"bottom"}, "peer", f"紧贴「{short_lbl}」上方", peer.element_id, pr.left(), pr.right(), 2))

    # Pick closest X snap
    best_x: tuple[float, int, float, str, str, str, float, float] | None = None
    for tx, roles, kind, label, peer_id, sy1, sy2, prio in x_targets:
        for mx, mrole in mov_x_pts:
            if mrole not in roles:
                continue
            dist = abs(tx - mx)
            if dist <= threshold_px:
                cand = (dist, prio, tx - mx, kind, label, peer_id, sy1, sy2)
                if best_x is None or (cand[0] + cand[1] * 0.6) < (best_x[0] + best_x[1] * 0.6):
                    best_x = cand

    # Pick closest Y snap
    best_y: tuple[float, int, float, str, str, str, float, float] | None = None
    for ty, roles, kind, label, peer_id, sx1, sx2, prio in y_targets:
        for my, mrole in mov_y_pts:
            if mrole not in roles:
                continue
            dist = abs(ty - my)
            if dist <= threshold_px:
                cand = (dist, prio, ty - my, kind, label, peer_id, sx1, sx2)
                if best_y is None or (cand[0] + cand[1] * 0.6) < (best_y[0] + best_y[1] * 0.6):
                    best_y = cand

    snap_dx = raw_dx + (best_x[2] if best_x is not None else 0.0)
    snap_dy = raw_dy + (best_y[2] if best_y is not None else 0.0)
    final_rect = _union_rect([el.rect for el in moving]).translated(snap_dx, snap_dy)

    guides: list[SnapGuide] = []
    if best_x is not None:
        _, _, corr_x, kind, label, peer_id, sy1, sy2 = best_x
        tx = next(
            (mx + corr_x for mx, mrole in mov_x_pts if abs((mx + corr_x) - (mx + corr_x)) < 1e-6),
            final_rect.center().x(),
        )
        # Reconstruct exact snapped target line position cleanly
        tx_exact = None
        for orig_tx, roles, k2, l2, p2, s1, s2, _ in x_targets:
            if k2 == kind and l2 == label and p2 == peer_id and s1 == sy1 and s2 == sy2:
                tx_exact = orig_tx
                break
        pos_x = tx_exact if tx_exact is not None else tx
        span_y1 = min(sy1, final_rect.top()) - 14.0
        span_y2 = max(sy2, final_rect.bottom()) + 14.0
        guides.append(
            SnapGuide(
                orientation="vertical",
                position=pos_x,
                span_start=max(0.0, span_y1),
                span_end=min(ch, span_y2),
                kind=kind,
                label=label,
                peer_id=peer_id,
            )
        )

    if best_y is not None:
        _, _, corr_y, kind, label, peer_id, sx1, sx2 = best_y
        ty_exact = None
        for orig_ty, roles, k2, l2, p2, s1, s2, _ in y_targets:
            if k2 == kind and l2 == label and p2 == peer_id and s1 == sx1 and s2 == sx2:
                ty_exact = orig_ty
                break
        pos_y = ty_exact if ty_exact is not None else final_rect.center().y()
        span_x1 = min(sx1, final_rect.left()) - 14.0
        span_x2 = max(sx2, final_rect.right()) + 14.0
        guides.append(
            SnapGuide(
                orientation="horizontal",
                position=pos_y,
                span_start=max(0.0, span_x1),
                span_end=min(cw, span_x2),
                kind=kind,
                label=label,
                peer_id=peer_id,
            )
        )

    return snap_dx, snap_dy, guides


def apply_canvas_delta_to_config(
    config: AppConfig,
    layout: FrameLayout,
    element: CanvasElement,
    dx_px: float,
    dy_px: float,
) -> bool:
    """Translate a single interactive element in AppConfig by (dx_px, dy_px) canvas pixels."""
    if not element.movable or (abs(dx_px) < 1e-6 and abs(dy_px) < 1e-6):
        return False

    cw = float(max(1, layout.canvas_w))
    ch = float(max(1, layout.canvas_h))

    if element.element_id == "native:brand":
        config.brand.offset_x_pct = max(-100.0, min(100.0, config.brand.offset_x_pct + (dx_px / cw) * 100.0))
        config.brand.offset_y_pct = max(-100.0, min(100.0, config.brand.offset_y_pct + (dy_px / ch) * 100.0))
        return True
    if element.element_id == "native:exif":
        config.exif.offset_x_pct = max(-100.0, min(100.0, config.exif.offset_x_pct + (dx_px / cw) * 100.0))
        config.exif.offset_y_pct = max(-100.0, min(100.0, config.exif.offset_y_pct + (dy_px / ch) * 100.0))
        return True
    if element.element_id == "native:signature":
        config.signature.offset_x_pct = max(-100.0, min(100.0, config.signature.offset_x_pct + (dx_px / cw) * 100.0))
        config.signature.offset_y_pct = max(-100.0, min(100.0, config.signature.offset_y_pct + (dy_px / ch) * 100.0))
        return True

    if element.element_id.startswith("ai:"):
        bp = config.theme.ai_blueprint
        if not isinstance(bp, dict):
            return False
        els = bp.get("elements", [])
        target_el = None
        key = element.element_id.split(":", 1)[1]
        for cand in els:
            if isinstance(cand, dict) and str(cand.get("id", "")) == key:
                target_el = cand
                break
        if target_el is None and element.ai_index is not None and 0 <= element.ai_index < len(els):
            target_el = els[element.ai_index]
        if target_el is None:
            return False
        el = target_el
        rr = element.region_rect
        rw = max(1.0, rr.width())
        rh = max(1.0, rr.height())
        dx_pct = (dx_px / rw) * 100.0
        dy_pct = (dy_px / rh) * 100.0

        et = el.get("type", "")
        if et == "line":
            el["x1_pct"] = round(max(-20.0, min(120.0, float(el.get("x1_pct", 5.0)) + dx_pct)), 2)
            el["x2_pct"] = round(max(-20.0, min(120.0, float(el.get("x2_pct", 95.0)) + dx_pct)), 2)
            el["y1_pct"] = round(max(-20.0, min(120.0, float(el.get("y1_pct", 50.0)) + dy_pct)), 2)
            el["y2_pct"] = round(max(-20.0, min(120.0, float(el.get("y2_pct", 50.0)) + dy_pct)), 2)
            return True
        if et in ("sprockets", "corner_brackets"):
            return False

        el["x_pct"] = round(max(-20.0, min(120.0, float(el.get("x_pct", 50.0)) + dx_pct)), 2)
        el["y_pct"] = round(max(-20.0, min(120.0, float(el.get("y_pct", 50.0)) + dy_pct)), 2)
        return True

    if element.element_id.startswith("theme:"):
        parts = element.element_id.split(":", 2)
        if len(parts) == 3:
            style_key, slot_key = parts[1], parts[2]
            scoped_key = f"{style_key}:{slot_key}"
            if not isinstance(config.theme.item_offsets, dict):
                config.theme.item_offsets = {}
            cur = config.theme.item_offsets.get(scoped_key)
            if cur is None:
                cur = config.theme.item_offsets.get(slot_key)
            ox = float(cur[0]) if isinstance(cur, (list, tuple)) and len(cur) >= 2 else 0.0
            oy = float(cur[1]) if isinstance(cur, (list, tuple)) and len(cur) >= 2 else 0.0
            nx = round(max(-100.0, min(100.0, ox + (dx_px / cw) * 100.0)), 3)
            ny = round(max(-100.0, min(100.0, oy + (dy_px / ch) * 100.0)), 3)
            config.theme.item_offsets[scoped_key] = [nx, ny]
            return True

    return False


def align_selected_elements(
    action: str,
    selected_ids: list[str],
    elements: list[CanvasElement],
    config: AppConfig,
    layout: FrameLayout,
) -> bool:
    """One-click alignment for single element (align to region/canvas) or multiple elements (align to each other).

    Supported actions: "left", "h_center", "right", "top", "v_center", "bottom", "reset_pos".
    """
    selected = [el for el in elements if el.element_id in set(selected_ids) and el.movable]
    if not selected:
        return False

    if action == "reset_pos":
        changed = False
        for el in selected:
            if el.element_id == "native:brand":
                config.brand.offset_x_pct = 0.0
                config.brand.offset_y_pct = 0.0
                changed = True
            elif el.element_id == "native:exif":
                config.exif.offset_x_pct = 0.0
                config.exif.offset_y_pct = 0.0
                changed = True
            elif el.element_id == "native:signature":
                config.signature.offset_x_pct = 0.0
                config.signature.offset_y_pct = 0.0
                changed = True
            elif el.element_id.startswith("theme:"):
                parts = el.element_id.split(":", 2)
                if len(parts) == 3 and isinstance(config.theme.item_offsets, dict):
                    config.theme.item_offsets.pop(f"{parts[1]}:{parts[2]}", None)
                    config.theme.item_offsets.pop(parts[2], None)
                    changed = True
            elif el.element_id.startswith("ai:"):
                # Center AI element cleanly in its region
                rr = el.region_rect
                dx = rr.center().x() - el.rect.center().x()
                dy = rr.center().y() - el.rect.center().y()
                changed = apply_canvas_delta_to_config(config, layout, el, dx, dy) or changed
        return changed

    if len(selected) == 1:
        el = selected[0]
        target = el.region_rect if (el.region_rect.width() > 2 and el.region_rect.height() > 2) else QRectF(
            0.0, 0.0, float(layout.canvas_w), float(layout.canvas_h)
        )
        pad_x = max(4.0, target.width() * 0.025) if el.element_id.startswith("native:") else 0.0
        pad_y = max(4.0, target.height() * 0.08) if el.element_id.startswith("native:") else 0.0
        dx, dy = 0.0, 0.0
        if action == "left":
            dx = (target.left() + pad_x) - el.rect.left()
        elif action == "h_center":
            dx = target.center().x() - el.rect.center().x()
        elif action == "right":
            dx = (target.right() - pad_x) - el.rect.right()
        elif action == "top":
            dy = (target.top() + pad_y) - el.rect.top()
        elif action == "v_center":
            dy = target.center().y() - el.rect.center().y()
        elif action == "bottom":
            dy = (target.bottom() - pad_y) - el.rect.bottom()
        return apply_canvas_delta_to_config(config, layout, el, dx, dy)

    # Multi-selection (2+ components): align all selected components relative to their group bounding box!
    group = _union_rect([el.rect for el in selected])
    changed = False
    for el in selected:
        dx, dy = 0.0, 0.0
        if action == "left":
            dx = group.left() - el.rect.left()
        elif action == "h_center":
            dx = group.center().x() - el.rect.center().x()
        elif action == "right":
            dx = group.right() - el.rect.right()
        elif action == "top":
            dy = group.top() - el.rect.top()
        elif action == "v_center":
            dy = group.center().y() - el.rect.center().y()
        elif action == "bottom":
            dy = group.bottom() - el.rect.bottom()
        if apply_canvas_delta_to_config(config, layout, el, dx, dy):
            changed = True
    return changed
