"""D 的熱力圖、小時折線圖與局部篩選；只使用頁面傳入的清理資料。"""
import altair as alt
import pandas as pd
import streamlit as st

from utils.widget_state import restore_widget_state, save_widget_state
from utils.chart_style import PRIMARY_COLOR
from utils.data_cache import session_result
from utils.filters import filter_vehicle_data

WEEKDAYS = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]
TIME_COLUMNS = {"weekday", "hour", "date_valid", "time_valid"}
DAY_GROUPS = {"全部": list(range(7)), "平日": list(range(5)), "週末": [5, 6]}


def select_vehicle_accidents(accidents, participants, vehicles):
    """任一當事者符合車種即計入，同案多車種或多位當事者只算一次。"""
    involved_ids = participants.loc[
        participants["vehicle_type"].isin(vehicles), "accident_id"
    ].unique()
    mask = accidents["accident_id"].isin(involved_ids) & ~accidents["accident_id"].duplicated()
    return accidents.loc[mask]


def summarize_heatmap(accidents):
    """回傳固定 168 格及不重複事故數；無效日期時間不進入任何格子。"""
    columns = ["accident_id", "weekday", "hour", "date_valid", "time_valid"]
    if "datetime_valid" in accidents:
        columns.append("datetime_valid")
    cases = accidents[columns].drop_duplicates("accident_id")
    weekday = pd.to_numeric(cases["weekday"], errors="coerce")
    hour = pd.to_numeric(cases["hour"], errors="coerce")
    valid = (
        cases["date_valid"].eq(True)
        & cases["time_valid"].eq(True)
        & weekday.between(0, 6) & weekday.mod(1).eq(0)
        & hour.between(0, 23) & hour.mod(1).eq(0)
    )
    if "datetime_valid" in cases:
        valid &= cases["datetime_valid"].eq(True)
    valid = valid.fillna(False)
    selected = pd.DataFrame({
        "weekday": weekday.loc[valid].astype(int),
        "hour": hour.loc[valid].astype(int),
    })
    grid = pd.MultiIndex.from_product(
        [range(7), range(24)], names=["weekday", "hour"]
    )
    summary = selected.groupby(["weekday", "hour"]).size().reindex(
        grid, fill_value=0
    ).reset_index(name="cases")
    summary["weekday_label"] = summary["weekday"].map(dict(enumerate(WEEKDAYS)))
    summary["hour_label"] = summary["hour"].map(
        lambda hour: f"{hour:02d}:00–{hour + 1:02d}:00"
    )
    counts = {
        "total_cases": len(cases),
        "valid_time_cases": int(valid.sum()),
        "excluded_time_cases": int((~valid).sum()),
    }
    return summary, counts


def summarize_time_patterns(accidents, day_group="全部"):
    """兩圖共用有效事故口徑；保留其他日期類型及無效時間的排除件數。"""
    if day_group not in DAY_GROUPS:
        raise ValueError("日期類型必須是全部、平日或週末")
    heatmap, counts = summarize_heatmap(accidents)
    heatmap = heatmap.loc[heatmap["weekday"].isin(DAY_GROUPS[day_group])].copy()
    hourly = heatmap.groupby("hour", as_index=False, sort=True)["cases"].sum()
    hourly["hour_label"] = hourly["hour"].map(
        lambda hour: f"{hour:02d}:00–{hour + 1:02d}:00"
    )
    counts["all_valid_time_cases"] = counts["valid_time_cases"]
    counts["valid_time_cases"] = int(hourly["cases"].sum())
    counts["other_day_cases"] = counts["all_valid_time_cases"] - counts["valid_time_cases"]
    return heatmap, hourly, counts


def coverage_gaps(metadata, years, accident_types):
    """依所選事故類別檢查來源月份；None 表示缺少涵蓋資訊。"""
    coverage = metadata.get("coverage")
    if not coverage:
        return None
    periods = {(item["year"], item["month"]): item for item in coverage}
    fields = {"A1": "a1_annual_file_present", "A2": "a2_month_file_present"}
    return [
        f"{year}-{month:02d}"
        for year in years for month in range(1, 13)
        if not all(
            periods.get((year, month), {}).get(fields[kind], False)
            for kind in accident_types
        )
    ]


