import streamlit as st
from components import city_comparison, monthly_trend
from utils.data_loader import load_data
from utils.filters import render_sidebar_filters

st.title("總覽")

accidents, participants, is_sample = load_data(profile="overview")
filtered_acc, filtered_part, info = render_sidebar_filters(
    accidents, participants, include_participants=False,
)

if is_sample:
    st.caption("目前使用開發小樣本，僅供操作測試；不代表全年資料。")

st.write(
    f"目前條件：年度 {info['years']}｜"
    f"縣市 {len(info['cities'])} 個｜類別 {info['types']}"
)

metadata = accidents.attrs.get("metadata", {})

st.divider()

# C 的模組：總覽指標卡
monthly_trend.render_cards(filtered_acc, types=info["types"])

st.divider()

# B 的模組：六都事故件數長條圖
city_comparison.render(
    filtered_acc,
    filtered_part,
    key_prefix="overview_city",
    selected_cities=info["cities"],
)

st.divider()
# C 的模組：月別折線圖（每日平均分母使用涵蓋日曆）
monthly_trend.render(
    filtered_acc,
    filtered_part,
    key_prefix="overview_monthly",
    years=info["years"],
    metadata=metadata,
)
