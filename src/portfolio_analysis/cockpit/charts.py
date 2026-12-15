"""The cockpit's charts as Plotly figures, shared with the public site of phase 2 (D42).

The figures only draw what they are given: no returns are chained and no
weights computed here. Every figure is tagged with the record it shows,
`live` or `backtest`, in `layout.meta["record"]`; the two are never drawn in
one figure (measurement rules, section 7), which the tests check. Colours
follow the entity, in a fixed order (the first three slots of the reference
palette are colour-blind safe together), and percentages are formatted by
the axis, not by multiplying.
"""

import pandas as pd
import plotly.graph_objects as go

from ..live import report, rules

LIVE, BACKTEST = "live", "backtest"

# Fixed colour per entity (never by rank): portfolio, main benchmark, model portfolio
PORTFOLIO, BENCHMARK, MODEL = "#257de0", "#f47230", "#00b894"
NEUTRAL = "#8a8a8a"


def _figure(record: str, title: str, y_format: str | None = None) -> go.Figure:
    assert record in (LIVE, BACKTEST)
    fig = go.Figure()
    fig.update_layout(meta={"record": record}, title=title, hovermode="x unified", legend={"orientation": "h", "y": -0.15},
                      margin={"l": 10, "r": 10, "t": 50, "b": 10})
    if y_format:
        fig.update_yaxes(tickformat=y_format)
    return fig


def _assert_live(dates, what: str) -> None:
    """Live data starts at inception: a date before it would be backtest data in a live figure (rules section 7)."""
    first = pd.Timestamp(min(dates))
    assert first >= pd.Timestamp(rules.INCEPTION), f"{what} start on {first.date()}, before inception {rules.INCEPTION}"


def record_of(fig: go.Figure) -> str:
    return fig.layout.meta["record"]


def value_history(daily: pd.DataFrame) -> go.Figure:
    """Total value and cash per day of the live record, in EUR (private)."""
    _assert_live(daily.index, "daily values")
    fig = _figure(LIVE, "Value of the live record (EUR)", ",.0f")
    fig.add_scatter(x=daily.index, y=daily["total"], name="Total", line={"color": PORTFOLIO, "width": 2})
    fig.add_scatter(x=daily.index, y=daily["cash"], name="Cash", line={"color": NEUTRAL, "width": 2, "dash": "dot"})
    return fig


def monthly_returns(monthly: pd.DataFrame) -> go.Figure:
    """The return of each month of the live record: portfolio (TWR), main benchmark and model portfolio."""
    _assert_live(pd.to_datetime(monthly["start"]), "monthly returns")
    fig = _figure(LIVE, "Monthly returns of the live record", ".1%")
    months = pd.to_datetime(monthly["end"]).dt.strftime("%b %Y")
    for column, name, colour in [("twr", "Portfolio (TWR)", PORTFOLIO), ("main_benchmark", "Main benchmark", BENCHMARK),
                                 ("model", "Model portfolio", MODEL)]:
        fig.add_bar(x=months, y=monthly[column], name=name, marker_color=colour,
                    hovertemplate="%{y:+.2%}<extra>" + name + "</extra>")
    fig.update_layout(barmode="group", bargap=0.3, bargroupgap=0.05, hovermode="closest")
    return fig


def pie_weights(data: report.ReportData) -> go.Figure:
    """The weight of each pie against its target and band (rules section 4.3), from the report data."""
    fig = _figure(LIVE, f"Pie weights on {data.measurement_date}", None)
    pies = [p.pie for p in data.pies]
    for p in data.pies:  # the band as a line from low to high
        fig.add_scatter(x=[p.low, p.high], y=[p.pie, p.pie], mode="lines", line={"color": NEUTRAL, "width": 8},
                        opacity=0.35, showlegend=p is data.pies[0], name="Band", legendgroup="band", hoverinfo="skip")
    fig.add_scatter(x=[p.target for p in data.pies], y=pies, mode="markers", name="Target",
                    marker={"symbol": "line-ns", "size": 18, "line": {"width": 2, "color": BENCHMARK}},
                    hovertemplate="target %{x:.1%}<extra></extra>")
    fig.add_scatter(x=[p.weight for p in data.pies], y=pies, mode="markers", name="Weight",
                    marker={"size": 11, "color": PORTFOLIO, "line": {"width": 2, "color": "white"}},
                    hovertemplate="weight %{x:.2%}<extra></extra>")
    fig.update_xaxes(tickformat=".0%")
    fig.update_yaxes(autorange="reversed")
    fig.update_layout(hovermode="closest")
    return fig


def position_deviation(weights: pd.DataFrame, pie: str, column: str = "deviation_in_pie") -> go.Figure:
    """Each position's weight minus its target, within one pie (or `deviation_in_portfolio`), as read from the live output."""
    rows = weights[weights["pie"] == pie]
    assert not rows.empty, f"no positions in {pie}"
    where = "in the pie" if column == "deviation_in_pie" else "in the portfolio"
    fig = _figure(LIVE, f"{pie}: weight {where} minus target", None)
    fig.add_bar(x=rows[column], y=rows["instrument_id"], orientation="h", marker_color=PORTFOLIO, name="Deviation",
                hovertemplate="%{x:+.2%}<extra>%{y}</extra>")
    fig.update_xaxes(tickformat="+.1%", zeroline=True, zerolinecolor=NEUTRAL)
    fig.update_yaxes(autorange="reversed")
    fig.update_layout(showlegend=False, hovermode="closest")
    return fig


