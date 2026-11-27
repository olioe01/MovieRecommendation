"""Plotly-diagramok egységes, sötét témához lépcsőzött stílusa.

Színek: validált sötét módú kategorikus paletta (kék, narancs, akvamarin,
sárga …) fix sorrendben; divergáló skála kék (pozitív) ↔ piros (negatív),
szürke semleges középponttal. Egy diagram = egy tengely.
"""
from __future__ import annotations

import plotly.graph_objects as go

CATEGORICAL = ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#0ca30c", "#9085e9", "#e66767"]
POSITIVE = "#3987e5"
NEGATIVE = "#e66767"
NEUTRAL = "#383835"
TEXT_PRIMARY = "#f0efec"
TEXT_SECONDARY = "#c3c2b7"
GRID = "rgba(195,194,183,0.12)"


def style(fig: go.Figure, title: str | None = None, height: int = 340, legend: bool = False) -> go.Figure:
    fig.update_layout(
        title=dict(text=title, font=dict(size=15, color=TEXT_PRIMARY), x=0, xanchor="left") if title else None,
        height=height, margin=dict(l=10, r=10, t=44 if title else 10, b=10),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=TEXT_SECONDARY, size=12), showlegend=legend,
        legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0, font=dict(color=TEXT_PRIMARY)),
        hoverlabel=dict(bgcolor="#262626", font_color=TEXT_PRIMARY, bordercolor="#444"),
        bargap=0.25,
    )
    fig.update_xaxes(gridcolor=GRID, zeroline=False, linecolor=GRID)
    fig.update_yaxes(gridcolor=GRID, zeroline=False, linecolor=GRID)
    return fig


def bar(x, y, title: str, x_title: str, y_title: str, color: str = POSITIVE, hover: str | None = None,
        horizontal: bool = False, height: int = 340, colors=None, customdata=None) -> go.Figure:
    marker = dict(color=colors or color, line=dict(color="#141414", width=2), cornerradius=4)
    if horizontal:
        trace = go.Bar(x=y, y=x, orientation="h", marker=marker, hovertemplate=hover, customdata=customdata)
    else:
        trace = go.Bar(x=x, y=y, marker=marker, hovertemplate=hover, customdata=customdata)
    fig = go.Figure(trace)
    style(fig, title, height)
    fig.update_xaxes(title=y_title if horizontal else x_title)
    fig.update_yaxes(title=x_title if horizontal else y_title)
    if horizontal:
        fig.update_yaxes(autorange="reversed")
    return fig


def diverging_bar(labels, values, title: str, value_title: str, hover: str, customdata=None,
                  height: int = 360) -> go.Figure:
    colors = [POSITIVE if v >= 0 else NEGATIVE for v in values]
    fig = bar(labels, values, title, "", value_title, horizontal=True, colors=colors, hover=hover,
              customdata=customdata, height=height)
    fig.add_vline(x=0, line_color="#8a8a8a", line_width=1)
    return fig


def lines(x, series: dict[str, list], title: str, x_title: str, y_title: str, height: int = 340,
          y_range=None) -> go.Figure:
    fig = go.Figure()
    for i, (name, values) in enumerate(series.items()):
        fig.add_trace(go.Scatter(x=x, y=values, name=name, mode="lines+markers",
                                 line=dict(color=CATEGORICAL[i % len(CATEGORICAL)], width=2),
                                 marker=dict(size=8, line=dict(color="#141414", width=2)),
                                 hovertemplate=f"{name}: %{{y:.2f}}<extra>%{{x}}</extra>"))
    style(fig, title, height, legend=len(series) >= 2)
    fig.update_layout(hovermode="x unified")
    fig.update_xaxes(title=x_title)
    fig.update_yaxes(title=y_title, range=y_range)
    return fig
