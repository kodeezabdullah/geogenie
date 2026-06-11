# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie SettingsDialog
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 Full settings dialog. All values are read from and written through
 SettingsManager. The dialog performs no network calls; the Test All
 Connections button only validates that fields are non-empty. The OpenRouter
 API key is the single AI setting and is required for every AI feature.
"""

from qgis.PyQt.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QFormLayout,
    QHBoxLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QDialogButtonBox,
    QMessageBox,
    QFileDialog,
)

from .theme import SPACE_SM, apply_theme
from .icons import get_icon
from ..core.settings_manager import SettingsManager


class SettingsDialog(QDialog):
    """Dialog for editing every GeoGenie setting.

    On construction the dialog loads current values through SettingsManager. On
    Save it writes them all back. The Test All Connections button only checks
    fields are filled in and shows a summary; no network calls are made. The
    Replay Setup button flags the dock to restart the chat onboarding after
    the dialog closes.
    """

    def __init__(self, parent=None, focus_api_key=False):
        """Build the dialog and populate it from stored settings.

        :param focus_api_key: When true the OpenRouter API key field receives
            focus once the dialog opens, used by the chat Add Key buttons.
        :type focus_api_key: bool
        """
        super(SettingsDialog, self).__init__(parent)
        self.settings_manager = SettingsManager()
        self.replay_setup_requested = False
        self.check_dependencies_requested = False

        self.setWindowTitle("GeoGenie Settings")
        self.setMinimumWidth(520)

        # Applied defensively: when the dialog is parented to the dock it
        # already inherits the stylesheet, but this keeps it styled even if
        # opened standalone.
        self.tokens = apply_theme(self)

        dialog_layout = QVBoxLayout(self)
        dialog_layout.setSpacing(SPACE_SM)

        dialog_layout.addWidget(self.build_ai_group())
        dialog_layout.addWidget(self.build_copernicus_group())
        dialog_layout.addWidget(self.build_usgs_group())
        dialog_layout.addWidget(self.build_paths_group())

        bottom_button_layout = QHBoxLayout()
        self.test_connections_button = QPushButton("Test All Connections")
        self.test_connections_button.clicked.connect(self.test_all_connections)
        bottom_button_layout.addWidget(self.test_connections_button)
        self.replay_setup_button = QPushButton("Replay Setup")
        self.replay_setup_button.setToolTip(
            "Run the first-time setup walkthrough again in the Chat tab")
        self.replay_setup_button.clicked.connect(self.request_replay_setup)
        bottom_button_layout.addWidget(self.replay_setup_button)
        self.check_dependencies_button = QPushButton("Check dependencies")
        self.check_dependencies_button.setToolTip(
            "Show the Python library check in the Chat tab")
        self.check_dependencies_button.clicked.connect(
            self.request_check_dependencies)
        bottom_button_layout.addWidget(self.check_dependencies_button)
        bottom_button_layout.addStretch(1)
        dialog_layout.addLayout(bottom_button_layout)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        save_button = button_box.button(QDialogButtonBox.StandardButton.Save)
        save_button.setProperty("buttonStyle", "primary")
        save_button.setIcon(get_icon("check", self.tokens["text_on_accent"]))
        button_box.accepted.connect(self.save_settings)
        button_box.rejected.connect(self.reject)
        dialog_layout.addWidget(button_box)

        self.load_settings()

        if focus_api_key:
            self.openrouter_api_key_edit.setFocus()

    def add_password_visibility_toggle(self, password_edit):
        """Add a show/hide eye toggle inside a password field.

        :param password_edit: The QLineEdit in password echo mode.
        :type password_edit: QLineEdit
        """
        toggle_action = password_edit.addAction(
            get_icon("view", self.tokens["text_secondary"]),
            QLineEdit.ActionPosition.TrailingPosition)
        toggle_action.setToolTip("Show or hide this value")

        def toggle_visibility():
            if password_edit.echoMode() == QLineEdit.EchoMode.Password:
                password_edit.setEchoMode(QLineEdit.EchoMode.Normal)
                toggle_action.setIcon(
                    get_icon("view-off", self.tokens["text_secondary"]))
            else:
                password_edit.setEchoMode(QLineEdit.EchoMode.Password)
                toggle_action.setIcon(
                    get_icon("view", self.tokens["text_secondary"]))

        toggle_action.triggered.connect(toggle_visibility)

    def build_ai_group(self):
        """Build the AI group box holding the OpenRouter API key field."""
        ai_group_box = QGroupBox("AI")
        ai_form_layout = QFormLayout(ai_group_box)

        self.openrouter_api_key_edit = QLineEdit()
        self.openrouter_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.openrouter_api_key_edit.setPlaceholderText("sk-or-...")
        self.add_password_visibility_toggle(self.openrouter_api_key_edit)
        ai_form_layout.addRow("OpenRouter API key", self.openrouter_api_key_edit)

        api_key_note_label = QLabel("Get a free key at openrouter.ai")
        api_key_note_label.setProperty("labelStyle", "caption")
        ai_form_layout.addRow("", api_key_note_label)

        return ai_group_box

    def request_replay_setup(self):
        """Flag the chat onboarding for replay and close the dialog saving edits."""
        self.replay_setup_requested = True
        self.save_settings()

    def request_check_dependencies(self):
        """Flag the dependency card for the Chat tab and close, saving edits.

        The dock posts the reusable dependency card into the Chat tab and
        switches to it; the check itself is local with no network calls.
        """
        self.check_dependencies_requested = True
        self.save_settings()

    def build_copernicus_group(self):
        """Build the Copernicus Data Space credentials group box."""
        copernicus_group_box = QGroupBox("Copernicus Data Space")
        copernicus_form_layout = QFormLayout(copernicus_group_box)

        self.copernicus_username_edit = QLineEdit()
        copernicus_form_layout.addRow("Username", self.copernicus_username_edit)

        self.copernicus_password_edit = QLineEdit()
        self.copernicus_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.add_password_visibility_toggle(self.copernicus_password_edit)
        copernicus_form_layout.addRow("Password", self.copernicus_password_edit)

        return copernicus_group_box

    def build_usgs_group(self):
        """Build the USGS Earth Explorer credentials group box."""
        usgs_group_box = QGroupBox("USGS Earth Explorer")
        usgs_form_layout = QFormLayout(usgs_group_box)

        self.usgs_username_edit = QLineEdit()
        usgs_form_layout.addRow("Username", self.usgs_username_edit)

        self.usgs_password_edit = QLineEdit()
        self.usgs_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.add_password_visibility_toggle(self.usgs_password_edit)
        usgs_form_layout.addRow("Password", self.usgs_password_edit)

        return usgs_group_box

    def build_paths_group(self):
        """Build the pipeline and output save path group box with browse buttons."""
        paths_group_box = QGroupBox("Save Locations")
        paths_form_layout = QFormLayout(paths_group_box)

        pipeline_path_row_layout = QHBoxLayout()
        self.pipeline_save_path_edit = QLineEdit()
        pipeline_path_row_layout.addWidget(self.pipeline_save_path_edit)
        pipeline_browse_button = QPushButton("Browse…")
        pipeline_browse_button.setIcon(
            get_icon("folder-open", self.tokens["text_primary"]))
        pipeline_browse_button.clicked.connect(self.browse_pipeline_save_path)
        pipeline_path_row_layout.addWidget(pipeline_browse_button)
        paths_form_layout.addRow("Pipeline save path", pipeline_path_row_layout)

        output_path_row_layout = QHBoxLayout()
        self.output_save_path_edit = QLineEdit()
        output_path_row_layout.addWidget(self.output_save_path_edit)
        output_browse_button = QPushButton("Browse…")
        output_browse_button.setIcon(
            get_icon("folder-open", self.tokens["text_primary"]))
        output_browse_button.clicked.connect(self.browse_output_save_path)
        output_path_row_layout.addWidget(output_browse_button)
        paths_form_layout.addRow("Output save path", output_path_row_layout)

        return paths_group_box

    def load_settings(self):
        """Populate every widget from the stored settings."""
        self.openrouter_api_key_edit.setText(self.settings_manager.get_openrouter_api_key())
        self.copernicus_username_edit.setText(self.settings_manager.get_copernicus_username())
        self.copernicus_password_edit.setText(self.settings_manager.get_copernicus_password())
        self.usgs_username_edit.setText(self.settings_manager.get_usgs_username())
        self.usgs_password_edit.setText(self.settings_manager.get_usgs_password())
        self.pipeline_save_path_edit.setText(self.settings_manager.get_pipeline_save_path())
        self.output_save_path_edit.setText(self.settings_manager.get_output_save_path())

    def save_settings(self):
        """Write every widget value back through SettingsManager and close."""
        self.settings_manager.set_openrouter_api_key(self.openrouter_api_key_edit.text())
        self.settings_manager.set_copernicus_username(self.copernicus_username_edit.text())
        self.settings_manager.set_copernicus_password(self.copernicus_password_edit.text())
        self.settings_manager.set_usgs_username(self.usgs_username_edit.text())
        self.settings_manager.set_usgs_password(self.usgs_password_edit.text())
        self.settings_manager.set_pipeline_save_path(self.pipeline_save_path_edit.text())
        self.settings_manager.set_output_save_path(self.output_save_path_edit.text())
        self.accept()

    def browse_pipeline_save_path(self):
        """Open a folder picker and set the pipeline save path field."""
        selected_directory = QFileDialog.getExistingDirectory(
            self,
            "Select Pipeline Save Folder",
            self.pipeline_save_path_edit.text())
        if selected_directory:
            self.pipeline_save_path_edit.setText(selected_directory)

    def browse_output_save_path(self):
        """Open a folder picker and set the output save path field."""
        selected_directory = QFileDialog.getExistingDirectory(
            self,
            "Select Output Save Folder",
            self.output_save_path_edit.text())
        if selected_directory:
            self.output_save_path_edit.setText(selected_directory)

    def test_all_connections(self):
        """Validate fields are filled and show a summary.

        No network calls are made. This only reports which credential and
        configuration fields are present so the user can spot gaps early.
        """
        summary_lines = []

        if self.openrouter_api_key_edit.text().strip():
            summary_lines.append("OpenRouter API key: present")
        else:
            summary_lines.append(
                "OpenRouter API key: MISSING (required, free at openrouter.ai)")

        if self.copernicus_username_edit.text().strip() and self.copernicus_password_edit.text().strip():
            summary_lines.append("Copernicus credentials: present")
        else:
            summary_lines.append("Copernicus credentials: incomplete")

        if self.usgs_username_edit.text().strip() and self.usgs_password_edit.text().strip():
            summary_lines.append("USGS credentials: present")
        else:
            summary_lines.append("USGS credentials: incomplete")

        if self.pipeline_save_path_edit.text().strip():
            summary_lines.append("Pipeline save path: set")
        else:
            summary_lines.append("Pipeline save path: MISSING")

        if self.output_save_path_edit.text().strip():
            summary_lines.append("Output save path: set")
        else:
            summary_lines.append("Output save path: MISSING")

        QMessageBox.information(
            self,
            "GeoGenie — Field Check",
            "Field validation (no network calls were made):\n\n" + "\n".join(summary_lines))
