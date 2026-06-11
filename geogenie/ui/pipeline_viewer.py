# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie PipelineViewer
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 Read-only code preview dialog. Shows generated pipeline source in a
 monospace, dark themed text view with a single Close button. The user can
 inspect exactly what GeoGenie generated before running it; editing happens
 in their own editor, never here.
"""

from qgis.PyQt.QtGui import QFont, QFontDatabase
from qgis.PyQt.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
)

from .theme import apply_theme


class PipelineViewerDialog(QDialog):
    """Display pipeline source code read-only in a monospace dark view."""

    def __init__(self, pipeline_name, pipeline_source_text, parent=None):
        """Build the dialog around the given pipeline source.

        :param pipeline_name: The pipeline name shown in the window title.
        :type pipeline_name: str
        :param pipeline_source_text: The full pipeline script source.
        :type pipeline_source_text: str
        """
        super(PipelineViewerDialog, self).__init__(parent)
        self.setWindowTitle("Pipeline code: " + str(pipeline_name))
        self.resize(760, 540)
        apply_theme(self)

        dialog_layout = QVBoxLayout(self)

        self.source_view = QPlainTextEdit()
        self.source_view.setReadOnly(True)
        self.source_view.setPlainText(pipeline_source_text)
        self.source_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)

        monospace_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        monospace_font.setPointSize(10)
        monospace_font.setStyleHint(QFont.StyleHint.Monospace)
        self.source_view.setFont(monospace_font)
        self.source_view.setStyleSheet(
            "QPlainTextEdit { background-color: #1e1e1e; color: #d4d4d4; }")

        dialog_layout.addWidget(self.source_view, 1)

        button_row_layout = QHBoxLayout()
        button_row_layout.addStretch(1)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.accept)
        button_row_layout.addWidget(close_button)
        dialog_layout.addLayout(button_row_layout)
