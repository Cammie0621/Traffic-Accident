import streamlit as st
from components.time_patterns import render as render_time
from utils.data_loader import load_data
from utils.filters import render_sidebar_filters

st.title("時間規律")

accidents, participants, is_sample = load_data(profile="time")
filtered_acc, filtered_part, info = render_sidebar_filters(
    accidents, participants
)

if is_sample:
    st.caption("目前使用開發小樣本，僅供操作測試；不代表全年資料。")
else:
    metadata = accidents.attrs.get("metadata", {})
    st.caption(f"資料範圍：{metadata.get('date_start', '—')} 至 {metadata.get('date_end', '—')}｜六都 A1／A2 清理資料。")

st.write(
    f"目前條件：年度 {info['years']}｜"
    f"縣市 {len(info['cities'])} 個｜類別 {info['types']}"
)
st.write(
    f"篩選後：事故 **{len(filtered_acc)}** 件、"
    f"當事者原始紀錄 **{len(filtered_part)}** 筆"
)

st.divider()
render_time(
    filtered_acc, filtered_part, key_prefix="time",
    vehicle_options=sorted(participants["vehicle_type"].dropna().unique().tolist()),
    filter_info=info,
)
