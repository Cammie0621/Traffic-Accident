# 開發與模組介面說明

本文件由 B 維護，提供全組開發 Streamlit 圖表模組時的統一介面與規範。

## 1. 本機啟動方式

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

## 2. A 部分資料交接

本版已完成 2021–2025 五年六都資料清理與 A 的年齡圖整合。使用 Python 3.11，依 README 下載並解壓完整資料，將包內的 `data/processed` 放入專案即可開發。 [完整清理資料下載](../README.md#完整清理資料下載)

若需重建，將 110–114 年五份年度 ZIP 放在 data/raw，執行 `python scripts/preprocess.py --years 2021 2022 2023 2024 2025`；省略 --years 也預設五年。原始檔不需解壓、不改寫，每個完整來源檔清理後先壓縮記憶體中的字串型別，再整合五年，以控制大型資料的記憶體需求。指定單年時，建議另指定 --output-dir 與 --sample-dir 保留正式五年輸出。

完整表、metadata.json、data_quality.json 與 coverage.parquet 保存在 data/processed，此目錄不提交 Git。五年共 1,309,477 件推定事故、2,953,984 筆來源當事者紀錄。data/samples 保留 1,800 個整案、4,355 筆來源紀錄，可供開發，不作正式分析。

案件識別會先核對每個候選鍵的順位 1 筆數；僅一筆時不要求來源列依順位排列，同鍵多案才使用經驗證的來源重啟順序。缺少順位 1、同案欄位衝突或多案邊界有歧義時停止，不補造當事者。此規則處理 2021 年 A1 的亂序列，仍保留事故表與當事者表的原介面。

load_data() 保持原本回傳 `(accidents, participants, is_sample)`；完整資料優先，其次真實開發樣本，最後舊模擬樣本。各頁透過 `load_data(profile="time")` 等設定選讀欄位，省略 `profile` 仍回傳完整資料表供分析腳本與既有介面使用。快取包含兩表與中繼檔的更新時間及大小，重跑後會更新。年份條件若仍保留舊模擬年度，會依新的可用年度調整。

資料讀取與篩選結果現在採**同一工作階段內共用的唯讀快照**。每個工作階段讀取自己的 Parquet 欄位陣列，之後直接重用，省去大型欄位片段的序列化與每次切頁重新還原資料的成本；使用者之間不共用可修改的資料表。圖表如需新增或修改欄位，必須先選取工作欄位並 `.copy()`，不可直接改寫傳入資料。

頁面先執行 render_sidebar_filters，再依共用車種選出參與紀錄與涉及事故 ID。A、F 模組都應接收同一份局部篩選結果。age_distribution.render(accidents, participants, *, key_prefix) 不自行讀原始 CSV。車種涉及事故採聯集，年齡分析只使用所選車種的人的有效年齡。

參數與回傳欄位以 [資料字典](data_dictionary.md)為準，清理口徑見 [清理紀錄](data_quality.md)。F 的箱型圖請共用 age_valid 及 age_review_required，避免另訂年齡規則；E 的地圖以 coordinate_valid 作座標粗篩，另說明未繪入件數，此旗標不保證位置正確；E 的文字熱點表依下方第 4 節分組，涵蓋有地點文字但無法定位的案件；C 的每日平均分母請使用 coverage 的涵蓋日曆；D 的有效星期與時段需核對 date_valid 及 time_valid。

測試指令為 `python -m unittest discover -s tests -v`，不需額外測試套件。操作及報告講解見 [A 部分說明](a_report.md)。

## 3. 圖表設定的跨頁保存

年度、縣市、事故類別與車種會在同一次使用中保留；年齡組距、排除待覆核值及城市排序也會在切頁返回後還原，無資料而暫時隱藏排序元件時同樣保留。側邊欄「重設共用篩選」只將年度、縣市與事故類別恢復全選，不清除各頁的局部設定。

新增有固定選項的局部控制項時，可使用 `utils/widget_state.py` 的 `restore_widget_state(key, default)` 在建立元件前還原狀態，並設定 `on_change=save_widget_state, args=(key,)` 保存最新選擇。各模組仍須使用獨立的 `key_prefix`。此機制使用 `st.session_state`，保存範圍為同一工作階段，不提供重開瀏覽器後的永久記憶。


## 4. E 地點文字表格與地圖的交接

A 已提供地點正規化欄位與彙整函式，供 E 接入地點排行。五年完整資料下載包已完成地點分組，包含 3 處已核對路口。

E 先套用非座標篩選，再以 `city`＋`hotspot_key` 分組；可直接呼叫 `utils.location_normalization.summarize_hotspots(filtered_accidents, top_n=20)`，取得排行及涵蓋件數。顯示 `hotspot_label` 與 `hotspot_kind`。摘要若包含 `position_type`，一併顯示為「警方位置大類」，以區分地點文字與熱點類型相同的不同分組。保留原地點和規則供回查，不要再把字串自行排序合併。

規則、欄位、真實對照與限制見[進階正規化交接](e_location_normalization.md)及[資料字典](data_dictionary.md#e-熱點表格的地點分組規則)。確認路口才合併反序；同路重複標示路口未指明，路段門牌、方向、匝道等差異保留。未核對的路口保留原文字順序，並標示待覆核。

文字表格涵蓋有地點但無法在地圖定位的事故，另列缺地點、Top N 榜外及地圖繪入件數。每案傷亡只加總一次，原始紀錄保留。`coordinate_valid` 目前仍為粗範圍旗標，新增地圖排除不得連帶刪除其他適用分析的事故。

## 5. 切頁效能與快取維護

- `utils/data_cache.py` 的 `session_result()` 依來源物件及完整選項重用結果，每個用途只保留最後一組結果；使用者之間不共用可修改的資料表。
- 只有載入器提供 `_source_version` 的資料才會使用這層快取；一般開發或測試 DataFrame 可直接修改後重跑，不會拿到過期結果。
- 共用條件相同時重用事故及當事者篩選；全部符合時直接傳遞唯讀來源，省去整表複製。總覽與地圖頁設定 `render_sidebar_filters(..., include_participants=False)`，略過當事者篩選，回傳的當事者表為同欄位的空表。
- 時間頁與當事者頁各自透過 `filter_vehicle_data(..., key_prefix=...)` 保存最後的車種聯集範圍。時間、城市、月份、肇因、年齡、地圖定位及網格等統計也依其輸入與選項重用；圖表仍呈現完整條件下的統計。
- 兩張 Parquet 或 `metadata.json` 的更新時間／大小改變時，下一次執行會重新載入，並清除該工作階段所有衍生資料快取。地圖界線 ZIP 的版本改變也會重新建立陸地幾何與定位結果。
- 同一工作階段改寫載入資料不受支援；需要改資料時請更新來源檔案。新增圖表時須維持唯讀規則，新增快取時須包含所有影響結果的選項。

### 各頁選讀欄位

`utils/data_columns.py` 集中管理首頁、總覽、時間、地圖、當事者與結論頁的欄位清單。載入器直接使用 Parquet 的 `columns=` 讀取需要的欄位，並在同一工作階段共享已讀欄位；下一頁只補讀缺少的欄位。各頁各自保留唯讀快照及篩選快取，切頁返回不會因欄位集合不同而重新載入原資料。

| profile | 事故表欄位 | 當事者表欄位 |
| --- | --- | --- |
| `home` | 城市、死亡與受傷人數（3 欄） | 只取筆數 |
| `overview` | 共用篩選、傷亡、月份與日期有效性（8 欄） | 只取筆數 |
| `time` | 共用篩選、星期、小時與日期時間有效性（最多 9 欄） | 案件 ID、車種（2 欄） |
| `map` | 共用篩選、時段、座標、提示文字與熱點分組（最多 18 欄） | 只取筆數 |
| `participants` | 共用篩選、主要肇因（最多 5 欄） | 案件 ID、車種、年齡與有效／排除標記（最多 7 欄） |
| `methods` | 年度（1 欄） | 只取筆數 |

「只取筆數」使用 Parquet 檔頭的實際列數建立零欄位資料表，`len(participants)` 仍為真實紀錄數，並未讀入當事者欄位。這種資料表不能拿來做當事者篩選；新增相關功能時須同步擴充該頁清單。首頁省略 `accident_id`，由載入器已驗證的唯一案件列數計算總件數。

每個資料版本仍會檢查必要欄位、案件 ID 唯一性與兩表對應；這一步僅透過 PyArrow 讀取兩張表的案件 ID，結果依 Parquet 檔案版本快取，單獨更新 `metadata.json` 不必重驗 Parquet。同一資料版本的不同頁面欄位設定會共用共用篩選的布林遮罩，避免切換時間頁與當事者頁時重複比對當事者 ID。選用欄位不存在時維持原頁面的相容處理；來源檔案更新會同步清除所有頁面快照、共用欄位與衍生快取。

可用以下指令重現後端切頁量測：

```powershell
.\.venv\Scripts\python.exe scripts/benchmark_pages.py --rounds 2
```

腳本使用 Streamlit `AppTest`，依序開啟四個分析頁、結論頁與首頁；第 1 輪建立各頁結果，第 2 輪量測相同條件的再次切頁。結果不含瀏覽器繪製及網路傳輸；第一次載入完整資料、第一次套用新條件仍需計算，實際速度依資料與電腦而異。

修改後執行全專案測試，另以 `tests/test_data_cache.py` 驗證資料更新、使用者隔離、快取條件切換及頁面不改寫來源資料。
