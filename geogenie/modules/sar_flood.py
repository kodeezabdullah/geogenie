# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie SarFlood
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 Basic Sentinel-1 GRD flood detection. A before scene and an after scene are
 each exported to a geocoded backscatter GeoTIFF, converted to decibels, and
 differenced; pixels whose backscatter dropped below a threshold are marked
 as flooded in a binary mask. pyroSAR is used to identify and validate GRD
 products and is import guarded with the exact pip command, so a missing
 library degrades gracefully instead of breaking plugin load.

 What works WITHOUT SNAP: product identification through pyroSAR.identify,
 extraction of the GRD measurement GeoTIFF, geocoding through the embedded
 GCPs with gdal.Warp, dB conversion, differencing, and masking. What needs
 SNAP and is deliberately NOT attempted here: radiometric calibration to
 true sigma0, precise orbit application, thermal noise removal, and terrain
 correction; pyroSAR drives all of those through SNAP's gpt executable. Per
 the GeoGenie brief, heavy SAR processing stays manual: users who need
 calibrated sigma0 run SNAP themselves and feed the resulting GeoTIFFs in.
 For change detection the uncalibrated dB difference of two scenes from the
 same orbit remains a usable signal, and every preprocess run logs a clear
 message stating that calibration was skipped.

 Nothing in this module touches the network. All heavy work is driven
 through QThread workers so the QGIS UI never freezes.
