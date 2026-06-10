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
 Phase 2 built out the AI tab (prompt, plan generation, approval card) and the
 Log tab (timestamped append-only log with a manual clear). Phase 3 wires the
 Pipeline tab (saved pipeline list with Run/View/Delete, scheduler script
 generator) and connects plan approval to pipeline generation. Fetch and
 Analyze stay as placeholders until later phases.
"""

import os
from datetime import datetime, timedelta
from functools import partial

from qgis.PyQt.QtCore import pyqtSignal, Qt, QTime, QDate
from qgis.PyQt.QtWidgets import (
    QDockWidget,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QLabel,
    QToolButton,
    QTextEdit,
    QPushButton,
    QPlainTextEdit,
    QScrollArea,
    QComboBox,
    QTimeEdit,
    QDateEdit,
    QSpinBox,
    QLineEdit,
    QCheckBox,
    QProgressBar,
    QGroupBox,
    QFormLayout,
    QMessageBox,
    QFrame,
)

from .settings_dialog import SettingsDialog
from .approval_card import ApprovalCard
from .pipeline_viewer import PipelineViewerDialog
from ..core.ai_core import PlanWorker
from ..core.pipeline_manager import PipelineManager, PipelineRunWorker
from ..core.settings_manager import SettingsManager
from ..modules.sat_fetch import (
    SatFetcher,
    SceneSearchWorker,
    SceneDownloadWorker,
    supported_source_names,
)
from ..modules.osm_pull import load_raster


class GeoGenieDockPanel(QDockWidget):
    """Dockable panel containing the five GeoGenie workflow tabs.

    A gear tool button in the top row opens the settings dialog. The panel emits
    closingPlugin so the host plugin can run cleanup when the dock is closed. The
    AI tab drives plan generation through a background PlanWorker so the QGIS UI
    never freezes during network calls. The Log tab is append-only with manual
    clearing.
    """

    closingPlugin = pyqtSignal()

    placeholder_tab_titles = ["Analyze"]

    fetch_default_end_offset_days = 2
    fetch_default_window_days = 7

    weekday_names = [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ]

    def __init__(self, parent=None):
        """Build the dock contents: gear row plus the five-tab widget."""
        super(GeoGenieDockPanel, self).__init__(parent)
        self.setWindowTitle("GeoGenie")
        self.setObjectName("GeoGenieDockPanel")

        self.plan_worker = None
        self.approval_card = None
        self.pipeline_manager = PipelineManager()
        self.pipeline_run_worker = None
        self.last_user_prompt = ""
        self.last_generated_pipeline_name = None

        self.settings_manager = SettingsManager()
        self.sat_fetcher = SatFetcher(self.settings_manager)
        self.scene_search_worker = None
        self.scene_download_worker = None
        self.last_search_results = []
        self.scene_checkboxes = []
        self.scene_progress_bars = []
        self.selected_scene_indexes = []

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
        self.tab_widget.addTab(self.build_ai_tab(), "AI")
        self.tab_widget.addTab(self.build_fetch_tab(), "Fetch")
        for placeholder_title in self.placeholder_tab_titles:
            self.tab_widget.addTab(self.build_placeholder_tab(placeholder_title), placeholder_title)
        self.tab_widget.addTab(self.build_pipeline_tab(), "Pipeline")
        self.tab_widget.addTab(self.build_log_tab(), "Log")
        container_layout.addWidget(self.tab_widget)

        self.setWidget(container_widget)

        self.refresh_pipeline_list()

    def build_ai_tab(self):
        """Build the AI tab: prompt box, Generate Plan button, results area.

        :returns: A QWidget holding the AI workflow controls.
        :rtype: QWidget
        """
        ai_tab_widget = QWidget()
        ai_tab_layout = QVBoxLayout(ai_tab_widget)

        prompt_heading_label = QLabel("Describe your GIS task in plain English:")
        ai_tab_layout.addWidget(prompt_heading_label)

        self.prompt_text_edit = QTextEdit()
        self.prompt_text_edit.setPlaceholderText(
            "For example: map flood extent in Sindh over the last month and "
            "export a PNG map.")
        self.prompt_text_edit.setFixedHeight(90)
        ai_tab_layout.addWidget(self.prompt_text_edit)

        self.generate_plan_button = QPushButton("Generate Plan")
        self.generate_plan_button.clicked.connect(self.start_plan_generation)
        ai_tab_layout.addWidget(self.generate_plan_button)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        ai_tab_layout.addWidget(self.status_label)

        self.plan_scroll_area = QScrollArea()
        self.plan_scroll_area.setWidgetResizable(True)
        self.plan_scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        ai_tab_layout.addWidget(self.plan_scroll_area, 1)

        self.pipeline_action_row = QWidget()
        pipeline_action_layout = QHBoxLayout(self.pipeline_action_row)
        pipeline_action_layout.setContentsMargins(0, 0, 0, 0)

        self.run_now_button = QPushButton("Run Now")
        self.run_now_button.clicked.connect(self.run_generated_pipeline)
        pipeline_action_layout.addWidget(self.run_now_button)

        self.view_code_button = QPushButton("View Code")
        self.view_code_button.clicked.connect(self.view_generated_pipeline)
        pipeline_action_layout.addWidget(self.view_code_button)

        self.open_folder_button = QPushButton("Open Folder")
        self.open_folder_button.clicked.connect(self.open_pipeline_folder)
        pipeline_action_layout.addWidget(self.open_folder_button)

        pipeline_action_layout.addStretch(1)
        self.pipeline_action_row.setVisible(False)
        ai_tab_layout.addWidget(self.pipeline_action_row)

        return ai_tab_widget

    def build_fetch_tab(self):
        """Build the Fetch tab: scene search controls plus a results list.

        The search form carries a source dropdown, an area field, a date range
        defaulting to today minus nine days through today minus two days, a
        cloud cover spinbox, and a Search Scenes button. Below it a scrollable
        results area lists one selectable row per found scene, and a Download
        Selected button with an overall progress bar drives downloads. Search
        and download both run on QThread workers so the QGIS UI never freezes.

        :returns: A QWidget holding the Fetch tab controls.
        :rtype: QWidget
        """
        fetch_tab_widget = QWidget()
        fetch_tab_layout = QVBoxLayout(fetch_tab_widget)

        search_form_layout = QFormLayout()

        self.fetch_source_combo = QComboBox()
        self.fetch_source_combo.addItems(supported_source_names)
        search_form_layout.addRow("Source:", self.fetch_source_combo)

        self.fetch_area_edit = QLineEdit()
        self.fetch_area_edit.setPlaceholderText("Area name, for example: Sindh, Pakistan")
        search_form_layout.addRow("Area:", self.fetch_area_edit)

        today_date = QDate.currentDate()
        default_end_date = today_date.addDays(-self.fetch_default_end_offset_days)
        default_start_date = default_end_date.addDays(-self.fetch_default_window_days)

        self.fetch_date_from_edit = QDateEdit(default_start_date)
        self.fetch_date_from_edit.setCalendarPopup(True)
        self.fetch_date_from_edit.setDisplayFormat("yyyy-MM-dd")
        self.fetch_date_from_edit.setMaximumDate(today_date)
        search_form_layout.addRow("Date from:", self.fetch_date_from_edit)

        self.fetch_date_to_edit = QDateEdit(default_end_date)
        self.fetch_date_to_edit.setCalendarPopup(True)
        self.fetch_date_to_edit.setDisplayFormat("yyyy-MM-dd")
        self.fetch_date_to_edit.setMaximumDate(today_date)
        search_form_layout.addRow("Date to:", self.fetch_date_to_edit)

        self.fetch_cloud_spinbox = QSpinBox()
        self.fetch_cloud_spinbox.setRange(0, 100)
        self.fetch_cloud_spinbox.setValue(30)
        self.fetch_cloud_spinbox.setSuffix(" %")
        search_form_layout.addRow("Cloud cover max:", self.fetch_cloud_spinbox)

        fetch_tab_layout.addLayout(search_form_layout)

        self.fetch_search_button = QPushButton("Search Scenes")
        self.fetch_search_button.clicked.connect(self.start_scene_search)
        fetch_tab_layout.addWidget(self.fetch_search_button)

        self.fetch_status_label = QLabel("")
        self.fetch_status_label.setWordWrap(True)
        fetch_tab_layout.addWidget(self.fetch_status_label)

        results_scroll_area = QScrollArea()
        results_scroll_area.setWidgetResizable(True)
        results_scroll_area.setFrameShape(QScrollArea.Shape.StyledPanel)
        self.fetch_results_container = QWidget()
        self.fetch_results_layout = QVBoxLayout(self.fetch_results_container)
        self.fetch_results_layout.addStretch(1)
        results_scroll_area.setWidget(self.fetch_results_container)
        fetch_tab_layout.addWidget(results_scroll_area, 1)

        self.fetch_overall_progress_bar = QProgressBar()
        self.fetch_overall_progress_bar.setVisible(False)
        fetch_tab_layout.addWidget(self.fetch_overall_progress_bar)

        self.fetch_download_button = QPushButton("Download Selected")
        self.fetch_download_button.clicked.connect(self.start_scene_download)
        self.fetch_download_button.setEnabled(False)
        fetch_tab_layout.addWidget(self.fetch_download_button)

        return fetch_tab_widget

    def set_fetch_status(self, message, is_error):
        """Set the Fetch tab status label text and colour.

        :param message: The status text to display.
        :type message: str
        :param is_error: When true the text is shown in red and also logged.
        :type is_error: bool
        """
        if is_error:
            self.fetch_status_label.setStyleSheet("color: red;")
            self.append_log("Error: " + message)
        else:
            self.fetch_status_label.setStyleSheet("")
        self.fetch_status_label.setText(message)

    def clear_fetch_results(self):
        """Remove every scene result row and reset the per scene tracking lists."""
        while self.fetch_results_layout.count() > 1:
            layout_item = self.fetch_results_layout.takeAt(0)
            if layout_item.widget() is not None:
                layout_item.widget().deleteLater()
        self.scene_checkboxes = []
        self.scene_progress_bars = []

    def start_scene_search(self):
        """Search for scenes on a background worker for the current form values.

        Missing optional libraries degrade gracefully: a Landsat search with
        landsatxplore absent surfaces the pip command in the status label and
        Log tab rather than crashing. The Search Scenes button is disabled while
        a search is running so a second request cannot be launched.
        """
        if self.scene_search_worker is not None and self.scene_search_worker.isRunning():
            self.set_fetch_status("A search is already running. Please wait.", is_error=True)
            return

        area_name = self.fetch_area_edit.text().strip()
        if not area_name:
            self.set_fetch_status("Enter an area name before searching.", is_error=True)
            return

        if self.fetch_date_from_edit.date() > self.fetch_date_to_edit.date():
            self.set_fetch_status("Date from must not be after date to.", is_error=True)
            return

        source = self.fetch_source_combo.currentText()
        start_date = self.fetch_date_from_edit.date().toString("yyyy-MM-dd")
        end_date = self.fetch_date_to_edit.date().toString("yyyy-MM-dd")
        cloud_max = self.fetch_cloud_spinbox.value()

        self.clear_fetch_results()
        self.fetch_download_button.setEnabled(False)
        self.fetch_search_button.setEnabled(False)
        self.fetch_search_button.setText("Searching...")
        self.set_fetch_status("Searching " + source + " over " + area_name + "...", is_error=False)
        self.append_log(
            "Scene search requested: " + source + " | " + area_name + " | "
            + start_date + " to " + end_date + " | cloud <= " + str(cloud_max) + "%")

        self.scene_search_worker = SceneSearchWorker(
            self.sat_fetcher, source, area_name, start_date, end_date, cloud_max)
        self.scene_search_worker.finished.connect(self.on_scene_search_finished)
        self.scene_search_worker.error.connect(self.on_scene_search_error)
        self.scene_search_worker.start()

    def restore_search_button(self):
        """Re-enable and relabel the Search Scenes button after a worker run."""
        self.fetch_search_button.setEnabled(True)
        self.fetch_search_button.setText("Search Scenes")

    def on_scene_search_finished(self, found_scenes):
        """Render the scene result rows for a finished search.

        :param found_scenes: The scene dictionaries returned by the worker.
        :type found_scenes: list
        """
        self.restore_search_button()
        self.last_search_results = found_scenes

        if not found_scenes:
            self.set_fetch_status(
                "No scenes found. Try a wider date range or higher cloud limit.",
                is_error=False)
            self.append_log("Scene search returned no results.")
            return

        for scene_index, scene in enumerate(found_scenes):
            row_frame = QFrame()
            row_frame.setFrameShape(QFrame.Shape.StyledPanel)
            row_layout = QVBoxLayout(row_frame)
            row_layout.setContentsMargins(6, 4, 6, 4)

            top_row_layout = QHBoxLayout()
            scene_checkbox = QCheckBox()
            top_row_layout.addWidget(scene_checkbox)

            cloud_text = "n/a"
            if scene.get("cloud") is not None:
                cloud_text = str(round(float(scene["cloud"]), 1)) + "%"
            size_text = "unknown size"
            if scene.get("size_mb") is not None:
                size_text = str(round(float(scene["size_mb"]), 1)) + " MB"
            scene_label = QLabel(
                scene.get("date", "no date") + "  |  cloud: " + cloud_text
                + "  |  " + size_text + "\n" + str(scene.get("id", "")))
            scene_label.setWordWrap(True)
            top_row_layout.addWidget(scene_label, 1)
            row_layout.addLayout(top_row_layout)

            scene_progress_bar = QProgressBar()
            scene_progress_bar.setVisible(False)
            row_layout.addWidget(scene_progress_bar)

            self.fetch_results_layout.insertWidget(scene_index, row_frame)
            self.scene_checkboxes.append(scene_checkbox)
            self.scene_progress_bars.append(scene_progress_bar)

        self.fetch_download_button.setEnabled(True)
        self.set_fetch_status(
            "Found " + str(len(found_scenes)) + " scenes. Select scenes and "
            "click Download Selected.", is_error=False)
        self.append_log("Scene search returned " + str(len(found_scenes)) + " results.")

    def on_scene_search_error(self, error_message):
        """Surface a scene search failure in the Fetch status label and Log tab.

        :param error_message: The failure description from the worker.
        :type error_message: str
        """
        self.restore_search_button()
        self.set_fetch_status(error_message, is_error=True)

    def start_scene_download(self):
        """Download the checked scenes on a background worker into the output path.

        The overall progress bar tracks completed scenes while each row's own
        bar tracks that scene's byte progress. Search and download buttons are
        disabled for the duration so the result list cannot change underneath a
        running download.
        """
        if self.scene_download_worker is not None and self.scene_download_worker.isRunning():
            self.set_fetch_status("A download is already running. Please wait.", is_error=True)
            return

        selected_scenes = []
        self.selected_scene_indexes = []
        for scene_index, scene_checkbox in enumerate(self.scene_checkboxes):
            if scene_checkbox.isChecked():
                selected_scenes.append(self.last_search_results[scene_index])
                self.selected_scene_indexes.append(scene_index)

        if not selected_scenes:
            self.set_fetch_status("Select at least one scene to download.", is_error=True)
            return

        output_directory = self.settings_manager.get_output_save_path()
        self.append_log(
            "Downloading " + str(len(selected_scenes)) + " scenes to "
            + output_directory)
        self.tab_widget.setCurrentIndex(self.tab_widget.count() - 1)

        self.fetch_search_button.setEnabled(False)
        self.fetch_download_button.setEnabled(False)
        self.fetch_download_button.setText("Downloading...")
        self.fetch_overall_progress_bar.setVisible(True)
        self.fetch_overall_progress_bar.setRange(0, len(selected_scenes))
        self.fetch_overall_progress_bar.setValue(0)
        for scene_index in self.selected_scene_indexes:
            self.scene_progress_bars[scene_index].setVisible(True)
            self.scene_progress_bars[scene_index].setValue(0)

        self.scene_download_worker = SceneDownloadWorker(
            self.sat_fetcher, selected_scenes, output_directory)
        self.scene_download_worker.scene_progress.connect(self.on_scene_download_progress)
        self.scene_download_worker.scene_finished.connect(self.on_scene_download_finished)
        self.scene_download_worker.scene_failed.connect(self.on_scene_download_failed)
        self.scene_download_worker.all_finished.connect(self.on_all_downloads_finished)
        self.scene_download_worker.start()

    def on_scene_download_progress(self, selection_index, percent):
        """Update a scene's progress bar as its download streams.

        :param selection_index: The index into the selected scene list.
        :type selection_index: int
        :param percent: The percent complete, or minus one when the source does
            not report byte level progress.
        :type percent: int
        """
        row_index = self.selected_scene_indexes[selection_index]
        scene_progress_bar = self.scene_progress_bars[row_index]
        if percent < 0:
            scene_progress_bar.setRange(0, 0)
        else:
            scene_progress_bar.setRange(0, 100)
            scene_progress_bar.setValue(percent)

    def on_scene_download_finished(self, selection_index, downloaded_path):
        """Auto-load a finished download into QGIS and log it.

        :param selection_index: The index into the selected scene list.
        :type selection_index: int
        :param downloaded_path: The path the scene was written to.
        :type downloaded_path: str
        """
        row_index = self.selected_scene_indexes[selection_index]
        scene_progress_bar = self.scene_progress_bars[row_index]
        scene_progress_bar.setRange(0, 100)
        scene_progress_bar.setValue(100)
        self.fetch_overall_progress_bar.setValue(
            self.fetch_overall_progress_bar.value() + 1)
        self.append_log("Downloaded: " + downloaded_path)

        layer_name = os.path.splitext(os.path.basename(downloaded_path))[0]
        try:
            load_raster(downloaded_path, layer_name)
            self.append_log("Loaded layer into QGIS: " + layer_name)
        except Exception as load_error:
            self.append_log(
                "Downloaded but could not auto-load " + layer_name
                + " (the archive may need extracting first): " + str(load_error))

    def on_scene_download_failed(self, selection_index, error_message):
        """Mark a single failed scene download and log the reason.

        :param selection_index: The index into the selected scene list.
        :type selection_index: int
        :param error_message: The failure description from the worker.
        :type error_message: str
        """
        row_index = self.selected_scene_indexes[selection_index]
        scene_progress_bar = self.scene_progress_bars[row_index]
        scene_progress_bar.setRange(0, 100)
        scene_progress_bar.setValue(0)
        self.fetch_overall_progress_bar.setValue(
            self.fetch_overall_progress_bar.value() + 1)
        self.append_log("Download failed for scene: " + error_message)

    def on_all_downloads_finished(self):
        """Restore the Fetch buttons once every selected download has finished."""
        self.fetch_search_button.setEnabled(True)
        self.fetch_download_button.setEnabled(True)
        self.fetch_download_button.setText("Download Selected")
        self.fetch_overall_progress_bar.setVisible(False)
        self.set_fetch_status("Downloads finished. See the Log tab for details.", is_error=False)
        self.append_log("All selected downloads finished.")

    def build_pipeline_tab(self):
        """Build the Pipeline tab: saved pipeline list plus scheduler generator.

        The top half lists saved pipelines with Run, View, and Delete buttons
        per row and a Refresh button. The bottom half generates a standalone
        scheduler script the user registers with Windows Task Scheduler or
        cron; GeoGenie never schedules anything itself.

        :returns: A QWidget holding the Pipeline tab controls.
        :rtype: QWidget
        """
        pipeline_tab_widget = QWidget()
        pipeline_tab_layout = QVBoxLayout(pipeline_tab_widget)

        list_heading_layout = QHBoxLayout()
        list_heading_label = QLabel("Saved pipelines:")
        list_heading_layout.addWidget(list_heading_label)
        list_heading_layout.addStretch(1)
        refresh_button = QPushButton("Refresh")
        refresh_button.clicked.connect(self.refresh_pipeline_list)
        list_heading_layout.addWidget(refresh_button)
        pipeline_tab_layout.addLayout(list_heading_layout)

        pipeline_list_scroll_area = QScrollArea()
        pipeline_list_scroll_area.setWidgetResizable(True)
        pipeline_list_scroll_area.setFrameShape(QScrollArea.Shape.StyledPanel)
        self.pipeline_list_container = QWidget()
        self.pipeline_list_layout = QVBoxLayout(self.pipeline_list_container)
        self.pipeline_list_layout.addStretch(1)
        pipeline_list_scroll_area.setWidget(self.pipeline_list_container)
        pipeline_tab_layout.addWidget(pipeline_list_scroll_area, 1)

        scheduler_group_box = QGroupBox("Scheduler script generator")
        scheduler_form_layout = QFormLayout(scheduler_group_box)

        self.scheduler_pipeline_combo = QComboBox()
        scheduler_form_layout.addRow("Pipeline:", self.scheduler_pipeline_combo)

        self.scheduler_schedule_combo = QComboBox()
        self.scheduler_schedule_combo.addItems(["Daily", "Weekly", "Monthly"])
        self.scheduler_schedule_combo.currentTextChanged.connect(
            self.on_schedule_type_changed)
        scheduler_form_layout.addRow("Schedule:", self.scheduler_schedule_combo)

        self.scheduler_day_combo = QComboBox()
        scheduler_form_layout.addRow("Day:", self.scheduler_day_combo)

        self.scheduler_time_edit = QTimeEdit(QTime(6, 0))
        self.scheduler_time_edit.setDisplayFormat("HH:mm")
        scheduler_form_layout.addRow("Time:", self.scheduler_time_edit)

        generate_scheduler_button = QPushButton("Generate Scheduler Script")
        generate_scheduler_button.clicked.connect(self.generate_scheduler_script)
        scheduler_form_layout.addRow(generate_scheduler_button)

        pipeline_tab_layout.addWidget(scheduler_group_box)

        self.on_schedule_type_changed(self.scheduler_schedule_combo.currentText())

        return pipeline_tab_widget

    def build_log_tab(self):
        """Build the Log tab: read-only append-only log plus a manual clear button.

        :returns: A QWidget holding the log view and clear button.
        :rtype: QWidget
        """
        log_tab_widget = QWidget()
        log_tab_layout = QVBoxLayout(log_tab_widget)

        self.log_text_edit = QPlainTextEdit()
        self.log_text_edit.setReadOnly(True)
        log_tab_layout.addWidget(self.log_text_edit, 1)

        clear_log_button = QPushButton("Clear Log")
        clear_log_button.clicked.connect(self.clear_log)
        log_tab_layout.addWidget(clear_log_button)

        return log_tab_widget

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

    def append_log(self, message):
        """Append a timestamped line to the Log tab.

        The log is append-only. Lines are never removed except when the user
        clicks Clear Log.

        :param message: The text to log.
        :type message: str
        """
        timestamp_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.log_text_edit.appendPlainText("[" + timestamp_text + "] " + message)

    def clear_log(self):
        """Clear the Log tab. This is the only path that removes log lines."""
        self.log_text_edit.clear()

    def start_plan_generation(self):
        """Kick off plan generation on a background worker for the current prompt.

        The Generate Plan button is disabled and relabelled while the worker
        runs so the user cannot launch a second request. Any prior approval card
        is cleared. Nothing here blocks the UI thread.
        """
        user_prompt = self.prompt_text_edit.toPlainText().strip()
        if not user_prompt:
            self.show_error("Enter a task description before generating a plan.")
            return

        self.last_user_prompt = user_prompt
        self.clear_plan_display()
        self.set_status("Generating...", is_error=False)
        self.generate_plan_button.setEnabled(False)
        self.generate_plan_button.setText("Generating...")
        self.append_log("Generate Plan requested: " + user_prompt)

        self.plan_worker = PlanWorker(user_prompt)
        self.plan_worker.finished.connect(self.on_plan_ready)
        self.plan_worker.error.connect(self.on_plan_error)
        self.plan_worker.model_switched.connect(self.on_model_switched)
        self.plan_worker.start()

    def on_model_switched(self, model_identifier):
        """Report which model the worker is currently attempting.

        :param model_identifier: The model identifier being tried.
        :type model_identifier: str
        """
        self.set_status("Trying model: " + model_identifier, is_error=False)
        self.append_log("Trying model: " + model_identifier)

    def on_plan_ready(self, plan_dictionary):
        """Display the approval card for a successfully generated plan.

        :param plan_dictionary: The validated plan produced by the worker.
        :type plan_dictionary: dict
        """
        self.restore_generate_button()
        self.set_status("Plan ready. Review and approve below.", is_error=False)
        self.append_log(
            "Plan generated: " + str(plan_dictionary.get("pipeline_name", "untitled_pipeline")))

        self.approval_card = ApprovalCard(plan_dictionary)
        self.approval_card.approved.connect(self.on_plan_approved)
        self.plan_scroll_area.setWidget(self.approval_card)

    def on_plan_error(self, error_message):
        """Surface a plan generation failure in the status label and Log tab.

        :param error_message: The failure description from the worker.
        :type error_message: str
        """
        self.restore_generate_button()
        self.show_error(error_message)

    def on_plan_approved(self, plan_dictionary):
        """Generate the pipeline files for an approved plan.

        The original user prompt is carried into the plan so it lands in the
        context JSON. On success the Run Now / View Code / Open Folder action
        row appears under the approval card and the Pipeline tab list is
        refreshed.

        :param plan_dictionary: The approved plan dictionary.
        :type plan_dictionary: dict
        """
        pipeline_name = plan_dictionary.get("pipeline_name", "untitled_pipeline")
        self.append_log("Plan approved: " + str(pipeline_name))

        plan_dictionary["original_prompt"] = self.last_user_prompt
        try:
            pipeline_script_path, context_file_path = (
                self.pipeline_manager.generate_pipeline(plan_dictionary))
        except Exception as generation_error:
            self.show_error("Pipeline generation failed: " + str(generation_error))
            return

        self.last_generated_pipeline_name = os.path.splitext(
            os.path.basename(pipeline_script_path))[0]
        self.append_log("Pipeline script written: " + pipeline_script_path)
        self.append_log("Pipeline context written: " + context_file_path)
        self.set_status(
            "Pipeline generated: " + self.last_generated_pipeline_name,
            is_error=False)
        self.pipeline_action_row.setVisible(True)
        self.refresh_pipeline_list()

    def run_generated_pipeline(self):
        """Run the pipeline generated from the most recently approved plan."""
        if self.last_generated_pipeline_name is None:
            self.show_error("No generated pipeline to run yet.")
            return
        self.start_pipeline_run(self.last_generated_pipeline_name)

    def view_generated_pipeline(self):
        """Open the code viewer for the most recently generated pipeline."""
        if self.last_generated_pipeline_name is None:
            self.show_error("No generated pipeline to view yet.")
            return
        self.view_pipeline(self.last_generated_pipeline_name)

    def open_pipeline_folder(self):
        """Open the pipeline save path in the system file explorer."""
        pipeline_save_path = self.pipeline_manager.settings_manager.get_pipeline_save_path()
        try:
            os.startfile(pipeline_save_path)
            self.append_log("Opened pipeline folder: " + pipeline_save_path)
        except OSError as open_error:
            self.show_error(
                "Could not open folder " + pipeline_save_path + ": " + str(open_error))

    def refresh_pipeline_list(self):
        """Rebuild the saved pipeline rows and the scheduler pipeline dropdown."""
        while self.pipeline_list_layout.count() > 1:
            layout_item = self.pipeline_list_layout.takeAt(0)
            if layout_item.widget() is not None:
                layout_item.widget().deleteLater()

        try:
            pipeline_entries = self.pipeline_manager.list_pipelines()
        except Exception as listing_error:
            self.show_error("Could not list pipelines: " + str(listing_error))
            pipeline_entries = []

        previous_selection = self.scheduler_pipeline_combo.currentText()
        self.scheduler_pipeline_combo.clear()

        if not pipeline_entries:
            empty_label = QLabel("No saved pipelines yet. Approve a plan in the AI tab.")
            empty_label.setWordWrap(True)
            self.pipeline_list_layout.insertWidget(0, empty_label)
            return

        for row_index, pipeline_entry in enumerate(pipeline_entries):
            pipeline_name = pipeline_entry["name"]
            self.scheduler_pipeline_combo.addItem(pipeline_name)

            row_frame = QFrame()
            row_frame.setFrameShape(QFrame.Shape.StyledPanel)
            row_layout = QHBoxLayout(row_frame)
            row_layout.setContentsMargins(6, 4, 6, 4)

            created_at_text = str(pipeline_entry.get("created_at", ""))[:19]
            last_run_value = pipeline_entry.get("last_run")
            if last_run_value:
                last_run_text = str(last_run_value)[:19]
                last_run_status = pipeline_entry.get("last_run_status")
                if last_run_status:
                    last_run_text = last_run_text + " (" + str(last_run_status) + ")"
            else:
                last_run_text = "never"
            info_label = QLabel(
                pipeline_name + "\ncreated: " + created_at_text
                + " | last run: " + last_run_text)
            info_label.setWordWrap(True)
            row_layout.addWidget(info_label, 1)

            run_button = QPushButton("Run")
            run_button.clicked.connect(partial(self.start_pipeline_run, pipeline_name))
            row_layout.addWidget(run_button)

            view_button = QPushButton("View")
            view_button.clicked.connect(partial(self.view_pipeline, pipeline_name))
            row_layout.addWidget(view_button)

            delete_button = QPushButton("Delete")
            delete_button.clicked.connect(partial(self.delete_pipeline, pipeline_name))
            row_layout.addWidget(delete_button)

            self.pipeline_list_layout.insertWidget(row_index, row_frame)

        previous_index = self.scheduler_pipeline_combo.findText(previous_selection)
        if previous_index >= 0:
            self.scheduler_pipeline_combo.setCurrentIndex(previous_index)

    def start_pipeline_run(self, pipeline_name):
        """Run a saved pipeline on a background worker, streaming to the Log tab.

        Only one pipeline run is allowed at a time; a second request while a
        run is active is rejected with an error.

        :param pipeline_name: The pipeline name (file stem) to run.
        :type pipeline_name: str
        """
        if self.pipeline_run_worker is not None and self.pipeline_run_worker.isRunning():
            self.show_error(
                "A pipeline is already running. Wait for it to finish.")
            return

        self.append_log("Running pipeline: " + pipeline_name)
        self.tab_widget.setCurrentIndex(self.tab_widget.count() - 1)

        self.pipeline_run_worker = PipelineRunWorker(
            pipeline_name, pipeline_manager=self.pipeline_manager)
        self.pipeline_run_worker.output_line.connect(self.append_log)
        self.pipeline_run_worker.run_completed.connect(
            partial(self.on_pipeline_run_completed, pipeline_name))
        self.pipeline_run_worker.run_failed.connect(self.on_pipeline_run_failed)
        self.pipeline_run_worker.start()

    def on_pipeline_run_completed(self, pipeline_name, exit_code):
        """Log the result of a finished pipeline run and refresh the list.

        :param pipeline_name: The pipeline that was run.
        :type pipeline_name: str
        :param exit_code: The subprocess exit code.
        :type exit_code: int
        """
        if exit_code == 0:
            self.append_log("Pipeline " + pipeline_name + " finished: success")
        else:
            self.append_log(
                "Pipeline " + pipeline_name + " finished: failed (exit "
                + str(exit_code) + ")")
        self.refresh_pipeline_list()

    def on_pipeline_run_failed(self, error_message):
        """Surface a pipeline run failure in the status label and Log tab.

        :param error_message: The failure description from the worker.
        :type error_message: str
        """
        self.show_error("Pipeline run failed: " + error_message)

    def view_pipeline(self, pipeline_name):
        """Open the read-only code viewer for a saved pipeline.

        :param pipeline_name: The pipeline name (file stem) to view.
        :type pipeline_name: str
        """
        try:
            pipeline_source_text = self.pipeline_manager.read_pipeline_source(
                pipeline_name)
        except OSError as read_error:
            self.show_error(
                "Could not read pipeline " + pipeline_name + ": " + str(read_error))
            return
        viewer_dialog = PipelineViewerDialog(pipeline_name, pipeline_source_text, self)
        viewer_dialog.exec()

    def delete_pipeline(self, pipeline_name):
        """Delete a saved pipeline after user confirmation.

        :param pipeline_name: The pipeline name (file stem) to delete.
        :type pipeline_name: str
        """
        confirmation = QMessageBox.question(
            self,
            "Delete pipeline",
            "Delete pipeline \"" + pipeline_name + "\" and its context and "
            "scheduler files? This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if confirmation != QMessageBox.StandardButton.Yes:
            return

        try:
            removed_paths = self.pipeline_manager.delete_pipeline(pipeline_name)
        except OSError as delete_error:
            self.show_error(
                "Could not delete pipeline " + pipeline_name + ": " + str(delete_error))
            return

        for removed_path in removed_paths:
            self.append_log("Deleted: " + removed_path)
        if self.last_generated_pipeline_name == pipeline_name:
            self.last_generated_pipeline_name = None
            self.pipeline_action_row.setVisible(False)
        self.refresh_pipeline_list()

    def on_schedule_type_changed(self, schedule_type):
        """Repopulate the day dropdown to match the selected schedule type.

        :param schedule_type: One of "Daily", "Weekly", or "Monthly".
        :type schedule_type: str
        """
        self.scheduler_day_combo.clear()
        if schedule_type == "Weekly":
            self.scheduler_day_combo.addItems(self.weekday_names)
            self.scheduler_day_combo.setEnabled(True)
        elif schedule_type == "Monthly":
            self.scheduler_day_combo.addItems(
                [str(month_day) for month_day in range(1, 29)])
            self.scheduler_day_combo.setEnabled(True)
        else:
            self.scheduler_day_combo.addItem("-")
            self.scheduler_day_combo.setEnabled(False)

    def generate_scheduler_script(self):
        """Generate the standalone scheduler script for the selected pipeline."""
        pipeline_name = self.scheduler_pipeline_combo.currentText()
        if not pipeline_name:
            self.show_error("No pipeline selected. Approve a plan first.")
            return

        schedule_type = self.scheduler_schedule_combo.currentText()
        day_value = self.scheduler_day_combo.currentText()
        time_text = self.scheduler_time_edit.time().toString("HH:mm")

        try:
            scheduler_script_path = self.pipeline_manager.generate_scheduler_script(
                pipeline_name, schedule_type, day_value, time_text)
        except Exception as scheduler_error:
            self.show_error(
                "Scheduler script generation failed: " + str(scheduler_error))
            return

        self.append_log("Scheduler script written: " + scheduler_script_path)
        self.append_log(
            "Register it with Windows Task Scheduler or cron; setup notes are "
            "at the bottom of the script.")

    def restore_generate_button(self):
        """Re-enable and relabel the Generate Plan button after a worker run."""
        self.generate_plan_button.setEnabled(True)
        self.generate_plan_button.setText("Generate Plan")

    def clear_plan_display(self):
        """Remove any approval card and hide the pipeline action row."""
        existing_widget = self.plan_scroll_area.takeWidget()
        if existing_widget is not None:
            existing_widget.deleteLater()
        self.approval_card = None
        self.pipeline_action_row.setVisible(False)
        self.last_generated_pipeline_name = None

    def set_status(self, message, is_error):
        """Set the AI tab status label text and colour.

        :param message: The status text to display.
        :type message: str
        :param is_error: When true the text is shown in red.
        :type is_error: bool
        """
        if is_error:
            self.status_label.setStyleSheet("color: red;")
        else:
            self.status_label.setStyleSheet("")
        self.status_label.setText(message)

    def show_error(self, error_message):
        """Show an error in red on the status label and log it.

        :param error_message: The error text to display and log.
        :type error_message: str
        """
        self.set_status(error_message, is_error=True)
        self.append_log("Error: " + error_message)

    def open_settings_dialog(self):
        """Open the modal settings dialog parented to this dock panel."""
        settings_dialog = SettingsDialog(self)
        settings_dialog.exec()

    def closeEvent(self, event):
        """Emit closingPlugin so the host plugin can clean up, then accept."""
        self.closingPlugin.emit()
        event.accept()
