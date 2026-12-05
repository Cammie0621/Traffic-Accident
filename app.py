
from pathlib import Path

import streamlit as st

from utils.data_loader import load_data
from utils.data_cache import session_result
from utils.filters import ACCIDENT_TYPE_HELP, ACCIDENT_TYPE_SOURCE


# 網站基本設定
st.set_page_config(
    page_title="六都傷亡交通事故時空地圖",
    page_icon="🚦",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ==================================================
# 首頁 CSS 樣式
# ==================================================

HOME_CSS = """
<style>

.hero {
    background: linear-gradient(
        120deg, #17354B 0%, #245B82 100%
    );
    border-radius: 16px;
    padding: 36px;
    margin-bottom: 24px;
    color: white;
}

.hero-kicker {
    color: #AECBDD;
    font-size: 13px;
    letter-spacing: 2px;
    font-weight: 600;
    margin-bottom: 12px;
}

.hero-title {
    font-size: clamp(26px, 3vw, 42px);
    font-weight: 750;
    line-height: 1.3;
    color: #FFFFFF;
    margin-bottom: 16px;
}

.hero-description {
    color: #D4E2EB;
    font-size: 16px;
    line-height: 1.8;
    margin-bottom: 20px;
    max-width: 900px;
}

.hero-tag {
    display: inline-block;
    background: rgba(255, 255, 255, 0.12);
    color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 0.2);
    padding: 6px 14px;
    border-radius: 6px;
    margin-right: 8px;
    margin-bottom: 5px;
    font-size: 13px;
}

.stat-card {
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    padding: 20px;
    background: #FFFFFF;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
    min-height: 125px;
    box-sizing: border-box;
}

.stat-label {
    color: #64748B;
    font-size: 14px;
    margin-bottom: 10px;
}

.stat-value {
    font-size: clamp(23px, 2.2vw, 36px);
    font-weight: 700;
    line-height: 1.2;
    font-variant-numeric: tabular-nums;
}

.stat-note {
    color: #64748B;
    font-size: 12px;
    margin-top: 8px;
}

/* Stretch the native page link across its own feature card. */
div[class*="st-key-home_feature_"] {
    position: relative;
    cursor: pointer;
    transition: border-color 150ms ease, background-color 150ms ease;
}

div[class*="st-key-home_feature_"]:hover {
    border-color: #245B82;
    background-color: #F1F5F9;
}

div[class*="st-key-home_feature_"]:focus-within {
    outline: 2px solid #245B82;
    outline-offset: 3px;
}

/* Intermediate wrappers must not constrain the stretched link to its text. */
div[class*="st-key-home_feature_"] [data-testid="stElementContainer"],
div[class*="st-key-home_feature_"] [data-testid="stPageLink"],
div[class*="st-key-home_feature_"] [data-testid="stPageLink-NavLink"] {
    position: static;
}

div[class*="st-key-home_feature_"] [data-testid="stPageLink-NavLink"]::after {
    content: "";
    position: absolute;
    inset: 0;
    z-index: 1;
    border-radius: inherit;
}

@media (max-width: 768px) {
    .hero {
        padding: 24px;
    }

    .hero-title {
        font-size: 28px;
    }

    .hero-description {
        font-size: 14px;
    }

    .stat-card {
        padding: 16px;
    }
}

</style>
"""


# ==================================================
# 統計卡片
# ==================================================

def metric_card(label, value, note, color="#245B82"):
    st.html(
        f"""
        <div class="stat-card"
             style="border-top: 4px solid {color};">

            <div class="stat-label">
                {label}
            </div>

            <div class="stat-value"
                 style="color: {color};">
                {value}
            </div>

            <div class="stat-note">
                {note}
            </div>

        </div>
        """
    )


# ==================================================
# 分析功能入口
# ==================================================

def feature_card(title, icon, description, path):
    with st.container(border=True, key=f"home_feature_{Path(path).stem}"):

        st.markdown(f"### {title}")

        st.write(description)

        st.page_link(
            path,
            label=f"進入{title}",
            icon=icon,
        )


# ==================================================
# 專題首頁
# ==================================================

def home():

    # 載入首頁 CSS
    st.html(HOME_CSS)

    # --------------------------------------------------
    # 專題主視覺
    # --------------------------------------------------

    st.html(
        """
        <div class="hero">

            <div class="hero-kicker">
                TRAFFIC SAFETY ANALYTICS
            </div>

            <div class="hero-title">
                六都傷亡交通事故時空地圖
            </div>

            <div class="hero-description">
                透過互動式資料視覺化，探索臺灣六都道路交通事故
                的城市差異、時間規律、空間分布，以及事故肇因
                與當事者特徵，從不同角度理解道路交通安全議題。
            </div>

            <span class="hero-tag">
                2021–2025 年
            </span>

            <span class="hero-tag">
                臺灣六都
            </span>

            <span class="hero-tag">
                A1 / A2 事故
            </span>

        </div>
        """
    )

    # --------------------------------------------------
    # 資料總覽
    # --------------------------------------------------

    st.subheader("資料總覽")

    try:

        # 使用專案共用資料讀取功能
        accidents, participants, is_sample = load_data(profile="home")

        # 提醒目前是否使用測試資料
        if is_sample:
            st.warning(
                "目前使用開發測試資料，"
                "以下統計不代表正式分析結果。",
                icon=":material/warning:",
            )

        # 同一資料版本的首頁統計不必在每次返回時重新掃描。
        # 載入器已驗證事故表 ID 唯一，首頁省略 accident_id 時直接取列數即可。
        accident_count, city_count, death_count, injury_count = session_result(
            "home_summary", (accidents,), (),
            lambda: (
                accidents["accident_id"].nunique() if "accident_id" in accidents else len(accidents),
                accidents["city"].nunique(),
                int(accidents["deaths"].sum()), int(accidents["injuries"].sum()),
            ),
        )

        # 顯示四張統計卡片
        col1, col2, col3, col4 = st.columns(4)

        with col1:
            metric_card(
                label="事故總件數",
                value=f"{accident_count:,}",
                note="目前載入資料的事故紀錄",
                color="#245B82",
            )

        with col2:
            metric_card(
                label="分析城市",
                value=f"{city_count} 都",
                note="目前資料涵蓋的城市",
                color="#245B82",
            )

        with col3:
            metric_card(
                label="死亡人數",
                value=f"{death_count:,}",
                note="事故死亡人數合計",
                color="#B45353",
            )

        with col4:
            metric_card(
                label="受傷人數",
                value=f"{injury_count:,}",
                note="事故受傷人數合計",
                color="#B77932",
            )

        st.caption(
            "以上為目前載入資料的整體統計，"
            "不受各分析頁面的篩選條件影響。"
        )

    except Exception as error:

        st.error(
            f"資料載入失敗：{error}"
        )

    st.divider()

    # --------------------------------------------------
    # 分析功能入口
    # --------------------------------------------------

    st.subheader("探索交通事故資料")

    st.caption(
        "選擇分析主題，透過互動式圖表探索事故分布。"
    )

    left, right = st.columns(2)

    # 左側功能
    with left:

        feature_card(
            title="事故總覽",
            icon=":material/bar_chart:",
            description=(
                "比較六都事故件數及月別變化趨勢，"
                "了解不同城市的事故規模與年度差異。"
            ),
            path="pages/1_overview.py",
        )

        feature_card(
            title="空間熱點",
            icon=":material/location_on:",
            description=(
                "透過互動地圖與事故地點排行，"
                "探索交通事故的地理分布與集中區域。"
            ),
            path="pages/3_map.py",
        )

    # 右側功能
    with right:

        feature_card(
            title="時間規律",
            icon=":material/schedule:",
            description=(
                "利用熱力圖與折線圖，"
                "分析不同星期及時段的事故分布。"
            ),
            path="pages/2_time.py",
        )

        feature_card(
            title="肇因與當事者",
            icon=":material/groups:",
            description=(
                "分析事故肇因、車種類型及年齡分布，"
                "觀察交通事故當事者的特徵。"
            ),
            path="pages/4_participants.py",
        )

    # 結論頁入口
    feature_card(
        title="結論與研究限制",
        icon=":material/description:",
        description=(
            "彙整五年交通事故分析結果，"
            "說明資料處理方式、統計口徑及研究限制。"
        ),
        path="pages/5_methods.py",
    )

    st.divider()

    # --------------------------------------------------
    # 關於本專題
    # --------------------------------------------------

    st.subheader("關於本專題")

    left, right = st.columns(2)

    with left:

        st.markdown(
            """
            **資料來源與分析範圍**

            - 資料期間：2021–2025 年
            - 分析範圍：臺灣六都
            - 事故類型：A1、A2 道路交通事故
            - 資料來源：[政府資料開放平臺](https://data.gov.tw/)
            """
        )

        st.caption(
            "分析城市包含臺北市、新北市、桃園市、"
            "臺中市、臺南市及高雄市。"
        )
        st.markdown(ACCIDENT_TYPE_HELP)
        st.caption(
            "本專題不包含只有車輛或財物損失的事故。"
            f"[查看官方事故分類定義]({ACCIDENT_TYPE_SOURCE})"
        )

    with right:

        st.markdown(
            """
            **網站使用方式**

            - 透過左側選單切換分析頁面。
            - 選擇年度、城市及事故類別。
            - 使用各頁面的互動篩選功能。
            - 至結論頁查看整體研究發現。
            """
        )

    # 研究限制提醒
    st.info(
        "本專題呈現事故件數與分布特徵，"
        "未納入交通流量等暴露量，"
        "因此不宜直接將事故件數解讀為事故風險。",
        icon=":material/info:",
    )

    st.divider()

    # 頁尾資訊
    st.caption(
        "國立中央大學｜資料視覺化期末專題"
    )

    st.caption(
        "六都傷亡交通事故時空地圖｜2021–2025"
    )


# ==================================================
# 中文頁面導覽設定
# ==================================================

pages = [

    st.Page(
        home,
        title="專題首頁",
        icon=":material/home:",
        default=True,
    ),

    st.Page(
        "pages/1_overview.py",
        title="事故總覽",
        icon=":material/bar_chart:",
        url_path="overview",
    ),

    st.Page(
        "pages/2_time.py",
        title="時間規律",
        icon=":material/schedule:",
        url_path="time",
    ),

    st.Page(
        "pages/3_map.py",
        title="空間熱點",
        icon=":material/location_on:",
        url_path="map",
    ),

    st.Page(
        "pages/4_participants.py",
        title="肇因與當事者",
        icon=":material/groups:",
        url_path="participants",
    ),

    st.Page(
        "pages/5_methods.py",
        title="結論與限制",
        icon=":material/description:",
        url_path="methods",
    ),

]


# ==================================================
# 啟動網站
# ==================================================

navigation = st.navigation(pages)

navigation.run()
