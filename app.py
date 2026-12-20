"""
Revenue Operations Dashboard - Fishing Game Corporation (Team 01)
Python + SQLite + pandas + Plotly + Dash

User:      operations team leader
Question:  Why did gaming revenue change in the review period, and which VIP tier
           and channel should the team look at first?
Decision:  which VIP tier and channel to investigate / strengthen.

Page order:  filters -> KPI row -> daily revenue -> VIP + channel -> VIP x channel drill-down

Run locally:   pip install -r requirements.txt   then   python app.py   (http://127.0.0.1:8050)
On Render:     start command   gunicorn app:server
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dash import Dash, Input, Output, State, ctx, dcc, html, no_update

DB_PATH = Path(__file__).with_name("fishing_game.db")

# ---------------------------------------------------------------- colours
# Blue = review period, light gray = comparison period,
# red = decrease, green = increase, mid gray = everything else.
BLUE = "#257de0"
COMP_GRAY = "#c4c4c4"
RED = "#dc3c3d"
GREEN = "#0aac23"
GREEN_TEXT = "#006c10"
INK = "#1f2328"
INK_2 = "#5f6368"
GRID = "#eef0f2"
AXIS = "#c2c2c2"
LINE_GRAY = "#a3a3a3"
FONT = 'Inter, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'
HEAT_SCALE = [[0.0, "#c62f30"], [0.5, "#f2f2f2"], [1.0, "#0a8a1e"]]  # loss - none - gain
USUAL_WEEKS = 8  # usual level / range = the 8 weeks right before the review period


# ---------------------------------------------------------------- data access
def run_sql(sql: str, params: tuple = ()) -> pd.DataFrame:
    """Run one read-only query against the SQLite database."""
    with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)) as con:
        return pd.read_sql_query(sql, con, params=params)


@lru_cache(maxsize=1)
def data_range() -> tuple[date, date]:
    r = run_sql("SELECT MIN(DATE(bet_time)) AS first_day, MAX(DATE(bet_time)) AS last_day FROM bets")
    return date.fromisoformat(r.at[0, "first_day"]), date.fromisoformat(r.at[0, "last_day"])


@lru_cache(maxsize=1)
def tiers() -> list[tuple[int, str]]:
    return list(run_sql("SELECT vip_tier_id, tier_name FROM vip_tiers ORDER BY vip_tier_id")
                .itertuples(index=False, name=None))


@lru_cache(maxsize=1)
def channels() -> pd.DataFrame:
    return run_sql("SELECT channel_id, channel_name, launch_date FROM channels ORDER BY channel_id")


FIRST_DAY, LAST_DAY = data_range()
TIER_NAMES = [name for _, name in tiers()]
TIER_ID = {name: tid for tid, name in tiers()}
CHANNEL_NAMES = channels()["channel_name"].tolist()
LAUNCH = channels().set_index("channel_name")["launch_date"].map(pd.Timestamp)
FESTIVAL_LAUNCH = LAUNCH.get("Festival")
CHANNEL_ID = dict(zip(channels()["channel_name"], channels()["channel_id"]))


# ---------------------------------------------------------------- data in memory
# The SQL runs once, when the app starts. Every click then only filters these small pandas tables,
# which is much faster than querying the database again (important on Render's small free server).
def load_facts() -> pd.DataFrame:
    """One row per day x player x channel: revenue and number of bets (about 94k rows)."""
    df = run_sql("""
        SELECT DATE(b.bet_time)        AS day,
               b.player_id,
               v.tier_name             AS tier,
               c.channel_name          AS channel,
               SUM(b.wager - b.payout) AS revenue,
               COUNT(*)                AS bets
        FROM bets b
        JOIN players   p ON p.player_id   = b.player_id
        JOIN vip_tiers v ON v.vip_tier_id = p.vip_tier_id
        JOIN channels  c ON c.channel_id  = b.channel_id
        GROUP BY day, b.player_id, b.channel_id""")
    df["day"] = pd.to_datetime(df["day"])
    return df


FACTS = load_facts()                                      # for counting distinct players
CUBE = FACTS.groupby(["day", "tier", "channel"], as_index=False)[["revenue", "bets"]].sum()  # ~4.5k rows


def is_all(selected, names) -> bool:
    return not selected or set(selected) >= set(names)


def focus_rows(df: pd.DataFrame, vip=None, chans=None) -> pd.DataFrame:
    """Keep only the rows of the selected VIP tiers and channels (None or everything = no filter)."""
    keep = np.ones(len(df), dtype=bool)
    if not is_all(vip, TIER_NAMES):
        keep &= df["tier"].isin(list(vip)).to_numpy()
    if not is_all(chans, CHANNEL_NAMES):
        keep &= df["channel"].isin(list(chans)).to_numpy()
    return df[keep]


def in_periods(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """Rows in the comparison + review periods, with a 'period' column."""
    days = df["day"]
    review = ((days >= pd.Timestamp(p["r0"])) & (days <= pd.Timestamp(p["r1"]))).to_numpy()
    comparison = ((days >= pd.Timestamp(p["c0"])) & (days <= pd.Timestamp(p["c1"]))).to_numpy()
    out = df[review | comparison].copy()
    out["period"] = np.where(review[review | comparison], "review", "comparison")
    return out


def runs(ix: list[int]) -> list[tuple[int, int]]:
    """[0, 1, 3] -> [(0, 1), (3, 3)]: neighbouring rows or columns share one frame."""
    out: list[tuple[int, int]] = []
    for i in sorted(ix):
        if out and i == out[-1][1] + 1:
            out[-1] = (out[-1][0], i)
        else:
            out.append((i, i))
    return out


def focus_label(vip, chans) -> str:
    """'VIP4 · Main', 'VIP3, VIP4', '' when nothing is filtered."""
    parts = []
    if not is_all(vip, TIER_NAMES):
        parts.append(", ".join(t for t in TIER_NAMES if t in vip))
    if not is_all(chans, CHANNEL_NAMES):
        parts.append(", ".join(c for c in CHANNEL_NAMES if c in chans))
    return " · ".join(parts)


@lru_cache(maxsize=64)
def daily_series(vip_key: tuple, chan_key: tuple = ()) -> pd.DataFrame:
    """Daily revenue, bets and active players for the selected VIP tiers and channels, every day in the data."""
    vip, chans = (vip_key or None), (chan_key or None)
    sums = focus_rows(CUBE, vip, chans).groupby("day")[["revenue", "bets"]].sum()
    players = focus_rows(FACTS, vip, chans).groupby("day")["player_id"].nunique().rename("players")
    return sums.join(players, how="outer").reindex(pd.date_range(FIRST_DAY, LAST_DAY), fill_value=0).fillna(0)


def first_open_day(chans) -> pd.Timestamp:
    """First day any of the chosen channels was open (Festival only opened on 15 Nov)."""
    chosen = [c for c in (chans or CHANNEL_NAMES) if c in CHANNEL_ID] or CHANNEL_NAMES
    return max(pd.Timestamp(FIRST_DAY), min(LAUNCH[c] for c in chosen))


def series_key(vip, chans) -> tuple[tuple, tuple]:
    """Cache key for daily_series: () means 'all'."""
    v = () if is_all(vip, TIER_NAMES) else tuple(t for t in TIER_NAMES if t in vip)
    c = () if is_all(chans, CHANNEL_NAMES) else tuple(ch for ch in CHANNEL_NAMES if ch in chans)
    return v, c


# ---------------------------------------------------------------- periods
def to_date(v) -> date:
    return date.fromisoformat(str(v)[:10])


def auto_comparison(r0: date, r1: date) -> tuple[date, date]:
    """Auto: the same number of days right before the review period."""
    c1 = r0 - timedelta(days=1)
    return c1 - timedelta(days=(r1 - r0).days), c1


def get_periods(start, end, cstart=None, cend=None) -> dict | None:
    """Review period from its date picker. Comparison period: the dates picked for it (any length, e.g. an
    earlier campaign), or - when none are given - the same number of days right before the review period."""
    if not start or not end:
        return None
    r0, r1 = sorted((to_date(start), to_date(end)))
    days = (r1 - r0).days + 1
    c0, c1 = auto_comparison(r0, r1)
    auto = True
    if cstart and cend:
        p0, p1 = sorted((to_date(cstart), to_date(cend)))
        if p1 < r0 and p0 >= FIRST_DAY and (p0, p1) != (c0, c1):   # must end before the review period starts
            c0, c1, auto = p0, p1, False
    c_days = (c1 - c0).days + 1
    return {
        "r0": r0, "r1": r1, "c0": c0, "c1": c1, "days": days, "c_days": c_days, "auto": auto,
        # periods of different lengths are compared as averages per day
        "per_day": c_days != days,
        "has_comparison": c0 >= FIRST_DAY,
        "review_label": fmt_range(r0, r1),
        "comparison_label": fmt_range(c0, c1),
    }


def a_day(p: dict) -> str:
    """' a day' when the periods differ in length (every comparison is then per day)."""
    return " a day" if p["per_day"] else ""


def fmt_range(a: date, b: date) -> str:
    if a == b:
        return f"{a.day} {a:%b}"
    if (a.year, a.month) == (b.year, b.month):
        return f"{a.day}–{b.day} {b:%b}"
    return f"{a.day} {a:%b} – {b.day} {b:%b}"




def compare(df: pd.DataFrame, keys: list[str], orders: list[list[str]], p: dict | None = None) -> pd.DataFrame:
    """(keys, period, value) rows -> one row per key with comparison, review, change, pct.
    When the two periods differ in length, both are turned into averages per day first."""
    t = df.pivot_table(index=keys, columns="period", values="value", aggfunc="sum", fill_value=0)
    t = t.reindex(columns=["comparison", "review"], fill_value=0)
    full = pd.MultiIndex.from_product(orders, names=keys) if len(keys) > 1 else pd.Index(orders[0], name=keys[0])
    t = t.reindex(full, fill_value=0).reset_index()
    if p is not None and p["per_day"]:
        t["comparison"] = t["comparison"] / p["c_days"]
        t["review"] = t["review"] / p["days"]
    t["change"] = t["review"] - t["comparison"]
    t["pct"] = t["change"] / t["comparison"].where(t["comparison"] > 0) * 100
    return t


def tier_channel_change(p: dict, vip_selected=None, chan_selected=None) -> pd.DataFrame:
    """Revenue per VIP tier x channel, comparison vs review."""
    w = in_periods(focus_rows(CUBE, vip_selected, chan_selected), p)
    df = w.groupby(["tier", "channel", "period"], as_index=False)["revenue"].sum().rename(columns={"revenue": "value"})
    return compare(df, ["tier", "channel"], [TIER_NAMES, CHANNEL_NAMES], p)


# ---------------------------------------------------------------- formatting helpers
def num(v) -> str:
    return "–" if v is None or pd.isna(v) else f"{v:,.0f}"


def signed_k(v) -> str:
    """-14,021 -> −14.0k ; 38 -> +38"""
    if v is None or pd.isna(v):
        return "–"
    sign = "+" if v > 0 else "−" if v < 0 else ""
    a = abs(v)
    return f"{sign}{a / 1000:.1f}k" if a >= 1000 else f"{sign}{a:.0f}"


def pct_text(p) -> str:
    if p is None or pd.isna(p):
        return "new"
    return f"{'▲' if p > 0 else '▼' if p < 0 else '■'} {abs(p):.1f}%"


def new_fig(*traces) -> go.Figure:
    """A figure built without plotly's per-property checks: same output, about 3x faster on a small server."""
    return go.Figure(data=list(traces) or None, _validate=False)