# ---------------------------------------------------------------------------- backtest (model analysis, the separate layer)

# Fixed style per series of the backtest (colour follows the entity, never the selection): the model portfolio in the
# colour it has in the live charts, the main benchmark likewise, MSCI World as a neutral reference. The other series
# (buy-and-hold, blocks, pies) take a colour and dash by their place in the export, so a series keeps its style
# whatever else is selected.
SERIES_STYLES = {"Portfolio (monthly rebalanced)": (MODEL, "solid"), "Portfolio (buy-and-hold)": (MODEL, "dot"),
                 "Main benchmark (monthly)": (BENCHMARK, "solid"), "MSCI World (IWDA)": (NEUTRAL, "solid")}
MORE_COLOURS = ["#257de0", "#f2a600", "#ee7fac", "#6a4ce2", "#ec4647"]


def _style(series: str, order: list[str]) -> tuple[str, str]:
    if series in SERIES_STYLES:
        return SERIES_STYLES[series]
    others = [s for s in order if s not in SERIES_STYLES]
    i = others.index(series)
    return MORE_COLOURS[i % len(MORE_COLOURS)], ["solid", "dash"][i // len(MORE_COLOURS) % 2]


def _mark_inception(fig: go.Figure) -> None:
    """Rules section 7: the inception of the live record is marked on every backtest chart over time."""
    x = pd.Timestamp(rules.INCEPTION)
    fig.add_shape(type="line", x0=x, x1=x, y0=0, y1=1, yref="paper", line={"color": NEUTRAL, "width": 1, "dash": "dash"})
    fig.add_annotation(x=x, y=1, yref="paper", text="live record starts here; these lines stay the backtest",
                       showarrow=False, xanchor="right", yanchor="bottom", font={"size": 11, "color": NEUTRAL})


def _lines(frame: pd.DataFrame, series: list[str], column: str, title: str, y_format: str, value_column="series",
           shown: list[str] | None = None) -> go.Figure:
    unknown = sorted(set(series) - set(frame[value_column]))
    assert not unknown, f"no {column} for {unknown}"
    fig = _figure(BACKTEST, title, y_format)
    order = list(dict.fromkeys(frame[value_column]))  # the order of the export, not of the selection
    for s in series:
        rows = frame[frame[value_column] == s]
        colour, dash = _style(s, order)
        fig.add_scatter(x=rows["date"], y=rows[column], name=s, mode="lines", line={"color": colour, "width": 2, "dash": dash},
                        visible=True if shown is None or s in shown else "legendonly")
    _mark_inception(fig)
    return fig


def growth(returns: pd.DataFrame, series: list[str], shown: list[str] | None = None) -> go.Figure:
    """Growth of 1 euro in the backtest, as `portfolio run` exported it (fact_returns.growth); `shown` on, the rest in the legend."""
    return _lines(returns, series, "growth", "Backtest: growth of one euro (today's selection, with hindsight)", ".2f", shown=shown)


def drawdown(returns: pd.DataFrame, series: list[str], shown: list[str] | None = None) -> go.Figure:
    """Drawdown from the previous peak in the backtest, as exported (fact_returns.drawdown)."""
    return _lines(returns, series, "drawdown", "Backtest: drawdown from the previous peak", ".0%", shown=shown)


def rolling(frame: pd.DataFrame, series: list[str], title: str, y_format: str = ".2f") -> go.Figure:
    """A rolling measure over time (risk_rolling or layer_rolling: date, series, value); one unit per figure."""
    return _lines(frame, series, "value", title, y_format)


def scenario_bars(labels: list[str], values: list[float], title: str) -> go.Figure:
    """One bar per scenario or window: the modelled or historical return, as given."""
    fig = _figure(BACKTEST, title, None)
    fig.add_bar(x=values, y=labels, orientation="h", marker_color=PORTFOLIO, hovertemplate="%{x:+.1%}<extra>%{y}</extra>")
    fig.update_xaxes(tickformat="+.0%", zeroline=True, zerolinecolor=NEUTRAL)
    fig.update_yaxes(autorange="reversed")
    fig.update_layout(showlegend=False, hovermode="closest")
    return fig


# ---------------------------------------------------------------------------- balance sheet

def balance_shares(view: pd.DataFrame, column: str, title: str) -> go.Figure:
    """The share of each group in one view of the balance sheet, as `portfolio balance` wrote it (private)."""
    fig = _figure(LIVE, title, None)
    fig.add_bar(x=view["share"], y=view[column].astype(str), orientation="h", marker_color=PORTFOLIO,
                hovertemplate="%{x:.1%}<extra>%{y}</extra>")
    fig.update_xaxes(tickformat=".0%", rangemode="tozero")
    fig.update_yaxes(autorange="reversed")
    fig.update_layout(showlegend=False, hovermode="closest")
    return fig
