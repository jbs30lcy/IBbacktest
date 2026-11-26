from __future__ import annotations

import sys
from bisect import bisect_left, bisect_right
from copy import copy
from dataclasses import dataclass
from datetime import date
from math import isfinite
from pathlib import Path

import pandas as pd
from PyQt6.QtCore import QDate, QElapsedTimer, QPointF, QRectF, QSettings, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QKeySequence, QPainter, QPen, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from backtest import calculate_buy_unit, load_market_data
from engine import daily_prices, fill_order, prepare_trade
from get_data import MARKET_TICKERS
from methods import ASTRA_1, HOLD, LOCbuy, LOCsell, Order, get_default_constants
from models import Constants, Prices, State, TradeMethod
from ui import (
    APP_TITLE as BACKTESTER_TITLE,
    DEFAULT_THEME,
    INITIAL_CAPITAL,
    SETTINGS_ORGANIZATION,
    STRATEGIES,
    ConstantsDialog,
    MainWindow as BacktesterWindow,
    SettingsDialog,
    astra_constants_summary,
    load_application_fonts,
    market_data_path,
    normalized_theme_name,
    style_market_calendar,
    themed_color,
)

APP_TITLE = "IBviewer"
BUY_COLOR = "#a53336"
SELL_COLOR = "#215c93"
ANIMATION_MS = 2100
EXCEL_START_DATE = QDate(2026, 1, 8)
EXCEL_SUFFIXES = {".xlsx", ".xlsm", ".xls", ".xlsb"}


@dataclass(frozen=True)
class Signal:
    previous_close: float
    orders: tuple[Order, ...]


def read_signals(rows: pd.DataFrame) -> dict[date, Signal]:
    signals = {}
    order_columns = (LOCbuy, LOCbuy, LOCsell, LOCsell, LOCsell)
    for row_number, row in enumerate(rows.reindex(columns=range(12)).itertuples(
        index=False, name=None
    ), start=1):
        raw_date, previous_close, *cells = row
        if all(pd.isna(value) or value == "" for value in row):
            continue
        try:
            if isinstance(raw_date, (int, float)) and 20_000 <= raw_date < 100_000:
                day = pd.to_datetime(raw_date, unit="D", origin="1899-12-30").date()
            else:
                day = pd.Timestamp(str(raw_date)).date()
            if pd.isna(day):
                raise ValueError("날짜 없음")
        except (TypeError, ValueError, OverflowError):
            if not signals and isinstance(raw_date, str):
                continue
            raise ValueError(f"{row_number}행 A열의 날짜를 확인해 주세요.") from None
        if day in signals:
            raise ValueError(f"{row_number}행에 중복 거래일 {day}이 있습니다.")
        try:
            previous_close = float(str(previous_close).replace(",", ""))
            if not isfinite(previous_close) or previous_close <= 0:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError(f"{row_number}행 B열에 전일 종가를 입력해 주세요.") from None

        orders = []
        for slot, make_order in enumerate(order_columns):
            price, quantity = cells[2 * slot:2 * slot + 2]
            if pd.isna(quantity) or quantity == "":
                continue
            try:
                quantity = float(str(quantity).replace(",", ""))
                if quantity == 0:
                    continue
                price = float(str(price).replace(",", ""))
                if not quantity.is_integer() or quantity < 0 or not isfinite(price) or price <= 0:
                    raise ValueError
            except (TypeError, ValueError):
                column = chr(ord("C") + 2 * slot)
                raise ValueError(
                    f"{row_number}행 {column}·{chr(ord(column) + 1)}열의 가격과 수량을 확인해 주세요."
                ) from None
            orders.append(make_order(price, quantity=int(quantity)))
        signals[day] = Signal(previous_close, tuple(orders))
    if not signals:
        raise ValueError("A열에 거래일이 들어 있는 주문 행을 찾지 못했습니다.")
    return signals


@dataclass(frozen=True)
class OrderEvent:
    index: int
    time: float
    price: float
    order: Order | None
    cash: float
    average_price: float


