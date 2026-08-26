from __future__ import annotations

import csv
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QDate, QRectF, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPen, QTextCharFormat
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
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
    QVBoxLayout,
    QWidget,
)

from backtest import BacktestCase, calculate_buy_unit, run_backtest
from methods import IB1, IB2_2, IB3, IB4, get_default_constants
from models import CompoundMode, Constants, State, TradeMethod
from report import export_comparison_graph, export_csv


APP_TITLE = "IB Backtester"
INITIAL_CAPITAL = 20_000
QUEUE_CHIPS_PER_ROW = 5
FONT_REGULAR_FILE = "Pretendard-Regular.otf"
FONT_BOLD_FILE = "Pretendard-Bold.otf"
STRATEGIES = (IB1, IB2_2, IB3, IB4)
STRATEGY_DESCRIPTIONS = {
    "IB1": "최초의 무한매수법",
    "IB2_2": "별지점 매수 + 쿼터손절 매도",
    "IB3": "V2.2를 유연하게 다듬은 반복리 전략",
    "IB4": "별지점 일반모드 + 리버스모드",
}


def application_directory() -> Path:
    """Return the folder beside the executable (or this file in development)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_directory() -> Path:
    """Return the PyInstaller bundle folder when running as a one-file EXE."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def market_data_date_range(product: str) -> tuple[QDate, QDate]:
    """Read the first and last available dates from a bundled market-data CSV."""
    csv_path = resource_directory() / "market_data" / f"{product.upper()}_daily.csv"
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


class EndpointSlider(QSlider):
    """Draw a track whose ends meet the handle center at minimum and maximum."""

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
            painter.setBrush(QColor("#61a5c2"))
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