def base_layout(fig: go.Figure, height: int, legend: bool = False) -> go.Figure:
    fig.update_layout(
        template="none", height=height, showlegend=legend,
        margin=dict(l=60, r=24, t=48, b=44),
        font=dict(family=FONT, size=13, color=INK),
        paper_bgcolor="white", plot_bgcolor="white",
        hoverlabel=dict(bgcolor="white", bordercolor=AXIS, font=dict(family=FONT, size=13, color=INK)),
    )
    fig.update_xaxes(showgrid=False, linecolor=AXIS, ticks="outside", tickcolor=AXIS,
                     tickfont=dict(color=INK_2), zeroline=False)
    fig.update_yaxes(gridcolor=GRID, linecolor=AXIS, tickfont=dict(color=INK_2), zeroline=False)
    return fig


def empty_fig(message: str, height: int) -> go.Figure:
    fig = base_layout(new_fig(), height)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig.add_annotation(text=message, x=0.5, y=0.5, xref="paper", yref="paper",
                       showarrow=False, font=dict(size=15, color=INK_2))
    return fig


def add_period_strips(fig: go.Figure, p: dict, narrow: bool = False) -> None:
    """Two thin bars above the plot that name the comparison and review periods, and a light shade over each
    period in the plot itself: light gray = comparison, light blue = review.
    narrow=True (long time axis): the comparison label sits left of its bar so the two labels never touch."""
    half = pd.Timedelta(hours=12)
    r0, r1, c0, c1 = (pd.Timestamp(p[k]) for k in ("r0", "r1", "c0", "c1"))
    strips = [(r0, r1, BLUE, "Review", p["review_label"])]
    if p["has_comparison"]:
        strips.insert(0, (c0, c1, COMP_GRAY, "Comparison", p["comparison_label"]))
    for x0, x1, color, label, _ in strips:
        fig.add_vrect(x0=x0 - half, x1=x1 + half, fillcolor=color, opacity=0.08 if label == "Review" else 0.18,
                      line_width=0, layer="below")
    for x0, x1, color, label, dates in strips:
        fig.add_shape(type="rect", xref="x", yref="paper", x0=x0 - half, x1=x1 + half,
                      y0=1.015, y1=1.045, fillcolor=color, line_width=0)
        left_label = narrow and label == "Comparison"
        # Name + dates on each bar; on a long time axis the bars are short, so the text takes two lines
        text = f"<b>{label}</b><br>{dates}" if narrow else f"<b>{label}</b> · {dates}"
        fig.add_annotation(x=(x0 - half) if left_label else x0 + (x1 - x0) / 2,
                           y=1.03 if left_label else 1.05, xref="x", yref="paper",
                           xanchor="right" if left_label else "center", yanchor="middle" if left_label else "bottom",
                           xshift=-6 if left_label else 0, showarrow=False, text=text, align="right" if left_label else "center",
                           font=dict(size=12, color=BLUE if label == "Review" else INK_2))


def table(df: pd.DataFrame, columns: dict[str, str]) -> html.Table:
    """Plain table twin of a chart (same numbers, no hovering needed)."""
    head = html.Thead(html.Tr([html.Th(label) for label in columns.values()]))
    rows = []
    for _, r in df.iterrows():
        cells = []
        for col in columns:
            v = r[col]
            if col == "pct":
                v = pct_text(v)
            elif col == "change":
                v = f"{v:+,.0f}"
            elif isinstance(v, pd.Timestamp):
                v = f"{v:%a %d %b}"
            elif isinstance(v, (int, float, np.integer, np.floating)):
                v = num(v)
            cells.append(html.Td(v))
        rows.append(html.Tr(cells))
    return html.Table([head, html.Tbody(rows)], className="num-table")