@dataclass(frozen=True)
class ReplayDay:
    prices: Prices
    orders: list[Order]
    events: list[OrderEvent]
    opening_state: State
    closing_state: State


def trigger_order(order: Order, path: tuple[float, ...]) -> tuple[float, float] | None:
    match order["method"]:
        case "MOO":
            return 0, path[0]
        case "MOC":
            return 3, path[-1]

    limit = order["price"]
    buys = order["type"] == "buy"

    def marketable(price: float) -> bool:
        return price <= limit if buys else price >= limit

    if order["method"] == "LOC":
        return (3, path[-1]) if marketable(path[-1]) else None
    if marketable(path[0]):
        return 0, path[0]
    for step, (first, last) in enumerate(zip(path, path[1:])):
        if marketable(last):
            return step + (limit - first) / (last - first), limit
    return None


def replay_day(
    state: State,
    data: pd.DataFrame,
    row: int,
    method: TradeMethod | None,
    constants: Constants | None,
    signal: Signal | None,
) -> ReplayDay:
    orders = []
    if method is not None and state.wait_t >= state.interval - 1:
        assert constants is not None
        current, prices, orders = prepare_trade(state, constants, data, row, method)
    else:
        current = copy(state)
        prices = daily_prices(data, row)
        if signal is not None:
            prices.previous_close = signal.previous_close
            orders = list(signal.orders)
    opening_state = copy(current)
    path = (prices.open, prices.high, prices.low, prices.close)
    scheduled = []
    for index, order in enumerate(orders):
        trigger = trigger_order(order, path)
        if trigger is not None:
            time, price = trigger
            # Market orders have opening priority, and LO executes before closing orders.
            phase = {"MOO": 0, "LO": 1, "MOC": 2, "LOC": 2}[order["method"]]
            scheduled.append((time, phase, index, price))

    events = []
    executed = []
    for time, _, index, price in sorted(scheduled):
        order = orders[index].copy()
        filled = fill_order(current, order, price)
        if filled:
            executed.append(order)
        events.append(OrderEvent(
            index, time, price, order if filled else None, current.actual_cash, current.average_price,
        ))

    if method is not None:
        if state.wait_t >= state.interval - 1:
            method.settle(current, executed, constants, prices)
            current.wait_t = 0
        else:
            current.wait_t += 1
    return ReplayDay(prices, orders, events, opening_state, current)


class ReplaySession:
    def __init__(
        self,
        product: str,
        method: TradeMethod | None,
        constants: Constants | None,
        capital: int,
        signals: dict[date, Signal] | None,
    ) -> None:
        self.path = market_data_path(product)
        self.data = load_market_data(self.path, adjust_prices=bool(method and method.adjust_prices))
        self.method = method
        self.constants = constants
        self.capital = capital
        self.signals = signals or {}
        market_dates = self.data["Date"].dt.date.tolist()
        if signals is None:
            self.first_row, self.last_row = 0, len(market_dates)
        else:
            self.first_row = bisect_left(market_dates, min(signals))
            self.last_row = bisect_right(market_dates, max(signals), lo=self.first_row)
        self.dates = market_dates[self.first_row:self.last_row]
        self.unmatched_dates = self.signals.keys() - set(self.dates)
        if not self.dates or (self.signals and len(self.unmatched_dates) == len(self.signals)):
            raise ValueError("선택한 종목의 시세와 겹치는 거래일이 없습니다.")
        self.days: list[ReplayDay] = []

    def reset(self, start: int) -> None:
        self.start = start
        self.days.clear()
        buy_unit = calculate_buy_unit(self.path, self.dates[start]) if self.method else 1
        self.state = State(
            profit=0, initial_capital=self.capital, capital=self.capital, cash=self.capital,
            quantity=0, average_price=0, t=0, buy_unit=buy_unit, mode="normal",
        )

    def day(self, index: int) -> ReplayDay:
        while len(self.days) <= index - self.start:
            position = self.start + len(self.days)
            day = replay_day(
                self.state, self.data, self.first_row + position, self.method, self.constants,
                self.signals.get(self.dates[position]),
            )
            self.days.append(day)
            self.state = day.closing_state
        return self.days[index - self.start]


