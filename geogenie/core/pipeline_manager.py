# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie PipelineManager
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 Turns an approved plan dictionary into a reusable standalone PyQGIS pipeline
 script plus a context JSON file, lists and deletes saved pipelines, runs a
 pipeline through subprocess with live output streaming, and generates a
 standalone scheduler script for Windows Task Scheduler or cron. Nothing here
 runs in the background; every action is user triggered. Subprocess runs are
 driven through a QThread worker so the QGIS UI never freezes.
"""

import json
import os
import subprocess
import sys
from datetime import datetime

from qgis.PyQt.QtCore import QThread, pyqtSignal

from .settings_manager import SettingsManager


class PipelineManager:
    """Create, list, delete, run, and schedule GeoGenie pipelines on disk.

    Every pipeline is a pair of files in the configured pipeline save path:
    <name>.py (a standalone PyQGIS script) and <name>.context.json (the full
    plan context with relative internal paths). A third optional file,
    <name>_scheduler.py, is a standalone runner the user registers with
    Windows Task Scheduler or cron themselves.
    """

    context_file_suffix = ".context.json"
    scheduler_file_suffix = "_scheduler.py"

    minimum_free_disk_bytes = 5 * 1024 * 1024 * 1024

    weekday_names = [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ]

    # cron weekday numbers where 0 is Sunday, indexed to match weekday_names.
    cron_weekday_numbers = [1, 2, 3, 4, 5, 6, 0]

    def __init__(self, settings_manager=None):
        """Construct the pipeline manager.

        :param settings_manager: Optional shared SettingsManager. A new one is
            created when none is supplied.
        :type settings_manager: SettingsManager
        """
        if settings_manager is None:
            self.settings_manager = SettingsManager()
        else:
            self.settings_manager = settings_manager

    def sanitize_pipeline_name(self, raw_pipeline_name):
        """Convert a plan pipeline name into a safe snake_case file name.

        Letters and digits are kept lowercased, every other character becomes
        an underscore, and runs of underscores collapse to one. An empty
        result falls back to "untitled_pipeline".

        :param raw_pipeline_name: The pipeline name from the plan dictionary.
        :type raw_pipeline_name: str

        :returns: A file system safe snake_case pipeline name.
        :rtype: str
        """
        collected_characters = []
        for character in str(raw_pipeline_name).strip().lower():
            if character.isalnum():
                collected_characters.append(character)
            else:
                collected_characters.append("_")
        sanitized_name = "".join(collected_characters)
        while "__" in sanitized_name:
            sanitized_name = sanitized_name.replace("__", "_")
        sanitized_name = sanitized_name.strip("_")
        if not sanitized_name:
            return "untitled_pipeline"
        return sanitized_name

    def resolve_time_intent_days(self, time_intent_value):
        """Resolve a plan time_intent value into a number of days.

        Integers pass through directly. Text descriptions are scanned for a
        leading count and a unit keyword (day, week, month, year). A plain
        "last month" style phrase with no number uses a count of one. When
        nothing can be parsed the default is 30 days.

        :param time_intent_value: The time_intent value from the plan.
        :type time_intent_value: object

        :returns: The window length in whole days.
        :rtype: int
        """
        if isinstance(time_intent_value, int):
            return time_intent_value

        intent_text = str(time_intent_value).lower()

        digit_characters = []
        for character in intent_text:
            if character.isdigit():
                digit_characters.append(character)
            elif digit_characters:
                break
        if digit_characters:
            unit_count = int("".join(digit_characters))
        else:
            unit_count = 1

        if "year" in intent_text:
            return unit_count * 365
        if "month" in intent_text:
            return unit_count * 30
        if "week" in intent_text:
            return unit_count * 7
        if "day" in intent_text:
            return unit_count
        return 30

    def layout_template_path(self, pipeline_name):
        """Return the full .qpt template path for a pipeline name.

        Templates live in a templates/ subfolder under the pipeline save
        path, one per pipeline, named after the sanitized pipeline name.

        :param pipeline_name: The sanitized pipeline name (file stem).
        :type pipeline_name: str

        :returns: The full layout template file path.
        :rtype: str
        """
        return os.path.join(
            self.settings_manager.get_pipeline_save_path(),
            "templates",
            pipeline_name + ".qpt")

    def layout_template_exists(self, pipeline_name):
        """Return whether the layout template for a pipeline is on disk.

        :param pipeline_name: The sanitized pipeline name (file stem).
        :type pipeline_name: str

        :returns: True when templates/<pipeline_name>.qpt exists.
        :rtype: bool
        """
        return os.path.exists(self.layout_template_path(pipeline_name))

    def coerce_plan_integer(self, plan_value, default_value):
        """Return a plan value as an integer, falling back to a default.

        :param plan_value: The raw plan value, possibly edited text.
        :type plan_value: object
        :param default_value: The value to use when conversion fails.
        :type default_value: int

        :returns: The integer value.
        :rtype: int
        """
        try:
            return int(plan_value)
        except (TypeError, ValueError):
            return default_value

    def build_analysis_section_lines(self, analysis_list, section_rule):
        """Build the ANALYSIS section lines for a generated pipeline script.

        When the plan's analysis list asks for ndvi or ndwi the section embeds
        a real, self-contained gdal plus numpy implementation matching the
        Analyzer module logic: it walks OUTPUT_DIR for Sentinel-2 JP2 bands
        (both L1C IMG_DATA and L2A R10m structures) or Landsat Collection 2
        Level 2 SR_B*.TIF bands, computes the normalised difference with a
        division guard, and writes a Float32 GeoTIFF with -9999 nodata. Any
        other requested analyses keep structured TODO comments.

        :param analysis_list: The analysis names from the plan dictionary.
        :type analysis_list: list
        :param section_rule: The comment rule line used between sections.
        :type section_rule: str

        :returns: The script lines for the ANALYSIS section.
        :rtype: list
        """
        analysis_names = [str(analysis_item) for analysis_item in analysis_list]
        lowered_names = [analysis_name.lower() for analysis_name in analysis_names]
        wants_ndvi = any("ndvi" in lowered_name for lowered_name in lowered_names)
        wants_ndwi = any("ndwi" in lowered_name for lowered_name in lowered_names)

        section_lines = [
            section_rule,
            "# ANALYSIS",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 85 Running analysis\")",
        ]

        if not wants_ndvi and not wants_ndwi:
            section_lines.extend([
                "# TODO: run analysis steps: "
                + (", ".join(analysis_names) or "none requested") + ".",
                "",
            ])
            return section_lines

        section_lines.extend([
            "import os",
            "",
            "import numpy",
            "from osgeo import gdal",
            "",
            "requested_indices = []",
        ])
        if wants_ndvi:
            section_lines.append(
                "requested_indices.append((\"ndvi\", [\"B08\", \"SR_B5\"],"
                " [\"B04\", \"SR_B4\"]))")
        if wants_ndwi:
            section_lines.append(
                "requested_indices.append((\"ndwi\", [\"B03\", \"SR_B3\"],"
                " [\"B08\", \"SR_B5\"]))")
        section_lines.extend([
            "",
            "# Locate Sentinel-2 JP2 bands (L1C IMG_DATA or L2A R10m folders) and",
            "# Landsat Collection 2 Level 2 surface reflectance bands under",
            "# OUTPUT_DIR. The first product found wins for each band.",
            "band_paths = {}",
            "for walk_root, walk_directories, walk_file_names in os.walk(OUTPUT_DIR):",
            "    normalized_root = walk_root.replace(\"\\\\\", \"/\").lower()",
            "    for walk_file_name in walk_file_names:",
            "        lower_file_name = walk_file_name.lower()",
            "        full_file_path = os.path.join(walk_root, walk_file_name)",
            "        if lower_file_name.endswith(\".jp2\") and \"/img_data\" in normalized_root:",
            "            for sentinel_band in (\"B03\", \"B04\", \"B08\"):",
            "                band_token = \"_\" + sentinel_band.lower()",
            "                if (band_token + \".\" in lower_file_name",
            "                        or band_token + \"_10m.\" in lower_file_name):",
            "                    band_paths.setdefault(sentinel_band, full_file_path)",
            "        if lower_file_name.endswith(\".tif\"):",
            "            for landsat_band in (\"SR_B3\", \"SR_B4\", \"SR_B5\"):",
            "                if lower_file_name.endswith(\"_\" + landsat_band.lower() + \".tif\"):",
            "                    band_paths.setdefault(landsat_band, full_file_path)",
            "",
            "for index_name, first_band_options, second_band_options in requested_indices:",
            "    first_band_path = \"\"",
            "    for band_option in first_band_options:",
            "        if band_option in band_paths:",
            "            first_band_path = band_paths[band_option]",
            "            break",
            "    second_band_path = \"\"",
            "    for band_option in second_band_options:",
            "        if band_option in band_paths:",
            "            second_band_path = band_paths[band_option]",
            "            break",
            "    if first_band_path == \"\" or second_band_path == \"\":",
            "        print(\"Skipping \" + index_name + \": required bands not found under \"",
            "              + OUTPUT_DIR + \". Download and extract a product first.\")",
            "        continue",
            "    first_dataset = gdal.Open(first_band_path)",
            "    second_dataset = gdal.Open(second_band_path)",
            "    if first_dataset is None or second_dataset is None:",
            "        print(\"Skipping \" + index_name + \": GDAL could not open the bands.\")",
            "        continue",
            "    first_array = first_dataset.GetRasterBand(1).ReadAsArray().astype(numpy.float32)",
            "    second_array = second_dataset.GetRasterBand(1).ReadAsArray().astype(numpy.float32)",
            "    if first_array.shape != second_array.shape:",
            "        print(\"Skipping \" + index_name + \": the band sizes differ.\")",
            "        continue",
            "    with numpy.errstate(divide=\"ignore\", invalid=\"ignore\"):",
            "        index_array = (first_array - second_array) / (first_array + second_array)",
            "    index_array[numpy.logical_not(numpy.isfinite(index_array))] = -9999.0",
            "    index_output_path = os.path.join(",
            "        OUTPUT_DIR, index_name + \"_\" + end_date.strftime(\"%Y%m%d\") + \".tif\")",
            "    geotiff_driver = gdal.GetDriverByName(\"GTiff\")",
            "    index_dataset = geotiff_driver.Create(",
            "        index_output_path, first_dataset.RasterXSize, first_dataset.RasterYSize,",
            "        1, gdal.GDT_Float32, options=[\"COMPRESS=DEFLATE\", \"TILED=YES\"])",
            "    index_dataset.SetGeoTransform(first_dataset.GetGeoTransform())",
            "    index_dataset.SetProjection(first_dataset.GetProjection())",
            "    index_band = index_dataset.GetRasterBand(1)",
            "    index_band.SetNoDataValue(-9999.0)",
            "    index_band.WriteArray(index_array)",
            "    index_band.FlushCache()",
            "    index_dataset = None",
            "    print(\"Wrote \" + index_name + \" raster: \" + index_output_path)",
        ])

        remaining_names = []
        for analysis_name, lowered_name in zip(analysis_names, lowered_names):
            if "ndvi" not in lowered_name and "ndwi" not in lowered_name:
                remaining_names.append(analysis_name)
        if remaining_names:
            section_lines.extend([
                "",
                "# TODO: analysis steps not yet embedded in generated pipelines: "
                + ", ".join(remaining_names) + ".",
            ])

        section_lines.append("")
        return section_lines

    def build_layout_export_section_lines(self, export_list, pipeline_name, section_rule):
        """Build the LAYOUT + EXPORT section lines for a generated pipeline.

        When the plan's export list asks for pdf or png the section embeds a
        real, self-contained PyQGIS implementation: it initialises a headless
        QgsApplication, loads the newest GeoTIFF under OUTPUT_DIR as the
        analysis result layer, loads templates/<pipeline_name>.qpt through
        QgsReadWriteContext, points every map item at the result layer and
        its extent, and exports dated PDF and/or PNG files into OUTPUT_DIR
        with QgsLayoutExporter. A missing template prints instructions
        instead of failing. Any other requested export formats keep
        structured TODO comments.

        :param export_list: The export format names from the plan dictionary.
        :type export_list: list
        :param pipeline_name: The sanitized pipeline name (file stem).
        :type pipeline_name: str
        :param section_rule: The comment rule line used between sections.
        :type section_rule: str

        :returns: The script lines for the LAYOUT + EXPORT section.
        :rtype: list
        """
        export_names = [str(export_item) for export_item in export_list]
        lowered_exports = [export_name.lower() for export_name in export_names]
        wants_pdf = any("pdf" in lowered_export for lowered_export in lowered_exports)
        wants_png = any("png" in lowered_export for lowered_export in lowered_exports)

        section_lines = [
            section_rule,
            "# LAYOUT + EXPORT",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 95 Building map layout and exports\")",
        ]

        if not wants_pdf and not wants_png:
            section_lines.extend([
                "# No pdf or png export requested, so no layout is applied.",
                "# Requested exports: "
                + (", ".join(export_names) or "none requested") + ".",
                "",
            ])
            return section_lines

        section_lines.extend([
            "import os",
            "",
            "TEMPLATE_PATH = os.path.join(BASE_DIR, \"templates\", "
            + repr(pipeline_name + ".qpt") + ")",
            "if not os.path.exists(TEMPLATE_PATH):",
            "    print(\"Layout template not found: \" + TEMPLATE_PATH)",
            "    print(\"Create it in GeoGenie (approve the plan again or use the\")",
            "    print(\"Pipeline tab Edit Layout button), then rerun this pipeline\")",
            "    print(\"to export the map.\")",
            "else:",
            "    from qgis.core import (",
            "        QgsApplication,",
            "        QgsLayoutExporter,",
            "        QgsLayoutItemMap,",
            "        QgsPrintLayout,",
            "        QgsProject,",
            "        QgsRasterLayer,",
            "        QgsReadWriteContext,",
            "    )",
            "    from qgis.PyQt.QtXml import QDomDocument",
            "",
            "    qgis_application = QgsApplication([], False)",
            "    qgis_application.initQgis()",
            "",
            "    export_project = QgsProject.instance()",
            "",
            "    # The newest GeoTIFF under OUTPUT_DIR is taken as the analysis",
            "    # result layer for the exported map.",
            "    newest_result_path = \"\"",
            "    newest_result_time = 0.0",
            "    for result_file_name in os.listdir(OUTPUT_DIR):",
            "        if result_file_name.lower().endswith(\".tif\"):",
            "            result_file_path = os.path.join(OUTPUT_DIR, result_file_name)",
            "            result_file_time = os.path.getmtime(result_file_path)",
            "            if result_file_time > newest_result_time:",
            "                newest_result_time = result_file_time",
            "                newest_result_path = result_file_path",
            "",
            "    result_layer = None",
            "    if newest_result_path == \"\":",
            "        print(\"No result GeoTIFF found in \" + OUTPUT_DIR",
            "              + \"; the map keeps the template extent.\")",
            "    else:",
            "        result_layer = QgsRasterLayer(",
            "            newest_result_path,",
            "            os.path.splitext(os.path.basename(newest_result_path))[0])",
            "        if result_layer.isValid():",
            "            export_project.addMapLayer(result_layer)",
            "        else:",
            "            print(\"Could not load result raster: \" + newest_result_path)",
            "            result_layer = None",
            "",
            "    template_document = QDomDocument()",
            "    with open(TEMPLATE_PATH, \"r\", encoding=\"utf-8\") as template_file:",
            "        template_document.setContent(template_file.read())",
            "    export_layout = QgsPrintLayout(export_project)",
            "    export_layout.loadFromTemplate(template_document, QgsReadWriteContext())",
            "",
            "    if result_layer is not None:",
            "        for layout_item in export_layout.items():",
            "            if isinstance(layout_item, QgsLayoutItemMap):",
            "                layout_item.setLayers([result_layer])",
            "                layout_item.setExtent(result_layer.extent())",
            "",
            "    layout_exporter = QgsLayoutExporter(export_layout)",
            "    export_stamp = end_date.strftime(\"%Y%m%d\")",
        ])

        if wants_pdf:
            section_lines.extend([
                "",
                "    pdf_export_path = os.path.join(",
                "        OUTPUT_DIR, " + repr(pipeline_name + "_map_")
                + " + export_stamp + \".pdf\")",
                "    pdf_result = layout_exporter.exportToPdf(",
                "        pdf_export_path, QgsLayoutExporter.PdfExportSettings())",
                "    if pdf_result == QgsLayoutExporter.Success:",
                "        print(\"Exported PDF map: \" + pdf_export_path)",
                "    else:",
                "        print(\"PDF export failed with code \" + str(pdf_result))",
            ])

        if wants_png:
            section_lines.extend([
                "",
                "    png_export_path = os.path.join(",
                "        OUTPUT_DIR, " + repr(pipeline_name + "_map_")
                + " + export_stamp + \".png\")",
                "    png_result = layout_exporter.exportToImage(",
                "        png_export_path, QgsLayoutExporter.ImageExportSettings())",
                "    if png_result == QgsLayoutExporter.Success:",
                "        print(\"Exported PNG map: \" + png_export_path)",
                "    else:",
                "        print(\"PNG export failed with code \" + str(png_result))",
            ])

        section_lines.extend([
            "",
            "    qgis_application.exitQgis()",
        ])

        remaining_exports = []
        for export_name, lowered_export in zip(export_names, lowered_exports):
            if "pdf" not in lowered_export and "png" not in lowered_export:
                remaining_exports.append(export_name)
        if remaining_exports:
            section_lines.extend([
                "",
                "# TODO: export formats not yet embedded in generated pipelines: "
                + ", ".join(remaining_exports) + ".",
            ])

        section_lines.append("")
        return section_lines

    def generate_pipeline(self, plan_dictionary):
        """Write the pipeline script and context JSON for an approved plan.

        Both files land in the configured pipeline save path, which is created
        when missing. The script is a syntactically valid standalone PyQGIS
        program: its PARAMETERS section is editable and dates are always
        computed dynamically. Since Phase 5 the ANALYSIS section embeds a real
        NDVI/NDWI implementation when the plan asks for those indices, and
        since Phase 6 the LAYOUT + EXPORT section embeds real template based
        PDF/PNG map export; the remaining workflow sections hold structured
        TODO comments until later phases fill in the real implementations.

        :param plan_dictionary: The approved plan. The optional key
            original_prompt carries the user prompt into the context JSON.
        :type plan_dictionary: dict

        :returns: A tuple of (pipeline script path, context file path).
        :rtype: tuple
        """
        pipeline_save_path = self.settings_manager.get_pipeline_save_path()
        output_save_path = self.settings_manager.get_output_save_path()
        os.makedirs(pipeline_save_path, exist_ok=True)

        pipeline_name = self.sanitize_pipeline_name(
            plan_dictionary.get("pipeline_name", "untitled_pipeline"))

        original_prompt = str(plan_dictionary.get("original_prompt", ""))
        source_name = str(plan_dictionary.get("source", ""))
        area_name = str(plan_dictionary.get("area", ""))
        time_intent_text = str(plan_dictionary.get("time_intent", ""))
        time_intent_days = self.resolve_time_intent_days(
            plan_dictionary.get("time_intent", 30))
        offset_days = self.coerce_plan_integer(plan_dictionary.get("offset_days", 0), 0)
        cloud_cover_max = self.coerce_plan_integer(
            plan_dictionary.get("cloud_cover_max", 20), 20)
        analysis_list = list(plan_dictionary.get("analysis", []))
        osm_layers_list = list(plan_dictionary.get("osm_layers", []))
        export_list = list(plan_dictionary.get("export", []))
        schedule_value = plan_dictionary.get("schedule", "none")
        created_at_text = datetime.now().isoformat()

        layout_template_relative_path = "templates/" + pipeline_name + ".qpt"

        pipeline_script_path = os.path.join(pipeline_save_path, pipeline_name + ".py")
        context_file_path = os.path.join(
            pipeline_save_path, pipeline_name + self.context_file_suffix)

        prompt_for_header = original_prompt.replace("\n", " ").replace("\r", " ")
        section_rule = "# " + "-" * 69

        script_lines = [
            "# -*- coding: utf-8 -*-",
            "# =====================================================================",
            "#  GeoGenie pipeline: " + pipeline_name,
            "#  Auto-generated by GeoGenie on " + created_at_text + ".",
            "#  Original prompt: " + prompt_for_header,
            "#",
            "#  WARNING: This file is auto-generated. Only the PARAMETERS section",
            "#  is meant to be edited by hand. Approving a plan with the same",
            "#  pipeline name in GeoGenie overwrites this file.",
            "# =====================================================================",
            "",
            "from datetime import datetime, timedelta",
            "",
            section_rule,
            "# PARAMETERS (editable)",
            section_rule,
            "BASE_DIR = " + repr(pipeline_save_path),
            "OUTPUT_DIR = " + repr(output_save_path),
            "AREA = " + repr(area_name),
            "TIME_INTENT = " + str(time_intent_days)
            + "  # search window length in days (" + time_intent_text + ")",
            "OFFSET_DAYS = " + str(offset_days)
            + "  # days to step back from today for the window end",
            "CLOUD_MAX = " + str(cloud_cover_max)
            + "  # maximum acceptable cloud cover percent",
            "",
            section_rule,
            "# DYNAMIC DATES (never hardcoded)",
            section_rule,
            "end_date = datetime.now() - timedelta(days=OFFSET_DAYS)",
            "start_date = end_date - timedelta(days=TIME_INTENT)",
            "",
            "print(\"GeoGenie pipeline: " + pipeline_name + "\")",
            "print(\"Search window: \" + start_date.strftime(\"%Y-%m-%d\")",
            "      + \" to \" + end_date.strftime(\"%Y-%m-%d\"))",
            "",
            section_rule,
            "# HEALTH CHECK",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 5 Health check\")",
            "# TODO Phase 4: confirm credentials, free disk space, internet",
            "# connectivity, and that BASE_DIR and OUTPUT_DIR exist before any",
            "# download begins.",
            "",
            section_rule,
            "# DOWNLOAD",
            section_rule,
            "# Download progress occupies the 10 to 60 percent range.",
            "print(\"GEOGENIE_PROGRESS 10 Downloading scenes\")",
            "# TODO Phase 4: download " + source_name + " scenes covering AREA",
            "# between start_date and end_date with cloud cover at or below",
            "# CLOUD_MAX, saving into OUTPUT_DIR.",
            "",
            section_rule,
            "# LOAD LAYERS",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 65 Loading layers\")",
            "# TODO Phase 4: load the downloaded scenes into the QGIS project as",
            "# raster layers.",
            "",
            section_rule,
            "# FETCH OSM",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 70 Fetching OSM layers\")",
            "# TODO Phase 4: pull OSM layers for AREA via osmnx: "
            + (", ".join(str(item) for item in osm_layers_list) or "none requested") + ".",
            "",
            section_rule,
            "# CLIP",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 75 Clipping rasters\")",
            "# TODO Phase 4: clip downloaded rasters to the AREA boundary with",
            "# gdalwarp.",
            "",
        ]

        script_lines.extend(
            self.build_analysis_section_lines(analysis_list, section_rule))

        script_lines.extend(
            self.build_layout_export_section_lines(
                export_list, pipeline_name, section_rule))

        script_lines.extend([
            "print(\"GEOGENIE_PROGRESS 100 Complete\")",
            "print(\"GeoGenie pipeline " + pipeline_name + " finished.\")",
            "",
        ])

        with open(pipeline_script_path, "w", encoding="utf-8") as script_file:
            script_file.write("\n".join(script_lines))

        pipeline_context = {
            "original_prompt": original_prompt,
            "source": source_name,
            "area": area_name,
            "time_intent": time_intent_text,
            "offset_days": offset_days,
            "cloud_cover_max": cloud_cover_max,
            "analysis": analysis_list,
            "osm_layers": osm_layers_list,
            "export": export_list,
            "base_dir": pipeline_save_path,
            "output_dir": output_save_path,
            "layout_template": layout_template_relative_path,
            "pipeline_name": pipeline_name,
            "created_at": created_at_text,
            "last_run": None,
            "last_run_status": None,
            "schedule": schedule_value,
        }

        with open(context_file_path, "w", encoding="utf-8") as context_file:
            json.dump(pipeline_context, context_file, indent=2)

        return pipeline_script_path, context_file_path

    def read_pipeline_context(self, pipeline_name):
        """Load and return the context dictionary for a saved pipeline.

        :param pipeline_name: The pipeline name (file stem).
        :type pipeline_name: str

        :returns: The parsed context dictionary.
        :rtype: dict

        :raises FileNotFoundError: When the context file does not exist.
        """
        context_file_path = os.path.join(
            self.settings_manager.get_pipeline_save_path(),
            pipeline_name + self.context_file_suffix)
        with open(context_file_path, "r", encoding="utf-8") as context_file:
            return json.load(context_file)

    def read_pipeline_source(self, pipeline_name):
        """Return the source text of a saved pipeline script.

        :param pipeline_name: The pipeline name (file stem).
        :type pipeline_name: str

        :returns: The pipeline script source code.
        :rtype: str

        :raises FileNotFoundError: When the script does not exist.
        """
        pipeline_script_path = os.path.join(
            self.settings_manager.get_pipeline_save_path(), pipeline_name + ".py")
        with open(pipeline_script_path, "r", encoding="utf-8") as script_file:
            return script_file.read()

    def list_pipelines(self):
        """Return the saved pipelines found in the pipeline save path.

        A pipeline counts only when both the .py script and the matching
        .context.json exist. Scheduler scripts are skipped. Each entry is a
        dictionary with name, created_at, last_run, and last_run_status.

        :returns: Pipeline entries sorted by created_at, newest first.
        :rtype: list
        """
        pipeline_save_path = self.settings_manager.get_pipeline_save_path()
        pipeline_entries = []
        if not os.path.isdir(pipeline_save_path):
            return pipeline_entries

        for file_name in os.listdir(pipeline_save_path):
            if not file_name.endswith(".py"):
                continue
            if file_name.endswith(self.scheduler_file_suffix):
                continue
            pipeline_name = file_name[:len(file_name) - 3]
            context_file_path = os.path.join(
                pipeline_save_path, pipeline_name + self.context_file_suffix)
            if not os.path.exists(context_file_path):
                continue
            try:
                with open(context_file_path, "r", encoding="utf-8") as context_file:
                    pipeline_context = json.load(context_file)
            except (OSError, json.JSONDecodeError):
                continue
            pipeline_entries.append({
                "name": pipeline_name,
                "created_at": pipeline_context.get("created_at", ""),
                "last_run": pipeline_context.get("last_run"),
                "last_run_status": pipeline_context.get("last_run_status"),
            })

        pipeline_entries.sort(key=lambda entry: str(entry["created_at"]), reverse=True)
        return pipeline_entries

    def delete_pipeline(self, pipeline_name):
        """Remove a pipeline script, its context, and any scheduler script.

        Confirmation is the UI's responsibility; this method just deletes.

        :param pipeline_name: The pipeline name (file stem).
        :type pipeline_name: str

        :returns: The list of file paths that were removed.
        :rtype: list
        """
        pipeline_save_path = self.settings_manager.get_pipeline_save_path()
        candidate_paths = [
            os.path.join(pipeline_save_path, pipeline_name + ".py"),
            os.path.join(pipeline_save_path, pipeline_name + self.context_file_suffix),
            os.path.join(pipeline_save_path, pipeline_name + self.scheduler_file_suffix),
        ]
        removed_paths = []
        for candidate_path in candidate_paths:
            if os.path.exists(candidate_path):
                os.remove(candidate_path)
                removed_paths.append(candidate_path)
        return removed_paths

    def locate_qgis_python(self):
        """Find the QGIS Python interpreter to run pipelines with.

        Inside QGIS on Windows sys.executable points at qgis-bin.exe in the
        QGIS bin directory, not at a Python interpreter, so launching
        sys.executable directly would just open another QGIS. The QGIS bin
        directory does however ship a Python entry point, so this method
        checks, in order: python-qgis.bat and python-qgis-ltr.bat (the OSGeo4W
        wrappers that set up PATH and PYTHONPATH before invoking Python),
        then python3.exe / python3 / python.exe sitting next to the
        executable (standalone installer and Linux/macOS layouts). The first
        path that exists wins. When nothing matches, sys.executable itself is
        returned as the last resort, which is correct whenever this code runs
        under a plain Python interpreter.

        :returns: The path of the Python interpreter to launch.
        :rtype: str
        """
        executable_directory = os.path.dirname(sys.executable)
        candidate_interpreters = [
            os.path.join(executable_directory, "python-qgis.bat"),
            os.path.join(executable_directory, "python-qgis-ltr.bat"),
            os.path.join(executable_directory, "python3.exe"),
            os.path.join(executable_directory, "python3"),
            os.path.join(executable_directory, "python.exe"),
        ]
        for candidate_path in candidate_interpreters:
            if os.path.exists(candidate_path):
                return candidate_path
        return sys.executable

    def run_pipeline(self, pipeline_name, line_callback=None):
        """Run a saved pipeline through subprocess and stream its output.

        The pipeline script is executed with the QGIS Python interpreter found
        by locate_qgis_python. Stdout and stderr are merged and delivered line
        by line to line_callback as they arrive. After the process exits the
        pipeline's context JSON is updated with last_run and last_run_status.

        This call blocks until the subprocess finishes, so the UI must invoke
        it through PipelineRunWorker rather than on the main thread.

        :param pipeline_name: The pipeline name (file stem).
        :type pipeline_name: str
        :param line_callback: Optional callable invoked with each output line.
        :type line_callback: callable

        :returns: The subprocess exit code.
        :rtype: int

        :raises FileNotFoundError: When the pipeline script does not exist.
        """
        pipeline_save_path = self.settings_manager.get_pipeline_save_path()
        pipeline_script_path = os.path.join(pipeline_save_path, pipeline_name + ".py")
        if not os.path.exists(pipeline_script_path):
            raise FileNotFoundError("Pipeline script not found: " + pipeline_script_path)

        python_interpreter_path = self.locate_qgis_python()
        if line_callback is not None:
            line_callback("Using interpreter: " + python_interpreter_path)

        creation_flags = 0
        if os.name == "nt":
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        pipeline_process = subprocess.Popen(
            [python_interpreter_path, pipeline_script_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=pipeline_save_path,
            text=True,
            creationflags=creation_flags)

        for output_line in pipeline_process.stdout:
            if line_callback is not None:
                line_callback(output_line.rstrip())
        exit_code = pipeline_process.wait()

        if exit_code == 0:
            run_status_text = "success"
        else:
            run_status_text = "failed (exit " + str(exit_code) + ")"

        context_file_path = os.path.join(
            pipeline_save_path, pipeline_name + self.context_file_suffix)
        try:
            with open(context_file_path, "r", encoding="utf-8") as context_file:
                pipeline_context = json.load(context_file)
            pipeline_context["last_run"] = datetime.now().isoformat()
            pipeline_context["last_run_status"] = run_status_text
            with open(context_file_path, "w", encoding="utf-8") as context_file:
                json.dump(pipeline_context, context_file, indent=2)
        except (OSError, json.JSONDecodeError):
            if line_callback is not None:
                line_callback("Warning: could not update " + context_file_path)

        return exit_code

    def generate_scheduler_script(self, pipeline_name, schedule_type, day_value, time_text):
        """Write a standalone scheduler script for a saved pipeline.

        The script performs a health check (credential environment variables,
        5 GB free disk space, internet reachability, expected paths), loads
        the pipeline context, computes the dynamic date window, runs the
        pipeline headlessly, records last_run in the context, and ends with a
        comment block describing Windows Task Scheduler and cron registration.
        GeoGenie never executes this script in the background; the user
        registers it with their own scheduler.

        :param pipeline_name: The pipeline name (file stem).
        :type pipeline_name: str
        :param schedule_type: One of "Daily", "Weekly", or "Monthly".
        :type schedule_type: str
        :param day_value: Weekday name for Weekly, day-of-month text for
            Monthly, ignored for Daily.
        :type day_value: str
        :param time_text: Run time as "HH:MM" 24 hour text.
        :type time_text: str

        :returns: The path of the scheduler script that was written.
        :rtype: str

        :raises FileNotFoundError: When the pipeline or its context is missing.
        """
        pipeline_save_path = self.settings_manager.get_pipeline_save_path()
        pipeline_script_path = os.path.join(pipeline_save_path, pipeline_name + ".py")
        context_file_path = os.path.join(
            pipeline_save_path, pipeline_name + self.context_file_suffix)
        if not os.path.exists(pipeline_script_path):
            raise FileNotFoundError("Pipeline script not found: " + pipeline_script_path)
        if not os.path.exists(context_file_path):
            raise FileNotFoundError("Context file not found: " + context_file_path)

        pipeline_context = self.read_pipeline_context(pipeline_name)
        output_save_path = pipeline_context.get(
            "output_dir", self.settings_manager.get_output_save_path())
        time_intent_days = self.resolve_time_intent_days(
            pipeline_context.get("time_intent", 30))

        time_parts = str(time_text).split(":")
        run_hour = self.coerce_plan_integer(time_parts[0], 6)
        if len(time_parts) > 1:
            run_minute = self.coerce_plan_integer(time_parts[1], 0)
        else:
            run_minute = 0

        if schedule_type == "Weekly":
            schedule_description = "Weekly on " + str(day_value) + " at " + time_text
            if str(day_value) in self.weekday_names:
                cron_weekday = str(
                    self.cron_weekday_numbers[self.weekday_names.index(str(day_value))])
            else:
                cron_weekday = "1"
            cron_line = str(run_minute) + " " + str(run_hour) + " * * " + cron_weekday
        elif schedule_type == "Monthly":
            month_day = str(self.coerce_plan_integer(day_value, 1))
            schedule_description = "Monthly on day " + month_day + " at " + time_text
            cron_line = str(run_minute) + " " + str(run_hour) + " " + month_day + " * *"
        else:
            schedule_description = "Daily at " + time_text
            cron_line = str(run_minute) + " " + str(run_hour) + " * * *"

        scheduler_script_path = os.path.join(
            pipeline_save_path, pipeline_name + self.scheduler_file_suffix)
        suggested_interpreter_path = self.locate_qgis_python()
        generated_at_text = datetime.now().isoformat()

        scheduler_lines = [
            "# -*- coding: utf-8 -*-",
            "# =====================================================================",
            "#  GeoGenie scheduler script for pipeline: " + pipeline_name,
            "#  Auto-generated by GeoGenie on " + generated_at_text + ".",
            "#  Intended schedule: " + schedule_description,
            "#",
            "#  GeoGenie never runs this script in the background. Register it",
            "#  with Windows Task Scheduler or cron yourself; setup notes are at",
            "#  the bottom of this file.",
            "# =====================================================================",
            "",
            "import json",
            "import os",
            "import shutil",
            "import socket",
            "import subprocess",
            "import sys",
            "from datetime import datetime, timedelta",
            "",
            "PIPELINE_DIR = " + repr(pipeline_save_path),
            "PIPELINE_SCRIPT = os.path.join(PIPELINE_DIR, " + repr(pipeline_name + ".py") + ")",
            "CONTEXT_FILE = os.path.join(PIPELINE_DIR, "
            + repr(pipeline_name + self.context_file_suffix) + ")",
            "OUTPUT_DIR = " + repr(output_save_path),
            "TIME_INTENT_DAYS = " + str(time_intent_days)
            + "  # resolved from the context time_intent at generation time",
            "MINIMUM_FREE_BYTES = 5 * 1024 * 1024 * 1024",
            "",
            "print(\"GeoGenie scheduler run started: \"",
            "      + datetime.now().strftime(\"%Y-%m-%d %H:%M:%S\"))",
            "",
            "# ---------------------------------------------------------------------",
            "# HEALTH CHECK",
            "# ---------------------------------------------------------------------",
            "health_failures = []",
            "",
            "copernicus_username = os.environ.get(\"GEOGENIE_COPERNICUS_USERNAME\", \"\")",
            "copernicus_password = os.environ.get(\"GEOGENIE_COPERNICUS_PASSWORD\", \"\")",
            "if copernicus_username == \"\" or copernicus_password == \"\":",
            "    print(\"WARNING: Copernicus credentials are missing. Set the\"",
            "          \" GEOGENIE_COPERNICUS_USERNAME and\"",
            "          \" GEOGENIE_COPERNICUS_PASSWORD environment variables or\"",
            "          \" download steps may fail.\")",
            "",
            "if not os.path.exists(PIPELINE_SCRIPT):",
            "    health_failures.append(\"Pipeline script not found: \" + PIPELINE_SCRIPT)",
            "if not os.path.exists(CONTEXT_FILE):",
            "    health_failures.append(\"Context file not found: \" + CONTEXT_FILE)",
            "if not os.path.isdir(OUTPUT_DIR):",
            "    health_failures.append(\"Output directory not found: \" + OUTPUT_DIR)",
            "",
            "if os.path.isdir(OUTPUT_DIR):",
            "    free_disk_bytes = shutil.disk_usage(OUTPUT_DIR).free",
            "    if free_disk_bytes < MINIMUM_FREE_BYTES:",
            "        health_failures.append(",
            "            \"Less than 5 GB free on the output drive: \"",
            "            + str(free_disk_bytes) + \" bytes available.\")",
            "",
            "connection_test_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)",
            "connection_test_socket.settimeout(5)",
            "try:",
            "    connection_test_socket.connect((\"8.8.8.8\", 53))",
            "except OSError:",
            "    health_failures.append(",
            "        \"No internet connection: could not reach 8.8.8.8 on port 53.\")",
            "finally:",
            "    connection_test_socket.close()",
            "",
            "if health_failures:",
            "    for failure_message in health_failures:",
            "        print(\"HEALTH CHECK FAILED: \" + failure_message)",
            "    sys.exit(1)",
            "print(\"Health check passed.\")",
            "",
            "# ---------------------------------------------------------------------",
            "# LOAD CONTEXT",
            "# ---------------------------------------------------------------------",
            "with open(CONTEXT_FILE, \"r\", encoding=\"utf-8\") as context_file:",
            "    pipeline_context = json.load(context_file)",
            "print(\"Loaded context for pipeline: \"",
            "      + str(pipeline_context.get(\"pipeline_name\", \"\")))",
            "",
            "# ---------------------------------------------------------------------",
            "# DYNAMIC DATES (never hardcoded)",
            "# ---------------------------------------------------------------------",
            "offset_days = int(pipeline_context.get(\"offset_days\", 0))",
            "end_date = datetime.now() - timedelta(days=offset_days)",
            "start_date = end_date - timedelta(days=TIME_INTENT_DAYS)",
            "print(\"Search window: \" + start_date.strftime(\"%Y-%m-%d\")",
            "      + \" to \" + end_date.strftime(\"%Y-%m-%d\"))",
            "",
            "# ---------------------------------------------------------------------",
            "# HEADLESS PIPELINE RUN",
            "# ---------------------------------------------------------------------",
            "completed_process = subprocess.run(",
            "    [sys.executable, PIPELINE_SCRIPT], cwd=PIPELINE_DIR)",
            "",
            "if completed_process.returncode == 0:",
            "    run_status_text = \"success\"",
            "else:",
            "    run_status_text = \"failed (exit \" + str(completed_process.returncode) + \")\"",
            "pipeline_context[\"last_run\"] = datetime.now().isoformat()",
            "pipeline_context[\"last_run_status\"] = run_status_text",
            "with open(CONTEXT_FILE, \"w\", encoding=\"utf-8\") as context_file:",
            "    json.dump(pipeline_context, context_file, indent=2)",
            "print(\"Scheduler run finished: \" + run_status_text)",
            "sys.exit(completed_process.returncode)",
            "",
            "# =====================================================================",
            "#  SCHEDULING NOTES",
            "#",
            "#  Windows Task Scheduler:",
            "#    1. Open Task Scheduler and choose Create Basic Task.",
            "#    2. Trigger: " + schedule_description + ".",
            "#    3. Action: Start a program.",
            "#       Program/script: " + suggested_interpreter_path,
            "#       Add arguments:  \"" + scheduler_script_path + "\"",
            "#    4. Finish, then in the task properties enable",
            "#       \"Run whether user is logged on or not\" if desired.",
            "#",
            "#  cron (Linux/macOS):",
            "#    " + cron_line + " python3 \"" + scheduler_script_path + "\"",
            "# =====================================================================",
            "",
        ]

        with open(scheduler_script_path, "w", encoding="utf-8") as scheduler_file:
            scheduler_file.write("\n".join(scheduler_lines))

        return scheduler_script_path


class PipelineRunWorker(QThread):
    """Run PipelineManager.run_pipeline on a background thread.

    The QGIS main thread stays responsive while the subprocess runs. Output
    lines stream through the output_line signal as they arrive, run_completed
    delivers the exit code, and run_failed delivers any exception text.
    Generated pipelines print "GEOGENIE_PROGRESS <percent> <stage>" markers at
    section boundaries; those lines are parsed into the progress signal and
    re-emitted on output_line as the stage text alone, never the raw marker.
    """

    progress_marker_prefix = "GEOGENIE_PROGRESS "

    output_line = pyqtSignal(str)
    progress = pyqtSignal(int, str)
    run_completed = pyqtSignal(int)
    run_failed = pyqtSignal(str)

    def __init__(self, pipeline_name, pipeline_manager=None, parent=None):
        """Construct the worker.

        :param pipeline_name: The pipeline name (file stem) to run.
        :type pipeline_name: str
        :param pipeline_manager: Optional shared PipelineManager. A new one is
            created when none is supplied.
        :type pipeline_manager: PipelineManager
        """
        super(PipelineRunWorker, self).__init__(parent)
        self.pipeline_name = pipeline_name
        if pipeline_manager is None:
            self.pipeline_manager = PipelineManager()
        else:
            self.pipeline_manager = pipeline_manager

    def handle_output_line(self, output_text):
        """Route one subprocess line to the progress or output_line signal.

        Lines starting with the progress marker prefix are split into a
        percent and a stage description; the percent and stage go out on the
        progress signal and the stage text alone goes to the log. A marker
        line whose percent does not parse falls through to the log unchanged.

        :param output_text: One stripped line of subprocess output.
        :type output_text: str
        """
        if output_text.startswith(self.progress_marker_prefix):
            marker_body = output_text[len(self.progress_marker_prefix):]
            percent_text, separator, stage_text = marker_body.partition(" ")
            try:
                percent_value = int(percent_text)
            except ValueError:
                self.output_line.emit(output_text)
                return
            stage_text = stage_text.strip()
            self.progress.emit(percent_value, stage_text)
            if stage_text:
                self.output_line.emit(stage_text)
            return
        self.output_line.emit(output_text)

    def run(self):
        """Run the pipeline and emit either run_completed or run_failed."""
        try:
            exit_code = self.pipeline_manager.run_pipeline(
                self.pipeline_name, line_callback=self.handle_output_line)
            self.run_completed.emit(exit_code)
        except Exception as run_error:
            self.run_failed.emit(str(run_error))