@dataclass(frozen=True)
class BacktestSeries:
    product: str
    method: TradeMethod
    constants: Constants
    initial_capital: int
    start_date: str
    end_date: str

    def chart_label(self, position: int) -> str:
        return (
            f"#{position} {self.product} {self.method.name} "
            f"(${self.initial_capital:,.0f})"
        )

    def detail_text(self) -> str:
        compound = self.constants.compound
        timing = "실시간" if compound.is_realtime else "회차"
        return (
            f"기간: {self.start_date} ~ {self.end_date}\n"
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
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.series_list = list(series_list)
        self.output_directory = output_directory

    def run(self) -> None:
        try:
            self.output_directory.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            graph_path = self.output_directory / f"comparison_{timestamp}.png"
            chart_results: dict[str, Any] = {}
            csv_paths: list[Path] = []
            summaries: list[dict[str, Any]] = []

            total = len(self.series_list)
            for position, series in enumerate(self.series_list, start=1):
                self.statusChanged.emit(
                    f"{position}/{total} · {series.product} {series.method.name} 계산 중…"
                )
                csv_path = (
                    resource_directory()
                    / "market_data"
                    / f"{series.product}_daily.csv"
                )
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
                    buy_unit=calculate_buy_unit(csv_path, series.start_date),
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
                    start_date=series.start_date,
                    end_date=series.end_date,
                )
                state, result = all_results[case_name][series.method.name]
                label = series.chart_label(position)
                chart_results[label] = result

                csv_name = (
                    f"{position:02d}_{series.product}_{series.method.key}_"
                    f"{series.start_date}_{series.end_date}_{timestamp}.csv"
                )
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
            export_comparison_graph(chart_results, graph_path)
            self.succeeded.emit(
                {
                    "count": total,
                    "graph_path": graph_path,
                    "csv_paths": csv_paths,
                    "summaries": summaries,
                }
            )
        except Exception as exc:  # The message is shown safely in the GUI thread.
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.worker: BacktestWorker | None = None
        self.queued_series: list[BacktestSeries] = []
        self.queue_chips: list[tuple[BacktestSeries, QFrame]] = []

        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(980, 680)
        self.resize(1080, 730)
        self._build_ui()
        self._apply_style()
        self._connect_signals()
        self._apply_recommended_constants()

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
        sheet_layout.addLayout(title_row)

        upper = QHBoxLayout()
        upper.setSpacing(34)
        upper.addWidget(self._build_left_panel(), 4)
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setObjectName("divider")
        upper.addWidget(divider)
        upper.addWidget(self._build_constants_panel(), 7)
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
        for strategy in STRATEGIES:
            self.version_combo.addItem(strategy.name, strategy)
        self.version_combo.setCurrentIndex(len(STRATEGIES) - 1)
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

    def _build_constants_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        layout.addWidget(self._section_label("상수", bold=True))
        constants_grid = QGridLayout()
        constants_grid.setHorizontalSpacing(30)
        constants_grid.setVerticalSpacing(8)

        star_box = QWidget()
        star_layout = QVBoxLayout(star_box)
        star_layout.setContentsMargins(0, 0, 0, 0)
        star_layout.setSpacing(4)
        star_layout.addWidget(self._field_label("별 기준값"))
        self.star_slider = ValueSlider(0, 40, 15, step=1, integer=True)
        star_layout.addWidget(self.star_slider)
        constants_grid.addWidget(star_box, 0, 0)

        sell_box = QWidget()
        sell_layout = QVBoxLayout(sell_box)
        sell_layout.setContentsMargins(0, 0, 0, 0)
        sell_layout.setSpacing(4)
        sell_layout.addWidget(self._field_label("지정가 매도 기준값"))
        self.sell_slider = ValueSlider(0, 50, 15, step=1, integer=True)
        sell_layout.addWidget(self.sell_slider)
        constants_grid.addWidget(sell_box, 0, 1)

        division_box = QWidget()
        division_layout = QVBoxLayout(division_box)
        division_layout.setContentsMargins(0, 0, 0, 0)
        division_layout.setSpacing(4)
        division_layout.addWidget(self._field_label("분할수"))
        self.division_slider = ValueSlider(8, 80, 40, step=4, integer=True)
        division_layout.addWidget(self.division_slider)
        constants_grid.addWidget(division_box, 1, 0)

        capital_box = QWidget()
        capital_layout = QVBoxLayout(capital_box)
        capital_layout.setContentsMargins(0, 0, 0, 0)
        capital_layout.setSpacing(4)
        capital_layout.addWidget(self._field_label("초기 자본"))
        self.capital_slider = ValueSlider(
            10_000,
            200_000,
            INITIAL_CAPITAL,
            step=10_000,
            integer=True,
            prefix="$",
            thousands=True,
            label_width=100,
        )
        capital_layout.addWidget(self.capital_slider)
        constants_grid.addWidget(capital_box, 1, 1)

        compound_box = QWidget()
        compound_box.setMinimumHeight(96)
        compound_layout = QVBoxLayout(compound_box)
        compound_layout.setContentsMargins(0, 0, 0, 0)
        compound_layout.setSpacing(4)
        compound_layout.addWidget(self._field_label("복리"))
        self.compound_selector = CompoundSelector()
        compound_layout.addWidget(self.compound_selector)
        constants_grid.addWidget(compound_box, 2, 0, 1, 2)

        constants_grid.setColumnStretch(0, 1)
        constants_grid.setColumnStretch(1, 1)
        layout.addLayout(constants_grid)

        layout.addSpacing(8)
        self.auto_constants = QCheckBox("전략 변경 시 추천 상수값 자동 반영")
        self.auto_constants.setObjectName("autoConstants")
        self.auto_constants.setChecked(True)
        auto_constants_row = QHBoxLayout()
        auto_constants_row.setContentsMargins(2, 0, 0, 0)
        auto_constants_row.addWidget(self.auto_constants)
        auto_constants_row.addStretch()
        layout.addLayout(auto_constants_row)

        date_row = QHBoxLayout()
        date_row.setSpacing(28)
        market_start, market_end = market_data_date_range("TQQQ")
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
        date_row.addStretch()
        layout.addLayout(date_row)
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
        self.history_scroll.setMinimumHeight(76)
        self.history_scroll.setMaximumHeight(76)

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
        self.browse_button.clicked.connect(self._browse_output_directory)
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

    @staticmethod
    def _date_edit(
        date: QDate,
        minimum_date: QDate,
        maximum_date: QDate,
    ) -> QDateEdit:
        editor = QDateEdit(date)
        editor.setObjectName("dateEdit")
        editor.setCalendarPopup(True)
        calendar = editor.calendarWidget()
        sunday_format = QTextCharFormat()
        sunday_format.setForeground(QColor("#01497c"))
        saturday_format = QTextCharFormat()
        saturday_format.setForeground(QColor("#2a6f97"))
        calendar.setWeekdayTextFormat(Qt.DayOfWeek.Sunday, sunday_format)
        calendar.setWeekdayTextFormat(Qt.DayOfWeek.Saturday, saturday_format)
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

    def _selection_changed(self) -> None:
        self._update_description()
        if self.auto_constants.isChecked():
            self._apply_recommended_constants()

    def _update_description(self) -> None:
        method = self._selected_method()
        description = STRATEGY_DESCRIPTIONS.get(method.key, method.description)
        self.description_label.setText(f"— {description} —")

    def _apply_recommended_constants(self) -> None:
        defaults = get_default_constants(self._selected_product(), self._selected_method())
        self.star_slider.set_value(defaults.star_reference)
        self.sell_slider.set_value(defaults.sell_reference)
        self.division_slider.set_value(defaults.division_count)
        self.compound_selector.set_value(defaults.compound)

    def _browse_output_directory(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "결과 저장 폴더 선택",
            self.output_path.text().strip() or str(application_directory()),
        )
        if selected:
            self.output_path.setText(selected)

    def _build_series(self) -> BacktestSeries:
        if self.start_date.date() > self.end_date.date():
            raise ValueError("시작일은 종료일보다 늦을 수 없습니다.")

        compound = self.compound_selector.value()
        constants = Constants(
            star_reference=float(self.star_slider.value()),
            sell_reference=float(self.sell_slider.value()),
            division_count=int(self.division_slider.value()),
            compound=compound,
        )
        return BacktestSeries(
            product=self._selected_product(),
            method=self._selected_method(),
            constants=constants,
            initial_capital=int(self.capital_slider.value()),
            start_date=self.start_date.date().toString("yyyyMMdd"),
            end_date=self.end_date.date().toString("yyyyMMdd"),
        )

    def _add_current_series(self) -> None:
        try:
            series = self._build_series()
        except ValueError as exc:
            QMessageBox.warning(self, "입력 확인", str(exc))
            return

        self.queued_series.append(series)
        self._add_queue_item(series)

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
        self.history_scroll.setEnabled(False)
        self.run_button.setText("비교 백테스트   실행 중…")

        self.worker = BacktestWorker(
            self.queued_series,
            output_directory,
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
        QMessageBox.information(
            self,
            "비교 백테스트 완료",
            f"{result['count']}개 설정의 비교 그래프를 만들었습니다.\n\n"
            f"{summary_lines}\n\n"
            f"비교 그래프: {result['graph_path']}\n"
            f"항목별 CSV: {len(result['csv_paths'])}개",
        )

    def _backtest_failed(self, message: str) -> None:
        QMessageBox.critical(self, "백테스트 오류", message)

    def _worker_finished(self) -> None:
        self.run_button.setEnabled(True)
        self.add_button.setEnabled(True)
        self.history_scroll.setEnabled(True)
        self.run_button.setText("백테스트   실행")
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def _add_queue_item(self, series: BacktestSeries) -> None:
        chip = QFrame()
        chip.setObjectName("historyChip")
        chip.setMinimumHeight(25)
        chip.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        chip_layout = QHBoxLayout(chip)
        chip_layout.setContentsMargins(9, 2, 4, 2)
        chip_layout.setSpacing(5)

        label = QLabel(
            f"{series.method.name} · {series.product} · ${series.initial_capital:,}"
        )
        label.setToolTip(series.detail_text())
        remove_button = QPushButton("−")
        remove_button.setObjectName("removeButton")
        remove_button.setFixedSize(18, 18)
        remove_button.setToolTip("비교 그래프 목록에서 지우기")
        remove_button.clicked.connect(
            lambda _checked=False, item=chip, data=series: self._remove_queue_item(
                item, data
            )
        )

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

    def _apply_style(self) -> None:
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
            QFrame#divider {
                color: #cbc9bd;
                max-width: 1px;
            }
            QComboBox#versionCombo, QLineEdit#outputPath, QDateEdit#dateEdit {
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
            QCheckBox#autoConstants {
                spacing: 9px;
                padding: 3px 0 3px 2px;
            }
            QCheckBox#autoConstants::indicator {
                width: 16px;
                height: 16px;
                background: #fffef7;
                border: 2px solid #468faf;
                border-radius: 3px;
            }
            QCheckBox#autoConstants::indicator:hover {
                background: #a9d6e5;
                border-color: #2c7da0;
            }
            QCheckBox#autoConstants::indicator:checked {
                background: #2c7da0;
                border-color: #014f86;
                image: url("__CHECKMARK_PATH__");
            }
            QCheckBox#autoConstants::indicator:checked:hover {
                background: #468faf;
            }
            QCheckBox#autoConstants::indicator:checked:pressed {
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
                border-radius: 12px;
            }
            QPushButton#removeButton {
                color: #d52c34;
                background: transparent;
                border: 2px solid #d52c34;
                border-radius: 12px;
                font-size: 19px;
                padding-bottom: 3px;
            }
            QPushButton#removeButton:hover {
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
        self.setStyleSheet(style_sheet.replace("__CHECKMARK_PATH__", checkmark_path))


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    font_family = load_application_fonts()
    app.setFont(QFont(font_family, 10, QFont.Weight.Normal))
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
