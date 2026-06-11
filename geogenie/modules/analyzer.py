# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie Analyzer
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 Raster analysis on downloaded satellite products. Extracts Sentinel-2 SAFE
 and Landsat Collection 2 archives, locates their band files, computes NDVI
 and NDWI through the GDAL Python API with numpy band math, summarises result
 statistics for the AI threshold suggestion, classifies results into integer
 class rasters, and styles loaded result layers with graduated colour ramps.
 GDAL and numpy ship with every QGIS build so no import guard is needed here.
 Nothing in this module touches the network. All heavy work is driven through
 QThread workers so the QGIS UI never freezes.
"""

import os
import re
import tarfile
import zipfile
from datetime import datetime

import numpy
from osgeo import gdal

from qgis.PyQt.QtCore import QThread, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.core import (
    QgsColorRampShader,
    QgsRasterShader,
    QgsSingleBandPseudoColorRenderer,
)


nodata_value = -9999.0

archive_suffixes = (".zip", ".tar", ".tar.gz", ".tgz")


def is_within_directory(directory, target_path):
    """Return whether target_path resolves to a location inside directory.

    Used to reject archive members whose names would escape the extraction
    directory (the Zip Slip / Tar Slip path traversal class), where a member
    named like ../../evil.txt would otherwise be written outside the intended
    folder.

    :param directory: The directory extraction must stay inside.
    :type directory: str
    :param target_path: The candidate path a member would be written to.
    :type target_path: str

    :returns: True when target_path is the directory or sits beneath it.
    :rtype: bool
    """
    real_directory = os.path.realpath(directory)
    real_target = os.path.realpath(target_path)
    common_prefix = os.path.commonpath([real_directory, real_target])
    return common_prefix == real_directory


def safe_extract_zip(zip_handle, extract_directory):
    """Extract a ZipFile member by member, rejecting any that escape bounds.

    Each member is validated and then extracted individually rather than with
    extractall, so a member whose name would write outside extract_directory
    is never unpacked at all.

    :param zip_handle: An open zipfile.ZipFile.
    :type zip_handle: zipfile.ZipFile
    :param extract_directory: The directory extraction must stay inside.
    :type extract_directory: str

    :raises ValueError: When any member would be written outside the directory.
    """
    for member_name in zip_handle.namelist():
        member_target = os.path.join(extract_directory, member_name)
        if not is_within_directory(extract_directory, member_target):
            raise ValueError(
                "Unsafe path in archive (path traversal blocked): " + member_name)
        zip_handle.extract(member_name, extract_directory)


def safe_extract_tar(tar_handle, extract_directory):
    """Extract a tarfile member by member, rejecting any that escape bounds.

    Each member is validated and then extracted individually rather than with
    extractall. On Python 3.12 and newer the standard library "data" filter is
    also applied as defence in depth against unsafe member types.

    :param tar_handle: An open tarfile.TarFile.
    :type tar_handle: tarfile.TarFile
    :param extract_directory: The directory extraction must stay inside.
    :type extract_directory: str

    :raises ValueError: When any member would be written outside the directory.
    """
    supports_data_filter = hasattr(tarfile, "data_filter")
    for member in tar_handle.getmembers():
        member_target = os.path.join(extract_directory, member.name)
        if not is_within_directory(extract_directory, member_target):
            raise ValueError(
                "Unsafe path in archive (path traversal blocked): " + member.name)
        if supports_data_filter:
            tar_handle.extract(member, extract_directory, filter="data")
        else:
            tar_handle.extract(member, extract_directory)

# Sentinel-2 band files look like T42RUN_20260101T054211_B04.jp2 (L1C) or
# T42RUN_20260101T054211_B04_10m.jp2 (L2A R10m/R20m/R60m folders). The optional
# resolution group lets one pattern cover both structures.
sentinel_band_pattern = re.compile(
    r"_(B[0-9][0-9A])(?:_([0-9]+)m)?\.jp2$", re.IGNORECASE)

# Landsat Collection 2 Level 2 band files look like
# LC08_L2SP_152043_20260101_20260109_02_T1_SR_B4.TIF.
landsat_band_pattern = re.compile(r"_(SR_B[1-7])\.TIF$", re.IGNORECASE)

sentinel_canonical_bands = {
    "blue": "B02",
    "green": "B03",
    "red": "B04",
    "nir": "B08",
}

landsat_canonical_bands = {
    "blue": "SR_B2",
    "green": "SR_B3",
    "red": "SR_B4",
    "nir": "SR_B5",
}

# Colour ramp stops as (value, red, green, blue). NDVI runs brown soil through
# dense green vegetation; NDWI runs dry brown through deep water blue.
ndvi_ramp_stops = [
    (-1.0, 140, 81, 10),
    (0.0, 246, 232, 195),
    (0.3, 166, 217, 106),
    (0.6, 26, 152, 80),
    (1.0, 0, 104, 55),
]

ndwi_ramp_stops = [
    (-1.0, 140, 90, 43),
    (0.0, 240, 240, 220),
    (0.3, 107, 174, 214),
    (1.0, 8, 48, 107),
]

# Class colour gradient endpoints as (light_rgb, dark_rgb) per analysis type.
classified_gradient_for_analysis = {
    "ndvi": ((229, 245, 224), (0, 68, 27)),
    "ndwi": ((222, 235, 247), (8, 48, 107)),
    "flood": ((222, 235, 247), (8, 48, 107)),
}


def apply_color_ramp(raster_layer, analysis_type):
    """Style a continuous index layer with a graduated colour ramp.

    NDVI results get a brown-to-green ramp and NDWI results a brown-to-blue
    ramp, both interpolated across the -1 to 1 index range.

    :param raster_layer: The loaded QGIS raster layer to style.
    :type raster_layer: QgsRasterLayer
    :param analysis_type: Either "ndvi" or "ndwi".
    :type analysis_type: str
    """
    if analysis_type == "ndwi":
        ramp_stops = ndwi_ramp_stops
    else:
        ramp_stops = ndvi_ramp_stops

    ramp_shader = QgsColorRampShader()
    ramp_shader.setColorRampType(QgsColorRampShader.Interpolated)
    ramp_items = []
    for stop_value, red_component, green_component, blue_component in ramp_stops:
        ramp_items.append(QgsColorRampShader.ColorRampItem(
            stop_value,
            QColor(red_component, green_component, blue_component),
            str(stop_value)))
    ramp_shader.setColorRampItemList(ramp_items)

    raster_shader = QgsRasterShader()
    raster_shader.setRasterShaderFunction(ramp_shader)
    pseudocolor_renderer = QgsSingleBandPseudoColorRenderer(
        raster_layer.dataProvider(), 1, raster_shader)
    pseudocolor_renderer.setClassificationMin(-1.0)
    pseudocolor_renderer.setClassificationMax(1.0)
    raster_layer.setRenderer(pseudocolor_renderer)
    raster_layer.triggerRepaint()


def apply_classified_ramp(raster_layer, class_labels, analysis_type):
    """Style an integer-classified layer with one colour per class.

    Class values 1 through the class count are coloured along a light-to-dark
    gradient (greens for NDVI, blues for NDWI and flood masks) and labelled
    with the supplied class labels.

    :param raster_layer: The loaded classified QGIS raster layer to style.
    :type raster_layer: QgsRasterLayer
    :param class_labels: The class labels in ascending class value order.
    :type class_labels: list
    :param analysis_type: One of "ndvi", "ndwi", or "flood".
    :type analysis_type: str
    """
    light_rgb, dark_rgb = classified_gradient_for_analysis.get(
        analysis_type, classified_gradient_for_analysis["ndvi"])

    class_count = len(class_labels)
    ramp_items = []
    for class_index, class_label in enumerate(class_labels):
        if class_count > 1:
            blend_fraction = class_index / (class_count - 1)
        else:
            blend_fraction = 1.0
        red_component = int(round(
            light_rgb[0] + (dark_rgb[0] - light_rgb[0]) * blend_fraction))
        green_component = int(round(
            light_rgb[1] + (dark_rgb[1] - light_rgb[1]) * blend_fraction))
        blue_component = int(round(
            light_rgb[2] + (dark_rgb[2] - light_rgb[2]) * blend_fraction))
        ramp_items.append(QgsColorRampShader.ColorRampItem(
            class_index + 1,
            QColor(red_component, green_component, blue_component),
            str(class_label)))

    ramp_shader = QgsColorRampShader()
    ramp_shader.setColorRampType(QgsColorRampShader.Exact)
    ramp_shader.setColorRampItemList(ramp_items)

    raster_shader = QgsRasterShader()
    raster_shader.setRasterShaderFunction(ramp_shader)
    pseudocolor_renderer = QgsSingleBandPseudoColorRenderer(
        raster_layer.dataProvider(), 1, raster_shader)
    pseudocolor_renderer.setClassificationMin(1.0)
    pseudocolor_renderer.setClassificationMax(float(len(class_labels)))
    raster_layer.setRenderer(pseudocolor_renderer)
    raster_layer.triggerRepaint()


class Analyzer:
    """Extract satellite products and run index analyses with GDAL and numpy.

    extract_product unpacks a downloaded Sentinel-2 SAFE zip or Landsat tar or
    zip into a sibling folder and returns a band name to file path map with
    canonical red, green, blue, and nir keys. ndvi and ndwi read band pairs as
    float32 arrays, compute the normalised difference with a division guard,
    and write Float32 GeoTIFFs carrying the source geotransform, projection,
    and a -9999 nodata value. stats summarises a result raster for the AI
    threshold suggestion and classify turns breakpoints into an integer class
    raster.
    """

    def extract_product(self, zip_path):
        """Extract a product archive and return its band name to path map.

        The archive is unpacked into a sibling folder named after the archive
        stem; an existing non-empty folder is reused so repeat analyses skip
        the slow extraction. Both Sentinel-2 SAFE structures are handled: L1C
        keeps JP2 bands directly in GRANULE/*/IMG_DATA while L2A nests them in
        R10m/R20m/R60m resolution folders, in which case the finest resolution
        copy of each band wins. Landsat Collection 2 Level 2 products carry
        *_SR_B4.TIF style surface reflectance bands.

        :param zip_path: Path to the downloaded product zip, tar, or a folder
            that has already been extracted.
        :type zip_path: str

        :returns: A dict mapping band names (B04, SR_B5, ...) and the
            canonical keys red, green, blue, and nir to band file paths.
        :rtype: dict

        :raises FileNotFoundError: When the archive path does not exist.
        :raises ValueError: When the archive type is not recognised or the
            expected bands cannot be found after extraction.
        """
        if not os.path.exists(zip_path):
            raise FileNotFoundError("Product archive not found: " + zip_path)

        if os.path.isdir(zip_path):
            return self.locate_bands(zip_path)

        archive_directory = os.path.dirname(zip_path)
        archive_file_name = os.path.basename(zip_path)
        product_stem = archive_file_name
        for archive_suffix in archive_suffixes:
            if product_stem.lower().endswith(archive_suffix):
                product_stem = product_stem[:len(product_stem) - len(archive_suffix)]
                break
        extract_directory = os.path.join(archive_directory, product_stem)

        already_extracted = (
            os.path.isdir(extract_directory) and len(os.listdir(extract_directory)) > 0)
        if not already_extracted:
            lower_archive_name = archive_file_name.lower()
            if lower_archive_name.endswith(".zip"):
                with zipfile.ZipFile(zip_path, "r") as archive_handle:
                    safe_extract_zip(archive_handle, extract_directory)
            elif lower_archive_name.endswith((".tar", ".tar.gz", ".tgz")):
                with tarfile.open(zip_path, "r:*") as archive_handle:
                    safe_extract_tar(archive_handle, extract_directory)
            else:
                raise ValueError(
                    "Unrecognised product archive type: " + archive_file_name
                    + ". Expected a .zip, .tar, .tar.gz, or .tgz file.")

        return self.locate_bands(extract_directory)

    def locate_bands(self, product_directory):
        """Walk an extracted product folder and map band names to file paths.

        :param product_directory: The folder holding the extracted product.
        :type product_directory: str

        :returns: A dict mapping band names and the canonical keys red, green,
            blue, and nir to band file paths.
        :rtype: dict

        :raises ValueError: When no Sentinel-2 or Landsat bands are found, or
            when a canonical band needed for analysis is missing.
        """
        sentinel_band_resolutions = {}
        band_paths = {}

        for walk_root, walk_directories, walk_file_names in os.walk(product_directory):
            normalized_root = walk_root.replace("\\", "/").lower()
            for walk_file_name in walk_file_names:
                full_file_path = os.path.join(walk_root, walk_file_name)

                sentinel_match = sentinel_band_pattern.search(walk_file_name)
                if sentinel_match is not None and "/img_data" in normalized_root:
                    band_name = sentinel_match.group(1).upper()
                    if sentinel_match.group(2) is None:
                        band_resolution = 10
                    else:
                        band_resolution = int(sentinel_match.group(2))
                    known_resolution = sentinel_band_resolutions.get(band_name)
                    if known_resolution is None or band_resolution < known_resolution:
                        sentinel_band_resolutions[band_name] = band_resolution
                        band_paths[band_name] = full_file_path
                    continue

                landsat_match = landsat_band_pattern.search(walk_file_name)
                if landsat_match is not None:
                    band_name = landsat_match.group(1).upper()
                    if band_name not in band_paths:
                        band_paths[band_name] = full_file_path

        if not band_paths:
            raise ValueError(
                "No Sentinel-2 JP2 bands or Landsat SR_B*.TIF bands were found "
                "under " + product_directory + ". Check that the archive is a "
                "Sentinel-2 L1C/L2A product or a Landsat Collection 2 Level 2 "
                "product.")

        if "B04" in band_paths or "B08" in band_paths:
            canonical_bands = sentinel_canonical_bands
        else:
            canonical_bands = landsat_canonical_bands

        missing_bands = []
        for canonical_key, band_name in canonical_bands.items():
            if band_name in band_paths:
                band_paths[canonical_key] = band_paths[band_name]
            elif canonical_key in ("red", "green", "nir"):
                missing_bands.append(canonical_key + " (" + band_name + ")")
        if missing_bands:
            raise ValueError(
                "Expected bands are missing from the product under "
                + product_directory + ": " + ", ".join(missing_bands)
                + ". Found bands: "
                + ", ".join(sorted(name for name in band_paths
                                   if name not in canonical_bands)))

        return band_paths

    def write_normalized_difference(
            self, first_band_path, second_band_path, output_path):
        """Write (first - second) / (first + second) as a Float32 GeoTIFF.

        Both bands are read as float32 arrays. Division by zero and invalid
        results are guarded with numpy.errstate and turned into the -9999
        nodata value. The output carries the first band's geotransform and
        projection.

        :param first_band_path: Path of the band used as the leading term.
        :type first_band_path: str
        :param second_band_path: Path of the band used as the trailing term.
        :type second_band_path: str
        :param output_path: The GeoTIFF path to write.
        :type output_path: str

        :returns: The output path that was written.
        :rtype: str

        :raises ValueError: When a band cannot be opened or the band shapes
            do not match.
        """
        first_dataset = gdal.Open(first_band_path)
        if first_dataset is None:
            raise ValueError("GDAL could not open the band: " + first_band_path)
        second_dataset = gdal.Open(second_band_path)
        if second_dataset is None:
            raise ValueError("GDAL could not open the band: " + second_band_path)

        first_array = first_dataset.GetRasterBand(1).ReadAsArray().astype(numpy.float32)
        second_array = second_dataset.GetRasterBand(1).ReadAsArray().astype(numpy.float32)
        if first_array.shape != second_array.shape:
            raise ValueError(
                "The two bands have different sizes (" + str(first_array.shape)
                + " versus " + str(second_array.shape) + "). Pick bands of the "
                "same resolution; Sentinel-2 10 m and 20 m bands cannot be "
                "mixed directly.")

        with numpy.errstate(divide="ignore", invalid="ignore"):
            index_array = (first_array - second_array) / (first_array + second_array)
        index_array[numpy.logical_not(numpy.isfinite(index_array))] = nodata_value

        output_directory = os.path.dirname(output_path)
        if output_directory and not os.path.exists(output_directory):
            os.makedirs(output_directory)

        geotiff_driver = gdal.GetDriverByName("GTiff")
        output_dataset = geotiff_driver.Create(
            output_path,
            first_dataset.RasterXSize,
            first_dataset.RasterYSize,
            1,
            gdal.GDT_Float32,
            options=["COMPRESS=DEFLATE", "TILED=YES"])
        output_dataset.SetGeoTransform(first_dataset.GetGeoTransform())
        output_dataset.SetProjection(first_dataset.GetProjection())
        output_band = output_dataset.GetRasterBand(1)
        output_band.SetNoDataValue(nodata_value)
        output_band.WriteArray(index_array)
        output_band.FlushCache()
        output_dataset = None
        first_dataset = None
        second_dataset = None
        return output_path

    def ndvi(self, red_path, nir_path, output_path):
        """Write NDVI = (NIR - RED) / (NIR + RED) as a Float32 GeoTIFF.

        :param red_path: Path of the red band (Sentinel-2 B04, Landsat SR_B4).
        :type red_path: str
        :param nir_path: Path of the NIR band (Sentinel-2 B08, Landsat SR_B5).
        :type nir_path: str
        :param output_path: The GeoTIFF path to write.
        :type output_path: str

        :returns: The output path that was written.
        :rtype: str
        """
        return self.write_normalized_difference(nir_path, red_path, output_path)

    def ndwi(self, green_path, nir_path, output_path):
        """Write NDWI = (GREEN - NIR) / (GREEN + NIR) as a Float32 GeoTIFF.

        :param green_path: Path of the green band (Sentinel-2 B03, Landsat
            SR_B3).
        :type green_path: str
        :param nir_path: Path of the NIR band (Sentinel-2 B08, Landsat SR_B5).
        :type nir_path: str
        :param output_path: The GeoTIFF path to write.
        :type output_path: str

        :returns: The output path that was written.
        :rtype: str
        """
        return self.write_normalized_difference(green_path, nir_path, output_path)

    def stats(self, raster_path):
        """Summarise a result raster for display and the AI threshold prompt.

        :param raster_path: Path of the single band raster to summarise.
        :type raster_path: str

        :returns: A dict with mean, min, max, valid_pixel_count,
            valid_pixel_percent, percent_above_0_4, and range_percent, where
            range_percent maps fixed value range labels to pixel percentages.
        :rtype: dict

        :raises ValueError: When the raster cannot be opened or holds no valid
            pixels.
        """
        dataset = gdal.Open(raster_path)
        if dataset is None:
            raise ValueError("GDAL could not open the raster: " + raster_path)

        raster_band = dataset.GetRasterBand(1)
        value_array = raster_band.ReadAsArray().astype(numpy.float32)
        band_nodata = raster_band.GetNoDataValue()
        dataset = None

        valid_mask = numpy.isfinite(value_array)
        if band_nodata is not None:
            valid_mask = numpy.logical_and(
                valid_mask, value_array != numpy.float32(band_nodata))
        valid_values = value_array[valid_mask]

        total_pixel_count = int(value_array.size)
        valid_pixel_count = int(valid_values.size)
        if valid_pixel_count == 0:
            raise ValueError(
                "The raster holds no valid pixels (everything is nodata): "
                + raster_path)

        range_definitions = [
            ("below_0", float("-inf"), 0.0),
            ("0_to_0_2", 0.0, 0.2),
            ("0_2_to_0_4", 0.2, 0.4),
            ("0_4_to_0_6", 0.4, 0.6),
            ("above_0_6", 0.6, float("inf")),
        ]
        range_percent = {}
        for range_label, range_lower, range_upper in range_definitions:
            in_range_count = int(numpy.count_nonzero(numpy.logical_and(
                valid_values > range_lower, valid_values <= range_upper)))
            range_percent[range_label] = round(
                in_range_count * 100.0 / valid_pixel_count, 2)

        return {
            "mean": round(float(numpy.mean(valid_values)), 4),
            "min": round(float(numpy.min(valid_values)), 4),
            "max": round(float(numpy.max(valid_values)), 4),
            "valid_pixel_count": valid_pixel_count,
            "valid_pixel_percent": round(
                valid_pixel_count * 100.0 / total_pixel_count, 2),
            "percent_above_0_4": round(
                int(numpy.count_nonzero(valid_values > 0.4))
                * 100.0 / valid_pixel_count, 2),
            "range_percent": range_percent,
        }

    def classify(self, raster_path, thresholds, labels, output_path):
        """Write an integer class raster from ascending breakpoint thresholds.

        Each threshold is the inclusive upper bound of its class, so class 1
        covers values at or below thresholds[0], class 2 covers values above
        thresholds[0] up to thresholds[1], and so on. Valid values above the
        last threshold land in the last class. Nodata pixels become 0, which
        is the output nodata value.

        :param raster_path: Path of the single band raster to classify.
        :type raster_path: str
        :param thresholds: Ascending class upper bound values.
        :type thresholds: list
        :param labels: One label per threshold, used by callers for styling.
        :type labels: list
        :param output_path: The classified GeoTIFF path to write.
        :type output_path: str

        :returns: The output path that was written.
        :rtype: str

        :raises ValueError: When thresholds are empty, counts mismatch, the
            thresholds are not ascending, or the raster cannot be opened.
        """
        threshold_values = [float(threshold) for threshold in thresholds]
        if not threshold_values:
            raise ValueError("At least one classification threshold is required.")
        if len(threshold_values) != len(labels):
            raise ValueError(
                "Got " + str(len(threshold_values)) + " thresholds but "
                + str(len(labels)) + " labels; the counts must match.")
        if threshold_values != sorted(threshold_values):
            raise ValueError(
                "Classification thresholds must be in ascending order: "
                + str(threshold_values))

        dataset = gdal.Open(raster_path)
        if dataset is None:
            raise ValueError("GDAL could not open the raster: " + raster_path)

        raster_band = dataset.GetRasterBand(1)
        value_array = raster_band.ReadAsArray().astype(numpy.float32)
        band_nodata = raster_band.GetNoDataValue()

        valid_mask = numpy.isfinite(value_array)
        if band_nodata is not None:
            valid_mask = numpy.logical_and(
                valid_mask, value_array != numpy.float32(band_nodata))

        class_array = numpy.zeros(value_array.shape, dtype=numpy.uint8)
        class_array[valid_mask] = len(threshold_values)
        for threshold_index in range(len(threshold_values) - 1, -1, -1):
            below_mask = numpy.logical_and(
                valid_mask, value_array <= threshold_values[threshold_index])
            class_array[below_mask] = threshold_index + 1

        output_directory = os.path.dirname(output_path)
        if output_directory and not os.path.exists(output_directory):
            os.makedirs(output_directory)

        geotiff_driver = gdal.GetDriverByName("GTiff")
        output_dataset = geotiff_driver.Create(
            output_path,
            dataset.RasterXSize,
            dataset.RasterYSize,
            1,
            gdal.GDT_Byte,
            options=["COMPRESS=DEFLATE", "TILED=YES"])
        output_dataset.SetGeoTransform(dataset.GetGeoTransform())
        output_dataset.SetProjection(dataset.GetProjection())
        output_band = output_dataset.GetRasterBand(1)
        output_band.SetNoDataValue(0)
        output_band.WriteArray(class_array)
        output_band.FlushCache()
        output_dataset = None
        dataset = None
        return output_path


class AnalysisWorker(QThread):
    """Run product extraction, an index analysis, and stats on a background thread.

    The input may be a product archive, an extracted product folder, or a
    SAFE folder loaded earlier; archives are extracted first. The progress
    signal streams human readable status lines for the Log tab, finished
    delivers a result dict with analysis_type, output_path, and stats, and
    error delivers any failure text.
    """

    progress = pyqtSignal(str)
    finished = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, analyzer, analysis_type, input_path, output_dir, parent=None):
        """Construct the worker.

        :param analyzer: The Analyzer to drive the computation through.
        :type analyzer: Analyzer
        :param analysis_type: Either "ndvi" or "ndwi".
        :type analysis_type: str
        :param input_path: A product archive, extracted product folder, or
            raster path to analyse.
        :type input_path: str
        :param output_dir: Directory the result GeoTIFF is written into.
        :type output_dir: str
        """
        super(AnalysisWorker, self).__init__(parent)
        self.analyzer = analyzer
        self.analysis_type = analysis_type
        self.input_path = input_path
        self.output_dir = output_dir

    def run(self):
        """Extract if needed, compute the index, summarise, and emit signals."""
        try:
            lower_input_path = self.input_path.lower()
            is_archive = lower_input_path.endswith(archive_suffixes)
            if is_archive or os.path.isdir(self.input_path):
                self.progress.emit(
                    "Locating bands in product: " + self.input_path)
                band_paths = self.analyzer.extract_product(self.input_path)
            else:
                raise ValueError(
                    "NDVI and NDWI need the individual band files of a "
                    "product. Select the downloaded product archive or its "
                    "extracted folder instead of a single raster file: "
                    + self.input_path)

            run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_path = os.path.join(
                self.output_dir, self.analysis_type + "_" + run_stamp + ".tif")

            if self.analysis_type == "ndwi":
                self.progress.emit(
                    "Computing NDWI from " + os.path.basename(band_paths["green"])
                    + " and " + os.path.basename(band_paths["nir"]))
                self.analyzer.ndwi(band_paths["green"], band_paths["nir"], output_path)
            else:
                self.progress.emit(
                    "Computing NDVI from " + os.path.basename(band_paths["red"])
                    + " and " + os.path.basename(band_paths["nir"]))
                self.analyzer.ndvi(band_paths["red"], band_paths["nir"], output_path)

            self.progress.emit("Computing result statistics...")
            result_stats = self.analyzer.stats(output_path)

            self.finished.emit({
                "analysis_type": self.analysis_type,
                "output_path": output_path,
                "stats": result_stats,
            })
        except Exception as analysis_error:
            self.error.emit(str(analysis_error))


class ClassifyWorker(QThread):
    """Run Analyzer.classify on a background thread.

    finished delivers the classified raster path; error delivers any failure
    text so the UI can surface it in the Log tab.
    """

    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, analyzer, raster_path, thresholds, labels, output_path,
                 parent=None):
        """Construct the worker.

        :param analyzer: The Analyzer to classify through.
        :type analyzer: Analyzer
        :param raster_path: The result raster to classify.
        :type raster_path: str
        :param thresholds: Ascending class upper bound values.
        :type thresholds: list
        :param labels: One label per threshold.
        :type labels: list
        :param output_path: The classified GeoTIFF path to write.
        :type output_path: str
        """
        super(ClassifyWorker, self).__init__(parent)
        self.analyzer = analyzer
        self.raster_path = raster_path
        self.thresholds = thresholds
        self.labels = labels
        self.output_path = output_path

    def run(self):
        """Classify the raster and emit either finished or error."""
        try:
            written_path = self.analyzer.classify(
                self.raster_path, self.thresholds, self.labels, self.output_path)
            self.finished.emit(written_path)
        except Exception as classify_error:
            self.error.emit(str(classify_error))