# ---------------------------------------------------------------- page layout
DEFAULT_END = LAST_DAY - timedelta(days=(LAST_DAY.weekday() + 1) % 7)  # last Sunday in the data
DEFAULT_START = DEFAULT_END - timedelta(days=13)  # two full Monday-to-Sunday weeks


def card(title, sub_id, graph_id, table_id, info=None, note=None, clickable=False):
    return html.Section(className="card clickable" if clickable else "card", children=[
        html.Div(className="card-head", children=[
            html.H2(title),
            html.Span("Click to filter", className="click-hint") if clickable else None,
        ]),
        html.P(id=sub_id, className="sub"),
        dcc.Graph(id=graph_id, config={"displaylogo": False,
                                       "modeBarButtonsToRemove": ["lasso2d", "select2d", "autoScale2d"]}),
        html.P(note, className="note") if note else None,
        html.Div(className="links", children=[
            html.Details([html.Summary("About this chart"), html.P(info)]) if info else None,
            html.Details([html.Summary("Show the numbers"), html.Div(id=table_id)]),
        ]),
    ])


COMPANY = "Fishing Game Corporation"  # fictional company name for the page
app = Dash(__name__, title=f"Revenue Operations Dashboard · {COMPANY}")
server = app.server  # for gunicorn on Render

app.layout = html.Div(className="page", children=[
    html.Header(className="top", children=[
        html.Div(className="top-row", children=[
            html.Div([
                html.Div(className="brand", children=[
                    html.Img(src=app.get_asset_url("fish.svg"), className="brand-fish", alt="Fish logo"),
                    html.Span(COMPANY, className="brand-name"),
                    html.Span("Team 01", className="brand-team"),
                ]),
                html.H1("Revenue Operations Dashboard"),
                html.P("For the Operations Team", className="audience"),
            ]),
            html.Details(className="start", children=[
                html.Summary("Start here ▾"),
                html.Ol([
                    html.Li("Pick the review period. By default (Auto) it is compared with the same number of days right "
                            "before it; you can also pick your own comparison dates, for example an earlier campaign."),
                    html.Li("Read the three numbers, then the daily revenue: when did it change?"),
                    html.Li("Revenue by VIP and the VIP × channel grid: which group lost revenue, and in which channel?"),
                    html.Li("Daily bets by channel: zoom in on that channel day by day. Click a VIP bar, a grid cell "
                            "or a channel line: every number and chart on the page changes to match."),
                ]),
            ]),
        ]),
        html.P(id="headline", className="headline"),
    ]),

    # One filter row above everything it controls
    html.Div(className="controls", children=[
        html.Div(className="control-block", children=[
            html.Div(className="control-head", children=[
                html.Span("Review period", className="control-label"),
                html.Span(id="review-days", className="days-note"),
            ]),
            dcc.DatePickerRange(
                id="review-range", min_date_allowed=FIRST_DAY, max_date_allowed=LAST_DAY,
                start_date=DEFAULT_START, end_date=DEFAULT_END, display_format="YYYY/MM/DD",
                first_day_of_week=1, minimum_nights=0,
            ),
        ]),
        # Comparison period: "Auto" = the same number of days right before the review period. Pick other dates
        # (any length, e.g. an earlier campaign) to compare with those; "Auto" brings the default back.
        html.Div(className="control-block", children=[
            html.Div(className="control-head", children=[
                html.Span("Comparison period", className="control-label"),
                html.Span(className="compare-mode", children=[
                    html.Span(id="compare-badge", className="badge auto"),
                    html.Button("↺ Auto", id="compare-auto", n_clicks=0, className="link-btn",
                                title="Go back to the same number of days right before the review period"),
                ]),
            ]),
            dcc.DatePickerRange(
                id="compare-range", min_date_allowed=FIRST_DAY,
                max_date_allowed=DEFAULT_START - timedelta(days=1),
                start_date=auto_comparison(DEFAULT_START, DEFAULT_END)[0],
                end_date=auto_comparison(DEFAULT_START, DEFAULT_END)[1],
                display_format="YYYY/MM/DD", first_day_of_week=1, minimum_nights=0, updatemode="bothdates",
            ),
        ]),
        dcc.Store(id="compare-mode", data="auto"),
        html.Div(className="control-block segments", children=[
            html.Div(className="vip-row seg-row", children=[
                html.Span("VIP segments", className="control-label seg-label"),
                html.Button("All", id="vip-all", n_clicks=0, className="preset"),
                dcc.Checklist(id="vip-filter", options=TIER_NAMES, value=TIER_NAMES, inline=True,
                              className="vip-pills"),
            ]),
            html.Div(className="vip-row seg-row", children=[
                html.Span("Channels", className="control-label seg-label"),
                html.Button("All", id="channel-all", n_clicks=0, className="preset"),
                dcc.Checklist(id="channel-filter", options=CHANNEL_NAMES, value=CHANNEL_NAMES, inline=True,
                              className="vip-pills"),
            ]),
        ]),
    ]),

    # Shows what the page is focused on; every chart is linked to the same focus
    html.Div(className="focus-bar", children=[
        html.Span(id="focus-text"),
        html.Button("Show everything", id="focus-clear", n_clicks=0, className="preset focus-clear"),
    ]),

    dcc.Store(id="focus-store", data={"vip": TIER_NAMES, "chans": CHANNEL_NAMES}),
    html.Div(id="kpi-row", className="kpi-row"),

    # View 1 - daily revenue (was "weekly revenue")
    card("Daily revenue", "trend-sub", "trend-graph", "trend-table",
         info="One point per day, every day since "
              f"{FIRST_DAY.day} {FIRST_DAY:%b}, so a selected period never has to wait for a full week. "
              "The gray band is the usual range: the middle 80% of daily revenue "
              f"(10th to 90th percentile) in the {USUAL_WEEKS} weeks right before the review period. It starts at those "
              "weeks and continues through the review period, so the review days can be compared with it. The dashed line "
              "is the mean: the average daily revenue of every day in the data, from the first day to the last. "
              "Light blue shading is the review period and light gray shading the comparison period; the bars above "
              "the chart name them with their dates. "
              "The y-axis starts near the data, not at zero, so changes are easy to see."),

    html.Div(className="two-col", children=[
        # View 2 - revenue by VIP tier
        card("Revenue by VIP", "vip-sub", "vip-graph", "vip-table",
             info="Gray bars: comparison period. Blue bars: review period. The percentage is the change "
                  "(red ▼ = down, green ▲ = up). Click a bar to focus the whole page on that VIP tier; click others "
                  "to add them. When channels are selected, the bars count only those channels.",
             clickable=True),
        # View 3 - drill-down: find the VIP tier and channel that lost revenue
        card("Revenue change by VIP and channel", "heat-sub", "heat-graph", "heat-table",
             note="Festival opened on 15 Nov, so it has little or no comparison data: its cells are mostly new revenue.",
             info="Each cell is review-period revenue minus comparison-period revenue, in credits. "
                  "Red = loss, green = gain, gray = little change. The black frame starts on the biggest loss. "
                  "Click a cell to focus the whole page on that VIP tier and channel; click it again to show everything. "
                  "When you pick VIP tiers or channels anywhere on the page, the frame moves to them.",
             clickable=True),
    ]),

    # View 4 - daily bets by channel: zoom in on the channel the grid points to
    card("Daily bets by channel", "chan-sub", "chan-graph", "chan-table",
         info="Number of bets per day in each channel, comparison period (light gray shading) then review period "
              "(light blue shading). "
              "Red = the channel with the biggest drop, green = the biggest rise, gray = the rest. "
              "The dotted line marks the Festival launch. Click a line or its name to focus the whole page "
              "on that channel.",
         clickable=True),

    html.Details(className="glossary card", children=[
        html.Summary("Glossary and colours"),
        html.Dl([
            html.Dt("Revenue"), html.Dd("Credits wagered minus credits paid out to players: what the game keeps."),
            html.Dt("Wagering"), html.Dd("Total credits players bet."),
            html.Dt("Active players"), html.Dd("Each player who bet at least once in the period counts once."),
            html.Dt("Number of bets"), html.Dd("Each bet counts once, whatever its size."),
            html.Dt("VIP tier"), html.Dd("Player level, from VIP0 (lowest) to VIP4 (highest-spending players)."),
            html.Dt("Main"), html.Dd("Regular game rooms, open all year."),
            html.Dt("Event"), html.Dd("Limited-time event rooms (summer, autumn and Halloween events)."),
            html.Dt("Premium"), html.Dd("High-stake rooms for VIP players."),
            html.Dt("Practice"), html.Dd("Low-stake rooms for learning the game."),
            html.Dt("Festival"), html.Dd("Festival event rooms from 15 Nov 2026, with a high payback rate: "
                                         "players get back about 99% of what they bet."),
            html.Dt("Usual range"), html.Dd(
                f"The middle 80% of daily revenue in the {USUAL_WEEKS} weeks right before the review period (gray band)."),
            html.Dt("Mean"), html.Dd("The average daily revenue of every day in the data, from the first day to the "
                                     "last (dashed line)."),
            html.Dt("Review / comparison period"), html.Dd(
                "Any start and end date you pick for the review period. The comparison period is Auto by default: the "
                "same number of days right before the review period. You can pick other comparison dates instead, of "
                "any length, as long as they end before the review period starts (for example an earlier campaign); "
                "\"↺ Auto\" brings the default back. The default review period is the last two full weeks (Monday to "
                "Sunday), so both periods have the same weekdays and weekends."),
            html.Dt("A day (per day)"), html.Dd(
                "When the two periods have different lengths, totals cannot be compared fairly, so every number and chart "
                "compares averages per day instead, and says \"a day\". Active players a day = players who bet that day, "
                "averaged over the period."),
            html.Dt("Colours"), html.Dd("Blue = review period. Light gray = comparison period. Red = decrease. "
                                        "Green = increase. Arrows (▲ ▼) always show the direction too."),
        ]),
    ]),
    html.Footer(f"{COMPANY} is a fictional company for a course project. Synthetic data · "
                f"{FIRST_DAY.day} {FIRST_DAY:%b} – {LAST_DAY.day} {LAST_DAY:%b %Y} · Revenue in game credits · "
                "created with generate_db.py"),
])


