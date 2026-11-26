from __future__ import annotations

import csv
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QDate, QRectF, QSettings, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPen, QTextCharFormat
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from backtest import BacktestCase, calculate_buy_unit, run_backtest
from get_data import MARKET_TICKERS, download_market_data
from methods import (
    ASTRA_1,
    ASTRA_1_TREND_DAYS,
    ASTRA_1_WEAK_BUY_RATIO,
    HOLD,
    IB1,
    IB2_2,
    IB3,
    IB4,
    IB4_20RBHalt,
    IB4_20RBShalt,
    IB4_OHalt,
    IB4_OShalt,
    IB4_WeakHalt,
    IB4_WeakShalt,
    IB4_intervalx2,
    IB4entiresell,
    IB4quartersell,
    MISIN_1,
    MISIN_2,
    get_default_constants,
)
from models import CompoundMode, Constants, State, TradeMethod
from report import (
    DEFAULT_GRAPH_TYPES,
    GRAPH_TYPE_OPTIONS,
    comparison_graph_paths,
    export_comparison_graph,
    export_csv,
    normalize_graph_types,
)


APP_TITLE = "IB Backtester"
SETTINGS_ORGANIZATION = "IBBacktester"
DEFAULT_THEME = "blue"
THEME_NAMES = {"blue", "red"}
INITIAL_CAPITAL = 20_000
QUEUE_CHIPS_PER_ROW = 5
DEFAULT_GRAPH_COLORS = (
    "#1f77b4",
    "#ff7f0e",
    "#2ca02c",
    "#d62728",
    "#9467bd",
    "#8c564b",
    "#e377c2",
    "#7f7f7f",
    "#bcbd22",
    "#17becf",
)
FONT_REGULAR_FILE = "Pretendard-Regular.otf"
FONT_BOLD_FILE = "Pretendard-Bold.otf"
STRATEGIES = (
    HOLD,
    IB1,
    IB2_2,
    IB3,
    IB4,
    IB4quartersell,
    IB4entiresell,
    IB4_WeakHalt,
    IB4_OHalt,
    IB4_20RBHalt,
    IB4_WeakShalt,
    IB4_OShalt,
    IB4_20RBShalt,
    IB4_intervalx2,
    ASTRA_1,
    MISIN_1,
    MISIN_2,
)
MAJOR_DRAWDOWN_START = QDate(2021, 11, 19)
MAJOR_DRAWDOWN_END = QDate(2022, 12, 28)


def application_directory() -> Path:
    """Return the folder beside the executable (or this file in development)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_directory() -> Path:
    """Return the PyInstaller bundle folder when running as a one-file EXE."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def market_data_directory() -> Path:
    """Return the external market-data folder beside the app or source file."""
    return application_directory() / "market_data"


def market_data_path(product: str) -> Path:
    return market_data_directory() / f"{product.upper()}_daily.csv"


def market_data_date_range(product: str) -> tuple[QDate, QDate]:
    """Read the first and last available dates from an external market-data CSV."""
    csv_path = market_data_path(product)
    if not csv_path.is_file():
        raise FileNotFoundError(f"시세 데이터 파일을 찾지 못했습니다: {csv_path}")

    with csv_path.open("r", encoding="utf-8-sig", newline="") as file:
        rows = csv.DictReader(file)
        first_row = next(rows, None)
        if first_row is None:
            raise ValueError(f"시세 데이터 파일이 비어 있습니다: {csv_path}")

        first_date = QDate.fromString(first_row["Date"], "yyyy-MM-dd")
        last_date = first_date
        for row in rows:
            last_date = QDate.fromString(row["Date"], "yyyy-MM-dd")

    if not first_date.isValid() or not last_date.isValid():
        raise ValueError(f"시세 데이터 날짜 형식이 올바르지 않습니다: {csv_path}")
    return first_date, last_date


def next_output_stem(output_directory: Path, now: datetime | None = None) -> str:
    date_stem = (now or datetime.now()).strftime("%y%m%d")
    suffix = 1
    while True:
        stem = date_stem if suffix == 1 else f"{date_stem} ({suffix})"
        graph_exists = any(output_directory.glob(f"{stem}*.png"))
        csv_exists = any(output_directory.glob(f"{stem}_graph*.csv"))
        if not graph_exists and not csv_exists:
            return stem
        suffix += 1


def normalized_theme_name(theme_name: str) -> str:
    return theme_name if theme_name in THEME_NAMES else DEFAULT_THEME


def themed_color(color_text: str, theme_name: str) -> str:
    """Shift blue-family hues to red while preserving saturation and value."""
    color = QColor(color_text)
    hue = color.hsvHue()
    if normalized_theme_name(theme_name) == "red" and 180 <= hue <= 260:
        color.setHsv(355, color.hsvSaturation(), color.value(), color.alpha())
    return color.name()


def themed_style_sheet(style_sheet: str, theme_name: str) -> str:
    if normalized_theme_name(theme_name) == DEFAULT_THEME:
        return style_sheet
    return re.sub(
        r"#[0-9a-fA-F]{6}",
        lambda match: themed_color(match.group(0), theme_name),
        style_sheet,
    )


def load_application_fonts() -> str:
    """Load bundled Pretendard Regular (400) and Bold (700) fonts."""
    families: list[str] = []
    for filename in (FONT_REGULAR_FILE, FONT_BOLD_FILE):
        font_id = QFontDatabase.addApplicationFont(
            str(resource_directory() / "fonts" / filename)
        )
        if font_id != -1:
            families.extend(QFontDatabase.applicationFontFamilies(font_id))

    return next((family for family in families if family == "Pretendard"), "Pretendard")


def style_market_calendar(editor: QDateEdit, theme: str) -> None:
    calendar = editor.calendarWidget()
    for weekday, color in (
        (Qt.DayOfWeek.Sunday, "#01497c"),
        (Qt.DayOfWeek.Saturday, "#2a6f97"),
    ):
        text_format = QTextCharFormat()
        text_format.setForeground(QColor(themed_color(color, theme)))
        calendar.setWeekdayTextFormat(weekday, text_format)


class EndpointSlider(QSlider):
    
    def paintEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()

        def handle_rect(position: int):
            endpoint_option = QStyleOptionSlider(option)
            endpoint_option.sliderPosition = position
            endpoint_option.sliderValue = position
            return style.subControlRect(
                QStyle.ComplexControl.CC_Slider,
                endpoint_option,
                QStyle.SubControl.SC_SliderHandle,
                self,
            )

        minimum_handle = handle_rect(self.minimum())
        maximum_handle = handle_rect(self.maximum())
        current_handle = handle_rect(self.sliderPosition())
        groove = style.subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderGroove,
            self,
        )

        start_x = minimum_handle.center().x()
        end_x = maximum_handle.center().x()
        current_x = current_handle.center().x()
        track_height = 8
        track = QRectF(
            float(start_x),
            float(groove.center().y() - track_height / 2),
            float(max(0, end_x - start_x)),
            float(track_height),
        )

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#3c3f40"), 1))
        painter.setBrush(QColor("#d3d1c4"))
        painter.drawRoundedRect(track, 3, 3)

        progress_width = max(0, current_x - start_x)
        if progress_width:
            progress = QRectF(
                float(start_x + 1),
                float(groove.center().y() - 3),
                float(progress_width),
                6.0,
            )
            painter.setPen(Qt.PenStyle.NoPen)
            app = QApplication.instance()
            theme_name = app.property("themeName") if app is not None else DEFAULT_THEME
            painter.setBrush(QColor(themed_color("#61a5c2", str(theme_name))))
            painter.drawRoundedRect(progress, 2.5, 2.5)
        painter.end()

        super().paintEvent(event)


class ValueSlider(QWidget):
    valueChanged = pyqtSignal(float)

    def __init__(
        self,
        minimum: float,
        maximum: float,
        value: float,
        *,
        step: float = 0.5,
        integer: bool = False,
        prefix: str = "",
        thousands: bool = False,
        label_width: int = 44,
    ) -> None:
        super().__init__()
        self._step = step
        self._integer = integer
        self._prefix = prefix
        self._thousands = thousands
        self.setMinimumHeight(40)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 3, 2, 3)
        layout.setSpacing(10)

        self.slider = EndpointSlider(Qt.Orientation.Horizontal)
        self.slider.setMinimumHeight(34)
        self.slider.setRange(round(minimum / step), round(maximum / step))
        self.slider.setSingleStep(1)
        self.slider.setPageStep(max(1, round(5 / step)))
        self.slider.valueChanged.connect(self._on_value_changed)

        self.value_label = QLabel()
        self.value_label.setObjectName("sliderValue")
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.value_label.setFixedWidth(label_width)

        layout.addWidget(self.slider, 1)
        layout.addWidget(self.value_label)
        self.set_value(value)

    def value(self) -> float | int:
        value = self.slider.value() * self._step
        return int(round(value)) if self._integer else value

    def set_value(self, value: float) -> None:
        self.slider.setValue(round(value / self._step))
        self._refresh_label()

    def _on_value_changed(self) -> None:
        self._refresh_label()
        self.valueChanged.emit(float(self.value()))

    def _refresh_label(self) -> None:
        value = self.value()
        if self._integer and self._thousands:
            text = f"{int(value):,}"
        elif self._integer:
            text = str(value)
        else:
            text = f"{value:g}"
        self.value_label.setText(f"{self._prefix}{text}")


