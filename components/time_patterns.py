"""D 的星期 × 小時熱力圖；只使用頁面傳入的清理資料。"""
import altair as alt
import pandas as pd
import streamlit as st

from utils.widget_state import restore_widget_state, save_widget_state

WEEKDAYS = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]
TIME_COLUMNS = {"weekday", "hour", "date_valid", "time_valid"}


def select_vehicle_accidents(accidents, participants, vehicles):
    """任一當事者符合車種即計入，同案多車種或多位當事者只算一次。"""
    involved_ids = participants.loc[
        participants["vehicle_type"].isin(vehicles), "accident_id"
    ].unique()
    return accidents.loc[accidents["accident_id"].isin(involved_ids)].drop_duplicates(
        "accident_id"
    ).copy()


def summarize_heatmap(accidents):
    """回傳固定 168 格及不重複事故數；無效日期時間不進入任何格子。"""
    cases = accidents.drop_duplicates("accident_id")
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


def render(accidents, participants, *, key_prefix="time", vehicle_options=None,
           filter_info=None):
    st.subheader("星期 × 小時事故熱力圖")
    options = vehicle_options if vehicle_options is not None else sorted(
        participants["vehicle_type"].dropna().unique().tolist()
    )
    key = f"{key_prefix}_vehicles"
    restore_widget_state(key, options.copy())
    st.session_state[key] = [v for v in st.session_state[key] if v in options]
    save_widget_state(key)
    vehicles = st.multiselect(
        "涉及車種（多選採聯集）", options=options, key=key,
        on_change=save_widget_state, args=(key,),
        help="任一當事者符合所選車種即納入；同案涉及多種車仍只計一次。空選表示不選任何事故。",
    )
    vehicle_acc = select_vehicle_accidents(accidents, participants, vehicles)
    if not TIME_COLUMNS.issubset(vehicle_acc.columns):
        st.info("目前資料缺少星期、小時或日期時間有效標記，無法繪製熱力圖。請載入正式清理資料或開發樣本。")
        return

    summary, counts = summarize_heatmap(vehicle_acc)
    first, second, third = st.columns(3)
    first.metric("車種涉及事故", f"{counts['total_cases']:,} 件")
    second.metric("日期時間有效事故", f"{counts['valid_time_cases']:,} 件")
    third.metric("日期時間無效或缺漏", f"{counts['excluded_time_cases']:,} 件")
    st.caption("統計單位：不重複事故總件數｜日期與時間皆有效才納入熱力圖，00 時為有效午夜。")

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
        st.info("目前條件下沒有符合的事故，請調整年度、縣市、事故類別或車種。")
        return
    if not counts["valid_time_cases"]:
        st.info("目前條件下沒有日期與時間皆有效的事故，無法繪製熱力圖。")
        return

    st.altair_chart(build_heatmap_chart(summary), width="stretch")
    st.caption(
        f"圖中 168 格合計 {summary['cases'].sum():,} 件，與日期時間有效事故數一致。"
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
        table = table.reindex(index=WEEKDAYS, columns=range(24))
        st.dataframe(table, width="stretch")
    st.caption("原始件數受各星期出現天數、資料涵蓋期間與車流量影響；未做每日平均或交通曝險量校正，不能據此判定某時段更危險。")
