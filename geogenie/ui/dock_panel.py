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

 The single dock panel for GeoGenie. Holds the five workflow tabs (Chat,
 Fetch, Analyze, Pipeline, Log) and a gear button that opens the settings
 dialog. Phase 3 wires the Pipeline tab (saved pipeline list with
 Run/View/Delete, scheduler script generator) and connects plan approval to
 pipeline generation. Phase 4 wires the Fetch tab (scene search, download,
 auto-load). Phase 5 wires the Analyze tab: NDVI/NDWI on extracted products,
 SAR flood detection, result stats, the AI classification suggestion card,
 and classified layer styling. Phase 6 wires the layout system: plan approval
 ensures a layout template exists (AI Auto Layout with preview, or Manual
 Setup in the Layout Designer) and the Pipeline tab gains an Edit Layout
 button per row. Phase 7 makes pipeline runs feel alive: a progress bar with
 stage label driven by GEOGENIE_PROGRESS markers, live log streaming with a
 follow toggle, a result summary card, and a one-run-at-a-time guard that
 disables every Run button while a pipeline is executing. Phase 7.5 replaces
 the old AI tab with a conversational Chat tab: one conversation still
 produces one plan and one run, first-run onboarding happens inside the chat
 with zero network calls, the approval card, live progress, and result
 summary all render as chat bubbles, and every AI call requires the user's
 own OpenRouter API key while only free models are used. Phase 7.6 gives the
 Fetch, Analyze, and Pipeline tabs their own scoped chat on top of the
 existing controls: each scope keeps its own conversation, turns one
 confirmed request into one action driving the existing tab machinery, and
 redirects out-of-scope requests to the Chat tab with the message pre-filled.
