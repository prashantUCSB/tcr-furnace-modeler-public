"""
Shared matplotlib plot utilities.

Provides:
  attach_mouse_tracker(canvas, ax) -> cid
      Attaches a (x,y) coordinate overlay and crosshair to *ax* on *canvas*.
      Returns the connection-id; pass it back to canvas.mpl_disconnect() when
      the axes is about to be recreated (fig.clf() → add_subplot() flow).
"""
from __future__ import annotations

import matplotlib.ticker as _ticker
from src.ui.theme import COLORS


def _fmt(v: float) -> str:
    """Format a coordinate value with appropriate precision."""
    av = abs(v)
    if av == 0.0:
        return "0"
    if av < 0.001 or av >= 1e6:
        return f"{v:.3e}"
    if av < 1.0:
        return f"{v:.4f}"
    if av < 100.0:
        return f"{v:.3f}"
    if av < 10000.0:
        return f"{v:.1f}"
    return f"{v:.0f}"


def attach_mouse_tracker(canvas, ax) -> int:
    """
    Attach live (x, y) coordinate display to *ax*.

    - Corner text overlay: shows formatted coordinates near the top-right
      of the axes.
    - Crosshair: thin dashed white lines that follow the cursor.

    Returns the mpl connection id so the caller can disconnect before
    re-creating the axes (``canvas.mpl_disconnect(cid)``).
    """
    # Crosshair lines — initially invisible
    hline = ax.axhline(
        y=ax.get_ylim()[0],
        color="white", lw=0.8, linestyle="--", alpha=0.0, zorder=9,
    )
    vline = ax.axvline(
        x=ax.get_xlim()[0],
        color="white", lw=0.8, linestyle="--", alpha=0.0, zorder=9,
    )

    # Corner coordinate text
    coord_txt = ax.text(
        0.985, 0.975, "",
        transform=ax.transAxes,
        ha="right", va="top", fontsize=8,
        color=COLORS["text_primary"],
        bbox=dict(
            boxstyle="round,pad=0.25",
            facecolor=COLORS["bg_card"],
            edgecolor=COLORS["border"],
            alpha=0.82,
        ),
        zorder=12,
    )

    def _on_move(event):
        if event.inaxes is not ax:
            changed = hline.get_alpha() > 0 or bool(coord_txt.get_text())
            if changed:
                hline.set_alpha(0.0)
                vline.set_alpha(0.0)
                coord_txt.set_text("")
                canvas.draw_idle()
            return

        x, y = event.xdata, event.ydata
        if x is None or y is None:
            return

        hline.set_ydata([y, y])
        hline.set_alpha(0.40)
        vline.set_xdata([x, x])
        vline.set_alpha(0.40)
        coord_txt.set_text(f"{_fmt(x)},  {_fmt(y)}")
        canvas.draw_idle()

    return canvas.mpl_connect("motion_notify_event", _on_move)