"""

import os
import zipfile

import numpy
from osgeo import gdal

from qgis.PyQt.QtCore import QThread, pyqtSignal


pyrosar_pip_command = "python -m pip install pyroSAR"


def safe_extract_zip(zip_handle, extract_directory):
    """Extract a ZipFile only after checking every member stays in bounds.

    Rejects archive members whose names would escape the extraction directory
    (the Zip Slip path traversal class) before writing anything to disk.

    :param zip_handle: An open zipfile.ZipFile.
    :type zip_handle: zipfile.ZipFile
    :param extract_directory: The directory extraction must stay inside.
    :type extract_directory: str

    :raises ValueError: When any member would be written outside the directory.
    """
    real_extract_directory = os.path.realpath(extract_directory)
    for member_name in zip_handle.namelist():
        member_target = os.path.realpath(
            os.path.join(extract_directory, member_name))
        common_prefix = os.path.commonpath(
            [real_extract_directory, member_target])
        if common_prefix != real_extract_directory:
            raise ValueError(
                "Unsafe path in archive (path traversal blocked): " + member_name)
        zip_handle.extract(member_name, extract_directory)

db_nodata_value = -9999.0
flood_mask_nodata_value = 255

calibration_skipped_message = (
    "Calibration to sigma0 was skipped: it requires SNAP, which pyroSAR "
    "drives through the gpt executable. The exported backscatter is "
    "uncalibrated digital numbers; dB differencing between scenes from the "
    "same orbit is still valid for flood change detection. For calibrated "
    "sigma0, process the scenes in SNAP manually and analyse the resulting "
    "GeoTIFFs instead.")


def require_pyrosar():
    """Import and return pyroSAR, raising a descriptive error if it is missing.

    :returns: The imported pyroSAR module.
    :rtype: module

    :raises ImportError: When pyroSAR is not installed, carrying the pip
        command.
    """
    try:
        import pyroSAR
    except ImportError:
        raise ImportError(
            "The pyroSAR library is required for SAR flood detection but is "
            "not installed. Install it with: " + pyrosar_pip_command)
    return pyroSAR


class SarFlood:
    """Basic Sentinel-1 GRD preprocessing and threshold flood masking.

    preprocess turns a GRD product zip into a geocoded backscatter GeoTIFF
    without SNAP (see the module docstring for exactly what that means),
    to_db converts backscatter to decibels, flood_mask differences a before
    and after dB raster into a binary flood mask, and suggest_threshold
    summarises the difference for the AI threshold suggestion.
    """

    def preprocess(self, grd_zip_path, output_dir, progress_callback=None):
        """Export a geocoded backscatter GeoTIFF from a Sentinel-1 GRD zip.

        The product is identified and validated through pyroSAR, the zip is
        extracted next to itself, the VV polarisation measurement GeoTIFF is
        selected (falling back to the first measurement file when VV is
        absent), and gdal.Warp geocodes it to EPSG:4326 using the ground
        control points embedded in the measurement file. This is pyroSAR's
        SNAP-free path: no calibration, orbit, noise, or terrain correction
        steps run, and a clear message saying so is sent to the progress
        callback. GeoTIFF inputs that were already preprocessed (for example
        in SNAP) should skip this method entirely.

        :param grd_zip_path: Path to the Sentinel-1 GRD product zip.
        :type grd_zip_path: str
        :param output_dir: Directory the backscatter GeoTIFF is written into.
        :type output_dir: str
        :param progress_callback: Optional callable receiving status lines.
        :type progress_callback: callable

        :returns: The path of the geocoded backscatter GeoTIFF.
        :rtype: str

        :raises ImportError: When pyroSAR is not installed.
        :raises ValueError: When the product is not a usable Sentinel-1 GRD
            zip or holds no measurement files.
        """
        pyrosar = require_pyrosar()

        if not os.path.exists(grd_zip_path):
            raise FileNotFoundError("GRD product not found: " + grd_zip_path)

        try:
            identified_product = pyrosar.identify(grd_zip_path)
        except Exception as identify_error:
            raise ValueError(
                "pyroSAR could not identify the product as a SAR scene: "
                + grd_zip_path + " (" + str(identify_error) + ")")

        product_type = str(getattr(identified_product, "product", ""))
        sensor_name = str(getattr(identified_product, "sensor", ""))
        if progress_callback is not None:
            progress_callback(
                "Identified product: sensor " + sensor_name + ", type "
                + product_type)
        if "GRD" not in product_type.upper():
            raise ValueError(
                "The product is not a GRD scene (type " + product_type + "). "
                "Flood detection needs Sentinel-1 GRD products.")

        product_stem = os.path.basename(grd_zip_path)
        if product_stem.lower().endswith(".zip"):
            product_stem = product_stem[:len(product_stem) - 4]
        extract_directory = os.path.join(
            os.path.dirname(grd_zip_path), product_stem)
        already_extracted = (
            os.path.isdir(extract_directory)
            and len(os.listdir(extract_directory)) > 0)
        if not already_extracted:
            if progress_callback is not None:
                progress_callback("Extracting GRD product: " + grd_zip_path)
            with zipfile.ZipFile(grd_zip_path, "r") as archive_handle:
                safe_extract_zip(archive_handle, extract_directory)

        measurement_paths = []
        for walk_root, walk_directories, walk_file_names in os.walk(extract_directory):
            normalized_root = walk_root.replace("\\", "/").lower()
            if not normalized_root.endswith("/measurement"):
                continue
            for walk_file_name in walk_file_names:
                if walk_file_name.lower().endswith((".tif", ".tiff")):
                    measurement_paths.append(
                        os.path.join(walk_root, walk_file_name))
        if not measurement_paths:
            raise ValueError(
                "No measurement GeoTIFFs were found in the GRD product under "
                + extract_directory)

        selected_measurement_path = measurement_paths[0]
        for measurement_path in measurement_paths:
            if "-vv-" in os.path.basename(measurement_path).lower():
                selected_measurement_path = measurement_path
                break
        if progress_callback is not None:
            progress_callback(
                "Selected measurement: "
                + os.path.basename(selected_measurement_path))
            progress_callback(calibration_skipped_message)

        if not os.path.exists(output_dir):
            os.makedirs(output_dir)
        output_path = os.path.join(output_dir, product_stem + "_backscatter.tif")

        if progress_callback is not None:
            progress_callback(
                "Geocoding measurement to EPSG:4326 with gdal.Warp...")
        warped_dataset = gdal.Warp(
            output_path,
            selected_measurement_path,
            dstSRS="EPSG:4326",
            format="GTiff",
            outputType=gdal.GDT_Float32,
            dstNodata=0,
            creationOptions=["COMPRESS=DEFLATE", "TILED=YES"])
        if warped_dataset is None:
            raise ValueError(
                "gdal.Warp failed to geocode the measurement file: "
                + selected_measurement_path)
        warped_dataset = None

        return output_path

    def to_db(self, geotiff_path, output_path):
        """Convert a backscatter GeoTIFF to decibels as 10 * log10(value).

        Pixels at or below zero have no defined logarithm and become the
        -9999 nodata value, guarded with numpy.errstate. When the input holds
        uncalibrated digital numbers the result is a relative dB scale, which
        differencing between scenes cancels out.

        :param geotiff_path: Path of the backscatter GeoTIFF to convert.
        :type geotiff_path: str
        :param output_path: The dB GeoTIFF path to write.
        :type output_path: str

        :returns: The output path that was written.
        :rtype: str

        :raises ValueError: When the raster cannot be opened.
        """
        dataset = gdal.Open(geotiff_path)
        if dataset is None:
            raise ValueError("GDAL could not open the raster: " + geotiff_path)

        raster_band = dataset.GetRasterBand(1)
        value_array = raster_band.ReadAsArray().astype(numpy.float32)
        band_nodata = raster_band.GetNoDataValue()

        valid_mask = value_array > 0
        if band_nodata is not None:
            valid_mask = numpy.logical_and(
                valid_mask, value_array != numpy.float32(band_nodata))

        with numpy.errstate(divide="ignore", invalid="ignore"):
            db_array = 10.0 * numpy.log10(value_array)
        db_array[numpy.logical_not(valid_mask)] = db_nodata_value
        db_array[numpy.logical_not(numpy.isfinite(db_array))] = db_nodata_value

        output_directory = os.path.dirname(output_path)
        if output_directory and not os.path.exists(output_directory):
            os.makedirs(output_directory)

        geotiff_driver = gdal.GetDriverByName("GTiff")
        output_dataset = geotiff_driver.Create(
            output_path,
            dataset.RasterXSize,
            dataset.RasterYSize,
            1,
            gdal.GDT_Float32,
            options=["COMPRESS=DEFLATE", "TILED=YES"])
        output_dataset.SetGeoTransform(dataset.GetGeoTransform())
        output_dataset.SetProjection(dataset.GetProjection())
        output_band = output_dataset.GetRasterBand(1)
        output_band.SetNoDataValue(db_nodata_value)
        output_band.WriteArray(db_array)
        output_band.FlushCache()
        output_dataset = None
        dataset = None
        return output_path

    def read_aligned_db_pair(self, before_db_path, after_db_path):
        """Read a before and after dB raster as arrays on the before grid.

        Two separately geocoded acquisitions rarely share an exact pixel
        grid, so the after raster is resampled onto the before raster's
        extent and resolution through an in-memory gdal.Warp before the
        arrays are compared.

        :param before_db_path: Path of the before dB raster.
        :type before_db_path: str
        :param after_db_path: Path of the after dB raster.
        :type after_db_path: str

        :returns: A tuple of (before_dataset, before_array, after_array,
            valid_mask) where valid_mask marks pixels valid in both rasters.
        :rtype: tuple

        :raises ValueError: When either raster cannot be opened or aligned.
        """
        before_dataset = gdal.Open(before_db_path)
        if before_dataset is None:
            raise ValueError("GDAL could not open the raster: " + before_db_path)
        after_dataset = gdal.Open(after_db_path)
        if after_dataset is None:
            raise ValueError("GDAL could not open the raster: " + after_db_path)

        before_geotransform = before_dataset.GetGeoTransform()
        before_width = before_dataset.RasterXSize
        before_height = before_dataset.RasterYSize
        minimum_x = before_geotransform[0]
        maximum_y = before_geotransform[3]
        maximum_x = minimum_x + before_geotransform[1] * before_width
        minimum_y = maximum_y + before_geotransform[5] * before_height

        aligned_after_dataset = gdal.Warp(
            "",
            after_dataset,
            format="VRT",
            dstSRS=before_dataset.GetProjection(),
            outputBounds=(minimum_x, minimum_y, maximum_x, maximum_y),
            width=before_width,
            height=before_height,
            dstNodata=db_nodata_value)
        if aligned_after_dataset is None:
            raise ValueError(
                "gdal.Warp could not align the after raster onto the before "
                "raster grid. Check that the two scenes overlap.")

        before_array = before_dataset.GetRasterBand(1).ReadAsArray().astype(
            numpy.float32)
        after_array = aligned_after_dataset.GetRasterBand(1).ReadAsArray().astype(
            numpy.float32)
        aligned_after_dataset = None
        after_dataset = None

        valid_mask = numpy.logical_and(
            numpy.logical_and(
                before_array != numpy.float32(db_nodata_value),
                after_array != numpy.float32(db_nodata_value)),
            numpy.logical_and(
                numpy.isfinite(before_array), numpy.isfinite(after_array)))

        return before_dataset, before_array, after_array, valid_mask

    def flood_mask(self, before_db_path, after_db_path, threshold, output_path):
        """Write a binary flood mask from a before and after dB raster.

        The after raster is aligned onto the before raster grid, the dB
        difference (after minus before) is computed, and pixels whose
        backscatter dropped to or below the threshold (a negative dB value
        such as -3) are marked 1 for flooded; other valid pixels are 0 and
        pixels invalid in either input carry the 255 nodata value.

        :param before_db_path: Path of the before dB raster.
        :type before_db_path: str
        :param after_db_path: Path of the after dB raster.
        :type after_db_path: str
        :param threshold: The dB drop at or below which a pixel is flooded.
        :type threshold: float
        :param output_path: The mask GeoTIFF path to write.
        :type output_path: str

        :returns: The output path that was written.
        :rtype: str

        :raises ValueError: When the rasters cannot be opened or aligned.
        """
        before_dataset, before_array, after_array, valid_mask = (
            self.read_aligned_db_pair(before_db_path, after_db_path))

        difference_array = after_array - before_array
        mask_array = numpy.full(
            before_array.shape, flood_mask_nodata_value, dtype=numpy.uint8)
        mask_array[valid_mask] = 0
        flooded_mask = numpy.logical_and(
            valid_mask, difference_array <= float(threshold))
        mask_array[flooded_mask] = 1

        output_directory = os.path.dirname(output_path)
        if output_directory and not os.path.exists(output_directory):
            os.makedirs(output_directory)

        geotiff_driver = gdal.GetDriverByName("GTiff")
        output_dataset = geotiff_driver.Create(
            output_path,
            before_dataset.RasterXSize,
            before_dataset.RasterYSize,
            1,
            gdal.GDT_Byte,
            options=["COMPRESS=DEFLATE", "TILED=YES"])
        output_dataset.SetGeoTransform(before_dataset.GetGeoTransform())
        output_dataset.SetProjection(before_dataset.GetProjection())
        output_band = output_dataset.GetRasterBand(1)
        output_band.SetNoDataValue(flood_mask_nodata_value)
        output_band.WriteArray(mask_array)
        output_band.FlushCache()
        output_dataset = None
        before_dataset = None
        return output_path

    def suggest_threshold(self, before_path, after_path):
        """Summarise the dB difference of two scenes for the AI suggestion.

        :param before_path: Path of the before dB raster.
        :type before_path: str
        :param after_path: Path of the after dB raster.
        :type after_path: str

        :returns: A dict with difference_mean, difference_min, difference_max,
            percentile_5, percentile_10, percentile_25,
            percent_below_minus_3_db, and valid_pixel_percent.
        :rtype: dict

        :raises ValueError: When the rasters cannot be opened, aligned, or
            share no valid overlap.
        """
        before_dataset, before_array, after_array, valid_mask = (
            self.read_aligned_db_pair(before_path, after_path))
        before_dataset = None

        difference_values = (after_array - before_array)[valid_mask]
        total_pixel_count = int(before_array.size)
        valid_pixel_count = int(difference_values.size)
        if valid_pixel_count == 0:
            raise ValueError(
                "The before and after scenes share no valid overlapping "
                "pixels. Check that both cover the same area.")

        return {
            "difference_mean": round(float(numpy.mean(difference_values)), 4),
            "difference_min": round(float(numpy.min(difference_values)), 4),
            "difference_max": round(float(numpy.max(difference_values)), 4),
            "percentile_5": round(
                float(numpy.percentile(difference_values, 5)), 4),
            "percentile_10": round(
                float(numpy.percentile(difference_values, 10)), 4),
            "percentile_25": round(
                float(numpy.percentile(difference_values, 25)), 4),
            "percent_below_minus_3_db": round(
                int(numpy.count_nonzero(difference_values <= -3.0))
                * 100.0 / valid_pixel_count, 2),
            "valid_pixel_percent": round(
                valid_pixel_count * 100.0 / total_pixel_count, 2),
        }


class FloodAnalysisWorker(QThread):
    """Prepare a before and after scene pair for flood masking on a thread.

    Each input that is a zip archive runs through SarFlood.preprocess; inputs
    already ending in _db.tif are treated as decibel rasters, while any other
    GeoTIFF is converted with to_db. Once both dB rasters exist the worker
    computes the difference statistics for the AI threshold suggestion. The
    progress signal streams status lines for the Log tab, finished delivers a
    dict with analysis_type, before_db_path, after_db_path, and stats, and
    error delivers any failure text.
    """

    progress = pyqtSignal(str)
    finished = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, sar_flood, before_path, after_path, output_dir, parent=None):
        """Construct the worker.

        :param sar_flood: The SarFlood to drive processing through.
        :type sar_flood: SarFlood
        :param before_path: The before scene: a GRD zip or a GeoTIFF.
        :type before_path: str
        :param after_path: The after scene: a GRD zip or a GeoTIFF.
        :type after_path: str
        :param output_dir: Directory intermediate and result files go into.
        :type output_dir: str
        """
        super(FloodAnalysisWorker, self).__init__(parent)
        self.sar_flood = sar_flood
        self.before_path = before_path
        self.after_path = after_path
        self.output_dir = output_dir

    def prepare_db_raster(self, scene_path, scene_role):
        """Turn one input scene into a dB raster path.

        :param scene_path: The scene input: a GRD zip or a GeoTIFF.
        :type scene_path: str
        :param scene_role: "before" or "after", used in log lines and names.
        :type scene_role: str

        :returns: The path of the dB raster for the scene.
        :rtype: str
        """
        working_path = scene_path
        if working_path.lower().endswith(".zip"):
            self.progress.emit("Preprocessing " + scene_role + " GRD product...")
            working_path = self.sar_flood.preprocess(
                working_path, self.output_dir,
                progress_callback=self.progress.emit)

        if working_path.lower().endswith("_db.tif"):
            self.progress.emit(
                "Using " + scene_role + " raster as decibels already: "
                + os.path.basename(working_path))
            return working_path

        raster_stem = os.path.splitext(os.path.basename(working_path))[0]
        db_output_path = os.path.join(self.output_dir, raster_stem + "_db.tif")
        self.progress.emit(
            "Converting " + scene_role + " raster to decibels...")
        return self.sar_flood.to_db(working_path, db_output_path)

    def run(self):
        """Prepare both scenes, compute difference stats, and emit signals."""
        try:
            before_db_path = self.prepare_db_raster(self.before_path, "before")
            after_db_path = self.prepare_db_raster(self.after_path, "after")
            self.progress.emit("Computing backscatter difference statistics...")
            difference_stats = self.sar_flood.suggest_threshold(
                before_db_path, after_db_path)
            self.finished.emit({
                "analysis_type": "flood",
                "before_db_path": before_db_path,
                "after_db_path": after_db_path,
                "stats": difference_stats,
            })
        except Exception as flood_error:
            self.error.emit(str(flood_error))


class FloodMaskWorker(QThread):
    """Run SarFlood.flood_mask on a background thread.

    finished delivers the mask raster path; error delivers any failure text
    so the UI can surface it in the Log tab.
    """

    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, sar_flood, before_db_path, after_db_path, threshold,
                 output_path, parent=None):
        """Construct the worker.

        :param sar_flood: The SarFlood to mask through.
        :type sar_flood: SarFlood
        :param before_db_path: Path of the before dB raster.
        :type before_db_path: str
        :param after_db_path: Path of the after dB raster.
        :type after_db_path: str
        :param threshold: The dB drop at or below which a pixel is flooded.
        :type threshold: float
        :param output_path: The mask GeoTIFF path to write.
        :type output_path: str
        """
        super(FloodMaskWorker, self).__init__(parent)
        self.sar_flood = sar_flood
        self.before_db_path = before_db_path
        self.after_db_path = after_db_path
        self.threshold = threshold
        self.output_path = output_path

    def run(self):
        """Write the flood mask and emit either finished or error."""
        try:
            written_path = self.sar_flood.flood_mask(
                self.before_db_path, self.after_db_path, self.threshold,
                self.output_path)
            self.finished.emit(written_path)
        except Exception as mask_error:
            self.error.emit(str(mask_error))