"""

import html
import json
import os
import tempfile
from datetime import datetime, timedelta
from functools import partial

from qgis.PyQt.QtCore import Qt, pyqtSignal, QSize, QTime, QDate, QTimer
from qgis.PyQt.QtWidgets import (
    QDockWidget,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QLabel,
    QToolButton,
    QPushButton,
    QPlainTextEdit,
    QScrollArea,
    QComboBox,
    QTimeEdit,
    QDateEdit,
    QSpinBox,
    QDoubleSpinBox,
    QLineEdit,
    QCheckBox,
    QProgressBar,
    QGroupBox,
    QFormLayout,
    QMessageBox,
    QFileDialog,
    QFrame,
)
from qgis.PyQt.QtGui import QFont, QFontDatabase
from qgis.core import QgsProject, QgsRasterLayer

from .theme import (
    SPACE_LG,
    SPACE_MD,
    SPACE_SM,
    SPACE_XS,
    apply_theme,
    apply_wordmark_gradient,
)
from .icons import ICON_SIZE_BUTTON, ICON_SIZE_INLINE, get_icon, get_pixmap
from .settings_dialog import SettingsDialog
from .approval_card import ApprovalCard
from .chat_widget import ChatWidget
from .dependency_card import DependencyCard
from .pipeline_viewer import PipelineViewerDialog
from .layout_chooser import LayoutChooser, LayoutPreviewDialog, ManualLayoutSetup
from ..core.ai_core import ChatWorker, ClassificationSuggestionWorker
from ..core.dependency_checker import find_missing_dependencies
from ..core.layout_generator import LayoutGenerator
from ..core.pipeline_manager import PipelineManager, PipelineRunWorker
from ..core.settings_manager import SettingsManager
from ..modules.sat_fetch import (
    SatFetcher,
    SceneSearchWorker,
    SceneDownloadWorker,
    supported_source_names,
)
from ..modules.osm_pull import load_raster, load_vector
from ..modules.analyzer import (
    Analyzer,
    AnalysisWorker,
    ClassifyWorker,
    apply_color_ramp,
    apply_classified_ramp,
)
from ..modules.sar_flood import SarFlood, FloodAnalysisWorker, FloodMaskWorker


class GeoGenieDockPanel(QDockWidget):
    """Dockable panel containing the five GeoGenie workflow tabs.

    A gear tool button in the top row opens the settings dialog. The panel emits
    closingPlugin so the host plugin can run cleanup when the dock is closed. The
    Chat tab drives the conversation through a background ChatWorker so the QGIS
    UI never freezes during network calls. The Log tab is append-only with
    manual clearing.
    """

    closingPlugin = pyqtSignal()

    fetch_default_end_offset_days = 2
    fetch_default_window_days = 7

    chat_greeting_text = (
        "Hi! Describe a GIS task in plain English and I will plan and run it "
        "for you. Try: weekly NDVI map of Lahore")
    add_key_bubble_text = (
        "GeoGenie needs a free OpenRouter API key before it can plan tasks. "
        "Get one at openrouter.ai, then click Add Key.")
    why_key_note_text = (
        "The key identifies your own free OpenRouter account so requests are "
        "made on your behalf. GeoGenie only ever calls free models, so using "
        "it costs nothing. The key is stored privately in your QGIS settings "
        "and is only sent to OpenRouter when you send a message.")

    fetch_chat_greeting_text = (
        "Ask me to find satellite imagery. Try: Sentinel-2 scenes over "
        "Lahore from last week")
    analyze_chat_greeting_text = (
        "Ask me to run an analysis on a loaded raster. Try: NDVI on the "
        "newest layer")
    pipeline_chat_greeting_text = (
        "Ask me to run, view, delete, or schedule a saved pipeline. Try: "
        "run the lahore pipeline")

    scoped_chat_greetings = {
        "fetch": fetch_chat_greeting_text,
        "analyze": analyze_chat_greeting_text,
        "pipeline": pipeline_chat_greeting_text,
    }

    scheduler_schedule_types = ["Daily", "Weekly", "Monthly"]

    run_busy_tooltip = "A pipeline is already running"
    run_summary_max_listed_files = 8
    run_error_line_count = 5
    run_output_line_buffer_size = 200
    loadable_raster_extensions = (".tif", ".tiff", ".jp2")
    loadable_vector_extensions = (".gpkg", ".shp", ".geojson")

    analysis_type_ndvi = "NDVI"
    analysis_type_ndwi = "NDWI"
    analysis_type_flood = "Flood Detection (SAR)"
    analysis_type_lulc = "LULC Classification"
    analysis_type_change = "Change Detection"

    coming_later_analysis_types = [analysis_type_lulc, analysis_type_change]

    # Maps the scoped chat's lowercase analysis names onto the dropdown labels.
    chat_analysis_display_names = {
        "ndvi": analysis_type_ndvi,
        "ndwi": analysis_type_ndwi,
        "flood": analysis_type_flood,
    }

    # Default manual breakpoints as (threshold_upper, label) per analysis.
    default_breakpoints = {
        "ndvi": [
            (0.0, "water / no vegetation"),
            (0.2, "bare soil"),
            (0.4, "sparse vegetation"),
            (0.6, "moderate vegetation"),
            (1.0, "dense vegetation"),
        ],
        "ndwi": [
            (0.0, "dry land"),
            (0.3, "moist / wetland"),
            (1.0, "open water"),
        ],
        "flood": [
            (-3.0, "flooded"),
        ],
    }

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

        # Apply the GeoGenie design system once, before any child widget is
        # built, so every tab, card, and dialog parented to the dock inherits
        # it. The token set matches the detected QGIS dark or light theme.
        self.tokens = apply_theme(self)

        self.chat_worker = None
        self.approval_card = None
        self.conversation_messages = []
        self.last_user_chat_message = ""
        self.onboarding_active = False
        self.onboarding_step_buttons = []
        self.onboarding_why_label = None
        self.chat_run_bubble_row = None
        self.chat_run_stage_label = None
        self.chat_run_progress_bar = None
        self.chat_run_elapsed_label = None
        self.scoped_chat_widgets = {}
        self.scoped_conversations = {"fetch": [], "analyze": [], "pipeline": []}
        self.scoped_chat_workers = {"fetch": None, "analyze": None, "pipeline": None}
        self.scoped_last_user_message = {"fetch": "", "analyze": "", "pipeline": ""}
        self.fetch_chat_search_pending = False
        self.analyze_chat_run_pending = False
        self.analyze_pending_layer_options = None
        self.analyze_pending_analysis = None
        self.pipeline_pending_delete_name = None
        self.pipeline_manager = PipelineManager()
        self.pipeline_run_worker = None
        self.pipeline_run_active = False
        self.running_pipeline_name = None
        self.run_origin_tab = "pipeline"
        self.run_start_time = None
        self.run_output_lines = []
        self.pipeline_run_buttons = []
        self.run_elapsed_timer = QTimer(self)
        self.run_elapsed_timer.setInterval(1000)
        self.run_elapsed_timer.timeout.connect(self.update_run_elapsed)
        self.last_generated_pipeline_name = None
        self.layout_generator = LayoutGenerator()
        self.manual_layout_setups = {}

        self.settings_manager = SettingsManager()
        self.sat_fetcher = SatFetcher(self.settings_manager)
        self.scene_search_worker = None
        self.scene_download_worker = None
        self.last_search_results = []
        self.scene_checkboxes = []
        self.scene_progress_bars = []
        self.selected_scene_indexes = []

        self.analyzer = Analyzer()
        self.sar_flood = SarFlood()
        self.analysis_worker = None
        self.flood_analysis_worker = None
        self.classify_worker = None
        self.flood_mask_worker = None
        self.suggestion_worker = None
        self.last_analysis_result = None
        self.last_suggestion = None
        self.last_applied_labels = []
        self.manual_threshold_spinboxes = []
        self.manual_label_edits = []
        self.analyze_browsed_paths = []

        container_widget = QWidget()
        container_layout = QVBoxLayout(container_widget)
        container_layout.setContentsMargins(
            SPACE_SM, SPACE_SM, SPACE_SM, SPACE_SM)
        container_layout.setSpacing(SPACE_XS)

        top_row_layout = QHBoxLayout()
        top_row_layout.setSpacing(SPACE_SM)
        brand_icon_label = QLabel()
        brand_icon_label.setPixmap(
            get_pixmap("genie-lamp", self.tokens["accent"], ICON_SIZE_BUTTON))
        top_row_layout.addWidget(brand_icon_label)
        wordmark_label = QLabel("GeoGenie")
        wordmark_label.setObjectName("geogenieWordmark")
        apply_wordmark_gradient(wordmark_label, self.tokens)
        top_row_layout.addWidget(wordmark_label)
        version_label = QLabel("v1.0.0")
        version_label.setObjectName("geogenieVersion")
        top_row_layout.addWidget(
            version_label, 0, Qt.AlignmentFlag.AlignBottom)
        top_row_layout.addStretch(1)
        self.settings_button = QToolButton()
        self.settings_button.setIcon(
            get_icon("gear", self.tokens["text_secondary"]))
        self.settings_button.setIconSize(
            QSize(ICON_SIZE_BUTTON, ICON_SIZE_BUTTON))
        self.settings_button.setToolTip("GeoGenie Settings")
        self.settings_button.clicked.connect(self.open_settings_dialog)
        top_row_layout.addWidget(self.settings_button)
        container_layout.addLayout(top_row_layout)

        self.tab_widget = QTabWidget()
        self.tab_widget.addTab(self.build_chat_tab(), "Chat")
        self.tab_widget.addTab(self.build_fetch_tab(), "Fetch")
        self.tab_widget.addTab(self.build_analyze_tab(), "Analyze")
        self.tab_widget.addTab(self.build_pipeline_tab(), "Pipeline")
        self.tab_widget.addTab(self.build_log_tab(), "Log")
        container_layout.addWidget(self.tab_widget)

        self.setWidget(container_widget)

        self.refresh_pipeline_list()
        self.initialize_chat_conversation()
        for scoped_name in ("fetch", "analyze", "pipeline"):
            self.scoped_chat_widgets[scoped_name].add_assistant_message(
                self.scoped_chat_greetings[scoped_name])

    def build_chat_tab(self):
        """Build the Chat tab: the conversational chat surface.

        :returns: A QWidget holding the chat conversation and input row.
        :rtype: QWidget
        """
        chat_tab_widget = QWidget()
        chat_tab_layout = QVBoxLayout(chat_tab_widget)

        self.chat_widget = ChatWidget()
        self.chat_widget.message_sent.connect(self.on_chat_message_sent)
        self.chat_widget.new_chat_requested.connect(self.on_new_chat_requested)
        chat_tab_layout.addWidget(self.chat_widget)

        return chat_tab_widget

    def initialize_chat_conversation(self):
        """Open the chat with onboarding on first run, or the empty state after.

        Once onboarded, a fresh chat shows the ChatWidget's built-in empty
        state (brand mark, headline, example prompt chips) instead of a
        greeting bubble; the chips cover the same guidance the old greeting
        text gave. Conversation history is unaffected either way because the
        greeting was never part of it.
        """
        if not self.settings_manager.get_onboarded():
            self.start_onboarding()

    def start_onboarding(self):
        """Begin the scripted first-run setup sequence inside the chat.

        The whole sequence is scripted with zero network calls. The input row
        stays disabled until the sequence finishes; the API key step cannot
        be skipped.
        """
        self.onboarding_active = True
        self.chat_widget.set_input_enabled(False)
        self.chat_widget.add_assistant_message(
            "Welcome to GeoGenie! Let's get you set up. It only takes a "
            "minute.")
        self.show_onboarding_key_step()

    def build_chat_action_card(self, message_text, button_definitions):
        """Build a chat card with a message and a row of inline buttons.

        The created buttons replace onboarding_step_buttons so the current
        step's buttons can be disabled once the step completes.

        :param message_text: The card's message.
        :type message_text: str
        :param button_definitions: Pairs of button label and click callback.
        :type button_definitions: list

        :returns: The card frame, ready for add_widget_bubble.
        :rtype: QFrame
        """
        card_frame = QFrame()
        card_frame.setProperty("geogenieCard", True)
        card_frame.setProperty("cardAccent", "accent")
        card_layout = QVBoxLayout(card_frame)
        card_layout.setContentsMargins(SPACE_LG, SPACE_LG, SPACE_LG, SPACE_LG)
        card_layout.setSpacing(SPACE_SM)
        message_label = QLabel(message_text)
        message_label.setWordWrap(True)
        card_layout.addWidget(message_label)

        button_row_layout = QHBoxLayout()
        button_row_layout.addStretch(1)
        self.onboarding_step_buttons = []
        for button_index, button_definition in enumerate(button_definitions):
            button_label, button_callback = button_definition
            action_button = QPushButton(button_label)
            if button_index == 0:
                action_button.setProperty("buttonStyle", "primary")
            action_button.clicked.connect(button_callback)
            button_row_layout.addWidget(action_button)
            self.onboarding_step_buttons.append(action_button)
        card_layout.addLayout(button_row_layout)

        return card_frame

    def disable_onboarding_step_buttons(self):
        """Disable the current onboarding step's buttons once it completes."""
        for step_button in self.onboarding_step_buttons:
            step_button.setEnabled(False)
        self.onboarding_step_buttons = []

    def show_onboarding_key_step(self):
        """Show the mandatory OpenRouter API key step, or skip it when set."""
        if self.settings_manager.get_openrouter_api_key().strip():
            self.chat_widget.add_checkmark_message(
                "OpenRouter API key already saved.")
            self.show_onboarding_libraries_step()
            return

        key_card = self.build_chat_action_card(
            "GeoGenie needs a free OpenRouter API key to plan your tasks.",
            [("Add Key", self.on_onboarding_add_key),
             ("Why do I need this?", self.toggle_onboarding_why_note)])
        self.onboarding_why_label = QLabel(self.why_key_note_text)
        self.onboarding_why_label.setWordWrap(True)
        self.onboarding_why_label.setVisible(False)
        key_card.layout().addWidget(self.onboarding_why_label)
        self.chat_widget.add_widget_bubble(key_card)

    def toggle_onboarding_why_note(self):
        """Expand or collapse the key step's explanatory note."""
        if self.onboarding_why_label is not None:
            self.onboarding_why_label.setVisible(
                not self.onboarding_why_label.isVisible())

    def on_onboarding_add_key(self):
        """Open settings on the key field, then advance once a key is saved.

        The key step cannot be skipped: when the dialog closes without a
        stored key the sequence stays on this step and says so.
        """
        settings_dialog = SettingsDialog(self, focus_api_key=True)
        settings_dialog.exec()
        if self.settings_manager.get_openrouter_api_key().strip():
            self.disable_onboarding_step_buttons()
            self.onboarding_why_label = None
            self.chat_widget.add_checkmark_message("OpenRouter API key saved.")
            self.show_onboarding_libraries_step()
        else:
            self.chat_widget.add_assistant_message(
                "No key saved yet. GeoGenie needs the free key before it can "
                "continue. Click Add Key when you are ready.")

    def show_onboarding_libraries_step(self):
        """Run the local Python library check and show the right onboarding bubble.

        The check is local with zero network calls. When nothing is missing a
        checkmark bubble appears and the sequence advances on its own. When
        libraries are missing a friendly line plus the reusable dependency
        card render; the card offers Recheck (re-runs the check and, once
        everything is installed, advances the sequence) and Skip for now
        (continues onboarding with the affected features still disabled). The
        step can never block onboarding because Skip is always available.
        """
        if not find_missing_dependencies():
            self.chat_widget.add_checkmark_message(
                "All Python libraries are installed.")
            self.show_onboarding_copernicus_step()
            return

        self.chat_widget.add_assistant_message(
            "A couple of features need extra Python libraries. Here's how to "
            "add them, or skip and do it later.")
        libraries_card = DependencyCard(
            on_skip=self.on_onboarding_skip_libraries,
            on_all_installed=self.on_onboarding_libraries_installed)
        self.chat_widget.add_widget_bubble(libraries_card)

    def on_onboarding_libraries_installed(self):
        """Advance past the library step once a recheck finds nothing missing."""
        self.chat_widget.add_checkmark_message(
            "All Python libraries are installed.")
        self.show_onboarding_copernicus_step()

    def on_onboarding_skip_libraries(self):
        """Skip the library step, noting affected features stay disabled."""
        self.chat_widget.add_checkmark_message(
            "Skipped the library check for now. Features that need those "
            "libraries stay disabled until they are installed.")
        self.show_onboarding_copernicus_step()

    def show_onboarding_copernicus_step(self):
        """Show the optional Copernicus credentials step."""
        copernicus_card = self.build_chat_action_card(
            "Copernicus Data Space credentials let GeoGenie download Sentinel "
            "imagery. Add them now or skip for now; you can always add them "
            "later in Settings.",
            [("Add Credentials", self.on_onboarding_add_copernicus),
             ("Skip for now", self.on_onboarding_skip_copernicus)])
        self.chat_widget.add_widget_bubble(copernicus_card)

    def on_onboarding_add_copernicus(self):
        """Open settings for the Copernicus step, then advance to USGS."""
        settings_dialog = SettingsDialog(self)
        settings_dialog.exec()
        self.disable_onboarding_step_buttons()
        if (self.settings_manager.get_copernicus_username().strip()
                and self.settings_manager.get_copernicus_password().strip()):
            self.chat_widget.add_checkmark_message("Copernicus credentials saved.")
        else:
            self.chat_widget.add_checkmark_message(
                "Copernicus step done. Credentials are still incomplete; you "
                "can finish them later in Settings.")
        self.show_onboarding_usgs_step()

    def on_onboarding_skip_copernicus(self):
        """Skip the Copernicus step and advance to USGS."""
        self.disable_onboarding_step_buttons()
        self.chat_widget.add_checkmark_message(
            "Skipped Copernicus credentials for now.")
        self.show_onboarding_usgs_step()

    def show_onboarding_usgs_step(self):
        """Show the optional USGS credentials step."""
        usgs_card = self.build_chat_action_card(
            "USGS Earth Explorer credentials let GeoGenie download Landsat "
            "scenes. Add them now or skip for now.",
            [("Add Credentials", self.on_onboarding_add_usgs),
             ("Skip for now", self.on_onboarding_skip_usgs)])
        self.chat_widget.add_widget_bubble(usgs_card)

    def on_onboarding_add_usgs(self):
        """Open settings for the USGS step, then advance to the paths step."""
        settings_dialog = SettingsDialog(self)
        settings_dialog.exec()
        self.disable_onboarding_step_buttons()
        if (self.settings_manager.get_usgs_username().strip()
                and self.settings_manager.get_usgs_password().strip()):
            self.chat_widget.add_checkmark_message("USGS credentials saved.")
        else:
            self.chat_widget.add_checkmark_message(
                "USGS step done. Credentials are still incomplete; you can "
                "finish them later in Settings.")
        self.show_onboarding_paths_step()

    def on_onboarding_skip_usgs(self):
        """Skip the USGS step and advance to the paths step."""
        self.disable_onboarding_step_buttons()
        self.chat_widget.add_checkmark_message("Skipped USGS credentials for now.")
        self.show_onboarding_paths_step()

    def show_onboarding_paths_step(self):
        """Show the save locations step with the current paths."""
        paths_card = self.build_chat_action_card(
            "Pipelines will be saved to: "
            + self.settings_manager.get_pipeline_save_path() + "\n"
            "Outputs will be saved to: "
            + self.settings_manager.get_output_save_path(),
            [("Keep These", self.on_onboarding_keep_paths),
             ("Change", self.on_onboarding_change_paths)])
        self.chat_widget.add_widget_bubble(paths_card)

    def on_onboarding_keep_paths(self):
        """Accept the current save locations and finish onboarding."""
        self.disable_onboarding_step_buttons()
        self.chat_widget.add_checkmark_message("Save locations confirmed.")
        self.finish_onboarding()

    def on_onboarding_change_paths(self):
        """Open settings to change the paths, then finish onboarding."""
        settings_dialog = SettingsDialog(self)
        settings_dialog.exec()
        self.disable_onboarding_step_buttons()
        self.chat_widget.add_checkmark_message(
            "Save locations set. Pipelines: "
            + self.settings_manager.get_pipeline_save_path()
            + " | Outputs: " + self.settings_manager.get_output_save_path())
        self.finish_onboarding()

    def finish_onboarding(self):
        """Mark onboarding done, re-enable input, and show the finish bubble."""
        self.settings_manager.set_onboarded(True)
        self.onboarding_active = False
        self.chat_widget.set_input_enabled(True)
        self.chat_widget.add_assistant_message(
            "All set! Try: weekly NDVI map of Lahore")

    def on_chat_message_sent(self, message_text):
        """Record a sent chat message and run a chat turn for it.

        The chat widget has already rendered the user bubble. The message is
        appended to the conversation history, then the network turn starts;
        nothing is sent without a stored API key.

        :param message_text: The user's chat message.
        :type message_text: str
        """
        self.last_user_chat_message = message_text
        self.conversation_messages.append(
            {"role": "user", "content": message_text})
        self.append_log("Chat message sent: " + message_text)
        self.start_chat_turn()

    def start_chat_turn(self):
        """Run one chat turn over the conversation on a background worker.

        Without a stored API key an Add Key bubble is rendered and no network
        call happens. The input row is disabled and the typing indicator
        shown until the worker delivers a reply or an error.
        """
        if self.chat_worker is not None and self.chat_worker.isRunning():
            self.append_log("A chat turn is already running; message queued in history.")
            return
        if not self.settings_manager.get_openrouter_api_key().strip():
            self.show_add_key_bubble()
            return

        self.chat_widget.set_input_enabled(False)
        self.chat_widget.show_typing_indicator()

        self.chat_worker = ChatWorker(self.conversation_messages)
        self.chat_worker.finished.connect(self.on_chat_reply)
        self.chat_worker.error.connect(self.on_chat_error)
        self.chat_worker.api_key_missing.connect(self.on_chat_api_key_missing)
        self.chat_worker.log_line.connect(self.append_log)
        self.chat_worker.start()

    def finish_chat_turn_ui(self):
        """Hide the typing indicator and re-enable the chat input."""
        self.chat_widget.hide_typing_indicator()
        if not self.onboarding_active:
            self.chat_widget.set_input_enabled(True)

    def on_chat_reply(self, reply_dictionary):
        """Render a validated chat reply: a question bubble or a plan card.

        :param reply_dictionary: The validated reply from the worker, of type
            question or plan.
        :type reply_dictionary: dict
        """
        self.finish_chat_turn_ui()
        self.conversation_messages.append(
            {"role": "assistant", "content": json.dumps(reply_dictionary)})

        self.chat_widget.add_assistant_message(reply_dictionary["message"])

        if reply_dictionary["type"] == "plan":
            plan_dictionary = reply_dictionary["plan"]
            self.append_log(
                "Plan proposed in chat: "
                + str(plan_dictionary.get("pipeline_name", "untitled_pipeline")))
            self.approval_card = ApprovalCard(plan_dictionary)
            self.approval_card.approved.connect(self.on_plan_approved)
            self.chat_widget.add_widget_bubble(self.approval_card)

    def on_chat_error(self, error_message):
        """Render a chat failure as an error bubble with a Retry button.

        :param error_message: The user-facing failure description; full
            per-model details are already in the Log tab.
        :type error_message: str
        """
        self.finish_chat_turn_ui()
        self.append_log("Error: " + error_message)
        self.chat_widget.add_error_message(
            error_message, retry_callback=self.retry_last_chat_turn)

    def retry_last_chat_turn(self):
        """Resend the conversation after a failed chat turn."""
        if not self.conversation_messages:
            return
        self.append_log("Retrying the last chat message.")
        self.start_chat_turn()

    def is_missing_library_error(self, error_message):
        """Tell whether a feature failure was caused by a missing library.

        The fetch, analyze, and SAR modules raise ImportError carrying the
        exact pip command when an optional library is absent; those messages
        all say the library is required and not installed. Matching on that
        wording lets the error bubble offer an Install guide button only when
        it can actually help.

        :param error_message: The user-facing failure description.
        :type error_message: str

        :returns: True when the message looks like a missing-library failure.
        :rtype: bool
        """
        lowered_message = error_message.lower()
        return "not installed" in lowered_message or "pip install" in lowered_message

    def post_dependency_card(self, target_chat_widget):
        """Post the reusable dependency card into a chat as a recovery guide.

        Used by the Install guide button on missing-library error bubbles and
        by the settings Check dependencies button. The card has no Skip button
        here because there is no onboarding sequence to continue; it just
        checks, lists what is missing, and offers Copy and Recheck.

        :param target_chat_widget: The chat widget to embed the card into.
        :type target_chat_widget: ChatWidget
        """
        self.append_log("Dependency card posted into chat.")
        dependency_card = DependencyCard()
        target_chat_widget.add_widget_bubble(dependency_card)

    def on_chat_api_key_missing(self):
        """Render the Add Key bubble when the worker found no stored key."""
        self.finish_chat_turn_ui()
        self.show_add_key_bubble()

    def show_add_key_bubble(self):
        """Add a chat bubble asking for the API key with an Add Key button."""
        self.append_log("Chat blocked: no OpenRouter API key is stored.")
        add_key_card = self.build_chat_action_card(
            self.add_key_bubble_text,
            [("Add Key", self.on_chat_add_key)])
        self.chat_widget.add_widget_bubble(add_key_card)

    def on_chat_add_key(self):
        """Open settings on the key field, then resume the pending chat turn."""
        settings_dialog = SettingsDialog(self, focus_api_key=True)
        settings_dialog.exec()
        if not self.settings_manager.get_openrouter_api_key().strip():
            self.chat_widget.add_assistant_message(
                "Still no key saved. Click Add Key again when you have one.")
            return
        self.disable_onboarding_step_buttons()
        self.chat_widget.add_checkmark_message("OpenRouter API key saved.")
        if (self.conversation_messages
                and self.conversation_messages[-1].get("role") == "user"):
            self.start_chat_turn()

    def on_new_chat_requested(self):
        """Clear the conversation after confirmation. Never touches the Log tab."""
        if self.pipeline_run_active and self.run_origin_tab == "chat":
            self.chat_widget.add_assistant_message(
                "A pipeline run started from this chat is still going. Wait "
                "for it to finish before starting a new chat.")
            return

        confirmation = QMessageBox.question(
            self,
            "New chat",
            "Start a new chat? The current conversation will be cleared. "
            "The Log tab is not affected.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if confirmation != QMessageBox.StandardButton.Yes:
            return

        self.chat_widget.clear_messages()
        self.conversation_messages = []
        self.last_user_chat_message = ""
        self.approval_card = None
        self.chat_run_bubble_row = None
        self.chat_run_stage_label = None
        self.chat_run_progress_bar = None
        self.chat_run_elapsed_label = None
        self.onboarding_step_buttons = []
        self.onboarding_why_label = None
        self.initialize_chat_conversation()

    def on_manual_section_toggled(self, toggle_button, content_widget, expanded):
        """Show or hide a tab's collapsible manual controls section.

        :param toggle_button: The section's arrow toggle button.
        :type toggle_button: QToolButton
        :param content_widget: The widget holding the manual controls.
        :type content_widget: QWidget
        :param expanded: Whether the section is now expanded.
        :type expanded: bool
        """
        content_widget.setVisible(expanded)
        if expanded:
            toggle_button.setIcon(
                get_icon("chevron-down", self.tokens["text_secondary"]))
        else:
            toggle_button.setIcon(
                get_icon("chevron-right", self.tokens["text_secondary"]))

    def build_scoped_action_card(self, message_text, button_definitions):
        """Build a chat card with a message and inline buttons for a scoped chat.

        Unlike build_chat_action_card this never touches the onboarding step
        button state; onboarding only ever runs in the general Chat tab.

        :param message_text: The card's message.
        :type message_text: str
        :param button_definitions: Pairs of button label and click callback.
        :type button_definitions: list

        :returns: The card frame, ready for add_widget_bubble.
        :rtype: QFrame
        """
        card_frame = QFrame()
        card_frame.setProperty("geogenieCard", True)
        card_frame.setProperty("cardAccent", "accent")
        card_layout = QVBoxLayout(card_frame)
        card_layout.setContentsMargins(SPACE_LG, SPACE_LG, SPACE_LG, SPACE_LG)
        card_layout.setSpacing(SPACE_SM)
        message_label = QLabel(message_text)
        message_label.setWordWrap(True)
        card_layout.addWidget(message_label)

        button_row_layout = QHBoxLayout()
        button_row_layout.addStretch(1)
        for button_index, button_definition in enumerate(button_definitions):
            button_label, button_callback = button_definition
            action_button = QPushButton(button_label)
            if button_index == 0:
                action_button.setProperty("buttonStyle", "primary")
            action_button.clicked.connect(button_callback)
            button_row_layout.addWidget(action_button)
        card_layout.addLayout(button_row_layout)

        return card_frame

    def on_scoped_message_sent(self, scope, message_text):
        """Record a scoped chat message and answer it.

        Pending local interactions are resolved first without any network
        call: a typed yes/no for a pipeline deletion, or a numbered layer
        choice in the Analyze chat. Everything else joins the scope's own
        conversation history and runs a scoped chat turn.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str
        :param message_text: The user's chat message.
        :type message_text: str
        """
        self.scoped_last_user_message[scope] = message_text
        self.append_log(
            scope.capitalize() + " chat message sent: " + message_text)

        if scope == "pipeline" and self.pipeline_pending_delete_name is not None:
            self.handle_pipeline_delete_confirmation(message_text)
            return
        if scope == "analyze" and self.analyze_pending_layer_options is not None:
            self.handle_analyze_layer_choice(message_text)
            return

        self.scoped_conversations[scope].append(
            {"role": "user", "content": message_text})
        self.start_scoped_chat_turn(scope)

    def start_scoped_chat_turn(self, scope):
        """Run one scoped chat turn on a background worker.

        Uses the same request path and key handling as the main Chat tab:
        without a stored API key an Add Key bubble is rendered and no
        network call happens.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str
        """
        active_worker = self.scoped_chat_workers[scope]
        if active_worker is not None and active_worker.isRunning():
            self.append_log(
                "A " + scope + " chat turn is already running; message "
                "queued in history.")
            return
        if not self.settings_manager.get_openrouter_api_key().strip():
            self.show_scoped_add_key_bubble(scope)
            return

        scoped_chat_widget = self.scoped_chat_widgets[scope]
        scoped_chat_widget.set_input_enabled(False)
        scoped_chat_widget.show_typing_indicator()

        scoped_worker = ChatWorker(
            self.scoped_conversations[scope],
            scope=scope,
            scope_context=self.build_scope_context(scope))
        scoped_worker.finished.connect(partial(self.on_scoped_chat_reply, scope))
        scoped_worker.error.connect(partial(self.on_scoped_chat_error, scope))
        scoped_worker.api_key_missing.connect(
            partial(self.on_scoped_api_key_missing, scope))
        scoped_worker.log_line.connect(self.append_log)
        self.scoped_chat_workers[scope] = scoped_worker
        scoped_worker.start()

    def build_scope_context(self, scope):
        """Build the light context text appended to a scoped system prompt.

        The fetch scope gets the available source list, the analyze scope
        the loaded raster layer names, and the pipeline scope the saved
        pipeline names, so the model can resolve loose references itself.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str

        :returns: The context text, or None for an unknown scope.
        :rtype: str
        """
        if scope == "fetch":
            return ("Available imagery sources: "
                    + ", ".join(supported_source_names))
        if scope == "analyze":
            raster_layer_names = []
            for map_layer in QgsProject.instance().mapLayers().values():
                if isinstance(map_layer, QgsRasterLayer):
                    raster_layer_names.append(map_layer.name())
            if raster_layer_names:
                return ("Currently loaded raster layers, oldest first: "
                        + ", ".join(raster_layer_names))
            return "No raster layers are currently loaded in the project."
        if scope == "pipeline":
            try:
                pipeline_names = [pipeline_entry["name"] for pipeline_entry
                                  in self.pipeline_manager.list_pipelines()]
            except Exception:
                pipeline_names = []
            if pipeline_names:
                return "Saved pipelines: " + ", ".join(pipeline_names)
            return "No pipelines are saved yet."
        return None

    def finish_scoped_chat_turn_ui(self, scope):
        """Hide a scoped chat's typing indicator and re-enable its input.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str
        """
        scoped_chat_widget = self.scoped_chat_widgets[scope]
        scoped_chat_widget.hide_typing_indicator()
        scoped_chat_widget.set_input_enabled(True)

    def on_scoped_chat_reply(self, scope, reply_dictionary):
        """Render a validated scoped reply and dispatch a confirmed action.

        Question replies just render. Redirect replies render as a card with
        a Go to Chat tab button that pre-fills the main chat input. Action
        replies render the one-line summary, then drive the owning tab's
        existing machinery; exactly one action runs per confirmed turn.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str
        :param reply_dictionary: The validated reply from the worker.
        :type reply_dictionary: dict
        """
        self.finish_scoped_chat_turn_ui(scope)
        self.scoped_conversations[scope].append(
            {"role": "assistant", "content": json.dumps(reply_dictionary)})

        if reply_dictionary["type"] == "redirect":
            self.show_redirect_card(scope, reply_dictionary["message"])
            return

        self.scoped_chat_widgets[scope].add_assistant_message(
            reply_dictionary["message"])

        if reply_dictionary["type"] != "action":
            return

        action_dictionary = reply_dictionary["action"]
        self.append_log(
            "Scoped action confirmed (" + scope + "): "
            + json.dumps(action_dictionary))
        if scope == "fetch":
            self.handle_fetch_action(action_dictionary)
        elif scope == "analyze":
            self.handle_analyze_action(action_dictionary)
        elif scope == "pipeline":
            self.handle_pipeline_action(action_dictionary)

    def on_scoped_chat_error(self, scope, error_message):
        """Render a scoped chat failure as an error bubble with Retry.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str
        :param error_message: The user-facing failure description; full
            per-model details are already in the Log tab.
        :type error_message: str
        """
        self.finish_scoped_chat_turn_ui(scope)
        self.append_log("Error: " + error_message)
        self.scoped_chat_widgets[scope].add_error_message(
            error_message,
            retry_callback=partial(self.retry_scoped_chat_turn, scope))

    def retry_scoped_chat_turn(self, scope):
        """Resend a scoped conversation after a failed chat turn.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str
        """
        if not self.scoped_conversations[scope]:
            return
        self.append_log("Retrying the last " + scope + " chat message.")
        self.start_scoped_chat_turn(scope)

    def on_scoped_api_key_missing(self, scope):
        """Render the Add Key bubble when a scoped worker found no stored key.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str
        """
        self.finish_scoped_chat_turn_ui(scope)
        self.show_scoped_add_key_bubble(scope)

    def show_scoped_add_key_bubble(self, scope):
        """Add an Add Key bubble to a scoped chat.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str
        """
        self.append_log("Chat blocked: no OpenRouter API key is stored.")
        add_key_card = self.build_scoped_action_card(
            self.add_key_bubble_text,
            [("Add Key", partial(self.on_scoped_add_key, scope))])
        self.scoped_chat_widgets[scope].add_widget_bubble(add_key_card)

    def on_scoped_add_key(self, scope):
        """Open settings on the key field, then resume the pending scoped turn.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str
        """
        settings_dialog = SettingsDialog(self, focus_api_key=True)
        settings_dialog.exec()
        scoped_chat_widget = self.scoped_chat_widgets[scope]
        if not self.settings_manager.get_openrouter_api_key().strip():
            scoped_chat_widget.add_assistant_message(
                "Still no key saved. Click Add Key again when you have one.")
            return
        scoped_chat_widget.add_checkmark_message("OpenRouter API key saved.")
        scoped_conversation = self.scoped_conversations[scope]
        if scoped_conversation and scoped_conversation[-1].get("role") == "user":
            self.start_scoped_chat_turn(scope)

    def show_redirect_card(self, scope, redirect_message):
        """Render a redirect reply: the message plus a Go to Chat tab button.

        The button switches to the Chat tab and pre-fills the user's
        original message in its input; nothing is auto-sent.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str
        :param redirect_message: The friendly out-of-scope note.
        :type redirect_message: str
        """
        redirect_card = self.build_scoped_action_card(
            redirect_message,
            [("Go to Chat tab",
              partial(self.go_to_chat_tab_with_message,
                      self.scoped_last_user_message[scope]))])
        self.scoped_chat_widgets[scope].add_widget_bubble(redirect_card)

    def go_to_chat_tab_with_message(self, user_message):
        """Switch to the Chat tab and pre-fill its input without sending.

        :param user_message: The message placed in the Chat tab input.
        :type user_message: str
        """
        self.tab_widget.setCurrentIndex(0)
        self.chat_widget.set_input_text(user_message)

    def on_scoped_new_chat_requested(self, scope):
        """Clear a scoped conversation after confirmation.

        Only that scope's history and pending interactions are reset; the
        Log tab and the other chats are untouched.

        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str
        """
        confirmation = QMessageBox.question(
            self,
            "New chat",
            "Start a new " + scope + " chat? The current conversation will "
            "be cleared. The Log tab is not affected.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if confirmation != QMessageBox.StandardButton.Yes:
            return

        scoped_chat_widget = self.scoped_chat_widgets[scope]
        scoped_chat_widget.clear_messages()
        self.scoped_conversations[scope] = []
        self.scoped_last_user_message[scope] = ""
        if scope == "fetch":
            self.fetch_chat_search_pending = False
        elif scope == "analyze":
            self.analyze_chat_run_pending = False
            self.analyze_pending_layer_options = None
            self.analyze_pending_analysis = None
        elif scope == "pipeline":
            self.pipeline_pending_delete_name = None
        scoped_chat_widget.add_assistant_message(
            self.scoped_chat_greetings[scope])

    def handle_fetch_action(self, action_dictionary):
        """Run a confirmed search_scenes action through the Fetch tab form.

        The form fields are filled from the action, the manual controls
        section expands, and the existing search starts. Downloading stays
        on the result rows. When a search or download is already running
        the chat says so instead of queueing.

        :param action_dictionary: The validated search_scenes action.
        :type action_dictionary: dict
        """
        if self.scene_search_worker is not None and self.scene_search_worker.isRunning():
            self.fetch_chat_widget.add_assistant_message(
                "A scene search is already running. Wait for it to finish, "
                "then ask again.")
            return
        if self.scene_download_worker is not None and self.scene_download_worker.isRunning():
            self.fetch_chat_widget.add_assistant_message(
                "A download is already running. Wait for it to finish, then "
                "ask again.")
            return

        source_index = self.fetch_source_combo.findText(
            action_dictionary["source"])
        if source_index >= 0:
            self.fetch_source_combo.setCurrentIndex(source_index)
        self.fetch_area_edit.setText(action_dictionary["area"])

        today_date = QDate.currentDate()
        end_date = today_date.addDays(-action_dictionary["offset_days"])
        start_date = end_date.addDays(-action_dictionary["days_back"])
        self.fetch_date_from_edit.setDate(start_date)
        self.fetch_date_to_edit.setDate(end_date)
        self.fetch_cloud_spinbox.setValue(action_dictionary["cloud_max"])

        self.fetch_manual_toggle_button.setChecked(True)
        self.fetch_chat_search_pending = True
        self.start_scene_search()

    def list_analyze_layer_options(self):
        """Return the Analyze input choices as (combo index, name) pairs.

        The input combo is repopulated first so the options reflect the
        current project layers and browsed files.

        :returns: One (combo index, display name) pair per input choice.
        :rtype: list
        """
        self.populate_analyze_layer_combos()
        layer_options = []
        for combo_index in range(self.analyze_input_combo.count()):
            layer_options.append(
                (combo_index, self.analyze_input_combo.itemText(combo_index)))
        return layer_options

    def newest_analyze_layer_index(self, layer_options):
        """Return the combo index of the most recently added raster layer.

        Project layers come first in the combo in load order, so the last
        project raster is the newest; browsed files only win when no
        project raster is loaded.

        :param layer_options: The (combo index, name) pairs of all options.
        :type layer_options: list

        :returns: The combo index to analyze.
        :rtype: int
        """
        project_raster_count = 0
        for map_layer in QgsProject.instance().mapLayers().values():
            if isinstance(map_layer, QgsRasterLayer):
                project_raster_count = project_raster_count + 1
        if 0 < project_raster_count <= len(layer_options):
            return layer_options[project_raster_count - 1][0]
        return layer_options[len(layer_options) - 1][0]

    def handle_analyze_action(self, action_dictionary):
        """Resolve the target layer for a confirmed run_analysis action.

        A "newest" hint takes the most recently added raster, a name
        fragment is matched against the input choices, and "ask" or an
        ambiguous match lists numbered options in the chat for the next
        message to resolve. When an analysis step is already running the
        chat says so instead of queueing.

        :param action_dictionary: The validated run_analysis action.
        :type action_dictionary: dict
        """
        if self.analysis_workers_busy():
            self.analyze_chat_widget.add_assistant_message(
                "An analysis step is already running. Wait for it to "
                "finish, then ask again.")
            return

        layer_options = self.list_analyze_layer_options()
        if not layer_options:
            self.analyze_chat_widget.add_assistant_message(
                "No raster layers are loaded yet. Download a scene in the "
                "Fetch tab first, or use Browse in the controls below.")
            return

        analysis_name = action_dictionary["analysis"]
        layer_hint = action_dictionary["layer_hint"]

        if layer_hint == "ask":
            self.show_analyze_layer_choices(
                analysis_name, layer_options,
                "Which layer should I analyze?")
            return
        if layer_hint == "newest":
            self.start_chat_analysis(
                analysis_name, self.newest_analyze_layer_index(layer_options))
            return

        matched_options = []
        for layer_option in layer_options:
            if layer_hint.lower() in layer_option[1].lower():
                matched_options.append(layer_option)
        if len(matched_options) == 1:
            self.start_chat_analysis(analysis_name, matched_options[0][0])
            return
        if len(matched_options) > 1:
            self.show_analyze_layer_choices(
                analysis_name, matched_options,
                "Several layers match \"" + layer_hint + "\". Which one?")
            return
        self.show_analyze_layer_choices(
            analysis_name, layer_options,
            "I couldn't find a layer matching \"" + layer_hint + "\". "
            "Which one should I use?")

    def show_analyze_layer_choices(self, analysis_name, layer_options, intro_text):
        """List numbered layer options in the Analyze chat and await a choice.

        The next user message resolves the choice locally with no network
        call.

        :param analysis_name: The pending analysis: "ndvi", "ndwi", "flood".
        :type analysis_name: str
        :param layer_options: The candidate (combo index, name) pairs.
        :type layer_options: list
        :param intro_text: The question shown above the numbered options.
        :type intro_text: str
        """
        choice_lines = [intro_text]
        for option_number, layer_option in enumerate(layer_options, start=1):
            choice_lines.append(str(option_number) + ". " + layer_option[1])
        choice_lines.append("Reply with a number to continue.")
        self.analyze_pending_layer_options = list(layer_options)
        self.analyze_pending_analysis = analysis_name
        self.analyze_chat_widget.add_assistant_message("\n".join(choice_lines))

    def handle_analyze_layer_choice(self, message_text):
        """Resolve a pending numbered layer choice from the Analyze chat.

        A number picks the listed option; a unique name fragment also
        works. Anything else keeps the choice pending and asks again.

        :param message_text: The user's reply to the numbered options.
        :type message_text: str
        """
        layer_options = self.analyze_pending_layer_options
        choice_text = message_text.strip().lower()

        chosen_option = None
        if choice_text.isdigit():
            choice_number = int(choice_text)
            if 1 <= choice_number <= len(layer_options):
                chosen_option = layer_options[choice_number - 1]
        if chosen_option is None:
            matched_options = []
            for layer_option in layer_options:
                if choice_text in layer_option[1].lower():
                    matched_options.append(layer_option)
            if len(matched_options) == 1:
                chosen_option = matched_options[0]
        if chosen_option is None:
            self.analyze_chat_widget.add_assistant_message(
                "Please reply with a number between 1 and "
                + str(len(layer_options)) + ".")
            return

        analysis_name = self.analyze_pending_analysis
        self.analyze_pending_layer_options = None
        self.analyze_pending_analysis = None
        self.start_chat_analysis(analysis_name, chosen_option[0])

    def start_chat_analysis(self, analysis_name, input_combo_index):
        """Drive the existing analysis flow for a chat-resolved layer.

        The Analyze form is set to the resolved layer and analysis type and
        the manual controls section expands so the stats and classification
        flow stay visible in the existing panel. NDVI and NDWI start
        immediately; flood detection needs a before image, so the chat asks
        the user to pick it in the controls instead of guessing.

        :param analysis_name: The analysis to run: "ndvi", "ndwi", "flood".
        :type analysis_name: str
        :param input_combo_index: The resolved input combo index.
        :type input_combo_index: int
        """
        self.analyze_input_combo.setCurrentIndex(input_combo_index)
        analysis_type_index = self.analyze_type_combo.findText(
            self.chat_analysis_display_names[analysis_name])
        if analysis_type_index >= 0:
            self.analyze_type_combo.setCurrentIndex(analysis_type_index)
        self.analyze_manual_toggle_button.setChecked(True)

        chosen_layer_name = self.analyze_input_combo.itemText(input_combo_index)
        if analysis_name == "flood":
            self.analyze_chat_widget.add_assistant_message(
                "Flood detection compares a before and an after image. I "
                "set the after image to " + chosen_layer_name + "; pick the "
                "before image in the controls below and click Run Analysis.")
            return

        self.analyze_chat_run_pending = True
        self.analyze_chat_widget.add_assistant_message(
            "Running " + analysis_name.upper() + " on "
            + chosen_layer_name + "...")
        self.run_analysis()

    def handle_pipeline_action(self, action_dictionary):
        """Run a confirmed pipeline action through the existing tab methods.

        Running respects the one-run-at-a-time guard, viewing opens the
        read-only viewer, deleting always asks for a typed yes in the chat
        first, and scheduling asks for missing schedule details instead of
        guessing.

        :param action_dictionary: The validated pipeline action.
        :type action_dictionary: dict
        """
        action_name = action_dictionary["action_name"]
        pipeline_name = action_dictionary["pipeline_name"]

        try:
            saved_pipeline_names = [
                pipeline_entry["name"] for pipeline_entry
                in self.pipeline_manager.list_pipelines()]
        except Exception as listing_error:
            self.append_log("Error: Could not list pipelines: " + str(listing_error))
            self.pipeline_chat_widget.add_error_message(
                "Could not list pipelines: " + str(listing_error))
            return

        if pipeline_name not in saved_pipeline_names:
            if saved_pipeline_names:
                self.pipeline_chat_widget.add_assistant_message(
                    "I couldn't find a pipeline named " + pipeline_name
                    + ". Saved pipelines: " + ", ".join(saved_pipeline_names))
            else:
                self.pipeline_chat_widget.add_assistant_message(
                    "No pipelines are saved yet. Approve a plan in the Chat "
                    "tab to create one.")
            return

        if action_name == "run_pipeline":
            if self.pipeline_run_active or (
                    self.pipeline_run_worker is not None
                    and self.pipeline_run_worker.isRunning()):
                self.pipeline_chat_widget.add_assistant_message(
                    "A pipeline is already running. Wait for it to finish, "
                    "then ask again.")
                return
            self.pipeline_chat_widget.add_assistant_message(
                "Starting " + pipeline_name + ". Progress shows below and "
                "in the Log tab.")
            self.start_pipeline_run(pipeline_name, "pipeline")
        elif action_name == "view_pipeline":
            self.view_pipeline(pipeline_name)
        elif action_name == "delete_pipeline":
            self.pipeline_pending_delete_name = pipeline_name
            self.pipeline_chat_widget.add_assistant_message(
                "Delete " + pipeline_name + "? Type yes to confirm.")
        elif action_name == "generate_scheduler":
            self.handle_generate_scheduler_action(
                pipeline_name, action_dictionary)

    def handle_pipeline_delete_confirmation(self, message_text):
        """Resolve a pending chat deletion: only a typed yes deletes.

        :param message_text: The user's reply to the delete confirmation.
        :type message_text: str
        """
        pending_name = self.pipeline_pending_delete_name
        self.pipeline_pending_delete_name = None

        if message_text.strip().lower() not in ("yes", "y"):
            self.pipeline_chat_widget.add_assistant_message(
                "Okay, I left " + pending_name + " alone.")
            return
        if self.pipeline_run_active and self.running_pipeline_name == pending_name:
            self.pipeline_chat_widget.add_assistant_message(
                "That pipeline is currently running. Wait for it to finish, "
                "then ask again.")
            return

        if self.perform_pipeline_deletion(pending_name):
            self.pipeline_chat_widget.add_assistant_message(
                "Deleted " + pending_name + ".")
        else:
            self.pipeline_chat_widget.add_error_message(
                "Could not delete " + pending_name + ". See the Log tab "
                "for details.")

    def handle_generate_scheduler_action(self, pipeline_name, action_dictionary):
        """Generate a scheduler script from a confirmed chat action.

        Missing or invalid schedule, day, or time details produce a
        question bubble instead of guessed values. On success the scheduler
        form is synced to the generated values and the script path is
        reported in the chat.

        :param pipeline_name: The validated saved pipeline name.
        :type pipeline_name: str
        :param action_dictionary: The validated generate_scheduler action.
        :type action_dictionary: dict
        """
        schedule_value = action_dictionary.get("schedule", "").strip().capitalize()
        day_value = action_dictionary.get("day", "").strip()
        time_value = action_dictionary.get("time", "").strip()

        missing_details = []
        if schedule_value not in self.scheduler_schedule_types:
            missing_details.append("the schedule (Daily, Weekly, or Monthly)")
        elif schedule_value == "Weekly":
            day_value = day_value.capitalize()
            if day_value not in self.weekday_names:
                missing_details.append("the weekday")
        elif schedule_value == "Monthly":
            if not day_value.isdigit() or not 1 <= int(day_value) <= 28:
                missing_details.append("the day of the month (1 to 28)")
        else:
            day_value = "-"

        parsed_time = QTime.fromString(time_value, "HH:mm")
        if not parsed_time.isValid():
            parsed_time = QTime.fromString(time_value, "H:mm")
        if parsed_time.isValid():
            time_value = parsed_time.toString("HH:mm")
        else:
            missing_details.append("the time as HH:MM")

        if missing_details:
            self.pipeline_chat_widget.add_assistant_message(
                "To generate the scheduler script for " + pipeline_name
                + " I still need " + " and ".join(missing_details) + ".")
            return

        pipeline_index = self.scheduler_pipeline_combo.findText(pipeline_name)
        if pipeline_index >= 0:
            self.scheduler_pipeline_combo.setCurrentIndex(pipeline_index)
        self.scheduler_schedule_combo.setCurrentText(schedule_value)
        day_index = self.scheduler_day_combo.findText(day_value)
        if day_index >= 0:
            self.scheduler_day_combo.setCurrentIndex(day_index)
        self.scheduler_time_edit.setTime(parsed_time)

        try:
            scheduler_script_path = self.pipeline_manager.generate_scheduler_script(
                pipeline_name, schedule_value, day_value, time_value)
        except Exception as scheduler_error:
            self.append_log(
                "Error: Scheduler script generation failed: "
                + str(scheduler_error))
            self.pipeline_chat_widget.add_error_message(
                "Scheduler script generation failed: " + str(scheduler_error))
            return

        self.append_log("Scheduler script written: " + scheduler_script_path)
        self.pipeline_chat_widget.add_assistant_message(
            "Scheduler script written: " + scheduler_script_path + "\n"
            "Register it with Windows Task Scheduler or cron; setup notes "
            "are at the bottom of the script.")

    def build_fetch_tab(self):
        """Build the Fetch tab: scoped chat on top, manual controls below.

        The chat is scoped to imagery searching: a confirmed search_scenes
        action fills the manual form, expands it, and triggers the existing
        search. The manual controls section is collapsed by default and
        carries the search form (source dropdown, area field, date range
        defaulting to today minus nine days through today minus two days,
        cloud cover spinbox, Search Scenes button), the scrollable results
        list, and the Download Selected button with its progress bar. Search
        and download both run on QThread workers so the QGIS UI never freezes.

        :returns: A QWidget holding the Fetch tab chat and controls.
        :rtype: QWidget
        """
        fetch_tab_widget = QWidget()
        fetch_tab_layout = QVBoxLayout(fetch_tab_widget)

        self.fetch_chat_widget = ChatWidget(scope="fetch")
        self.fetch_chat_widget.message_sent.connect(
            partial(self.on_scoped_message_sent, "fetch"))
        self.fetch_chat_widget.new_chat_requested.connect(
            partial(self.on_scoped_new_chat_requested, "fetch"))
        self.scoped_chat_widgets["fetch"] = self.fetch_chat_widget
        fetch_tab_layout.addWidget(self.fetch_chat_widget, 1)

        self.fetch_manual_toggle_button = QToolButton()
        self.fetch_manual_toggle_button.setObjectName("manualToggle")
        self.fetch_manual_toggle_button.setText("Manual controls")
        self.fetch_manual_toggle_button.setCheckable(True)
        self.fetch_manual_toggle_button.setChecked(False)
        self.fetch_manual_toggle_button.setIcon(
            get_icon("chevron-right", self.tokens["text_secondary"]))
        self.fetch_manual_toggle_button.setIconSize(
            QSize(ICON_SIZE_INLINE, ICON_SIZE_INLINE))
        self.fetch_manual_toggle_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        fetch_tab_layout.addWidget(self.fetch_manual_toggle_button)

        self.fetch_manual_container = QWidget()
        self.fetch_manual_container.setVisible(False)
        self.fetch_manual_toggle_button.toggled.connect(
            partial(self.on_manual_section_toggled,
                    self.fetch_manual_toggle_button,
                    self.fetch_manual_container))
        manual_section_layout = QVBoxLayout(self.fetch_manual_container)
        manual_section_layout.setContentsMargins(0, 0, 0, 0)
        fetch_tab_layout.addWidget(self.fetch_manual_container, 2)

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

        manual_section_layout.addLayout(search_form_layout)

        self.fetch_search_button = QPushButton("Search Scenes")
        self.fetch_search_button.setProperty("buttonStyle", "primary")
        self.fetch_search_button.setIcon(
            get_icon("search", self.tokens["text_on_accent"]))
        self.fetch_search_button.clicked.connect(self.start_scene_search)
        manual_section_layout.addWidget(self.fetch_search_button)

        self.fetch_status_label = QLabel("")
        self.fetch_status_label.setWordWrap(True)
        manual_section_layout.addWidget(self.fetch_status_label)

        results_scroll_area = QScrollArea()
        results_scroll_area.setWidgetResizable(True)
        results_scroll_area.setFrameShape(QScrollArea.Shape.StyledPanel)
        self.fetch_results_container = QWidget()
        self.fetch_results_layout = QVBoxLayout(self.fetch_results_container)
        self.fetch_results_layout.addStretch(1)
        results_scroll_area.setWidget(self.fetch_results_container)
        manual_section_layout.addWidget(results_scroll_area, 1)

        self.fetch_overall_progress_bar = QProgressBar()
        self.fetch_overall_progress_bar.setVisible(False)
        manual_section_layout.addWidget(self.fetch_overall_progress_bar)

        self.fetch_download_button = QPushButton("Download Selected")
        self.fetch_download_button.setProperty("buttonStyle", "primary")
        self.fetch_download_button.setIcon(
            get_icon("download", self.tokens["text_on_accent"]))
        self.fetch_download_button.clicked.connect(self.start_scene_download)
        self.fetch_download_button.setEnabled(False)
        manual_section_layout.addWidget(self.fetch_download_button)

        return fetch_tab_widget

    def set_fetch_status(self, message, is_error):
        """Set the Fetch tab status label text and colour.

        :param message: The status text to display.
        :type message: str
        :param is_error: When true the text is shown in red and also logged.
        :type is_error: bool
        """
        if is_error:
            self.fetch_status_label.setStyleSheet(
                "color: " + self.tokens["error"] + ";")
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
            if self.fetch_chat_search_pending:
                self.fetch_chat_search_pending = False
                self.fetch_chat_widget.add_assistant_message(
                    "No scenes found. Try a wider date range or a higher "
                    "cloud limit.")
            return

        for scene_index, scene in enumerate(found_scenes):
            row_frame = QFrame()
            row_frame.setObjectName("sceneRow")
            row_layout = QVBoxLayout(row_frame)
            row_layout.setContentsMargins(SPACE_MD, SPACE_SM, SPACE_MD, SPACE_SM)
            row_layout.setSpacing(SPACE_XS)

            top_row_layout = QHBoxLayout()
            top_row_layout.setSpacing(SPACE_SM)
            scene_checkbox = QCheckBox()
            top_row_layout.addWidget(scene_checkbox)

            cloud_text = "n/a"
            if scene.get("cloud") is not None:
                cloud_text = str(round(float(scene["cloud"]), 1)) + "%"
            size_text = "unknown size"
            if scene.get("size_mb") is not None:
                size_text = str(round(float(scene["size_mb"]), 1)) + " MB"
            scene_text_layout = QVBoxLayout()
            scene_text_layout.setSpacing(0)
            scene_title_label = QLabel(
                scene.get("date", "no date") + "  |  cloud: " + cloud_text
                + "  |  " + size_text)
            scene_title_label.setObjectName("pipelineName")
            scene_title_label.setWordWrap(True)
            scene_text_layout.addWidget(scene_title_label)
            scene_id_label = QLabel(str(scene.get("id", "")))
            scene_id_label.setProperty("labelStyle", "caption")
            scene_id_label.setWordWrap(True)
            scene_text_layout.addWidget(scene_id_label)
            top_row_layout.addLayout(scene_text_layout, 1)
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
        if self.fetch_chat_search_pending:
            self.fetch_chat_search_pending = False
            self.fetch_chat_widget.add_assistant_message(
                "Found " + str(len(found_scenes))
                + " scenes — select below to download.")

    def on_scene_search_error(self, error_message):
        """Surface a scene search failure in the Fetch status label and Log tab.

        :param error_message: The failure description from the worker.
        :type error_message: str
        """
        self.restore_search_button()
        self.set_fetch_status(error_message, is_error=True)
        if self.fetch_chat_search_pending:
            self.fetch_chat_search_pending = False
            install_guide_callback = None
            if self.is_missing_library_error(error_message):
                install_guide_callback = partial(
                    self.post_dependency_card, self.fetch_chat_widget)
            self.fetch_chat_widget.add_error_message(
                error_message, install_guide_callback=install_guide_callback)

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

    def build_analyze_tab(self):
        """Build the Analyze tab: scoped chat on top, manual controls below.

        The chat is scoped to running analyses: a confirmed run_analysis
        action resolves the target layer (newest raster, name match, or a
        numbered chat choice) and drives the existing analysis flow, with a
        chat bubble summarizing the result stats. The manual controls
        section is collapsed by default. Its input dropdown lists the
        current project's raster layers plus any files added through Browse.
        The analysis dropdown offers NDVI, NDWI, and SAR flood detection,
        with LULC and change detection listed but deferred to a later
        version. After a run the results group shows the statistics and the
        classification group carries the AI suggestion card with Use AI
        Values and Set Manually flows. All heavy work runs on QThread
        workers with progress streamed to the Log tab.

        :returns: A QWidget holding the Analyze tab chat and controls.
        :rtype: QWidget
        """
        analyze_tab_widget = QWidget()
        analyze_tab_layout = QVBoxLayout(analyze_tab_widget)

        self.analyze_chat_widget = ChatWidget(scope="analyze")
        self.analyze_chat_widget.message_sent.connect(
            partial(self.on_scoped_message_sent, "analyze"))
        self.analyze_chat_widget.new_chat_requested.connect(
            partial(self.on_scoped_new_chat_requested, "analyze"))
        self.scoped_chat_widgets["analyze"] = self.analyze_chat_widget
        analyze_tab_layout.addWidget(self.analyze_chat_widget, 1)

        self.analyze_manual_toggle_button = QToolButton()
        self.analyze_manual_toggle_button.setObjectName("manualToggle")
        self.analyze_manual_toggle_button.setText("Manual controls")
        self.analyze_manual_toggle_button.setCheckable(True)
        self.analyze_manual_toggle_button.setChecked(False)
        self.analyze_manual_toggle_button.setIcon(
            get_icon("chevron-right", self.tokens["text_secondary"]))
        self.analyze_manual_toggle_button.setIconSize(
            QSize(ICON_SIZE_INLINE, ICON_SIZE_INLINE))
        self.analyze_manual_toggle_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        analyze_tab_layout.addWidget(self.analyze_manual_toggle_button)

        self.analyze_manual_container = QWidget()
        self.analyze_manual_container.setVisible(False)
        self.analyze_manual_toggle_button.toggled.connect(
            partial(self.on_manual_section_toggled,
                    self.analyze_manual_toggle_button,
                    self.analyze_manual_container))
        manual_section_layout = QVBoxLayout(self.analyze_manual_container)
        manual_section_layout.setContentsMargins(0, 0, 0, 0)
        analyze_tab_layout.addWidget(self.analyze_manual_container, 2)

        input_form_layout = QFormLayout()

        input_row_widget = QWidget()
        input_row_layout = QHBoxLayout(input_row_widget)
        input_row_layout.setContentsMargins(0, 0, 0, 0)
        self.analyze_input_combo = QComboBox()
        input_row_layout.addWidget(self.analyze_input_combo, 1)
        analyze_refresh_button = QToolButton()
        analyze_refresh_button.setIcon(
            get_icon("refresh", self.tokens["text_primary"]))
        analyze_refresh_button.setIconSize(
            QSize(ICON_SIZE_INLINE, ICON_SIZE_INLINE))
        analyze_refresh_button.setToolTip("Re-read the project raster layers")
        analyze_refresh_button.clicked.connect(self.populate_analyze_layer_combos)
        input_row_layout.addWidget(analyze_refresh_button)
        analyze_input_browse_button = QPushButton("Browse...")
        analyze_input_browse_button.setIcon(
            get_icon("folder-open", self.tokens["text_primary"]))
        analyze_input_browse_button.clicked.connect(self.browse_analyze_input)
        input_row_layout.addWidget(analyze_input_browse_button)
        input_form_layout.addRow("Input:", input_row_widget)

        self.analyze_type_combo = QComboBox()
        self.analyze_type_combo.addItems([
            self.analysis_type_ndvi,
            self.analysis_type_ndwi,
            self.analysis_type_flood,
            self.analysis_type_lulc,
            self.analysis_type_change,
        ])
        self.analyze_type_combo.currentTextChanged.connect(
            self.on_analysis_type_changed)
        input_form_layout.addRow("Analysis:", self.analyze_type_combo)

        self.analyze_before_label = QLabel("Before image:")
        before_row_widget = QWidget()
        before_row_layout = QHBoxLayout(before_row_widget)
        before_row_layout.setContentsMargins(0, 0, 0, 0)
        self.analyze_before_combo = QComboBox()
        before_row_layout.addWidget(self.analyze_before_combo, 1)
        analyze_before_browse_button = QPushButton("Browse...")
        analyze_before_browse_button.setIcon(
            get_icon("folder-open", self.tokens["text_primary"]))
        analyze_before_browse_button.clicked.connect(self.browse_analyze_before)
        before_row_layout.addWidget(analyze_before_browse_button)
        self.analyze_before_row = before_row_widget
        input_form_layout.addRow(self.analyze_before_label, before_row_widget)

        manual_section_layout.addLayout(input_form_layout)

        self.analyze_run_button = QPushButton("Run Analysis")
        self.analyze_run_button.setProperty("buttonStyle", "primary")
        self.analyze_run_button.setIcon(
            get_icon("run", self.tokens["text_on_accent"]))
        self.analyze_run_button.clicked.connect(self.run_analysis)
        manual_section_layout.addWidget(self.analyze_run_button)

        self.analyze_status_label = QLabel("")
        self.analyze_status_label.setWordWrap(True)
        manual_section_layout.addWidget(self.analyze_status_label)

        results_scroll_area = QScrollArea()
        results_scroll_area.setWidgetResizable(True)
        results_scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        results_container = QWidget()
        results_container_layout = QVBoxLayout(results_container)
        results_container_layout.setContentsMargins(0, 0, 0, 0)

        self.analyze_results_group = QGroupBox("Analysis result")
        results_group_layout = QVBoxLayout(self.analyze_results_group)
        self.analyze_results_label = QLabel("")
        self.analyze_results_label.setWordWrap(True)
        results_group_layout.addWidget(self.analyze_results_label)
        self.analyze_results_group.setVisible(False)
        results_container_layout.addWidget(self.analyze_results_group)

        self.analyze_classify_group = QGroupBox("Classification")
        classify_group_layout = QVBoxLayout(self.analyze_classify_group)

        self.analyze_suggestion_label = QLabel(
            "Request an AI suggestion or set breakpoints manually.")
        self.analyze_suggestion_label.setWordWrap(True)
        classify_group_layout.addWidget(self.analyze_suggestion_label)

        classify_button_row_layout = QHBoxLayout()
        self.analyze_ai_suggest_button = QPushButton("Get AI Suggestion")
        self.analyze_ai_suggest_button.clicked.connect(self.start_ai_suggestion)
        classify_button_row_layout.addWidget(self.analyze_ai_suggest_button)
        self.analyze_use_ai_button = QPushButton("Use AI Values")
        self.analyze_use_ai_button.setProperty("buttonStyle", "primary")
        self.analyze_use_ai_button.setIcon(
            get_icon("check", self.tokens["text_on_accent"]))
        self.analyze_use_ai_button.clicked.connect(self.use_ai_values)
        self.analyze_use_ai_button.setVisible(False)
        classify_button_row_layout.addWidget(self.analyze_use_ai_button)
        self.analyze_manual_button = QPushButton("Set Manually")
        self.analyze_manual_button.setIcon(
            get_icon("edit", self.tokens["text_primary"]))
        self.analyze_manual_button.clicked.connect(self.enter_manual_mode)
        classify_button_row_layout.addWidget(self.analyze_manual_button)
        classify_button_row_layout.addStretch(1)
        classify_group_layout.addLayout(classify_button_row_layout)

        self.manual_editor_container = QWidget()
        self.manual_editor_layout = QVBoxLayout(self.manual_editor_container)
        self.manual_editor_layout.setContentsMargins(0, 0, 0, 0)
        self.manual_editor_container.setVisible(False)
        classify_group_layout.addWidget(self.manual_editor_container)

        self.analyze_apply_button = QPushButton("Apply Classification")
        self.analyze_apply_button.setProperty("buttonStyle", "primary")
        self.analyze_apply_button.setIcon(
            get_icon("check", self.tokens["text_on_accent"]))
        self.analyze_apply_button.clicked.connect(self.apply_manual_classification)
        self.analyze_apply_button.setVisible(False)
        classify_group_layout.addWidget(self.analyze_apply_button)

        self.analyze_classify_group.setVisible(False)
        results_container_layout.addWidget(self.analyze_classify_group)

        results_container_layout.addStretch(1)
        results_scroll_area.setWidget(results_container)
        manual_section_layout.addWidget(results_scroll_area, 1)

        self.populate_analyze_layer_combos()
        self.on_analysis_type_changed(self.analyze_type_combo.currentText())

        return analyze_tab_widget

    def set_analyze_status(self, message, is_error):
        """Set the Analyze tab status label text and colour.

        :param message: The status text to display.
        :type message: str
        :param is_error: When true the text is shown in red and also logged.
        :type is_error: bool
        """
        if is_error:
            self.analyze_status_label.setStyleSheet(
                "color: " + self.tokens["error"] + ";")
            self.append_log("Error: " + message)
        else:
            self.analyze_status_label.setStyleSheet("")
        self.analyze_status_label.setText(message)

    def populate_analyze_layer_combos(self):
        """Fill the input and before combos with project rasters and browsed files.

        Each item's user data carries the file path the analysis will read.
        The current selections survive repopulation when their paths are
        still present.
        """
        previous_input_path = self.analyze_input_combo.currentData()
        previous_before_path = self.analyze_before_combo.currentData()
        self.analyze_input_combo.clear()
        self.analyze_before_combo.clear()

        for map_layer in QgsProject.instance().mapLayers().values():
            if isinstance(map_layer, QgsRasterLayer):
                source_path = map_layer.source().split("|")[0]
                self.analyze_input_combo.addItem(map_layer.name(), source_path)
                self.analyze_before_combo.addItem(map_layer.name(), source_path)

        for browsed_path in self.analyze_browsed_paths:
            browsed_name = os.path.basename(browsed_path)
            self.analyze_input_combo.addItem(browsed_name, browsed_path)
            self.analyze_before_combo.addItem(browsed_name, browsed_path)

        if previous_input_path is not None:
            previous_index = self.analyze_input_combo.findData(previous_input_path)
            if previous_index >= 0:
                self.analyze_input_combo.setCurrentIndex(previous_index)
        if previous_before_path is not None:
            previous_index = self.analyze_before_combo.findData(previous_before_path)
            if previous_index >= 0:
                self.analyze_before_combo.setCurrentIndex(previous_index)

    def browse_analyze_file(self, target_combo):
        """Open a file dialog and add the chosen file to an analyze combo.

        :param target_combo: The combo the chosen file is added to.
        :type target_combo: QComboBox
        """
        chosen_path, chosen_filter = QFileDialog.getOpenFileName(
            self,
            "Choose a raster or downloaded product",
            self.settings_manager.get_output_save_path(),
            "Rasters and products (*.tif *.tiff *.jp2 *.zip *.tar *.tar.gz "
            "*.tgz);;All files (*.*)")
        if not chosen_path:
            return
        if chosen_path not in self.analyze_browsed_paths:
            self.analyze_browsed_paths.append(chosen_path)
        self.populate_analyze_layer_combos()
        chosen_index = target_combo.findData(chosen_path)
        if chosen_index >= 0:
            target_combo.setCurrentIndex(chosen_index)

    def browse_analyze_input(self):
        """Browse for the main analysis input file."""
        self.browse_analyze_file(self.analyze_input_combo)

    def browse_analyze_before(self):
        """Browse for the flood detection before image file."""
        self.browse_analyze_file(self.analyze_before_combo)

    def on_analysis_type_changed(self, analysis_type_text):
        """React to the analysis dropdown: toggle flood inputs, gate stubs.

        :param analysis_type_text: The selected analysis display name.
        :type analysis_type_text: str
        """
        is_flood = analysis_type_text == self.analysis_type_flood
        self.analyze_before_label.setVisible(is_flood)
        self.analyze_before_row.setVisible(is_flood)

        if analysis_type_text in self.coming_later_analysis_types:
            self.analyze_run_button.setEnabled(False)
            self.set_analyze_status(
                analysis_type_text + " is coming in a later version.",
                is_error=False)
        else:
            self.analyze_run_button.setEnabled(True)
            if self.analyze_status_label.text().endswith("later version."):
                self.set_analyze_status("", is_error=False)

    def analysis_workers_busy(self):
        """Return True when any Analyze tab worker is still running.

        :returns: Whether an analysis, classification, or suggestion worker
            is active.
        :rtype: bool
        """
        for active_worker in (
                self.analysis_worker, self.flood_analysis_worker,
                self.classify_worker, self.flood_mask_worker,
                self.suggestion_worker):
            if active_worker is not None and active_worker.isRunning():
                return True
        return False

    def run_analysis(self):
        """Start the selected analysis on a background worker.

        NDVI and NDWI run through AnalysisWorker on the selected product;
        flood detection runs through FloodAnalysisWorker on the before and
        after pair. Progress streams to the Log tab and the run button is
        disabled until the worker finishes.
        """
        if self.analysis_workers_busy():
            self.set_analyze_status(
                "An analysis step is already running. Please wait.", is_error=True)
            return

        input_path = self.analyze_input_combo.currentData()
        if not input_path:
            self.set_analyze_status(
                "Pick an input layer or browse to a downloaded product first.",
                is_error=True)
            return

        analysis_type_text = self.analyze_type_combo.currentText()
        output_directory = self.settings_manager.get_output_save_path()

        self.analyze_results_group.setVisible(False)
        self.analyze_classify_group.setVisible(False)
        self.analyze_use_ai_button.setVisible(False)
        self.clear_manual_rows()
        self.last_analysis_result = None
        self.last_suggestion = None

        self.analyze_run_button.setEnabled(False)
        self.analyze_run_button.setText("Running...")
        self.set_analyze_status("Running " + analysis_type_text + "...", is_error=False)
        self.append_log("Analysis requested: " + analysis_type_text + " on " + input_path)

        if analysis_type_text == self.analysis_type_flood:
            before_path = self.analyze_before_combo.currentData()
            if not before_path:
                self.restore_analyze_run_button()
                self.set_analyze_status(
                    "Flood detection needs a before image. Pick or browse one.",
                    is_error=True)
                return
            self.flood_analysis_worker = FloodAnalysisWorker(
                self.sar_flood, before_path, input_path, output_directory)
            self.flood_analysis_worker.progress.connect(self.append_log)
            self.flood_analysis_worker.finished.connect(self.on_analysis_ready)
            self.flood_analysis_worker.error.connect(self.on_analysis_error)
            self.flood_analysis_worker.start()
            return

        self.analysis_worker = AnalysisWorker(
            self.analyzer, analysis_type_text.lower(), input_path, output_directory)
        self.analysis_worker.progress.connect(self.append_log)
        self.analysis_worker.finished.connect(self.on_analysis_ready)
        self.analysis_worker.error.connect(self.on_analysis_error)
        self.analysis_worker.start()

    def restore_analyze_run_button(self):
        """Re-enable and relabel the Run Analysis button after a worker run."""
        self.analyze_run_button.setEnabled(True)
        self.analyze_run_button.setText("Run Analysis")

    def on_analysis_ready(self, analysis_result):
        """Show the result stats and classification card for a finished run.

        Index results are loaded into QGIS with their colour ramp; flood runs
        load both dB rasters so the user can inspect them before masking.

        :param analysis_result: The result dict from the analysis worker.
        :type analysis_result: dict
        """
        self.restore_analyze_run_button()
        self.last_analysis_result = analysis_result
        analysis_type = analysis_result["analysis_type"]
        result_stats = analysis_result["stats"]

        if analysis_type == "flood":
            for db_role in ("before_db_path", "after_db_path"):
                db_path = analysis_result[db_role]
                layer_name = os.path.splitext(os.path.basename(db_path))[0]
                try:
                    load_raster(db_path, layer_name)
                    self.append_log("Loaded layer into QGIS: " + layer_name)
                except Exception as load_error:
                    self.append_log(
                        "Could not auto-load " + layer_name + ": " + str(load_error))
            results_text = (
                "Backscatter difference (after - before, dB)\n"
                "mean: " + str(result_stats["difference_mean"])
                + " | min: " + str(result_stats["difference_min"])
                + " | max: " + str(result_stats["difference_max"]) + "\n"
                "5th percentile: " + str(result_stats["percentile_5"])
                + " | 10th: " + str(result_stats["percentile_10"])
                + " | 25th: " + str(result_stats["percentile_25"]) + "\n"
                "Pixels dropping more than 3 dB: "
                + str(result_stats["percent_below_minus_3_db"]) + "%\n"
                "Valid overlap coverage: "
                + str(result_stats["valid_pixel_percent"]) + "%")
        else:
            output_path = analysis_result["output_path"]
            layer_name = os.path.splitext(os.path.basename(output_path))[0]
            try:
                result_layer = load_raster(output_path, layer_name)
                apply_color_ramp(result_layer, analysis_type)
                self.append_log("Loaded styled result layer: " + layer_name)
            except Exception as load_error:
                self.append_log(
                    "Result written but could not auto-load " + layer_name
                    + ": " + str(load_error))
            results_text = (
                analysis_type.upper() + " result: " + output_path + "\n"
                "mean: " + str(result_stats["mean"])
                + " | min: " + str(result_stats["min"])
                + " | max: " + str(result_stats["max"]) + "\n"
                "Pixels above 0.4: " + str(result_stats["percent_above_0_4"])
                + "%\n"
                "Valid pixel coverage: "
                + str(result_stats["valid_pixel_percent"]) + "%")

        self.analyze_results_label.setText(results_text)
        self.analyze_results_group.setVisible(True)
        self.analyze_suggestion_label.setText(
            "Request an AI suggestion or set breakpoints manually.")
        self.analyze_classify_group.setVisible(True)
        self.set_analyze_status(
            "Analysis finished. Review the result, then classify it.",
            is_error=False)
        self.append_log("Analysis finished: " + analysis_type + " | " + str(result_stats))
        if self.analyze_chat_run_pending:
            self.analyze_chat_run_pending = False
            self.analyze_chat_widget.add_assistant_message(
                "Analysis finished.\n" + results_text
                + "\nClassify the result from the controls below.")

    def on_analysis_error(self, error_message):
        """Surface an analysis failure in the status label and Log tab.

        :param error_message: The failure description from the worker.
        :type error_message: str
        """
        self.restore_analyze_run_button()
        self.set_analyze_status(error_message, is_error=True)
        if self.analyze_chat_run_pending:
            self.analyze_chat_run_pending = False
            install_guide_callback = None
            if self.is_missing_library_error(error_message):
                install_guide_callback = partial(
                    self.post_dependency_card, self.analyze_chat_widget)
            self.analyze_chat_widget.add_error_message(
                error_message, install_guide_callback=install_guide_callback)

    def start_ai_suggestion(self):
        """Request classification breakpoints from the AI for the last result.

        This is the only network call in the analysis workflow and it only
        runs when the user clicks the button.
        """
        if self.last_analysis_result is None:
            self.set_analyze_status("Run an analysis first.", is_error=True)
            return
        if self.suggestion_worker is not None and self.suggestion_worker.isRunning():
            self.set_analyze_status(
                "A suggestion request is already running. Please wait.",
                is_error=True)
            return

        self.analyze_ai_suggest_button.setEnabled(False)
        self.analyze_ai_suggest_button.setText("Asking AI...")
        self.append_log(
            "AI classification suggestion requested for "
            + self.last_analysis_result["analysis_type"])

        self.suggestion_worker = ClassificationSuggestionWorker(
            self.last_analysis_result["stats"],
            self.last_analysis_result["analysis_type"])
        self.suggestion_worker.log_line.connect(self.append_log)
        self.suggestion_worker.finished.connect(self.on_suggestion_ready)
        self.suggestion_worker.error.connect(self.on_suggestion_error)
        self.suggestion_worker.start()

    def restore_suggest_button(self):
        """Re-enable and relabel the Get AI Suggestion button."""
        self.analyze_ai_suggest_button.setEnabled(True)
        self.analyze_ai_suggest_button.setText("Get AI Suggestion")

    def on_suggestion_ready(self, suggestion_dictionary):
        """Render the AI suggested classes and reveal the Use AI Values button.

        :param suggestion_dictionary: The validated suggestion with classes
            and explanation keys.
        :type suggestion_dictionary: dict
        """
        self.restore_suggest_button()
        self.last_suggestion = suggestion_dictionary

        suggestion_lines = ["AI suggested classes:"]
        previous_threshold = None
        for suggested_class in suggestion_dictionary["classes"]:
            threshold_upper = suggested_class["threshold_upper"]
            if previous_threshold is None:
                range_text = "<= " + str(threshold_upper)
            else:
                range_text = str(previous_threshold) + " to " + str(threshold_upper)
            suggestion_lines.append(
                "  " + range_text + "  :  " + suggested_class["label"])
            previous_threshold = threshold_upper
        explanation_text = suggestion_dictionary.get("explanation", "")
        if explanation_text:
            suggestion_lines.append(explanation_text)

        self.analyze_suggestion_label.setText("\n".join(suggestion_lines))
        self.analyze_use_ai_button.setVisible(True)
        self.append_log("AI suggestion received: " + str(suggestion_dictionary))

    def on_suggestion_error(self, error_message):
        """Surface a suggestion failure in the status label and Log tab.

        :param error_message: The failure description from the worker.
        :type error_message: str
        """
        self.restore_suggest_button()
        self.set_analyze_status(error_message, is_error=True)

    def use_ai_values(self):
        """Apply the AI suggested breakpoints as the classification."""
        if self.last_suggestion is None:
            self.set_analyze_status("No AI suggestion available yet.", is_error=True)
            return
        thresholds = [suggested_class["threshold_upper"]
                      for suggested_class in self.last_suggestion["classes"]]
        labels = [suggested_class["label"]
                  for suggested_class in self.last_suggestion["classes"]]
        self.start_classification(thresholds, labels)

    def clear_manual_rows(self):
        """Remove every manual breakpoint editor row and hide the editor."""
        while self.manual_editor_layout.count() > 0:
            layout_item = self.manual_editor_layout.takeAt(0)
            if layout_item.widget() is not None:
                layout_item.widget().deleteLater()
        self.manual_threshold_spinboxes = []
        self.manual_label_edits = []
        self.manual_editor_container.setVisible(False)
        self.analyze_apply_button.setVisible(False)

    def enter_manual_mode(self):
        """Show editable breakpoint rows seeded from the AI suggestion or defaults."""
        if self.last_analysis_result is None:
            self.set_analyze_status("Run an analysis first.", is_error=True)
            return

        self.clear_manual_rows()
        analysis_type = self.last_analysis_result["analysis_type"]

        if self.last_suggestion is not None:
            seed_breakpoints = [
                (suggested_class["threshold_upper"], suggested_class["label"])
                for suggested_class in self.last_suggestion["classes"]]
        else:
            seed_breakpoints = self.default_breakpoints[analysis_type]

        if analysis_type == "flood":
            spinbox_minimum = -50.0
            spinbox_maximum = 50.0
            spinbox_step = 0.5
        else:
            spinbox_minimum = -1.0
            spinbox_maximum = 1.0
            spinbox_step = 0.05

        for threshold_value, class_label in seed_breakpoints:
            row_widget = QWidget()
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            threshold_spinbox = QDoubleSpinBox()
            threshold_spinbox.setRange(spinbox_minimum, spinbox_maximum)
            threshold_spinbox.setSingleStep(spinbox_step)
            threshold_spinbox.setDecimals(3)
            threshold_spinbox.setValue(float(threshold_value))
            threshold_spinbox.setPrefix("<= ")
            row_layout.addWidget(threshold_spinbox)
            label_edit = QLineEdit(str(class_label))
            row_layout.addWidget(label_edit, 1)
            self.manual_threshold_spinboxes.append(threshold_spinbox)
            self.manual_label_edits.append(label_edit)
            self.manual_editor_layout.addWidget(row_widget)

        self.manual_editor_container.setVisible(True)
        self.analyze_apply_button.setVisible(True)

    def apply_manual_classification(self):
        """Apply the manually edited breakpoints as the classification."""
        thresholds = [threshold_spinbox.value()
                      for threshold_spinbox in self.manual_threshold_spinboxes]
        labels = [label_edit.text().strip() or "class"
                  for label_edit in self.manual_label_edits]
        if thresholds != sorted(thresholds):
            self.set_analyze_status(
                "Breakpoints must be in ascending order.", is_error=True)
            return
        self.start_classification(thresholds, labels)

    def start_classification(self, thresholds, labels):
        """Classify the last analysis result with the chosen breakpoints.

        Index results run through ClassifyWorker; flood results take the first
        threshold as the dB drop and run through FloodMaskWorker.

        :param thresholds: Ascending class upper bound values.
        :type thresholds: list
        :param labels: One label per threshold.
        :type labels: list
        """
        if self.last_analysis_result is None:
            self.set_analyze_status("Run an analysis first.", is_error=True)
            return
        if self.analysis_workers_busy():
            self.set_analyze_status(
                "An analysis step is already running. Please wait.", is_error=True)
            return

        analysis_type = self.last_analysis_result["analysis_type"]
        self.last_applied_labels = labels
        self.append_log(
            "Applying classification (" + analysis_type + "): thresholds "
            + str(thresholds) + " labels " + str(labels))
        self.set_analyze_status("Classifying...", is_error=False)

        if analysis_type == "flood":
            mask_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            mask_output_path = os.path.join(
                self.settings_manager.get_output_save_path(),
                "flood_mask_" + mask_stamp + ".tif")
            self.flood_mask_worker = FloodMaskWorker(
                self.sar_flood,
                self.last_analysis_result["before_db_path"],
                self.last_analysis_result["after_db_path"],
                thresholds[0],
                mask_output_path)
            self.flood_mask_worker.finished.connect(self.on_classification_finished)
            self.flood_mask_worker.error.connect(self.on_classification_error)
            self.flood_mask_worker.start()
            return

        result_path = self.last_analysis_result["output_path"]
        classified_output_path = (
            os.path.splitext(result_path)[0] + "_classified.tif")
        self.classify_worker = ClassifyWorker(
            self.analyzer, result_path, thresholds, labels, classified_output_path)
        self.classify_worker.finished.connect(self.on_classification_finished)
        self.classify_worker.error.connect(self.on_classification_error)
        self.classify_worker.start()

    def on_classification_finished(self, classified_path):
        """Load and style the classified raster, then log the outcome.

        :param classified_path: The classified GeoTIFF written by the worker.
        :type classified_path: str
        """
        analysis_type = "ndvi"
        if self.last_analysis_result is not None:
            analysis_type = self.last_analysis_result["analysis_type"]

        layer_name = os.path.splitext(os.path.basename(classified_path))[0]
        try:
            classified_layer = load_raster(classified_path, layer_name)
            apply_classified_ramp(
                classified_layer, self.last_applied_labels, analysis_type)
            self.append_log("Loaded styled classified layer: " + layer_name)
        except Exception as load_error:
            self.append_log(
                "Classified raster written but could not auto-load "
                + layer_name + ": " + str(load_error))

        self.set_analyze_status(
            "Classification complete: " + classified_path, is_error=False)
        self.append_log("Classification written: " + classified_path)

    def on_classification_error(self, error_message):
        """Surface a classification failure in the status label and Log tab.

        :param error_message: The failure description from the worker.
        :type error_message: str
        """
        self.set_analyze_status(error_message, is_error=True)

    def build_pipeline_tab(self):
        """Build the Pipeline tab: scoped chat on top, pipeline list below.

        The chat is scoped to managing saved pipelines: confirmed actions
        run, view, or delete a pipeline or generate a scheduler script,
        driving the existing methods. Deleting always confirms in chat
        first. The list below stays always visible with Run, View, Edit
        Layout, and Delete buttons per row and a Refresh button, and the
        scheduler script generator sits at the bottom; the user registers
        the script with Windows Task Scheduler or cron, GeoGenie never
        schedules anything itself.

        :returns: A QWidget holding the Pipeline tab chat and controls.
        :rtype: QWidget
        """
        pipeline_tab_widget = QWidget()
        pipeline_tab_layout = QVBoxLayout(pipeline_tab_widget)

        self.pipeline_chat_widget = ChatWidget(scope="pipeline")
        self.pipeline_chat_widget.message_sent.connect(
            partial(self.on_scoped_message_sent, "pipeline"))
        self.pipeline_chat_widget.new_chat_requested.connect(
            partial(self.on_scoped_new_chat_requested, "pipeline"))
        self.scoped_chat_widgets["pipeline"] = self.pipeline_chat_widget
        pipeline_tab_layout.addWidget(self.pipeline_chat_widget, 2)

        list_heading_layout = QHBoxLayout()
        list_heading_label = QLabel("Saved pipelines")
        list_heading_label.setObjectName("pipelineName")
        list_heading_layout.addWidget(list_heading_label)
        list_heading_layout.addStretch(1)
        refresh_button = QToolButton()
        refresh_button.setIcon(
            get_icon("refresh", self.tokens["text_secondary"]))
        refresh_button.setIconSize(QSize(ICON_SIZE_INLINE, ICON_SIZE_INLINE))
        refresh_button.setToolTip("Refresh the saved pipeline list")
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

        self.pipeline_run_status_widget = QWidget()
        pipeline_run_status_layout = QHBoxLayout(self.pipeline_run_status_widget)
        pipeline_run_status_layout.setContentsMargins(0, 0, 0, 0)
        self.pipeline_run_stage_label = QLabel("")
        pipeline_run_status_layout.addWidget(self.pipeline_run_stage_label, 1)
        self.pipeline_run_progress_bar = QProgressBar()
        self.pipeline_run_progress_bar.setMaximumWidth(160)
        pipeline_run_status_layout.addWidget(self.pipeline_run_progress_bar)
        self.pipeline_run_elapsed_label = QLabel("")
        self.pipeline_run_elapsed_label.setProperty("labelStyle", "caption")
        pipeline_run_status_layout.addWidget(self.pipeline_run_elapsed_label)
        self.pipeline_run_status_widget.setVisible(False)
        pipeline_tab_layout.addWidget(self.pipeline_run_status_widget)

        self.pipeline_summary_container = QWidget()
        self.pipeline_summary_layout = QVBoxLayout(self.pipeline_summary_container)
        self.pipeline_summary_layout.setContentsMargins(0, 0, 0, 0)
        pipeline_tab_layout.addWidget(self.pipeline_summary_container)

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
        generate_scheduler_button.setIcon(
            get_icon("schedule", self.tokens["text_primary"]))
        generate_scheduler_button.clicked.connect(self.generate_scheduler_script)
        scheduler_form_layout.addRow(generate_scheduler_button)

        pipeline_tab_layout.addWidget(scheduler_group_box)

        self.on_schedule_type_changed(self.scheduler_schedule_combo.currentText())

        return pipeline_tab_widget

    def build_log_tab(self):
        """Build the Log tab: read-only append-only log, follow toggle, clear button.

        The Follow checkbox (default on) keeps the view auto-scrolled to the
        newest line as output streams in; unticking it lets the user scroll
        back through history while a run keeps logging.

        :returns: A QWidget holding the log view and its controls.
        :rtype: QWidget
        """
        log_tab_widget = QWidget()
        log_tab_layout = QVBoxLayout(log_tab_widget)
        log_tab_layout.setSpacing(SPACE_SM)

        log_controls_layout = QHBoxLayout()
        self.log_follow_checkbox = QCheckBox("Follow")
        self.log_follow_checkbox.setChecked(True)
        self.log_follow_checkbox.setToolTip(
            "Auto-scroll the log to the newest line")
        log_controls_layout.addWidget(self.log_follow_checkbox)
        log_controls_layout.addStretch(1)
        clear_log_button = QPushButton("Clear Log")
        clear_log_button.setIcon(
            get_icon("delete", self.tokens["text_primary"]))
        clear_log_button.clicked.connect(self.clear_log)
        log_controls_layout.addWidget(clear_log_button)
        log_tab_layout.addLayout(log_controls_layout)

        self.log_text_edit = QPlainTextEdit()
        self.log_text_edit.setObjectName("logView")
        self.log_text_edit.setReadOnly(True)
        log_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        log_font.setStyleHint(QFont.StyleHint.Monospace)
        self.log_text_edit.setFont(log_font)
        log_tab_layout.addWidget(self.log_text_edit, 1)

        return log_tab_widget

    def log_line_color(self, message):
        """Pick the display color for a log line by simple keyword detection.

        :param message: The log message without its timestamp.
        :type message: str

        :returns: A hex color, or None for the default log text color.
        :rtype: str
        """
        lowered_message = message.lower()
        for error_keyword in ("error", "failed", "could not", "missing"):
            if error_keyword in lowered_message:
                return self.tokens["error"]
        for warning_keyword in ("warning", "skipped", "cancelled"):
            if warning_keyword in lowered_message:
                return self.tokens["warning"]
        for success_keyword in ("success", "finished", "complete", "saved",
                                "downloaded", "approved", "written", "loaded"):
            if success_keyword in lowered_message:
                return self.tokens["success"]
        return None

    def append_log(self, message):
        """Append a timestamped line to the Log tab.

        The log is append-only. Lines are never removed except when the user
        clicks Clear Log. When the Follow checkbox is ticked the view scrolls
        to keep the newest line visible.

        :param message: The text to log.
        :type message: str
        """
        timestamp_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line_color = self.log_line_color(message)
        escaped_line = html.escape("[" + timestamp_text + "] " + message)
        escaped_line = escaped_line.replace("\n", "<br/>")
        if line_color is None:
            self.log_text_edit.appendHtml(escaped_line)
        else:
            self.log_text_edit.appendHtml(
                '<span style="color:' + line_color + ';">'
                + escaped_line + "</span>")
        if self.log_follow_checkbox.isChecked():
            log_scroll_bar = self.log_text_edit.verticalScrollBar()
            log_scroll_bar.setValue(log_scroll_bar.maximum())

    def clear_log(self):
        """Clear the Log tab. This is the only path that removes log lines."""
        self.log_text_edit.clear()

    def on_plan_approved(self, plan_dictionary):
        """Generate the pipeline for an approved plan and run it from the chat.

        The most recent user chat message is carried into the plan so it
        lands in the context JSON. Before generation the layout template for
        the pipeline is checked: an existing templates/<name>.qpt is reused
        silently, otherwise the LayoutChooser dialog offers AI Auto Layout or
        Manual Setup. Cancelling the chooser still generates the pipeline;
        the layout is simply asked for again later. On success the run starts
        immediately with a live progress bubble in the chat.

        :param plan_dictionary: The approved plan dictionary.
        :type plan_dictionary: dict
        """
        if self.pipeline_run_active:
            self.chat_widget.add_assistant_message(
                "A pipeline is already running. Wait for it to finish, then "
                "approve again.")
            return

        pipeline_name = plan_dictionary.get("pipeline_name", "untitled_pipeline")
        self.append_log("Plan approved: " + str(pipeline_name))

        sanitized_pipeline_name = self.pipeline_manager.sanitize_pipeline_name(
            pipeline_name)
        if self.pipeline_manager.layout_template_exists(sanitized_pipeline_name):
            self.append_log(
                "Using existing layout template: "
                + self.pipeline_manager.layout_template_path(sanitized_pipeline_name))
        else:
            self.ensure_layout_template(sanitized_pipeline_name, plan_dictionary)

        plan_dictionary["original_prompt"] = self.last_user_chat_message
        try:
            pipeline_script_path, context_file_path = (
                self.pipeline_manager.generate_pipeline(plan_dictionary))
        except Exception as generation_error:
            self.append_log(
                "Error: Pipeline generation failed: " + str(generation_error))
            self.chat_widget.add_error_message(
                "Pipeline generation failed: " + str(generation_error))
            return

        approved_card = self.sender()
        if isinstance(approved_card, ApprovalCard):
            approved_card.setEnabled(False)

        self.last_generated_pipeline_name = os.path.splitext(
            os.path.basename(pipeline_script_path))[0]
        self.append_log("Pipeline script written: " + pipeline_script_path)
        self.append_log("Pipeline context written: " + context_file_path)
        self.refresh_pipeline_list()

        self.chat_widget.add_assistant_message(
            "Pipeline " + self.last_generated_pipeline_name
            + " is ready. Starting the run now.")
        self.start_pipeline_run(self.last_generated_pipeline_name, "chat")

    def ensure_layout_template(self, pipeline_name, plan_dictionary):
        """Show the LayoutChooser for a pipeline with no template yet.

        AI Auto Layout runs the generate / preview / regenerate loop on the
        main thread (QgsLayout objects are not thread safe and generation is
        fast). Manual Setup opens the Layout Designer with the save-as
        instructions. Cancel just logs that the layout will be asked for
        again; pipeline generation proceeds either way.

        :param pipeline_name: The sanitized pipeline name (file stem).
        :type pipeline_name: str
        :param plan_dictionary: The approved plan dictionary.
        :type plan_dictionary: dict
        """
        chooser_dialog = LayoutChooser(pipeline_name, self)
        chooser_dialog.exec()

        if chooser_dialog.selected_choice == LayoutChooser.choice_ai:
            self.run_ai_layout_flow(pipeline_name, plan_dictionary)
        elif chooser_dialog.selected_choice == LayoutChooser.choice_manual:
            self.open_manual_layout_setup(pipeline_name)
        else:
            self.append_log(
                "Layout setup cancelled for " + pipeline_name + ". The "
                "layout will be asked for again on the pipeline's first run.")

    def run_ai_layout_flow(self, pipeline_name, plan_dictionary):
        """Generate a layout template with preview approval and regeneration.

        Each Regenerate click increments the variation index so the next
        template alternates the page orientation and title position. The
        loop ends when the user approves the preview or a generation step
        fails.

        :param pipeline_name: The sanitized pipeline name (file stem).
        :type pipeline_name: str
        :param plan_dictionary: The approved plan dictionary.
        :type plan_dictionary: dict
        """
        template_path = self.pipeline_manager.layout_template_path(pipeline_name)
        thumbnail_path = os.path.join(
            tempfile.gettempdir(), pipeline_name + "_layout_preview.png")
        variation_index = 0

        while True:
            try:
                self.layout_generator.generate_layout(
                    plan_dictionary, template_path, variation_index)
                self.layout_generator.render_thumbnail(template_path, thumbnail_path)
            except Exception as layout_error:
                self.show_error("AI layout generation failed: " + str(layout_error))
                return
            self.append_log("Layout template generated: " + template_path)

            preview_dialog = LayoutPreviewDialog(pipeline_name, thumbnail_path, self)
            preview_dialog.exec()
            if preview_dialog.regenerate_requested:
                variation_index = variation_index + 1
                self.append_log("Regenerating the layout with a different arrangement...")
                continue
            self.append_log("Layout template approved: " + template_path)
            return

    def open_manual_layout_setup(self, pipeline_name):
        """Open the Layout Designer for a pipeline's template and watch for it.

        An existing template is loaded into the designer for editing. The
        ManualLayoutSetup helper is kept alive in manual_layout_setups so its
        file watcher survives until the template is saved.

        :param pipeline_name: The sanitized pipeline name (file stem).
        :type pipeline_name: str
        """
        template_path = self.pipeline_manager.layout_template_path(pipeline_name)
        templates_directory = os.path.dirname(template_path)

        manual_setup = ManualLayoutSetup(pipeline_name, templates_directory, self)
        manual_setup.template_saved.connect(self.on_template_saved)
        self.manual_layout_setups[pipeline_name] = manual_setup
        try:
            manual_setup.start()
        except Exception as setup_error:
            self.show_error("Manual layout setup failed: " + str(setup_error))
            return

        self.append_log(
            "Layout Designer opened for " + pipeline_name + ". Arrange the "
            "layout, then use Layout > Save as Template and save to: "
            + template_path)

    def on_template_saved(self, template_path):
        """Log that a manually arranged template landed on disk.

        :param template_path: The .qpt path the watcher detected.
        :type template_path: str
        """
        self.append_log("Template saved: " + template_path)

    def edit_pipeline_layout(self, pipeline_name):
        """Open the manual layout setup for a saved pipeline's template.

        :param pipeline_name: The pipeline name (file stem) from the list row.
        :type pipeline_name: str
        """
        self.append_log("Edit Layout requested for pipeline: " + pipeline_name)
        self.open_manual_layout_setup(pipeline_name)

    def refresh_pipeline_list(self):
        """Rebuild the saved pipeline rows and the scheduler pipeline dropdown."""
        self.pipeline_run_buttons = []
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
            empty_label = QLabel("No saved pipelines yet. Approve a plan in the Chat tab.")
            empty_label.setProperty("labelStyle", "caption")
            empty_label.setWordWrap(True)
            self.pipeline_list_layout.insertWidget(0, empty_label)
            return

        for row_index, pipeline_entry in enumerate(pipeline_entries):
            pipeline_name = pipeline_entry["name"]
            self.scheduler_pipeline_combo.addItem(pipeline_name)

            row_frame = QFrame()
            row_frame.setObjectName("pipelineRow")
            row_layout = QHBoxLayout(row_frame)
            row_layout.setContentsMargins(SPACE_MD, SPACE_SM, SPACE_SM, SPACE_SM)
            row_layout.setSpacing(SPACE_XS)

            created_at_text = str(pipeline_entry.get("created_at", ""))[:19]
            last_run_value = pipeline_entry.get("last_run")
            if last_run_value:
                last_run_text = str(last_run_value)[:19]
                last_run_status = pipeline_entry.get("last_run_status")
                if last_run_status:
                    last_run_text = last_run_text + " (" + str(last_run_status) + ")"
            else:
                last_run_text = "never"
            info_layout = QVBoxLayout()
            info_layout.setSpacing(0)
            name_label = QLabel(pipeline_name)
            name_label.setObjectName("pipelineName")
            name_label.setWordWrap(True)
            info_layout.addWidget(name_label)
            caption_label = QLabel(
                "created: " + created_at_text + " | last run: " + last_run_text)
            caption_label.setProperty("labelStyle", "caption")
            caption_label.setWordWrap(True)
            info_layout.addWidget(caption_label)
            row_layout.addLayout(info_layout, 1)

            action_icon_size = QSize(ICON_SIZE_BUTTON, ICON_SIZE_BUTTON)

            run_button = QToolButton()
            run_button.setIcon(get_icon("run", self.tokens["accent"]))
            run_button.setIconSize(action_icon_size)
            run_button.setToolTip("Run this pipeline")
            run_button.clicked.connect(
                partial(self.start_pipeline_run, pipeline_name, "pipeline"))
            if self.pipeline_run_active:
                run_button.setEnabled(False)
                run_button.setToolTip(self.run_busy_tooltip)
            self.pipeline_run_buttons.append(run_button)
            row_layout.addWidget(run_button)

            view_button = QToolButton()
            view_button.setIcon(get_icon("view", self.tokens["text_secondary"]))
            view_button.setIconSize(action_icon_size)
            view_button.setToolTip("View the generated pipeline code")
            view_button.clicked.connect(partial(self.view_pipeline, pipeline_name))
            row_layout.addWidget(view_button)

            edit_layout_button = QToolButton()
            edit_layout_button.setIcon(
                get_icon("layout", self.tokens["text_secondary"]))
            edit_layout_button.setIconSize(action_icon_size)
            edit_layout_button.setToolTip(
                "Open this pipeline's map layout template in the Layout Designer")
            edit_layout_button.clicked.connect(
                partial(self.edit_pipeline_layout, pipeline_name))
            row_layout.addWidget(edit_layout_button)

            delete_button = QToolButton()
            delete_button.setIcon(get_icon("delete", self.tokens["error"]))
            delete_button.setIconSize(action_icon_size)
            delete_button.setToolTip("Delete this pipeline")
            delete_button.clicked.connect(partial(self.delete_pipeline, pipeline_name))
            row_layout.addWidget(delete_button)

            self.pipeline_list_layout.insertWidget(row_index, row_frame)

        previous_index = self.scheduler_pipeline_combo.findText(previous_selection)
        if previous_index >= 0:
            self.scheduler_pipeline_combo.setCurrentIndex(previous_index)

    def start_pipeline_run(self, pipeline_name, origin_tab="pipeline"):
        """Run a saved pipeline on a background worker, streaming to the Log tab.

        Only one pipeline run is allowed at a time across both tabs; while a
        run is active every Run button is disabled with an explanatory
        tooltip. Chat-originated runs show a live progress bubble in the
        conversation and the dock stays on the Chat tab; Pipeline tab runs
        show the slim status row, switch the dock to the Log tab, and get a
        summary card under the list. Both progress displays start
        indeterminate and switch to percent mode once the pipeline prints its
        first GEOGENIE_PROGRESS marker.

        :param pipeline_name: The pipeline name (file stem) to run.
        :type pipeline_name: str
        :param origin_tab: "chat" when started from an approved chat plan,
            "pipeline" when started from a Pipeline tab row.
        :type origin_tab: str
        """
        if self.pipeline_run_active or (
                self.pipeline_run_worker is not None
                and self.pipeline_run_worker.isRunning()):
            self.show_error(
                "A pipeline is already running. Wait for it to finish.")
            return

        self.pipeline_run_active = True
        self.running_pipeline_name = pipeline_name
        self.run_origin_tab = origin_tab
        self.run_start_time = datetime.now()
        self.run_output_lines = []
        self.set_run_buttons_enabled(False)
        self.clear_summary_container(self.pipeline_summary_layout)
        self.show_run_progress_ui(pipeline_name)
        self.run_elapsed_timer.start()

        self.append_log("Running pipeline: " + pipeline_name)
        if origin_tab == "pipeline":
            self.switch_to_log_tab()

        self.pipeline_run_worker = PipelineRunWorker(
            pipeline_name, pipeline_manager=self.pipeline_manager)
        self.pipeline_run_worker.output_line.connect(self.on_run_output_line)
        self.pipeline_run_worker.progress.connect(self.on_run_progress)
        self.pipeline_run_worker.run_completed.connect(
            partial(self.on_pipeline_run_completed, pipeline_name))
        self.pipeline_run_worker.run_failed.connect(self.on_pipeline_run_failed)
        self.pipeline_run_worker.start()

    def set_run_buttons_enabled(self, run_buttons_enabled):
        """Enable or disable every pipeline Run button across both tabs.

        :param run_buttons_enabled: True to enable, False to disable with the
            "A pipeline is already running" tooltip.
        :type run_buttons_enabled: bool
        """
        if run_buttons_enabled:
            run_tooltip = "Run this pipeline"
        else:
            run_tooltip = self.run_busy_tooltip
        for run_button in self.pipeline_run_buttons:
            run_button.setEnabled(run_buttons_enabled)
            run_button.setToolTip(run_tooltip)

    def show_run_progress_ui(self, pipeline_name):
        """Reset and reveal the run progress display for the originating tab.

        A chat-originated run gets a live progress bubble appended to the
        conversation; a Pipeline tab run reveals the slim status row. Both
        start indeterminate; on_run_progress switches them to percent mode
        when the first marker arrives.

        :param pipeline_name: The pipeline name shown in the starting stage.
        :type pipeline_name: str
        """
        starting_text = "Starting " + pipeline_name + "..."
        self.pipeline_run_stage_label.setText(starting_text)
        self.pipeline_run_elapsed_label.setText("0s")
        self.pipeline_run_progress_bar.setRange(0, 0)
        self.pipeline_run_status_widget.setVisible(
            self.run_origin_tab == "pipeline")

        if self.run_origin_tab == "chat":
            progress_card = QFrame()
            progress_card.setProperty("geogenieCard", True)
            progress_card.setProperty("cardAccent", "accent")
            progress_card_layout = QVBoxLayout(progress_card)
            progress_card_layout.setContentsMargins(
                SPACE_LG, SPACE_LG, SPACE_LG, SPACE_LG)
            progress_card_layout.setSpacing(SPACE_SM)
            stage_row_layout = QHBoxLayout()
            self.chat_run_stage_label = QLabel(starting_text)
            self.chat_run_stage_label.setWordWrap(True)
            stage_row_layout.addWidget(self.chat_run_stage_label, 1)
            self.chat_run_elapsed_label = QLabel("0s")
            self.chat_run_elapsed_label.setProperty("labelStyle", "caption")
            stage_row_layout.addWidget(self.chat_run_elapsed_label)
            progress_card_layout.addLayout(stage_row_layout)
            self.chat_run_progress_bar = QProgressBar()
            self.chat_run_progress_bar.setRange(0, 0)
            progress_card_layout.addWidget(self.chat_run_progress_bar)
            self.chat_run_bubble_row = self.chat_widget.add_widget_bubble(
                progress_card)

    def on_run_output_line(self, output_text):
        """Log a streamed pipeline output line and keep a tail for summaries.

        :param output_text: One line of pipeline output from the worker.
        :type output_text: str
        """
        self.run_output_lines.append(output_text)
        if len(self.run_output_lines) > self.run_output_line_buffer_size:
            del self.run_output_lines[0]
        self.append_log(output_text)

    def on_run_progress(self, percent_value, stage_text):
        """Update the progress bars and stage labels from a parsed marker.

        :param percent_value: The percent complete reported by the pipeline.
        :type percent_value: int
        :param stage_text: The human readable stage description.
        :type stage_text: str
        """
        bounded_percent = max(0, min(100, percent_value))
        self.pipeline_run_progress_bar.setRange(0, 100)
        self.pipeline_run_progress_bar.setValue(bounded_percent)
        self.pipeline_run_stage_label.setText(stage_text)
        if self.chat_run_progress_bar is not None:
            self.chat_run_progress_bar.setRange(0, 100)
            self.chat_run_progress_bar.setValue(bounded_percent)
        if self.chat_run_stage_label is not None:
            self.chat_run_stage_label.setText(stage_text)

    def update_run_elapsed(self):
        """Refresh the elapsed time labels while a pipeline run is active."""
        if self.run_start_time is None:
            return
        elapsed_text = self.current_run_elapsed_text()
        self.pipeline_run_elapsed_label.setText(elapsed_text)
        if self.chat_run_elapsed_label is not None:
            self.chat_run_elapsed_label.setText(elapsed_text)

    def current_run_elapsed_text(self):
        """Return the elapsed time of the current run as display text.

        :returns: The elapsed time formatted as "3m 12s" or "45s".
        :rtype: str
        """
        if self.run_start_time is None:
            return "0s"
        return self.format_elapsed_time(
            (datetime.now() - self.run_start_time).total_seconds())

    def format_elapsed_time(self, elapsed_seconds):
        """Format a duration in seconds as short minutes and seconds text.

        :param elapsed_seconds: The duration in seconds.
        :type elapsed_seconds: float

        :returns: The duration formatted as "3m 12s" or "45s".
        :rtype: str
        """
        total_seconds = int(elapsed_seconds)
        elapsed_minutes = total_seconds // 60
        remainder_seconds = total_seconds % 60
        if elapsed_minutes > 0:
            return str(elapsed_minutes) + "m " + str(remainder_seconds) + "s"
        return str(remainder_seconds) + "s"

    def finish_run_ui(self):
        """Stop the elapsed timer, remove progress displays, re-enable Run buttons.

        A chat run's progress bubble is removed from the conversation; the
        result summary card bubble takes its place.
        """
        self.run_elapsed_timer.stop()
        self.pipeline_run_active = False
        self.pipeline_run_status_widget.setVisible(False)
        if self.chat_run_bubble_row is not None:
            self.chat_run_bubble_row.deleteLater()
        self.chat_run_bubble_row = None
        self.chat_run_stage_label = None
        self.chat_run_progress_bar = None
        self.chat_run_elapsed_label = None
        self.set_run_buttons_enabled(True)

    def clear_summary_container(self, summary_layout):
        """Remove every widget from a result summary container layout.

        :param summary_layout: The summary layout to empty.
        :type summary_layout: QVBoxLayout
        """
        while summary_layout.count() > 0:
            layout_item = summary_layout.takeAt(0)
            if layout_item.widget() is not None:
                layout_item.widget().deleteLater()

    def scan_new_output_files(self):
        """Find output files created or modified during the current run.

        The configured output save path is walked recursively and every file
        whose modification time is at or after the run start is collected.

        :returns: The new output file paths sorted newest first.
        :rtype: list
        """
        output_directory = self.settings_manager.get_output_save_path()
        new_output_entries = []
        if self.run_start_time is None or not os.path.isdir(output_directory):
            return []
        start_timestamp = self.run_start_time.timestamp()
        for walk_root, walk_directories, walk_file_names in os.walk(output_directory):
            for walk_file_name in walk_file_names:
                walk_file_path = os.path.join(walk_root, walk_file_name)
                try:
                    file_modified_time = os.path.getmtime(walk_file_path)
                except OSError:
                    continue
                if file_modified_time >= start_timestamp:
                    new_output_entries.append((file_modified_time, walk_file_path))
        new_output_entries.sort(reverse=True)
        return [output_entry[1] for output_entry in new_output_entries]

    def show_run_summary_card(self, pipeline_name, run_succeeded, elapsed_text,
                              new_output_paths, error_lines):
        """Build the result summary card and place it in the originating tab.

        This is the single summary implementation shared by chat runs and
        Pipeline tab runs: chat runs get the card as a conversation bubble,
        Pipeline tab runs get it under the list. Success shows a green
        bordered card with the elapsed time, the files created during the
        run, and Open Output plus Load in QGIS buttons. Failure shows a red
        bordered card with the last output lines and a View Full Log button.

        :param pipeline_name: The pipeline that was run.
        :type pipeline_name: str
        :param run_succeeded: Whether the run exited with code zero.
        :type run_succeeded: bool
        :param elapsed_text: The formatted total run duration.
        :type elapsed_text: str
        :param new_output_paths: Output files created during the run, newest
            first.
        :type new_output_paths: list
        :param error_lines: The last output lines shown on failure.
        :type error_lines: list
        """
        summary_card = QFrame()
        summary_card.setProperty("geogenieCard", True)
        if run_succeeded:
            summary_card.setProperty("cardAccent", "success")
        else:
            summary_card.setProperty("cardAccent", "error")
        card_layout = QVBoxLayout(summary_card)
        card_layout.setContentsMargins(SPACE_LG, SPACE_LG, SPACE_LG, SPACE_LG)
        card_layout.setSpacing(SPACE_SM)

        title_row_layout = QHBoxLayout()
        title_row_layout.setSpacing(SPACE_SM)
        title_icon_label = QLabel()
        if run_succeeded:
            title_icon_label.setPixmap(
                get_pixmap("check", self.tokens["success"], ICON_SIZE_INLINE))
            title_label = QLabel(
                "Pipeline " + pipeline_name + " finished successfully in "
                + elapsed_text + ".")
        else:
            title_icon_label.setPixmap(
                get_pixmap("error", self.tokens["error"], ICON_SIZE_INLINE))
            title_label = QLabel(
                "Pipeline " + pipeline_name + " failed after "
                + elapsed_text + ".")
        title_row_layout.addWidget(
            title_icon_label, 0, Qt.AlignmentFlag.AlignTop)
        title_label.setObjectName("geogenieCardTitle")
        title_label.setWordWrap(True)
        title_row_layout.addWidget(title_label, 1)
        card_layout.addLayout(title_row_layout)

        if run_succeeded:
            if new_output_paths:
                listed_paths = new_output_paths[:self.run_summary_max_listed_files]
                file_lines = ["New output files:"]
                for output_path in listed_paths:
                    file_lines.append("  " + os.path.basename(output_path))
                if len(new_output_paths) > len(listed_paths):
                    file_lines.append(
                        "  ... and "
                        + str(len(new_output_paths) - len(listed_paths))
                        + " more")
                files_label = QLabel("\n".join(file_lines))
            else:
                files_label = QLabel(
                    "No new files appeared in the output folder during this run.")
            files_label.setWordWrap(True)
            card_layout.addWidget(files_label)

            summary_button_layout = QHBoxLayout()
            summary_button_layout.addStretch(1)
            open_output_button = QPushButton("Open Output")
            open_output_button.setIcon(
                get_icon("folder-open", self.tokens["text_primary"]))
            open_output_button.setToolTip(
                "Open the newest output file, or the output folder when the "
                "run produced no files")
            open_output_button.clicked.connect(
                partial(self.open_run_output, list(new_output_paths)))
            summary_button_layout.addWidget(open_output_button)
            load_outputs_button = QPushButton("Load in QGIS")
            load_outputs_button.setProperty("buttonStyle", "primary")
            load_outputs_button.setIcon(
                get_icon("layout", self.tokens["text_on_accent"]))
            load_outputs_button.setToolTip(
                "Load the run's raster and vector outputs into the project")
            load_outputs_button.clicked.connect(
                partial(self.load_run_outputs, list(new_output_paths)))
            summary_button_layout.addWidget(load_outputs_button)
            card_layout.addLayout(summary_button_layout)
        else:
            if error_lines:
                error_label = QLabel("Last output lines:\n" + "\n".join(error_lines))
            else:
                error_label = QLabel("The run produced no output before failing.")
            error_label.setWordWrap(True)
            card_layout.addWidget(error_label)

            summary_button_layout = QHBoxLayout()
            summary_button_layout.addStretch(1)
            view_log_button = QPushButton("View Full Log")
            view_log_button.setIcon(
                get_icon("view", self.tokens["text_primary"]))
            view_log_button.clicked.connect(self.switch_to_log_tab)
            summary_button_layout.addWidget(view_log_button)
            card_layout.addLayout(summary_button_layout)

        if self.run_origin_tab == "chat":
            self.chat_widget.add_widget_bubble(summary_card)
        else:
            self.pipeline_summary_layout.addWidget(summary_card)

    def switch_to_log_tab(self):
        """Bring the Log tab to the front of the dock."""
        self.tab_widget.setCurrentIndex(self.tab_widget.count() - 1)

    def open_run_output(self, output_paths):
        """Open the newest run output file, or the output folder without one.

        :param output_paths: The run's new output files, newest first.
        :type output_paths: list
        """
        if output_paths:
            target_path = output_paths[0]
        else:
            target_path = self.settings_manager.get_output_save_path()
        try:
            os.startfile(target_path)
            self.append_log("Opened: " + target_path)
        except OSError as open_error:
            self.show_error(
                "Could not open " + target_path + ": " + str(open_error))

    def load_run_outputs(self, output_paths):
        """Load the run's raster and vector output files into QGIS.

        :param output_paths: The run's new output files, newest first.
        :type output_paths: list
        """
        loaded_count = 0
        for output_path in output_paths:
            lowered_path = output_path.lower()
            layer_name = os.path.splitext(os.path.basename(output_path))[0]
            try:
                if lowered_path.endswith(self.loadable_raster_extensions):
                    load_raster(output_path, layer_name)
                elif lowered_path.endswith(self.loadable_vector_extensions):
                    load_vector(output_path, layer_name)
                else:
                    continue
                loaded_count = loaded_count + 1
                self.append_log("Loaded layer into QGIS: " + layer_name)
            except Exception as load_error:
                self.append_log(
                    "Could not load " + layer_name + ": " + str(load_error))
        if loaded_count == 0:
            self.append_log(
                "No loadable raster or vector outputs from this run.")

    def on_pipeline_run_completed(self, pipeline_name, exit_code):
        """Show the result summary for a finished run and refresh the list.

        The pipeline's context JSON last_run and last_run_status fields are
        already updated inside PipelineManager.run_pipeline on both the
        success and failure paths before this handler fires.

        :param pipeline_name: The pipeline that was run.
        :type pipeline_name: str
        :param exit_code: The subprocess exit code.
        :type exit_code: int
        """
        elapsed_text = self.current_run_elapsed_text()
        self.finish_run_ui()
        if exit_code == 0:
            self.append_log("Pipeline " + pipeline_name + " finished: success")
            self.show_run_summary_card(
                pipeline_name, True, elapsed_text,
                self.scan_new_output_files(), [])
        else:
            self.append_log(
                "Pipeline " + pipeline_name + " finished: failed (exit "
                + str(exit_code) + ")")
            self.show_run_summary_card(
                pipeline_name, False, elapsed_text, [],
                self.run_output_lines[-self.run_error_line_count:])
        self.refresh_pipeline_list()

    def on_pipeline_run_failed(self, error_message):
        """Show the failure summary when the run worker raised an exception.

        :param error_message: The failure description from the worker.
        :type error_message: str
        """
        self.run_output_lines.append(error_message)
        elapsed_text = self.current_run_elapsed_text()
        self.finish_run_ui()
        self.show_error("Pipeline run failed: " + error_message)
        self.show_run_summary_card(
            str(self.running_pipeline_name), False, elapsed_text, [],
            self.run_output_lines[-self.run_error_line_count:])
        self.refresh_pipeline_list()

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

        self.perform_pipeline_deletion(pipeline_name)

    def perform_pipeline_deletion(self, pipeline_name):
        """Delete a pipeline's files and refresh the list. Confirmation is
        the caller's responsibility: the list row uses a dialog, the
        pipeline chat a typed yes.

        :param pipeline_name: The pipeline name (file stem) to delete.
        :type pipeline_name: str

        :returns: Whether the deletion succeeded.
        :rtype: bool
        """
        try:
            removed_paths = self.pipeline_manager.delete_pipeline(pipeline_name)
        except OSError as delete_error:
            self.show_error(
                "Could not delete pipeline " + pipeline_name + ": " + str(delete_error))
            return False

        for removed_path in removed_paths:
            self.append_log("Deleted: " + removed_path)
        if self.last_generated_pipeline_name == pipeline_name:
            self.last_generated_pipeline_name = None
        self.refresh_pipeline_list()
        return True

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

    def show_error(self, error_message):
        """Record an error in the Log tab.

        :param error_message: The error text to log.
        :type error_message: str
        """
        self.append_log("Error: " + error_message)

    def open_settings_dialog(self):
        """Open the modal settings dialog parented to this dock panel.

        When the dialog's Replay Setup button was used the chat is cleared
        and the scripted onboarding sequence starts again from the top.
        """
        settings_dialog = SettingsDialog(self)
        settings_dialog.exec()
        if settings_dialog.replay_setup_requested:
            self.append_log("Setup replay requested from Settings.")
            self.settings_manager.set_onboarded(False)
            self.chat_widget.clear_messages()
            self.conversation_messages = []
            self.last_user_chat_message = ""
            self.approval_card = None
            self.tab_widget.setCurrentIndex(0)
            self.start_onboarding()
        elif settings_dialog.check_dependencies_requested:
            self.append_log("Dependency check requested from Settings.")
            self.tab_widget.setCurrentIndex(0)
            self.post_dependency_card(self.chat_widget)

    def closeEvent(self, event):
        """Emit closingPlugin so the host plugin can clean up, then accept."""
        self.closingPlugin.emit()
        event.accept()
