"""Standalone Xuanjin (素玄 · 国潮鎏金) vector UI & artwork engine for Weasel Control Hub.

Loads high-resolution Xuanjin artwork (assets/xuanjin_day.jpg & assets/xuanjin_night.jpg)
with 2x HiDPI scaling, bottom-right anchoring, seamless top silk-paper extension,
subtracted soft drop shadow, and minimalist 1px gold hairline border.
Zero external dependencies beyond PySide6. MIT Licensed.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional, Tuple

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtSvg import QSvgRenderer

BASE_DIR = Path(__file__).resolve().parent

_DAY_BACKDROPS = ("assets/xuanjin_day.jpg", "assets/xuanjin_day.png", "素配图.jpg")
_NIGHT_BACKDROPS = ("assets/xuanjin_night.jpg", "assets/xuanjin_night.png", "玄配图.jpg")

SVG_ICONS: Dict[str, str] = {
    "launcher_logo": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="3" y="3" width="18" height="18" rx="4"/>'
        '<path d="M12 7v10M7 12h10"/>'
        '<circle cx="12" cy="12" r="2.2" fill="currentColor"/>'
        "</svg>"
    ),
    "moon": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M21 12.79A9 9 0 1 1 11.21 3a7 7 0 0 0 9.79 9.79z"/>'
        "</svg>"
    ),
    "palette": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="13.5" cy="6.5" r="0.8" fill="currentColor"/>'
        '<circle cx="17.5" cy="10.5" r="0.8" fill="currentColor"/>'
        '<circle cx="8.5" cy="7.5" r="0.8" fill="currentColor"/>'
        '<circle cx="6.5" cy="12.5" r="0.8" fill="currentColor"/>'
        '<path d="M12 2a10 10 0 0 0 0 20 2.5 2.5 0 0 0 2.5-2.5c0-.6-.2-1.1-.6-1.5-.4-.4-.6-.9-.6-1.5 '
        '0-1.1.9-2 2-2h2.2A4.5 4.5 0 0 0 22 10c0-4.4-4.5-8-10-8z"/>'
        "</svg>"
    ),
    "panel": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="3" y="3" width="7" height="7" rx="1.5"/>'
        '<rect x="14" y="3" width="7" height="7" rx="1.5"/>'
        '<rect x="3" y="14" width="7" height="7" rx="1.5"/>'
        '<rect x="14" y="14" width="7" height="7" rx="1.5"/>'
        "</svg>"
    ),
    "size": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M8.5 12h7M12 8.5v7"/>'
        "</svg>"
    ),
    "layers": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<polygon points="12 2 2 7 12 12 22 7 12 2"/>'
        '<polyline points="2 12 12 17 22 12"/>'
        '<polyline points="2 17 12 22 22 17"/>'
        "</svg>"
    ),
    "edit": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M12 20h9"/>'
        '<path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>'
        "</svg>"
    ),
    "settings": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 '
        '1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 '
        '2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 '
        '1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9'
        'a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 '
        '0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 '
        '0 0 0-1.51 1z"/>'
        "</svg>"
    ),
    "sliders": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/>'
        '<line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/>'
        '<line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/>'
        '<line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/>'
        '<line x1="17" y1="16" x2="23" y2="16"/>'
        "</svg>"
    ),
    "dock": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="3" y="4" width="18" height="16" rx="3"/>'
        '<line x1="3" y1="15" x2="21" y2="15"/>'
        "</svg>"
    ),
    "pin": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16h14v-.76a2 2 '
        '0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/>'
        "</svg>"
    ),
    "pin_filled": (
        '<svg viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1.5" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16h14v-.76a2 2 '
        '0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/>'
        "</svg>"
    ),
    "refresh": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<polyline points="23 4 23 10 17 10"/>'
        '<path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>'
        "</svg>"
    ),
    "restart": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/>'
        '<path d="M3 3v5h5"/>'
        "</svg>"
    ),
    "close": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.0" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<line x1="18" y1="6" x2="6" y2="18"/>'
        '<line x1="6" y1="6" x2="18" y2="18"/>'
        "</svg>"
    ),
    "chevron_down": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.0" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<polyline points="6 9 12 15 18 9"/>'
        "</svg>"
    ),
    "folder": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>'
        "</svg>"
    ),
    "cat_book": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/>'
        '<path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>'
        "</svg>"
    ),
}

_RENDERER_CACHE: Dict[tuple, QSvgRenderer] = {}


def draw_svg_on_painter(painter: QPainter, name: str, rect: QRectF, color: QColor | str = "#D8BA77") -> None:
    svg_tpl = SVG_ICONS.get(name, SVG_ICONS["settings"])
    hex_c = color.name() if isinstance(color, QColor) else str(color)
    key = (name, hex_c)
    renderer = _RENDERER_CACHE.get(key)
    if renderer is None:
        svg_data = svg_tpl.replace("currentColor", hex_c).encode("utf-8")
        renderer = QSvgRenderer(QByteArray(svg_data))
        _RENDERER_CACHE[key] = renderer
    renderer.render(painter, rect)


@lru_cache(maxsize=4)
def _load_backdrop_bundle(is_night: bool) -> Tuple[Optional[QImage], QColor]:
    """Load bundled Xuanjin backdrop artwork and sample its top silk-paper average color."""
    fallback = QColor("#11151B") if is_night else QColor("#FDF7EF")
    cands = _NIGHT_BACKDROPS if is_night else _DAY_BACKDROPS
    path: Optional[Path] = None
    for rel in cands:
        p = BASE_DIR / rel
        if p.is_file():
            path = p
            break
    if path is None:
        return None, fallback

    img = QImage(str(path))
    if img.isNull():
        return None, fallback
    img = img.convertToFormat(QImage.Format.Format_ARGB32)

    iw, ih = img.width(), img.height()
    r = g = b = cnt = 0
    step_x = max(1, iw // 24)
    step_y = max(1, int(ih * 0.17) // 12)
    for y in range(int(ih * 0.04), max(int(ih * 0.04) + 1, int(ih * 0.20)), step_y):
        for x in range(int(iw * 0.08), max(int(iw * 0.08) + 1, int(iw * 0.92)), step_x):
            c = img.pixelColor(x, y)
            r += c.red()
            g += c.green()
            b += c.blue()
            cnt += 1
    avg_c = QColor(r // cnt, g // cnt, b // cnt) if cnt > 0 else fallback
    return img, avg_c


def _paint_card_artwork(painter: QPainter, card_rect: QRectF, is_night: bool, dpr: float = 2.0) -> None:
    """Paint Xuanjin HD artwork inside card_rect with bottom-right anchor and seamless top extension."""
    img, bg_color = _load_backdrop_bundle(is_night)
    painter.fillRect(card_rect, bg_color)

    if img is None:
        grad = QLinearGradient(card_rect.topLeft(), card_rect.bottomRight())
        if is_night:
            grad.setColorAt(0.0, QColor("#14181F"))
            grad.setColorAt(1.0, QColor("#0A0C10"))
        else:
            grad.setColorAt(0.0, QColor("#FFFEFC"))
            grad.setColorAt(1.0, QColor("#F3ECE0"))
        painter.fillRect(card_rect, grad)
        return

    w = card_rect.width()
    h = card_rect.height()
    ox = card_rect.left()
    oy = card_rect.top()
    iw, ih = float(img.width()), float(img.height())

    scale = w / iw
    draw_w = iw * scale
    draw_h = ih * scale
    if h < draw_h * 0.54:
        scale = max(h / (ih * 0.54), (w / iw) * 0.66)
        draw_w = iw * scale
        draw_h = ih * scale

    dx = w - draw_w
    dy = h - draw_h

    if dy > 0.5:
        top_strip_h = max(16, int(ih * 0.22))
        top_strip = img.copy(0, 0, int(iw), top_strip_h)
        ext_target = QRectF(ox + dx, oy, draw_w, dy + 14.0)
        painter.drawImage(ext_target, top_strip.mirrored(False, True))

        blend_h = min(28.0, dy + 10.0)
        seam_y = oy + max(0.0, dy - blend_h * 0.5)
        seam_grad = QLinearGradient(0.0, seam_y, 0.0, seam_y + blend_h)
        seam_grad.setColorAt(0.0, QColor(bg_color.red(), bg_color.green(), bg_color.blue(), 0))
        seam_grad.setColorAt(0.5, QColor(bg_color.red(), bg_color.green(), bg_color.blue(), 110))
        seam_grad.setColorAt(1.0, QColor(bg_color.red(), bg_color.green(), bg_color.blue(), 0))
        painter.fillRect(QRectF(ox, seam_y, w, blend_h), seam_grad)

    if dx > 0.5:
        left_strip_w = max(16, int(iw * 0.14))
        left_strip = img.copy(0, 0, left_strip_w, int(ih * 0.35))
        painter.drawImage(QRectF(ox, oy, dx + 12.0, h), left_strip)

    tw = max(1, int(round(draw_w * dpr)))
    th = max(1, int(round(draw_h * dpr)))
    scaled = img.scaled(tw, th, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    scaled.setDevicePixelRatio(dpr)
    painter.drawImage(QPointF(ox + dx, oy + dy), scaled)

    if dx > 0.5:
        lfade = QLinearGradient(ox + max(0.0, dx - 10.0), 0.0, ox + dx + 26.0, 0.0)
        lfade.setColorAt(0.0, bg_color)
        lfade.setColorAt(1.0, QColor(bg_color.red(), bg_color.green(), bg_color.blue(), 0))
        painter.fillRect(QRectF(ox + max(0.0, dx - 10.0), oy, 36.0, h), lfade)

    guard = QRadialGradient(ox + w * 0.14, oy + h * 0.94, max(w * 0.50, h * 0.22))
    a0 = 48 if is_night else 42
    guard.setColorAt(0.0, QColor(bg_color.red(), bg_color.green(), bg_color.blue(), a0))
    guard.setColorAt(0.60, QColor(bg_color.red(), bg_color.green(), bg_color.blue(), a0 // 3))
    guard.setColorAt(1.0, QColor(bg_color.red(), bg_color.green(), bg_color.blue(), 0))
    painter.fillRect(card_rect, guard)


def paint_xuanjin_card(painter: QPainter, width: int, height: int, theme: str = "night", radius: float = 10.0) -> QRectF:
    """Draw a Xuanjin (素玄 · 国潮鎏金) card with soft drop shadow, HD golden-cloud artwork, and 1px gold border."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    is_night = theme == "night"

    card_rect = QRectF(4.0, 4.0, max(12.0, width - 11.0), max(12.0, height - 11.0))
    xj_r = min(10.5, max(8.0, radius))
    card_path = QPainterPath()
    card_path.addRoundedRect(card_rect, xj_r, xj_r)

    sh_rgb = (0, 0, 0) if is_night else (96, 82, 58)
    for dy, expand, alpha in ((4.0, 2.4, 22 if is_night else 13), (1.8, 0.9, 34 if is_night else 20)):
        sh_rect = card_rect.adjusted(-expand * 0.5, dy - 0.3, expand, dy + expand * 0.6)
        sh_path = QPainterPath()
        sh_path.addRoundedRect(sh_rect, xj_r + 1.0, xj_r + 1.0)
        painter.fillPath(sh_path.subtracted(card_path), QColor(sh_rgb[0], sh_rgb[1], sh_rgb[2], alpha))

    painter.save()
    painter.setClipPath(card_path)
    _paint_card_artwork(painter, card_rect, is_night=is_night, dpr=2.0)
    painter.restore()

    gold_outer = QColor("#D8BA77" if is_night else "#B58F44")
    gold_outer.setAlpha(118 if is_night else 138)
    painter.setPen(QPen(gold_outer, 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(card_path)
    return card_rect
