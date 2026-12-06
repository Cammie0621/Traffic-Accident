# 六都事故地點分組

2021–2025 年六都 A1／A2 事故優先依警方原始地點分組。原文無法辨識道路或路口時，才使用座標配對。地圖頁直接讀取 `hotspot_key` 和 `hotspot_label` 產生排行。事故表保留 `location_raw`、警方位置大類、座標、案件 ID 與每案傷亡供回查。

## 分組規則

| 情況 | 分組與顯示 |
| --- | --- |
| 路段 | 警方填路段時，靠近路口的事故也歸到路段。依原始行政區及完整路名合併計數，保留段、巷、弄。不同區出現相同路名時，顯示區名以便區分。 |
| 有多條候選道路 | 原文能指認道路時先採用原始路名。警方列路段且原文列出多條路時，在原文的候選道路內比對。需依座標決定時，優先採可辨識的官方道路中心線，再選最近的道路。 |
| 交叉路口 | 原文可辨識多條道路時，依原文以固定順序顯示，`與` 和 ` / ` 都用來分隔路名。附近有道路組合完全相符的路口時，可共用該路口的分組鍵。 |
| 路口與原文不一致 | 使用原文的地點。原文有多段地點描述時，座標候選路口須與各段描述相符，才以距離選擇。 |
| 警方填路口，原文只辨識到一條道路 | 顯示原文可辨識的路名，重複路名顯示一次，保留警方的路口分類。 |
| 原文省略路名或找不到附近道路 | 唯一能判斷省略的路名時補齊，例如 `長和路四段與256巷口` 形成 `長和路4段 / 長和路4段256巷`。初始 25 公尺內找不到道路或路口時搜尋道路至 50 公尺。仍無相符道路時按原文分組。 |
| 國道與里程 | 同一國道在選定縣市合成一組。高雄市原文記載的國道 1 號交流道即使里程超過主線終點，仍歸入國道 1 號。逐案保留可解析的里程，例如 `33.4K` 顯示為 `33 公里 400 公尺`。一般道路的 `前0.0公尺` 從顯示文字移除。 |
| 座標無效，原文無法辨識道路或路口 | 依原始地點文字分組，沿用地點顯示格式。 |

`hotspot_rule` 記錄警方原文、座標、官方道路中心線或最近候選等分組依據。原文與座標均不足以分組時，在 `hotspot_review_reason` 記錄原因。待核對案件仍計入事故總數。

## 重跑與追溯

將臺灣道路 PBF 放入 `data/processed/road-network`。這次使用 2026-01-01 的 `taiwan-260101.osm.pbf`。路網資料 © OpenStreetMap contributors。 [臺灣路網下載](https://download.geofabrik.de/asia/taiwan.html) · [OpenStreetMap 授權與署名](https://www.openstreetmap.org/copyright)

從專案根目錄的 CMD 更新現有完整資料與開發樣本。

```cmd
python scripts\enrich_locations.py --osm data\processed\road-network\taiwan-260101.osm.pbf
```

本次另使用臺中市 114 年度道路中心線。轉成 WGS84 GeoJSON `FeatureCollection` 後，以 `--official-roads` 傳入。每條線的 `name` 使用 `R2B`、`R2D`、`R2E` 組成道路全名，`district` 使用 `臺中市` 加 `R2C`。從 TWD97 TM2 121 分帶轉為 WGS84 時保留線形，排除自行車專用道與缺少道路名稱或行政區的資料。其餘區域依警方原文及路網候選判定。 [臺中市 114 年道路圖](https://data.gov.tw/dataset/177459)

```cmd
python scripts\enrich_locations.py --osm data\processed\road-network\taiwan-260101.osm.pbf --official-roads data\processed\road-network\taichung-114-roads.geojson
```

既有事故表提供警方分類時直接沿用。需要回查來源時，將原始年度 ZIP 放入 `data/raw`，加入 `--refresh-source`，程式會核對原始檔校驗值、案件 ID 和記錄位置。可用 `--output-dir`、`--output-sample-dir` 分開寫出結果。從 ZIP 重建時，`scripts/preprocess.py` 接受同樣的路網參數。

正式及樣本的 `metadata.json` 記錄分組版本 `hotspot-spatial-v4`、圖資 SHA-256、配對距離及涵蓋件數。指定年期的資料仍使用同一次路網快照，距離或原文配對只表示程式採用的分組依據。

## 地點排行

`summarize_hotspots(filtered_accidents, top_n=20)` 在共用篩選後以事故 ID 計數，同一國道跨縣市合併。表格顯示縣市、地點、事故件數與傷亡人數。榜外是已分組但未進入顯示名次的件數，與待核對及缺少地點分開計數。地圖繪圖條件獨立於排行篩選。
