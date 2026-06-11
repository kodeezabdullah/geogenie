# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie ApprovalCard
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 The plan approval card. Renders a parsed plan dictionary as labelled rows,
 lets the user edit the plan inline, and emits the approved plan back to the
 dock. Pipeline generation itself is Phase 3; this widget only confirms intent.
"""

from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QFormLayout,
    QHBoxLayout,
    QFrame,
    QLabel,
    QLineEdit,
    QPushButton,
)

from .theme import SPACE_LG, SPACE_SM, get_active_tokens
from .icons import get_icon


class ApprovalCard(QWidget):
    """Display a parsed plan for review, inline editing, and approval.

    The card is built from a plan dictionary produced by AICore. Each visible
    row maps to one or more plan keys. The Edit Plan button swaps the static
    value labels for editable fields and reveals a Confirm Edits button that
    writes the field values back into the plan. Approve emits the current plan
    dictionary through the approved signal.
    """

    approved = pyqtSignal(dict)

    # Each entry maps a display label to the plan key it edits. List valued
    # keys are shown and edited as comma separated text.
    row_definitions = [
        ("Satellite", "source"),
        ("Area", "area"),
        ("Time intent", "time_intent"),
        ("Offset days", "offset_days"),
        ("Cloud cover max", "cloud_cover_max"),
        ("Analysis", "analysis"),
        ("OSM layers", "osm_layers"),
        ("Export", "export"),
        ("Schedule", "schedule"),
        ("Estimated size (MB)", "estimated_size_mb"),
        ("Estimated time (min)", "estimated_time_min"),
    ]

    list_valued_keys = ["analysis", "osm_layers", "export"]

    def __init__(self, plan_dictionary, parent=None):
        """Build the card from a plan dictionary.

        :param plan_dictionary: The validated plan produced by AICore.
        :type plan_dictionary: dict
        """
        super(ApprovalCard, self).__init__(parent)
        self.plan_dictionary = dict(plan_dictionary)
        self.value_labels = {}
        self.value_edit_fields = {}
        tokens = get_active_tokens()

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)

        card_frame = QFrame()
        card_frame.setProperty("geogenieCard", True)
        card_frame.setProperty("cardAccent", "accent")
        outer_layout.addWidget(card_frame)

        card_layout = QVBoxLayout(card_frame)
        card_layout.setContentsMargins(SPACE_LG, SPACE_LG, SPACE_LG, SPACE_LG)
        card_layout.setSpacing(SPACE_SM)

        pipeline_name = self.plan_dictionary.get("pipeline_name", "untitled_pipeline")
        title_label = QLabel("Proposed plan: " + str(pipeline_name))
        title_label.setObjectName("geogenieCardTitle")
        title_label.setWordWrap(True)
        card_layout.addWidget(title_label)

        self.form_layout = QFormLayout()
        self.form_layout.setHorizontalSpacing(SPACE_LG)
        self.form_layout.setVerticalSpacing(SPACE_SM // 2)

        for row_label, plan_key in self.row_definitions:
            value_label = QLabel(self.format_value_for_display(plan_key))
            value_label.setWordWrap(True)
            self.value_labels[plan_key] = value_label
            field_label = QLabel(row_label)
            field_label.setProperty("labelStyle", "caption")
            self.form_layout.addRow(field_label, value_label)

        card_layout.addLayout(self.form_layout)

        button_row_layout = QHBoxLayout()
        button_row_layout.addStretch(1)

        self.edit_plan_button = QPushButton("Edit Plan")
        self.edit_plan_button.setIcon(get_icon("edit", tokens["text_primary"]))
        self.edit_plan_button.clicked.connect(self.enter_edit_mode)
        button_row_layout.addWidget(self.edit_plan_button)

        self.confirm_edits_button = QPushButton("Confirm Edits")
        self.confirm_edits_button.setIcon(
            get_icon("check", tokens["text_primary"]))
        self.confirm_edits_button.clicked.connect(self.confirm_edits)
        self.confirm_edits_button.setVisible(False)
        button_row_layout.addWidget(self.confirm_edits_button)

        self.approve_button = QPushButton("Approve")
        self.approve_button.setProperty("buttonStyle", "primary")
        self.approve_button.setIcon(
            get_icon("check", tokens["text_on_accent"]))
        self.approve_button.clicked.connect(self.emit_approved)
        button_row_layout.addWidget(self.approve_button)

        card_layout.addLayout(button_row_layout)

    def format_value_for_display(self, plan_key):
        """Return the display string for a plan key.

        List valued keys are joined with commas. Missing keys render as an empty
        string. Everything else is stringified directly.

        :param plan_key: The plan dictionary key to render.
        :type plan_key: str

        :returns: A human readable representation of the value.
        :rtype: str
        """
        plan_value = self.plan_dictionary.get(plan_key, "")
        if plan_key in self.list_valued_keys and isinstance(plan_value, list):
            return ", ".join(str(list_item) for list_item in plan_value)
        return str(plan_value)

    def enter_edit_mode(self):
        """Replace value labels with editable fields and show Confirm Edits."""
        for plan_key in self.value_labels:
            current_text = self.value_labels[plan_key].text()
            edit_field = QLineEdit(current_text)
            self.value_edit_fields[plan_key] = edit_field
            self.form_layout.replaceWidget(self.value_labels[plan_key], edit_field)
            self.value_labels[plan_key].hide()
            edit_field.show()

        self.edit_plan_button.setVisible(False)
        self.confirm_edits_button.setVisible(True)
        self.approve_button.setEnabled(False)

    def confirm_edits(self):
        """Write edited field values back into the plan and restore label view.

        :returns: The updated plan dictionary.
        :rtype: dict
        """
        for plan_key in self.value_edit_fields:
            edited_text = self.value_edit_fields[plan_key].text()
            self.plan_dictionary[plan_key] = self.parse_edited_value(plan_key, edited_text)

        for plan_key in self.value_edit_fields:
            edit_field = self.value_edit_fields[plan_key]
            self.value_labels[plan_key].setText(self.format_value_for_display(plan_key))
            self.form_layout.replaceWidget(edit_field, self.value_labels[plan_key])
            edit_field.deleteLater()
            self.value_labels[plan_key].show()

        self.value_edit_fields = {}

        self.confirm_edits_button.setVisible(False)
        self.edit_plan_button.setVisible(True)
        self.approve_button.setEnabled(True)

        return self.plan_dictionary

    def parse_edited_value(self, plan_key, edited_text):
        """Convert edited field text back into the appropriate value type.

        List valued keys become lists split on commas. Integer valued keys are
        parsed as integers when possible, falling back to the raw text. All
        other keys stay as text.

        :param plan_key: The plan key being written.
        :type plan_key: str
        :param edited_text: The raw text from the edit field.
        :type edited_text: str

        :returns: The typed value to store under the plan key.
        :rtype: object
        """
        if plan_key in self.list_valued_keys:
            split_items = []
            for raw_item in edited_text.split(","):
                stripped_item = raw_item.strip()
                if stripped_item:
                    split_items.append(stripped_item)
            return split_items

        integer_valued_keys = ["offset_days", "cloud_cover_max", "estimated_size_mb", "estimated_time_min"]
        if plan_key in integer_valued_keys:
            try:
                return int(edited_text.strip())
            except ValueError:
                return edited_text.strip()

        return edited_text.strip()

    def emit_approved(self):
        """Emit the current plan dictionary through the approved signal."""
        self.approved.emit(self.plan_dictionary)
