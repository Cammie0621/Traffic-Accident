import pandas as pd
import streamlit as st
from utils.data_cache import VIEW_PREFIX, session_result

SIX_CITIES = [
    "臺北市",
    "新北市",
    "桃園市",
    "臺中市",
    "臺南市",
    "高雄市",
]
ACCIDENT_TYPES = ["A1", "A2"]
ACCIDENT_TYPE_HELP = (
    "**A1**：事故造成人員當場或在 24 小時內死亡。\n\n"
    "**A2**：事故造成人員受傷，或超過 24 小時後死亡。"
)
ACCIDENT_TYPE_SOURCE = "https://data.gov.tw/dataset/177136"


def _validated_snapshot_version(frame, slot):
    """Return the shared Parquet version when frame is an unmodified loader snapshot."""
    cached = st.session_state.get("_loaded_data")
    if cached is None or not isinstance(cached[1], dict):
        return None
    version, snapshots = cached
    if version[1] == "mock":
        return None
    if any(frame is snapshot[slot] for snapshot in snapshots.values()):
        return version
    return None


def filter_data(accidents, participants, years, cities, types, *, include_participants=True):
    """Return read-only views for the selected scope; keep only the last scope.

    Pages that only use accident statistics can skip participant membership work.
    Full selections reuse the source frames instead of copying every column.
    Validated Parquet snapshots share boolean row masks across page column profiles.
    """
    selection = (tuple(sorted(set(years))), tuple(sorted(set(cities))), tuple(sorted(set(types))))
    profile = accidents.attrs.get("_column_profile", "full")
    acc_version = _validated_snapshot_version(accidents, 0)

    def select_accidents():
        mask_key = f"{VIEW_PREFIX}global_accident_mask"
        if acc_version is not None:
            cached_mask = st.session_state.get(mask_key)
            if cached_mask is not None and cached_mask[:2] == (acc_version, selection):
                mask = cached_mask[2]
                return accidents if mask is None else accidents.loc[mask]
        mask = (
            accidents["year"].isin(years)
            & accidents["city"].isin(cities)
            & accidents["accident_type"].isin(types)
        )
        shared_mask = None if mask.all() else mask
        if acc_version is not None:
            st.session_state[mask_key] = (acc_version, selection, shared_mask)
        return accidents if shared_mask is None else accidents.loc[shared_mask]

    filtered_acc = session_result(f"global_accidents_{profile}", (accidents,), selection, select_accidents)
    if not include_participants:
        return filtered_acc, participants.iloc[:0]

    part_version = _validated_snapshot_version(participants, 1)

    def select_participants():
        if acc_version is not None and part_version == acc_version:
            if filtered_acc is accidents:
                return participants
            mask_key = f"{VIEW_PREFIX}global_participant_mask"
            cached_mask = st.session_state.get(mask_key)
            if cached_mask is not None and cached_mask[:2] == (acc_version, selection):
                mask = cached_mask[2]
                return participants if mask is None else participants.loc[mask]
            mask = participants["accident_id"].isin(filtered_acc["accident_id"].unique())
            shared_mask = None if mask.all() else mask
            st.session_state[mask_key] = (acc_version, selection, shared_mask)
            return participants if shared_mask is None else participants.loc[shared_mask]
        mask = participants["accident_id"].isin(filtered_acc["accident_id"].unique())
        return participants if mask.all() else participants.loc[mask]

    filtered_part = session_result(
        f"global_participants_{profile}", (filtered_acc, participants), selection, select_participants,
    )
    return filtered_acc, filtered_part


def filter_vehicle_data(accidents, participants, vehicles, *, key_prefix):
    """Read-only vehicle union for a page; an accident is counted only once."""
    def select():
        part_mask = participants["vehicle_type"].isin(vehicles)
        selected_part = participants if part_mask.all() else participants.loc[part_mask]
        ids = selected_part["accident_id"].unique()
        acc_mask = accidents["accident_id"].isin(ids) & ~accidents["accident_id"].duplicated()
        selected_acc = accidents if acc_mask.all() else accidents.loc[acc_mask]
        return selected_acc, selected_part

    return session_result(
        f"{key_prefix}_vehicle_scope", (accidents, participants), tuple(sorted(set(vehicles))), select,
    )


def _init_state(all_years: list[int]) -> None:
    """初始化跨頁共用的篩選條件。"""
    if "global_years" not in st.session_state:
        st.session_state["global_years"] = all_years
    if "global_cities" not in st.session_state:
        st.session_state["global_cities"] = SIX_CITIES.copy()
    if "global_types" not in st.session_state:
        st.session_state["global_types"] = ACCIDENT_TYPES.copy()
    available = tuple(all_years)
    if st.session_state.get("_available_years") != available:
        for key in ("global_years", "sb_years"):
            if key in st.session_state:
                previous = st.session_state[key]
                selected = [year for year in previous if year in all_years]
                st.session_state[key] = selected if selected or not previous else all_years.copy()
        st.session_state["_available_years"] = available



def _reset_filters(all_years: list[int]) -> None:
    """將所有共用篩選重設為全選。"""
    st.session_state["global_years"] = all_years
    st.session_state["global_cities"] = SIX_CITIES.copy()
    st.session_state["global_types"] = ACCIDENT_TYPES.copy()
    st.session_state["sb_years"] = all_years
    st.session_state["sb_cities"] = SIX_CITIES.copy()
    st.session_state["sb_types"] = ACCIDENT_TYPES.copy()


def render_sidebar_filters(
    accidents: pd.DataFrame,
    participants: pd.DataFrame,
    *,
    include_participants: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """顯示共用側邊欄，回傳唯讀的篩選資料與條件摘要。"""
    all_years = sorted(accidents["year"].dropna().unique().tolist())
    _init_state(all_years)

    # 不同頁面的 widget 身分不同，需在建立元件前由共用狀態還原。
    # 同頁操作會先透過 on_change 更新 global_*，因此不會覆蓋新選擇。
    st.session_state["sb_years"] = st.session_state["global_years"].copy()
    st.session_state["sb_cities"] = st.session_state["global_cities"].copy()
    st.session_state["sb_types"] = st.session_state["global_types"].copy()

    with st.sidebar:
        st.header("共用篩選條件")

        years = st.multiselect(
            "年度",
            options=all_years,
            key="sb_years",
            on_change=lambda: st.session_state.update(
                {"global_years": st.session_state["sb_years"]}
            ),
        )
        cities = st.multiselect(
            "縣市（六都）",
            options=SIX_CITIES,
            key="sb_cities",
            on_change=lambda: st.session_state.update(
                {"global_cities": st.session_state["sb_cities"]}
            ),
        )
        types = st.multiselect(
            "事故類別",
            options=ACCIDENT_TYPES,
            key="sb_types",
            on_change=lambda: st.session_state.update(
                {"global_types": st.session_state["sb_types"]}
            ),
        )
        st.caption(ACCIDENT_TYPE_HELP)

        st.button(
            "重設共用篩選",
            on_click=_reset_filters,
            args=(all_years,),
            use_container_width=True,
            help="將年度、縣市與事故類別恢復全選；保留車種及各圖表的局部設定。",
        )

    filtered_acc, filtered_part = filter_data(
        accidents, participants, years, cities, types,
        include_participants=include_participants,
    )

    filter_info = {
        "years": years,
        "cities": cities,
        "types": types,
    }
    return filtered_acc, filtered_part, filter_info
