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
