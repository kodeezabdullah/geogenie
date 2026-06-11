# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie Icons
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 Inline SVG icon set. Every icon is an SVG string with a {color} placeholder
 for its stroke or fill, rendered to QIcon through QSvgRenderer so the same
 glyph works in dark and light QGIS themes by recoloring. No external files,
 no QML, no web views; QSvgRenderer ships with every QGIS build via
 qgis.PyQt.QtSvg. Rendered icons are cached per (name, color) pair.

 Standard sizes: 16px inline glyphs, 20px buttons, 48px the empty-state
 brand mark.
"""

from qgis.PyQt.QtCore import QByteArray, Qt
from qgis.PyQt.QtGui import QIcon, QPainter, QPixmap
from qgis.PyQt.QtSvg import QSvgRenderer

ICON_SIZE_INLINE = 16
ICON_SIZE_BUTTON = 20
ICON_SIZE_BRAND = 48

_stroke_attributes = (
    'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round"')

# Feather-style 24x24 stroke icons, plus the filled genie-lamp brand mark.
icon_svgs = {
    "send": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M22 2 11 13"/><path d="M22 2 15 22 11 13 2 9 22 2z"/>'
        '</svg>'),
    "new-chat": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7'
        ' 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8'
        ' 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8z"/>'
        '<path d="M12 8.5v6"/><path d="M9 11.5h6"/>'
        '</svg>'),
    "gear": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<circle cx="12" cy="12" r="3.2"/>'
        '<path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3'
        'M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M18.7 5.3l-2.1 2.1M7.4 16.6l-2.1 2.1"/>'
        '</svg>'),
    "run": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        'fill="{color}" stroke="{color}" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M7 5v14l12-7z"/>'
        '</svg>'),
    "view": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7-11-7-11-7z"/>'
        '<circle cx="12" cy="12" r="3"/>'
        '</svg>'),
    "view-off": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8'
        ' a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4'
        'c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19"/>'
        '<path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/>'
        '<path d="M1 1l22 22"/>'
        '</svg>'),
    "edit": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M12 20h9"/>'
        '<path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4 12.5-12.5z"/>'
        '</svg>'),
    "delete": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M3 6h18"/>'
        '<path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/>'
        '<path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>'
        '<path d="M10 11v6M14 11v6"/>'
        '</svg>'),
    "download": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<path d="M7 10l5 5 5-5"/><path d="M12 15V3"/>'
        '</svg>'),
    "search": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<circle cx="11" cy="11" r="8"/><path d="M21 21l-4.35-4.35"/>'
        '</svg>'),
    "refresh": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M23 4v6h-6"/><path d="M1 20v-6h6"/>'
        '<path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10"/>'
        '<path d="M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/>'
        '</svg>'),
    "folder-open": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5'
        'l2 3h9a2 2 0 0 1 2 2z"/>'
        '</svg>'),
    "layout": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<rect x="3" y="3" width="18" height="18" rx="2"/>'
        '<path d="M3 9h18"/><path d="M9 21V9"/>'
        '</svg>'),
    "schedule": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>'
        '</svg>'),
    "check": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M20 6 9 17l-5-5"/>'
        '</svg>'),
    "warning": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0'
        ' 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/>'
        '<path d="M12 9v4"/><path d="M12 17h.01"/>'
        '</svg>'),
    "error": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M15 9l-6 6"/><path d="M9 9l6 6"/>'
        '</svg>'),
    "chevron-right": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M9 18l6-6-6-6"/>'
        '</svg>'),
    "chevron-down": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<path d="M6 9l6 6 6-6"/>'
        '</svg>'),
    "copy": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        + _stroke_attributes + '>'
        '<rect x="9" y="9" width="13" height="13" rx="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
        '</svg>'),
    # The brand mark: a simple geometric genie lamp silhouette (body with
    # spout, lid and knob, base curve) drawn as filled shapes.
    "genie-lamp": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        'fill="{color}" stroke="none">'
        '<path d="M3.5 12.6 C3.5 16.2 6.6 18.6 10.7 18.6 C13.8 18.6 16.2 17.1'
        ' 17.2 14.6 L20.7 13.1 L19.7 10.6 L16.9 11.7 C16.4 10.3 15.1 9.3'
        ' 13.5 8.9 L13.5 7.6 L9.5 7.6 L9.5 8.9 C5.9 9.4 3.5 10.7 3.5 12.6 Z"/>'
        '<rect x="9" y="5.4" width="5" height="1.7" rx="0.85"/>'
        '<circle cx="11.5" cy="3.9" r="1.2"/>'
        '<path d="M6.2 20.2 C8.2 21.4 13.2 21.4 15.2 20.2 L15.2 21.2 C13.2'
        ' 22.3 8.2 22.3 6.2 21.2 Z"/>'
        '</svg>'),
}

# Sizes baked into every QIcon so Qt always has a crisp raster to pick from.
_render_sizes = (16, 20, 24, 32, 48, 64)

_icon_cache = {}
_pixmap_cache = {}


def get_pixmap(icon_name, color, pixel_size):
    """Render one icon to a recolored QPixmap of the given square size.

    :param icon_name: A key of icon_svgs.
    :type icon_name: str
    :param color: The hex color substituted for the SVG stroke/fill.
    :type color: str
    :param pixel_size: The square pixmap size in pixels.
    :type pixel_size: int

    :returns: The rendered pixmap.
    :rtype: QPixmap
    """
    cache_key = (icon_name, color, pixel_size)
    if cache_key in _pixmap_cache:
        return _pixmap_cache[cache_key]

    svg_text = icon_svgs[icon_name].replace("{color}", color)
    svg_renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
    icon_pixmap = QPixmap(pixel_size, pixel_size)
    icon_pixmap.fill(Qt.GlobalColor.transparent)
    pixmap_painter = QPainter(icon_pixmap)
    pixmap_painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    svg_renderer.render(pixmap_painter)
    pixmap_painter.end()

    _pixmap_cache[cache_key] = icon_pixmap
    return icon_pixmap


def get_icon(icon_name, color):
    """Return a QIcon for an icon name recolored to a token color.

    The icon carries rasters at every standard size so it stays crisp at
    16px inline, 20px on buttons, and 48px as the brand mark. Results are
    cached per (name, color) pair.

    :param icon_name: A key of icon_svgs.
    :type icon_name: str
    :param color: The hex color substituted for the SVG stroke/fill.
    :type color: str

    :returns: The recolored icon.
    :rtype: QIcon
    """
    cache_key = (icon_name, color)
    if cache_key in _icon_cache:
        return _icon_cache[cache_key]

    built_icon = QIcon()
    for render_size in _render_sizes:
        built_icon.addPixmap(get_pixmap(icon_name, color, render_size))

    _icon_cache[cache_key] = built_icon
    return built_icon
