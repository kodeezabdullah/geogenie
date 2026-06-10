# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie LayoutGenerator
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 Builds QgsPrintLayout map templates programmatically for the AI Auto Layout
 flow: an A4 page with a map item, title, dynamic date, legend, scale bar,
 north arrow, and a GeoGenie attribution, saved as a .qpt template through
 QgsReadWriteContext. Also renders low resolution PNG previews of saved
 templates for the approval dialog. Everything here must run on the main
 thread because QgsLayout objects are not thread safe; generation is fast
 enough that no worker is needed. No network calls happen anywhere here.
"""

import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtXml import QDomDocument
from qgis.core import (
    QgsApplication,
    QgsLayoutExporter,
    QgsLayoutItemLabel,
    QgsLayoutItemLegend,
    QgsLayoutItemMap,
    QgsLayoutItemPicture,
    QgsLayoutItemScaleBar,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsPrintLayout,
    QgsProject,
    QgsReadWriteContext,
    QgsRectangle,
    QgsUnitTypes,
)


class LayoutGenerator:
    """Generate .qpt layout templates and render PNG previews of them.

    generate_layout builds a complete print layout from a plan dictionary and
    saves it as a template; render_thumbnail loads a saved template into a
    temporary layout and exports a low resolution preview image. Both must be
    called from the main thread only.
    """

    landscape_page_size = (297.0, 210.0)
    portrait_page_size = (210.0, 297.0)
    thumbnail_dpi = 50

    def build_title_text(self, plan_dictionary):
        """Derive the map title from the plan's area and first analysis.

        Short analysis names (NDVI, NDWI) are upper cased; longer phrases are
        title cased. An empty area falls back to "Map".

        :param plan_dictionary: The approved plan dictionary.
        :type plan_dictionary: dict

        :returns: A title such as "Lahore — NDVI Analysis".
        :rtype: str
        """
        area_name = str(plan_dictionary.get("area", "")).strip()
        if not area_name:
            area_name = "Map"
        analysis_list = list(plan_dictionary.get("analysis", []))
        if analysis_list:
            analysis_name = str(analysis_list[0]).strip()
            if len(analysis_name) <= 5:
                analysis_text = analysis_name.upper() + " Analysis"
            else:
                analysis_text = analysis_name.title() + " Analysis"
        else:
            analysis_text = "Analysis"
        return area_name + " — " + analysis_text

    def find_north_arrow_svg(self):
        """Locate the standard QGIS north arrow SVG via the app's svg paths.

        Every directory reported by QgsApplication.svgPaths() is walked and
        the first SVG whose name contains "northarrow" (underscores ignored)
        wins. An empty string means no arrow was found and the caller should
        fall back to a plain "N" label.

        :returns: The full SVG path, or an empty string when none was found.
        :rtype: str
        """
        for svg_directory in QgsApplication.svgPaths():
            if not os.path.isdir(svg_directory):
                continue
            for walk_root, walk_directories, walk_file_names in os.walk(svg_directory):
                for walk_file_name in walk_file_names:
                    lowered_name = walk_file_name.lower().replace("_", "")
                    if lowered_name.endswith(".svg") and "northarrow" in lowered_name:
                        return os.path.join(walk_root, walk_file_name)
        return ""

    def generate_layout(self, plan_dictionary, template_path, variation_index=0):
        """Build a print layout for the plan and save it as a .qpt template.

        Even variation indexes produce an A4 landscape page with a left
        aligned title and a right hand sidebar (legend, north arrow, scale
        bar); odd indexes produce an A4 portrait page with a centred title
        and the furniture below the map, so Regenerate shows the user a
        visibly different option. The map extent is a placeholder; generated
        pipelines set the real extent from the analysis result layer at
        export time. The templates folder is created when missing.

        :param plan_dictionary: The approved plan dictionary.
        :type plan_dictionary: dict
        :param template_path: The .qpt file path to write.
        :type template_path: str
        :param variation_index: Increments on every Regenerate click.
        :type variation_index: int

        :returns: The template path that was written.
        :rtype: str

        :raises RuntimeError: When the template file could not be written.
        """
        use_portrait = variation_index % 2 == 1
        if use_portrait:
            page_width = self.portrait_page_size[0]
            page_height = self.portrait_page_size[1]
        else:
            page_width = self.landscape_page_size[0]
            page_height = self.landscape_page_size[1]

        print_layout = QgsPrintLayout(QgsProject.instance())
        print_layout.initializeDefaults()
        first_page = print_layout.pageCollection().page(0)
        first_page.setPageSize(
            QgsLayoutSize(page_width, page_height, QgsUnitTypes.LayoutMillimeters))

        title_label = QgsLayoutItemLabel(print_layout)
        title_label.setText(self.build_title_text(plan_dictionary))
        title_font = QFont()
        title_font.setPointSize(22)
        title_font.setBold(True)
        title_label.setFont(title_font)
        if use_portrait:
            title_label.setHAlign(Qt.AlignmentFlag.AlignHCenter)
        title_label.attemptMove(
            QgsLayoutPoint(10, 6, QgsUnitTypes.LayoutMillimeters))
        title_label.attemptResize(
            QgsLayoutSize(page_width - 20, 14, QgsUnitTypes.LayoutMillimeters))
        print_layout.addLayoutItem(title_label)

        date_label = QgsLayoutItemLabel(print_layout)
        date_label.setText("Generated: [% format_date(now(), 'yyyy-MM-dd') %]")
        date_font = QFont()
        date_font.setPointSize(10)
        date_label.setFont(date_font)
        if use_portrait:
            date_label.setHAlign(Qt.AlignmentFlag.AlignHCenter)
        date_label.attemptMove(
            QgsLayoutPoint(10, 21, QgsUnitTypes.LayoutMillimeters))
        date_label.attemptResize(
            QgsLayoutSize(page_width - 20, 7, QgsUnitTypes.LayoutMillimeters))
        print_layout.addLayoutItem(date_label)

        if use_portrait:
            map_width = page_width - 20
            map_height = page_height - 130
        else:
            map_width = page_width - 95
            map_height = page_height - 40
        map_item = QgsLayoutItemMap(print_layout)
        map_item.setFrameEnabled(True)
        map_item.attemptMove(
            QgsLayoutPoint(10, 30, QgsUnitTypes.LayoutMillimeters))
        map_item.attemptResize(
            QgsLayoutSize(map_width, map_height, QgsUnitTypes.LayoutMillimeters))
        # Placeholder extent; pipelines replace it with the result layer
        # extent at export time.
        map_item.setExtent(QgsRectangle(-180.0, -90.0, 180.0, 90.0))
        print_layout.addLayoutItem(map_item)

        if use_portrait:
            legend_position = QgsLayoutPoint(10, 32 + map_height, QgsUnitTypes.LayoutMillimeters)
            legend_size = QgsLayoutSize(90, 50, QgsUnitTypes.LayoutMillimeters)
            north_position = QgsLayoutPoint(110, 32 + map_height, QgsUnitTypes.LayoutMillimeters)
            scale_bar_position = QgsLayoutPoint(110, 56 + map_height, QgsUnitTypes.LayoutMillimeters)
            attribution_position = QgsLayoutPoint(10, page_height - 8, QgsUnitTypes.LayoutMillimeters)
        else:
            sidebar_x = page_width - 80
            legend_position = QgsLayoutPoint(sidebar_x, 30, QgsUnitTypes.LayoutMillimeters)
            legend_size = QgsLayoutSize(70, 70, QgsUnitTypes.LayoutMillimeters)
            north_position = QgsLayoutPoint(sidebar_x, 104, QgsUnitTypes.LayoutMillimeters)
            scale_bar_position = QgsLayoutPoint(sidebar_x, 128, QgsUnitTypes.LayoutMillimeters)
            attribution_position = QgsLayoutPoint(sidebar_x, page_height - 12, QgsUnitTypes.LayoutMillimeters)

        legend_item = QgsLayoutItemLegend(print_layout)
        legend_item.setLinkedMap(map_item)
        legend_item.setTitle("Legend")
        legend_item.attemptMove(legend_position)
        legend_item.attemptResize(legend_size)
        print_layout.addLayoutItem(legend_item)

        north_arrow_svg_path = self.find_north_arrow_svg()
        if north_arrow_svg_path:
            north_arrow_item = QgsLayoutItemPicture(print_layout)
            north_arrow_item.setPicturePath(north_arrow_svg_path)
            north_arrow_item.attemptMove(north_position)
            north_arrow_item.attemptResize(
                QgsLayoutSize(18, 18, QgsUnitTypes.LayoutMillimeters))
            print_layout.addLayoutItem(north_arrow_item)
        else:
            north_label = QgsLayoutItemLabel(print_layout)
            north_label.setText("N")
            north_font = QFont()
            north_font.setPointSize(18)
            north_font.setBold(True)
            north_label.setFont(north_font)
            north_label.attemptMove(north_position)
            north_label.attemptResize(
                QgsLayoutSize(18, 18, QgsUnitTypes.LayoutMillimeters))
            print_layout.addLayoutItem(north_label)

        scale_bar_item = QgsLayoutItemScaleBar(print_layout)
        scale_bar_item.setStyle("Single Box")
        scale_bar_item.setLinkedMap(map_item)
        scale_bar_item.applyDefaultSettings()
        scale_bar_item.applyDefaultSize()
        scale_bar_item.attemptMove(scale_bar_position)
        print_layout.addLayoutItem(scale_bar_item)

        attribution_label = QgsLayoutItemLabel(print_layout)
        attribution_label.setText("Generated by GeoGenie")
        attribution_font = QFont()
        attribution_font.setPointSize(7)
        attribution_label.setFont(attribution_font)
        attribution_label.attemptMove(attribution_position)
        attribution_label.attemptResize(
            QgsLayoutSize(60, 6, QgsUnitTypes.LayoutMillimeters))
        print_layout.addLayoutItem(attribution_label)

        templates_directory = os.path.dirname(template_path)
        if templates_directory:
            os.makedirs(templates_directory, exist_ok=True)
        if not print_layout.saveAsTemplate(template_path, QgsReadWriteContext()):
            raise RuntimeError("Could not write layout template: " + template_path)
        return template_path

    def render_thumbnail(self, template_path, png_path):
        """Export a low resolution PNG preview of a saved .qpt template.

        The template is loaded into a temporary print layout that is never
        added to the project's layout manager, then exported at thumbnail
        resolution through QgsLayoutExporter.

        :param template_path: The .qpt file to preview.
        :type template_path: str
        :param png_path: The PNG file path to write.
        :type png_path: str

        :returns: The PNG path that was written.
        :rtype: str

        :raises RuntimeError: When the template cannot be read or rendered.
        """
        template_document = QDomDocument()
        with open(template_path, "r", encoding="utf-8") as template_file:
            template_document.setContent(template_file.read())

        preview_layout = QgsPrintLayout(QgsProject.instance())
        if not preview_layout.loadFromTemplate(template_document, QgsReadWriteContext()):
            raise RuntimeError("Could not load layout template: " + template_path)

        layout_exporter = QgsLayoutExporter(preview_layout)
        image_settings = QgsLayoutExporter.ImageExportSettings()
        image_settings.dpi = self.thumbnail_dpi
        export_result = layout_exporter.exportToImage(png_path, image_settings)
        if export_result != QgsLayoutExporter.Success:
            raise RuntimeError(
                "Could not render the layout preview (export code "
                + str(export_result) + ")")
        return png_path
