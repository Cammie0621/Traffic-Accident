import numpy as np
import pandas as pd
import pydeck as pdk
import streamlit as st

from utils.chart_style import ACCIDENT_TYPE_COLORS, PRIMARY_COLOR

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import shapefile
from shapely import intersects_xy, make_valid, prepare, union_all
from shapely.geometry import shape


POINT_MAP_LIMIT = 300_000
GRID_BINS_PER_DEGREE = 50

TAIWAN_BOUNDARY_PATH = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "boundaries"
    / "taiwan_land.zip"
)


@st.cache_resource
def _load_taiwan_land():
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
    """以事故表繪製事故點位或網格，並顯示定位件數。"""
    coordinates = ["latitude", "longitude"]
    point_columns = [
        "accident_id", *coordinates, "accident_type", "deaths", "injuries",
        "date", "datetime", "location", "main_cause",
    ]
    required_columns = {"coordinate_valid", "hour", *point_columns}

    if not required_columns.issubset(accidents.columns):
        st.info("目前資料缺少繪製事故地圖所需的欄位。")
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
        accidents = accidents.loc[in_range]
        st.caption(
            f"目前時段｜{start_hour:02d}:00–{end_hour:02d}:59，"
            "只計入發生時間落在此區間的事故。"
        )

    valid_coordinates = accidents["coordinate_valid"].fillna(False)
    points = accidents.loc[valid_coordinates, point_columns]
    points = points.dropna(subset=coordinates)
    points = points.drop_duplicates(subset="accident_id")

    outside_count = 0
    if not points.empty:
        if not TAIWAN_BOUNDARY_PATH.is_file():
            st.error("找不到臺灣陸地界線圖資，請放入 taiwan_land.zip。")
            return

        within_land = intersects_xy(
            _load_taiwan_land(),
            points["longitude"].to_numpy(),
            points["latitude"].to_numpy(),
        )
        outside_count = int((~within_land).sum())
        points = points.loc[within_land]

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
        points["location"].astype("string").str.strip()
        .replace("", "地點不明").fillna("地點不明")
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
        "顏色｜A1 紅色（死亡事故）、A2 橘色（受傷事故）。"
        "點位半徑｜3 像素加上死亡與受傷人數，傷亡達 10 人以上時以 13 像素顯示。"
    )


def _render_grid_map(
    points: pd.DataFrame,
    view: pdk.ViewState,
    *,
    map_key: str,
) -> None:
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
