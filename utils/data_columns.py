"""Columns consumed by each page, including optional backward-compatible fields.

None means all columns (the public load_data() default). An empty tuple means
only the row count is needed; the loader can obtain that from Parquet metadata.
"""

FILTER_COLUMNS = ("accident_id", "year", "city", "accident_type")

COLUMN_PROFILES = {
    "full": (None, None),
    "home": (("city", "deaths", "injuries"), ()),
    "overview": (
        FILTER_COLUMNS + ("deaths", "injuries", "month", "date_valid"), (),
    ),
    "time": (
        FILTER_COLUMNS + ("weekday", "hour", "date_valid", "time_valid", "datetime_valid"),
        ("accident_id", "vehicle_type"),
    ),
    "map": (
        FILTER_COLUMNS + (
            "hour", "coordinate_valid", "latitude", "longitude", "deaths", "injuries",
            "date", "datetime", "location", "main_cause", "hotspot_key", "hotspot_label",
            "hotspot_kind", "position_type_raw", "hotspot_review_required", "hotspot_mileage_label",
        ), (),
    ),
    "participants": (
        FILTER_COLUMNS + ("main_cause",),
        ("accident_id", "vehicle_type", "age", "is_person", "age_valid",
         "age_review_required", "age_invalid_reason"),
    ),
    "methods": (("year",), ()),
}
