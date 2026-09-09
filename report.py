from pathlib import Path
import sys
from typing import Mapping

import pandas as pd

from models import State


GRAPH_TYPE_TOTAL = "total"
GRAPH_TYPE_CASH = "cash"
GRAPH_TYPE_MDD = "mdd"
GRAPH_TYPE_RATIO_MDD = "mdd_ratio"
GRAPH_TYPE_OPTIONS = (
    (GRAPH_TYPE_TOTAL, "전체 가격"),
    (GRAPH_TYPE_CASH, "실제 현금"),
    (GRAPH_TYPE_MDD, "MDD"),
    (GRAPH_TYPE_RATIO_MDD, "비율MDD"),
)
DEFAULT_GRAPH_TYPES = (GRAPH_TYPE_TOTAL,)
_VALID_GRAPH_TYPES = {key for key, _label in GRAPH_TYPE_OPTIONS}
GRAPH_TYPE_FILE_SUFFIXES = {
    GRAPH_TYPE_TOTAL: "총금액",
    GRAPH_TYPE_CASH: "실제현금",
    GRAPH_TYPE_MDD: "MDD",
    GRAPH_TYPE_RATIO_MDD: "비율MDD",
}


def normalize_graph_types(graph_types) -> tuple[str, ...]:
    if isinstance(graph_types, str):
        graph_types = (graph_types,)
    normalized = tuple(
        key for key in graph_types or ()
        if key in _VALID_GRAPH_TYPES
    )
    return normalized or DEFAULT_GRAPH_TYPES


def comparison_graph_paths(
    output_path: str | Path,
    graph_types=DEFAULT_GRAPH_TYPES,
) -> list[tuple[str, Path]]:
    """Return one output path per selected graph type.

    A single selection keeps the simple historic filename.  Multiple selections
    use a Korean suffix so the files remain easy to identify at a glance.
    """
    output_path = Path(output_path)
    selected_types = normalize_graph_types(graph_types)
    if len(selected_types) == 1:
        return [(selected_types[0], output_path)]
    return [
        (
            graph_type,
            output_path.with_name(
                f"{output_path.stem}_{GRAPH_TYPE_FILE_SUFFIXES[graph_type]}"
                f"{output_path.suffix}"
            ),
        )
        for graph_type in selected_types
    ]


def _graph_values(result: pd.DataFrame, graph_type: str) -> pd.Series:
    if graph_type == GRAPH_TYPE_TOTAL:
        return result["Total Value"]
    if graph_type == GRAPH_TYPE_CASH:
        if "Actual Cash" in result:
            return result["Actual Cash"]
        return result["Profit"] + result["Cash"]
    if graph_type == GRAPH_TYPE_MDD:
        if "Drawdown" in result:
            return result["Drawdown"]
        total_value = result["Total Value"]
        return (total_value.cummax() - total_value).clip(lower=0)
    if graph_type == GRAPH_TYPE_RATIO_MDD:
        if "Drawdown Ratio (%)" in result:
            return result["Drawdown Ratio (%)"]
        total_value = result["Total Value"]
        peak_value = total_value.cummax()
        return (
            (peak_value - total_value)
            .div(peak_value.where(peak_value != 0))
            .mul(100)
            .fillna(0)
            .clip(lower=0)
        )
    raise ValueError(f"지원하지 않는 그래프 종류입니다: {graph_type}")


def _legend_font_properties():
    from matplotlib.font_manager import FontProperties

    resource_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    font_path = resource_root / "fonts" / "Pretendard-Regular.otf"
    if font_path.is_file():
        return FontProperties(fname=str(font_path))
    return None


def _return_metrics(result: pd.DataFrame) -> tuple[float, float | None] | None:
    """Return cumulative return and, for periods over one year, CAGR."""
    initial_capital = result.attrs.get("initial_capital")
    if initial_capital is None or not initial_capital or result.empty:
        return None

    start = pd.Timestamp(result.attrs.get("start_date", result.iloc[0]["Date"]))
    end = pd.Timestamp(result.attrs.get("end_date", result.iloc[-1]["Date"]))
    final_value = float(result.iloc[-1]["Total Value"])
    cumulative_return = final_value / float(initial_capital) - 1

    if end <= start + pd.DateOffset(years=1):
        return cumulative_return, None

    elapsed_years = (end - start).total_seconds() / (365 * 24 * 60 * 60)
    annualized_return = None
    if final_value >= 0:
        annualized_return = (
            (final_value / float(initial_capital)) ** (1 / elapsed_years) - 1
        )
    return cumulative_return, annualized_return


