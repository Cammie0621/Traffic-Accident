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

本版已完成 2021–2025 五年六都資料清理與 A 的年齡圖整合。使用 Python 3.11；組員可從 [五年資料 Release](https://github.com/Cammie0621/Traffic-Accident/releases/tag/data-2021-2025-v1) 下載完整資料，將包內整個 data/processed 放入專案即可開發。

若需重建，將 110–114 年五份年度 ZIP 放在 data/raw，執行 `python scripts/preprocess.py --years 2021 2022 2023 2024 2025`；省略 --years 也預設五年。原始檔不需解壓、不改寫，每個完整來源檔清理後先壓縮記憶體中的字串型別，再整合五年，以控制大型資料的記憶體需求。指定單年時，建議另指定 --output-dir 與 --sample-dir 保留正式五年輸出。

完整表、metadata.json、data_quality.json 與 coverage.parquet 保存在 data/processed，此目錄不提交 Git。五年共 1,309,477 件推定事故、2,953,984 筆來源當事者紀錄。data/samples 保留 1,800 個整案、4,355 筆來源紀錄，可供開發，不作正式分析。

案件識別會先核對每個候選鍵的順位 1 筆數；僅一筆時不要求來源列依順位排列，同鍵多案才使用經驗證的來源重啟順序。缺少順位 1、同案欄位衝突或多案邊界有歧義時停止，不補造當事者。此規則處理 2021 年 A1 的亂序列，仍保留事故表與當事者表的原介面。

load_data() 保持原本回傳 `(accidents, participants, is_sample)`；完整資料優先，其次真實開發樣本，最後舊模擬樣本。快取包含兩表與中繼檔的更新時間及大小，重跑後會更新。年份條件若仍保留舊模擬年度，會依新的可用年度調整。

頁面先執行 render_sidebar_filters，再依共用車種選出參與紀錄與涉及事故 ID。A、F 模組都應接收同一份局部篩選結果。age_distribution.render(accidents, participants, *, key_prefix) 不自行讀原始 CSV。車種涉及事故採聯集，年齡分析只使用所選車種的人的有效年齡。

參數與回傳欄位以 [資料字典](data_dictionary.md)為準，清理口徑見 [清理紀錄](data_quality.md)。F 的箱型圖請共用 age_valid 及 age_review_required，避免另訂年齡規則；E 的地圖請只繪製 coordinate_valid，並列出無座標件數；C 的每日平均分母請使用 coverage 的涵蓋日曆；D 的有效星期與時段需核對 date_valid 及 time_valid。

測試指令為 `python -m unittest discover -s tests -v`，不需額外測試套件。操作及報告講解見 [A 部分說明](a_report.md)。

## 3. 圖表設定的跨頁保存

年度、縣市、事故類別與車種會在同一次使用中保留；年齡組距、排除待覆核值及城市排序也會在切頁返回後還原，無資料而暫時隱藏排序元件時同樣保留。側邊欄「重設共用篩選」只將年度、縣市與事故類別恢復全選，不清除各頁的局部設定。

新增有固定選項的局部控制項時，可使用 `utils/widget_state.py` 的 `restore_widget_state(key, default)` 在建立元件前還原狀態，並設定 `on_change=save_widget_state, args=(key,)` 保存最新選擇。各模組仍須使用獨立的 `key_prefix`。此機制使用 `st.session_state`，保存範圍為同一工作階段，不提供重開瀏覽器後的永久記憶。

## 4. D 的時間分析

`pages/2_time.py` 呼叫 `components.time_patterns.render(accidents, participants, *, key_prefix="time", vehicle_options=None, filter_info=None)`。前兩個參數為已套用全站條件的表；`vehicle_options` 傳全資料車種類別，避免共用篩選結果為空時遺失選項；`filter_info` 傳共用年度與事故類別，供來源月份檢查。省略時由傳入資料推得。

模組由當事者車種取得事故 ID 聯集，再回事故表去重。`summarize_heatmap()` 接收事故表，回傳 168 格彙整與總件數、有效日期時間件數、排除件數。需有 `weekday`、`hour`、`date_valid`、`time_valid`；若存在 `datetime_valid`，也須為真。缺欄位只顯示提示，不替舊模擬資料捏造日期時間。欄位意義沿用資料字典。

### 車種篩選介面（功能二）

| 函式 | 輸入 | 回傳與行為 |
| --- | --- | --- |
| `render_vehicle_filter(options, *, key_prefix="time")` | 全資料可選車種的排序清單；不隨局部事故篩選縮小 | 回傳使用者所選車種清單，初次預設全選，空清單代表零事故。 |
| `select_vehicle_accidents(accidents, participants, vehicles)` | 已套用相同全站條件的兩張表與車種清單 | 回傳事故表副本：任一當事者符合車種即納入，依 `accident_id` 去重，保留事故表原欄位。空選回傳空表。 |

`render()` 先呼叫上述車種介面，再將結果傳給 `summarize_heatmap()`。當事者表只需 `accident_id` 與 `vehicle_type`，不以年齡或 `is_person` 篩掉車種涉入紀錄。兩張表都維持頁面套用的全站範圍，模組不讀原始資料、不改寫傳入表。

以預設前綴為例，widget 使用 `time_vehicles`，另以 `saved_time_vehicles` 保存選擇，`saved_time_vehicles_options` 保存前次車種選項，`saved_time_vehicles_all` 保存使用者是否全選。全選意圖只在初次初始化或使用者操作時更新，避免資料縮減後把局部選擇誤認成全選。狀態規則如下：

- 切頁返回仍保留所選車種，包括空選；年度等共用篩選暫時無結果時，仍顯示完整車種選項。
- 「重設共用篩選」只重設年度、縣市及 A1／A2，保留局部車種。
- 資料的車種類別更新時，原本全選會納入新車種；局部選擇只保留仍存在的類別，空選持續為空。
- 每個引用模組使用獨立的 `key_prefix`；保存範圍為同一工作階段。

### 小時折線圖與日期類型（功能三）

`render()` 使用 `time_day_group` 與 `saved_time_day_group` 保存「全部／平日／週末」，跨頁、空結果及重設共用條件後均保留。日期類型與車種一起作用於熱力圖和小時折線圖。平日為週一至週五，週末為週六、週日，不含國定假日及補班日判定。

`summarize_time_patterns(accidents, day_group="全部")` 回傳 `(heatmap, hourly, counts)`：

- 先沿用 `summarize_heatmap()` 的日期時間有效性與事故去重規則，再依星期篩選；未知日期不強行歸入平日或週末。未知的 `day_group` 會拋出 `ValueError`。
- `heatmap` 沿用原欄位，全部為 168 格、平日為 120 格、週末為 48 格，依週一至週日及 0–23 時排序。
- `hourly` 固定 24 列，欄位為 `hour`、`cases`、`hour_label`。每小時件數由同一份熱力圖按小時加總，保留零事故的小時。
- `counts` 字典的 `total_cases` 為日期類型篩選前的車種涉及事故；`all_valid_time_cases` 為其中所有有效日期時間事故；`valid_time_cases` 為目前日期類型採用件數；`other_day_cases` 為其他日期類型的有效件數；`excluded_time_cases` 為日期時間無效或缺漏。`total_cases = valid_time_cases + other_day_cases + excluded_time_cases`。

`build_hourly_chart(hourly)` 回傳 Altair 折線圖：X 為 0–23 時、Y 為事故總件數，附點位、時段及件數 tooltip；不換算每日平均。兩圖各自的明細表加總都須等於 `valid_time_cases`。原有 `summarize_heatmap()` 介面保留，仍回傳全部星期的 168 格與原本三個件數欄位。

操作、涵蓋期間解讀與驗證見 [D 說明](d_report.md)。三項核心功能皆已完成；地圖連動仍為選配。