def label(text: str, style: str) -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(style)
    return widget


def button(text: str, style: str = "secondaryButton") -> QPushButton:
    widget = QPushButton(text)
    widget.setObjectName(style)
    widget.setMinimumHeight(38)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


def order_color(order: Order) -> QColor:
    return QColor(BUY_COLOR if order["type"] == "buy" else SELL_COLOR)


class ReplayChart(QWidget):
    def __init__(self, theme: str) -> None:
        super().__init__()
        self.setMinimumHeight(245)
        self.accent = QColor(themed_color("#2c7da0", theme))
        self.mode = "candle"
        self.day: ReplayDay | None = None
        self.time = -1.0
        self.pulse_time = -1.0

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#fffef7"))
        if self.day is None:
            return

        prices = self.day.prices
        path = (prices.open, prices.high, prices.low, prices.close)
        values = list(path)
        if prices.previous_close is not None:
            values.append(prices.previous_close)
        values.extend(order["price"] for order in self.day.orders if "price" in order)
        lower, upper = min(values), max(values)
        spread = upper - lower
        padding = spread * 0.05 if spread else max(0.01, upper * 0.01)
        low, high = lower - padding, upper + padding
        plot = QRectF(82, 20, self.width() - 142, self.height() - 61)

        def point(time: float, price: float) -> QPointF:
            return QPointF(
                plot.left() + time / 3 * plot.width(),
                plot.bottom() - (price - low) / (high - low) * plot.height(),
            )

        for fraction in range(5):
            price = upper - spread * fraction / 4 if spread else high - (high - low) * fraction / 4
            y = point(0, price).y()
            painter.setPen(QColor("#d8dcdd"))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor("#464841"))
            painter.drawText(QRectF(6, y - 9, 70, 18), Qt.AlignmentFlag.AlignRight, f"{price:,.2f}")
        painter.setPen(QColor("#7b858b"))
        painter.drawRect(plot)
        for step, caption in enumerate(("시가", "고가", "저가", "종가")):
            x = point(step, lower).x()
            if self.time >= step:
                caption += f"\n{path[step]:,.2f}"
            painter.drawText(
                QRectF(x - 45, plot.bottom() + 6, 90, 34),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                caption,
            )

        if prices.previous_close is not None:
            y = point(0, prices.previous_close).y()
            painter.setPen(QPen(QColor("#59656d"), 2, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.drawText(
                QRectF(plot.right() + 8, y - 16, 48, 34),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                f"전일\n{prices.previous_close:,.2f}",
            )

        for order in self.day.orders:
            if "price" not in order:
                continue
            y = point(0, order["price"]).y()
            color = order_color(order)
            if order["method"] == "LOC":
                painter.setPen(QPen(color, 3))
                painter.drawLine(QPointF(plot.right() - 22, y), QPointF(plot.right(), y))
                painter.setBrush(color)
                painter.drawEllipse(QPointF(plot.right(), y), 5, 5)
                painter.setBrush(Qt.BrushStyle.NoBrush)
            else:
                painter.setPen(QPen(color, 2, Qt.PenStyle.DashLine))
                painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))

        if self.time < 0:
            return
        step = min(int(self.time), 2)
        value = path[step] + (path[step + 1] - path[step]) * (self.time - step)
        if self.mode == "line":
            painter.setPen(QPen(self.accent, 3))
            points = [point(index, path[index]) for index in range(step + 1)]
            points.append(point(self.time, value))
            painter.drawPolyline(*points)
            painter.setBrush(self.accent)
            painter.drawEllipse(points[-1], 4, 4)
        else:
            known_prices = (*path[:step + 1], value)
            left = plot.left()
            width = point(self.time, value).x() - left
            center = left + width / 2
            color = QColor(BUY_COLOR if value >= prices.open else SELL_COLOR)
            painter.setPen(QPen(color, 2))
            painter.drawLine(
                QPointF(center, point(0, min(known_prices)).y()),
                QPointF(center, point(0, max(known_prices)).y()),
            )
            y_open, y_now = point(0, prices.open).y(), point(0, value).y()
            body = QColor(color)
            body.setAlpha(125)
            painter.setBrush(body)
            painter.drawRect(QRectF(left, min(y_open, y_now), width, max(2, abs(y_open - y_now))))

        marker_counts: dict[tuple[float, float], int] = {}
        for fill in self.day.events:
            if fill.time > self.time or fill.order is None:
                continue
            position = point(fill.time, fill.price)
            key = (fill.time, fill.price)
            count = marker_counts.get(key, 0)
            marker_counts[key] = count + 1
            position.setX(position.x() + 11 * count * (1 if fill.time < 1.5 else -1))
            color = order_color(fill.order)
            age = self.pulse_time - fill.time
            if age < 0.3:
                ring = QColor(color)
                ring.setAlpha(int(200 * (1 - age / 0.3)))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(ring, 2))
                painter.drawEllipse(position, 6 + 29 * age, 6 + 29 * age)
            painter.setPen(QPen(QColor("#fffef7"), 1))
            painter.setBrush(color)
            painter.drawEllipse(position, 5, 5)


class ViewerWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        preferences = QSettings(SETTINGS_ORGANIZATION, BACKTESTER_TITLE)
        theme = normalized_theme_name(str(preferences.value("theme", DEFAULT_THEME)))
        self.theme = theme
        self.setStyleSheet(BacktesterWindow.application_style_sheet(theme))
        QApplication.instance().setProperty("themeName", theme)
        self.preferences = QSettings(SETTINGS_ORGANIZATION, APP_TITLE)
        self.signals: dict[date, Signal] | None = None
        self.workbook_label = ""
        self.session: ReplaySession | None = None
        self.current_index = 0
        self.constants: Constants | None = None
        self.initial_capital = INITIAL_CAPITAL
        self.auto_constants = True
        self.clock = QElapsedTimer()
        self.timer = QTimer(self, interval=16)
        self.timer.timeout.connect(self._advance_animation)

        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(960, 680)
        self.resize(1160, 780)
        self._build_ui(theme)

    def _build_ui(self, theme: str) -> None:
        central = QWidget()
        central.setObjectName("central")
        root = QVBoxLayout(central)
        root.setContentsMargins(22, 22, 22, 22)
        sheet = QFrame()
        sheet.setObjectName("sheet")
        layout = QVBoxLayout(sheet)
        layout.setContentsMargins(26, 18, 26, 20)
        layout.setSpacing(14)
        root.addWidget(sheet)
        self.setCentralWidget(central)

        title = QHBoxLayout()
        title.addWidget(label(APP_TITLE, "appTitle"))
        title.addStretch()
        self.product = QComboBox()
        self.product.setObjectName("versionCombo")
        self.product.addItems(MARKET_TICKERS)
        self.product.setToolTip("시세를 가져올 종목")
        title.addWidget(self.product)
        self.strategy = QComboBox()
        self.strategy.setObjectName("versionCombo")
        self.strategy.setMaxVisibleItems(6)
        self.strategy.addItem("규칙 선택")
        for strategy in STRATEGIES:
            self.strategy.addItem(strategy.name, strategy)
        title.addWidget(self.strategy)
        self.file_button = button("엑셀 파일 선택", "browseButton")
        title.addWidget(self.file_button)
        self.clear_button = button("선택 해제")
        self.clear_button.hide()
        title.addWidget(self.clear_button)
        self.title_settings = self._settings_button()
        title.addWidget(self.title_settings)
        layout.addLayout(title)

        self.content = QWidget()
        content = QHBoxLayout(self.content)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(16)
        layout.addWidget(self.content, 1)
        self.content.hide()
        self.empty_space = QWidget()
        layout.addWidget(self.empty_space, 1)

        main = QVBoxLayout()
        controls = QHBoxLayout()
        controls.addWidget(label("초기 날짜", "fieldLabel"))
        self.start_date = QDateEdit(calendarPopup=True)
        self.start_date.setObjectName("dateEdit")
        self.start_date.setDisplayFormat("yyyy.MM.dd")
        self.start_date.setMinimumHeight(40)
        style_market_calendar(self.start_date, theme)
        controls.addWidget(self.start_date)
        controls.addSpacing(12)
        self.previous = button("‹")
        self.previous.setToolTip("이전 거래일 (←)")
        controls.addWidget(self.previous)
        self.target_date = label("", "fieldLabel")
        self.target_date.setToolTip("현재 날짜")
        self.target_date.setMinimumWidth(138)
        self.target_date.setAlignment(Qt.AlignmentFlag.AlignCenter)
        controls.addWidget(self.target_date)
        self.next = button("›")
        self.next.setToolTip("다음 거래일 (→)")
        controls.addWidget(self.next)
        controls.addStretch()
        self.play = button("▶  재생", "runButton")
        self.play.setFixedWidth(132)
        self.play.setStyleSheet(
            "QPushButton#runButton {font-size: 16px; letter-spacing: 0; padding: 0 10px;}"
        )
        controls.addWidget(self.play)
        main.addLayout(controls)

        self.notice = label("", "description")
        self.notice.setWordWrap(True)
        self.notice.hide()
        main.addWidget(self.notice)
        self.chart = ReplayChart(theme)
        self.chart.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.chart.mode = str(self.preferences.value("chart", "candle"))
        main.addWidget(self.chart, 1)

        self.order_table = QTableWidget(0, 6)
        self.order_table.setHorizontalHeaderLabels(("주문", "지정가", "주수", "금액", "상태", "체결가"))
        self.order_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.order_table.verticalHeader().hide()
        self.order_table.verticalHeader().setDefaultSectionSize(23)
        self.order_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.order_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.order_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.order_table.setMaximumHeight(150)
        main.addWidget(self.order_table)
        self.no_orders = label("이 거래일에는 주문이 없습니다.", "description")
        main.addWidget(self.no_orders)
        content.addLayout(main, 1)

        side = QWidget()
        side.setFixedWidth(174)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(12)
        settings = self._settings_button()
        side_layout.addWidget(settings)

        self.constants_card = QFrame()
        constants_layout = self._side_card(side_layout, "상수 변경", self.constants_card)
        self.constants_summary = label("", "constantsSummary")
        self.constants_summary.setWordWrap(True)
        constants_layout.addWidget(self.constants_summary)
        edit_constants = button("상수 편집")
        constants_layout.addWidget(edit_constants)

        funds_layout = self._side_card(side_layout, "자금 표시", stretch=1)
        funds = QHBoxLayout()
        funds.setContentsMargins(6, 8, 6, 8)
        self.fund_bar = QProgressBar()
        self.fund_bar.setOrientation(Qt.Orientation.Vertical)
        self.fund_bar.setRange(0, 1000)
        self.fund_bar.setTextVisible(False)
        accent = themed_color("#2c7da0", theme)
        self.fund_bar.setStyleSheet(
            "QProgressBar {background: #fffef7; border: 1px solid #7b858b; border-radius: 3px;}"
            f"QProgressBar::chunk {{background: {accent};}}"
        )
        self.fund_bar.setFixedWidth(24)
        self.fund_bar.setMinimumHeight(112)
        funds.addWidget(self.fund_bar)
        fund_labels = QVBoxLayout()
        fund_labels.addStretch()
        self.fund_percent = label("", "sectionLabelBold")
        self.fund_cash = label("", "constantsSummary")
        self.average_price = label("평단가 —", "constantsSummary")
        fund_labels.addWidget(self.fund_percent)
        fund_labels.addWidget(self.fund_cash)
        fund_labels.addWidget(self.average_price)
        fund_labels.addStretch()
        funds.addLayout(fund_labels)
        funds_layout.addLayout(funds, 1)
        content.addWidget(side)

        self.strategy.currentIndexChanged.connect(self._strategy_changed)
        self.product.currentIndexChanged.connect(self._product_changed)
        self.file_button.clicked.connect(self._select_file)
        self.clear_button.clicked.connect(self._clear_source)
        self.title_settings.clicked.connect(self._open_settings)
        settings.clicked.connect(self._open_settings)
        edit_constants.clicked.connect(self._edit_constants)
        self.start_date.dateChanged.connect(self._start_changed)
        self.previous.clicked.connect(lambda: self._move(-1))
        self.next.clicked.connect(lambda: self._move(1))
        self.play.clicked.connect(self._start_animation)
        for key, offset in ((Qt.Key.Key_Left, -1), (Qt.Key.Key_Right, 1)):
            shortcut = QShortcut(QKeySequence(key), self.content)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda offset=offset: self._move(offset))

    @staticmethod
    def _settings_button() -> QPushButton:
        settings = button("⚙  설정", "settingsButton")
        settings.setMinimumHeight(36)
        return settings

    @staticmethod
    def _side_card(
        layout: QVBoxLayout, title: str, card: QFrame | None = None, *, stretch: int = 0
    ) -> QVBoxLayout:
        if card is None:
            card = QFrame()
        card.setObjectName("settingsCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 11, 14, 12)
        card_layout.addWidget(label(title, "dialogSectionLabel"))
        layout.addWidget(card, stretch)
        return card_layout

    def _strategy_changed(self) -> None:
        if self.strategy.currentData() is None:
            self._clear_source()
            return
        self._apply_defaults()
        self._load_session()

    def _product_changed(self) -> None:
        if self.strategy.currentData() is not None:
            self._apply_defaults()
        self._load_session()

    def _apply_defaults(self) -> None:
        if self.constants is None or self.auto_constants:
            self.constants = get_default_constants(self.product.currentText(), self.strategy.currentData())

    def _select_file(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "엑셀 주문 파일 선택", "", "Excel 파일 (*.xlsx *.xlsm *.xls *.xlsb)"
        )
        if not filename:
            return
        if Path(filename).suffix.lower() not in EXCEL_SUFFIXES:
            QMessageBox.warning(self, "엑셀 파일 확인", "Excel 파일을 선택해 주세요.")
            return
        try:
            with pd.ExcelFile(filename, engine="calamine") as workbook:
                if len(workbook.sheet_names) == 1:
                    sheet = workbook.sheet_names[0]
                else:
                    sheet, accepted = QInputDialog.getItem(
                        self, "주문 시트 선택", "A~L열에 주문이 있는 시트를 선택하세요.",
                        workbook.sheet_names, 0, False,
                    )
                    if not accepted:
                        return
                signals = read_signals(workbook.parse(sheet, header=None))
        except Exception as exc:
            QMessageBox.warning(self, "엑셀 파일 확인", str(exc))
            return
        self.signals = signals
        self.product.blockSignals(True)
        self.product.setCurrentText("SOXL")
        self.product.blockSignals(False)
        self.workbook_label = f"{Path(filename).name} · {sheet}"
        self.file_button.setText("엑셀 변경")
        self.file_button.setToolTip(f"{filename} · {sheet}")
        self._load_session()

    def _clear_source(self) -> None:
        self.strategy.blockSignals(True)
        self.strategy.setCurrentIndex(0)
        self.strategy.blockSignals(False)
        self.signals = None
        self.file_button.setText("엑셀 파일 선택")
        self.file_button.setToolTip("")
        self._load_session()

    def _load_session(self, *, keep_dates: bool = False) -> None:
        self.timer.stop()
        self.chart.day = None
        self.chart.update()
        method = self.strategy.currentData()
        active = method is not None or self.signals is not None
        self.content.setVisible(active)
        self.empty_space.setVisible(not active)
        self.title_settings.setVisible(not active)
        self.clear_button.setVisible(active)
        self.constants_card.setVisible(method is not None)
        self.file_button.setEnabled(method is None)
        self.strategy.setEnabled(self.signals is None)
        self.product.setEnabled(self.signals is None)
        old_start = self.start_date.date() if keep_dates and self.session is not None else None
        old_target = self.session.dates[self.current_index] if old_start is not None else None
        self.session = None
        if not active:
            return
        if method is not None:
            self._update_constants_summary()
        try:
            self.session = ReplaySession(
                self.product.currentText(), method, self.constants,
                self.initial_capital if method is not None else INITIAL_CAPITAL, self.signals,
            )
        except (ValueError, TypeError, KeyError, OSError, AttributeError) as exc:
            self.notice.setText(f"거래일을 불러올 수 없습니다.\n{exc}")
            self.notice.show()
            self.start_date.setEnabled(False)
            self.target_date.setText("—")
            self.previous.setEnabled(False)
            self.next.setEnabled(False)
            self.play.setEnabled(False)
            self.order_table.hide()
            self.no_orders.hide()
            self._set_funds(0, 0, 0)
            return

        dates = self.session.dates
        if old_start is not None:
            threshold = old_start
        elif self.signals is not None:
            threshold = EXCEL_START_DATE
        else:
            threshold = QDate.currentDate().addYears(-1)
        index = bisect_left(dates, threshold.toPyDate())
        if index == len(dates):
            index = len(dates) - 1 if old_start is not None else 0
        self.start_date.blockSignals(True)
        self.start_date.setDateRange(QDate(dates[0]), QDate(dates[-1]))
        self.start_date.setEnabled(True)
        self.start_date.blockSignals(False)

        status = []
        if self.signals is not None:
            status.append(self.workbook_label)
        if self.session.unmatched_dates:
            status.append(f"시세가 없어 제외한 주문일 {len(self.session.unmatched_dates)}일")
        self.notice.setText("  ·  ".join(status))
        self.notice.setVisible(bool(status))
        target = min(bisect_left(dates, old_target), len(dates) - 1) if old_target is not None else index
        self._reset_start(index, max(index, target))

    def _start_changed(self, chosen_date: QDate) -> None:
        if self.session is not None:
            index = bisect_left(self.session.dates, chosen_date.toPyDate())
            self._reset_start(index, index)

    def _reset_start(self, index: int, target: int) -> None:
        self.start_date.blockSignals(True)
        self.start_date.setDate(QDate(self.session.dates[index]))
        self.start_date.blockSignals(False)
        self.session.reset(index)
        self._show_day(target)

    def _move(self, offset: int) -> None:
        target = self.current_index + offset
        if self.session is not None and self.session.start <= target < len(self.session.dates):
            self._show_day(target, autoplay=True)

    def _show_day(self, index: int, *, autoplay: bool = False) -> None:
        self.timer.stop()
        self.current_index = index
        self.chart.day = self.session.day(index)
        self.chart.time = -1
        self.chart.pulse_time = -1
        self.target_date.setText(QDate(self.session.dates[index]).toString("yyyy.MM.dd"))
        self.previous.setEnabled(index > self.session.start)
        self.next.setEnabled(index + 1 < len(self.session.dates))
        self.play.setEnabled(True)
        self.order_table.setVisible(bool(self.chart.day.orders))
        self.no_orders.setVisible(not self.chart.day.orders)
        if autoplay:
            self._start_animation()
        else:
            self.play.setText("▶  재생")
            self._reset_orders()
            self.chart.update()

    def _reset_orders(self) -> None:
        day = self.chart.day
        self.event_index = 0
        self.order_table.setRowCount(len(day.orders))
        height = self.order_table.horizontalHeader().sizeHint().height()
        self.order_table.setFixedHeight(min(150, height + 23 * len(day.orders) + 3))
        for index, order in enumerate(day.orders):
            side = "매수" if order["type"] == "buy" else "매도"
            limit = f"{order['price']:,.2f}" if "price" in order else "—"
            quantity = amount = "—"
            if order["by"] == "amount":
                amount = f"${order['value']:,.2f}"
            else:
                quantity = f"{order['value']:,}주"
                if "price" in order:
                    amount = f"${order['price'] * order['value']:,.2f}"
            self._set_order_row(index, (f"{order['method']} {side}", limit, quantity, amount, "대기", "—"))
        opening = day.opening_state
        self._set_funds(opening.actual_cash, opening.capital, opening.average_price)

    def _set_order_row(self, index: int, values: tuple[str, ...], start: int = 0) -> None:
        for column, value in enumerate(values, start=start):
            item = QTableWidgetItem(value)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if column == 0 or value == "체결":
                item.setForeground(order_color(self.chart.day.orders[index]))
            self.order_table.setItem(index, column, item)

    def _set_funds(self, cash: float, capital: float, average_price: float) -> None:
        ratio = cash / capital if capital else 0
        self.fund_bar.setValue(round(1000 * max(0, min(1, ratio))))
        self.fund_percent.setText(f"{ratio:.1%}" if capital else "—")
        self.fund_cash.setText(f"${cash:,.2f} /\n${capital:,.2f}" if capital else "—")
        self.average_price.setText(f"평단가 ${average_price:,.2f}" if average_price else "평단가 —")

    def _start_animation(self) -> None:
        self._reset_orders()
        self.play.setText("↻  다시 재생")
        self.chart.setFocus()
        self.clock.start()
        self.timer.start()
        self._advance_animation()

    def _advance_animation(self) -> None:
        elapsed = self.clock.elapsed()
        day = self.chart.day
        self.chart.pulse_time = 3 * elapsed / ANIMATION_MS
        time = min(3, self.chart.pulse_time)
        self.chart.time = time
        while self.event_index < len(day.events):
            event = day.events[self.event_index]
            if event.time > time:
                break
            if event.order is None:
                reason = "체결 불가" if day.orders[event.index]["type"] == "buy" else "보유 수량 부족"
                self._set_order_row(event.index, (reason, "—"), start=4)
            else:
                quantity = event.order["actual_quantity"]
                self._set_order_row(
                    event.index,
                    (f"{quantity:,}주", f"${quantity * event.price:,.2f}", "체결", f"{event.price:,.2f}"),
                    start=2,
                )
                self._set_funds(event.cash, day.opening_state.capital, event.average_price)
            self.event_index += 1
        if time >= 3:
            closing = day.closing_state
            self._set_funds(closing.actual_cash, closing.capital, closing.average_price)
            if elapsed >= ANIMATION_MS * 1.1:
                self.timer.stop()
                for index in range(len(day.orders)):
                    if self.order_table.item(index, 4).text() == "대기":
                        self._set_order_row(index, ("미체결", "—"), start=4)
        self.chart.update()

    def _update_constants_summary(self) -> None:
        constants = self.constants
        method = self.strategy.currentData()
        if method == HOLD:
            self.constants_summary.setText(f"초기 자본 ${self.initial_capital:,}")
            return
        if method == ASTRA_1:
            self.constants_summary.setText(astra_constants_summary(constants, self.initial_capital))
            return
        self.constants_summary.setText(
            f"별 지점 {constants.star_reference:g}%\n"
            f"매도 기준 {constants.sell_reference:g}%\n"
            f"분할수 {constants.division_count} · 복리 {constants.compound.ratio:.0%}\n"
            f"초기 자본 ${self.initial_capital:,}"
        )

    def _edit_constants(self) -> None:
        defaults = get_default_constants(self.product.currentText(), self.strategy.currentData())
        dialog = ConstantsDialog(
            self.constants, self.initial_capital, defaults, self.auto_constants, self,
            method=self.strategy.currentData(),
        )
        if dialog.exec():
            self.constants = dialog.constants()
            self.initial_capital = dialog.initial_capital()
            self.auto_constants = dialog.auto_recommendation_enabled()
            self._load_session(keep_dates=True)

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.theme, (), False, self, viewer_chart=self.chart.mode)
        dialog.dataUpdated.connect(lambda: self._load_session(keep_dates=True))
        dialog.exec()
        self.chart.mode = dialog.chart_choice.currentData()
        self.preferences.setValue("chart", self.chart.mode)
        self.chart.update()


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setOrganizationName(SETTINGS_ORGANIZATION)
    app.setFont(QFont(load_application_fonts(), 10, QFont.Weight.Normal))
    window = ViewerWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