def build_heatmap_chart(summary):
    return alt.Chart(summary).mark_rect(stroke="white", strokeWidth=1).encode(
        x=alt.X(
            "hour:O", title="小時（0–23 時）", sort=list(range(24)),
            axis=alt.Axis(labelAngle=0),
        ),
        y=alt.Y("weekday_label:N", title="星期", sort=WEEKDAYS),
        color=alt.Color(
            "cases:Q", title="事故件數（件）",
            scale=alt.Scale(scheme="blues", domainMin=0),
            legend=alt.Legend(format=",d"),
        ),
        tooltip=[
            alt.Tooltip("weekday_label:N", title="星期"),
            alt.Tooltip("hour_label:N", title="時段"),
            alt.Tooltip("cases:Q", title="事故件數（件）", format=",d"),
        ],
    ).properties(height=300).configure_view(strokeWidth=0)


def build_hourly_chart(hourly):
    return alt.Chart(hourly).mark_line(color=PRIMARY_COLOR, point=True).encode(
        x=alt.X(
            "hour:Q", title="小時（0–23 時）", scale=alt.Scale(domain=[0, 23], nice=False),
            axis=alt.Axis(values=list(range(24)), labelAngle=0, format="d"),
        ),
        y=alt.Y(
            "cases:Q", title="事故件數（件）", scale=alt.Scale(zero=True),
            axis=alt.Axis(format=",d"),
        ),
        tooltip=[
            alt.Tooltip("hour_label:N", title="時段"),
            alt.Tooltip("cases:Q", title="事故件數（件）", format=",d"),
        ],
    ).properties(height=280).configure_view(strokeWidth=0)


def _save_vehicle_selection(key):
    save_widget_state(key)
    st.session_state[f"saved_{key}_all"] = set(st.session_state[key]) == set(
        st.session_state[f"saved_{key}_options"]
    )


def render_vehicle_filter(options, *, key_prefix="time"):
    """保存車種選擇；更換資料時，全選跟隨新選項，局部或空選則保留。"""
    key = f"{key_prefix}_vehicles"
    options_key = f"saved_{key}_options"
    all_key = f"saved_{key}_all"
    restore_widget_state(key, options.copy())
    previous_options = st.session_state.get(options_key, options)
    selected = st.session_state[key]
    if all_key not in st.session_state:
        st.session_state[all_key] = set(selected) == set(previous_options)
    # 只在使用者操作時更新全選意圖；資料縮減不將局部選擇誤認為全選。
    if st.session_state[all_key]:
        selected = options.copy()
    else:
        selected = [vehicle for vehicle in selected if vehicle in options]
    st.session_state[key] = selected
    st.session_state[options_key] = options.copy()
    save_widget_state(key)
    return st.multiselect(
        "涉及車種（多選採聯集）", options=options, key=key,
        on_change=_save_vehicle_selection, args=(key,),
        help="任一當事者符合所選車種即納入；同案涉及多種車仍只計一次。空選表示不選任何事故。",
    )