def _add_summary_box(
    figure,
    title: str,
    rows: list[tuple[str, str]],
    colors,
    font_properties,
) -> None:
    """Extend the canvas below a fixed-size plot and add a content-width box."""
    from matplotlib.patches import FancyBboxPatch

    if not rows:
        return

    original_height = figure.get_figheight()
    bottom_margin = 10 / 150
    box_padding = 0.08
    header_height = 0.26
    line_height = 0.22
    plot_gap = 0.10
    box_height = box_padding * 2 + header_height + line_height * len(rows)
    extra_height = bottom_margin + box_height + plot_gap
    new_height = original_height + extra_height

    axes_positions = [axis.get_position().frozen() for axis in figure.axes]
    figure.set_size_inches(figure.get_figwidth(), new_height, forward=True)
    for axis, position in zip(figure.axes, axes_positions):
        axis.set_position([
            position.x0,
            (position.y0 * original_height + extra_height) / new_height,
            position.width,
            position.height * original_height / new_height,
        ])

    text_x = 0.125
    box_bottom = bottom_margin / new_height
    box_top = (bottom_margin + box_height) / new_height
    artists = [figure.text(
        text_x,
        box_top - box_padding / new_height,
        title,
        fontproperties=font_properties,
        fontsize=12,
        weight="bold",
        va="top",
        zorder=3,
    )]
    first_row_y = box_top - (box_padding + header_height) / new_height
    for index, (name, text) in enumerate(rows):
        y = first_row_y - index * line_height / new_height
        artists.append(figure.text(
            text_x,
            y,
            "●",
            color=colors.get(name),
            fontsize=11,
            va="top",
            zorder=3,
        ))
        artists.append(figure.text(
            text_x + 0.018,
            y,
            text,
            fontproperties=font_properties,
            fontsize=11,
            va="top",
            zorder=3,
        ))

    figure.canvas.draw()
    renderer = figure.canvas.get_renderer()
    right_edge = max(
        artist.get_window_extent(renderer=renderer).x1
        for artist in artists
    ) / figure.bbox.width
    horizontal_padding = box_padding / figure.get_figwidth()
    box_left = text_x - horizontal_padding
    box_width = right_edge - text_x + horizontal_padding * 2
    figure.add_artist(FancyBboxPatch(
        (box_left, box_bottom),
        box_width,
        box_top - box_bottom,
        boxstyle="round,pad=0,rounding_size=0.008",
        transform=figure.transFigure,
        facecolor="#F8FAFC",
        edgecolor="#CBD5E1",
        linewidth=0.9,
        clip_on=False,
        zorder=2,
    ))


def _add_return_summary(figure, results, colors, font_properties) -> None:
    """Add cumulative and annualized returns below a fixed-size plot."""
    summaries = []
    show_annualized = False
    for name, (result, _color) in results.items():
        metrics = _return_metrics(result)
        if metrics is None:
            continue
        cumulative_return, annualized_return = metrics
        summaries.append((name, cumulative_return, annualized_return))
        show_annualized |= annualized_return is not None

    rows = []
    for name, cumulative_return, annualized_return in summaries:
        annualized_text = ""
        if show_annualized:
            annualized_text = (
                "  ·  연평균 "
                + (f"{annualized_return:+.2%}" if annualized_return is not None else "-")
            )
        rows.append((
            name,
            f"{name}  ·  누적 {cumulative_return:+.2%}{annualized_text}",
        ))
    _add_summary_box(
        figure,
        "수익률 요약",
        rows,
        colors,
        font_properties,
    )


