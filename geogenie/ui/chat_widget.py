# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie ChatWidget
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 The conversational chat surface for the Chat tab and the scoped tab chats.
 Renders right-aligned user bubbles and left-aligned assistant bubbles with
 word wrap and selectable text, shows an animated typing indicator while a
 worker runs, and can embed arbitrary widgets (approval card, progress card,
 result summary card) as full-width bubbles in the conversation flow. The
 input row grows up to four lines; Enter sends and Shift+Enter inserts a
 newline. The scope parameter ("general", "fetch", "analyze", "pipeline")
 only selects the input placeholder text; all conversation behaviour is
 identical across scopes. The widget performs no network calls itself; it
 only emits signals the dock panel acts on.
"""

from qgis.PyQt.QtCore import Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QScrollArea,
    QFrame,
    QLabel,
    QPushButton,
    QTextEdit,
)


class ChatInputEdit(QTextEdit):
    """Multi-line chat input where Enter sends and Shift+Enter adds a newline."""

    send_requested = pyqtSignal()

    def keyPressEvent(self, key_event):
        """Emit send_requested on plain Enter, otherwise default behaviour."""
        is_enter_key = key_event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        has_shift = bool(key_event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if is_enter_key and not has_shift:
            self.send_requested.emit()
            return
        super(ChatInputEdit, self).keyPressEvent(key_event)


class ChatWidget(QWidget):
    """Scrollable chat conversation with an input row and embeddable bubbles.

    User messages render as right-aligned blue bubbles, assistant messages as
    left-aligned grey bubbles, and errors as red-tinted assistant bubbles with
    an optional Retry button. Widgets such as the approval card join the flow
    through add_widget_bubble. The message_sent signal carries each sent user
    message; the new_chat_requested signal fires when the New Chat button is
    clicked, leaving confirmation and clearing to the dock panel.
    """

    message_sent = pyqtSignal(str)
    new_chat_requested = pyqtSignal()

    input_max_visible_lines = 4
    typing_animation_interval_ms = 400

    scope_input_placeholders = {
        "general": (
            "Describe your GIS task... (Enter sends, Shift+Enter for a new "
            "line)"),
        "fetch": (
            "Ask for satellite scenes... e.g. Sentinel-2 over Lahore last "
            "week"),
        "analyze": (
            "Ask for an analysis... e.g. NDVI on the newest layer"),
        "pipeline": (
            "Manage saved pipelines... e.g. run the lahore one"),
    }

    user_bubble_style = (
        "background-color: #1565c0; color: white; border-radius: 8px; "
        "padding: 8px;")
    assistant_bubble_style = (
        "background-color: #e8eaed; color: #202124; border-radius: 8px; "
        "padding: 8px;")
    error_bubble_style = (
        "background-color: #fdecea; color: #b71c1c; border: 1px solid "
        "#c62828; border-radius: 8px; padding: 8px;")

    def __init__(self, scope="general", parent=None):
        """Build the message area, typing indicator machinery, and input row.

        :param scope: One of "general", "fetch", "analyze", or "pipeline".
            Selects the input placeholder text only.
        :type scope: str
        """
        super(ChatWidget, self).__init__(parent)

        self.scope = scope
        self.typing_indicator_row = None
        self.typing_indicator_label = None
        self.typing_dot_count = 1
        self.typing_timer = QTimer(self)
        self.typing_timer.setInterval(self.typing_animation_interval_ms)
        self.typing_timer.timeout.connect(self.advance_typing_animation)

        widget_layout = QVBoxLayout(self)
        widget_layout.setContentsMargins(0, 0, 0, 0)

        header_row_layout = QHBoxLayout()
        header_row_layout.addStretch(1)
        self.new_chat_button = QPushButton("New Chat")
        self.new_chat_button.setToolTip("Start a fresh conversation")
        self.new_chat_button.clicked.connect(self.new_chat_requested.emit)
        header_row_layout.addWidget(self.new_chat_button)
        widget_layout.addLayout(header_row_layout)

        self.message_scroll_area = QScrollArea()
        self.message_scroll_area.setWidgetResizable(True)
        self.message_scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        self.message_container = QWidget()
        self.message_layout = QVBoxLayout(self.message_container)
        self.message_layout.setContentsMargins(4, 4, 4, 4)
        self.message_layout.setSpacing(6)
        self.message_layout.addStretch(1)
        self.message_scroll_area.setWidget(self.message_container)
        widget_layout.addWidget(self.message_scroll_area, 1)

        input_row_layout = QHBoxLayout()
        self.input_edit = ChatInputEdit()
        self.input_edit.setPlaceholderText(
            self.scope_input_placeholders.get(
                scope, self.scope_input_placeholders["general"]))
        self.input_edit.send_requested.connect(self.send_current_message)
        self.input_edit.textChanged.connect(self.adjust_input_height)
        input_row_layout.addWidget(self.input_edit, 1)
        self.send_button = QPushButton("Send")
        self.send_button.clicked.connect(self.send_current_message)
        input_row_layout.addWidget(self.send_button)
        widget_layout.addLayout(input_row_layout)

        self.adjust_input_height()

    def adjust_input_height(self):
        """Grow the input with its content up to four visible lines."""
        line_height = self.input_edit.fontMetrics().lineSpacing()
        frame_allowance = 12
        document_height = int(self.input_edit.document().size().height())
        minimum_height = line_height + frame_allowance
        maximum_height = line_height * self.input_max_visible_lines + frame_allowance
        target_height = max(
            minimum_height, min(document_height + frame_allowance, maximum_height))
        self.input_edit.setFixedHeight(target_height)

    def send_current_message(self):
        """Render the typed message as a user bubble and emit message_sent."""
        message_text = self.input_edit.toPlainText().strip()
        if not message_text:
            return
        self.input_edit.clear()
        self.add_user_message(message_text)
        self.message_sent.emit(message_text)

    def set_input_text(self, input_text):
        """Pre-fill the input field without sending, and focus it.

        Used when a scoped tab chat redirects a message to the main Chat
        tab: the message lands in the input ready to send, never auto-sent.

        :param input_text: The text placed in the input field.
        :type input_text: str
        """
        self.input_edit.setPlainText(input_text)
        input_cursor = self.input_edit.textCursor()
        input_cursor.movePosition(input_cursor.MoveOperation.End)
        self.input_edit.setTextCursor(input_cursor)
        self.input_edit.setFocus()

    def set_input_enabled(self, input_enabled):
        """Enable or disable the input field and Send button.

        :param input_enabled: True to allow typing and sending.
        :type input_enabled: bool
        """
        self.input_edit.setEnabled(input_enabled)
        self.send_button.setEnabled(input_enabled)

    def insert_bubble_row(self, row_widget):
        """Append a bubble row above the trailing stretch and scroll down.

        :param row_widget: The fully built row widget to append.
        :type row_widget: QWidget
        """
        self.message_layout.insertWidget(self.message_layout.count() - 1, row_widget)
        QTimer.singleShot(0, self.scroll_to_bottom)

    def scroll_to_bottom(self):
        """Scroll the message area so the newest bubble is visible."""
        scroll_bar = self.message_scroll_area.verticalScrollBar()
        scroll_bar.setValue(scroll_bar.maximum())

    def build_text_bubble(self, message_text, bubble_style):
        """Build a styled, word-wrapped, selectable text bubble label.

        :param message_text: The message to display.
        :type message_text: str
        :param bubble_style: The stylesheet applied to the bubble.
        :type bubble_style: str

        :returns: The bubble label.
        :rtype: QLabel
        """
        bubble_label = QLabel(message_text)
        bubble_label.setWordWrap(True)
        bubble_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        bubble_label.setStyleSheet(bubble_style)
        return bubble_label

    def add_user_message(self, message_text):
        """Append a right-aligned user bubble.

        :param message_text: The user's message.
        :type message_text: str
        """
        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addStretch(1)
        row_layout.addWidget(
            self.build_text_bubble(message_text, self.user_bubble_style), 4)
        self.insert_bubble_row(row_widget)

    def add_assistant_message(self, message_text):
        """Append a left-aligned assistant bubble.

        :param message_text: The assistant's message.
        :type message_text: str
        """
        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(
            self.build_text_bubble(message_text, self.assistant_bubble_style), 4)
        row_layout.addStretch(1)
        self.insert_bubble_row(row_widget)

    def add_checkmark_message(self, message_text):
        """Append a left-aligned completed-step bubble with a checkmark.

        :param message_text: The completed step description.
        :type message_text: str
        """
        self.add_assistant_message("✓ " + message_text)

    def add_error_message(self, message_text, retry_callback=None):
        """Append an error-styled assistant bubble with an optional Retry button.

        :param message_text: The user-facing error text.
        :type message_text: str
        :param retry_callback: Optional callable wired to a Retry button.
        :type retry_callback: callable
        """
        bubble_frame = QFrame()
        bubble_frame.setStyleSheet(self.error_bubble_style)
        bubble_layout = QVBoxLayout(bubble_frame)
        bubble_layout.setContentsMargins(8, 8, 8, 8)
        error_label = QLabel(message_text)
        error_label.setWordWrap(True)
        error_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        error_label.setStyleSheet("border: none; padding: 0px;")
        bubble_layout.addWidget(error_label)
        if retry_callback is not None:
            retry_button_layout = QHBoxLayout()
            retry_button = QPushButton("Retry")
            retry_button.clicked.connect(retry_callback)
            retry_button_layout.addWidget(retry_button)
            retry_button_layout.addStretch(1)
            bubble_layout.addLayout(retry_button_layout)

        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(bubble_frame, 4)
        row_layout.addStretch(1)
        self.insert_bubble_row(row_widget)

    def add_widget_bubble(self, embedded_widget):
        """Append an arbitrary widget as a full-width bubble in the flow.

        Used for the approval card, the live progress card, the result
        summary card, and the onboarding step cards.

        :param embedded_widget: The widget to embed in the conversation.
        :type embedded_widget: QWidget

        :returns: The bubble row holding the widget, so callers can remove it.
        :rtype: QWidget
        """
        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(embedded_widget)
        self.insert_bubble_row(row_widget)
        return row_widget

    def show_typing_indicator(self):
        """Show the animated typing indicator bubble while a worker runs."""
        if self.typing_indicator_row is not None:
            return
        self.typing_dot_count = 1
        self.typing_indicator_label = self.build_text_bubble(
            "•", self.assistant_bubble_style)
        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(self.typing_indicator_label)
        row_layout.addStretch(1)
        self.typing_indicator_row = row_widget
        self.insert_bubble_row(row_widget)
        self.typing_timer.start()

    def advance_typing_animation(self):
        """Cycle the typing indicator between one and three dots."""
        if self.typing_indicator_label is None:
            return
        self.typing_dot_count = self.typing_dot_count % 3 + 1
        self.typing_indicator_label.setText("•" * self.typing_dot_count)

    def hide_typing_indicator(self):
        """Remove the typing indicator bubble and stop its animation."""
        self.typing_timer.stop()
        if self.typing_indicator_row is not None:
            self.message_layout.removeWidget(self.typing_indicator_row)
            self.typing_indicator_row.deleteLater()
        self.typing_indicator_row = None
        self.typing_indicator_label = None

    def clear_messages(self):
        """Remove every bubble from the conversation, keeping the input row."""
        self.hide_typing_indicator()
        while self.message_layout.count() > 1:
            layout_item = self.message_layout.takeAt(0)
            if layout_item.widget() is not None:
                layout_item.widget().deleteLater()
