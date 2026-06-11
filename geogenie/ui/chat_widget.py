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
 Renders right-aligned user bubbles (accent gradient) and left-aligned
 assistant bubbles (subtle surface with border) with word wrap, selectable
 text, and a short fade-in on every new bubble. Shows an animated
 three-dot typing indicator while a worker runs, a centered empty state
 (genie-lamp brand mark, headline, clickable example prompt chips) when the
 conversation is empty, and can embed arbitrary widgets (approval card,
 progress card, result summary card) as full-width bubbles. The input row
 is a pill-shaped bar with a circular accent Send button; it grows up to
 four lines, Enter sends and Shift+Enter inserts a newline. The scope
 parameter ("general", "fetch", "analyze", "pipeline") only selects the
 input placeholder text. The widget performs no network calls itself; it
 only emits signals the dock panel acts on. The typing timer only runs
 while the indicator is visible.
"""

from qgis.PyQt.QtCore import QPropertyAnimation, QSize, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QScrollArea,
    QFrame,
    QGraphicsOpacityEffect,
    QLabel,
    QPushButton,
    QTextEdit,
    QToolButton,
)

from .theme import SPACE_MD, SPACE_SM, SPACE_XS, get_active_tokens
from .icons import ICON_SIZE_BRAND, ICON_SIZE_INLINE, get_icon, get_pixmap


class ChatInputEdit(QTextEdit):
    """Multi-line chat input where Enter sends and Shift+Enter adds a newline.

    Focus changes are reported through focus_changed so the surrounding
    pill container can show a focus ring.
    """

    send_requested = pyqtSignal()
    focus_changed = pyqtSignal(bool)

    def keyPressEvent(self, key_event):
        """Emit send_requested on plain Enter, otherwise default behaviour."""
        is_enter_key = key_event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        has_shift = bool(key_event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if is_enter_key and not has_shift:
            self.send_requested.emit()
            return
        super(ChatInputEdit, self).keyPressEvent(key_event)

    def focusInEvent(self, focus_event):
        """Report focus gain for the container focus ring."""
        super(ChatInputEdit, self).focusInEvent(focus_event)
        self.focus_changed.emit(True)

    def focusOutEvent(self, focus_event):
        """Report focus loss for the container focus ring."""
        super(ChatInputEdit, self).focusOutEvent(focus_event)
        self.focus_changed.emit(False)


class ChatWidget(QWidget):
    """Scrollable chat conversation with an input bar and embeddable bubbles.

    User messages render as right-aligned accent gradient bubbles, assistant
    messages as left-aligned surface bubbles, and errors as red-tinted
    bubbles with an optional Retry button. Widgets such as the approval card
    join the flow through add_widget_bubble. The message_sent signal carries
    each sent user message; the new_chat_requested signal fires when the New
    Chat button is clicked, leaving confirmation and clearing to the dock
    panel. All colors come from the dock-level GeoGenie stylesheet via
    object names; this widget sets no stylesheets of its own.
    """

    message_sent = pyqtSignal(str)
    new_chat_requested = pyqtSignal()

    input_max_visible_lines = 4
    typing_animation_interval_ms = 300
    bubble_fade_in_ms = 150
    # Bubble width vs. empty space, as stretch factors (~78% of the viewport).
    bubble_stretch = 78
    bubble_gap_stretch = 22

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

    empty_state_title = "Ask me anything GIS"
    example_prompts = [
        "Weekly NDVI map of Lahore",
        "Flood extent in Sindh from SAR",
        "Download latest Sentinel-2 for Islamabad",
    ]

    def __init__(self, scope="general", parent=None):
        """Build the message area, empty state, typing indicator, and input bar.

        :param scope: One of "general", "fetch", "analyze", or "pipeline".
            Selects the input placeholder text only.
        :type scope: str
        """
        super(ChatWidget, self).__init__(parent)

        self.scope = scope
        self.tokens = get_active_tokens()
        self.bubble_count = 0
        self.typing_indicator_row = None
        self.typing_indicator_label = None
        self.typing_dot_index = 0
        self.typing_timer = QTimer(self)
        self.typing_timer.setInterval(self.typing_animation_interval_ms)
        self.typing_timer.timeout.connect(self.advance_typing_animation)

        widget_layout = QVBoxLayout(self)
        widget_layout.setContentsMargins(0, 0, 0, 0)
        widget_layout.setSpacing(SPACE_SM)

        header_row_layout = QHBoxLayout()
        header_row_layout.setContentsMargins(0, 0, 0, 0)
        header_row_layout.addStretch(1)
        self.new_chat_button = QToolButton()
        self.new_chat_button.setIcon(
            get_icon("new-chat", self.tokens["text_secondary"]))
        self.new_chat_button.setIconSize(QSize(20, 20))
        self.new_chat_button.setToolTip("Start a fresh conversation")
        self.new_chat_button.clicked.connect(self.new_chat_requested.emit)
        header_row_layout.addWidget(self.new_chat_button)
        widget_layout.addLayout(header_row_layout)

        self.empty_state_widget = self.build_empty_state()
        widget_layout.addWidget(self.empty_state_widget, 1)

        self.message_scroll_area = QScrollArea()
        self.message_scroll_area.setWidgetResizable(True)
        self.message_scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        self.message_container = QWidget()
        self.message_layout = QVBoxLayout(self.message_container)
        self.message_layout.setContentsMargins(
            SPACE_XS, SPACE_XS, SPACE_XS, SPACE_XS)
        self.message_layout.setSpacing(SPACE_SM)
        self.message_layout.addStretch(1)
        self.message_scroll_area.setWidget(self.message_container)
        widget_layout.addWidget(self.message_scroll_area, 1)
        self.message_scroll_area.setVisible(False)

        self.input_bar = QFrame()
        self.input_bar.setObjectName("chatInputBar")
        input_bar_layout = QHBoxLayout(self.input_bar)
        input_bar_layout.setContentsMargins(SPACE_MD, 4, 4, 4)
        input_bar_layout.setSpacing(SPACE_SM)

        self.input_edit = ChatInputEdit()
        self.input_edit.setObjectName("chatInput")
        self.input_edit.setPlaceholderText(
            self.scope_input_placeholders.get(
                scope, self.scope_input_placeholders["general"]))
        self.input_edit.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.input_edit.send_requested.connect(self.send_current_message)
        self.input_edit.textChanged.connect(self.adjust_input_height)
        self.input_edit.focus_changed.connect(self.on_input_focus_changed)
        input_bar_layout.addWidget(self.input_edit, 1)

        self.send_button = QPushButton()
        self.send_button.setObjectName("chatSendButton")
        self.send_button.setIcon(
            get_icon("send", self.tokens["text_on_accent"]))
        self.send_button.setIconSize(QSize(ICON_SIZE_INLINE, ICON_SIZE_INLINE))
        self.send_button.setFixedSize(32, 32)
        self.send_button.setToolTip("Send (Enter)")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.clicked.connect(self.send_current_message)
        input_bar_layout.addWidget(
            self.send_button, 0, Qt.AlignmentFlag.AlignBottom)

        widget_layout.addWidget(self.input_bar)

        self.adjust_input_height()

    def build_empty_state(self):
        """Build the centered fresh-chat empty state.

        Genie-lamp brand mark at 48px, the headline, and one clickable chip
        per example prompt that pre-fills the input.

        :returns: The empty state container widget.
        :rtype: QWidget
        """
        empty_state_widget = QWidget()
        empty_state_layout = QVBoxLayout(empty_state_widget)
        empty_state_layout.setSpacing(SPACE_SM)
        empty_state_layout.addStretch(2)

        brand_label = QLabel()
        brand_label.setPixmap(
            get_pixmap("genie-lamp", self.tokens["accent"], ICON_SIZE_BRAND))
        brand_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_state_layout.addWidget(brand_label)

        title_label = QLabel(self.empty_state_title)
        title_label.setObjectName("emptyStateTitle")
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_state_layout.addWidget(title_label)

        for example_prompt in self.example_prompts:
            chip_row_layout = QHBoxLayout()
            chip_row_layout.addStretch(1)
            chip_button = QPushButton(example_prompt)
            chip_button.setObjectName("exampleChip")
            chip_button.setCursor(Qt.CursorShape.PointingHandCursor)
            chip_button.clicked.connect(
                lambda checked=False, prompt_text=example_prompt:
                self.set_input_text(prompt_text))
            chip_row_layout.addWidget(chip_button)
            chip_row_layout.addStretch(1)
            empty_state_layout.addLayout(chip_row_layout)

        empty_state_layout.addStretch(3)
        return empty_state_widget

    def update_empty_state_visibility(self):
        """Show the empty state when no bubbles exist, the messages otherwise."""
        conversation_empty = self.bubble_count == 0
        self.empty_state_widget.setVisible(conversation_empty)
        self.message_scroll_area.setVisible(not conversation_empty)

    def on_input_focus_changed(self, has_focus):
        """Toggle the input bar focus ring via its dynamic property.

        :param has_focus: Whether the input edit now has keyboard focus.
        :type has_focus: bool
        """
        self.input_bar.setProperty("focused", has_focus)
        self.input_bar.style().unpolish(self.input_bar)
        self.input_bar.style().polish(self.input_bar)

    def adjust_input_height(self):
        """Grow the input with its content up to four visible lines."""
        line_height = self.input_edit.fontMetrics().lineSpacing()
        frame_allowance = 10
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

        Used by the example prompt chips and when a scoped tab chat
        redirects a message to the main Chat tab: the message lands in the
        input ready to send, never auto-sent.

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

    def fade_in_bubble(self, row_widget):
        """Fade a freshly inserted bubble row in over ~150ms.

        A QGraphicsOpacityEffect is animated from 0 to 1 and removed once
        the animation finishes so no effect lingers on settled bubbles.

        :param row_widget: The bubble row to animate.
        :type row_widget: QWidget
        """
        opacity_effect = QGraphicsOpacityEffect(row_widget)
        opacity_effect.setOpacity(0.0)
        row_widget.setGraphicsEffect(opacity_effect)
        fade_animation = QPropertyAnimation(
            opacity_effect, b"opacity", row_widget)
        fade_animation.setDuration(self.bubble_fade_in_ms)
        fade_animation.setStartValue(0.0)
        fade_animation.setEndValue(1.0)
        fade_animation.finished.connect(
            lambda: row_widget.setGraphicsEffect(None))
        fade_animation.start(
            QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def insert_bubble_row(self, row_widget):
        """Append a bubble row above the trailing stretch and scroll down.

        :param row_widget: The fully built row widget to append.
        :type row_widget: QWidget
        """
        self.message_layout.insertWidget(self.message_layout.count() - 1, row_widget)
        self.bubble_count = self.bubble_count + 1
        self.update_empty_state_visibility()
        self.fade_in_bubble(row_widget)
        QTimer.singleShot(0, self.scroll_to_bottom)

    def scroll_to_bottom(self):
        """Scroll the message area so the newest bubble is visible."""
        scroll_bar = self.message_scroll_area.verticalScrollBar()
        scroll_bar.setValue(scroll_bar.maximum())

    def build_text_bubble(self, message_text, bubble_object_name):
        """Build a word-wrapped, selectable text bubble label.

        :param message_text: The message to display.
        :type message_text: str
        :param bubble_object_name: The object name the dock stylesheet
            styles: "userBubble" or "assistantBubble".
        :type bubble_object_name: str

        :returns: The bubble label.
        :rtype: QLabel
        """
        bubble_label = QLabel(message_text)
        bubble_label.setObjectName(bubble_object_name)
        bubble_label.setWordWrap(True)
        bubble_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        return bubble_label

    def add_user_message(self, message_text):
        """Append a right-aligned user bubble.

        :param message_text: The user's message.
        :type message_text: str
        """
        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addStretch(self.bubble_gap_stretch)
        row_layout.addWidget(
            self.build_text_bubble(message_text, "userBubble"),
            self.bubble_stretch)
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
            self.build_text_bubble(message_text, "assistantBubble"),
            self.bubble_stretch)
        row_layout.addStretch(self.bubble_gap_stretch)
        self.insert_bubble_row(row_widget)

    def add_checkmark_message(self, message_text):
        """Append a left-aligned completed-step bubble with a check icon.

        :param message_text: The completed step description.
        :type message_text: str
        """
        bubble_frame = QFrame()
        bubble_frame.setObjectName("checkBubble")
        bubble_layout = QHBoxLayout(bubble_frame)
        bubble_layout.setContentsMargins(SPACE_SM + 4, SPACE_SM, SPACE_SM + 4, SPACE_SM)
        bubble_layout.setSpacing(SPACE_SM)
        check_icon_label = QLabel()
        check_icon_label.setPixmap(
            get_pixmap("check", self.tokens["success"], ICON_SIZE_INLINE))
        bubble_layout.addWidget(
            check_icon_label, 0, Qt.AlignmentFlag.AlignTop)
        message_label = QLabel(message_text)
        message_label.setWordWrap(True)
        message_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        bubble_layout.addWidget(message_label, 1)

        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(bubble_frame, self.bubble_stretch)
        row_layout.addStretch(self.bubble_gap_stretch)
        self.insert_bubble_row(row_widget)

    def add_error_message(self, message_text, retry_callback=None,
                          install_guide_callback=None):
        """Append an error-styled assistant bubble with optional action buttons.

        :param message_text: The user-facing error text.
        :type message_text: str
        :param retry_callback: Optional callable wired to a Retry button.
        :type retry_callback: callable
        :param install_guide_callback: Optional callable wired to an Install
            guide button, shown when the failure was a missing library so the
            user can post the dependency card without replaying setup.
        :type install_guide_callback: callable
        """
        bubble_frame = QFrame()
        bubble_frame.setObjectName("errorBubble")
        bubble_layout = QVBoxLayout(bubble_frame)
        bubble_layout.setContentsMargins(
            SPACE_SM + 4, SPACE_SM, SPACE_SM + 4, SPACE_SM)
        bubble_layout.setSpacing(SPACE_SM)

        message_row_layout = QHBoxLayout()
        message_row_layout.setSpacing(SPACE_SM)
        error_icon_label = QLabel()
        error_icon_label.setPixmap(
            get_pixmap("error", self.tokens["error"], ICON_SIZE_INLINE))
        message_row_layout.addWidget(
            error_icon_label, 0, Qt.AlignmentFlag.AlignTop)
        error_label = QLabel(message_text)
        error_label.setWordWrap(True)
        error_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        message_row_layout.addWidget(error_label, 1)
        bubble_layout.addLayout(message_row_layout)

        if retry_callback is not None or install_guide_callback is not None:
            button_row_layout = QHBoxLayout()
            button_row_layout.addStretch(1)
            if install_guide_callback is not None:
                install_guide_button = QPushButton("Install guide")
                install_guide_button.setIcon(
                    get_icon("download", self.tokens["text_primary"]))
                install_guide_button.clicked.connect(install_guide_callback)
                button_row_layout.addWidget(install_guide_button)
            if retry_callback is not None:
                retry_button = QPushButton("Retry")
                retry_button.setIcon(
                    get_icon("refresh", self.tokens["text_primary"]))
                retry_button.clicked.connect(retry_callback)
                button_row_layout.addWidget(retry_button)
            bubble_layout.addLayout(button_row_layout)

        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(bubble_frame, self.bubble_stretch)
        row_layout.addStretch(self.bubble_gap_stretch)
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

    def typing_indicator_html(self):
        """Build the three-dot rich text with the active dot highlighted.

        The "stagger" comes from cycling which dot is bright while the
        other two stay faded, advanced by the typing timer.

        :returns: The rich text for the typing indicator label.
        :rtype: str
        """
        dot_spans = []
        for dot_position in range(3):
            if dot_position == self.typing_dot_index:
                dot_color = self.tokens["accent"]
            else:
                dot_color = self.tokens["text_secondary"]
            dot_spans.append(
                '<span style="color:' + dot_color + ';">&#9679;</span>')
        return "&nbsp;".join(dot_spans)

    def show_typing_indicator(self):
        """Show the animated typing indicator bubble while a worker runs."""
        if self.typing_indicator_row is not None:
            return
        self.typing_dot_index = 0
        self.typing_indicator_label = QLabel(self.typing_indicator_html())
        self.typing_indicator_label.setTextFormat(Qt.TextFormat.RichText)
        indicator_frame = QFrame()
        indicator_frame.setObjectName("typingBubble")
        indicator_layout = QHBoxLayout(indicator_frame)
        indicator_layout.setContentsMargins(SPACE_SM + 4, 6, SPACE_SM + 4, 6)
        indicator_layout.addWidget(self.typing_indicator_label)

        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(indicator_frame)
        row_layout.addStretch(1)
        self.typing_indicator_row = row_widget
        self.insert_bubble_row(row_widget)
        self.typing_timer.start()

    def advance_typing_animation(self):
        """Pulse the typing indicator by advancing the highlighted dot."""
        if self.typing_indicator_label is None:
            return
        self.typing_dot_index = (self.typing_dot_index + 1) % 3
        self.typing_indicator_label.setText(self.typing_indicator_html())

    def hide_typing_indicator(self):
        """Remove the typing indicator bubble and stop its animation."""
        self.typing_timer.stop()
        if self.typing_indicator_row is not None:
            self.message_layout.removeWidget(self.typing_indicator_row)
            self.typing_indicator_row.deleteLater()
            self.bubble_count = max(self.bubble_count - 1, 0)
            self.update_empty_state_visibility()
        self.typing_indicator_row = None
        self.typing_indicator_label = None

    def clear_messages(self):
        """Remove every bubble from the conversation, keeping the input row."""
        self.hide_typing_indicator()
        while self.message_layout.count() > 1:
            layout_item = self.message_layout.takeAt(0)
            if layout_item.widget() is not None:
                layout_item.widget().deleteLater()
        self.bubble_count = 0
        self.update_empty_state_visibility()
