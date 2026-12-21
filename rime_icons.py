"""小狼毫专属图标集（官方原版小狼毫徽标素玄着色 + 全条统一纯矢量 SVG）."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_MASK_PATH = Path(__file__).resolve().parent / "weasel_glyph_mask.png"
_MASK_IMG: Optional[QImage] = None
_TINT_CACHE: Dict[tuple, QPixmap] = {}

RIME_SVGS: Dict[str, str] = {
    # 兜底矢量（当 weasel_glyph_mask.png 缺失时使用）
    "wolf_brush": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="4.5" y="7.2" width="15" height="7.6" rx="1.6"/>'
        '<line x1="12" y1="3.4" x2="12" y2="20.6"/>'
        "</svg>"
    ),
    "wolf_seal_vert": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="4.5" y="7.2" width="15" height="7.6" rx="1.6"/>'
        '<line x1="12" y1="3.4" x2="12" y2="20.6"/>'
        "</svg>"
    ),
    # 统一矢量 SVG「中」字
    "lang_zh": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="4.5" y="7.2" width="15" height="7.6" rx="1.6"/>'
        '<line x1="12" y1="3.4" x2="12" y2="20.6"/>'
        "</svg>"
    ),
    # 统一矢量 SVG「En」英文字标
    "lang_en": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M10.2 6.4H4.6V17.6H10.4"/>'
        '<line x1="4.8" y1="12.0" x2="9.4" y2="12.0"/>'
        '<path d="M13.6 17.6V10.6"/>'
        '<path d="M13.6 12.8C13.6 11.2 14.9 10.4 16.5 10.4C18.2 10.4 19.2 11.5 19.2 13.2V17.6"/>'
        "</svg>"
    ),
    # 统一矢量 SVG 中文标点「。，」
    "punct_zh": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="7.4" cy="14.2" r="2.7"/>'
        '<circle cx="16.4" cy="12.8" r="1.5" fill="currentColor" stroke="none"/>'
        '<path d="M17.3 13.3C17.4 15.6 16.2 17.2 14.6 18.0"/>'
        "</svg>"
    ),
    # 统一矢量 SVG 英文标点「. ,」
    "punct_en": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="7.8" cy="14.8" r="1.65" fill="currentColor" stroke="none"/>'
        '<circle cx="16.2" cy="14.2" r="1.55" fill="currentColor" stroke="none"/>'
        '<path d="M16.8 14.8C16.8 16.6 15.8 17.8 14.6 18.4"/>'
        "</svg>"
    ),
    # 标准全键盘 SVG
    "soft_keyboard": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.68" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="2.2" y="5.2" width="19.6" height="13.6" rx="2.8"/>'
        '<line x1="5.6" y1="9.2" x2="7.2" y2="9.2"/>'
        '<line x1="9.6" y1="9.2" x2="11.2" y2="9.2"/>'
        '<line x1="13.6" y1="9.2" x2="15.2" y2="9.2"/>'
        '<line x1="17.2" y1="9.2" x2="18.6" y2="9.2"/>'
        '<line x1="6.4" y1="12.4" x2="8.0" y2="12.4"/>'
        '<line x1="10.4" y1="12.4" x2="12.0" y2="12.4"/>'
        '<line x1="14.4" y1="12.4" x2="16.0" y2="12.4"/>'
        '<line x1="17.8" y1="12.4" x2="18.6" y2="12.4"/>'
        '<line x1="7.4" y1="15.6" x2="16.6" y2="15.6" stroke-width="1.95"/>'
        "</svg>"
    ),
    # 语音输入（静息麦克风 & 录音跃动声波）
    "voice_mic": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="9" y="3.2" width="6" height="10.8" rx="3"/>'
        '<path d="M5.2 11.2a6.8 6.8 0 0 0 13.6 0"/>'
        '<line x1="12" y1="18" x2="12" y2="21"/>'
        '<line x1="9" y1="21" x2="15" y2="21"/>'
        "</svg>"
    ),
    "voice_wave": (
        '<svg viewBox="0 0 24 24" fill="currentColor" stroke="none">'
        '<rect x="4" y="8" width="3" height="8" rx="1.5"/>'
        '<rect x="10.5" y="4" width="3" height="16" rx="1.5"/>'
        '<rect x="17" y="7" width="3" height="10" rx="1.5"/>'
        "</svg>"
    ),
    # 中枢设置
    "sliders": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.68" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<line x1="4" y1="6.5" x2="20" y2="6.5"/>'
        '<circle cx="9" cy="6.5" r="2.0" fill="currentColor"/>'
        '<line x1="4" y1="12" x2="20" y2="12"/>'
        '<circle cx="15.5" cy="12" r="2.0" fill="currentColor"/>'
        '<line x1="4" y1="17.5" x2="20" y2="17.5"/>'
        '<circle cx="10.5" cy="17.5" r="2.0" fill="currentColor"/>'
        "</svg>"
    ),
    # 关闭
    "close": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<line x1="17.5" y1="6.5" x2="6.5" y2="17.5"/>'
        '<line x1="6.5" y1="6.5" x2="17.5" y2="17.5"/>'
        "</svg>"
    ),
    "moon": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>'
        "</svg>"
    ),
    "palette": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="13.5" cy="6.5" r="0.8" fill="currentColor"/><circle cx="17.5" cy="10.5" r="0.8" fill="currentColor"/>'
        '<circle cx="8.5" cy="7.5" r="0.8" fill="currentColor"/><circle cx="6.5" cy="12.5" r="0.8" fill="currentColor"/>'
        '<path d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.93 0 1.5-.67 1.5-1.5 0-.39-.15-.74-.39-1.01-.23-.26-.38-.61-.38-.99 0-.83.67-1.5 1.5-1.5H16c3.31 0 6-2.69 6-6 0-4.96-4.49-9-10-9z"/>'
        "</svg>"
    ),
    "panel": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="3" y="4" width="18" height="16" rx="2.5"/><line x1="3" y1="10" x2="21" y2="10"/>'
        "</svg>"
    ),
    "size": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<polyline points="4 7 4 4 20 4 20 7"/><line x1="9" y1="20" x2="15" y2="20"/><line x1="12" y1="4" x2="12" y2="20"/>'
        "</svg>"
    ),
    "edit": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>'
        "</svg>"
    ),
    "dock": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="3" y="3" width="18" height="18" rx="4.5"/>'
        "</svg>"
    ),
    "layers": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 12 12 17 22 12"/><polyline points="2 17 12 22 22 17"/>'
        "</svg>"
    ),
    "settings": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>'
        "</svg>"
    ),
    "pin": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<line x1="12" y1="17" x2="12" y2="22"/><path d="M5 17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24Z"/>'
        "</svg>"
    ),
    "pin_filled": (
        '<svg viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1.5" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<line x1="12" y1="17" x2="12" y2="22"/><path d="M5 17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24Z"/>'
        "</svg>"
    ),
    "refresh": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>'
        "</svg>"
    ),
    "chevron_down": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.0" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<polyline points="6 9 12 15 18 9"/>'
        "</svg>"
    ),
    "cat_book": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>'
        "</svg>"
    ),
    "restart": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>'
        "</svg>"
    ),
    "folder": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>'
        "</svg>"
    ),
    "power": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M18.36 6.64a9 9 0 1 1-12.73 0"/><line x1="12" y1="2" x2="12" y2="12"/>'
        "</svg>"
    ),
    "mcp_link": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M10 13a5 5 0 0 0 7.07 0l2.83-2.83a5 5 0 0 0-7.07-7.07L11.2 4.7"/>'
        '<path d="M14 11a5 5 0 0 0-7.07 0L4.1 13.83a5 5 0 0 0 7.07 7.07L12.8 19.3"/>'
        "</svg>"
    ),
    "copy": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="9" y="9" width="11" height="11" rx="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
        "</svg>"
    ),
    "check": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.95" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<polyline points="20 6 9 17 4 12"/>'
        "</svg>"
    ),
}

_CACHE: Dict[tuple, QSvgRenderer] = {}


def _get_tinted_weasel_pixmap(hex_c: str, target_px: int) -> Optional[QPixmap]:
    global _MASK_IMG
    if _MASK_IMG is None:
        if _MASK_PATH.exists():
            img = QImage(str(_MASK_PATH))
            if not img.isNull():
                _MASK_IMG = img.convertToFormat(QImage.Format.Format_RGBA8888)
    if _MASK_IMG is None:
        return None

    # 以 2x 超采样缓存，高 DPI 下绝对锐利
    px = max(32, min(192, int(target_px)))
    key = (hex_c, px)
    cached = _TINT_CACHE.get(key)
    if cached is not None:
        return cached

    scaled = _MASK_IMG.scaled(
        px,
        px,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    tinted = QImage(scaled.size(), QImage.Format.Format_RGBA8888)
    tinted.fill(Qt.GlobalColor.transparent)
    tp = QPainter(tinted)
    tp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    tp.drawImage(0, 0, scaled)
    tp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    tp.fillRect(tinted.rect(), QColor(hex_c))
    tp.end()

    pix = QPixmap.fromImage(tinted)
    _TINT_CACHE[key] = pix
    return pix


def draw_rime_svg(painter: QPainter, name: str, rect: QRectF, color: QColor | str = "#D8BA77") -> None:
    hex_c = color.name() if isinstance(color, QColor) else str(color)

    # 官方原版小狼毫徽标（统一素玄单色着色）
    if name in ("wolf_brush", "wolf_seal_vert"):
        side = min(rect.width(), rect.height())
        pix = _get_tinted_weasel_pixmap(hex_c, int(round(side * 2.5)))
        if pix is not None:
            sq = QRectF(
                rect.center().x() - side / 2.0,
                rect.center().y() - side / 2.0,
                side,
                side,
            )
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(sq, pix, QRectF(pix.rect()))
            painter.restore()
            return

    tpl = RIME_SVGS.get(name, RIME_SVGS["wolf_brush"])
    key = (name, hex_c)
    renderer = _CACHE.get(key)
    if renderer is None:
        renderer = QSvgRenderer(QByteArray(tpl.replace("currentColor", hex_c).encode("utf-8")))
        _CACHE[key] = renderer
    renderer.render(painter, rect)