def render(accidents, participants, *, key_prefix="time", vehicle_options=None,
           filter_info=None):
    """共用事故條件 → 車種聯集 → 日期類型與有效時間 → 兩張時間圖。"""
    st.subheader("星期 × 小時事故熱力圖")
    options = vehicle_options if vehicle_options is not None else sorted(
        participants["vehicle_type"].dropna().unique().tolist()
    )
    vehicles = render_vehicle_filter(options, key_prefix=key_prefix)
    st.caption(f"已選車種：{len(vehicles)} 類｜任一當事者涉及所選車種即計入，同一事故只計一次。")
    day_key = f"{key_prefix}_day_group"
    restore_widget_state(day_key, "全部")
    day_group = st.radio(
        "日期類型", list(DAY_GROUPS), horizontal=True, key=day_key,
        on_change=save_widget_state, args=(day_key,),
        help="平日為週一至週五，週末為週六、週日；兩張圖同步更新，未另判定國定假日或補班日。",
    )
    vehicle_acc, _ = filter_vehicle_data(
        accidents, participants, vehicles, key_prefix=key_prefix,
    )
    if not TIME_COLUMNS.issubset(vehicle_acc.columns):
        st.info("目前資料缺少星期、小時或日期時間有效標記，無法繪製時間圖。請載入正式清理資料或開發樣本。")
        return

    summary, hourly, counts = session_result(
        f"{key_prefix}_summary", (vehicle_acc,), day_group,
        lambda: summarize_time_patterns(vehicle_acc, day_group),
    )
    first, second, third = st.columns(3)
    first.metric("車種涉及事故", f"{counts['total_cases']:,} 件")
    second.metric("日期時間有效事故", f"{counts['valid_time_cases']:,} 件")
    third.metric("日期時間無效或缺漏", f"{counts['excluded_time_cases']:,} 件")
    st.caption(
        f"日期類型：{day_group}｜統計單位：不重複事故總件數｜日期與時間皆有效才納入兩張圖，00 時為有效午夜。"
        f"其他日期類型的有效事故：{counts['other_day_cases']:,} 件。"
    )
    st.caption("車種涉及事故＝目前日期類型的有效事故＋其他日期類型的有效事故＋日期時間無效或缺漏。平日／週末依星期判定，未另判定國定假日與補班日。")

    metadata = accidents.attrs.get("metadata", {})
    info = filter_info if filter_info is not None else {
        "years": sorted(accidents["year"].dropna().unique().tolist()),
        "types": sorted(accidents["accident_type"].dropna().unique().tolist()),
    }
    if info["years"] and info["types"]:
        gaps = coverage_gaps(metadata, info["years"], info["types"])
        if gaps is None:
            st.warning("缺少來源月份涵蓋資訊；圖表僅彙整已載入資料，無法確認期間是否完整。")
        elif gaps:
            st.warning("所選類別有來源缺漏月份：" + "、".join(gaps) + "。圖表僅計已載入事故，不將缺漏月份視為零事故。")

    if not counts["total_cases"]:
        if not vehicles:
            st.info("尚未選擇車種，目前沒有符合的事故；請至少選擇一類車種。")
        else:
            st.info("目前條件下沒有符合的事故，請調整年度、縣市、事故類別或車種。")
        return
    if not counts["valid_time_cases"]:
        st.info(f"目前「{day_group}」條件下沒有日期與時間皆有效的事故，無法繪製時間圖。")
        return

    st.altair_chart(build_heatmap_chart(summary), width="stretch")
    st.caption(
        f"圖中 {len(summary)} 格合計 {summary['cases'].sum():,} 件，與目前日期類型的有效事故數一致。"
        "顏色越深表示件數越多；0 代表已載入資料在該格未記錄事故，開發樣本或缺漏期間不能據此判定實際零事故。"
    )
    peak = summary.loc[summary["cases"].eq(summary["cases"].max())]
    labels = [f"{row.weekday_label} {row.hour_label}" for row in peak.head(3).itertuples()]
    suffix = f"等 {len(peak)} 個時段並列" if len(peak) > 1 else ""
    st.caption(f"目前資料中件數最多的時段：{'、'.join(labels)}{suffix}，各 {int(peak['cases'].iloc[0]):,} 件。")
    by_day = summary.groupby("weekday", sort=True)["cases"].sum()
    leaders = [WEEKDAYS[day] for day in by_day.index[by_day.eq(by_day.max())]]
    st.caption(f"按星期加總，{'、'.join(leaders)}的事故件數最多，各 {int(by_day.max()):,} 件。")
    with st.expander("檢視星期與小時件數表"):
        table = summary.pivot(index="weekday_label", columns="hour", values="cases")
        table = table.reindex(index=[WEEKDAYS[day] for day in DAY_GROUPS[day_group]], columns=range(24))
        st.dataframe(table, width="stretch")
    st.divider()
    st.subheader("每小時事故件數")
    st.altair_chart(build_hourly_chart(hourly), width="stretch")
    st.caption(f"日期類型：{day_group}｜24 個小時合計 {hourly['cases'].sum():,} 件，與上方熱力圖及有效事故指標一致。顯示總件數，未換算每日平均。")
    with st.expander("檢視每小時件數表"):
        st.dataframe(
            hourly[["hour_label", "cases"]].rename(columns={"hour_label": "時段", "cases": "事故件數（件）"}),
            hide_index=True, width="stretch",
        )
    st.caption("原始件數受各星期出現天數、資料涵蓋期間與車流量影響；未做每日平均或交通曝險量校正，不能據此判定某時段更危險。")
