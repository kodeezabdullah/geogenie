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
 SettingsManager. Phase 1 performs no network calls; the Test All Connections
 button only validates that fields are non-empty.
"""

from qgis.PyQt.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QFormLayout,
    QHBoxLayout,
    QGroupBox,
    QComboBox,
    QLineEdit,
    QPushButton,
    QDialogButtonBox,
    QMessageBox,
    QFileDialog,
)

from ..core.settings_manager import SettingsManager


class SettingsDialog(QDialog):
    """Dialog for editing every GeoGenie setting.

    On construction the dialog loads current values through SettingsManager. On
    Save it writes them all back. The Test All Connections button is a Phase 1
    stub that only checks fields are filled in and shows a summary.
    """

    def __init__(self, parent=None):
        """Build the dialog and populate it from stored settings."""
        super(SettingsDialog, self).__init__(parent)
        self.settings_manager = SettingsManager()

        self.setWindowTitle("GeoGenie Settings")
        self.setMinimumWidth(520)

        dialog_layout = QVBoxLayout(self)

        dialog_layout.addWidget(self.build_ai_group())
        dialog_layout.addWidget(self.build_copernicus_group())
        dialog_layout.addWidget(self.build_usgs_group())
        dialog_layout.addWidget(self.build_paths_group())

        self.test_connections_button = QPushButton("Test All Connections")
        self.test_connections_button.clicked.connect(self.test_all_connections)
        dialog_layout.addWidget(self.test_connections_button)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        button_box.accepted.connect(self.save_settings)
        button_box.rejected.connect(self.reject)
        dialog_layout.addWidget(button_box)

        self.load_settings()

    def build_ai_group(self):
        """Build the AI mode, API key and primary model group box."""
        ai_group_box = QGroupBox("AI")
        ai_form_layout = QFormLayout(ai_group_box)

        self.ai_mode_combo = QComboBox()
        self.ai_mode_combo.addItem("Free", SettingsManager.ai_mode_free)
        self.ai_mode_combo.addItem("My OpenRouter Key", SettingsManager.ai_mode_own_key)
        ai_form_layout.addRow("AI mode", self.ai_mode_combo)

        self.openrouter_api_key_edit = QLineEdit()
        self.openrouter_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.openrouter_api_key_edit.setPlaceholderText("sk-or-...")
        ai_form_layout.addRow("OpenRouter API key", self.openrouter_api_key_edit)

        self.primary_model_combo = QComboBox()
        for model_identifier in SettingsManager.free_model_fallback_chain:
            self.primary_model_combo.addItem(model_identifier, model_identifier)
        ai_form_layout.addRow("Primary model", self.primary_model_combo)

        return ai_group_box

    def build_copernicus_group(self):
        """Build the Copernicus Data Space credentials group box."""
        copernicus_group_box = QGroupBox("Copernicus Data Space")
        copernicus_form_layout = QFormLayout(copernicus_group_box)

        self.copernicus_username_edit = QLineEdit()
        copernicus_form_layout.addRow("Username", self.copernicus_username_edit)

        self.copernicus_password_edit = QLineEdit()
        self.copernicus_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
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
        pipeline_browse_button.clicked.connect(self.browse_pipeline_save_path)
        pipeline_path_row_layout.addWidget(pipeline_browse_button)
        paths_form_layout.addRow("Pipeline save path", pipeline_path_row_layout)

        output_path_row_layout = QHBoxLayout()
        self.output_save_path_edit = QLineEdit()
        output_path_row_layout.addWidget(self.output_save_path_edit)
        output_browse_button = QPushButton("Browse…")
        output_browse_button.clicked.connect(self.browse_output_save_path)
        output_path_row_layout.addWidget(output_browse_button)
        paths_form_layout.addRow("Output save path", output_path_row_layout)

        return paths_group_box

    def load_settings(self):
        """Populate every widget from the stored settings."""
        ai_mode_index = self.ai_mode_combo.findData(self.settings_manager.get_ai_mode())
        if ai_mode_index >= 0:
            self.ai_mode_combo.setCurrentIndex(ai_mode_index)

        self.openrouter_api_key_edit.setText(self.settings_manager.get_openrouter_api_key())

        primary_model_index = self.primary_model_combo.findData(
            self.settings_manager.get_primary_model())
        if primary_model_index >= 0:
            self.primary_model_combo.setCurrentIndex(primary_model_index)

        self.copernicus_username_edit.setText(self.settings_manager.get_copernicus_username())
        self.copernicus_password_edit.setText(self.settings_manager.get_copernicus_password())
        self.usgs_username_edit.setText(self.settings_manager.get_usgs_username())
        self.usgs_password_edit.setText(self.settings_manager.get_usgs_password())
        self.pipeline_save_path_edit.setText(self.settings_manager.get_pipeline_save_path())
        self.output_save_path_edit.setText(self.settings_manager.get_output_save_path())

    def save_settings(self):
        """Write every widget value back through SettingsManager and close."""
        self.settings_manager.set_ai_mode(self.ai_mode_combo.currentData())
        self.settings_manager.set_openrouter_api_key(self.openrouter_api_key_edit.text())
        self.settings_manager.set_primary_model(self.primary_model_combo.currentData())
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
        """Phase 1 stub: validate fields are filled and show a summary.

        No network calls are made in Phase 1. This only reports which credential
        and configuration fields are present so the user can spot gaps early.
        """
        summary_lines = []

        if self.ai_mode_combo.currentData() == SettingsManager.ai_mode_own_key:
            if self.openrouter_api_key_edit.text().strip():
                summary_lines.append("OpenRouter API key: present")
            else:
                summary_lines.append("OpenRouter API key: MISSING (required for My OpenRouter Key mode)")
        else:
            summary_lines.append("AI mode: Free (no API key required)")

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
            "Phase 1 field validation (no network calls were made):\n\n" + "\n".join(summary_lines))
