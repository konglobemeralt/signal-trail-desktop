#!/usr/bin/python3
"""GTK 3 desktop companion and scriptable local PDF export."""
import argparse
import csv
from pathlib import Path
import sys

import cairo

from graphics import chart, map_view, report
from survey import METRICS, format_value, load, metric_title

ERRORS = (OSError, ValueError, csv.Error, cairo.Error)


def desktop(initial_file):
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_foreign("cairo")
    from gi.repository import Gdk, Gtk

    class Window(Gtk.Window):
        def __init__(self):
            super().__init__(title="Signal Trail Desktop")
            self.set_default_size(970, 690)
            self.connect("destroy", Gtk.main_quit)
            self.data = self.path = self.selected = None
            self.key = next(iter(METRICS))
            self.hits = {}

            header = Gtk.HeaderBar(title="Signal Trail Desktop", show_close_button=True)
            self.set_titlebar(header)
            open_button = Gtk.Button.new_with_mnemonic("_Open Survey…")
            open_button.connect("clicked", self.open_file)
            header.pack_start(open_button)
            self.export_button = Gtk.Button.new_with_mnemonic("_Export PDF…")
            self.export_button.set_sensitive(False)
            self.export_button.connect("clicked", self.export_file)
            header.pack_end(self.export_button)

            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=14)
            self.add(body)
            controls = Gtk.Box(spacing=8)
            body.pack_start(controls, False, False, 0)
            metric_label = Gtk.Label.new_with_mnemonic("_Metric")
            controls.pack_start(metric_label, False, False, 0)
            self.metric = Gtk.ComboBoxText()
            metric_label.set_mnemonic_widget(self.metric)
            for key in METRICS:
                self.metric.append(key, metric_title(key))
            self.metric.set_active_id(self.key)
            self.metric.connect("changed", self.change_metric)
            controls.pack_start(self.metric, False, False, 0)
            self.summary = Gtk.Label(xalign=0, wrap=True, selectable=True)
            self.summary.set_text("Open an indoor CSV, outdoor CSV or outdoor GeoJSON export.")
            body.pack_start(self.summary, False, False, 0)

            views = Gtk.Box(spacing=10, homogeneous=True)
            body.pack_start(views, True, True, 0)
            self.areas = []
            for renderer, name in ((map_view, "Survey locations"), (chart, "Readings chart")):
                area = Gtk.DrawingArea()
                area.get_accessible().set_name(name)
                area.set_size_request(280, 210)
                area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
                area.connect("draw", self.draw_view, renderer)
                area.connect("button-press-event", self.select_on_plot)
                views.pack_start(area, True, True, 0)
                self.areas.append(area)

            self.store = Gtk.ListStore(int, str, str, str, str)
            self.tree = Gtk.TreeView(model=self.store)
            self.tree.get_accessible().set_name("Survey readings")
            for column, title in enumerate(("Sample", "Time (UTC)", metric_title(self.key), "Position", "HTTPS probe")):
                cell = Gtk.CellRendererText()
                view_column = Gtk.TreeViewColumn(title, cell, text=column)
                view_column.set_resizable(True)
                self.tree.append_column(view_column)
            self.tree.get_selection().connect("changed", self.select_row)
            scroller = Gtk.ScrolledWindow()
            scroller.set_min_content_height(145)
            scroller.add(self.tree)
            body.pack_start(scroller, True, True, 0)
            self.detail = Gtk.Label(xalign=0, wrap=True, selectable=True)
            body.pack_start(self.detail, False, False, 0)
            self.show_all()
            if initial_file:
                self.import_file(initial_file)

        def message(self, title, detail, error=False):
            dialog = Gtk.MessageDialog(
                transient_for=self, modal=True, buttons=Gtk.ButtonsType.CLOSE,
                message_type=Gtk.MessageType.ERROR if error else Gtk.MessageType.INFO, text=title,
            )
            dialog.format_secondary_text(detail)
            dialog.run()
            dialog.destroy()

        def chooser(self, title, action, accept):
            return Gtk.FileChooserNative.new(title, self, action, accept, "_Cancel")

        def open_file(self, _button):
            dialog = self.chooser("Open Signal Trail export", Gtk.FileChooserAction.OPEN, "_Open")
            supported = Gtk.FileFilter()
            supported.set_name("Signal Trail exports")
            for pattern in ("*.[cC][sS][vV]", "*.[gG][eE][oO][jJ][sS][oO][nN]", "*.[jJ][sS][oO][nN]"):
                supported.add_pattern(pattern)
            dialog.add_filter(supported)
            response = dialog.run()
            path = dialog.get_filename()
            dialog.destroy()
            if response == Gtk.ResponseType.ACCEPT and path:
                self.import_file(path)

        def import_file(self, path):
            try:
                data = load(path)
            except ERRORS as exc:
                self.message("Could not open survey", str(exc), error=True)
                return
            self.data, self.path = data, Path(path)
            self.export_button.set_sensitive(True)
            initial = next((key for key in METRICS if any(key in p.values for p in data.points)), self.key)
            self.metric.set_active_id(initial)
            self.refresh(reset_selection=True)

        def change_metric(self, combo):
            self.key = combo.get_active_id()
            self.refresh()

        def refresh(self, reset_selection=False):
            if self.data is None:
                return
            selected = None if reset_selection else self.selected
            self.selected = None
            count, low, middle, high = self.data.stats(self.key)
            total = len(self.data.points)
            located = sum(p.position is not None for p in self.data.points)
            self.summary.set_text(
                f"{self.path.name}  ·  {self.data.source}  ·  {self.data.date_range}\n"
                f"{total:,} samples  ·  {count:,} valid readings  ·  {total - count:,} missing  ·  {located:,} located\n"
                f"Min {format_value(low)}  ·  Median {format_value(middle)}  ·  Max {format_value(high)}"
            )
            self.tree.get_column(2).set_title(metric_title(self.key))
            self.store.clear()
            for index, point in enumerate(self.data.points, 1):
                self.store.append((index, point.time.strftime("%Y-%m-%d %H:%M:%S"),
                                   format_value(point.values.get(self.key)),
                                   "Located" if point.position is not None else "Unlocated",
                                   point.latency_state or "—"))
            if selected is not None:
                self.focus_row(selected)
            else:
                self.update_selection()

        def update_selection(self):
            if self.selected is None:
                self.detail.set_text("Select a sample in the table or click a plotted point.")
            else:
                point = self.data.points[self.selected]
                value = point.values.get(self.key)
                reading = "Missing reading" if value is None else format_value(value)
                position = "Located" if point.position is not None else "Unlocated"
                self.detail.set_text(f"Sample {self.selected + 1:,}  ·  {metric_title(self.key)}: {reading}  ·  {position}")
            for area in self.areas:
                area.queue_draw()

        def select_row(self, selection):
            model, row = selection.get_selected()
            self.selected = model[row][0] - 1 if row is not None else None
            self.update_selection()

        def draw_view(self, area, ctx, renderer):
            if self.data is not None:
                self.hits[area] = renderer(ctx, area.get_allocated_width(), area.get_allocated_height(),
                                           self.data, self.key, self.selected)

        def focus_row(self, index):
            path = Gtk.TreePath.new_from_indices([index])
            self.tree.get_selection().select_path(path)
            self.tree.scroll_to_cell(path, None, False, 0, 0)

        def select_on_plot(self, area, event):
            distances = sorted(((x - event.x) ** 2 + (y - event.y) ** 2, i)
                               for x, y, i in self.hits.get(area, ()))
            nearby = [i for distance, i in distances if distance <= 100]
            if nearby:
                index = (nearby.index(self.selected) + 1) % len(nearby) if self.selected in nearby else 0
                self.focus_row(nearby[index])

        def export_file(self, _button):
            options = Gtk.Dialog(title="PDF location privacy", transient_for=self, modal=True)
            options.add_button("_Cancel", Gtk.ResponseType.CANCEL)
            options.add_button("_Continue", Gtk.ResponseType.OK)
            content = options.get_content_area()
            content.set_border_width(14)
            detail = Gtk.Label(
                label="The PDF includes timestamps and readings. A location schematic can reveal the survey layout.",
                wrap=True, max_width_chars=58, xalign=0,
            )
            choice = Gtk.CheckButton.new_with_mnemonic("_Include a schematic without exact coordinates")
            content.add(detail)
            content.add(choice)
            options.show_all()
            response = options.run()
            include_location = choice.get_active()
            options.destroy()
            if response != Gtk.ResponseType.OK:
                return
            dialog = self.chooser("Save survey report", Gtk.FileChooserAction.SAVE, "_Save")
            dialog.set_current_name("signal-trail-report.pdf")
            dialog.set_do_overwrite_confirmation(True)
            response = dialog.run()
            filename = dialog.get_filename()
            dialog.destroy()
            if response != Gtk.ResponseType.ACCEPT or not filename:
                return
            if Path(filename).suffix.lower() != ".pdf":
                self.message("Choose a .pdf filename", "The report is saved as a PDF.", error=True)
                return
            try:
                report(filename, self.data, self.key, include_location)
            except ERRORS as exc:
                self.message("Could not save report", str(exc), error=True)
                return
            self.message("Report saved", filename)

    available, _ = Gtk.init_check(None)
    if not available:
        raise ValueError("GTK could not open a display. Launch from an Ubuntu desktop session or use --pdf.")
    Window()
    Gtk.main()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("survey", nargs="?", type=Path)
    parser.add_argument("--pdf", type=Path, help="write a local PDF without opening the desktop window")
    parser.add_argument("--metric", choices=METRICS, help="metric to chart in the PDF (default: Wi-Fi RSSI)")
    parser.add_argument("--include-location", action="store_true", help="include a schematic without exact coordinates")
    args = parser.parse_args()
    if args.pdf and not args.survey:
        parser.error("--pdf requires a survey path")
    if not args.pdf and (args.metric or args.include_location):
        parser.error("--metric and --include-location require --pdf")
    if args.pdf and args.pdf.resolve() == args.survey.resolve():
        parser.error("the PDF destination must differ from the survey")
    if args.pdf and args.pdf.suffix.lower() != ".pdf":
        parser.error("the PDF destination must have a .pdf extension")
    try:
        if args.pdf:
            data = load(args.survey)
            report(args.pdf, data, args.metric or next(iter(METRICS)), args.include_location)
            print(f"Imported {len(data.points)} samples from {data.source}. Saved {args.pdf}.")
        else:
            desktop(args.survey)
    except (*ERRORS, ImportError) as exc:
        print(f"Signal Trail Desktop: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
