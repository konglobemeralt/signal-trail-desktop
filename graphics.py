"""Shared Cairo drawings for the desktop view and A4 PDF."""
from datetime import datetime, timezone
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import cairo

from survey import PRIMARY, format_value, metric_title

INK = (.09, .16, .21)
MUTED = (.30, .36, .41)
LINE = (.83, .87, .89)
PAPER = (.96, .98, .98)
ACCENT = (.02, .40, .42)


def rectangle(ctx, x, y, w, h, color):
    ctx.set_source_rgb(*color)
    ctx.rectangle(x, y, w, h)
    ctx.fill()


def label(ctx, x, y, text, size=11, color=INK, bold=False):
    ctx.set_source_rgb(*color)
    ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size)
    ctx.move_to(x, y)
    ctx.show_text(text)


def line(ctx, x1, y1, x2, y2, color=LINE, width=1):
    ctx.set_source_rgb(*color)
    ctx.set_line_width(width)
    ctx.move_to(x1, y1)
    ctx.line_to(x2, y2)
    ctx.stroke()


def pin(ctx, x, y, selected=False, missing=False):
    ctx.set_source_rgb(*(INK if selected else MUTED if missing else ACCENT))
    ctx.new_sub_path()
    ctx.arc(x, y, 7 if selected else 3.5, 0, math.tau)
    if selected:
        ctx.set_line_width(2)
        ctx.stroke()
    else:
        ctx.fill()


def chart(ctx, w, h, data, key, selected=None):
    rectangle(ctx, 0, 0, w, h, PAPER)
    values = [p.values.get(key) for p in data.points]
    valid = [v for v in values if v is not None]
    label(ctx, 14, 22, metric_title(key), 12, bold=True)
    if not valid:
        label(ctx, 14, h / 2, "No readings for this metric.", 11, MUTED)
        return []
    lo, hi = min(valid), max(valid)
    if lo == hi:
        lo, hi = lo - 1, hi + 1
        if key == "https_ms":
            lo = max(lo, 0)
    left, right, top, bottom = 67, w - 24, 42, h - 32
    for fraction in (0, .5, 1):
        y = bottom - fraction * (bottom - top)
        line(ctx, left, y, right, y)
        label(ctx, 8, y + 3, format_value(lo + (hi - lo) * fraction), 9, MUTED)
    label(ctx, left, h - 11, f"Sample order    1 to {len(values):,}", 10, MUTED)
    hits = []
    previous = None
    active = None
    for i, value in enumerate(values):
        x = (left + right) / 2 if len(values) == 1 else left + (right - left) * i / (len(values) - 1)
        if value is None:
            previous = None
            if i == selected:
                line(ctx, x, top, x, bottom, MUTED)
            continue
        y = bottom - (value - lo) / (hi - lo) * (bottom - top)
        if previous is not None:
            line(ctx, *previous, x, y, ACCENT)
        pin(ctx, x, y)
        hits.append((x, y, i))
        if i == selected:
            active = (x, y)
        previous = (x, y)
    if active:
        pin(ctx, *active, selected=True)
    return hits


