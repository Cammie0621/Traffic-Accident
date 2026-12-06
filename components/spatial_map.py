from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pydeck as pdk
import shapefile
import streamlit as st
from shapely import intersects_xy, make_valid, prepare, union_all
from shapely.geometry import shape

from utils.chart_style import ACCIDENT_TYPE_COLORS, PRIMARY_COLOR
from utils.location_normalization import VERSION as HOTSPOT_VERSION, summarize_hotspots
from utils.data_cache import session_result


POINT_MAP_LIMIT = 300_000
GRID_BINS_PER_DEGREE = 50

HOTSPOT_COLUMNS = [
    "accident_id", "city", "hotspot_key", "hotspot_label", "hotspot_kind",
    "deaths", "injuries",
]
HOTSPOT_SORT_LABELS = {
    "accidents": "事故件數",
    "deaths": "死亡人數",
    "injuries": "受傷人數",
}
HOTSPOT_TOP_N = (10, 20, 50, 100)
TAIWAN_BOUNDARY_PATH = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "boundaries"
    / "taiwan_land.zip"
)


@st.cache_resource(max_entries=2)
def _load_taiwan_land(signature=None):
    with ZipFile(TAIWAN_BOUNDARY_PATH) as archive:
        geometry_data = archive.read("COUNTY_MOI_1140318.shp")

    with shapefile.Reader(shp=BytesIO(geometry_data)) as reader:
        county_shapes = [
            make_valid(
                shape(feature.__geo_interface__),
                method="structure",
                keep_collapsed=False,
            )
            for feature in reader.iterShapes()
        ]

    land = union_all(county_shapes)
    prepare(land)
    return land


def render(
    accidents: pd.DataFrame,
    participants: pd.DataFrame,
    *,
    key_prefix: str = "spatial",
) -> None:
    """在共用時段內呈現事故地圖與地點排行。"""
    if "hour" not in accidents:
        st.info("目前資料缺少事故發生小時欄位。")
        return

    start_hour, end_hour = st.slider(
        "事故發生時段（小時）",
        min_value=0,
        max_value=23,
        value=(0, 23),
        step=1,
        format="%02d 時",
        key=f"{key_prefix}_hours",
    )

    if (start_hour, end_hour) == (0, 23):
        st.caption("目前時段｜全日，包含發生時間不明的事故。")
    else:
        in_range = (
            accidents["hour"]
            .between(start_hour, end_hour)
            .fillna(False)
        )
        accidents = session_result(
            f"{key_prefix}_hours", (accidents,), (start_hour, end_hour),
            lambda: accidents.loc[in_range],
        )
        st.caption(
            f"目前時段｜{start_hour:02d}:00–{end_hour:02d}:59，"
            "只計入發生時間落在此區間的事故。"
        )

    _render_map(accidents, key_prefix=key_prefix)
    _render_hotspot_table(accidents, key_prefix=key_prefix)


