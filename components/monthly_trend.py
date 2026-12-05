"""C 負責的總覽指標卡與月別趨勢折線圖模組。

讀取→篩選→彙整→繪圖：
1. 頁面以 load_data() 讀取，經共用側邊欄篩選後傳入事故表與涵蓋期間。
2. 本模組只使用事故表（一案一列）計算事故件數與傷亡人數，不重複加總。
3. 月別圖以涵蓋期間建立「年度×月份」格線：有來源資料但無事故的月份補 0，
   沒有來源資料的月份保持空值（折線中斷），不補成零事故。
4. 每涵蓋日平均件數的分母為涵蓋日曆天數，而非有事故發生的日期數。
"""
from __future__ import annotations

import pandas as pd
import streamlit as st
from utils.widget_state import restore_widget_state, save_widget_state
from utils.data_cache import session_result

MODE_TOTAL = "總件數"
MODE_DAILY = "每涵蓋日平均件數"
MODES = [MODE_TOTAL, MODE_DAILY]
UNITS = {MODE_TOTAL: "件", MODE_DAILY: "件／日"}


def summarize_cards(accidents: pd.DataFrame) -> dict[str, int]:
    """事故層級的指標卡數字；傷亡每案只計一次。"""
    return {
        "accidents": int(accidents["accident_id"].nunique()),
        "a1": int(accidents.loc[accidents["accident_type"] == "A1", "accident_id"].nunique()),
        "deaths": int(pd.to_numeric(accidents["deaths"], errors="coerce").fillna(0).sum()),
        "injuries": int(pd.to_numeric(accidents["injuries"], errors="coerce").fillna(0).sum()),
    }


def coverage_table(metadata: dict, years: list[int]) -> pd.DataFrame:
    """由 metadata 的 coverage 取出所選年度各月份的涵蓋日數。"""
    columns = ["year", "month", "calendar_days", "covered_calendar_days", "covered"]
    rows = metadata.get("coverage") or []
    if not rows:
        return pd.DataFrame(columns=columns)
    cov = pd.DataFrame(rows)
    cov = cov.loc[cov["year"].isin(years)].copy()
    cov["covered_calendar_days"] = pd.to_numeric(cov["covered_calendar_days"], errors="coerce").fillna(0).astype(int)
    cov["covered"] = cov["source_month_present"].fillna(False).astype(bool) & cov["covered_calendar_days"].gt(0)
    return cov[columns].reset_index(drop=True)


def valid_month_accidents(accidents: pd.DataFrame) -> pd.Series:
    """可用於月別統計的事故：日期有效且月份 1–12。"""
    if "month" not in accidents:
        return pd.Series(False, index=accidents.index)
    month = pd.to_numeric(accidents["month"], errors="coerce")
    valid = month.between(1, 12)
    if "date_valid" in accidents:
        valid &= accidents["date_valid"].fillna(False).astype(bool)
    return valid


def summarize_monthly(accidents: pd.DataFrame, coverage: pd.DataFrame, years: list[int]) -> pd.DataFrame:
    """回傳每個所選年度 1–12 月一列的表。

    count / daily_avg 為空值代表該月份沒有來源資料（不是零事故）。
    無涵蓋資訊時（例如舊模擬樣本），只能列出觀察到的月份，無法計算每日平均。
    """
    valid = valid_month_accidents(accidents)
    subset = accidents.loc[valid, ["accident_id", "year", "month"]].copy()
    subset["month"] = pd.to_numeric(subset["month"]).astype(int)
    counts = subset.groupby(["year", "month"])["accident_id"].nunique().rename("observed")

    grid = pd.MultiIndex.from_product([sorted(years), range(1, 13)], names=["year", "month"]).to_frame(index=False)
    grid = grid.merge(counts.reset_index(), on=["year", "month"], how="left")

    if coverage.empty:
        grid["covered_calendar_days"] = pd.NA
        grid["covered"] = grid["observed"].notna()
        grid["count"] = grid["observed"]
    else:
        grid = grid.merge(coverage[["year", "month", "covered_calendar_days", "covered"]], on=["year", "month"], how="left")
        grid["covered"] = grid["covered"].fillna(False).astype(bool)
        # 有涵蓋的月份補 0；未涵蓋月份保持空值
        grid["count"] = grid["observed"].fillna(0).where(grid["covered"])
    grid["count"] = grid["count"].astype("Float64")
    days = pd.to_numeric(grid["covered_calendar_days"], errors="coerce")
    grid["daily_avg"] = (grid["count"] / days.where(days > 0)).astype("Float64")
    grid["uncovered_observed"] = grid["observed"].fillna(0).where(~grid["covered"], 0).astype(int)
    return grid.drop(columns="observed")


def coverage_notes(monthly: pd.DataFrame, has_coverage: bool) -> list[str]:
    """列出不完整年度的實際涵蓋月份。"""
    if not has_coverage:
        return []
    notes = []
    for year, group in monthly.groupby("year"):
        months = group.loc[group["covered"], "month"].tolist()
        if not months:
            notes.append(f"{year} 年：無來源資料")
        elif len(months) < 12:
            notes.append(f"{year} 年：僅涵蓋 {_month_ranges(months)}")
    return notes