def _add_max_drawdown_summary(
    figure,
    results,
    colors,
    font_properties,
    graph_type: str,
) -> None:
    """Add one maximum drawdown value per series below the plot."""
    ratio = graph_type == GRAPH_TYPE_RATIO_MDD
    rows = []
    for name, (result, _color) in results.items():
        maximum = float(_graph_values(result, graph_type).max())
        value_text = f"{maximum:.1f}%" if ratio else f"{maximum:,.0f}$"
        rows.append((name, f"{name}  ·  {value_text}"))
    _add_summary_box(
        figure,
        "최대 비율MDD" if ratio else "최대 MDD",
        rows,
        colors,
        font_properties,
    )


def print_state(state: State, result: pd.DataFrame) -> None:
    last = result.iloc[-1]

    print("\n=== 백테스트 결과 ===")
    print(f"기간: {result.iloc[0]['Date']:%Y-%m-%d} ~ {last['Date']:%Y-%m-%d}")
    print(f"거래일: {len(result):,}일")
    print(f"누적 실현손익: {state.profit:,.2f}")
    print(f"운용 원금: {state.capital:,.2f}")
    print(f"현금: {state.cash:,.2f}")
    print(f"보유수량: {state.quantity:,.0f}")
    print(f"평단가: {state.average_price:,.4f}")
    print(f"진행 회차 T: {state.t:g}")
    print(f"보유자산 평가액: {last['Position Value']:,.2f}")
    print(f"총자산: {last['Total Value']:,.2f}")


def export_csv(result: pd.DataFrame, output_path: str | Path) -> None:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(output_path, index=False, encoding="utf-8-sig")
    print(f"CSV 저장: {output_path}")


def export_graph(result: pd.DataFrame, output_path: str | Path) -> None:
    import matplotlib.pyplot as plt

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    figure, axis = plt.subplots(figsize=(12, 6))
    line, = axis.plot(
        result["Date"],
        result["Total Value"],
        label="Total Value",
    )
    axis.set_title("Backtest Result")
    axis.set_xlabel("Date")
    axis.set_ylabel("Value")
    axis.grid(alpha=0.3)
    axis.legend(prop=_legend_font_properties())
    figure.tight_layout()
    _add_return_summary(
        figure,
        {"Total Value": (result, line.get_color())},
        {"Total Value": line.get_color()},
        _legend_font_properties(),
    )
    figure.savefig(output_path, dpi=150)
    plt.close(figure)
    print(f"Graph 저장: {output_path}")


def export_comparison_graph(
    results: Mapping[str, tuple[pd.DataFrame, str | None]],
    output_path: str | Path,
    graph_type: str = GRAPH_TYPE_TOTAL,
) -> None:
    import matplotlib.pyplot as plt

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    graph_type = normalize_graph_types(graph_type)[0]
    labels = dict(GRAPH_TYPE_OPTIONS)
    figure, axis = plt.subplots(figsize=(12, 6))
    title_font = _legend_font_properties()
    plotted_colors = {}
    for name, (result, color) in results.items():
        plot_options = {"label": name}
        if color is not None:
            plot_options["color"] = color
        line, = axis.plot(
            result["Date"],
            _graph_values(result, graph_type),
            **plot_options,
        )
        plotted_colors[name] = line.get_color()
    axis.set_title(labels[graph_type], fontproperties=title_font)
    axis.set_xlabel("Date")
    axis.set_ylabel("Value")
    axis.grid(alpha=0.3)
    if graph_type in (GRAPH_TYPE_MDD, GRAPH_TYPE_RATIO_MDD):
        axis.set_ylim(bottom=0)
    if graph_type == GRAPH_TYPE_RATIO_MDD:
        from matplotlib.ticker import PercentFormatter

        axis.set_ylabel("Drawdown (%)")
        axis.yaxis.set_major_formatter(PercentFormatter(xmax=100))
    axis.legend(prop=_legend_font_properties())
    figure.tight_layout()
    if graph_type == GRAPH_TYPE_TOTAL:
        _add_return_summary(
            figure,
            results,
            plotted_colors,
            title_font,
        )
    elif graph_type in (GRAPH_TYPE_MDD, GRAPH_TYPE_RATIO_MDD):
        _add_max_drawdown_summary(
            figure,
            results,
            plotted_colors,
            title_font,
            graph_type,
        )
    figure.savefig(output_path, dpi=150)
    plt.close(figure)
    print(f"Comparison graph 저장: {output_path}")