def _render_map(accidents: pd.DataFrame, *, key_prefix: str) -> None:
    coordinates = ["latitude", "longitude"]
    point_columns = [
        "accident_id", *coordinates, "accident_type", "deaths", "injuries",
        "date", "datetime", "location", "main_cause",
    ]
    required_columns = {"coordinate_valid", *point_columns}

    if not required_columns.issubset(accidents.columns):
        st.info("目前資料缺少繪製事故地圖所需的欄位。")
        return
    has_mileage = {"hotspot_label", "hotspot_mileage_label"}.issubset(accidents.columns)
    if has_mileage:
        point_columns.extend(("hotspot_label", "hotspot_mileage_label"))

    boundary_stat = TAIWAN_BOUNDARY_PATH.stat() if TAIWAN_BOUNDARY_PATH.is_file() else None
    boundary_version = None if boundary_stat is None else (boundary_stat.st_mtime_ns, boundary_stat.st_size)

    def select_points():
        valid_coordinates = accidents["coordinate_valid"].fillna(False)
        points = accidents.loc[valid_coordinates, point_columns]
        points = points.dropna(subset=coordinates).drop_duplicates(subset="accident_id")
        if points.empty:
            return points, 0
        if boundary_version is None:
            return None, 0
        within_land = intersects_xy(
            _load_taiwan_land(boundary_version), points["longitude"].to_numpy(), points["latitude"].to_numpy(),
        )
        return points.loc[within_land], int((~within_land).sum())

    points, outside_count = session_result(
        f"{key_prefix}_points", (accidents,), boundary_version, select_points,
    )
    if points is None:
        st.error("找不到臺灣陸地界線圖資，請放入 taiwan_land.zip。")
        return

    st.caption(
        f"繪圖範圍｜臺灣陸地界線，含圖資內的外島。"
        f"通過原座標檢查但落在界外：{outside_count:,} 件。"
    )

    total_count = accidents["accident_id"].nunique()
    located_count = len(points)
    unlocated_count = total_count - located_count

    total_column, located_column, unlocated_column = st.columns(3)
    total_column.metric("符合條件總件數", f"{total_count:,}")
    located_column.metric("可定位件數", f"{located_count:,}")
    unlocated_column.metric("無法定位件數", f"{unlocated_count:,}")

    if points.empty:
        st.info("目前篩選條件下沒有可定位的事故。")
        return

    view = pdk.ViewState(
        latitude=(points["latitude"].min() + points["latitude"].max()) / 2,
        longitude=(points["longitude"].min() + points["longitude"].max()) / 2,
        zoom=6,
    )
    map_key = f"{key_prefix}_map"

    if located_count > POINT_MAP_LIMIT:
        _render_grid_map(points, view, map_key=map_key)
        return

    # Tooltip columns belong to this rendering, not the cached point snapshot.
    points = points.copy()
    colors = {
        accident_type: list(bytes.fromhex(color.removeprefix("#")))
        for accident_type, color in ACCIDENT_TYPE_COLORS.items()
    }
    points["point_color"] = (
        points["accident_type"]
        .astype("string")
        .map(colors)
    )
    casualties = points["deaths"].astype("int64") + points["injuries"]
    points["radius_px"] = 3 + casualties.clip(upper=10)

    date_only = points["date"].dt.strftime("%Y-%m-%d").astype("string")
    points["tooltip_datetime"] = (
        points["datetime"].dt.strftime("%Y-%m-%d %H:%M:%S")
        .fillna(date_only + "（時間不明）")
        .fillna("日期時間不明")
    )
    points["tooltip_location"] = (
        points["location"].astype("string").str.replace(r"前\s*0(?:\.0+)?\s*公尺", "", regex=True).str.strip()
        .replace("", "地點不明").fillna("地點不明")
    )
    if has_mileage:
        mileage = points["hotspot_mileage_label"].astype("string").fillna("")
        label = points["hotspot_label"].astype("string").fillna("")
        mileage_display = (label + " " + mileage).mask(label.str.contains(r"\d+\s*公里", regex=True), label)
        points["tooltip_location"] = points["tooltip_location"].mask(
            mileage.ne("") & label.ne(""), mileage_display,
        )
    points["tooltip_cause"] = (
        points["main_cause"].astype("string").str.strip()
        .replace("", "未知／未填").fillna("未知／未填")
    )
    tooltip_columns = [
        "tooltip_datetime", "accident_type", "tooltip_location",
        "tooltip_cause", "deaths", "injuries",
    ]

    layer = pdk.Layer(
        "ScatterplotLayer",
        data=points[
            [*coordinates, "point_color", "radius_px", *tooltip_columns]
        ],
        get_position="[longitude, latitude]",
        get_fill_color="point_color",
        get_radius="radius_px",
        radius_units="'pixels'",
        pickable=True,
    )
    chart = pdk.Deck(
        layers=[layer],
        initial_view_state=view,
        map_style=None,
        tooltip={
            "text": (
                "日期時間｜{tooltip_datetime}\n"
                "事故類別｜{accident_type}\n"
                "地點｜{tooltip_location}\n"
                "警方研判主要肇因｜{tooltip_cause}\n"
                "傷亡｜死亡 {deaths} 人、受傷 {injuries} 人"
            ),
        },
    )
    st.pydeck_chart(chart, key=map_key)
    st.caption(
        "顏色｜A1 紅色（當場或 24 小時內死亡）、A2 橘色（受傷或超過 24 小時後死亡）。"
        "點位半徑｜3 像素加上死亡與受傷人數，傷亡達 10 人以上時以 13 像素顯示。"
    )


def _render_grid_map(
    points: pd.DataFrame,
    view: pdk.ViewState,
    *,
    map_key: str,
) -> None:
    grid = session_result(
        f"{map_key}_grid", (points,), GRID_BINS_PER_DEGREE, lambda: _summarize_grid(points),
    )

    layer = pdk.Layer(
        "ScatterplotLayer",
        data=grid,
        get_position="[longitude, latitude]",
        get_fill_color=list(bytes.fromhex(PRIMARY_COLOR.removeprefix("#"))),
        get_radius="radius_px",
        radius_units="'pixels'",
        pickable=True,
    )
    chart = pdk.Deck(
        layers=[layer],
        initial_view_state=view,
        map_style=None,
        tooltip={"text": "此網格事故件數｜{accident_count} 件"},
    )
    st.pydeck_chart(chart, key=map_key)

    cell_width = 1 / GRID_BINS_PER_DEGREE
    st.caption(
        f"網格圖例｜每格 {cell_width:g}° × {cell_width:g}°，"
        f"共 {len(grid):,} 格，涵蓋 {len(points):,} 件可定位事故。"
        "圓點半徑 4、7、10 像素分別對應 1、10、100 件。"
        "滑鼠移到圓點可查看該格的確切件數。"
    )


