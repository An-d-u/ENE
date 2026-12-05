"""
기억 관리 다이얼로그
"""
import asyncio
from datetime import datetime
import re

from PyQt6.QtCore import QEvent, QPoint, QSignalBlocker, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QTextLayout
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QComboBox,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QApplication,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..ai.embedding_rebuild import has_embedding_regenerator, regenerate_saved_embeddings
from ..core.i18n import tr as t
from .topic_memory_mindmap import TopicMemoryMindmapPanel


def apply_soft_shadow(widget: QWidget, blur: int = 36, alpha: int = 28) -> None:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, 12)
    effect.setColor(QColor(15, 23, 42, alpha))
    widget.setGraphicsEffect(effect)


class CardFrame(QFrame):
    def __init__(self, object_name: str = "Card", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setFrameShape(QFrame.Shape.NoFrame)
        apply_soft_shadow(self)


class MemoryPreviewLabel(QLabel):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._refresh_callback = None

    def set_refresh_callback(self, callback) -> None:
        self._refresh_callback = callback

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._refresh_callback is not None:
            self._refresh_callback()


class MemoryDialog(QDialog):
    """기억 관리 다이얼로그"""

    tuning_edited = pyqtSignal()

    def __init__(
        self,
        memory_manager,
        bridge=None,
        parent=None,
        embedded: bool = False,
        knowledge_map_manager=None,
        include_topic_memory_tab: bool = True,
    ):
        super().__init__(parent)
        self.memory_manager = memory_manager
        self.bridge = bridge
        self.knowledge_map_manager = (
            knowledge_map_manager
            if knowledge_map_manager is not None
            else getattr(bridge, "knowledge_map_manager", None)
        )
        self._embedded = embedded
        self._bind_settings_text = getattr(parent, "_bind_widget_text", None) if embedded else None
        self._settings_translator = getattr(parent, "_translated_text_format", None) if embedded else None
        self._include_topic_memory_tab = include_topic_memory_tab
        self._theme_defaults = {
            "theme_accent_color": "#0071E3",
            "settings_window_bg_color": "#EEF1F5",
            "settings_card_bg_color": "#FFFFFF",
            "settings_input_bg_color": "#F8FAFC",
        }
        self._theme_values = dict(self._theme_defaults)
        self._drag_active = False
        self._drag_offset = QPoint()
        self._resize_active = False
        self._resize_edge = ""
        self._resize_start_global = QPoint()
        self._resize_start_geometry = self.geometry()
        self._resize_margin = 12
        self._show_only_important = False
        self._sort_descending = True
        self._item_frames: dict[str, QFrame] = {}
        self._detail_labels: dict[str, QLabel] = {}
        self._loading_settings = False
        self._source_filter_value = "all"
        self._type_filter_value = "all"

        self.setWindowTitle(t("memory.window.title"))
        if self._embedded:
            self.resize(1000, 720)
            self.setMinimumSize(0, 0)
            self.setMouseTracking(False)
        else:
            self.resize(1240, 820)
            self.setMinimumSize(980, 700)
            self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setMouseTracking(True)

        self._apply_stylesheet()
        self._setup_ui()
        self._install_no_wheel_handlers()
        self._load_settings()
        self._initial_tuning = self._tuning_values()
        self._load_memories()

    def _install_no_wheel_handlers(self) -> None:
        for widget in self.findChildren(QAbstractSpinBox):
            widget.installEventFilter(self)
        for widget in self.findChildren(QComboBox):
            widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and isinstance(obj, (QAbstractSpinBox, QComboBox)):
            event.ignore()
            return True
        return super().eventFilter(obj, event)

    def retranslate_ui(self) -> None:
        """현재 언어 설정에 맞춰 메모리 관리 UI 문구를 다시 적용한다."""
        t = self._translate
        self.setWindowTitle(t("memory.window.title"))
        for translation_key, label in self._detail_labels.items():
            label.setText(t(translation_key))
        self.search_input.setPlaceholderText(t("memory.search.placeholder"))
        self.important_filter_btn.setText(t("memory.filter.important_only"))
        self.sort_button.setText(self._sort_button_text())
        self.refresh_btn.setText(t("memory.button.refresh"))
        self.rebuild_embeddings_btn.setText(t("memory.button.rebuild_embeddings"))
        if self._embedded:
            self.detail_toggle.setText(t("memory.inspector.title"))
            self.source_filter.setAccessibleName(t("memory.detail.source"))
            self.type_filter.setAccessibleName(t("memory.detail.type"))
        self._update_filter_button_texts()
        self._load_memories()
        if hasattr(self, "tabs"):
            self.tabs.setTabText(0, t("memory.tabs.long_term"))
            self.tabs.setTabText(1, t("memory.tabs.topic_map"))
        if hasattr(self, "topic_memory_panel"):
            self.topic_memory_panel.retranslate_ui()

    def _normalize_theme_color(self, value: str, fallback: str | None = None) -> str:
        match = re.fullmatch(r"#?([0-9A-Fa-f]{6})", str(value or "").strip())
        if not match:
            return fallback or self._theme_defaults["theme_accent_color"]
        return f"#{match.group(1).upper()}"

    def _theme_rgba(self, color_value: str, alpha: float) -> str:
        color = QColor(self._normalize_theme_color(color_value))
        return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha:.3f})"

    def _theme_text_color(self, color_value: str) -> str:
        color = QColor(self._normalize_theme_color(color_value))
        return "#FFFFFF" if color.lightnessF() < 0.62 else "#111827"

    def _theme_muted_text_color(self, color_value: str) -> str:
        color = QColor(self._normalize_theme_color(color_value))
        return "#CBD5E1" if color.lightnessF() < 0.42 else "#6B7280"

    def _theme_border_color(self, color_value: str, alpha: float = 0.14) -> str:
        return self._theme_rgba(self._theme_text_color(color_value), alpha)

    def apply_theme(self, theme_values: dict | None = None) -> None:
        if isinstance(theme_values, dict):
            for key, default_value in self._theme_defaults.items():
                self._theme_values[key] = self._normalize_theme_color(
                    str(theme_values.get(key, default_value)),
                    fallback=default_value,
                )
        self._apply_stylesheet()
        if hasattr(self, "topic_memory_panel") and self.topic_memory_panel is not None:
            self.topic_memory_panel.apply_theme(dict(self._theme_values))

    def _apply_stylesheet(self) -> None:
        accent = self._theme_values["theme_accent_color"]
        settings_window = self._theme_values["settings_window_bg_color"]
        settings_card = self._theme_values["settings_card_bg_color"]
        settings_input = self._theme_values["settings_input_bg_color"]
        primary_text = self._theme_text_color(settings_card)
        muted_text = self._theme_muted_text_color(settings_card)
        body_text = self._theme_muted_text_color(settings_input)
        input_text = self._theme_text_color(settings_input)
        card_border = self._theme_border_color(settings_card, 0.10)
        input_border = self._theme_border_color(settings_input, 0.14)
        window_border = self._theme_border_color(settings_window, 0.10)
        accent_hover = QColor(accent).darker(108).name().upper()
        accent_soft = self._theme_rgba(accent, 0.10)
        accent_border = self._theme_rgba(accent, 0.24)
        selected_bg = self._theme_rgba(accent, 0.08)

        sheet = """
            QDialog { background: __SETTINGS_WINDOW__; color: __PRIMARY_TEXT__; font-family: 'Malgun Gothic', 'Segoe UI Variable', 'Segoe UI', sans-serif; }
            QWidget { background: transparent; }
            QFrame#Surface { background: __SETTINGS_WINDOW__; border: 1px solid __WINDOW_BORDER__; border-radius: 30px; }
            QFrame#TitleBar { background: __SETTINGS_CARD__; border: 1px solid __CARD_BORDER__; border-radius: 22px; }
            QFrame#Card, QFrame#MetricCard, QFrame#ListCard, QFrame#MemoryItem { background: __SETTINGS_CARD__; border: 1px solid __CARD_BORDER__; border-radius: 26px; }
            QFrame#MemoryItem[selected='true'] { border: 1px solid __ACCENT_BORDER__; background: __SELECTED_BG__; }
            QLabel#WindowTitle { color: __PRIMARY_TEXT__; font-size: 18px; font-weight: 700; }
            QLabel#WindowSubtitle { color: __MUTED_TEXT__; font-size: 12px; font-weight: 600; }
            QLabel#CardTitle { color: __PRIMARY_TEXT__; font-size: 18px; font-weight: 700; }
            QLabel#Body { color: __BODY_TEXT__; font-size: 14px; line-height: 1.5; }
            QLabel#MetricValue { color: __PRIMARY_TEXT__; font-size: 24px; font-weight: 700; }
            QLabel#MetricLabel { color: __MUTED_TEXT__; font-size: 12px; font-weight: 600; }
            QLabel#Pill, QLabel#TagPill, QLabel#BluePill, QLabel#MutedPill { border-radius: 14px; padding: 6px 12px; font-size: 12px; font-weight: 600; }
            QLabel#Pill { background: __TEXT_SOFT__; color: __PRIMARY_TEXT__; border: 1px solid __CARD_BORDER__; }
            QLabel#TagPill { background: __SETTINGS_INPUT__; color: __BODY_TEXT__; border: 1px solid __INPUT_BORDER__; }
            QLabel#BluePill { background: __ACCENT_SOFT__; color: __ACCENT__; border: 1px solid __ACCENT_BORDER__; }
            QLabel#MutedPill { background: __SETTINGS_CARD__; color: __MUTED_TEXT__; border: 1px solid __CARD_BORDER__; }
            QLabel#KeyValueLabel { color: __MUTED_TEXT__; font-size: 13px; font-weight: 600; }
            QLabel#KeyValueValue { color: __PRIMARY_TEXT__; font-size: 14px; font-weight: 600; }
            QLineEdit, QSpinBox { min-height: 44px; padding: 0 14px; border-radius: 16px; background: __SETTINGS_INPUT__; border: 1px solid __INPUT_BORDER__; color: __INPUT_TEXT__; font-size: 14px; font-weight: 600; }
            QLineEdit:focus, QSpinBox:focus { border: 1px solid __ACCENT_BORDER__; background: __SETTINGS_INPUT__; }
            QSpinBox::up-button, QSpinBox::down-button { width: 28px; border: none; background: transparent; }
            QPushButton { min-height: 44px; padding: 0 18px; border-radius: 18px; border: 1px solid __CARD_BORDER__; background: __SETTINGS_CARD__; color: __PRIMARY_TEXT__; font-size: 13px; font-weight: 600; }
            QPushButton:hover { background: __SETTINGS_INPUT__; }
            QPushButton[accent='true'] { background: __ACCENT__; color: __ACCENT_TEXT__; border: 1px solid __ACCENT__; }
            QPushButton[accent='true']:hover { background: __ACCENT_HOVER__; }
            QPushButton[ghost='true'] { background: transparent; border: none; min-width: 34px; min-height: 34px; padding: 0; border-radius: 17px; color: __MUTED_TEXT__; }
            QPushButton[ghost='true']:hover { background: __TEXT_SOFT__; }
            QListWidget { border: none; background: transparent; outline: none; }
            QListWidget::item { border: none; padding: 0; margin: 0 0 10px 0; }
            QScrollBar:vertical { width: 10px; background: transparent; margin: 8px 0; }
            QScrollBar::handle:vertical { background: __SCROLLBAR__; border-radius: 5px; min-height: 42px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; background: transparent; border: none; }
            """
        if self._embedded:
            sheet += """
                QDialog, QFrame#Surface { background: transparent; border: none; }
                QFrame#Card, QFrame#ListCard { border-radius: 13px; }
                QFrame#MemoryItem { background: __SETTINGS_INPUT__; border-radius: 8px; }
                QPushButton, QComboBox, QLineEdit, QSpinBox { min-height: 28px; padding: 2px 8px; border-radius: 8px; }
                QLabel#CardTitle { font-size: 15px; }
                QLabel#Body { font-size: 12px; }
            """
        self.setStyleSheet(
            sheet
            .replace("__ACCENT__", accent)
            .replace("__ACCENT_HOVER__", accent_hover)
            .replace("__ACCENT_TEXT__", self._theme_text_color(accent))
            .replace("__ACCENT_SOFT__", accent_soft)
            .replace("__ACCENT_BORDER__", accent_border)
            .replace("__SETTINGS_WINDOW__", settings_window)
            .replace("__SETTINGS_CARD__", settings_card)
            .replace("__SETTINGS_INPUT__", settings_input)
            .replace("__PRIMARY_TEXT__", primary_text)
            .replace("__MUTED_TEXT__", muted_text)
            .replace("__BODY_TEXT__", body_text)
            .replace("__INPUT_TEXT__", input_text)
            .replace("__CARD_BORDER__", card_border)
            .replace("__INPUT_BORDER__", input_border)
            .replace("__WINDOW_BORDER__", window_border)
            .replace("__SELECTED_BG__", selected_bg)
            .replace("__TEXT_SOFT__", self._theme_rgba(primary_text, 0.06))
            .replace("__SCROLLBAR__", self._theme_rgba(muted_text, 0.40))
        )

    def _translate(self, key, **values):
        if self._settings_translator:
            return self._settings_translator(key, key, **values)
        return t(key, **values)

    def _count_text(self, count: int) -> str:
        return self._translate("memory.unit.count", count=f"{count:,}")

    def _item_count_text(self, count: int) -> str:
        return t("memory.unit.items", count=f"{count:,}")

    def _message_count_text(self, count: int) -> str:
        return t("memory.unit.messages", count=f"{count:,}")

    def _sort_button_text(self) -> str:
        return self._translate("memory.sort.newest" if self._sort_descending else "memory.sort.oldest")

    def _profile_has_content(self, profile) -> bool:
        if profile is None:
            return False

        basic_info = getattr(profile, "basic_info", {}) or {}
        if any(value for value in basic_info.values()):
            return True

        preferences = getattr(profile, "preferences", {}) or {}
        if any(preferences.get(key) for key in ("likes", "dislikes")):
            return True

        facts = getattr(profile, "facts", None) or []
        return bool(facts)

    def _ene_profile_has_content(self, profile) -> bool:
        if profile is None:
            return False

        core_profile = getattr(profile, "core_profile", {}) or {}
        for values in core_profile.values():
            if any(str(value or "").strip() for value in (values or [])):
                return True

        facts = getattr(profile, "facts", None) or []
        return bool(facts)

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(
            0 if self._embedded else 18,
            0 if self._embedded else 18,
            0 if self._embedded else 18,
            0 if self._embedded else 18,
        )
        surface = CardFrame("Surface")
        if self._embedded:
            surface.setGraphicsEffect(None)
        root.addWidget(surface)
        layout = QVBoxLayout(surface)
        inset = 0 if self._embedded else 18
        layout.setContentsMargins(inset, inset, inset, inset)
        layout.setSpacing(16)
        if not self._embedded:
            layout.addWidget(self._build_title_bar())

        self.long_term_memory_page = QWidget()
        long_term_layout = QVBoxLayout(self.long_term_memory_page)
        long_term_layout.setContentsMargins(0, 0, 0, 0)
        long_term_layout.setSpacing(16)

        if self._embedded:
            self.collection_title = QLabel(t("settings.memory.tabs.long_term"))
            if self._bind_settings_text:
                self._bind_settings_text(self.collection_title, "settings.memory.tabs.long_term", "장기 기억")
            self.collection_title.setObjectName("CardTitle")
            self.collection_title.setProperty("settingsJumpTitle", True)
            long_term_layout.addWidget(self.collection_title)
            self.memory_totals = QLabel()
            self.memory_totals.setObjectName("Body")
            self.memory_totals.setWordWrap(True)
            long_term_layout.addWidget(self.memory_totals)
        else:
            long_term_layout.addLayout(self._build_stats_row())
        long_term_layout.addWidget(self._build_filter_card())
        if self._embedded:
            long_term_layout.addWidget(self._build_memory_list_card())
            self.memory_list.setMinimumHeight(150)
            long_term_layout.addWidget(self._build_inspector_card())
            long_term_layout.addWidget(self._build_tuning_card())
            for card in self.long_term_memory_page.findChildren(CardFrame):
                card.setGraphicsEffect(None)
        else:
            body_grid = QGridLayout()
            body_grid.setHorizontalSpacing(14)
            body_grid.setVerticalSpacing(14)
            body_grid.addWidget(self._build_memory_list_card(), 0, 0, 2, 2)
            body_grid.addWidget(self._build_inspector_card(), 0, 2)
            body_grid.addWidget(self._build_tuning_card(), 1, 2)
            body_grid.setColumnStretch(0, 1)
            body_grid.setColumnStretch(1, 1)
            body_grid.setColumnStretch(2, 1)
            long_term_layout.addLayout(body_grid, 1)

        if self._include_topic_memory_tab:
            self.tabs = QTabWidget()
            self.topic_memory_panel = TopicMemoryMindmapPanel(self.knowledge_map_manager)
            self.topic_memory_panel.apply_theme(dict(self._theme_values))
            self.tabs.addTab(self.long_term_memory_page, t("memory.tabs.long_term"))
            self.tabs.addTab(self.topic_memory_panel, t("memory.tabs.topic_map"))
            layout.addWidget(self.tabs, 1)
        else:
            layout.addWidget(self.long_term_memory_page, 1)

    def _build_title_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("TitleBar")
        bar.setFixedHeight(68)

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.setSpacing(14)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)

        title = QLabel(t("memory.window.title"))
        title.setObjectName("WindowTitle")
        title_col.addWidget(title)

        subtitle = QLabel(t("memory.window.subtitle"))
        subtitle.setObjectName("WindowSubtitle")
        title_col.addWidget(subtitle)
        layout.addLayout(title_col)

        layout.addStretch()

        close_btn = QPushButton("×")
        close_btn.setProperty("ghost", True)
        close_btn.style().unpolish(close_btn)
        close_btn.style().polish(close_btn)
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn)
        return bar

    def _build_stats_row(self) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)

        self.total_metric = self._metric_card(
            t("memory.metric.total.label"),
            "-",
            t("memory.metric.total.detail"),
        )
        self.important_metric = self._metric_card(
            t("memory.metric.important.label"),
            "-",
            t("memory.metric.important.detail"),
        )
        self.embedding_metric = self._metric_card(
            t("memory.metric.embedding.label"),
            "-",
            t("memory.metric.embedding.detail", count="0"),
        )
        self.threshold_metric = self._metric_card(
            t("memory.metric.threshold.label"),
            "-",
            t("memory.metric.threshold.detail"),
        )

        grid.addWidget(self.total_metric, 0, 0)
        grid.addWidget(self.important_metric, 0, 1)
        grid.addWidget(self.embedding_metric, 0, 2)
        grid.addWidget(self.threshold_metric, 0, 3)
        return grid

    def _build_filter_card(self) -> QWidget:
        t = self._translate
        card = CardFrame("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)

        top = QHBoxLayout()
        top.setSpacing(12)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(t("memory.search.placeholder"))
        self.search_input.textChanged.connect(self._apply_filters)
        top.addWidget(self.search_input, 1)

        self.important_filter_btn = QPushButton(t("memory.filter.important_only"))
        self.important_filter_btn.clicked.connect(self._toggle_important_filter)
        top.addWidget(self.important_filter_btn)

        self.sort_button = QPushButton(self._sort_button_text())
        self.sort_button.setProperty("accent", True)
        self.sort_button.style().unpolish(self.sort_button)
        self.sort_button.style().polish(self.sort_button)
        self.sort_button.clicked.connect(self._toggle_sort_order)
        top.addWidget(self.sort_button)

        self.refresh_btn = QPushButton(t("memory.button.refresh"))
        self.refresh_btn.clicked.connect(self._load_memories)

        self.rebuild_embeddings_btn = QPushButton(t("memory.button.rebuild_embeddings"))
        self.rebuild_embeddings_btn.clicked.connect(self._rebuild_embeddings)
        if not self._embedded:
            top.addWidget(self.refresh_btn)
            top.addWidget(self.rebuild_embeddings_btn)
        layout.addLayout(top)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(10)
        if self._embedded:
            self.source_filter = QComboBox()
            self.type_filter = QComboBox()
            self.source_filter.setAccessibleName(t("memory.detail.source"))
            self.type_filter.setAccessibleName(t("memory.detail.type"))
            for combo in (self.source_filter, self.type_filter):
                combo.currentIndexChanged.connect(self._on_filter_selected)
                filter_row.addWidget(combo)
            filter_row.addWidget(self.refresh_btn)
            filter_row.addWidget(self.rebuild_embeddings_btn)
            layout.addLayout(filter_row)
            return card

        self.source_filter_btn = QPushButton("")
        self.source_filter_btn.clicked.connect(self._cycle_source_filter)
        filter_row.addWidget(self.source_filter_btn)

        self.type_filter_btn = QPushButton("")
        self.type_filter_btn.clicked.connect(self._cycle_type_filter)
        filter_row.addWidget(self.type_filter_btn)

        filter_row.addStretch()
        layout.addLayout(filter_row)

        chip_row = QHBoxLayout()
        chip_row.setSpacing(10)
        chip_row.addWidget(self._pill(t("memory.chip.summary_tags"), "TagPill"))
        chip_row.addWidget(self._pill(t("memory.chip.retrieval_mix"), "TagPill"))
        chip_row.addWidget(self._pill(t("memory.chip.auto_save"), "TagPill"))
        chip_row.addStretch()
        layout.addLayout(chip_row)
        return card

    def _build_memory_list_card(self) -> QWidget:
        card = CardFrame("ListCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        top = QHBoxLayout()
        if not self._embedded:
            top.addWidget(self._pill(t("memory.list.title"), "MutedPill"))
        top.addStretch()

        self.list_hint_label = QLabel(t("memory.list.latest_hint"))
        self.list_hint_label.setObjectName("Body")
        top.addWidget(self.list_hint_label)
        layout.addLayout(top)

        self.memory_list = QListWidget()
        self.memory_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.memory_list.verticalScrollBar().rangeChanged.connect(lambda *_args: self._refresh_memory_item_size_hints())
        self.memory_list.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.memory_list, 1)
        return card

    def _build_inspector_card(self) -> QWidget:
        t = self._translate
        card = CardFrame("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(14)

        if not self._embedded:
            layout.addWidget(self._pill(t("memory.inspector.title"), "BluePill"), alignment=Qt.AlignmentFlag.AlignLeft)

        self.inspector_title = QLabel(t("memory.empty.title"))
        self.inspector_title.setObjectName("CardTitle")
        self.inspector_title.setWordWrap(True)
        layout.addWidget(self.inspector_title)

        self.inspector_body = QLabel(t("memory.empty.body"))
        self.inspector_body.setObjectName("Body")
        self.inspector_body.setWordWrap(True)
        layout.addWidget(self.inspector_body)

        self.inspector_tags_row = QHBoxLayout()
        self.inspector_tags_row.setSpacing(8)
        self.inspector_tags_row.addStretch()
        layout.addLayout(self.inspector_tags_row)

        details = QWidget()
        fields = QVBoxLayout(details)
        fields.setContentsMargins(0, 0, 0, 0)
        if self._embedded:
            self.detail_toggle = QPushButton(t("memory.inspector.title"))
            self.detail_toggle.setCheckable(True)
            self.detail_toggle.toggled.connect(details.setVisible)
            details.hide()
            layout.addWidget(self.detail_toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(details)
        time_row, self.inspector_time_value = self._key_value_row("memory.detail.time")
        fields.addWidget(time_row)
        source_row, self.inspector_source_value = self._key_value_row("memory.detail.source_count")
        fields.addWidget(source_row)
        memory_source_row, self.inspector_memory_source_value = self._key_value_row("memory.detail.source")
        fields.addWidget(memory_source_row)
        memory_type_row, self.inspector_memory_type_value = self._key_value_row("memory.detail.type")
        fields.addWidget(memory_type_row)
        confidence_row, self.inspector_confidence_value = self._key_value_row("memory.detail.confidence")
        fields.addWidget(confidence_row)
        migration_row, self.inspector_migration_value = self._key_value_row("memory.detail.migration")
        fields.addWidget(migration_row)
        entities_row, self.inspector_entities_value = self._key_value_row("memory.detail.entities")
        fields.addWidget(entities_row)
        importance_reason_row, self.inspector_importance_reason_value = self._key_value_row("memory.detail.importance_reason")
        fields.addWidget(importance_reason_row)
        important_row, self.inspector_important_value = self._key_value_row("memory.detail.important")
        fields.addWidget(important_row)
        embedding_row, self.inspector_embedding_value = self._key_value_row("memory.detail.embedding")
        fields.addWidget(embedding_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)

        self.important_btn = QPushButton(t("memory.button.mark_important"))
        self.important_btn.setProperty("accent", True)
        self.important_btn.style().unpolish(self.important_btn)
        self.important_btn.style().polish(self.important_btn)
        self.important_btn.clicked.connect(self._toggle_important)
        self.important_btn.setEnabled(False)
        action_row.addWidget(self.important_btn)

        self.delete_btn = QPushButton(t("memory.button.delete"))
        self.delete_btn.clicked.connect(self._delete_memory)
        self.delete_btn.setEnabled(False)
        action_row.addWidget(self.delete_btn)
        layout.addLayout(action_row)

        layout.addStretch(1)
        return card

    def _build_tuning_card(self) -> QWidget:
        card = CardFrame("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(14)

        title = QLabel(t("memory.tuning.title"))
        if self._bind_settings_text:
            self._bind_settings_text(title, "memory.tuning.title", "기억 검색 설정")
        title.setObjectName("CardTitle")
        title.setProperty("settingsJumpTitle", self._embedded)
        layout.addWidget(title)

        body = QLabel(t("memory.tuning.body"))
        body.setObjectName("Body")
        body.setWordWrap(True)
        layout.addWidget(body)

        self.threshold_spinbox = QSpinBox()
        self.threshold_spinbox.setRange(0, 100)
        self.threshold_spinbox.setValue(10)
        self.threshold_spinbox.setSuffix(t("memory.unit.count_suffix"))
        self.threshold_spinbox.valueChanged.connect(self._on_threshold_changed)
        layout.addWidget(
            self._wrap_setting_row(
                self.threshold_spinbox,
                t("memory.tuning.threshold.title"),
                t("memory.tuning.threshold.body"),
            )
        )

        self.important_spinbox = QSpinBox()
        self.important_spinbox.setRange(0, 20)
        self.important_spinbox.setValue(3)
        self.important_spinbox.setSuffix(t("memory.unit.count_suffix"))
        self.important_spinbox.valueChanged.connect(self._on_memory_setting_changed)
        layout.addWidget(
            self._wrap_setting_row(
                self.important_spinbox,
                t("memory.tuning.important.title"),
                t("memory.tuning.important.body"),
            )
        )

        self.similar_spinbox = QSpinBox()
        self.similar_spinbox.setRange(0, 20)
        self.similar_spinbox.setValue(3)
        self.similar_spinbox.setSuffix(t("memory.unit.count_suffix"))
        self.similar_spinbox.valueChanged.connect(self._on_memory_setting_changed)
        layout.addWidget(
            self._wrap_setting_row(
                self.similar_spinbox,
                t("memory.tuning.similar.title"),
                t("memory.tuning.similar.body"),
            )
        )

        self.recent_spinbox = QSpinBox()
        self.recent_spinbox.setRange(0, 20)
        self.recent_spinbox.setValue(2)
        self.recent_spinbox.setSuffix(t("memory.unit.count_suffix"))
        self.recent_spinbox.valueChanged.connect(self._on_memory_setting_changed)
        layout.addWidget(
            self._wrap_setting_row(
                self.recent_spinbox,
                t("memory.tuning.recent.title"),
                t("memory.tuning.recent.body"),
            )
        )

        self.raw_chunk_spinbox = QSpinBox()
        self.raw_chunk_spinbox.setRange(0, 10)
        self.raw_chunk_spinbox.setValue(2)
        self.raw_chunk_spinbox.setSuffix(t("memory.unit.count_suffix"))
        self.raw_chunk_spinbox.valueChanged.connect(self._on_memory_setting_changed)
        layout.addWidget(
            self._wrap_setting_row(
                self.raw_chunk_spinbox,
                t("memory.tuning.raw_chunks.title"),
                t("memory.tuning.raw_chunks.body"),
            )
        )

        self.similarity_spinbox = QSpinBox()
        self.similarity_spinbox.setRange(1, 100)
        self.similarity_spinbox.setValue(35)
        self.similarity_spinbox.setSuffix(t("memory.unit.percent_suffix"))
        self.similarity_spinbox.valueChanged.connect(self._on_memory_setting_changed)
        layout.addWidget(
            self._wrap_setting_row(
                self.similarity_spinbox,
                t("memory.tuning.similarity.title"),
                t("memory.tuning.similarity.body"),
            )
        )

        note = QLabel(t("memory.tuning.note"))
        note.setObjectName("Body")
        note.setWordWrap(True)
        layout.addWidget(note)

        if not self._embedded:
            profile_actions = QHBoxLayout()
            profile_actions.setSpacing(8)

            self.user_profile_btn = QPushButton(t("memory.profile.button"))
            self.user_profile_btn.clicked.connect(self._show_profile_dialog)
            profile_actions.addWidget(self.user_profile_btn)

            self.ene_profile_btn = QPushButton(t("memory.ene_profile.button"))
            self.ene_profile_btn.clicked.connect(self._show_ene_profile_dialog)
            profile_actions.addWidget(self.ene_profile_btn)

            layout.addLayout(profile_actions)
        layout.addStretch(1)
        return card

    def _metric_card(self, label_text: str, value_text: str, detail_text: str) -> QWidget:
        card = CardFrame("MetricCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(8)

        label = QLabel(label_text)
        label.setObjectName("MetricLabel")
        layout.addWidget(label)

        value = QLabel(value_text)
        value.setObjectName("MetricValue")
        layout.addWidget(value)

        detail = QLabel(detail_text)
        detail.setObjectName("Body")
        detail.setWordWrap(True)
        layout.addWidget(detail)

        card.value_label = value
        card.detail_label = detail
        return card

    def _pill(self, text: str, object_name: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName(object_name)
        return label

    def _key_value_row(self, translation_key: str) -> tuple[QWidget, QLabel]:
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        key = QLabel(self._translate(translation_key))
        self._detail_labels[translation_key] = key
        key.setObjectName("KeyValueLabel")
        layout.addWidget(key)
        layout.addStretch()

        value = QLabel("-")
        value.setObjectName("KeyValueValue")
        layout.addWidget(value)
        return widget, value

    def _wrap_setting_row(self, control: QWidget, title_text: str, body_text: str) -> QWidget:
        card = CardFrame("Card")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(16)

        text_col = QVBoxLayout()
        text_col.setSpacing(4)

        title = QLabel(title_text)
        title.setObjectName("KeyValueValue")
        text_col.addWidget(title)

        body = QLabel(body_text)
        body.setObjectName("Body")
        body.setWordWrap(True)
        text_col.addWidget(body)

        layout.addLayout(text_col, 1)
        layout.addWidget(control)
        return card

    def _load_memories(self):
        selected_id = self._selected_memory_id()
        self.memory_list.clear()
        self._item_frames.clear()

        if not self.memory_manager:
            self._update_stats(0, 0, 0)
            self._update_inspector(None)
            return

        stats = self.memory_manager.get_stats()
        self._update_stats(stats["total"], stats["important"], stats["with_embedding"])

        memories = sorted(
            self.memory_manager.memories,
            key=lambda memory: memory.timestamp,
            reverse=self._sort_descending,
        )

        for memory in memories:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, memory.id)

            widget = self._create_memory_widget(memory)
            item.setSizeHint(widget.sizeHint())
            self.memory_list.addItem(item)
            self.memory_list.setItemWidget(item, widget)
            self._item_frames[memory.id] = widget

        if self._source_filter_value not in self._available_source_filters():
            self._source_filter_value = "all"
        if self._type_filter_value not in self._available_type_filters():
            self._type_filter_value = "all"
        self._update_filter_button_texts()
        self._apply_filters()
        QTimer.singleShot(0, self._refresh_memory_item_size_hints)

        if selected_id:
            self._select_memory_by_id(selected_id)
        elif self.memory_list.count() > 0:
            self._select_first_visible_item()

    def _memory_preview_text(self, memory) -> str:
        text = re.sub(r"\s+", " ", str(memory.summary or "")).strip()
        if not text:
            return t("memory.preview.empty")
        return text

    def _memory_meta_pill(self, text: str, object_name: str, width: int) -> QLabel:
        label = self._pill(text, object_name)
        content_width = label.fontMetrics().horizontalAdvance(text) + 28
        label.setFixedWidth(max(width, content_width))
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        return label

    def _memory_source_label(self, source: str | None) -> str:
        normalized = str(source or "").strip().lower() or "legacy"
        translated = t(f"memory.value.source.{normalized}")
        if translated != f"memory.value.source.{normalized}":
            return translated
        return self._memory_source_filter_label(normalized)

    def _memory_source_filter_label(self, source: str) -> str:
        translated = self._translate(f"memory.filter.source.{source}")
        return translated if translated != f"memory.filter.source.{source}" else source

    def _memory_type_label(self, memory_type: str | None) -> str:
        normalized = str(memory_type or "").strip().lower() or "general"
        translated = t(f"memory.value.type.{normalized}")
        if translated != f"memory.value.type.{normalized}":
            return translated
        return self._memory_type_filter_label(normalized)

    def _memory_type_filter_label(self, memory_type: str) -> str:
        translated = self._translate(f"memory.filter.type.{memory_type}")
        return translated if translated != f"memory.filter.type.{memory_type}" else memory_type

    def _memory_badge_label(self, category: str, value: str | None, fallback: str) -> str:
        normalized = str(value or "").strip().lower()
        if normalized:
            translated = t(f"memory.badge.{category}.{normalized}")
            if translated != f"memory.badge.{category}.{normalized}":
                return translated
        return fallback

    def _memory_confidence_text(self, confidence_value) -> str:
        try:
            percent = round(max(0.0, min(1.0, float(confidence_value))) * 100)
        except (TypeError, ValueError):
            percent = 50
        return t("memory.value.confidence.percent", percent=str(percent))

    def _memory_migration_text(self, memory) -> str:
        migration_meta = getattr(memory, "migration_meta", {}) or {}
        return (
            t("memory.value.migration.migrated")
            if isinstance(migration_meta, dict) and migration_meta
            else t("memory.value.migration.current")
        )

    def _memory_entities_text(self, memory) -> str:
        entity_names = getattr(memory, "entity_names", None) or []
        normalized = [str(item).strip() for item in entity_names if str(item).strip()]
        if normalized:
            return ", ".join(normalized)
        return t("memory.value.entities.none")

    def _memory_importance_reason_text(self, memory) -> str:
        normalized = str(getattr(memory, "importance_reason", "") or "").strip().lower() or "none"
        translated = t(f"memory.value.importance_reason.{normalized}")
        return translated if translated != f"memory.value.importance_reason.{normalized}" else normalized

    def _available_source_filters(self) -> list[str]:
        values = ["all"]
        if not self.memory_manager:
            return values
        for memory in self.memory_manager.memories:
            normalized = str(getattr(memory, "source", "") or "").strip().lower()
            if normalized and normalized not in values:
                values.append(normalized)
        return values

    def _available_type_filters(self) -> list[str]:
        values = ["all"]
        if not self.memory_manager:
            return values
        for memory in self.memory_manager.memories:
            normalized = str(getattr(memory, "memory_type", "") or "").strip().lower()
            if normalized and normalized not in values:
                values.append(normalized)
        return values

    def _update_filter_button_texts(self) -> None:
        if self._embedded:
            for combo, keys, current, prefix, label in (
                (self.source_filter, self._available_source_filters(), self._source_filter_value,
                 "memory.filter.source.prefix", self._memory_source_filter_label),
                (self.type_filter, self._available_type_filters(), self._type_filter_value,
                 "memory.filter.type.prefix", self._memory_type_filter_label),
            ):
                with QSignalBlocker(combo):
                    combo.clear()
                    for key in keys:
                        combo.addItem(self._translate(prefix, value=label(key)), key)
                    combo.setCurrentIndex(combo.findData(current))
            return
        self.source_filter_btn.setText(
            t("memory.filter.source.prefix", value=self._memory_source_filter_label(self._source_filter_value))
        )
        self.type_filter_btn.setText(
            t("memory.filter.type.prefix", value=self._memory_type_filter_label(self._type_filter_value))
        )

    def _on_filter_selected(self):
        self._source_filter_value = self.source_filter.currentData() or "all"
        self._type_filter_value = self.type_filter.currentData() or "all"
        self._apply_filters()

    def _cycle_filter_value(self, current_value: str, available_values: list[str]) -> str:
        if not available_values:
            return "all"
        try:
            index = available_values.index(current_value)
        except ValueError:
            return available_values[0]
        return available_values[(index + 1) % len(available_values)]

    def _cycle_source_filter(self) -> None:
        self._source_filter_value = self._cycle_filter_value(
            self._source_filter_value,
            self._available_source_filters(),
        )
        self._update_filter_button_texts()
        self._apply_filters()

    def _cycle_type_filter(self) -> None:
        self._type_filter_value = self._cycle_filter_value(
            self._type_filter_value,
            self._available_type_filters(),
        )
        self._update_filter_button_texts()
        self._apply_filters()

    def _refresh_memory_item_size_hints(self) -> None:
        if not hasattr(self, "memory_list"):
            return

        viewport_width = max(0, self.memory_list.viewport().width() - 2)
        if viewport_width <= 0:
            return

        for index in range(self.memory_list.count()):
            item = self.memory_list.item(index)
            widget = self.memory_list.itemWidget(item)
            if widget is None:
                continue

            widget.setFixedWidth(viewport_width)
            widget.layout().activate()
            self._refresh_memory_widget_preview(widget)
            widget.layout().activate()
            height = max(40 if self._embedded else 84, widget.sizeHint().height())
            item.setSizeHint(QSize(viewport_width, height))

    def _elide_memory_preview_to_lines(self, text: str, label: QLabel, max_lines: int = 4) -> str:
        normalized = re.sub(r"\s+", " ", str(text or "")).strip()
        if not normalized:
            return t("memory.preview.empty")

        available_width = max(0, label.contentsRect().width() or label.width())
        if available_width <= 0:
            return normalized

        layout = QTextLayout(normalized, label.font())
        layout.beginLayout()
        line_ranges: list[tuple[int, int]] = []
        while len(line_ranges) < max_lines:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(float(available_width))
            start = line.textStart()
            end = start + line.textLength()
            line_ranges.append((start, end))

        overflow_line = layout.createLine()
        truncated = overflow_line.isValid()
        layout.endLayout()

        if not line_ranges:
            return normalized

        segments = [normalized[start:end].strip() for start, end in line_ranges]
        if truncated:
            last_start, _last_end = line_ranges[-1]
            segments[-1] = label.fontMetrics().elidedText(
                normalized[last_start:].lstrip(),
                Qt.TextElideMode.ElideRight,
                available_width,
            ).rstrip().replace("…", "...")

        return "\n".join(segment for segment in segments if segment)

    def _refresh_memory_widget_preview(self, widget: QWidget) -> None:
        label = getattr(widget, "summary_label", None)
        if label is None:
            return

        source_text = str(label.property("previewSourceText") or "")
        if not source_text:
            return

        lines = 1 if self._embedded else 4
        label.setText(self._elide_memory_preview_to_lines(source_text, label, max_lines=lines))
        label.setFixedHeight(min(label.sizeHint().height(), (label.fontMetrics().lineSpacing() * lines) + 8))
        label.updateGeometry()

    def _create_memory_widget(self, memory):
        card = CardFrame("MemoryItem")
        card.setProperty("selected", "false")
        card.style().unpolish(card)
        card.style().polish(card)

        summary = MemoryPreviewLabel()
        summary.setTextFormat(Qt.TextFormat.PlainText)
        summary.setObjectName("Body")
        summary.setWordWrap(False)
        summary.setProperty("previewSourceText", self._memory_preview_text(memory))
        summary.set_refresh_callback(lambda: self._refresh_memory_widget_preview(card))
        card.summary_label = summary
        if self._embedded:
            card.setGraphicsEffect(None)
            row = QHBoxLayout(card)
            row.setContentsMargins(12, 7, 12, 7)
            row.addWidget(summary, 1)
            date_text = self._format_timestamp(memory.timestamp)
            if memory.is_important:
                date_text += " · " + self._translate("memory.badge.important")
            row.addWidget(QLabel(date_text))
            card.setAccessibleName(self._memory_preview_text(memory))
            self._refresh_memory_widget_preview(card)
            return card
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(9)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self._memory_meta_pill(self._format_timestamp(memory.timestamp), "MutedPill", 116))
        top.addWidget(
            self._memory_meta_pill(
                self._memory_badge_label("source", getattr(memory, "source", None), self._memory_source_label(getattr(memory, "source", None))),
                "TagPill",
                76,
            )
        )
        top.addWidget(
            self._memory_meta_pill(
                self._memory_badge_label("type", getattr(memory, "memory_type", None), self._memory_type_label(getattr(memory, "memory_type", None))),
                "TagPill",
                68,
            )
        )
        if memory.is_important:
            top.addWidget(self._memory_meta_pill(t("memory.badge.important"), "BluePill", 68))
        if memory.embedding:
            top.addWidget(self._memory_meta_pill(t("memory.badge.embedding"), "TagPill", 68))
        top.addStretch()
        layout.addLayout(top)

        layout.addWidget(summary)

        if memory.tags:
            tags_row = QHBoxLayout()
            tags_row.setSpacing(8)
            for tag in memory.tags[:4]:
                tags_row.addWidget(self._pill(f"#{tag}", "TagPill"))
            tags_row.addStretch()
            layout.addLayout(tags_row)
        self._refresh_memory_widget_preview(card)
        return card

    def _update_stats(self, total: int, important: int, with_embedding: int) -> None:
        coverage = f"{round((with_embedding / total) * 100) if total else 0}%"
        if self._embedded:
            self._metrics_text = " · ".join(
                f"{self._translate(key)} {value}" for key, value in (
                    ("memory.metric.total.label", f"{total:,}"), ("memory.metric.important.label", f"{important:,}"),
                    ("memory.metric.embedding.label", coverage),
                )
            )
            self._update_threshold_metric(self.threshold_spinbox.value())
            return
        self.total_metric.value_label.setText(f"{total:,}")
        self.important_metric.value_label.setText(f"{important:,}")
        self.embedding_metric.value_label.setText(coverage)
        self.embedding_metric.detail_label.setText(
            t("memory.metric.embedding.detail", count=f"{with_embedding:,}")
        )
        self.threshold_metric.value_label.setText(self._count_text(self.threshold_spinbox.value()))

    def _selected_memory_id(self) -> str | None:
        item = self.memory_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _select_memory_by_id(self, memory_id: str) -> None:
        for index in range(self.memory_list.count()):
            item = self.memory_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == memory_id and not item.isHidden():
                self.memory_list.setCurrentItem(item)
                return
        self._select_first_visible_item()

    def _select_first_visible_item(self) -> None:
        for index in range(self.memory_list.count()):
            item = self.memory_list.item(index)
            if not item.isHidden():
                self.memory_list.setCurrentItem(item)
                return
        self.memory_list.clearSelection()
        self._on_selection_changed()

    def _get_memory_by_id(self, memory_id: str | None):
        if not memory_id or not self.memory_manager:
            return None
        return next((memory for memory in self.memory_manager.memories if memory.id == memory_id), None)

    def _on_selection_changed(self):
        current_id = self._selected_memory_id()
        for memory_id, frame in self._item_frames.items():
            frame.setProperty("selected", "true" if memory_id == current_id else "false")
            frame.style().unpolish(frame)
            frame.style().polish(frame)

        has_selection = bool(current_id)
        self.important_btn.setEnabled(has_selection)
        self.delete_btn.setEnabled(has_selection)
        self._update_inspector(self._get_memory_by_id(current_id))

    def _update_inspector(self, memory) -> None:
        if memory is None:
            self.inspector_title.setText(t("memory.empty.title"))
            self.inspector_body.setText(t("memory.empty.body"))
            self.inspector_time_value.setText("-")
            self.inspector_source_value.setText("-")
            self.inspector_memory_source_value.setText("-")
            self.inspector_memory_type_value.setText("-")
            self.inspector_confidence_value.setText("-")
            self.inspector_migration_value.setText("-")
            self.inspector_entities_value.setText("-")
            self.inspector_importance_reason_value.setText("-")
            self.inspector_important_value.setText("-")
            self.inspector_embedding_value.setText("-")
            self.important_btn.setText(t("memory.button.mark_important"))
            self._replace_inspector_tags([])
            return

        self.inspector_title.setText((memory.summary or t("memory.summary.empty"))[:60])
        self.inspector_body.setText(memory.summary or "")
        self.inspector_time_value.setText(self._format_timestamp(memory.timestamp))
        self.inspector_source_value.setText(self._message_count_text(len(memory.original_messages)))
        self.inspector_memory_source_value.setText(self._memory_source_label(getattr(memory, "source", None)))
        self.inspector_memory_type_value.setText(self._memory_type_label(getattr(memory, "memory_type", None)))
        self.inspector_confidence_value.setText(self._memory_confidence_text(getattr(memory, "confidence", 0.5)))
        self.inspector_migration_value.setText(self._memory_migration_text(memory))
        self.inspector_entities_value.setText(self._memory_entities_text(memory))
        self.inspector_importance_reason_value.setText(self._memory_importance_reason_text(memory))
        self.inspector_important_value.setText(
            t("memory.value.important.true") if memory.is_important else t("memory.value.important.false")
        )
        self.inspector_embedding_value.setText(
            t("memory.value.embedding.true") if memory.embedding else t("memory.value.embedding.false")
        )
        self.important_btn.setText(
            t("memory.button.unmark_important") if memory.is_important else t("memory.button.mark_important")
        )
        self._replace_inspector_tags(memory.tags)

    def _replace_inspector_tags(self, tags: list[str]) -> None:
        while self.inspector_tags_row.count():
            item = self.inspector_tags_row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for tag in tags[:4]:
            self.inspector_tags_row.addWidget(self._pill(f"#{tag}", "TagPill"))
        self.inspector_tags_row.addStretch()

    def _toggle_important_filter(self) -> None:
        self._show_only_important = not self._show_only_important
        self.important_filter_btn.setProperty("accent", self._show_only_important)
        self.important_filter_btn.style().unpolish(self.important_filter_btn)
        self.important_filter_btn.style().polish(self.important_filter_btn)
        self._apply_filters()

    def _toggle_sort_order(self) -> None:
        self._sort_descending = not self._sort_descending
        self.sort_button.setText(self._sort_button_text())
        self._load_memories()

    def _apply_filters(self) -> None:
        query = self.search_input.text().strip().lower()
        visible_count = 0

        for index in range(self.memory_list.count()):
            item = self.memory_list.item(index)
            memory = self._get_memory_by_id(item.data(Qt.ItemDataRole.UserRole))
            if memory is None:
                item.setHidden(True)
                continue

            matches_query = (
                not query
                or query in (memory.summary or "").lower()
                or any(query in str(tag).lower() for tag in memory.tags)
            )
            matches_flag = (not self._show_only_important) or memory.is_important
            matches_source = (
                self._source_filter_value == "all"
                or str(getattr(memory, "source", "") or "").strip().lower() == self._source_filter_value
            )
            matches_type = (
                self._type_filter_value == "all"
                or str(getattr(memory, "memory_type", "") or "").strip().lower() == self._type_filter_value
            )
            visible = matches_query and matches_flag and matches_source and matches_type
            item.setHidden(not visible)
            if visible:
                visible_count += 1

        self.list_hint_label.setText(t("memory.list.visible_count", count=f"{visible_count:,}"))
        current_item = self.memory_list.currentItem()
        if current_item is None or current_item.isHidden():
            self._select_first_visible_item()

    def _toggle_important(self):
        memory_id = self._selected_memory_id()
        if not memory_id or not self.memory_manager:
            return

        memory = self._get_memory_by_id(memory_id)
        if memory is None:
            return

        self.memory_manager.set_important(memory_id, not memory.is_important)
        self._load_memories()

    def _delete_memory(self):
        memory_id = self._selected_memory_id()
        if not memory_id or not self.memory_manager:
            return

        memory = self._get_memory_by_id(memory_id)
        summary = memory.summary if memory else t("memory.delete.summary_fallback")
        if len(summary) > 60:
            summary = summary[:60] + "..."

        reply = QMessageBox.question(
            self,
            t("memory.delete.title"),
            t("memory.delete.body", summary=summary),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.memory_manager.delete(memory_id)
        self._load_memories()

    def _rebuild_embeddings(self):
        if not self.memory_manager:
            return

        if not (
            has_embedding_regenerator(self.memory_manager)
            or has_embedding_regenerator(self.knowledge_map_manager)
        ):
            QMessageBox.warning(
                self,
                t("memory.embedding.rebuild.unavailable.title"),
                t("memory.embedding.rebuild.unavailable.body"),
            )
            return

        reply = QMessageBox.question(
            self,
            t("memory.embedding.rebuild.confirm.title"),
            t("memory.embedding.rebuild.confirm.body"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.rebuild_embeddings_btn.setEnabled(False)
        try:
            QApplication.processEvents()
            result = asyncio.run(
                regenerate_saved_embeddings(self.memory_manager, self.knowledge_map_manager)
            )
        except Exception as error:
            QMessageBox.warning(
                self,
                t("memory.embedding.rebuild.failed.title"),
                t("memory.embedding.rebuild.failed.body", error=str(error)),
            )
            return
        finally:
            self.rebuild_embeddings_btn.setEnabled(True)

        self._load_memories()
        QMessageBox.information(
            self,
            t("memory.embedding.rebuild.complete.title"),
            t(
                "memory.embedding.rebuild.complete.body",
                updated=result.get("updated", 0),
                failed=result.get("failed", 0),
                skipped=result.get("skipped", 0),
            ),
        )

    def _load_settings(self):
        self._loading_settings = True
        try:
            settings = getattr(self.bridge, "settings", None)
            config = getattr(settings, "config", {})
            threshold = getattr(self.bridge, "summarize_threshold", 10)
            if self._embedded:
                config = {**config, **getattr(self.parent(), "_original_settings", {})}
                threshold = config.get("summarize_threshold", threshold)
            self.threshold_spinbox.setValue(int(threshold))
            self.important_spinbox.setValue(int(config.get("max_important_memories", 3)))
            self.similar_spinbox.setValue(int(config.get("max_similar_memories", 3)))
            self.similarity_spinbox.setValue(round(config.get("min_similarity", 0.35) * 100))
            self.recent_spinbox.setValue(int(config.get("max_recent_memories", 2)))
            self.raw_chunk_spinbox.setValue(int(config.get("max_raw_chunks_in_context", 2)))
        finally:
            self._loading_settings = False

    def _update_threshold_metric(self, value):
        if self._embedded:
            metrics = getattr(self, "_metrics_text", "")
            self.memory_totals.setText(f"{metrics} · {self._translate('memory.metric.threshold.label')} {self._count_text(value)}")
        else:
            self.threshold_metric.value_label.setText(self._count_text(value))

    def _tuning_values(self):
        return {
            "summarize_threshold": self.threshold_spinbox.value(),
            "max_important_memories": self.important_spinbox.value(),
            "max_similar_memories": self.similar_spinbox.value(),
            "min_similarity": self.similarity_spinbox.value() / 100,
            "max_recent_memories": self.recent_spinbox.value(),
            "max_raw_chunks_in_context": self.raw_chunk_spinbox.value(),
        }

    def tuning_changes(self):
        return {key: value for key, value in self._tuning_values().items() if value != self._initial_tuning[key]}

    def _on_threshold_changed(self, value):
        self._update_threshold_metric(value)
        if self._loading_settings:
            return
        if self._embedded:
            self.tuning_edited.emit()
            return
        if self.bridge:
            setter = getattr(self.bridge, "set_summarize_threshold", None)
            if callable(setter):
                setter(value)
            else:
                self.bridge.summarize_threshold = value
            threshold_label = "무제한" if value == 0 else f"{value}개"
            print(f"[Memory Dialog] 자동 요약 임계값: {threshold_label}")
            if hasattr(self.bridge, "settings") and self.bridge.settings:
                self.bridge.settings.config["summarize_threshold"] = value
                self.bridge.settings.save()
                print("[Memory Dialog] 설정 저장 완료")

    def _on_memory_setting_changed(self):
        if self._loading_settings:
            return
        if self._embedded:
            self.tuning_edited.emit()
            return
        if not self.bridge or not hasattr(self.bridge, "settings") or not self.bridge.settings:
            return

        config = self.bridge.settings.config
        config["max_important_memories"] = self.important_spinbox.value()
        config["max_similar_memories"] = self.similar_spinbox.value()
        config["min_similarity"] = self.similarity_spinbox.value() / 100.0
        config["max_recent_memories"] = self.recent_spinbox.value()
        config["max_raw_chunks_in_context"] = self.raw_chunk_spinbox.value()
        self.bridge.settings.save()

        print(
            f"[Memory Dialog] 기억 검색 설정 변경: "
            f"중요={config['max_important_memories']}, "
            f"유사={config['max_similar_memories']}, "
            f"유사도={config['min_similarity']:.2f}, "
            f"최근={config['max_recent_memories']}, "
            f"raw={config['max_raw_chunks_in_context']}"
        )

    def _show_profile_dialog(self):
        if not self.bridge or not hasattr(self.bridge, "user_profile"):
            QMessageBox.warning(
                self,
                t("memory.profile.missing.title"),
                t("memory.profile.missing.body"),
            )
            return

        if not self._profile_has_content(self.bridge.user_profile):
            QMessageBox.information(
                self,
                t("memory.profile.empty.title"),
                t("memory.profile.empty.body"),
            )
            return

        from src.ui.profile_dialog import ProfileDialog

        dialog = ProfileDialog(self.bridge.user_profile, self)
        dialog.exec()

    def _show_ene_profile_dialog(self):
        if not self.bridge or not hasattr(self.bridge, "ene_profile"):
            QMessageBox.warning(
                self,
                t("memory.ene_profile.missing.title"),
                t("memory.ene_profile.missing.body"),
            )
            return

        if not self._ene_profile_has_content(self.bridge.ene_profile):
            QMessageBox.information(
                self,
                t("memory.ene_profile.empty.title"),
                t("memory.ene_profile.empty.body"),
            )
            return

        from src.ui.ene_profile_dialog import EneProfileDialog

        dialog = EneProfileDialog(self.bridge.ene_profile, self)
        dialog.exec()

    def _format_timestamp(self, timestamp: str) -> str:
        try:
            return datetime.fromisoformat(timestamp).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return str(timestamp)[:16]

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self._refresh_memory_item_size_hints)

    def _hit_test_resize_edge(self, pos: QPoint) -> str:
        margin = self._resize_margin
        left = pos.x() <= margin
        right = pos.x() >= self.width() - margin
        top = pos.y() <= margin
        bottom = pos.y() >= self.height() - margin

        if top and left:
            return "top_left"
        if top and right:
            return "top_right"
        if bottom and left:
            return "bottom_left"
        if bottom and right:
            return "bottom_right"
        if left:
            return "left"
        if right:
            return "right"
        if top:
            return "top"
        if bottom:
            return "bottom"
        return ""

    def _update_resize_cursor(self, pos: QPoint) -> None:
        edge = self._hit_test_resize_edge(pos)
        cursor_map = {
            "left": Qt.CursorShape.SizeHorCursor,
            "right": Qt.CursorShape.SizeHorCursor,
            "top": Qt.CursorShape.SizeVerCursor,
            "bottom": Qt.CursorShape.SizeVerCursor,
            "top_left": Qt.CursorShape.SizeFDiagCursor,
            "bottom_right": Qt.CursorShape.SizeFDiagCursor,
            "top_right": Qt.CursorShape.SizeBDiagCursor,
            "bottom_left": Qt.CursorShape.SizeBDiagCursor,
        }
        self.setCursor(cursor_map.get(edge, Qt.CursorShape.ArrowCursor))

    def _apply_resize(self, global_pos: QPoint) -> None:
        delta = global_pos - self._resize_start_global
        geometry = self._resize_start_geometry
        x = geometry.x()
        y = geometry.y()
        width = geometry.width()
        height = geometry.height()

        minimum_width = self.minimumWidth()
        minimum_height = self.minimumHeight()

        if "right" in self._resize_edge:
            width = max(minimum_width, width + delta.x())
        if "bottom" in self._resize_edge:
            height = max(minimum_height, height + delta.y())
        if "left" in self._resize_edge:
            new_width = max(minimum_width, width - delta.x())
            x += width - new_width
            width = new_width
        if "top" in self._resize_edge:
            new_height = max(minimum_height, height - delta.y())
            y += height - new_height
            height = new_height

        self.setGeometry(x, y, width, height)

    def mousePressEvent(self, event) -> None:
        if self._embedded:
            super().mousePressEvent(event)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        edge = self._hit_test_resize_edge(event.position().toPoint())
        if edge:
            self._resize_active = True
            self._resize_edge = edge
            self._resize_start_global = event.globalPosition().toPoint()
            self._resize_start_geometry = self.geometry()
            event.accept()
            return

        if event.position().y() <= 78:
            self._drag_active = True
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._embedded:
            super().mouseMoveEvent(event)
            return
        if self._resize_active:
            self._apply_resize(event.globalPosition().toPoint())
            event.accept()
            return
        if self._drag_active:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return

        self._update_resize_cursor(event.position().toPoint())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._embedded:
            super().mouseReleaseEvent(event)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_active = False
            self._resize_active = False
            self._resize_edge = ""
            self._update_resize_cursor(event.position().toPoint())
            event.accept()
            return
        super().mouseReleaseEvent(event)
