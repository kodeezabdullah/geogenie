# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie OsmPuller and layer auto-load helpers
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 OpenStreetMap feature extraction through osmnx plus the shared QGIS layer
 auto-load helpers used across the data modules. Every osmnx call is wrapped in
 an import guard that raises a descriptive ImportError carrying the exact pip
 command when the library is absent, so the Fetch tab can degrade gracefully
 instead of crashing. All network access is user triggered; nothing here runs
 on startup.
"""

import os

from qgis.core import QgsProject, QgsRasterLayer, QgsVectorLayer


osmnx_pip_command = "python -m pip install osmnx"

geopackage_driver_name = "GPKG"


def require_osmnx():
    """Import and return osmnx, raising a descriptive error if it is missing.

    :returns: The imported osmnx module.
    :rtype: module

    :raises ImportError: When osmnx is not installed, carrying the pip command.
    """
    try:
        import osmnx
    except ImportError:
        raise ImportError(
            "The osmnx library is required for OpenStreetMap downloads but is "
            "not installed. Install it with: " + osmnx_pip_command)
    return osmnx


def load_raster(raster_path, layer_name):
    """Add a raster file to the current QGIS project after a validity check.

    :param raster_path: Filesystem path to the raster to load.
    :type raster_path: str
    :param layer_name: Display name for the layer in the layer tree.
    :type layer_name: str

    :returns: The loaded raster layer.
    :rtype: QgsRasterLayer

    :raises FileNotFoundError: When the raster path does not exist.
    :raises ValueError: When QGIS cannot build a valid raster layer.
    """
    if not os.path.exists(raster_path):
        raise FileNotFoundError("Raster file not found: " + raster_path)

    raster_layer = QgsRasterLayer(raster_path, layer_name)
    if not raster_layer.isValid():
        raise ValueError(
            "QGIS could not load the raster as a valid layer: " + raster_path)

    QgsProject.instance().addMapLayer(raster_layer)
    return raster_layer


def load_vector(vector_path, layer_name):
    """Add a vector file to the current QGIS project after a validity check.

    :param vector_path: Filesystem path to the vector dataset to load.
    :type vector_path: str
    :param layer_name: Display name for the layer in the layer tree.
    :type layer_name: str

    :returns: The loaded vector layer.
    :rtype: QgsVectorLayer

    :raises FileNotFoundError: When the vector path does not exist.
    :raises ValueError: When QGIS cannot build a valid vector layer.
    """
    if not os.path.exists(vector_path):
        raise FileNotFoundError("Vector file not found: " + vector_path)

    vector_layer = QgsVectorLayer(vector_path, layer_name, "ogr")
    if not vector_layer.isValid():
        raise ValueError(
            "QGIS could not load the vector as a valid layer: " + vector_path)

    QgsProject.instance().addMapLayer(vector_layer)
    return vector_layer


class OsmPuller:
    """Pull OpenStreetMap feature layers through osmnx into GeoPackages.

    Each fetch method resolves a free text area name through osmnx geocoding,
    downloads the requested feature class, writes it to a GeoPackage under the
    configured output save path, and returns the written file path. The osmnx
    import is deferred to call time and guarded so a missing library produces a
    clear ImportError rather than breaking plugin load.
    """

    building_tags = {"building": True}
    water_tags = {"natural": ["water"], "water": True, "waterway": True}

    def __init__(self, settings_manager):
        """Construct the OSM puller.

        :param settings_manager: Shared SettingsManager used to resolve the
            output save path.
        :type settings_manager: SettingsManager
        """
        self.settings_manager = settings_manager

    def build_output_path(self, area_name, feature_kind):
        """Build the GeoPackage path for an area and feature kind.

        The output directory is created when it does not already exist. The
        area name is reduced to a filesystem safe token so the file name stays
        readable and predictable.

        :param area_name: The free text area of interest.
        :type area_name: str
        :param feature_kind: A short feature label such as "buildings".
        :type feature_kind: str

        :returns: The full path the GeoPackage should be written to.
        :rtype: str
        """
        output_directory = self.settings_manager.get_output_save_path()
        if not os.path.exists(output_directory):
            os.makedirs(output_directory)

        safe_area_token = "".join(
            character if character.isalnum() else "_"
            for character in area_name).strip("_").lower()
        if not safe_area_token:
            safe_area_token = "area"

        file_name = safe_area_token + "_" + feature_kind + ".gpkg"
        return os.path.join(output_directory, file_name)

    def write_geodataframe(self, geodataframe, output_path, layer_name):
        """Write a GeoDataFrame to a GeoPackage, raising on an empty result.

        :param geodataframe: The features returned by osmnx.
        :type geodataframe: geopandas.GeoDataFrame
        :param output_path: The GeoPackage path to write.
        :type output_path: str
        :param layer_name: The layer name to store inside the GeoPackage.
        :type layer_name: str

        :returns: The output path that was written.
        :rtype: str

        :raises ValueError: When OpenStreetMap returned no matching features.
        """
        if geodataframe is None or len(geodataframe) == 0:
            raise ValueError(
                "OpenStreetMap returned no " + layer_name + " features for "
                "this area. Try a larger or differently named area.")

        geodataframe.to_file(
            output_path, layer=layer_name, driver=geopackage_driver_name)
        return output_path

    def fetch_buildings(self, area_name):
        """Download building footprints for an area into a GeoPackage.

        :param area_name: The free text area of interest.
        :type area_name: str

        :returns: The path to the written GeoPackage.
        :rtype: str

        :raises ImportError: When osmnx is not installed.
        :raises ValueError: When no buildings are found for the area.
        """
        osmnx = require_osmnx()
        building_features = osmnx.features_from_place(area_name, self.building_tags)
        output_path = self.build_output_path(area_name, "buildings")
        return self.write_geodataframe(building_features, output_path, "buildings")

    def fetch_roads(self, area_name):
        """Download the drivable road network for an area into a GeoPackage.

        The osmnx graph is converted to its edge GeoDataFrame so the roads land
        as line features in the GeoPackage.

        :param area_name: The free text area of interest.
        :type area_name: str

        :returns: The path to the written GeoPackage.
        :rtype: str

        :raises ImportError: When osmnx is not installed.
        :raises ValueError: When no roads are found for the area.
        """
        osmnx = require_osmnx()
        road_graph = osmnx.graph_from_place(area_name, network_type="drive")
        road_nodes, road_edges = osmnx.graph_to_gdfs(road_graph)
        output_path = self.build_output_path(area_name, "roads")
        return self.write_geodataframe(road_edges, output_path, "roads")

    def fetch_water(self, area_name):
        """Download water bodies and waterways for an area into a GeoPackage.

        :param area_name: The free text area of interest.
        :type area_name: str

        :returns: The path to the written GeoPackage.
        :rtype: str

        :raises ImportError: When osmnx is not installed.
        :raises ValueError: When no water features are found for the area.
        """
        osmnx = require_osmnx()
        water_features = osmnx.features_from_place(area_name, self.water_tags)
        output_path = self.build_output_path(area_name, "water")
        return self.write_geodataframe(water_features, output_path, "water")

    def fetch_boundary(self, area_name):
        """Download the administrative boundary polygon for an area.

        :param area_name: The free text area of interest.
        :type area_name: str

        :returns: The path to the written GeoPackage.
        :rtype: str

        :raises ImportError: When osmnx is not installed.
        :raises ValueError: When no boundary is found for the area.
        """
        osmnx = require_osmnx()
        boundary_features = osmnx.geocode_to_gdf(area_name)
        output_path = self.build_output_path(area_name, "boundary")
        return self.write_geodataframe(boundary_features, output_path, "boundary")