# ---------------------------------------------------------------- linked filters
def toggle(current, item, names):
    """From 'all': focus on the item. Otherwise add it, or remove it (back to all when none is left)."""
    current = list(current or [])
    if is_all(current, names):
        chosen = [item]
    elif item in current:
        chosen = [x for x in current if x != item] or names
    else:
        chosen = current + [item]
    return [x for x in names if x in chosen]


def chip_focus(new, before, names):
    """A chip click. From 'All', clicking one chip (which unticks it) means 'only this one'."""
    new = [x for x in names if x in (new or [])]
    if is_all(before, names) and len(new) == len(names) - 1:
        return [x for x in names if x not in new]
    return new or list(names)


def next_focus(trigger, prop_ids, vip, chans, vip_click, chan_click, chan_label_click, heat_click, before=None):
    """Every chart is linked: a click on one chart sets the focus that all the others use.
    VIP bar -> VIP tier; channel line or its name -> channel; grid cell -> that VIP tier and channel."""
    vip, chans = list(vip or TIER_NAMES), list(chans or CHANNEL_NAMES)
    if trigger == "focus-clear":
        return TIER_NAMES, CHANNEL_NAMES
    if trigger == "vip-all":
        return TIER_NAMES, chans
    if trigger == "channel-all":
        return vip, CHANNEL_NAMES
    if trigger == "vip-graph" and vip_click:
        tier = vip_click["points"][0].get("x")
        return (toggle(vip, tier, TIER_NAMES), chans) if tier in TIER_ID else (vip, chans)
    if trigger == "chan-graph":
        if "chan-graph.clickAnnotationData" in prop_ids:
            channel = ((chan_label_click or {}).get("annotation") or {}).get("name")
        else:
            channel = ((chan_click or {}).get("points") or [{}])[0].get("customdata")
        return (vip, toggle(chans, channel, CHANNEL_NAMES)) if channel in CHANNEL_ID else (vip, chans)
    if trigger == "heat-graph" and heat_click:
        point = heat_click["points"][0]
        tier, channel = point.get("y"), point.get("x")
        if tier not in TIER_ID or channel not in CHANNEL_ID:
            return vip, chans
        if vip == [tier] and chans == [channel]:
            return TIER_NAMES, CHANNEL_NAMES                 # same cell again: show everything
        return [tier], [channel]
    before = before or {}
    if trigger == "vip-filter":
        return chip_focus(vip, before.get("vip"), TIER_NAMES), chans
    if trigger == "channel-filter":
        return vip, chip_focus(chans, before.get("chans"), CHANNEL_NAMES)
    # the date picker, or the first load
    return [t for t in TIER_NAMES if t in vip], [c for c in CHANNEL_NAMES if c in chans]


def update_focus(vip, chans):
    label = focus_label(vip, chans)
    if not label:
        return ([html.B("Showing all players and channels. "),
                 "Click a VIP bar, a channel line or a grid cell, and every chart below changes to match."],
                {"display": "none"})
    return [html.Span("Focus", className="focus-tag"), html.B(label),
            html.Span(" · every number and chart below shows only this group.", className="focus-rest")], {}


