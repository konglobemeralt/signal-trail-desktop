"""Verify the bundled upstream fixtures, PDF output and optionally the GTK view."""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from survey import load

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples"


def check_exports():
    outdoors = load(EXAMPLES / "route0.csv")
    assert outdoors.points == load(EXAMPLES / "route0.geojson").points
    assert load(EXAMPLES / "route1.geojson").points == outdoors.points[1:-1]
    assert load(EXAMPLES / "route1.csv").points == outdoors.points[1:-1]
    indoors = load(EXAMPLES / "floor.csv")
    assert indoors.indoor and indoors.points[1].position == (.25, .75)
    for data in (outdoors, indoors):
        assert len(data.points) == 4 and data.points[-1].position is None
        assert data.points[-1].values["wifi_rssi_dbm"] == -80
        assert data.stats("https_ms") == (1, 0, 0, 0)
        assert data.stats("lte_rssnr_db") == (1, 0, 0, 0)
        assert data.points[2].latency_state == "Failed" and "https_ms" not in data.points[2].values

    with TemporaryDirectory() as scratch:
        scratch = Path(scratch)
        bad = scratch / "bad.csv"
        bad.write_text("longitude,latitude,time_ms,https_ms\n10,20,1700000000000,nan\n")
        try:
            load(bad)
        except ValueError as exc:
            assert "Sample 1" in str(exc)
        else:
            raise AssertionError("Invalid metric accepted")
        for fixture, heading, show_location in (
            ("route0.csv", "", False),
            ("route0.geojson", "Outdoor route schematic", True),
            ("floor.csv", "Indoor placement grid", True),
        ):
            target = scratch / "test.pdf"
            command = [sys.executable, str(ROOT / "app.py"), str(EXAMPLES / fixture),
                       "--pdf", str(target), "--metric", "https_ms"]
            if show_location:
                command.append("--include-location")
            subprocess.run(command, check=True)
            pdf = subprocess.check_output(["pdftotext", "-layout", str(target), "-"], text=True)
            info = subprocess.check_output(["pdfinfo", str(target)], text=True)
            assert "(A4)" in info and "4 survey samples" in pdf and "HTTPS latency (ms)" in pdf
            assert ("Location detail omitted" in pdf) == (not show_location)
            assert ("Relative geometry" in pdf) == show_location
            assert not heading or heading in pdf
            assert all(value not in pdf for value in ("57.78", "12.92", "0.25", "0.75"))
    print("PASS: three formats, trim, missing/unlocated samples, zero, malformed input, and A4 PDF privacy.")


def check_gui():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    from app import desktop
    from graphics import chart, map_view

    def drain():
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

    def verify():
        drain()
        window = next(w for w in Gtk.Window.list_toplevels() if w.get_title() == "Signal Trail Desktop")
        assert len(window.store) == 4 and window.export_button.get_sensitive()
        window.metric.set_active_id("https_ms")
        assert window.store[1][2] == "0" and window.store[3][2] == "—"
        window.focus_row(3)
        assert window.selected == 3 and "Unlocated" in window.detail.get_text()
        import cairo
        for area, renderer in zip(window.areas, (map_view, chart)):
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, area.get_allocated_width(), area.get_allocated_height())
            window.draw_view(area, cairo.Context(surface), renderer)
            window.focus_row(3)
            x, y, _ = next(hit for hit in window.hits[area] if hit[2] == 1)
            window.select_on_plot(area, SimpleNamespace(x=x, y=y))
            assert window.selected == 1
        window.import_file(EXAMPLES / "floor.csv")
        assert window.data.indoor and window.selected is None
        window.hide()
        print("PASS: GTK window launch, metric change, row and plot selection, indoor reimport.")

    Gtk.main = verify
    desktop(EXAMPLES / "route0.geojson")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gui", action="store_true", help="also test GTK on the current display")
    options = parser.parse_args()
    check_exports()
    if options.gui:
        check_gui()
