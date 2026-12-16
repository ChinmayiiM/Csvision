"""Deterministic headless Matplotlib chart renderer for PDF dashboard exports."""

from __future__ import annotations

import io
from typing import Any

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

_PALETTE = [
    "#2563EB",
    "#0D9488",
    "#D97706",
    "#DC2626",
    "#7C3AED",
    "#059669",
    "#EA580C",
    "#0284C7",
]


def _truncate_label(label: Any, max_len: int = 18) -> str:
    text = str(label if label is not None else "NULL")
    return text if len(text) <= max_len else f"{text[: max_len - 1]}..."


def render_widget_chart_png(
    *,
    title: str,
    chart_type: str,
    widget_data: dict[str, Any],
    max_points: int = 500,
) -> io.BytesIO | None:
    """Render a deterministic PNG image for a Phase 6 CHART widget without pyplot global state."""
    labels = list(widget_data.get("labels") or [])
    series = list(widget_data.get("series") or [])
    rows = list(widget_data.get("rows") or [])
    ct = chart_type.lower()

    fig = Figure(figsize=(6.8, 3.2), dpi=150)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)
    ax.set_title(title[:80], fontsize=10, fontweight="bold", pad=10, color="#0F172A")
    ax.tick_params(labelsize=8, colors="#334155")

    rendered = False

    if ct in ("pie", "donut") and labels and series:
        raw_vals = [float(v or 0.0) for v in (series[0].get("data") or [])][:max_points]
        pairs = [
            (lbl, max(val, 0.0))
            for lbl, val in zip(labels[: len(raw_vals)], raw_vals, strict=False)
            if val > 0
        ]
        if pairs:
            lbls = [_truncate_label(p[0], 16) for p in pairs]
            vals = [p[1] for p in pairs]
            wedgeprops = (
                {"width": 0.45, "edgecolor": "white"} if ct == "donut" else {"edgecolor": "white"}
            )
            ax.pie(
                vals,
                labels=lbls,
                autopct="%1.1f%%",
                pctdistance=0.78 if ct == "donut" else 0.65,
                colors=_PALETTE[: len(vals)],
                wedgeprops=wedgeprops,
                textprops={"fontsize": 7.5},
            )
            ax.set_aspect("equal")
            rendered = True

    elif ct == "scatter" and rows:
        pts = [r for r in rows if r.get("x") is not None and r.get("y") is not None][:max_points]
        if pts:
            xs = [float(p["x"]) for p in pts]
            ys = [float(p["y"]) for p in pts]
            ax.scatter(xs, ys, s=16, alpha=0.75, color=_PALETTE[0], edgecolors="none")
            ds_schema = widget_data.get("data_schema") or {}
            ax.set_xlabel(str(ds_schema.get("x_column") or "X"), fontsize=8)
            ax.set_ylabel(str(ds_schema.get("y_column") or "Y"), fontsize=8)
            ax.grid(True, linestyle="--", alpha=0.3)
            rendered = True

    elif ct == "heatmap" and rows:
        row_keys = list(dict.fromkeys(_truncate_label(r.get("row"), 14) for r in rows))[:20]
        col_keys = list(dict.fromkeys(_truncate_label(r.get("column"), 14) for r in rows))[:20]
        if row_keys and col_keys:
            lookup = {
                (_truncate_label(r.get("row"), 14), _truncate_label(r.get("column"), 14)): (
                    float(r["value"]) if isinstance(r.get("value"), int | float) else 0.0
                )
                for r in rows
            }
            matrix = [[lookup.get((rk, ck), 0.0) for ck in col_keys] for rk in row_keys]
            im = ax.imshow(matrix, cmap="Blues", aspect="auto")
            fig.colorbar(im, ax=ax, fraction=0.04, pad=0.04)
            ax.set_xticks(range(len(col_keys)))
            ax.set_xticklabels(col_keys, rotation=35, ha="right", fontsize=7)
            ax.set_yticks(range(len(row_keys)))
            ax.set_yticks(range(len(row_keys)))
            ax.set_yticklabels(row_keys, fontsize=7)
            rendered = True

    elif ct in ("bar", "line", "area", "histogram") and labels and series:
        limit = min(len(labels), max_points)
        x_labels = [_truncate_label(lbl, 15) for lbl in labels[:limit]]
        x_idx = list(range(len(x_labels)))
        series_list = [s for s in series if isinstance(s.get("data"), list)][:6]
        if series_list:
            if ct in ("line", "area"):
                for s_i, s in enumerate(series_list):
                    vals = [
                        float(v) if isinstance(v, int | float) else 0.0
                        for v in (s.get("data") or [])[:limit]
                    ]
                    color = _PALETTE[s_i % len(_PALETTE)]
                    ax.plot(
                        x_idx[: len(vals)],
                        vals,
                        marker="o",
                        markersize=3,
                        linewidth=1.6,
                        label=str(s.get("name", f"Series {s_i + 1}"))[:20],
                        color=color,
                    )
                    if ct == "area":
                        ax.fill_between(x_idx[: len(vals)], vals, alpha=0.22, color=color)
                ax.set_xticks(x_idx[:: max(1, len(x_idx) // 10)])
                ax.set_xticklabels(
                    [x_labels[i] for i in x_idx[:: max(1, len(x_idx) // 10)]],
                    rotation=30,
                    ha="right",
                )
            else:
                # Bar or Histogram
                n_s = len(series_list)
                bar_w = 0.75 / max(n_s, 1)
                for s_i, s in enumerate(series_list):
                    vals = [
                        float(v) if isinstance(v, int | float) else 0.0
                        for v in (s.get("data") or [])[:limit]
                    ]
                    offsets = [xi + (s_i - (n_s - 1) / 2.0) * bar_w for xi in x_idx[: len(vals)]]
                    ax.bar(
                        offsets,
                        vals,
                        width=bar_w * 0.92,
                        label=str(s.get("name", f"Series {s_i + 1}"))[:20],
                        color=_PALETTE[s_i % len(_PALETTE)],
                    )
                ax.set_xticks(x_idx[:: max(1, len(x_idx) // 12)])
                ax.set_xticklabels(
                    [x_labels[i] for i in x_idx[:: max(1, len(x_idx) // 12)]],
                    rotation=30,
                    ha="right",
                )
            ax.grid(True, axis="y", linestyle="--", alpha=0.35)
            if len(series_list) > 1:
                ax.legend(fontsize=7.5, frameon=False)
            rendered = True

    if not rendered:
        return None

    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    fig.tight_layout()
    out = io.BytesIO()
    fig.savefig(out, format="png", bbox_inches="tight", facecolor="white")
    out.seek(0)
    return out