# ---------------------------------------------------------------- callbacks: headline + KPI row
def update_header(p, vip, chans):
    if p is None:
        return "", "", []
    days_badge = f"{p['days']} day{'s' if p['days'] > 1 else ''}"

    w = in_periods(focus_rows(FACTS, vip, chans), p)
    tot = w.groupby("period").agg(revenue=("revenue", "sum"), players=("player_id", "nunique"), bets=("bets", "sum"))
    if p["per_day"]:
        # Periods of different lengths: averages per day (active players = distinct players each day, averaged)
        n_days = pd.Series({"review": p["days"], "comparison": p["c_days"]}).reindex(tot.index)
        tot["revenue"] = tot["revenue"] / n_days
        tot["bets"] = tot["bets"] / n_days
        tot["players"] = w.groupby(["period", "day"])["player_id"].nunique().groupby("period").sum() / n_days

    def get(period, col):
        return float(tot.at[period, col]) if period in tot.index else 0.0

    # Headline: overall change + the single biggest loss (VIP x channel)
    headline = ""
    rev_now, rev_before = get("review", "revenue"), get("comparison", "revenue")
    if p["has_comparison"] and rev_before:
        change = (rev_now - rev_before) / rev_before * 100
        cells = tier_channel_change(p, vip, chans)
        worst = cells.loc[cells["change"].idxmin()]
        label = focus_label(vip, chans)
        what = "revenue per day" if p["per_day"] else "revenue"
        what = what if label else what.capitalize()
        headline = [html.B(f"{label}: ") if label else "",
                    f"{what} {'fell' if change < 0 else 'rose'} {abs(change):.1f}% "
                    f"in {p['review_label']} compared with {p['comparison_label']}. "]
        single_cell = len(series_key(vip, chans)[0]) == 1 and len(series_key(vip, chans)[1]) == 1
        if worst["change"] < 0 and not single_cell:
            headline.append(html.Span(f"Biggest drop: {worst['tier']} in {worst['channel']} "
                                      f"({signed_k(worst['change'])} credits{a_day(p)}).", className="headline-key"))
            headline.append(" ")
        if not is_all(chans, CHANNEL_NAMES):
            for ch in [c for c in CHANNEL_NAMES if c in chans and LAUNCH[c] > pd.Timestamp(p["c0"])]:
                open_days = (pd.Timestamp(p["c1"]) - LAUNCH[ch]).days + 1
                headline.append(f"{ch} opened on {LAUNCH[ch].day} {LAUNCH[ch]:%b}, so the comparison period "
                                f"has only {max(open_days, 0)} day{'s' if open_days != 1 else ''} of it.")

    daily = daily_series(*series_key(vip, chans))
    # Sparklines: the comparison days, then the review days (the comparison may be months earlier)
    parts = [daily.loc[pd.Timestamp(p["c0"]):pd.Timestamp(p["c1"])]] if p["has_comparison"] else []
    window = pd.concat(parts + [daily.loc[pd.Timestamp(p["r0"]):pd.Timestamp(p["r1"])]])
    def change_of(key):
        now = get("review", key)
        before = get("comparison", key) if p["has_comparison"] else 0
        return now, before, ((now - before) / before * 100 if before else None)

    def delta_pill(pct, before, long=True):
        if pct is None:
            return [html.Span("No comparison data", className="delta-base")]
        tone = "flat" if abs(pct) < 0.05 else "down" if pct < 0 else "up"
        base = f" vs {num(before)} in {p['comparison_label']}" if long else f" vs {num(before)}"
        return [html.Span(pct_text(pct), className=f"delta {tone}"), html.Span(base, className="delta-base")]

    review_start = pd.Timestamp(p["r0"])
    # Main card: revenue, the measure the decision is about
    r_now, r_before, r_pct = change_of("revenue")
    main_card = html.Div(className="kpi main", children=[
        html.Div([
            html.Div(MAIN_LABEL + a_day(p), className="kpi-label"),
            html.Div([html.Span(num(r_now), className="kpi-value"), html.Span(" credits", className="kpi-unit")]),
            html.Div(delta_pill(r_pct, r_before), className="kpi-delta"),
        ]),
        dcc.Graph(figure=sparkline(window["revenue"], review_start, True), className="spark",
                  config={"staticPlot": True}),
    ])
    # Context card: related measures, kept small and gray, with one plain sentence on what they mean
    rows, pcts = [], {}
    for key, label, unit in CONTEXT_MEASURES:
        now, before, pct = change_of(key)
        pcts[key] = pct
        rows.append(html.Div(className="ctx-row", children=[
            html.Div([
                html.Div(label + a_day(p), className="kpi-label"),
                html.Div([html.Span(num(now), className="ctx-value"), html.Span(f" {unit}", className="kpi-unit")]),
                html.Div(delta_pill(pct, before, long=False), className="kpi-delta"),
            ]),
            dcc.Graph(figure=sparkline(window[key], review_start, False, width=96, height=36), className="spark small",
                      config={"staticPlot": True}),
        ]))
    context_card = html.Div(className="kpi context", children=[
        html.Div("For context", className="ctx-title"),
        html.Div(rows, className="ctx-rows"),
        html.P(context_note(pcts, r_pct), className="ctx-note"),
    ])
    return days_badge, headline, [main_card, context_card]


MAIN_LABEL = "Revenue"
CONTEXT_MEASURES = [("players", "Active players", "players"), ("bets", "Number of bets", "bets")]


def context_note(pcts: dict, revenue_pct) -> str:
    """One plain sentence that says how players and bets relate to the revenue change."""
    players, bets = pcts.get("players"), pcts.get("bets")
    if players is None or bets is None or revenue_pct is None:
        return ""
    if abs(players) < 5 and abs(bets) < 5:
        if abs(revenue_pct) < 5:
            return "Players, bets and revenue all stayed about the same."
        return "Players and bets barely changed, so the revenue change is not about fewer players."
    if abs(players) < 5 and bets <= -5:
        return f"About the same number of players, but they placed {abs(bets):.0f}% fewer bets."
    if players <= -5:
        return f"There are fewer active players ({players:+.1f}%), which explains part of the revenue change."
    if players >= 5 and revenue_pct < 0:
        return f"There are more active players ({players:+.1f}%), yet revenue fell: each player brings in less."
    return f"Active players {players:+.1f}% and bets {bets:+.1f}% compared with the comparison period."


