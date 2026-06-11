# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie dependency_checker
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 The single source of truth for GeoGenie's optional Python libraries. No
 automatic pip installs are ever performed. find_missing_dependencies()
 reports which libraries are absent so the chat onboarding step, the chat
 error-recovery Install guide button, and the settings Check dependencies
 button can all show the same guided dependency card. The plugin always
 loads regardless of what is missing; only the affected features are
 disabled until the libraries are installed.
"""

# Import name mapped to the pip package name and the GeoGenie feature that
# needs it. Some libraries import under a different name than the package on
# PyPI, so the import name is checked while the pip name is what gets
# installed. The feature line is shown one per missing library in the card.
required_libraries = {
    "sentinelsat": {
        "package": "sentinelsat",
        "feature": "Satellite download (Sentinel imagery fetch)",
    },
    "osmnx": {
        "package": "osmnx",
        "feature": "OSM data pull (roads, buildings, places)",
    },
    "rasterio": {
        "package": "rasterio",
        "feature": "Raster handling (reading and writing imagery)",
    },
    "geopandas": {
        "package": "geopandas",
        "feature": "Vector handling (clipping and geometry)",
    },
    "pyroSAR": {
        "package": "pyroSAR",
        "feature": "SAR flood detection (radar processing)",
    },
    "sklearn": {
        "package": "scikit-learn",
        "feature": "LULC classification (land cover machine learning)",
    },
    "apscheduler": {
        "package": "APScheduler",
        "feature": "Scheduler scripts (timed pipeline runs)",
    },
}


def find_missing_dependencies():
    """Attempt to import every required library and collect the missing ones.

    The check is purely local; no network call is ever made. Each returned
    entry carries both the pip package name and the feature description so a
    caller can build the dependency card without re-deriving anything.

    :returns: One dict per missing library, each with "package" and
        "feature" keys, in declaration order.
    :rtype: list
    """
    missing_libraries = []
    for import_name in required_libraries:
        try:
            __import__(import_name)
        except Exception:
            # A plain ImportError means the package is absent, but native
            # bindings (rasterio, geopandas, pyroSAR over GDAL) can raise
            # OSError or RuntimeError when their shared libraries are broken
            # or mismatched. Either way the feature is unavailable, and the
            # dependency check must never crash the plugin load, so any import
            # failure is treated as a missing library.
            missing_libraries.append(required_libraries[import_name])
    return missing_libraries


def build_pip_command(missing_libraries):
    """Build a single copy-paste pip install command for the missing packages.

    :param missing_libraries: The dicts returned by find_missing_dependencies.
    :type missing_libraries: list

    :returns: A pip install command string, or an empty string if none missing.
    :rtype: str
    """
    if not missing_libraries:
        return ""
    package_names = [library_entry["package"] for library_entry in missing_libraries]
    return "python -m pip install " + " ".join(package_names)