def _month_ranges(months: list[int]) -> str:
    ranges, start, prev = [], months[0], months[0]
    for m in months[1:] + [None]:
        if m is not None and m == prev + 1:
            prev = m
            continue
        ranges.append(f"{start} 月" if start == prev else f"{start}–{prev} 月")
        if m is not None:
            start = prev = m
    return "、".join(ranges)


# 各年度線條顏色（對應上課「設定線條顏色」的 color 參數）；避開 A1／A2 使用的紅、橘色。
YEAR_COLORS = {
    2021: "#72B7B2",  # 青
    2022: "#54A24B",  # 綠
    2023: "#B279A2",  # 紫
    2024: "#9D755D",  # 棕
    2025: "#2B6CB0",  # 藍（全站主色）
}


def chart_data(monthly: pd.DataFrame, mode: str) -> tuple[pd.DataFrame, list[str], str]:
    """整理成上課教的寬表：一列一個月份，每個年度一欄，一欄畫成一條線。

    df 長這樣（總件數模式）：
        月份   2024年（件）  2025年（件）
        01月   120          130
        ...
    之後用 st.line_chart(df, y=["2024年（件）", "2025年（件）"], x="月份", color=colors) 畫圖。
    年度欄名帶單位，滑鼠提示的 color 就會同時顯示年度與單位（如「2024年（件）」）。
    月份用「01月」字串，讓 X 軸固定 1–12 月順序。
    缺資料月份保留空值，折線在該處中斷，不會補成 0。
    """
    value_col = "count" if mode == MODE_TOTAL else "daily_avg"
    unit = UNITS[mode]
    y_label = f"事故件數（{unit}）" if mode == MODE_TOTAL else f"每涵蓋日平均事故件數（{unit}）"
    values = monthly[value_col].astype(float).round(0 if mode == MODE_TOTAL else 2)
    df = (
        pd.DataFrame({"月份": monthly["month"].astype(int), "年度": monthly["year"].map(lambda y: year_column(y, mode)), "值": values})
        .pivot(index="月份", columns="年度", values="值")
        .reset_index()
    )
    df["月份"] = df["月份"].map(lambda m: f"{m:02d}月")
    df.columns.name = None
    year_columns = [c for c in df.columns if c != "月份"]
    return df, year_columns, y_label


def year_column(year: int, mode: str) -> str:
    """年度欄名，例如「2024年（件）」或「2024年（件／日）」。"""
    return f"{int(year)}年（{UNITS[mode]}）"


def year_colors(year_columns: list[str]) -> list[str] | None:
    """依年度取顏色；有未定義顏色的年度時交給 Streamlit 預設配色。"""
    colors = [YEAR_COLORS.get(int(y[:4])) for y in year_columns]
    return colors if all(colors) else None


def render_cards(accidents: pd.DataFrame, *, types: list[str] | None = None) -> dict[str, int]:
    """總覽指標卡：事故總件數、A1 件數、死亡與受傷人數。"""
    st.subheader("總覽指標")
    cards = session_result("overview_cards", (accidents,), (), lambda: summarize_cards(accidents))
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("事故總件數", f"{cards['accidents']:,} 件")
    c2.metric("A1 事故件數", f"{cards['a1']:,} 件")
    c3.metric("死亡人數", f"{cards['deaths']:,} 人")
    c4.metric("受傷人數", f"{cards['injuries']:,} 人")
    caption = "統計單位：事故件數為不重複案數；死亡、受傷人數依事故表每案計一次，不因當事者列數重複加總。"
    if types is not None and "A1" not in types:
        caption += "目前已篩除 A1，A1 卡片依條件顯示 0 件。"
    st.caption(caption)
    return cards


