# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie LayoutChooser
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 Layout template selection UI for Phase 6. LayoutChooser is the dialog shown
 when a pipeline needs a layout template that does not exist yet, offering AI
 Auto Layout, Manual Setup, or Cancel. LayoutPreviewDialog shows the AI
 generated template thumbnail with Looks Good and Regenerate buttons.
 ManualLayoutSetup opens an empty (or existing) layout in the QGIS Layout
 Designer with an instruction label telling the user where to save the
 template, and watches the templates folder so the saved .qpt is detected.
 Injecting a custom button into the Layout Designer toolbar is fragile across
 QGIS versions, so the instruction label plus QFileSystemWatcher approach is
 used instead. No network calls happen anywhere here.
"""

import os

from qgis.PyQt.QtCore import QFileSystemWatcher, QObject, Qt, pyqtSignal
from qgis.PyQt.QtGui import QFont, QPixmap
from qgis.PyQt.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)
from qgis.PyQt.QtXml import QDomDocument

from .theme import apply_theme
from .icons import get_icon
from qgis.core import (
    QgsLayoutItemLabel,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsPrintLayout,
    QgsProject,
    QgsReadWriteContext,
    QgsUnitTypes,
)


class LayoutChooser(QDialog):
    """Ask the user how to create a missing layout template.

    The dialog records the choice in selected_choice: choice_ai for the AI
    Auto Layout flow, choice_manual for the Manual Setup flow, and
    choice_cancel when the user cancels or closes the dialog.
    """

    choice_ai = "ai"
    choice_manual = "manual"
    choice_cancel = "cancel"

    def __init__(self, pipeline_name, parent=None):
        """Build the chooser dialog for one pipeline.

        :param pipeline_name: The pipeline whose template is missing.
        :type pipeline_name: str
        """
        super(LayoutChooser, self).__init__(parent)
        self.setWindowTitle("Map layout needed")
        self.selected_choice = self.choice_cancel
        tokens = apply_theme(self)

        dialog_layout = QVBoxLayout(self)

        heading_label = QLabel(
            "Pipeline \"" + str(pipeline_name) + "\" exports a map but has "
            "no layout template yet. How do you want to create one?")
        heading_label.setWordWrap(True)
        dialog_layout.addWidget(heading_label)

        self.ai_button = QPushButton("AI Auto Layout")
        self.ai_button.setProperty("buttonStyle", "primary")
        self.ai_button.setIcon(get_icon("layout", tokens["text_on_accent"]))
        self.ai_button.setMinimumHeight(56)
        self.ai_button.setToolTip(
            "GeoGenie builds a complete map layout (title, legend, scale "
            "bar, north arrow) and shows you a preview to approve.")
        self.ai_button.clicked.connect(self.choose_ai)
        dialog_layout.addWidget(self.ai_button)

        self.manual_button = QPushButton("Manual Setup")
        self.manual_button.setIcon(get_icon("edit", tokens["text_primary"]))
        self.manual_button.setMinimumHeight(56)
        self.manual_button.setToolTip(
            "Opens the QGIS Layout Designer so you arrange the layout "
            "yourself and save it as a template.")
        self.manual_button.clicked.connect(self.choose_manual)
        dialog_layout.addWidget(self.manual_button)

        cancel_row_layout = QHBoxLayout()
        cancel_row_layout.addStretch(1)
        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.reject)
        cancel_row_layout.addWidget(cancel_button)
        dialog_layout.addLayout(cancel_row_layout)

    def choose_ai(self):
        """Record the AI Auto Layout choice and close the dialog."""
        self.selected_choice = self.choice_ai
        self.accept()

    def choose_manual(self):
        """Record the Manual Setup choice and close the dialog."""
        self.selected_choice = self.choice_manual
        self.accept()


class LayoutPreviewDialog(QDialog):
    """Show an AI generated layout thumbnail with approve and retry buttons.

    Looks Good closes the dialog and keeps the template. Regenerate sets
    regenerate_requested so the caller rebuilds the template with a different
    arrangement and shows a fresh preview. Closing the dialog any other way
    counts as approval since the template already exists on disk.
    """

    preview_maximum_width = 640

    def __init__(self, pipeline_name, thumbnail_png_path, parent=None):
        """Build the preview dialog around a rendered thumbnail.

        :param pipeline_name: The pipeline the template belongs to.
        :type pipeline_name: str
        :param thumbnail_png_path: The preview PNG rendered from the template.
        :type thumbnail_png_path: str
        """
        super(LayoutPreviewDialog, self).__init__(parent)
        self.setWindowTitle("Layout preview: " + str(pipeline_name))
        self.regenerate_requested = False
        tokens = apply_theme(self)

        dialog_layout = QVBoxLayout(self)

        preview_label = QLabel()
        preview_pixmap = QPixmap(thumbnail_png_path)
        if preview_pixmap.isNull():
            preview_label.setText(
                "The preview image could not be loaded, but the template "
                "was saved. Choose Looks Good to keep it or Regenerate to "
                "try a different arrangement.")
            preview_label.setWordWrap(True)
        else:
            if preview_pixmap.width() > self.preview_maximum_width:
                preview_pixmap = preview_pixmap.scaledToWidth(
                    self.preview_maximum_width,
                    Qt.TransformationMode.SmoothTransformation)
            preview_label.setPixmap(preview_pixmap)
        dialog_layout.addWidget(preview_label)

        button_row_layout = QHBoxLayout()
        button_row_layout.addStretch(1)
        regenerate_button = QPushButton("Regenerate")
        regenerate_button.setIcon(get_icon("refresh", tokens["text_primary"]))
        regenerate_button.setToolTip(
            "Rebuild the template with a different arrangement")
        regenerate_button.clicked.connect(self.request_regenerate)
        button_row_layout.addWidget(regenerate_button)
        looks_good_button = QPushButton("Looks Good")
        looks_good_button.setProperty("buttonStyle", "primary")
        looks_good_button.setIcon(get_icon("check", tokens["text_on_accent"]))
        looks_good_button.setDefault(True)
        looks_good_button.clicked.connect(self.accept)
        button_row_layout.addWidget(looks_good_button)
        dialog_layout.addLayout(button_row_layout)

    def request_regenerate(self):
        """Flag that the caller should regenerate, then close the dialog."""
        self.regenerate_requested = True
        self.accept()


class ManualLayoutSetup(QObject):
    """Drive the manual layout creation flow for one pipeline.

    start() creates a print layout named "GeoGenie - <pipeline_name>" (loading
    the existing template into it when one is already on disk), adds an
    instruction label telling the user exactly where to save the template,
    registers the layout with the project's layout manager, and opens it in
    the QGIS Layout Designer. A QFileSystemWatcher then watches the templates
    folder (and the template file itself when editing an existing one) and
    emits template_saved once the expected .qpt appears or changes.
    """

    template_saved = pyqtSignal(str)

    def __init__(self, pipeline_name, templates_directory, parent=None):
        """Prepare the manual setup helper.

        :param pipeline_name: The pipeline the template belongs to.
        :type pipeline_name: str
        :param templates_directory: The templates folder under the pipeline
            save path.
        :type templates_directory: str
        """
        super(ManualLayoutSetup, self).__init__(parent)
        self.pipeline_name = str(pipeline_name)
        self.templates_directory = templates_directory
        self.expected_template_path = os.path.join(
            templates_directory, self.pipeline_name + ".qpt")
        self.file_watcher = None
        self.already_emitted = False

    def start(self):
        """Open the layout in the Layout Designer and start watching.

        The import of iface happens here rather than at module load so the
        module stays importable outside QGIS (for compile checks).

        :returns: The full path the user is asked to save the template to.
        :rtype: str
        """
        from qgis.utils import iface

        project = QgsProject.instance()
        layout_manager = project.layoutManager()
        layout_name = "GeoGenie - " + self.pipeline_name

        existing_layout = layout_manager.layoutByName(layout_name)
        if existing_layout is not None:
            layout_manager.removeLayout(existing_layout)

        print_layout = QgsPrintLayout(project)
        print_layout.initializeDefaults()

        if os.path.exists(self.expected_template_path):
            template_document = QDomDocument()
            with open(self.expected_template_path, "r", encoding="utf-8") as template_file:
                template_document.setContent(template_file.read())
            print_layout.loadFromTemplate(template_document, QgsReadWriteContext())

        print_layout.setName(layout_name)

        instruction_label = QgsLayoutItemLabel(print_layout)
        instruction_label.setText(
            "Arrange your layout, then use Layout > Save as Template and "
            "save to: " + self.expected_template_path)
        instruction_font = QFont()
        instruction_font.setPointSize(9)
        instruction_font.setBold(True)
        instruction_label.setFont(instruction_font)
        instruction_label.attemptMove(
            QgsLayoutPoint(2, 2, QgsUnitTypes.LayoutMillimeters))
        instruction_label.attemptResize(
            QgsLayoutSize(260, 12, QgsUnitTypes.LayoutMillimeters))
        print_layout.addLayoutItem(instruction_label)

        layout_manager.addLayout(print_layout)
        iface.openLayoutDesigner(print_layout)

        self.start_watching()
        return self.expected_template_path

    def start_watching(self):
        """Watch the templates folder for the expected .qpt to appear.

        The folder is created when missing so the watcher always has a valid
        path. When the template already exists (the Edit Layout flow) the
        file itself is watched too, because saving over an existing file does
        not always raise a directory change.
        """
        os.makedirs(self.templates_directory, exist_ok=True)
        self.already_emitted = False
        self.file_watcher = QFileSystemWatcher(self)
        self.file_watcher.addPath(self.templates_directory)
        if os.path.exists(self.expected_template_path):
            self.file_watcher.addPath(self.expected_template_path)
        self.file_watcher.directoryChanged.connect(self.on_watched_path_changed)
        self.file_watcher.fileChanged.connect(self.on_watched_path_changed)

    def on_watched_path_changed(self, changed_path):
        """Emit template_saved once when the expected template lands on disk.

        :param changed_path: The folder or file the watcher reported.
        :type changed_path: str
        """
        if self.already_emitted:
            return
        if os.path.exists(self.expected_template_path):
            self.already_emitted = True
            self.file_watcher.removePaths(self.file_watcher.directories())
            if self.file_watcher.files():
                self.file_watcher.removePaths(self.file_watcher.files())
            self.template_saved.emit(self.expected_template_path)
