# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie DockPanel
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 The single dock panel for GeoGenie. Holds the five workflow tabs (AI, Fetch,
 Analyze, Pipeline, Log) and a gear button that opens the settings dialog.
 Phase 1 tabs are placeholders.
"""

from qgis.PyQt.QtCore import pyqtSignal, Qt
from qgis.PyQt.QtWidgets import (
    QDockWidget,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QLabel,
    QToolButton,
)

from .settings_dialog import SettingsDialog


class GeoGenieDockPanel(QDockWidget):
    """Dockable panel containing the five GeoGenie workflow tabs.

    A gear tool button in the top row opens the settings dialog. The panel emits
    closingPlugin so the host plugin can run cleanup when the dock is closed.
    """

    closingPlugin = pyqtSignal()

    tab_titles = ["AI", "Fetch", "Analyze", "Pipeline", "Log"]

    def __init__(self, parent=None):
        """Build the dock contents: gear row plus the five-tab widget."""
        super(GeoGenieDockPanel, self).__init__(parent)
        self.setWindowTitle("GeoGenie")
        self.setObjectName("GeoGenieDockPanel")

        container_widget = QWidget()
        container_layout = QVBoxLayout(container_widget)
        container_layout.setContentsMargins(4, 4, 4, 4)

        top_row_layout = QHBoxLayout()
        top_row_layout.addStretch(1)
        self.settings_button = QToolButton()
        self.settings_button.setText("⚙")
        self.settings_button.setToolTip("GeoGenie Settings")
        self.settings_button.clicked.connect(self.open_settings_dialog)
        top_row_layout.addWidget(self.settings_button)
        container_layout.addLayout(top_row_layout)

        self.tab_widget = QTabWidget()
        for tab_title in self.tab_titles:
            self.tab_widget.addTab(self.build_placeholder_tab(tab_title), tab_title)
        container_layout.addWidget(self.tab_widget)

        self.setWidget(container_widget)

    def build_placeholder_tab(self, tab_title):
        """Build an empty tab with a centered placeholder label.

        :param tab_title: The name of the tab, shown in the placeholder text.
        :type tab_title: str

        :returns: A QWidget holding the centered placeholder label.
        :rtype: QWidget
        """
        tab_widget = QWidget()
        tab_layout = QVBoxLayout(tab_widget)
        placeholder_label = QLabel(tab_title + " tab — coming soon")
        placeholder_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tab_layout.addWidget(placeholder_label)
        return tab_widget

    def open_settings_dialog(self):
        """Open the modal settings dialog parented to this dock panel."""
        settings_dialog = SettingsDialog(self)
        settings_dialog.exec()

    def closeEvent(self, event):
        """Emit closingPlugin so the host plugin can clean up, then accept."""
        self.closingPlugin.emit()
        event.accept()