def sparkline(s: pd.Series, review_start: pd.Timestamp, main: bool = True,
              width: int = 120, height: int = 44) -> go.Figure:
    """Tiny daily line: gray for the comparison period, blue (revenue) or dark gray (the rest) for the review period."""
    fig = new_fig()
    pos = pd.Series(range(len(s)), index=s.index)
    before, after = s[s.index < review_start], s[s.index >= review_start]
    before = pd.Series(before.values, index=pos[before.index].values)
    after = pd.Series(after.values, index=pos[after.index].values)
    if not before.empty:
        joined = pd.concat([before, after.iloc[:1]])
        fig.add_trace(go.Scatter(x=joined.index, y=joined.values, mode="lines",
                                 line=dict(color=LINE_GRAY if main else "#9aa0a6", width=2 if main else 2.5)))
    # Context lines (players, bets): darker and thicker so they read clearly, but still gray
    fig.add_trace(go.Scatter(x=after.index, y=after.values, mode="lines",
                             line=dict(color=BLUE if main else "#3c4043", width=2 if main else 3)))
    fig.update_layout(template="none", height=height, width=width, margin=dict(l=2, r=2, t=3, b=3),
                      showlegend=False, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return fig


# ---------------------------------------------------------------- View 1: daily revenue
def update_trend(p, vip, chans):
    height = 270
    if p is None:
        return empty_fig("Pick a review period", height), "", None
    s = daily_series(*series_key(vip, chans))["revenue"]
    r0, r1, c0 = (pd.Timestamp(p[k]) for k in ("r0", "r1", "c0"))
    review = s.loc[r0:r1]
    # Baseline from the 8 weeks right before the review period, so the review days never pull it down
    opened = first_open_day(chans)
    usual_from = max(opened, r0 - pd.Timedelta(weeks=USUAL_WEEKS))
    history = s[(s.index >= usual_from) & (s.index < r0)]
    usual_dates = f"{usual_from.day} {usual_from:%b} – {(r0 - pd.Timedelta(days=1)).day} {(r0 - pd.Timedelta(days=1)):%b}"

    fig = new_fig()
    half = pd.Timedelta(hours=12)
    subtitle = f"Review period {p['review_label']}: {num(review.mean())} credits a day on average."
    # Mean line: the average day over the whole history, from the first day in the data to the last
    mean_all = s[s.index >= opened].mean()
    mean_dates = f"{opened.day} {opened:%b} – {LAST_DAY.day} {LAST_DAY:%b}"
    mean_hover = (f"<b>Mean: {num(mean_all)}</b> credits a day<br>Average of every day, {mean_dates}<extra></extra>")
    fig.add_trace(go.Scatter(x=[opened - half, s.index[-1] + half], y=[mean_all, mean_all], mode="lines",
                             line=dict(color=INK_2, width=1.5, dash="dash"), hovertemplate=mean_hover))
    fig.add_annotation(x=1.0, xref="paper", y=mean_all, xanchor="left", xshift=6, showarrow=False, align="left",
                       text=f"<b>Mean</b><br>{num(mean_all)}<br>"
                            + ("all days" if opened == pd.Timestamp(FIRST_DAY) else f"since {opened.day} {opened:%b}"),
                       font=dict(size=11, color=INK_2))
    change = (review.mean() - mean_all) / mean_all * 100 if mean_all else 0
    fig.add_annotation(x=r0 + (r1 - r0) / 2, y=review.min(), yanchor="top", yshift=-6, showarrow=False,
                       text=f"<b>{pct_text(change)}</b> vs mean",
                       font=dict(size=12, color=RED if change < 0 else GREEN_TEXT))
    subtitle += (f" That is {abs(change):.0f}% {'below' if change < 0 else 'above'} the mean of every day "
                 f"since {opened.day} {opened:%b} ({num(mean_all)}).")
    # Usual range: the middle 80% of days in the 8 weeks right before the review period, drawn only over those weeks
    if len(history) >= 14:
        lo, hi = history.quantile(0.10), history.quantile(0.90)
        fig.add_shape(type="rect", xref="x", yref="y", x0=usual_from - half, x1=r1 + half, y0=lo, y1=hi,
                      fillcolor="#000000", opacity=0.07, line_width=0, layer="below")
        fig.add_annotation(x=usual_from, y=hi, xanchor="left", yanchor="bottom", showarrow=False,
                           text=f"Usual range · {usual_dates}", bgcolor="rgba(255,255,255,0.85)",
                           font=dict(size=11, color=INK_2))
        if review.mean() < lo:
            subtitle += f" It is also below the usual range of the {USUAL_WEEKS} weeks before ({num(lo)}–{num(hi)})."
        elif review.mean() > hi:
            subtitle += f" It is also above the usual range of the {USUAL_WEEKS} weeks before ({num(lo)}–{num(hi)})."
    # Whole history in gray, review days in blue
    fig.add_trace(go.Scatter(x=s.index, y=s.values, mode="lines", line=dict(color=LINE_GRAY, width=1.5),
                             customdata=[f"{d:%a %d %b}" for d in s.index],
                             hovertemplate="<b>%{y:,.0f}</b> credits<br>%{customdata}<extra></extra>"))
    fig.add_trace(go.Scatter(x=review.index, y=review.values, mode="lines+markers",
                             line=dict(color=BLUE, width=2.5),
                             marker=dict(size=8, color=BLUE, line=dict(color="white", width=2)),
                             hoverinfo="skip"))
    add_period_strips(fig, p, narrow=True)
    base_layout(fig, height)
    fig.update_layout(hovermode="x", margin=dict(t=58, b=36, r=96))
    span = max(s.max() - s.min(), 1)  # every day in the data is on screen
    fig.update_xaxes(range=[s.index[0] - pd.Timedelta(days=2), s.index[-1] + pd.Timedelta(days=2)],
                     tickformat="%d %b", dtick="M1", ticklabelmode="period",
                     showspikes=True, spikemode="across", spikethickness=1, spikecolor=AXIS, spikedash="solid")
    fig.update_yaxes(range=[s.min() - span * 0.25, s.max() + span * 0.10], tickformat="~s",
                     title=dict(text="Revenue per day", font=dict(color=INK_2)))

    parts = [s.loc[c0:pd.Timestamp(p["c1"])]] if p["has_comparison"] else []
    tbl = pd.concat(parts + [s.loc[r0:r1]]).rename("revenue").rename_axis("day").reset_index()
    tbl["period"] = np.where(tbl["day"] >= r0, "Review", "Comparison")
    return fig, subtitle, table(tbl, {"day": "Date", "period": "Period", "revenue": "Revenue (credits)"})


# ---------------------------------------------------------------- View 2: revenue by VIP
def update_vip(p, vip, chans):
    height = 320
    if p is None or not p["has_comparison"]:
        return empty_fig("Needs a comparison period", height), "", None
    w = in_periods(focus_rows(CUBE, None, chans), p)       # bars: every tier, counted in the chosen channels
    df = w.groupby(["tier", "period"], as_index=False)["revenue"].sum().rename(columns={"revenue": "value"})
    t = compare(df, ["tier"], [TIER_NAMES], p)
    selected = set(vip or TIER_NAMES)
    opacity = [1.0 if tier in selected else 0.3 for tier in t["tier"]]
    chan_note = "" if is_all(chans, CHANNEL_NAMES) else f" In {', '.join(c for c in CHANNEL_NAMES if c in chans)} only."
    worst = t.loc[t["change"].idxmin()] if t["change"].min() < 0 else None
    focused = not (is_all(vip, TIER_NAMES) and is_all(chans, CHANNEL_NAMES))

    fig = new_fig()
    fig.add_trace(go.Bar(x=t["tier"], y=t["comparison"], name=f"Comparison ({p['comparison_label']})",
                         marker=dict(color=COMP_GRAY, opacity=opacity),
                         hovertemplate="<b>%{y:,.0f}</b> credits<br>%{x} · " + p["comparison_label"]
                                       + "<br><i>Click to focus on %{x}</i><extra></extra>"))
    fig.add_trace(go.Bar(x=t["tier"], y=t["review"], name=f"Review ({p['review_label']})",
                         marker=dict(color=BLUE, opacity=opacity),
                         customdata=np.stack([t["change"], t["pct"].fillna(0)], axis=1),
                         hovertemplate=("<b>%{y:,.0f}</b> credits<br>%{x} · " + p["review_label"]
                                        + "<br>%{customdata[0]:+,.0f} (%{customdata[1]:+.1f}%)"
                                        + "<br><i>Click to focus on %{x}</i><extra></extra>")))
    top = max(t["comparison"].max(), t["review"].max(), 1)
    for _, r in t.iterrows():
        fig.add_annotation(x=r["tier"], y=max(r["comparison"], r["review"]), yanchor="bottom", yshift=4,
                           showarrow=False, text=f"<b>{pct_text(r['pct'])}</b>",
                           font=dict(size=12, color=RED if r["change"] < 0 else GREEN_TEXT))
    if worst is not None and not focused:   # "Biggest drop" is only the starting hint, before anything is picked
        i = TIER_NAMES.index(worst["tier"])
        fig.add_shape(type="rect", xref="x", yref="paper", x0=i - 0.48, x1=i + 0.48, y0=0, y1=1,
                      fillcolor=RED, opacity=0.07, line_width=0, layer="below")
        fig.add_annotation(x=worst["tier"], y=1.0, yref="paper", yanchor="bottom", showarrow=False,
                           text="Biggest drop", font=dict(size=12, color=RED))
    base_layout(fig, height, legend=True)
    fig.update_layout(barmode="group", bargap=0.3, bargroupgap=0.08, hovermode="closest", clickmode="event",
                      dragmode=False,
                      legend=dict(orientation="h", x=0, y=-0.14, xanchor="left", yanchor="top"),
                      margin=dict(t=36, b=70))
    fig.update_yaxes(range=[0, top * 1.18], tickformat="~s",
                     title=dict(text="Revenue a day (credits)" if p["per_day"] else "Revenue (credits)",
                                font=dict(color=INK_2)))
    if not is_all(vip, TIER_NAMES):
        # Talk about the tiers that are picked, not the overall biggest drop
        picked = t[t["tier"].isin(vip)]
        before, change = picked["comparison"].sum(), picked["change"].sum()
        pct = change / before * 100 if before else None
        subtitle = (f"{', '.join(picked['tier'])}: {signed_k(change)} credits{a_day(p)} ({pct_text(pct)})." + chan_note)
    else:
        subtitle = (f"{worst['tier']} lost the most: {signed_k(worst['change'])} credits{a_day(p)} "
                    f"({pct_text(worst['pct'])})." if worst is not None else "No VIP tier lost revenue.") + chan_note
    return fig, subtitle, table(t, {"tier": "VIP tier", "comparison": p["comparison_label"],
                                    "review": p["review_label"], "change": "Change", "pct": "Change %"})


# ---------------------------------------------------------------- View 4: daily bets by channel
def update_channels(p, vip, chans):
    height = 320
    if p is None or not p["has_comparison"]:
        return empty_fig("Needs a comparison period", height), "", None
    w = in_periods(focus_rows(CUBE, vip, None), p)         # lines: every channel, for the chosen VIP tiers
    df = w.groupby(["day", "channel"], as_index=False)["bets"].sum().rename(columns={"bets": "value"})
    if df.empty:
        return empty_fig("No bets in these periods", height), "", None
    c0, c1, r0, r1 = (pd.Timestamp(p[k]) for k in ("c0", "c1", "r0", "r1"))
    days = pd.date_range(c0, r1)
    in_period = ((days >= c0) & (days <= c1)) | ((days >= r0) & (days <= r1))
    wide = df.pivot_table(index="day", columns="channel", values="value", aggfunc="sum").reindex(
        index=days, columns=CHANNEL_NAMES)
    for ch in CHANNEL_NAMES:  # before launch: gap (no data); after launch: 0 if no bets that day
        open_days = (wide.index >= LAUNCH[ch]) & in_period
        wide.loc[open_days, ch] = wide.loc[open_days, ch].fillna(0)
    # Average bets per day in each period (days before a channel opened count as 0 bets)
    filled = wide.fillna(0)
    t = pd.DataFrame({"channel": CHANNEL_NAMES,
                      "comparison": [filled.loc[c0:c1, ch].mean() for ch in CHANNEL_NAMES],
                      "review": [filled.loc[r0:r1, ch].mean() for ch in CHANNEL_NAMES]})
    t["change"] = t["review"] - t["comparison"]
    t["pct"] = t["change"] / t["comparison"].where(t["comparison"] > 0) * 100
    drop_ch = t.loc[t["change"].idxmin(), "channel"] if t["change"].min() < 0 else None
    rise_ch = t.loc[t["change"].idxmax(), "channel"] if t["change"].max() > 0 else None

    fig = new_fig()
    focused = not is_all(chans, CHANNEL_NAMES)
    chosen = set(chans or CHANNEL_NAMES)
    order = [ch for ch in CHANNEL_NAMES if ch not in (drop_ch, rise_ch)] + [c for c in (rise_ch, drop_ch) if c]
    order = [ch for ch in order if ch not in chosen] + [ch for ch in order if ch in chosen]  # focus on top
    for ch in order:  # highlighted lines drawn last, on top
        key = ch in (drop_ch, rise_ch)
        color = RED if ch == drop_ch else GREEN if ch == rise_ch else LINE_GRAY
        width = 3 if key else 1.5
        if focused and ch in chosen and not key:
            color, width = INK, 2.5                       # a focused channel without red/green: dark
        fig.add_trace(go.Scatter(x=wide.index, y=wide[ch], mode="lines", name=ch,
                                 line=dict(color=color, width=width),
                                 opacity=0.25 if focused and ch not in chosen else 1.0,
                                 customdata=[ch] * len(wide.index),
                                 hovertemplate=(f"<b>{ch}</b> · %{{x|%a %d %b}}<br><b>%{{y:,.0f}}</b> bets"
                                                f"<br><i>Click to focus on {ch}</i><extra></extra>")))
    # Name each line at its right end, nudged apart so names never overlap
    ends = {ch: wide[ch].dropna().iloc[-1] for ch in CHANNEL_NAMES if not wide[ch].dropna().empty}
    gap = max(np.nanmax(wide.values), 1) * 0.07
    placed: list[float] = []
    for ch, y in sorted(ends.items(), key=lambda kv: kv[1]):
        y_text = max([y] + [prev + gap for prev in placed[-1:]])
        placed.append(y_text)
        key = ch in (drop_ch, rise_ch) or (focused and ch in chosen)
        faded = focused and ch not in chosen
        fig.add_annotation(x=wide.index[-1], y=y_text, xanchor="left", xshift=8, showarrow=False,
                           text=f"<b>{ch}</b>" if key else ch, name=ch, captureevents=True,
                           hovertext=f"Click to focus on {ch}",
                           font=dict(size=12, color="#b0b4b9" if faded else INK if key else INK_2))
    shown = ((FESTIVAL_LAUNCH >= c0) & (FESTIVAL_LAUNCH <= c1 + pd.Timedelta(days=1))) | (
        (FESTIVAL_LAUNCH >= r0) & (FESTIVAL_LAUNCH <= r1)) if FESTIVAL_LAUNCH is not None else False
    if shown and days[0] < FESTIVAL_LAUNCH <= days[-1]:   # only where the launch day is on screen
        fig.add_vline(x=FESTIVAL_LAUNCH - pd.Timedelta(hours=12), line=dict(color=INK_2, width=1, dash="dot"))
        fig.add_annotation(x=FESTIVAL_LAUNCH, y=0.98, yref="paper", xanchor="left", yanchor="top", showarrow=False,
                           text="Festival launch", font=dict(size=11, color=INK_2))
    add_period_strips(fig, p)
    base_layout(fig, height)
    # "closest" so a click picks one line (a unified hover would report every line at that day)
    fig.update_layout(hovermode="closest", hoverdistance=30, clickmode="event", dragmode=False,
                      margin=dict(t=56, r=80))
    fig.update_xaxes(tickformat="%d %b")
    if (r0 - c1).days > 1:
        # Comparison picked months earlier: hide the days in between, so both periods sit side by side
        fig.update_xaxes(rangebreaks=[dict(bounds=[c1 + pd.Timedelta(hours=12), r0 - pd.Timedelta(hours=12)])])
    fig.update_yaxes(rangemode="tozero", title=dict(text="Bets per day", font=dict(color=INK_2)))
    if drop_ch:
        row = t.set_index("channel").loc[drop_ch]
        subtitle = (f"{drop_ch} averaged {num(row['comparison'])} bets a day in {p['comparison_label']} "
                    f"and {num(row['review'])} in {p['review_label']}.")
        if rise_ch:
            subtitle += f" {rise_ch} reached {num(t.set_index('channel').at[rise_ch, 'review'])} a day."
    else:
        subtitle = "No channel lost bets."
    if focused and len(chosen) == 1:                     # one channel in focus: talk about that one
        ch = next(iter(chosen))
        row = t.set_index("channel").loc[ch]
        subtitle = (f"{ch} averaged {num(row['comparison'])} bets a day in {p['comparison_label']} "
                    f"and {num(row['review'])} in {p['review_label']}.")
    return fig, subtitle, table(t, {"channel": "Channel", "comparison": f"Bets/day {p['comparison_label']}",
                                    "review": f"Bets/day {p['review_label']}", "change": "Change", "pct": "Change %"})


# ---------------------------------------------------------------- View 3: VIP x channel drill-down
def update_heat(p, vip, chans):
    height = 320
    if p is None or not p["has_comparison"]:
        return empty_fig("Needs a comparison period", height), "", None
    t = tier_channel_change(p)
    rows = TIER_NAMES[::-1]  # Plotly draws the first row at the bottom: VIP0 on top, VIP4 at the bottom
    z = t.pivot(index="tier", columns="channel", values="change").reindex(index=rows, columns=CHANNEL_NAMES)
    cmp_ = t.pivot(index="tier", columns="channel", values="comparison").reindex(index=rows, columns=CHANNEL_NAMES)
    rev = t.pivot(index="tier", columns="channel", values="review").reindex(index=rows, columns=CHANNEL_NAMES)
    limit = max(abs(z.values.min()), abs(z.values.max()), 1)
    fig = new_fig(go.Heatmap(
        z=z.values, x=CHANNEL_NAMES, y=rows, text=z.map(signed_k).values, texttemplate="%{text}",
        textfont=dict(size=13, color=INK), colorscale=HEAT_SCALE, zmin=-limit, zmax=limit, zmid=0,
        xgap=3, ygap=3, customdata=np.dstack([cmp_.values, rev.values]),
        hovertemplate=("<b>%{text}</b> credits<br>%{y} · %{x}<br>" + p["comparison_label"]
                       + ": %{customdata[0]:,.0f}<br>" + p["review_label"] + ": %{customdata[1]:,.0f}"
                       + "<br><i>Click to focus on %{y} · %{x}</i><extra></extra>"),
        colorbar=dict(title=dict(text="Change (credits a day)" if p["per_day"] else "Change (credits)", side="top"), tickformat="~s", len=0.85,
                      thickness=12, outlinewidth=0),
    ))
    worst = t.loc[t["change"].idxmin()]
    focused = not (is_all(vip, TIER_NAMES) and is_all(chans, CHANNEL_NAMES))
    frames = []
    if focused:
        # A black frame around what the page is focused on: VIP rows, channel columns, or both (cells)
        row_ix = [rows.index(t_) for t_ in rows if is_all(vip, TIER_NAMES) or t_ in vip]
        col_ix = [CHANNEL_NAMES.index(c) for c in CHANNEL_NAMES if is_all(chans, CHANNEL_NAMES) or c in chans]
        for r_lo, r_hi in runs(row_ix):
            for c_lo, c_hi in runs(col_ix):
                frames.append((c_lo, c_hi, r_lo, r_hi))
    elif worst["change"] < 0:
        # Nothing picked yet: frame the biggest loss, as the place to start
        xi, yi = CHANNEL_NAMES.index(worst["channel"]), rows.index(worst["tier"])
        frames.append((xi, xi, yi, yi))
    fig.update_layout(shapes=[dict(type="rect", x0=c_lo - 0.5, x1=c_hi + 0.5, y0=r_lo - 0.5, y1=r_hi + 0.5,
                                   line=dict(color=INK, width=3)) for c_lo, c_hi, r_lo, r_hi in frames])
    base_layout(fig, height)
    fig.update_layout(margin=dict(l=70, t=16, b=44), clickmode="event", dragmode=False)
    fig.update_xaxes(linecolor="white", ticks="", tickfont=dict(color=INK, size=13))
    fig.update_yaxes(showgrid=False, linecolor="white", tickfont=dict(color=INK, size=13))
    unit = "Credits a day" if p["per_day"] else "Credits"
    subtitle = f"{unit} vs {p['comparison_label']} (red = loss, green = gain)."
    if worst["change"] < 0:
        subtitle += f" Biggest loss: {worst['tier']} in {worst['channel']}, {signed_k(worst['change'])}."
    if focused:
        framed = t[(t["tier"].isin(vip or TIER_NAMES)) & (t["channel"].isin(chans or CHANNEL_NAMES))]
        subtitle = (f"{unit} vs {p['comparison_label']} (red = loss, green = gain). "
                    f"Framed: {focus_label(vip, chans)}, {signed_k(framed['change'].sum())} credits{a_day(p)}.")
    out = t.sort_values("change")
    return fig, subtitle, table(out, {"tier": "VIP tier", "channel": "Channel", "comparison": p["comparison_label"],
                                      "review": p["review_label"], "change": "Change", "pct": "Change %"})


# ---------------------------------------------------------------- one callback for the whole page
# Any click (a chart, a chip, the dates) sends ONE request and gets every chart back at once.
# The clicked chart's clickData is cleared afterwards, so clicking the same bar again works too.
@app.callback(
    Output("vip-filter", "value"), Output("channel-filter", "value"), Output("focus-store", "data"),
    Output("vip-graph", "clickData"), Output("chan-graph", "clickData"),
    Output("chan-graph", "clickAnnotationData"), Output("heat-graph", "clickData"),
    Output("focus-text", "children"), Output("focus-clear", "style"),
    Output("compare-range", "start_date"), Output("compare-range", "end_date"),
    Output("compare-range", "max_date_allowed"), Output("compare-mode", "data"),
    Output("compare-badge", "children"), Output("compare-badge", "className"), Output("compare-auto", "style"),
    Output("review-days", "children"),
    Output("headline", "children"), Output("kpi-row", "children"),
    Output("trend-graph", "figure"), Output("trend-sub", "children"), Output("trend-table", "children"),
    Output("vip-graph", "figure"), Output("vip-sub", "children"), Output("vip-table", "children"),
    Output("chan-graph", "figure"), Output("chan-sub", "children"), Output("chan-table", "children"),
    Output("heat-graph", "figure"), Output("heat-sub", "children"), Output("heat-table", "children"),
    Input("review-range", "start_date"), Input("review-range", "end_date"),
    Input("compare-range", "start_date"), Input("compare-range", "end_date"), Input("compare-auto", "n_clicks"),
    Input("vip-filter", "value"), Input("channel-filter", "value"),
    Input("vip-all", "n_clicks"), Input("channel-all", "n_clicks"), Input("focus-clear", "n_clicks"),
    Input("vip-graph", "clickData"), Input("chan-graph", "clickData"),
    Input("chan-graph", "clickAnnotationData"), Input("heat-graph", "clickData"),
    State("focus-store", "data"), State("compare-mode", "data"),
)
def refresh(start, end, cstart, cend, _auto, vip, chans, _vip_all, _chan_all, _clear,
            vip_click, chan_click, chan_label_click, heat_click, before, mode):
    trigger = ctx.triggered_id
    prop_ids = set(ctx.triggered_prop_ids) if ctx.triggered_prop_ids else set()
    vip, chans = next_focus(trigger, prop_ids, vip, chans, vip_click, chan_click, chan_label_click, heat_click,
                            before)
    # Comparison period: picking its dates switches to "Custom"; "Auto" (or dates that overlap the review period)
    # goes back to the same number of days right before the review period
    if trigger == "compare-auto":
        mode = "auto"
    elif trigger == "compare-range":
        mode = "custom"
    custom = mode == "custom"
    p = get_periods(start, end, cstart if custom else None, cend if custom else None)
    mode = "auto" if p is None or p["auto"] else "custom"
    if p is None:
        compare_out = (None, None, no_update, mode, "", "badge auto", {"display": "none"})
    else:
        shown = (p["c0"], p["c1"]) if p["has_comparison"] else (None, None)
        if mode == "auto":
            badge, badge_class, auto_btn = "Auto", "badge auto", {"display": "none"}
        else:
            badge = f"Custom · {p['c_days']} day{'s' if p['c_days'] > 1 else ''}"
            badge_class, auto_btn = "badge custom", {}
        compare_out = (*shown, p["r0"] - timedelta(days=1), mode, badge, badge_class, auto_btn)
    return (vip, chans, {"vip": vip, "chans": chans}, None, None, None, None,
            *update_focus(vip, chans),
            *compare_out,
            *update_header(p, vip, chans),
            *update_trend(p, vip, chans),
            *update_vip(p, vip, chans),
            *update_channels(p, vip, chans),
            *update_heat(p, vip, chans))


if __name__ == "__main__":
    app.run(debug=False, host="127.0.0.1", port=8050)