class CompoundSelector(QWidget):
    valueChanged = pyqtSignal()

    MODES = (
        ("없음", CompoundMode(0, True)),
        ("절반 · 실시간", CompoundMode(0.5, True)),
        ("절반 · 회차", CompoundMode(0.5, False)),
        ("전액 · 실시간", CompoundMode(1, True)),
        ("전액 · 회차", CompoundMode(1, False)),
    )

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(72)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Minimum,
        )
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 4)
        layout.setSpacing(3)
        layout.setRowMinimumHeight(0, 31)
        layout.setRowMinimumHeight(1, 31)

        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self._buttons: list[QPushButton] = []

        for index, (label, _mode) in enumerate(self.MODES):
            button = QPushButton(label)
            button.setObjectName("compoundButton")
            button.setCheckable(True)
            button.setMinimumHeight(31)
            self.group.addButton(button, index)
            self._buttons.append(button)

        layout.addWidget(self._buttons[0], 0, 0, 2, 1)
        layout.addWidget(self._buttons[1], 0, 1)
        layout.addWidget(self._buttons[2], 1, 1)
        layout.addWidget(self._buttons[3], 0, 2)
        layout.addWidget(self._buttons[4], 1, 2)
        self.group.idClicked.connect(lambda _button_id: self.valueChanged.emit())
        self._buttons[0].setChecked(True)

    def value(self) -> CompoundMode:
        index = max(0, self.group.checkedId())
        mode = self.MODES[index][1]
        return CompoundMode(mode.ratio, mode.is_realtime)

    def set_value(self, mode: CompoundMode) -> None:
        for index, (_label, candidate) in enumerate(self.MODES):
            if (
                candidate.ratio == mode.ratio
                and candidate.is_realtime == mode.is_realtime
            ):
                self._buttons[index].setChecked(True)
                return
        self._buttons[0].setChecked(True)


