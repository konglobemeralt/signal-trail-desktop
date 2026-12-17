"""Read Signal Trail 2.4 CSV and GeoJSON without losing unlocated samples."""
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from statistics import median

METRICS = {
    "wifi_rssi_dbm": ("Wi-Fi RSSI", "dBm"),
    "lte_rsrp_dbm": ("LTE RSRP", "dBm"),
    "nr_ss_rsrp_dbm": ("NR SS-RSRP", "dBm"),
    "https_ms": ("HTTPS latency", "ms"),
    "wifi_frequency_mhz": ("Wi-Fi frequency", "MHz"),
    "wifi_channel": ("Wi-Fi channel", ""),
    "wifi_standard": ("Wi-Fi standard code", ""),
    "wifi_link_mbps": ("Wi-Fi link rate", "Mbps"),
    "wifi_tx_mbps": ("Wi-Fi TX rate", "Mbps"),
    "wifi_rx_mbps": ("Wi-Fi RX rate", "Mbps"),
    "wifi_max_tx_mbps": ("Wi-Fi max TX", "Mbps"),
    "wifi_max_rx_mbps": ("Wi-Fi max RX", "Mbps"),
    "lte_rssi_dbm": ("LTE RSSI", "dBm"),
    "lte_rsrq_db": ("LTE RSRQ", "dB"),
    "lte_rssnr_db": ("LTE RSSNR", "dB"),
    "lte_cqi": ("LTE CQI", ""),
    "lte_cqi_table": ("LTE CQI table", ""),
    "lte_timing_advance": ("LTE timing advance", ""),
    "nr_ss_rsrq_db": ("NR SS-RSRQ", "dB"),
    "nr_ss_sinr_db": ("NR SS-SINR", "dB"),
    "nr_csi_rsrp_dbm": ("NR CSI-RSRP", "dBm"),
    "nr_csi_rsrq_db": ("NR CSI-RSRQ", "dB"),
    "nr_csi_sinr_db": ("NR CSI-SINR", "dB"),
    "nr_csi_cqi_table": ("NR CSI CQI table", ""),
    "nr_timing_advance_us": ("NR timing advance", "µs"),
}
PRIMARY = tuple(METRICS)[:4]


@dataclass
class Point:
    time: datetime
    position: tuple | None
    values: dict
    latency_state: str


@dataclass
class Survey:
    source: str
    indoor: bool
    points: list[Point]

    @property
    def date_range(self):
        dates = [point.time for point in self.points]
        fmt = "%Y-%m-%d %H:%M:%S"
        return f"{min(dates):{fmt}} – {max(dates):{fmt}} UTC"

    def stats(self, key):
        values = [point.values[key] for point in self.points if key in point.values]
        return (len(values), min(values), median(values), max(values)) if values else (0, None, None, None)


def number(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("Boolean where a number was expected")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Non-finite number")
    return result


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        headers = reader.fieldnames or []
        indoor = {"x_fraction", "y_fraction"}.issubset(headers)
        x, y = ("x_fraction", "y_fraction") if indoor else ("longitude", "latitude")
        if (len(headers) != len(set(headers)) or not {x, y, "time_ms"}.issubset(headers)
                or not METRICS.keys() & set(headers)):
            raise ValueError("Expected Signal Trail outdoor or indoor CSV headers.")
        records = []
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"CSV record ending on line {reader.line_num} has the wrong number of fields.")
            records.append((row, (row[x], row[y])))
    return indoor, records


def read_geojson(path):
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(doc, dict) or doc.get("type") != "FeatureCollection" or not isinstance(doc.get("features"), list):
        raise ValueError("Expected a GeoJSON FeatureCollection.")
    records = []
    for feature in doc["features"]:
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise ValueError("Expected a GeoJSON Feature.")
        row = feature.get("properties")
        if not isinstance(row, dict) or "time_ms" not in row or not METRICS.keys() & row.keys():
            raise ValueError("Expected Signal Trail properties on each GeoJSON feature.")
        geometry = feature.get("geometry")
        if geometry is None:
            records.append((row, (None, None)))
            continue
        coords = geometry.get("coordinates") if isinstance(geometry, dict) else None
        if not isinstance(coords, list) or len(coords) < 2 or geometry.get("type") != "Point":
            raise ValueError("Expected Point or null GeoJSON geometry.")
        records.append((row, coords[:2]))
    return False, records


def load(path):
    path = Path(path)
    extension = path.suffix.lower()
    if extension == ".csv":
        indoor, records = read_csv(path)
        source = "Indoor CSV" if indoor else "Outdoor CSV"
    elif extension in {".geojson", ".json"}:
        indoor, records = read_geojson(path)
        source = "Outdoor GeoJSON"
    else:
        raise ValueError("Choose a CSV or GeoJSON export.")
    points = []
    for index, (row, coords) in enumerate(records, 1):
        try:
            milliseconds = number(row["time_ms"])
            if milliseconds is None:
                raise ValueError("Missing time_ms")
            timestamp = datetime.fromtimestamp(milliseconds / 1000, timezone.utc)
            x, y = map(number, coords)
            position = None
            if x is not None and y is not None:
                if indoor and 0 <= x <= 1 and 0 <= y <= 1:
                    position = (x, y)
                if not indoor and -180 <= x <= 180 and -90 <= y <= 90:
                    position = (x, y)
            values = {}
            for key in METRICS.keys() & row.keys():
                value = number(row[key])
                if value is not None:
                    values[key] = value
        except (ValueError, TypeError, OverflowError, OSError) as exc:
            raise ValueError(f"Sample {index}: {exc}") from exc
        points.append(Point(timestamp, position, values, str(row.get("https_state") or "")))
    if not points:
        raise ValueError("The export contains no survey samples.")
    return Survey(source, indoor, points)


def format_value(value):
    return "—" if value is None else f"{value:,.6g}"


def metric_title(key):
    label, unit = METRICS[key]
    return f"{label} ({unit})" if unit else label
