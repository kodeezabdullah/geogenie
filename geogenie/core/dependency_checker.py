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

 Startup dependency check. No automatic pip installs are ever performed.
 Missing libraries are reported in a non-blocking dialog with copy-paste pip
 commands. The plugin always loads regardless of what is missing.
"""

from qgis.PyQt.QtWidgets import (
    QApplication,
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QDialogButtonBox,
)
from qgis.PyQt.QtGui import QFont

from ..ui.theme import SPACE_SM, apply_theme
from ..ui.icons import get_icon

# Import name mapped to the pip package name used in the install command.
# Some libraries import under a different name than the package on PyPI.
required_libraries = {
    "sentinelsat": "sentinelsat",
    "osmnx": "osmnx",
    "rasterio": "rasterio",
    "geopandas": "geopandas",
    "pyroSAR": "pyroSAR",
    "sklearn": "scikit-learn",
    "apscheduler": "APScheduler",
}


def find_missing_dependencies():
    """Attempt to import every required library and collect the missing ones.

    :returns: List of pip package names for libraries that failed to import.
    :rtype: list
    """
    missing_package_names = []
    for import_name in required_libraries:
        try:
            __import__(import_name)
        except ImportError:
            missing_package_names.append(required_libraries[import_name])
    return missing_package_names


def build_pip_command(missing_package_names):
    """Build a single copy-paste pip install command for the missing packages.

    :param missing_package_names: Pip package names that need installing.
    :type missing_package_names: list

    :returns: A pip install command string, or an empty string if none missing.
    :rtype: str
    """
    if not missing_package_names:
        return ""
    joined_package_names = " ".join(missing_package_names)
    return "python -m pip install " + joined_package_names


class DependencyDialog(QDialog):
    """Non-blocking dialog listing missing libraries and pip install commands.

    The dialog is informational only. It never installs anything. The plugin
    continues to load whether or not the user acts on it.
    """

    def __init__(self, missing_package_names, parent=None):
        """Construct the dialog from a list of missing pip package names.

        :param missing_package_names: Pip package names that are missing.
        :type missing_package_names: list
        """
        super(DependencyDialog, self).__init__(parent)
        self.setWindowTitle("GeoGenie — Missing Dependencies")
        self.setMinimumWidth(560)
        tokens = apply_theme(self)

        dialog_layout = QVBoxLayout(self)
        dialog_layout.setSpacing(SPACE_SM)

        heading_label = QLabel(
            "Some optional Python libraries are not installed. GeoGenie will "
            "still load, but features that depend on these libraries are "
            "disabled until they are installed.")
        heading_label.setWordWrap(True)
        dialog_layout.addWidget(heading_label)

        missing_list_label = QLabel("Missing: " + ", ".join(missing_package_names))
        missing_list_label.setWordWrap(True)
        dialog_layout.addWidget(missing_list_label)

        instructions_label = QLabel(
            "Copy and run the command below in the OSGeo4W Shell (or the Python "
            "environment QGIS uses), then restart QGIS:")
        instructions_label.setProperty("labelStyle", "caption")
        instructions_label.setWordWrap(True)
        dialog_layout.addWidget(instructions_label)

        self.pip_command_text = build_pip_command(missing_package_names)
        command_text_edit = QPlainTextEdit(self.pip_command_text)
        command_text_edit.setObjectName("logView")
        command_text_edit.setReadOnly(True)
        monospace_font = QFont("Consolas")
        monospace_font.setStyleHint(QFont.StyleHint.Monospace)
        command_text_edit.setFont(monospace_font)
        command_text_edit.setFixedHeight(70)
        dialog_layout.addWidget(command_text_edit)

        copy_row_layout = QHBoxLayout()
        copy_row_layout.addStretch(1)
        copy_button = QPushButton("Copy Command")
        copy_button.setIcon(get_icon("copy", tokens["text_primary"]))
        copy_button.setToolTip("Copy the pip install command to the clipboard")
        copy_button.clicked.connect(self.copy_pip_command)
        copy_row_layout.addWidget(copy_button)
        dialog_layout.addLayout(copy_row_layout)

        button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        button_box.accepted.connect(self.accept)
        dialog_layout.addWidget(button_box)

    def copy_pip_command(self):
        """Copy the pip install command to the system clipboard."""
        QApplication.clipboard().setText(self.pip_command_text)