def map_view(ctx, w, h, data, key, selected=None):
    rectangle(ctx, 0, 0, w, h, PAPER)
    label(ctx, 14, 22, "Indoor placement grid" if data.indoor else "Outdoor route schematic", 12, bold=True)
    positions = [p.position for p in data.points if p.position is not None]
    if not positions:
        label(ctx, 14, h / 2, "No location data in this export.", 11, MUTED)
        return []
    left, top, width, height = 20, 38, w - 40, h - 66
    if data.indoor:
        size = min(width, height)
        left += (width - size) / 2
        top += (height - size) / 2
        width = height = size
        for n in range(5):
            x, y = left + width * n / 4, top + height * n / 4
            line(ctx, x, top, x, top + height)
            line(ctx, left, y, left + width, y)
        locations = iter(positions)
    else:
        reference_lon, reference_lat = positions[0]
        longitude_scale = math.cos(math.radians(reference_lat))
        relative = [(((x - reference_lon + 180) % 360 - 180) * longitude_scale, reference_lat - y)
                    for x, y in positions]
        xs, ys = zip(*relative)
        span_x, span_y = max(xs) - min(xs), max(ys) - min(ys)
        scale = max(span_x / width, span_y / height) or 1
        mid_x, mid_y = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
        locations = iter((.5 + (x - mid_x) / scale / width, .5 + (y - mid_y) / scale / height)
                         for x, y in relative)
    previous = None
    hits = []
    active = None
    for index, sample in enumerate(data.points):
        if sample.position is None:
            previous = None
            continue
        u, v = next(locations)
        x, y = left + u * width, top + v * height
        if previous is not None and not data.indoor:
            line(ctx, *previous, x, y, MUTED, 1.4)
        if index == selected:
            active = (x, y)
        previous = (x, y)
        hits.append((x, y, index))
    for x, y, index in sorted(hits, key=lambda hit: key in data.points[hit[2]].values):
        pin(ctx, x, y, missing=key not in data.points[index].values)
    if active:
        pin(ctx, *active, selected=True)
    label(ctx, 14, h - 9, "Teal: reading available    Gray: reading missing", 9, MUTED)
    return hits


def report(destination, data, key, include_location=False):
    """Write a one-page PDF and replace the destination only after Cairo succeeds."""
    destination = Path(destination)
    with NamedTemporaryFile(dir=destination.parent, prefix=".signal-trail-", suffix=".pdf", delete=False) as output:
        temporary = Path(output.name)
    try:
        with cairo.PDFSurface(str(temporary), 595.28, 841.89) as surface:
            surface.set_metadata(cairo.PDF_METADATA_TITLE, "Signal Trail survey report")
            ctx = cairo.Context(surface)
            rectangle(ctx, 0, 0, 595.28, 113, ACCENT)
            label(ctx, 34, 30, "SIGNAL TRAIL", 11, (1, 1, 1), True)
            label(ctx, 34, 66, "Survey report", 30, (1, 1, 1), True)
            label(ctx, 34, 92, f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC", 10, (1, 1, 1))
            label(ctx, 34, 142, data.date_range, 12, bold=True)
            label(ctx, 34, 162, f"{len(data.points):,} survey samples   •   {data.source}", 11, MUTED)
            rectangle(ctx, 34, 181, 527, 26, PAPER)
            columns = (44, 297, 370, 439, 509)
            for x, heading in zip(columns, ("Metric", "Valid", "Min", "Median", "Max")):
                label(ctx, x, 198, heading, 10, bold=True)
            keys = tuple(dict.fromkeys((*PRIMARY, key)))
            for index, metric in enumerate(keys):
                y = 224 + index * 21
                count, low, middle, high = data.stats(metric)
                for x, item in zip(columns, (metric_title(metric), f"{count:,}", *map(format_value, (low, middle, high)))):
                    label(ctx, x, y, item, 10)
                line(ctx, 34, y + 7, 561, y + 7)
            ctx.save()
            ctx.translate(34, 334)
            chart(ctx, 527, 188 if include_location else 283, data, key)
            ctx.restore()
            if include_location:
                ctx.save()
                ctx.translate(34, 537)
                map_view(ctx, 527, 209, data, key)
                ctx.restore()
            label(ctx, 34, 772, f"Source: Signal Trail 2.4 export ({data.source}). Times are UTC.", 9, MUTED)
            label(ctx, 34, 789, "Blank readings are excluded from statistics and break the chart line. Zero is valid.", 9, MUTED)
            privacy = ("Location schematic included. Relative geometry may reveal the survey layout."
                       if include_location else "Location detail omitted. The report includes survey timestamps.")
            label(ctx, 34, 806, privacy, 9, MUTED)
            ctx.show_page()
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
