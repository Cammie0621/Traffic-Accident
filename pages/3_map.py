import streamlit as st

from components.spatial_map import render as render_spatial_map
from utils.data_loader import load_data
from utils.filters import render_sidebar_filters


st.title("空間熱點")

accidents, participants, is_sample = load_data(profile="map")
filtered_acc, filtered_part, info = render_sidebar_filters(
    accidents, participants, include_participants=False,
)

if is_sample:
    st.caption("目前使用開發小樣本，僅供操作測試；不代表全年資料。")
else:
    metadata = accidents.attrs.get("metadata", {})
    st.caption(
        f"資料範圍｜{metadata.get('date_start', '—')} 至 "
        f"{metadata.get('date_end', '—')}｜六都 A1／A2 清理資料。"
    )

st.write(
    f"目前條件｜年度 {info['years']}｜"
    f"縣市 {len(info['cities'])} 個｜類別 {info['types']}"
)

st.divider()
render_spatial_map(filtered_acc, filtered_part, key_prefix="spatial")