class GraphColorDialog(QDialog):
    def __init__(
        self,
        initial_color: str,
        used_colors: list[str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("그래프 색상 선택")
        self.setModal(True)
        self.setMinimumWidth(430)
        self._selected_color = QColor(initial_color)
        if not self._selected_color.isValid():
            self._selected_color = QColor(DEFAULT_GRAPH_COLORS[0])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)

        layout.addWidget(self._dialog_label("기본 그래프 색상"))
        default_grid = QGridLayout()
        default_grid.setHorizontalSpacing(8)
        default_grid.setVerticalSpacing(8)
        self._add_color_buttons(default_grid, list(DEFAULT_GRAPH_COLORS))
        layout.addLayout(default_grid)

        layout.addWidget(self._dialog_label("이전 그래프에서 사용한 색상"))
        used_grid = QGridLayout()
        used_grid.setHorizontalSpacing(8)
        used_grid.setVerticalSpacing(8)
        normalized_used = list(dict.fromkeys(QColor(color).name() for color in used_colors))
        if normalized_used:
            self._add_color_buttons(used_grid, normalized_used)
        else:
            empty_label = QLabel("아직 사용한 색상이 없습니다.")
            empty_label.setObjectName("mutedLabel")
            used_grid.addWidget(empty_label, 0, 0)
        layout.addLayout(used_grid)

        hex_row = QHBoxLayout()
        hex_row.setSpacing(8)
        self.color_preview = QFrame()
        self.color_preview.setFixedSize(38, 38)
        self.hex_input = QLineEdit()
        self.hex_input.setObjectName("hexInput")
        self.hex_input.setPlaceholderText("#RRGGBB")
        self.hex_input.setMaxLength(7)
        self.hex_input.setMinimumHeight(38)
        self.hex_input.editingFinished.connect(self._apply_hex_input)
        custom_button = QPushButton("상세 색상 선택…")
        custom_button.setObjectName("secondaryButton")
        custom_button.setMinimumHeight(38)
        custom_button.clicked.connect(self._choose_custom_color)
        hex_row.addWidget(self.color_preview)
        hex_row.addWidget(self.hex_input, 1)
        hex_row.addWidget(custom_button)
        layout.addLayout(hex_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept_color)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._set_selected_color(self._selected_color)

    @staticmethod
    def _dialog_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("dialogSectionLabel")
        return label

    def _add_color_buttons(self, layout: QGridLayout, colors: list[str]) -> None:
        for index, color_text in enumerate(colors):
            color = QColor(color_text)
            if not color.isValid():
                continue
            normalized = color.name()
            button = QPushButton()
            button.setFixedSize(34, 34)
            button.setToolTip(normalized.upper())
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setStyleSheet(
                f"background: {normalized}; border: 2px solid #34373a; "
                "border-radius: 5px;"
            )
            button.clicked.connect(
                lambda _checked=False, selected=normalized: self._set_selected_color(
                    QColor(selected)
                )
            )
            layout.addWidget(button, index // 10, index % 10)

    def _set_selected_color(self, color: QColor) -> None:
        if not color.isValid():
            return
        self._selected_color = color
        normalized = color.name()
        self.hex_input.setText(normalized.upper())
        self.color_preview.setStyleSheet(
            f"background: {normalized}; border: 2px solid #34373a; "
            "border-radius: 4px;"
        )

    def _apply_hex_input(self) -> bool:
        text = self.hex_input.text().strip()
        if text and not text.startswith("#"):
            text = f"#{text}"
        color = QColor(text)
        if not color.isValid() or len(text) not in (4, 7):
            return False
        self._set_selected_color(color)
        return True

    def _choose_custom_color(self) -> None:
        color = QColorDialog.getColor(
            self._selected_color,
            self,
            "상세 그래프 색상 선택",
        )
        if color.isValid():
            self._set_selected_color(color)

    def _accept_color(self) -> None:
        if not self._apply_hex_input():
            QMessageBox.warning(
                self,
                "색상 확인",
                "HEX 색상을 #RRGGBB 형식으로 입력해 주세요.",
            )
            self.hex_input.setFocus()
            return
        self.accept()

    def selected_color(self) -> str:
        return self._selected_color.name()


def astra_constants_summary(constants: Constants, capital: int) -> str:
    budget = capital / constants.division_count
    return (
        f"분할수 {constants.division_count} · 초기 자본 ${capital:,}\n"
        f"기본 매수액 ${budget:,.2f} · {ASTRA_1_TREND_DAYS}일선 아래 "
        f"${budget * ASTRA_1_WEAK_BUY_RATIO:,.2f}"
    )


class ConstantsDialog(QDialog):
    def __init__(
        self,
        constants: Constants,
        initial_capital: int,
        recommended_constants: Constants,
        auto_recommendation: bool,
        parent: QWidget | None = None,
        *,
        method: TradeMethod | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("상수 편집")
        self.setModal(True)
        self.setMinimumSize(700, 470)
        self._recommended_constants = recommended_constants

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 20)
        layout.setSpacing(12)

        title_row = QHBoxLayout()
        title = QLabel("백테스트 상수")
        title.setObjectName("dialogTitle")
        recommended_button = QPushButton("현재 전략 추천값 불러오기")
        recommended_button.setObjectName("secondaryButton")
        recommended_button.clicked.connect(self._load_recommended)
        title_row.addWidget(title)
        title_row.addStretch()
        title_row.addWidget(recommended_button)
        layout.addLayout(title_row)

        constants_grid = QGridLayout()
        constants_grid.setHorizontalSpacing(28)
        constants_grid.setVerticalSpacing(10)

        self.star_slider = ValueSlider(0, 40, constants.star_reference, step=1, integer=True)
        self.sell_slider = ValueSlider(0, 50, constants.sell_reference, step=1, integer=True)
        is_astra = method == ASTRA_1
        self.division_slider = ValueSlider(
            1 if is_astra else 8, 80, constants.division_count,
            step=1 if is_astra else 4, integer=True,
        )
        self.capital_slider = ValueSlider(
            10_000,
            200_000,
            initial_capital,
            step=10_000,
            integer=True,
            prefix="$",
            thousands=True,
            label_width=100,
        )

        star_field = self._slider_field("별 지점값 (%)", self.star_slider)
        sell_field = self._slider_field("지정가 매도 기준값 (%)", self.sell_slider)
        constants_grid.addWidget(star_field, 0, 0)
        constants_grid.addWidget(sell_field, 0, 1)
        division_field = self._slider_field("분할수", self.division_slider)
        constants_grid.addWidget(division_field, 1, 0)
        constants_grid.addWidget(self._slider_field("초기 자본", self.capital_slider), 1, 1)

        compound_box = QWidget()
        compound_layout = QVBoxLayout(compound_box)
        compound_layout.setContentsMargins(0, 0, 0, 0)
        compound_layout.setSpacing(5)
        compound_layout.addWidget(MainWindow._field_label("복리"))
        self.compound_selector = CompoundSelector()
        self.compound_selector.set_value(constants.compound)
        compound_layout.addWidget(self.compound_selector)
        constants_grid.addWidget(compound_box, 2, 0, 1, 2)
        if is_astra or method in (HOLD, MISIN_1, MISIN_2):
            star_field.hide()
            sell_field.hide()
            compound_box.hide()
        if method == HOLD:
            division_field.hide()
        constants_grid.setColumnStretch(0, 1)
        constants_grid.setColumnStretch(1, 1)
        layout.addLayout(constants_grid)

        self.auto_constants = QCheckBox("전략 또는 종목 변경 시 추천 상수값 자동 반영")
        self.auto_constants.setObjectName("autoConstants")
        self.auto_constants.setChecked(auto_recommendation)
        layout.addWidget(self.auto_constants)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("적용")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _slider_field(label_text: str, slider: ValueSlider) -> QWidget:
        field = QWidget()
        field_layout = QVBoxLayout(field)
        field_layout.setContentsMargins(0, 0, 0, 0)
        field_layout.setSpacing(4)
        field_layout.addWidget(MainWindow._field_label(label_text))
        field_layout.addWidget(slider)
        return field

    def _load_recommended(self) -> None:
        defaults = self._recommended_constants
        self.star_slider.set_value(defaults.star_reference)
        self.sell_slider.set_value(defaults.sell_reference)
        self.division_slider.set_value(defaults.division_count)
        self.compound_selector.set_value(defaults.compound)

    def constants(self) -> Constants:
        return Constants(
            star_reference=float(self.star_slider.value()),
            sell_reference=float(self.sell_slider.value()),
            division_count=int(self.division_slider.value()),
            compound=self.compound_selector.value(),
        )

    def initial_capital(self) -> int:
        return int(self.capital_slider.value())

    def auto_recommendation_enabled(self) -> bool:
        return self.auto_constants.isChecked()


class MarketDataDownloadWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def run(self) -> None:
        try:
            paths = download_market_data(market_data_directory())
            self.succeeded.emit(paths)
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class SettingsDialog(QDialog):
    dataUpdated = pyqtSignal()
    themeChanged = pyqtSignal(str)
    graphTypesChanged = pyqtSignal(object)
    individualCsvChanged = pyqtSignal(bool)

    def __init__(
        self,
        current_theme: str,
        graph_types: tuple[str, ...],
        export_individual_csv: bool,
        parent: QWidget | None = None,
        *,
        viewer_chart: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("설정")
        self.setModal(True)
        self.setMinimumSize(570, 470)
        self.download_worker: MarketDataDownloadWorker | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(14)

        title = QLabel("설정")
        title.setObjectName("dialogTitle")
        layout.addWidget(title)

        self.settings_scroll = QScrollArea()
        self.settings_scroll.setObjectName("settingsScroll")
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.settings_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setContentsMargins(0, 0, 6, 0)
        scroll_layout.setSpacing(12)

        data_card = QFrame()
        data_card.setObjectName("settingsCard")
        data_layout = QVBoxLayout(data_card)
        data_layout.setContentsMargins(16, 14, 16, 16)
        data_layout.setSpacing(9)
        data_layout.addWidget(self._option_title("시장 데이터"))
        data_description = QLabel(
            "다운로드하면 yfinance에서 TQQQ와 SOXL 최신 일봉을 받아옵니다."
        )
        data_description.setObjectName("settingsDescription")
        data_description.setWordWrap(True)
        data_layout.addWidget(data_description)

        self.data_status = QLabel()
        self.data_status.setObjectName("dataStatus")
        self.data_status.setWordWrap(True)
        data_layout.addWidget(self.data_status)

        self.download_button = QPushButton("새 데이터 다운로드")
        self.download_button.setObjectName("downloadButton")
        self.download_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.download_button.setMinimumHeight(38)
        self.download_button.clicked.connect(self._download_data)
        data_layout.addWidget(self.download_button)
        scroll_layout.addWidget(data_card)

        if viewer_chart is not None:
            self.setMinimumHeight(390)
            graph_card = QFrame()
            graph_card.setObjectName("settingsCard")
            graph_layout = QVBoxLayout(graph_card)
            graph_layout.setContentsMargins(16, 14, 16, 16)
            graph_layout.addWidget(self._option_title("차트 표시 방법"))
            self.chart_choice = QComboBox()
            self.chart_choice.setObjectName("versionCombo")
            self.chart_choice.addItem("차트봉", "candle")
            self.chart_choice.addItem("꺾은선그래프", "line")
            self.chart_choice.setCurrentIndex(max(0, self.chart_choice.findData(viewer_chart)))
            graph_layout.addWidget(self.chart_choice)
            scroll_layout.addWidget(graph_card)
            self._finish_layout(layout, scroll_layout, scroll_content)
            return

        graph_card = QFrame()
        graph_card.setObjectName("settingsCard")
        graph_layout = QVBoxLayout(graph_card)
        graph_layout.setContentsMargins(16, 14, 16, 16)
        graph_layout.setSpacing(9)
        graph_layout.addWidget(self._option_title("생성되는 그래프 종류"))
        graph_description = QLabel(
            "여러 항목을 선택하면 한 이미지 안에 항목별 그래프가 함께 생성됩니다."
        )
        graph_description.setObjectName("settingsDescription")
        graph_description.setWordWrap(True)
        graph_layout.addWidget(graph_description)

        graph_row = QHBoxLayout()
        graph_row.setSpacing(8)
        selected_graph_types = set(normalize_graph_types(graph_types))
        self.graph_type_buttons: dict[str, QPushButton] = {}
        for graph_type, label in GRAPH_TYPE_OPTIONS:
            button = QPushButton(label)
            button.setObjectName("graphTypeOption")
            button.setCheckable(True)
            button.setChecked(graph_type in selected_graph_types)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(42)
            button.clicked.connect(
                lambda _checked=False, key=graph_type: self._graph_type_toggled(key)
            )
            self.graph_type_buttons[graph_type] = button
            graph_row.addWidget(button, 1)
        graph_layout.addLayout(graph_row)
        scroll_layout.addWidget(graph_card)

        theme_card = QFrame()
        theme_card.setObjectName("settingsCard")
        theme_layout = QVBoxLayout(theme_card)
        theme_layout.setContentsMargins(16, 14, 16, 16)
        theme_layout.setSpacing(9)
        theme_layout.addWidget(self._option_title("지지하는 정당"))

        theme_row = QHBoxLayout()
        theme_row.setSpacing(10)
        self.theme_group = QButtonGroup(self)
        self.blue_theme_button = QPushButton("더불어민주당")
        self.red_theme_button = QPushButton("국민의힘")
        for button, object_name, theme_name in (
            (self.blue_theme_button, "blueThemeOption", "blue"),
            (self.red_theme_button, "redThemeOption", "red"),
        ):
            button.setObjectName(object_name)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(42)
            button.clicked.connect(
                lambda _checked=False, selected=theme_name: self.themeChanged.emit(
                    selected
                )
            )
            self.theme_group.addButton(button)
            theme_row.addWidget(button, 1)
        theme_layout.addLayout(theme_row)
        if normalized_theme_name(current_theme) == "red":
            self.red_theme_button.setChecked(True)
        else:
            self.blue_theme_button.setChecked(True)
        scroll_layout.addWidget(theme_card)

        self.individual_csv_checkbox = QCheckBox("개별 전략의 CSV 출력")
        self.individual_csv_checkbox.setObjectName("individualCsv")
        self.individual_csv_checkbox.setChecked(export_individual_csv)
        self.individual_csv_checkbox.toggled.connect(self.individualCsvChanged.emit)
        scroll_layout.addWidget(self.individual_csv_checkbox)
        self._finish_layout(layout, scroll_layout, scroll_content)

    def _finish_layout(
        self, layout: QVBoxLayout, scroll_layout: QVBoxLayout, scroll_content: QWidget
    ) -> None:
        scroll_layout.addStretch()

        self.settings_scroll.setWidget(scroll_content)
        layout.addWidget(self.settings_scroll, 1)

        self.close_button = QPushButton("닫기")
        self.close_button.setObjectName("secondaryButton")
        self.close_button.setMinimumHeight(38)
        self.close_button.clicked.connect(self.accept)
        layout.addWidget(self.close_button)
        self._update_data_status()

    @staticmethod
    def _option_title(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("dialogSectionLabel")
        return label

    def _graph_type_toggled(self, _graph_type: str) -> None:
        selected = tuple(
            key
            for key, _label in GRAPH_TYPE_OPTIONS
            if self.graph_type_buttons[key].isChecked()
        )
        if not selected:
            self.graph_type_buttons[_graph_type].setChecked(True)
            selected = (_graph_type,)
        self.graphTypesChanged.emit(selected)

    def _update_data_status(self) -> None:
        status_lines = [f"데이터 폴더: {market_data_directory()}"]
        for ticker in MARKET_TICKERS:
            try:
                start, end = market_data_date_range(ticker)
                status_lines.append(
                    f"{ticker}: {start.toString('yyyy.MM.dd')} ~ "
                    f"{end.toString('yyyy.MM.dd')}"
                )
            except (FileNotFoundError, KeyError, ValueError, OSError):
                status_lines.append(f"{ticker}: 데이터 없음")
        self.data_status.setText("\n".join(status_lines))

    def _download_is_running(self) -> bool:
        return self.download_worker is not None and self.download_worker.isRunning()

    def _download_data(self) -> None:
        if self._download_is_running():
            return
        self.download_button.setEnabled(False)
        self.download_button.setText("TQQQ · SOXL 다운로드 중…")
        self.close_button.setEnabled(False)
        self.data_status.setText(
            f"데이터 폴더: {market_data_directory()}\n새 데이터를 다운로드하고 있습니다."
        )

        self.download_worker = MarketDataDownloadWorker(self)
        self.download_worker.succeeded.connect(self._download_succeeded)
        self.download_worker.failed.connect(self._download_failed)
        self.download_worker.finished.connect(self._download_finished)
        self.download_worker.start()

    def _download_succeeded(self, paths: list[Path]) -> None:
        self._update_data_status()
        self.dataUpdated.emit()
        QMessageBox.information(
            self,
            "데이터 다운로드 완료",
            "TQQQ와 SOXL 시장 데이터를 갱신했습니다.\n\n"
            + "\n".join(str(path) for path in paths),
        )

    def _download_failed(self, message: str) -> None:
        self._update_data_status()
        QMessageBox.critical(
            self,
            "데이터 다운로드 오류",
            f"시장 데이터를 갱신하지 못했습니다.\n\n{message}",
        )

    def _download_finished(self) -> None:
        self.download_button.setEnabled(True)
        self.download_button.setText("새로운 데이터 다운로드")
        self.close_button.setEnabled(True)
        if self.download_worker is not None:
            self.download_worker.deleteLater()
            self.download_worker = None

    def accept(self) -> None:
        if not self._download_is_running():
            super().accept()

    def reject(self) -> None:
        if self._download_is_running():
            QMessageBox.information(
                self,
                "데이터 다운로드 중",
                "다운로드가 끝난 뒤 설정 창을 닫아 주세요.",
            )
            return
        super().reject()

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self._download_is_running():
            QMessageBox.information(
                self,
                "데이터 다운로드 중",
                "다운로드가 끝난 뒤 설정 창을 닫아 주세요.",
            )
            event.ignore()
            return
        event.accept()


@dataclass(frozen=True)
class BacktestSeries:
    product: str
    method: TradeMethod
    constants: Constants
    initial_capital: int
    label: str
    color: str

    def detail_text(self) -> str:
        if self.method == HOLD:
            return f"{self.label} ({self.color.upper()})\n초기 자본 ${self.initial_capital:,}"
        if self.method == ASTRA_1:
            return f"{self.label} ({self.color.upper()})\n" + astra_constants_summary(
                self.constants, self.initial_capital,
            )
        if self.method in (MISIN_1, MISIN_2):
            return (
                f"{self.label} ({self.color.upper()})\n"
                f"분할수 {self.constants.division_count} · 초기 자본 ${self.initial_capital:,}"
            )
        compound = self.constants.compound
        timing = "실시간" if compound.is_realtime else "회차"
        return (
            f"그래프: {self.label} ({self.color.upper()})\n"
            f"초기 자본: ${self.initial_capital:,}\n"
            f"star: {self.constants.star_reference:g}, "
            f"sell: {self.constants.sell_reference:g}, "
            f"분할: {self.constants.division_count}\n"
            f"복리: {compound.ratio:g} ({timing})"
        )


class BacktestWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    statusChanged = pyqtSignal(str)

    def __init__(
        self,
        series_list: list[BacktestSeries],
        output_directory: Path,
        start_date: str,
        end_date: str,
        graph_types: tuple[str, ...],
        export_individual_csv: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.series_list = list(series_list)
        self.output_directory = output_directory
        self.start_date = start_date
        self.end_date = end_date
        self.graph_types = normalize_graph_types(graph_types)
        self.export_individual_csv = export_individual_csv

    def run(self) -> None:
        try:
            self.output_directory.mkdir(parents=True, exist_ok=True)
            output_stem = next_output_stem(self.output_directory)
            graph_base_path = self.output_directory / f"{output_stem}.png"
            chart_results: dict[str, Any] = {}
            csv_paths: list[Path] = []
            summaries: list[dict[str, Any]] = []

            total = len(self.series_list)
            for position, series in enumerate(self.series_list, start=1):
                self.statusChanged.emit(
                    f"{position}/{total} · {series.product} {series.method.name} 계산 중…"
                )
                csv_path = market_data_path(series.product)
                if not csv_path.is_file():
                    raise FileNotFoundError(
                        f"시세 데이터 파일을 찾지 못했습니다: {csv_path}"
                    )

                initial_state = State(
                    profit=0,
                    initial_capital=series.initial_capital,
                    capital=series.initial_capital,
                    cash=series.initial_capital,
                    quantity=0,
                    average_price=0,
                    t=0,
                    buy_unit=calculate_buy_unit(csv_path, self.start_date),
                    mode="normal",
                )
                case_name = f"series_{position}"
                case = BacktestCase(
                    name=case_name,
                    csv_path=csv_path,
                    initial_state=initial_state,
                    methods=[series.method],
                    product=series.product,
                    constants=series.constants,
                )
                all_results = run_backtest(
                    tests=[case],
                    start_date=self.start_date,
                    end_date=self.end_date,
                )
                state, result = all_results[case_name][series.method.name]
                label = series.label
                chart_results[label] = (result, series.color)

                if self.export_individual_csv:
                    csv_name = f"{output_stem}_graph{position}.csv"
                    csv_output_path = self.output_directory / csv_name
                    export_csv(result, csv_output_path)
                    csv_paths.append(csv_output_path)
                summaries.append(
                    {
                        "label": label,
                        "final_value": float(result.iloc[-1]["Total Value"]),
                        "profit": state.profit,
                    }
                )

            self.statusChanged.emit("비교 그래프를 만드는 중…")
            graph_paths: list[Path] = []
            for graph_type, graph_path in comparison_graph_paths(
                graph_base_path,
                self.graph_types,
            ):
                export_comparison_graph(chart_results, graph_path, graph_type)
                graph_paths.append(graph_path)
            self.succeeded.emit(
                {
                    "count": total,
                    "graph_path": "\n".join(str(path) for path in graph_paths),
                    "graph_paths": graph_paths,
                    "csv_paths": csv_paths,
                    "summaries": summaries,
                }
            )
        except Exception as exc:  # The message is shown safely in the GUI thread.
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class MainWindow(QMainWindow):
    def __init__(
        self,
        theme_name: str = DEFAULT_THEME,
        graph_types: tuple[str, ...] = DEFAULT_GRAPH_TYPES,
        export_individual_csv: bool = False,
    ) -> None:
        super().__init__()
        self.worker: BacktestWorker | None = None
        self.queued_series: list[BacktestSeries] = []
        self.queue_chips: list[tuple[BacktestSeries, QFrame]] = []
        self.current_constants = Constants(15, 15, 40, CompoundMode(0, True))
        self.initial_capital = INITIAL_CAPITAL
        self.auto_constants_enabled = True
        self.graph_color = DEFAULT_GRAPH_COLORS[0]
        self._last_suggested_label = ""
        self.theme_name = normalized_theme_name(theme_name)
        self.graph_types = normalize_graph_types(graph_types)
        self.export_individual_csv = bool(export_individual_csv)

        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(980, 680)
        self.resize(1080, 730)
        self._build_ui()
        self.apply_theme(self.theme_name)
        self._connect_signals()
        self._apply_recommended_constants()
        self._update_graph_label_suggestion()
        self._refresh_color_button()

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("central")
        root = QVBoxLayout(central)
        root.setContentsMargins(22, 22, 22, 22)

        sheet = QFrame()
        sheet.setObjectName("sheet")
        sheet_layout = QVBoxLayout(sheet)
        sheet_layout.setContentsMargins(30, 24, 30, 20)
        sheet_layout.setSpacing(18)

        title_row = QHBoxLayout()
        title = QLabel(APP_TITLE)
        title.setObjectName("appTitle")
        title_row.addWidget(title)
        title_row.addStretch()
        self.settings_button = QPushButton("⚙  설정")
        self.settings_button.setObjectName("settingsButton")
        self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_button.setMinimumHeight(36)
        title_row.addWidget(self.settings_button)
        sheet_layout.addLayout(title_row)

        upper = QHBoxLayout()
        upper.setSpacing(34)
        upper.addWidget(self._build_left_panel(), 4)
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setObjectName("divider")
        upper.addWidget(divider)
        upper.addWidget(self._build_series_panel(), 7)
        sheet_layout.addLayout(upper, 1)

        sheet_layout.addWidget(self._build_queue_panel())

        self.run_button = QPushButton("백테스트 실행")
        self.run_button.setObjectName("runButton")
        self.run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_button.setMinimumHeight(54)
        sheet_layout.addWidget(self.run_button)

        root.addWidget(sheet)
        self.setCentralWidget(central)

    def _build_left_panel(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(330)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        layout.addWidget(self._section_label("투자 버전", bold=True))
        self.version_combo = QComboBox()
        self.version_combo.setObjectName("versionCombo")
        self.version_combo.setMinimumHeight(47)
        self.version_combo.setMaxVisibleItems(6)
        self.version_combo.view().setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        for strategy in STRATEGIES:
            self.version_combo.addItem(strategy.name, strategy)
        self.version_combo.setCurrentIndex(STRATEGIES.index(IB4))
        layout.addWidget(self.version_combo)

        self.description_label = QLabel()
        self.description_label.setObjectName("description")
        self.description_label.setWordWrap(True)
        layout.addWidget(self.description_label)
        layout.addSpacing(10)

        layout.addWidget(self._section_label("종목", bold=True))
        product_row = QHBoxLayout()
        product_row.setSpacing(0)
        self.product_group = QButtonGroup(self)
        self.product_group.setExclusive(True)
        for index, product in enumerate(("TQQQ", "SOXL")):
            button = QPushButton(product)
            button.setObjectName("productButton")
            button.setCheckable(True)
            button.setMinimumHeight(40)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self.product_group.addButton(button, index)
            product_row.addWidget(button)
            if product == "TQQQ":
                button.setChecked(True)
        layout.addLayout(product_row)
        layout.addStretch(1)

        layout.addWidget(self._section_label("저장 위치"))
        path_row = QHBoxLayout()
        path_row.setSpacing(7)
        self.output_path = QLineEdit(str(application_directory() / "output"))
        self.output_path.setObjectName("outputPath")
        self.output_path.setMinimumHeight(40)
        self.output_path.setToolTip("CSV와 그래프가 저장될 폴더")
        self.browse_button = QPushButton("찾기")
        self.browse_button.setObjectName("browseButton")
        self.browse_button.setMinimumHeight(40)
        path_row.addWidget(self.output_path, 1)
        path_row.addWidget(self.browse_button)
        layout.addLayout(path_row)

        return panel

    def _build_series_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        layout.addWidget(self._section_label("그래프 설정", bold=True))

        graph_row = QHBoxLayout()
        graph_row.setSpacing(12)
        name_box = QVBoxLayout()
        name_box.setSpacing(4)
        name_box.addWidget(self._field_label("그래프 이름"))
        self.graph_label_input = QLineEdit()
        self.graph_label_input.setObjectName("graphLabel")
        self.graph_label_input.setPlaceholderText("범례에 표시할 이름")
        self.graph_label_input.setMaxLength(80)
        self.graph_label_input.setMinimumHeight(40)
        name_box.addWidget(self.graph_label_input)
        graph_row.addLayout(name_box, 1)

        color_box = QVBoxLayout()
        color_box.setSpacing(4)
        color_box.addWidget(self._field_label("그래프 색상"))
        self.color_button = QPushButton()
        self.color_button.setObjectName("colorButton")
        self.color_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.color_button.setMinimumSize(145, 40)
        color_box.addWidget(self.color_button)
        graph_row.addLayout(color_box)
        layout.addLayout(graph_row)

        layout.addSpacing(3)
        layout.addWidget(self._section_label("백테스트 기간"))

        date_row = QHBoxLayout()
        date_row.setSpacing(14)
        try:
            market_start, market_end = market_data_date_range("TQQQ")
        except (FileNotFoundError, KeyError, ValueError, OSError):
            market_start = QDate.currentDate()
            market_end = market_start
        start_box = QVBoxLayout()
        start_box.setSpacing(4)
        start_box.addWidget(self._field_label("시작일"))
        self.start_date = self._date_edit(market_start, market_start, market_end)
        start_box.addWidget(self.start_date)
        date_row.addLayout(start_box)

        end_box = QVBoxLayout()
        end_box.setSpacing(4)
        end_box.addWidget(self._field_label("종료일"))
        self.end_date = self._date_edit(market_end, market_start, market_end)
        end_box.addWidget(self.end_date)
        date_row.addLayout(end_box)
        layout.addLayout(date_row)

        period_row = QHBoxLayout()
        period_row.setSpacing(7)
        period_row.addStretch()
        self.one_year_button = QPushButton("최근 1년")
        self.three_year_button = QPushButton("최근 3년")
        self.major_drawdown_button = QPushButton("대하락장")
        self.major_drawdown_button.setToolTip(
            "TQQQ 최대 1년 이상 하락 구간: 2021-11-19 ~ 2022-12-28"
        )
        self.all_period_button = QPushButton("전체 기간")
        for button in (
            self.one_year_button,
            self.three_year_button,
            self.major_drawdown_button,
            self.all_period_button,
        ):
            button.setObjectName("periodButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(31)
            period_row.addWidget(button)
        layout.addLayout(period_row)

        layout.addSpacing(5)
        constants_heading = QHBoxLayout()
        constants_heading.addWidget(self._section_label("상수"))
        constants_heading.addStretch()
        self.edit_constants_button = QPushButton("상수 편집")
        self.edit_constants_button.setObjectName("constantsEditButton")
        self.edit_constants_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_constants_button.setMinimumHeight(34)
        constants_heading.addWidget(self.edit_constants_button)
        layout.addLayout(constants_heading)

        constants_card = QFrame()
        constants_card.setObjectName("constantsSummaryCard")
        constants_card_layout = QVBoxLayout(constants_card)
        constants_card_layout.setContentsMargins(13, 10, 13, 10)
        self.constants_summary = QLabel()
        self.constants_summary.setObjectName("constantsSummary")
        self.constants_summary.setWordWrap(True)
        constants_card_layout.addWidget(self.constants_summary)
        layout.addWidget(constants_card)
        layout.addStretch(1)
        return panel

    def _build_queue_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)

        heading_row = QHBoxLayout()
        heading_row.addWidget(self._section_label("비교 그래프 목록"))
        heading_row.addStretch()
        self.add_button = QPushButton("＋  목록에 추가")
        self.add_button.setObjectName("addButton")
        self.add_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_button.setMinimumHeight(36)
        heading_row.addWidget(self.add_button)
        layout.addLayout(heading_row)

        self.history_scroll = QScrollArea()
        self.history_scroll.setObjectName("historyScroll")
        self.history_scroll.setWidgetResizable(True)
        self.history_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.history_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.history_scroll.setMinimumHeight(96)
        self.history_scroll.setMaximumHeight(96)

        self.history_widget = QWidget()
        self.history_layout = QGridLayout(self.history_widget)
        self.history_layout.setContentsMargins(8, 5, 8, 5)
        self.history_layout.setHorizontalSpacing(6)
        self.history_layout.setVerticalSpacing(4)
        self.history_layout.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self.history_scroll.setWidget(self.history_widget)
        layout.addWidget(self.history_scroll)
        return panel

    def _connect_signals(self) -> None:
        self.version_combo.currentIndexChanged.connect(self._selection_changed)
        self.product_group.idClicked.connect(lambda _button_id: self._selection_changed())
        self.settings_button.clicked.connect(self._open_settings)
        self.browse_button.clicked.connect(self._browse_output_directory)
        self.color_button.clicked.connect(self._choose_graph_color)
        self.edit_constants_button.clicked.connect(self._edit_constants)
        self.one_year_button.clicked.connect(lambda: self._set_recent_period(1))
        self.three_year_button.clicked.connect(lambda: self._set_recent_period(3))
        self.major_drawdown_button.clicked.connect(self._set_major_drawdown_period)
        self.all_period_button.clicked.connect(self._set_full_period)
        self.add_button.clicked.connect(self._add_current_series)
        self.run_button.clicked.connect(self._start_backtest)
        self._update_description()

    @staticmethod
    def _section_label(text: str, *, bold: bool = False) -> QLabel:
        label = QLabel(text)
        label.setObjectName("sectionLabelBold" if bold else "sectionLabel")
        return label

    @staticmethod
    def _field_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("fieldLabel")
        return label

    def _date_edit(
        self,
        date: QDate,
        minimum_date: QDate,
        maximum_date: QDate,
    ) -> QDateEdit:
        editor = QDateEdit(date)
        editor.setObjectName("dateEdit")
        editor.setCalendarPopup(True)
        style_market_calendar(editor, self.theme_name)
        editor.setDisplayFormat("yyyy.MM.dd")
        editor.setMinimumDate(minimum_date)
        editor.setMaximumDate(maximum_date)
        editor.setMinimumHeight(40)
        return editor

    def _selected_method(self) -> TradeMethod:
        return self.version_combo.currentData()

    def _selected_product(self) -> str:
        button = self.product_group.checkedButton()
        return button.text() if button is not None else "TQQQ"

    def _open_settings(self) -> None:
        dialog = SettingsDialog(
            self.theme_name,
            self.graph_types,
            self.export_individual_csv,
            self,
        )
        dialog.dataUpdated.connect(self._market_data_updated)
        dialog.themeChanged.connect(self._settings_theme_changed)
        dialog.graphTypesChanged.connect(self._settings_graph_types_changed)
        dialog.individualCsvChanged.connect(self._settings_individual_csv_changed)
        dialog.exec()

    def _settings_theme_changed(self, theme_name: str) -> None:
        theme_name = normalized_theme_name(theme_name)
        if theme_name != self.theme_name:
            self.apply_theme(theme_name)
        settings = QSettings(SETTINGS_ORGANIZATION, APP_TITLE)
        settings.setValue("theme", theme_name)
        settings.sync()

    def _settings_graph_types_changed(self, graph_types) -> None:
        self.graph_types = normalize_graph_types(graph_types)
        settings = QSettings(SETTINGS_ORGANIZATION, APP_TITLE)
        settings.setValue("graph_types", list(self.graph_types))
        settings.sync()

    def _settings_individual_csv_changed(self, enabled: bool) -> None:
        self.export_individual_csv = bool(enabled)
        settings = QSettings(SETTINGS_ORGANIZATION, APP_TITLE)
        settings.setValue("export_individual_csv", self.export_individual_csv)
        settings.sync()

    def _market_data_updated(self) -> None:
        self._reset_market_date_range(self._selected_product(), show_error=False)

    def _selection_changed(self) -> None:
        self._update_description()
        if self.auto_constants_enabled:
            self._apply_recommended_constants()
        else:
            self._update_constants_summary()
        self._update_graph_label_suggestion()

    def _update_description(self) -> None:
        method = self._selected_method()
        self.description_label.setText(f"— {method.description} —")

    def _apply_recommended_constants(self) -> None:
        defaults = get_default_constants(self._selected_product(), self._selected_method())
        self.current_constants = Constants(
            star_reference=defaults.star_reference,
            sell_reference=defaults.sell_reference,
            division_count=defaults.division_count,
            compound=CompoundMode(
                defaults.compound.ratio,
                defaults.compound.is_realtime,
            ),
        )
        self._update_constants_summary()

    def _update_constants_summary(self) -> None:
        constants = self.current_constants
        method = self._selected_method()
        if method == HOLD:
            self.constants_summary.setText(f"초기 자본 ${self.initial_capital:,}")
            return
        if method == ASTRA_1:
            self.constants_summary.setText(astra_constants_summary(constants, self.initial_capital))
            return
        if method in (MISIN_1, MISIN_2):
            self.constants_summary.setText(
                f"분할수 {constants.division_count} · 초기 자본 ${self.initial_capital:,}"
            )
            return
        compound = constants.compound
        if compound.ratio == 0:
            compound_text = "없음"
        else:
            timing = "실시간" if compound.is_realtime else "회차"
            compound_text = f"{compound.ratio * 100:g}% · {timing}"
        self.constants_summary.setText(
            f"별 지점 {constants.star_reference:g}% · "
            f"매도 기준 {constants.sell_reference:g}% · "
            f"분할수 {constants.division_count} · "
            f"복리 {compound_text} · "
            f"초기 자본 ${self.initial_capital:,}"
        )

    def _edit_constants(self) -> None:
        dialog = ConstantsDialog(
            constants=self.current_constants,
            initial_capital=self.initial_capital,
            recommended_constants=get_default_constants(
                self._selected_product(),
                self._selected_method(),
            ),
            auto_recommendation=self.auto_constants_enabled,
            parent=self,
            method=self._selected_method(),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.current_constants = dialog.constants()
        self.initial_capital = dialog.initial_capital()
        self.auto_constants_enabled = dialog.auto_recommendation_enabled()
        self._update_constants_summary()

    def _choose_graph_color(self) -> None:
        dialog = GraphColorDialog(
            self.graph_color,
            [series.color for series in self.queued_series],
            self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.graph_color = dialog.selected_color()
            self._refresh_color_button()

    def _refresh_color_button(self) -> None:
        color = QColor(self.graph_color)
        foreground = "#ffffff" if color.lightness() < 135 else "#20252a"
        self.color_button.setText(f"●  {color.name().upper()}")
        self.color_button.setStyleSheet(
            f"background: {color.name()}; color: {foreground}; "
            "border: 2px solid #34373a; border-radius: 3px; "
            "font-weight: 700; padding: 5px 10px;"
        )

    def _reset_market_date_range(
        self,
        product: str,
        *,
        show_error: bool = True,
    ) -> None:
        try:
            market_start, market_end = market_data_date_range(product)
        except (FileNotFoundError, KeyError, ValueError, OSError) as exc:
            today = QDate.currentDate()
            self.start_date.setDateRange(today, today)
            self.end_date.setDateRange(today, today)
            if show_error:
                QMessageBox.warning(
                    self,
                    "시장 데이터 없음",
                    f"{product} 시장 데이터를 읽을 수 없습니다.\n\n{exc}\n\n"
                    "우상단 설정에서 '새로운 데이터 다운로드'를 눌러 주세요.",
                )
            return
        self.start_date.setDateRange(market_start, market_end)
        self.end_date.setDateRange(market_start, market_end)
        self.start_date.setDate(market_start)
        self.end_date.setDate(market_end)

    def _set_recent_period(self, years: int) -> None:
        market_start = self.start_date.minimumDate()
        market_end = self.end_date.maximumDate()
        start = market_end.addYears(-years)
        if start < market_start:
            start = market_start
        self.start_date.setDate(start)
        self.end_date.setDate(market_end)

    def _set_full_period(self) -> None:
        self.start_date.setDate(self.start_date.minimumDate())
        self.end_date.setDate(self.end_date.maximumDate())

    def _set_major_drawdown_period(self) -> None:
        """Select TQQQ's largest drawdown lasting at least one year."""
        market_start = self.start_date.minimumDate()
        market_end = self.end_date.maximumDate()
        start = max(MAJOR_DRAWDOWN_START, market_start)
        end = min(MAJOR_DRAWDOWN_END, market_end)
        if start > end:
            start = market_start
            end = market_end
        self.start_date.setDate(start)
        self.end_date.setDate(end)

    def _suggested_graph_label(self) -> str:
        return f"{self._selected_product()} · {self._selected_method().name}"

    def _next_available_label(self, base: str) -> str:
        existing = {series.label.casefold() for series in self.queued_series}
        if base.casefold() not in existing:
            return base
        suffix = 2
        while f"{base} ({suffix})".casefold() in existing:
            suffix += 1
        return f"{base} ({suffix})"

    def _update_graph_label_suggestion(self, *, force: bool = False) -> None:
        current = self.graph_label_input.text().strip()
        if force or not current or current == self._last_suggested_label:
            suggestion = self._next_available_label(self._suggested_graph_label())
            self.graph_label_input.setText(suggestion)
            self._last_suggested_label = suggestion

    def _select_next_graph_color(self) -> None:
        used = {QColor(series.color).name() for series in self.queued_series}
        self.graph_color = next(
            (color for color in DEFAULT_GRAPH_COLORS if color not in used),
            DEFAULT_GRAPH_COLORS[len(self.queued_series) % len(DEFAULT_GRAPH_COLORS)],
        )
        self._refresh_color_button()

    def _browse_output_directory(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "결과 저장 폴더 선택",
            self.output_path.text().strip() or str(application_directory()),
        )
        if selected:
            self.output_path.setText(selected)

    def _build_series(self) -> BacktestSeries:
        label = self.graph_label_input.text().strip()
        if not label:
            raise ValueError("그래프 이름을 입력해 주세요.")

        current = self.current_constants
        constants = Constants(
            star_reference=current.star_reference,
            sell_reference=current.sell_reference,
            division_count=current.division_count,
            compound=CompoundMode(
                current.compound.ratio,
                current.compound.is_realtime,
            ),
        )
        return BacktestSeries(
            product=self._selected_product(),
            method=self._selected_method(),
            constants=constants,
            initial_capital=self.initial_capital,
            label=label,
            color=QColor(self.graph_color).name(),
        )

    def _add_current_series(self) -> None:
        try:
            series = self._build_series()
        except ValueError as exc:
            QMessageBox.warning(self, "입력 확인", str(exc))
            return

        if any(
            queued.label.casefold() == series.label.casefold()
            for queued in self.queued_series
        ):
            QMessageBox.warning(
                self,
                "그래프 이름 확인",
                "이미 목록에 있는 그래프 이름입니다. 다른 이름을 입력해 주세요.",
            )
            self.graph_label_input.setFocus()
            self.graph_label_input.selectAll()
            return

        self.queued_series.append(series)
        self._add_queue_item(series)
        self._update_graph_label_suggestion(force=True)
        self._select_next_graph_color()

    def _start_backtest(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return

        if not self.queued_series:
            QMessageBox.warning(
                self,
                "목록 확인",
                "비교할 설정이 없습니다. 먼저 '목록에 추가'를 눌러 주세요.",
            )
            return

        missing_products = sorted(
            {
                series.product
                for series in self.queued_series
                if not market_data_path(series.product).is_file()
            }
        )
        if missing_products:
            QMessageBox.warning(
                self,
                "시장 데이터 없음",
                f"{', '.join(missing_products)} 시장 데이터가 없습니다.\n\n"
                "우상단 설정에서 '새로운 데이터 다운로드'를 먼저 눌러 주세요.",
            )
            return

        if self.start_date.date() > self.end_date.date():
            QMessageBox.warning(
                self,
                "기간 확인",
                "시작일은 종료일보다 늦을 수 없습니다.",
            )
            return

        output_text = self.output_path.text().strip()
        if not output_text:
            QMessageBox.warning(self, "입력 확인", "결과 저장 위치를 입력해 주세요.")
            return
        try:
            output_directory = Path(output_text).expanduser().resolve()
        except OSError as exc:
            QMessageBox.warning(self, "입력 확인", str(exc))
            return

        self.run_button.setEnabled(False)
        self.add_button.setEnabled(False)
        self.settings_button.setEnabled(False)
        self.history_scroll.setEnabled(False)
        self.run_button.setText("비교 백테스트 실행 중…")

        self.worker = BacktestWorker(
            self.queued_series,
            output_directory,
            self.start_date.date().toString("yyyyMMdd"),
            self.end_date.date().toString("yyyyMMdd"),
            self.graph_types,
            self.export_individual_csv,
            self,
        )
        self.worker.succeeded.connect(self._backtest_succeeded)
        self.worker.failed.connect(self._backtest_failed)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def _backtest_succeeded(self, result: dict[str, Any]) -> None:
        summary_lines = "\n".join(
            f"{item['label']}: ${item['final_value']:,.2f}"
            for item in result["summaries"]
        )
        csv_message = (
            f"항목별 CSV: {len(result['csv_paths'])}개"
            if result["csv_paths"]
            else "항목별 CSV: 생성하지 않음"
        )
        QMessageBox.information(
            self,
            "비교 백테스트 완료",
            f"{result['count']}개 설정의 비교 그래프를 만들었습니다.\n\n"
            f"{summary_lines}\n\n"
            f"비교 그래프: {result['graph_path']}\n"
            f"{csv_message}",
        )

    def _backtest_failed(self, message: str) -> None:
        QMessageBox.critical(self, "백테스트 오류", message)

    def _worker_finished(self) -> None:
        self.run_button.setEnabled(True)
        self.add_button.setEnabled(True)
        self.settings_button.setEnabled(True)
        self.history_scroll.setEnabled(True)
        self.run_button.setText("백테스트 실행")
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def _add_queue_item(self, series: BacktestSeries) -> None:
        chip = QFrame()
        chip.setObjectName("historyChip")
        chip.setFixedHeight(34)
        chip.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        chip_layout = QHBoxLayout(chip)
        chip_layout.setContentsMargins(10, 5, 6, 5)
        chip_layout.setSpacing(7)

        color_swatch = QFrame()
        color_swatch.setFixedSize(12, 12)
        color_swatch.setStyleSheet(
            f"background: {series.color}; border: 1px solid #34373a; "
            "border-radius: 6px;"
        )
        label = QLabel(series.label)
        label.setToolTip(series.detail_text())
        remove_button = QToolButton()
        remove_button.setText("×")
        remove_button.setObjectName("removeButton")
        remove_button.setFixedSize(24, 24)
        remove_button.setToolTip("비교 그래프 목록에서 지우기")
        remove_button.clicked.connect(
            lambda _checked=False, item=chip, data=series: self._remove_queue_item(
                item, data
            )
        )

        chip_layout.addWidget(color_swatch)
        chip_layout.addWidget(label)
        chip_layout.addWidget(remove_button)
        self.queue_chips.append((series, chip))
        self._reflow_queue_chips()

    def _reflow_queue_chips(self) -> None:
        while self.history_layout.count():
            self.history_layout.takeAt(0)

        for index, (_series, chip) in enumerate(self.queue_chips):
            row = index // QUEUE_CHIPS_PER_ROW
            column = index % QUEUE_CHIPS_PER_ROW
            self.history_layout.addWidget(chip, row, column)

    def _remove_queue_item(self, chip: QFrame, series: BacktestSeries) -> None:
        self.history_layout.removeWidget(chip)
        chip.deleteLater()
        self.queue_chips = [
            (queued_series, queued_chip)
            for queued_series, queued_chip in self.queue_chips
            if queued_chip is not chip
        ]
        for index, queued in enumerate(self.queued_series):
            if queued is series:
                self.queued_series.pop(index)
                break
        self._reflow_queue_chips()

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(
                self,
                "실행 중",
                "백테스트가 실행 중입니다. 완료 후 창을 닫아 주세요.",
            )
            event.ignore()
            return
        event.accept()

    def apply_theme(self, theme_name: str) -> None:
        self.theme_name = normalized_theme_name(theme_name)
        app = QApplication.instance()
        if app is not None:
            app.setProperty("themeName", self.theme_name)
        self._apply_style()
        for editor_name in ("start_date", "end_date"):
            editor = getattr(self, editor_name, None)
            if editor is not None:
                style_market_calendar(editor, self.theme_name)
                editor.update()

    def _apply_style(self) -> None:
        style_sheet = self.application_style_sheet(self.theme_name)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(style_sheet)
        else:
            self.setStyleSheet(style_sheet)

    @staticmethod
    def application_style_sheet(theme_name: str) -> str:
        checkmark_path = (resource_directory() / "assets" / "check.svg").as_posix()
        style_sheet = (
            """
            QWidget {
                color: #20252a;
                font-family: "Pretendard", "Malgun Gothic", "Segoe UI", sans-serif;
                font-size: 10pt;
                font-weight: 400;
            }
            QWidget#central {
                background: #c7dce8;
            }
            QDialog {
                background: #dbe7ed;
            }
            QFrame#sheet {
                background: #dbe7ed;
                border: 2px solid #25282b;
                border-radius: 3px;
            }
            QLabel#appTitle {
                font-size: 25px;
                font-weight: 700;
                letter-spacing: 1px;
            }
            QLabel#sectionLabel {
                font-size: 20px;
            }
            QLabel#sectionLabelBold {
                font-size: 20px;
                font-weight: 700;
            }
            QLabel#fieldLabel {
                font-size: 16px;
            }
            QLabel#description {
                color: #464841;
                font-size: 13px;
                padding: 3px 4px;
            }
            QLabel#sliderValue {
                font-size: 16px;
            }
            QLabel#dialogTitle {
                font-size: 21px;
                font-weight: 700;
            }
            QLabel#dialogSectionLabel {
                font-size: 15px;
                font-weight: 700;
            }
            QLabel#mutedLabel {
                color: #6b7074;
                padding: 5px 2px;
            }
            QLabel#constantsSummary {
                color: #30363b;
                font-size: 14px;
                line-height: 1.25;
            }
            QFrame#constantsSummaryCard {
                background: #fffef7;
                border: 1px solid #7b858b;
                border-radius: 3px;
            }
            QFrame#divider {
                color: #cbc9bd;
                max-width: 1px;
            }
            QComboBox#versionCombo, QLineEdit#outputPath, QLineEdit#graphLabel,
            QLineEdit#hexInput, QDateEdit#dateEdit {
                background: #fffef7;
                border: 2px solid #34373a;
                border-radius: 2px;
                padding: 7px 10px;
                selection-background-color: #89c2d9;
            }
            QComboBox#versionCombo {
                font-size: 17px;
                padding: 5px 8px;
            }
            QComboBox#versionCombo::drop-down {
                border: none;
                width: 36px;
            }
            QComboBox QAbstractItemView {
                background: #fffef7;
                border: 1px solid #34373a;
                selection-background-color: #89c2d9;
                selection-color: #20252a;
                padding: 4px;
            }
            QPushButton#productButton {
                background: #fffef7;
                border: 2px solid #34373a;
                padding: 7px 16px;
                font-size: 15px;
            }
            QPushButton#productButton:checked {
                background: #89c2d9;
            }
            QPushButton#productButton:hover, QPushButton#compoundButton:hover {
                background: #468faf;
                color: #fffef7;
            }
            QPushButton#productButton:pressed, QPushButton#compoundButton:pressed {
                background: #014f86;
                color: #fffef7;
            }
            QPushButton#browseButton {
                background: #34373a;
                color: white;
                border: 2px solid #34373a;
                border-radius: 2px;
                padding: 6px 13px;
            }
            QPushButton#browseButton:hover {
                background: #505459;
            }
            QPushButton#settingsButton {
                background: #fffef7;
                color: #20252a;
                border: 1px solid #34373a;
                border-radius: 3px;
                padding: 5px 12px;
                font-weight: 700;
            }
            QPushButton#settingsButton:hover {
                background: #89c2d9;
            }
            QPushButton#settingsButton:pressed {
                color: #fffef7;
                background: #2c7da0;
            }
            QPushButton#periodButton, QPushButton#constantsEditButton,
            QPushButton#secondaryButton, QDialogButtonBox QPushButton {
                background: #fffef7;
                color: #20252a;
                border: 1px solid #34373a;
                border-radius: 3px;
                padding: 5px 11px;
            }
            QPushButton#periodButton:hover, QPushButton#constantsEditButton:hover,
            QPushButton#secondaryButton:hover, QDialogButtonBox QPushButton:hover {
                background: #89c2d9;
            }
            QPushButton#periodButton:pressed, QPushButton#constantsEditButton:pressed,
            QPushButton#secondaryButton:pressed, QDialogButtonBox QPushButton:pressed {
                color: #fffef7;
                background: #2c7da0;
            }
            QPushButton#addButton {
                background: #89c2d9;
                color: #20252a;
                border: 2px solid #34373a;
                border-radius: 3px;
                padding: 6px 14px;
                font-size: 18px;
            }
            QPushButton#addButton:hover {
                color: #fffef7;
                background: #2c7da0;
            }
            QPushButton#addButton:pressed {
                color: #fffef7;
                background: #014f86;
            }
            QPushButton#addButton:disabled {
                background: #dedccf;
                color: #858780;
            }
            QPushButton#compoundButton {
                background: #fffef7;
                border: 1px solid #5d605e;
                border-radius: 2px;
                padding: 4px 6px;
                font-size: 11px;
            }
            QPushButton#compoundButton:checked {
                background: #89c2d9;
                border: 2px solid #2d3134;
            }
            QCheckBox#autoConstants, QCheckBox#individualCsv {
                spacing: 9px;
                padding: 3px 0 3px 2px;
            }
            QCheckBox#autoConstants::indicator,
            QCheckBox#individualCsv::indicator {
                width: 16px;
                height: 16px;
                background: #fffef7;
                border: 2px solid #468faf;
                border-radius: 3px;
            }
            QCheckBox#autoConstants::indicator:hover,
            QCheckBox#individualCsv::indicator:hover {
                background: #a9d6e5;
                border-color: #2c7da0;
            }
            QCheckBox#autoConstants::indicator:checked,
            QCheckBox#individualCsv::indicator:checked {
                background: #2c7da0;
                border-color: #014f86;
                image: url("__CHECKMARK_PATH__");
            }
            QCheckBox#autoConstants::indicator:checked:hover,
            QCheckBox#individualCsv::indicator:checked:hover {
                background: #468faf;
            }
            QCheckBox#autoConstants::indicator:checked:pressed,
            QCheckBox#individualCsv::indicator:checked:pressed {
                background: #014f86;
            }
            QCalendarWidget QWidget#qt_calendar_navigationbar {
                background: #014f86;
            }
            QCalendarWidget QToolButton {
                color: #fffef7;
                background: transparent;
                border: none;
                border-radius: 3px;
                padding: 5px 8px;
            }
            QCalendarWidget QToolButton:hover {
                background: #2c7da0;
            }
            QCalendarWidget QToolButton:pressed {
                background: #013a63;
            }
            QCalendarWidget QMenu {
                color: #20252a;
                background: #fffef7;
                border: 1px solid #468faf;
                selection-color: #fffef7;
                selection-background-color: #2c7da0;
            }
            QCalendarWidget QSpinBox {
                color: #fffef7;
                background: #014f86;
                border: 1px solid #61a5c2;
                border-radius: 3px;
                selection-color: #fffef7;
                selection-background-color: #2c7da0;
            }
            QCalendarWidget QAbstractItemView:enabled {
                color: #20252a;
                background: #fffef7;
                alternate-background-color: #a9d6e5;
                selection-color: #fffef7;
                selection-background-color: #2c7da0;
                outline: none;
            }
            QSlider::groove:horizontal {
                height: 6px;
                background: transparent;
                border: none;
                border-radius: 3px;
            }
            QSlider::sub-page:horizontal {
                background: transparent;
            }
            QSlider::add-page:horizontal {
                background: transparent;
            }
            QSlider::handle:horizontal {
                background: #4f4a9b;
                border: 2px solid #2f2b68;
                width: 22px;
                height: 22px;
                margin: -9px 0;
                border-radius: 12px;
            }
            QScrollArea#settingsScroll,
            QScrollArea#settingsScroll > QWidget > QWidget {
                background: transparent;
                border: none;
            }
            QFrame#settingsCard {
                background: #fffef7;
                border: 1px solid #7b858b;
                border-radius: 4px;
            }
            QLabel#settingsDescription {
                color: #464841;
                font-size: 13px;
            }
            QLabel#dataStatus {
                color: #30363b;
                background: #dbe7ed;
                border: 1px solid #89c2d9;
                border-radius: 3px;
                padding: 8px;
            }
            QPushButton#graphTypeOption {
                background: #fffef7;
                color: #20252a;
                border: 2px solid #7b858b;
                border-radius: 3px;
                font-size: 14px;
                font-weight: 700;
            }
            QPushButton#graphTypeOption:hover {
                border-color: #2c7da0;
                background: #a9d6e5;
            }
            QPushButton#graphTypeOption:checked {
                background: #2c7da0;
                color: #fffef7;
                border-color: #014f86;
            }
            QPushButton#blueThemeOption, QPushButton#redThemeOption {
                background: #fffef7;
                color: #20252a;
                border: 2px solid #7b858b;
                border-radius: 3px;
                font-size: 15px;
                font-weight: 700;
            }
            QPushButton#blueThemeOption:hover {
                border-color: rgb(44, 125, 160);
            }
            QPushButton#redThemeOption:hover {
                border-color: #d52c34;
            }
            QPushButton#blueThemeOption:checked {
                background: rgb(44, 125, 160);
                color: #fffef7;
                border-color: rgb(1, 79, 134);
            }
            QPushButton#redThemeOption:checked {
                background: #d52c34;
                color: #fffef7;
                border-color: #8f1d24;
            }
            QPushButton#downloadButton {
                color: #fffef7;
                background: #2c7da0;
                border: 1px solid #25282b;
                border-radius: 3px;
                padding: 6px 12px;
                font-weight: 700;
            }
            QPushButton#downloadButton:hover {
                background: #014f86;
            }
            QPushButton#downloadButton:disabled {
                background: #497283;
                color: #dedccf;
            }
            QScrollArea#historyScroll {
                background: #fffef7;
                border: 2px solid #34373a;
                border-radius: 2px;
            }
            QScrollArea#historyScroll > QWidget > QWidget {
                background: #fffef7;
            }
            QFrame#historyChip {
                background: #dbe7ed;
                border: 1px solid #468faf;
                border-radius: 17px;
            }
            QToolButton#removeButton {
                color: #d52c34;
                background: transparent;
                border: 2px solid #d52c34;
                border-radius: 12px;
                font-size: 18px;
                font-weight: 700;
                padding: 0;
                margin: 0;
            }
            QToolButton#removeButton:hover {
                color: white;
                background: #d52c34;
            }
            QPushButton#runButton {
                color: white;
                background: #2c7da0;
                border: 2px solid #25282b;
                border-radius: 2px;
                font-size: 19px;
                letter-spacing: 2px;
            }
            QPushButton#runButton:hover {
                background: #014f86;
            }
            QPushButton#runButton:pressed {
                background: #013a63;
            }
            QPushButton#runButton:disabled {
                background: #497283;
                color: #6d6d6d;
            }
            """
        )
        style_sheet = style_sheet.replace("__CHECKMARK_PATH__", checkmark_path)
        return themed_style_sheet(style_sheet, theme_name)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setOrganizationName(SETTINGS_ORGANIZATION)
    font_family = load_application_fonts()
    app.setFont(QFont(font_family, 10, QFont.Weight.Normal))
    settings = QSettings(SETTINGS_ORGANIZATION, APP_TITLE)
    theme_name = normalized_theme_name(str(settings.value("theme", DEFAULT_THEME)))
    graph_types = normalize_graph_types(
        settings.value("graph_types", list(DEFAULT_GRAPH_TYPES))
    )
    export_individual_csv = settings.value(
        "export_individual_csv",
        False,
        type=bool,
    )
    window = MainWindow(theme_name, graph_types, export_individual_csv)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