def render(
    accidents: pd.DataFrame,
    participants: pd.DataFrame | None = None,
    *,
    key_prefix: str = "monthly",
    years: list[int] | None = None,
    metadata: dict | None = None,
) -> pd.DataFrame | None:
    """月別折線圖。participants 保留以符合共用介面，本模組不使用。"""
    metadata = metadata if metadata is not None else accidents.attrs.get("metadata", {})
    years = sorted(years if years is not None else accidents["year"].dropna().unique().tolist())

    # --- 月別折線圖 ---
    st.subheader("月別事故件數趨勢")
    mode_key = f"{key_prefix}_mode"
    restore_widget_state(mode_key, MODE_TOTAL)

    if accidents.empty or not years:
        st.warning("目前篩選條件下無符合資料，請調整左側篩選條件。")
        return None

    if "month" not in accidents:
        st.info("目前資料缺少月份欄位，無法繪製月別趨勢；請改用完整清理資料或開發小樣本。")
        return None

    coverage = coverage_table(metadata, years)
    has_coverage = not coverage.empty
    modes = MODES if has_coverage else [MODE_TOTAL]
    if st.session_state.get(mode_key) not in modes:
        st.session_state[mode_key] = MODE_TOTAL
    mode = st.radio(
        "統計方式", modes, horizontal=True, key=mode_key,
        on_change=save_widget_state, args=(mode_key,),
        help="每涵蓋日平均＝該月事故件數 ÷ 來源資料涵蓋的日曆天數（不是有事故的日期數），可消除各月天數不同的影響。",
    )

    monthly, valid_total = session_result(
        f"{key_prefix}_summary", (accidents,), (tuple(years), coverage.to_json()),
        lambda: (summarize_monthly(accidents, coverage, years), int(valid_month_accidents(accidents).sum())),
    )
    charted_total = int(monthly["count"].fillna(0).sum())
    invalid_date = len(accidents) - valid_total
    outside = int(monthly["uncovered_observed"].sum())

    st.caption(
        f"統計單位：事故件數（不重複案數）｜目前模式：{mode}（{UNITS[mode]}）｜"
        f"圖中事故 {charted_total:,} 件，等於同條件下日期有效且在涵蓋月份內的事故數。"
    )
    if invalid_date:
        st.caption(f"另有 {invalid_date:,} 件日期無效，不列入月別圖，但仍計入上方指標卡。")
    if outside:
        st.caption(f"另有 {outside:,} 件落在無涵蓋資訊的月份，未畫入圖中。")
    if not has_coverage:
        st.caption("目前資料未附涵蓋期間資訊，只列出有事故的月份，無法區分零事故與缺資料，也不提供每日平均。")

    if monthly["count"].notna().sum() == 0:
        st.info("所選年度沒有可繪製的月份資料。")
        return monthly

    df, year_columns, y_label = chart_data(monthly, mode)
    colors = year_colors(year_columns)
    st.line_chart(df, y=year_columns, x="月份", color=colors, x_label="月份", y_label=y_label, height=380)
    st.caption(
        "滑鼠移到折線上可看月份、年度與數值：提示中的 color 是年度與單位，value 是數值"
        "（value、color 為 Streamlit 內建名稱）。各月涵蓋日數見下方「月別數據表」。"
    )

    notes = coverage_notes(monthly, has_coverage)
    if notes:
        st.warning("不完整年度：" + "；".join(notes) + "。缺資料月份不補零，折線於該處中斷。")
    else:
        st.caption("所選年度 1–12 月皆有來源資料；件數為 0 的月份代表確實無符合條件的事故。")

    _observations(monthly, mode)
    _data_table(monthly)
    st.caption(
        "限制：月別件數受天數、假期、天候與交通量影響，圖中未做車流量或人口校正，"
        "不能直接解讀為某月份較危險；警方登錄與資料釋出時程也可能影響最新月份。"
    )
    return monthly


def _observations(monthly: pd.DataFrame, mode: str) -> None:
    value_col = "count" if mode == MODE_TOTAL else "daily_avg"
    data = monthly.dropna(subset=[value_col])
    if data.empty:
        return
    fmt = (lambda v: f"{v:,.0f} 件") if mode == MODE_TOTAL else (lambda v: f"{v:,.1f} 件／日")
    with st.expander("依目前條件自動整理的趨勢摘要"):
        hi = data.loc[data[value_col].idxmax()]
        lo = data.loc[data[value_col].idxmin()]
        st.write(f"- 最高：{int(hi['year'])} 年 {int(hi['month'])} 月，{fmt(hi[value_col])}；"
                 f"最低：{int(lo['year'])} 年 {int(lo['month'])} 月，{fmt(lo[value_col])}。")
        yearly = (
            data.groupby("year")
            .agg(count=("count", "sum"), days=("covered_calendar_days", lambda s: pd.to_numeric(s, errors="coerce").sum()), months=("month", "size"))
            .reset_index()
        )
        for _, row in yearly.iterrows():
            avg = f"，每涵蓋日平均 {row['count'] / row['days']:,.1f} 件" if row["days"] and row["days"] > 0 else ""
            st.write(f"- {int(row['year'])} 年（{int(row['months'])} 個月）：{int(row['count']):,} 件{avg}。")
        st.caption("摘要隨篩選條件即時計算，僅描述數字高低；年度比較請留意涵蓋月份是否相同。")


def _data_table(monthly: pd.DataFrame) -> None:
    with st.expander("月別數據表"):
        table = pd.DataFrame({
            "年度": monthly["year"].astype(int).astype(str),
            "月份": monthly["month"].astype(int),
            "事故件數（件）": monthly["count"],
            "涵蓋日數（日）": pd.to_numeric(monthly["covered_calendar_days"], errors="coerce").astype("Int64"),
            "每涵蓋日平均（件／日）": monthly["daily_avg"].astype(float).round(2),
        })
        st.dataframe(table, hide_index=True, width="stretch")
        st.caption("空白代表該月份沒有來源資料，不是零事故。")