def _summarize_grid(points):
    coordinates = ["latitude", "longitude"]
    locations = points[coordinates].to_numpy()
    indices = np.floor(locations * GRID_BINS_PER_DEGREE).astype("int32")
    centers = (indices + 0.5) / GRID_BINS_PER_DEGREE

    offsets = locations - centers
    offsets[:, 1] *= np.cos(np.deg2rad(centers[:, 0]))

    grid_keys = ["grid_latitude", "grid_longitude"]
    candidates = pd.DataFrame(locations, columns=coordinates)
    candidates[grid_keys] = indices
    candidates["distance_squared"] = np.square(offsets).sum(axis=1)

    groups = candidates.groupby(grid_keys, sort=False)
    representatives = candidates.loc[
        groups["distance_squared"].idxmin(), [*grid_keys, *coordinates]
    ].set_index(grid_keys)
    grid = representatives.join(
        groups.size().rename("accident_count")
    ).reset_index(drop=True)
    grid["radius_px"] = 4 + 3 * np.log10(grid["accident_count"])
    return grid


def _hash_hotspot_rows(accidents: pd.DataFrame) -> str:
    rows = pd.util.hash_pandas_object(accidents, index=False)
    return sha256(rows.to_numpy().tobytes()).hexdigest()


@st.cache_data(
    max_entries=4,
    show_spinner="整理地點排行…",
    hash_funcs={pd.DataFrame: _hash_hotspot_rows},
)
def _hotspot_rankings(accidents: pd.DataFrame):
    summary, coverage = summarize_hotspots(accidents)
    rankings = {
        column: summary.nlargest(max(HOTSPOT_TOP_N), column, keep="first")
        for column in HOTSPOT_SORT_LABELS
    }
    return rankings, coverage


def _render_hotspot_table(accidents: pd.DataFrame, *, key_prefix: str) -> None:
    st.subheader("事故地點排行")
    metadata = accidents.attrs.get("metadata", {})
    version = metadata.get("location_normalization", {}).get("version")
    if not set(HOTSPOT_COLUMNS).issubset(accidents.columns) or (metadata and version != HOTSPOT_VERSION):
        st.info("請依 README 更新資料的地點分組，再查看排行。")
        return

    columns = HOTSPOT_COLUMNS + [
        col for col in ("position_type_raw", "hotspot_review_required") if col in accidents
    ]

    rankings, coverage = session_result(
        f"{key_prefix}_hotspots", (accidents,), tuple(columns),
        lambda: _hotspot_rankings(accidents[columns]),
    )
    total = coverage["total_cases"]
    with_location = coverage["located_text_cases"]
    missing = coverage["missing_location_cases"]
    review = coverage["review_cases"]
    review_text = f"｜待核對 {review:,} 件" if review else ""
    if not with_location:
        st.info(f"目前 {total:,} 件符合條件的事故中，沒有可供排行的地點。{review_text}")
        return

    sort_column, limit_column = st.columns(2)
    sort_by = sort_column.selectbox(
        "排序依據",
        options=list(HOTSPOT_SORT_LABELS),
        format_func=HOTSPOT_SORT_LABELS.__getitem__,
        key=f"{key_prefix}_hotspot_sort",
    )
    top_n = limit_column.selectbox(
        "Top N",
        options=HOTSPOT_TOP_N,
        index=1,
        key=f"{key_prefix}_hotspot_top_n"
    )
    shown = rankings[sort_by].head(top_n)
    shown_cases = int(shown["accidents"].sum())

    display_columns = {
        "city": "縣市",
        "hotspot_label": "地點",
        **HOTSPOT_SORT_LABELS,
    }

    display = shown[list(display_columns)].rename(columns=display_columns)
    st.dataframe(display, hide_index=True, width="stretch")
    st.caption(
        f"符合時段與篩選條件 {total:,} 件｜榜內 {shown_cases:,} 件｜"
        f"榜外 {with_location - shown_cases:,} 件｜缺少地點 {missing:,} 件{review_text}"
    )
    if version == HOTSPOT_VERSION:
        st.caption("道路圖資 © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)")
