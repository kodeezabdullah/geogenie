# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        begin                : 2026-06-10
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 This script initializes the plugin, making it known to QGIS.
"""


def classFactory(iface):
    """Load the GeoGenie plugin class.

    :param iface: A QGIS interface instance.
    :type iface: QgsInterface
    """
    from .geogenie import GeoGenie
    return GeoGenie(iface)
