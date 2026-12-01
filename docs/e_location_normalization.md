# E 進階地點正規化交接

這版由 A 在五年完整事故表補上警方位置類型及專供 E 的分組欄位。`location` 與 `location_raw`、案件 ID、所有既有統計欄位保留；合併只發生在熱點摘要，每個案件仍有一列。

## 取得與使用

下載[初版 v2 完整資料包](https://github.com/Cammie0621/Traffic-Accident/releases/tag/data-2021-2025-v2)，將包內 `data/processed` 放入專案。要取得本文所列的新版分組結果，請依[重跑與追溯](#重跑與追溯)使用本分支的程式和 Git 裡的核對清單重跑。Git 的 `data/samples` 已含新版分組，可供畫面開發。正式分析使用完整資料。舊 v1 完整檔需先補欄，方式見下方重跑說明。

```python
from utils.location_normalization import summarize_hotspots

# filtered_accidents 已套用年度、縣市、類別、適用時段及車種條件，
# 尚未因地圖座標條件而排除案件，而且每個 accident_id 只有一列。
table, scope = summarize_hotspots(filtered_accidents, top_n=20)
# table: city, hotspot_key, hotspot_label, hotspot_kind,
#        accidents, deaths, injuries, position_type（如輸入含警方大類）
# scope: total_cases, located_text_cases, missing_location_cases,
#        shown_cases, outside_top_n_cases
```

函式遇到重複案件 ID 會停止，避免傷亡被重複加總。排序依事故數、死亡數、受傷數降冪，再以縣市、顯示文字和鍵固定順序。缺地點不進排行；榜外及缺地點案件仍計入總數。有地點但無有效座標者照常納入表格。

輸入包含 `position_type_raw` 時，摘要會提供 `position_type`。E 表格可顯示為「警方位置大類」，用來區分同縣市、同地點文字和同熱點類型的不同分組。同一分組含多種警方大類時顯示「多種分類」。

## 分組規則

| 類型 | 規則及分組範圍 | `hotspot_rule` |
| --- | --- | --- |
| 已確認交叉路口 | 警方大類為交叉／交岔路口；兩側均能完整解析縣市、行政區、路名、段、巷、弄；與有來源證據的核對清單精確吻合，才排序道路並合併反序。兩側區名不互相推補。 | `verified_intersection` |
| 未核對或無法解析的交叉路口 | 保留 A 原有 `location` 的順序與內容，連同警方位置類型形成備援鍵；標待覆核。斜線與座標不能單獨證明是同一路口。 | `unverified_intersection`／`unparsed_intersection` |
| 兩側完整且同一路名 | 顯示一次；警方分類為路口時標「路口未指明」，與已確認路口分開。同一完整道路的路段文字可與重複寫法共用鍵，保留警方大類。 | `same_road_unspecified`／`same_road_display`／`exact_road` |
| 兩側相同但未附完整行政區的路名 | 只精簡顯示，保留原文字作鍵，不推補行政區；若是路口同樣標「路口未指明」，標待覆核。 | `same_road_unqualified` |
| 路段、門牌與相對位置 | 可明確辨識的完整道路統一段巷弄數字；其他保留原文字。門牌、前、對面、方向與距離不刪除，故不會合併成整條路。 | `exact_road`／`text_fallback` |
| 國道、臺線及交流道的單一明確里程 | `68公里900公尺`、`68.9公里`、`68K+900`、`68.9K` 統一為 `68.9K`；須有明確國道或臺線編號。保留其餘路線、方向、主線、匝道及出入口文字；不同警方大類仍分開。多里程、超出 0–999 的公尺尾數、無法明確解析者保留原文。 | `highway_mileage`／`text_fallback` |
| 同案警方位置大類或子類衝突 | 保留事故及順位 1 原值，停用進階合併、標待覆核。 | `position_type_conflict` |
| 缺少地點文字 | 鍵為空字串，另計缺地點件數，不進 Top N。 | `missing` |

進階解析會處理全形字元、臺字、明確的段／巷／弄數字。例如 `四段` 與 `4段` 可在已確定規則中一致；不改道路名稱中的 `三民路`、`八德路`，也不猜 `一二段`、`一百一巷` 等有歧義的寫法。未通過規則者以原 `location` 回退，避免清除細節後誤併。

## 證據與目前涵蓋範圍

核對清單位於 `data/reference/verified_intersections.json`。已發布的初版 v2 收錄臺北市大安區「忠孝東路4段／敦化南路1段」1 處，依[消防署案例記載](https://www.nfa.gov.tw/pro/index.php?article_id=17739&code=list&flag=detail&ids=114)及[臺北市交通警察大隊路口記載](https://td.police.gov.taipei/cp.aspx?n=6FEDE1F9DBFD656E)核對實際交會關係；不是把所有有斜線的地點自動視為路口。

本 PR 的核對清單另加入臺南永康「中華路／中正南路」及臺北大同「鄭州路／西寧北路」。下列統計使用本 PR 的規則重跑，已發布的初版 v2 仍保留原分組結果。

新增清單項目須有可回查的來源、完整縣市行政區與兩條道路，並逐項核對段巷弄。沒有證據時保持未核對，不能只把 `verified` 改成 true 來擴大合併。metadata 記錄 `hotspot-v1`、清單 SHA256 及已核對路口數；資料包附同版清單。規則或清單改動後須重跑產出，不能直接混用不同版本的鍵。

五年共 1,309,477 案，產生 653,981 組。796,400 案命中待覆核規則；此旗標表示分組仍有歧義，不能直接用來排除事故。其餘案件也不代表地址或經緯度已被逐案驗證。

| 實際採用規則 | 事故件數 |
| --- | ---: |
| 原文字備援 `text_fallback` | 530,677 |
| 可解析但未核對路口 `unverified_intersection` | 420,443 |
| 無法完整解析路口 `unparsed_intersection` | 216,317 |
| 同路名、路口未指明 `same_road_unspecified` | 113,790 |
| 明確里程 `highway_mileage` | 15,161 |
| 完整道路 `exact_road` | 6,859 |
| 同路名顯示一次 `same_road_display` | 5,532 |
| 有依據的路口 `verified_intersection` | 698 |

完整資料沒有缺地點或位置分類衝突，程式仍保留兩類處理規則。規則件數表示套用範圍，並非有多少不同地點被合併。

## 忠孝／敦化實例

原 `location` 的兩種純路名寫法共 269 件：正序 175、反序 94。警方分類為交叉路口的 164＋93＝257 件合成一個已確認路口；另外 11 件路段及 1 件其他保留各自類型和原文字，不併入路口。

五年另有 11 件警方分類為交叉路口、且同一完整道路僅多明確「口」字的寫法，也符合該路口規則。因此完整新版同一個已確認路口摘要是 **268 件**；257 是限定上述兩種純路名寫法的核對結果，兩者範圍不同。

## 重跑與追溯

首次從 v1 補欄，保留五份原始 ZIP 於 `data/raw`，使用：

```bash
python scripts/enrich_locations.py
```

程式核對原 ZIP SHA256，依來源檔與紀錄序號回查所有當事者的位置大類／子類，確認各案的順位 1 與原地點相符，再補欄。舊事故欄位逐欄比對成功才寫出；當事者與日曆原檔保留，固定樣本沿用相同事故及順序。

已用 v2 且只更新核對清單時，同指令可直接沿用已有警方分類，不重讀 CSV；若要重新核對原始來源，加入 `--refresh-source`。可用 `--output-dir`、`--output-sample-dir` 指定獨立輸出。重建全部原始資料仍用 `python scripts/preprocess.py --years 2021 2022 2023 2024 2025`，版本為 `annual-a-v5`。

原始地點保留在 `location_raw`；原事故與警方分類可依 `source_file`、`source_record` 回查。核對規則與證據由 `hotspot_rule`、`hotspot_evidence_id` 追溯。

## 與地圖的關係

本版完成地點分組規則與資料交接，E 的表格與地圖畫面仍由 E 接入。建議標示「依警方位置類型及保守地點規則彙整；僅有核對依據的反序路口合併，包含有地點但未能在地圖定位的事故」，並呈現 `scope` 涵蓋件數。

這次沒有修正經緯度。`coordinate_valid` 仍是經度 118–124、緯度 20–27 的粗範圍檢查，不能證明座標與地址相符。地圖若另外排除錯位座標，其他適用圖表與文字表格仍保留該事故。
