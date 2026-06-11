# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie DependencyCard
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 The one reusable card that guides a user through installing GeoGenie's
 optional Python libraries. It is embedded as a chat bubble in three places:
 the first-run onboarding library step, the chat error-recovery Install guide
 button, and the settings Check dependencies button. It performs no network
 calls. find_missing_dependencies() (a purely local import check) is run on
 construction and again whenever Recheck is clicked; the card rebuilds its own
 body in place, showing the remaining missing libraries or flipping to a
 success state once everything is installed. Copy places the exact pip command
 on the clipboard. Skip is always available so the card never blocks
 onboarding; the on_skip callback is optional because error-recovery and
 settings uses have nothing to skip past.
"""

from qgis.PyQt.QtWidgets import (
    QApplication,
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QPlainTextEdit,
)
from qgis.PyQt.QtGui import QFont

from .theme import SPACE_LG, SPACE_SM, SPACE_XS, get_active_tokens
from .icons import ICON_SIZE_INLINE, get_icon, get_pixmap
from ..core.dependency_checker import find_missing_dependencies, build_pip_command


class DependencyCard(QFrame):
    """A self-rechecking card listing missing libraries and the install command.

    The card runs the local dependency check on construction. When libraries
    are missing it shows a friendly line, one feature line per missing
    library, the exact pip command in a monospace box with a Copy button, a
    note on where to run it, and Recheck plus an optional Skip button. When
    nothing is missing it shows a success state instead. Recheck re-runs the
    check and rebuilds the body in place. The card sets no stylesheet of its
    own; all colors come from the dock-level GeoGenie stylesheet via the
    geogenieCard dynamic property and child object names.
    """

    install_note_text = (
        "Run this in the OSGeo4W Shell (Windows) or the Python environment "
        "QGIS uses, then restart QGIS.")
    skipped_note_text = (
        "No problem. The features above stay disabled until those libraries "
        "are installed. You can install them any time, then use Recheck.")

    def __init__(self, on_skip=None, on_all_installed=None, parent=None):
        """Build the card and run the first dependency check.

        :param on_skip: Optional callable invoked when Skip is clicked. When
            None no Skip button is shown (error-recovery and settings uses).
        :type on_skip: callable
        :param on_all_installed: Optional callable invoked once a recheck
            finds nothing missing, so a caller can advance onboarding.
        :type on_all_installed: callable
        """
        super(DependencyCard, self).__init__(parent)
        self.on_skip = on_skip
        self.on_all_installed = on_all_installed
        self.tokens = get_active_tokens()
        self.pip_command_text = ""

        self.setProperty("geogenieCard", True)
        self.setProperty("cardAccent", "accent")
        self.card_layout = QVBoxLayout(self)
        self.card_layout.setContentsMargins(SPACE_LG, SPACE_LG, SPACE_LG, SPACE_LG)
        self.card_layout.setSpacing(SPACE_SM)

        self.rebuild_body()

    def clear_body(self):
        """Remove every widget and nested layout from the card body."""
        while self.card_layout.count():
            layout_item = self.card_layout.takeAt(0)
            child_widget = layout_item.widget()
            if child_widget is not None:
                child_widget.deleteLater()
                continue
            child_layout = layout_item.layout()
            if child_layout is not None:
                self.clear_layout(child_layout)

    def clear_layout(self, target_layout):
        """Recursively delete every widget in a nested layout.

        :param target_layout: The layout to empty.
        :type target_layout: QLayout
        """
        while target_layout.count():
            layout_item = target_layout.takeAt(0)
            child_widget = layout_item.widget()
            if child_widget is not None:
                child_widget.deleteLater()
                continue
            child_layout = layout_item.layout()
            if child_layout is not None:
                self.clear_layout(child_layout)

    def rebuild_body(self):
        """Run the local check and rebuild the body for the current result."""
        self.clear_body()
        missing_libraries = find_missing_dependencies()
        if missing_libraries:
            self.build_missing_body(missing_libraries)
        else:
            self.build_success_body()

    def build_success_body(self):
        """Show the all-installed success state with a check icon."""
        success_row_layout = QHBoxLayout()
        success_row_layout.setSpacing(SPACE_SM)
        check_icon_label = QLabel()
        check_icon_label.setPixmap(
            get_pixmap("check", self.tokens["success"], ICON_SIZE_INLINE))
        success_row_layout.addWidget(check_icon_label, 0)
        success_label = QLabel("All Python libraries are installed.")
        success_label.setWordWrap(True)
        success_row_layout.addWidget(success_label, 1)
        self.card_layout.addLayout(success_row_layout)

    def build_missing_body(self, missing_libraries):
        """Build the missing-libraries body for the given libraries.

        :param missing_libraries: The dicts from find_missing_dependencies.
        :type missing_libraries: list
        """
        intro_label = QLabel(
            "Some features need extra Python libraries that aren't installed "
            "yet. Here's how to add them.")
        intro_label.setWordWrap(True)
        self.card_layout.addWidget(intro_label)

        for library_entry in missing_libraries:
            feature_label = QLabel(
                "• " + library_entry["package"] + " — "
                + library_entry["feature"])
            feature_label.setWordWrap(True)
            feature_label.setProperty("labelStyle", "caption")
            self.card_layout.addWidget(feature_label)

        self.pip_command_text = build_pip_command(missing_libraries)
        command_text_edit = QPlainTextEdit(self.pip_command_text)
        command_text_edit.setObjectName("logView")
        command_text_edit.setReadOnly(True)
        monospace_font = QFont("Consolas")
        monospace_font.setStyleHint(QFont.StyleHint.Monospace)
        command_text_edit.setFont(monospace_font)
        command_text_edit.setFixedHeight(64)
        self.card_layout.addWidget(command_text_edit)

        note_label = QLabel(self.install_note_text)
        note_label.setWordWrap(True)
        note_label.setProperty("labelStyle", "caption")
        self.card_layout.addWidget(note_label)

        button_row_layout = QHBoxLayout()
        copy_button = QPushButton("Copy")
        copy_button.setIcon(get_icon("copy", self.tokens["text_primary"]))
        copy_button.setToolTip("Copy the pip install command to the clipboard")
        copy_button.clicked.connect(self.copy_pip_command)
        button_row_layout.addWidget(copy_button)
        button_row_layout.addStretch(1)

        recheck_button = QPushButton("I've installed them — Recheck")
        recheck_button.setProperty("buttonStyle", "primary")
        recheck_button.setIcon(get_icon("refresh", self.tokens["text_on_accent"]))
        recheck_button.clicked.connect(self.on_recheck)
        button_row_layout.addWidget(recheck_button)

        if self.on_skip is not None:
            skip_button = QPushButton("Skip for now")
            skip_button.clicked.connect(self.on_skip_clicked)
            button_row_layout.addWidget(skip_button)

        self.card_layout.addLayout(button_row_layout)

    def on_recheck(self):
        """Re-run the local check and rebuild the body in place.

        When the recheck finds nothing missing the body flips to the success
        state and the on_all_installed callback, if any, fires so a caller
        can advance the onboarding sequence.
        """
        self.rebuild_body()
        if not find_missing_dependencies() and self.on_all_installed is not None:
            self.on_all_installed()

    def on_skip_clicked(self):
        """Replace the body with the skipped note and invoke the skip callback."""
        self.clear_body()
        skipped_label = QLabel(self.skipped_note_text)
        skipped_label.setWordWrap(True)
        self.card_layout.addWidget(skipped_label)
        if self.on_skip is not None:
            self.on_skip()

    def copy_pip_command(self):
        """Copy the pip install command to the system clipboard."""
        QApplication.clipboard().setText(self.pip_command_text)
