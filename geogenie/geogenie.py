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

 Main plugin class. Registers a single toolbar action that toggles the dock
 panel, runs the dependency check once on startup, and cleans up on unload.
"""

import os.path

from qgis.PyQt.QtCore import QLocale, QTranslator, QCoreApplication, Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction
from qgis.core import QgsSettings

from .ui.dock_panel import GeoGenieDockPanel
from .core.dependency_checker import find_missing_dependencies, DependencyDialog


class GeoGenie:
    """QGIS plugin implementation for GeoGenie."""

    def __init__(self, iface):
        """Constructor.

        :param iface: An interface instance that will be passed to this class
            which provides the hook by which you can manipulate the QGIS
            application at run time.
        :type iface: QgsInterface
        """
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)

        locale = QgsSettings().value('locale/userLocale', QLocale().name())[0:2]
        locale_path = os.path.join(self.plugin_dir, 'i18n', '{}.qm'.format(locale))
        if os.path.exists(locale_path):
            self.translator = QTranslator()
            self.translator.load(locale_path)
            QCoreApplication.installTranslator(self.translator)

        self.menu = self.tr(u'&GeoGenie')
        self.toolbar_action = None
        self.dock_panel = None
        self.dependency_check_done = False

    def tr(self, message):
        """Get the translation for a string using the Qt translation API.

        :param message: String for translation.
        :type message: str

        :returns: Translated version of message.
        :rtype: str
        """
        return QCoreApplication.translate('GeoGenie', message)

    def initGui(self):
        """Register the single toolbar action and run the startup dependency check."""
        icon_path = os.path.join(self.plugin_dir, 'icon.png')
        self.toolbar_action = QAction(
            QIcon(icon_path),
            self.tr(u'GeoGenie'),
            self.iface.mainWindow())
        self.toolbar_action.setCheckable(True)
        self.toolbar_action.triggered.connect(self.toggle_dock_panel)
        self.iface.addToolBarIcon(self.toolbar_action)
        self.iface.addPluginToMenu(self.menu, self.toolbar_action)

        self.run_dependency_check()

    def run_dependency_check(self):
        """Run the dependency check once and show the dialog only if libs are missing.

        The plugin loads fully regardless of the result. No installs occur.
        """
        if self.dependency_check_done:
            return
        self.dependency_check_done = True
        missing_package_names = find_missing_dependencies()
        if missing_package_names:
            dependency_dialog = DependencyDialog(missing_package_names, self.iface.mainWindow())
            dependency_dialog.show()

    def toggle_dock_panel(self):
        """Show the dock panel if hidden, hide it if visible."""
        if self.dock_panel is None:
            self.dock_panel = GeoGenieDockPanel(self.iface.mainWindow())
            self.dock_panel.closingPlugin.connect(self.on_dock_panel_closed)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_panel)
            self.dock_panel.show()
            self.toolbar_action.setChecked(True)
            return

        if self.dock_panel.isVisible():
            self.dock_panel.hide()
            self.toolbar_action.setChecked(False)
        else:
            self.dock_panel.show()
            self.toolbar_action.setChecked(True)

    def on_dock_panel_closed(self):
        """Keep the toolbar action toggle in sync when the dock is closed."""
        self.toolbar_action.setChecked(False)

    def unload(self):
        """Remove the toolbar action and dock panel cleanly from the QGIS GUI."""
        if self.dock_panel is not None:
            self.dock_panel.closingPlugin.disconnect(self.on_dock_panel_closed)
            self.iface.removeDockWidget(self.dock_panel)
            self.dock_panel.deleteLater()
            self.dock_panel = None

        if self.toolbar_action is not None:
            self.iface.removePluginMenu(self.menu, self.toolbar_action)
            self.iface.removeToolBarIcon(self.toolbar_action)
            self.toolbar_action = None
