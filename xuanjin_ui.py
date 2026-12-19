"""Standalone Xuanjin (素玄 · 国潮鎏金) vector UI & icon engine for Weasel Control Hub.

Zero external dependencies beyond PySide6. MIT Licensed.
"""

from __future__ import annotations

import math
from typing import Dict

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtSvg import QSvgRenderer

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
        'a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 '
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


def paint_xuanjin_card(painter: QPainter, width: int, height: int, theme: str = "night", radius: float = 10.0) -> QRectF:
    """Draw a refined Xuanjin (素玄 · 国潮鎏金) card with soft drop shadow, golden cloud accent, and 1px gold hairline."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    is_night = theme == "night"

    card_rect = QRectF(4.0, 4.0, max(12.0, width - 11.0), max(12.0, height - 11.0))
    xj_r = min(10.5, max(8.0, radius))
    card_path = QPainterPath()
    card_path.addRoundedRect(card_rect, xj_r, xj_r)

    # Subtracted soft drop shadow
    sh_rgb = (0, 0, 0) if is_night else (96, 82, 58)
    for dy, expand, alpha in ((4.0, 2.4, 22 if is_night else 13), (1.8, 0.9, 34 if is_night else 20)):
        sh_rect = card_rect.adjusted(-expand * 0.5, dy - 0.3, expand, dy + expand * 0.6)
        sh_path = QPainterPath()
        sh_path.addRoundedRect(sh_rect, xj_r + 1.0, xj_r + 1.0)
        painter.fillPath(sh_path.subtracted(card_path), QColor(sh_rgb[0], sh_rgb[1], sh_rgb[2], alpha))

    # Card base fill
    painter.save()
    painter.setClipPath(card_path)
    bg_grad = QLinearGradient(card_rect.topLeft(), card_rect.bottomLeft())
    if is_night:
        bg_grad.setColorAt(0.0, QColor("#12171E"))
        bg_grad.setColorAt(0.6, QColor("#10141A"))
        bg_grad.setColorAt(1.0, QColor("#161B23"))
    else:
        bg_grad.setColorAt(0.0, QColor("#FEF9F1"))
        bg_grad.setColorAt(0.6, QColor("#FAF3E6"))
        bg_grad.setColorAt(1.0, QColor("#F4EAD8"))
    painter.fillRect(card_rect, bg_grad)

    # Subtle radial gold glow near bottom-right
    glow = QRadialGradient(
        QPointF(card_rect.right() - card_rect.width() * 0.22, card_rect.bottom() - card_rect.height() * 0.08),
        card_rect.width() * 0.65,
    )
    if is_night:
        glow.setColorAt(0.0, QColor(216, 186, 119, 34))
        glow.setColorAt(0.55, QColor(180, 140, 68, 14))
        glow.setColorAt(1.0, QColor(180, 140, 68, 0))
    else:
        glow.setColorAt(0.0, QColor(196, 158, 82, 46))
        glow.setColorAt(0.55, QColor(196, 158, 82, 16))
        glow.setColorAt(1.0, QColor(196, 158, 82, 0))
    painter.fillRect(card_rect, glow)

    # Decorative flowing golden cloud ribbon lines at the bottom
    base_y = card_rect.bottom() - 48.0
    w = card_rect.width()
    for layer, (amp, freq, phase, alpha, pen_w) in enumerate(
        (
            (18.0, 2.1, 0.4, 52 if is_night else 68, 1.3),
            (13.0, 2.8, 1.8, 36 if is_night else 48, 1.0),
            (9.0, 3.6, 3.1, 24 if is_night else 34, 0.8),
        )
    ):
        wave = QPainterPath()
        steps = 48
        for i in range(steps + 1):
            t = i / steps
            x = card_rect.left() + t * w
            y = base_y + layer * 14.0 + math.sin(t * math.pi * freq + phase) * amp
            if i == 0:
                wave.moveTo(x, y)
            else:
                wave.lineTo(x, y)
        gold_line = QColor("#D8BA77" if is_night else "#B58F44")
        gold_line.setAlpha(alpha)
        painter.setPen(QPen(gold_line, pen_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(wave)

    painter.restore()

    # Minimalist 1px gold hairline outer border
    gold_outer = QColor("#D8BA77" if is_night else "#B58F44")
    gold_outer.setAlpha(118 if is_night else 138)
    painter.setPen(QPen(gold_outer, 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(card_path)
    return card_rect
