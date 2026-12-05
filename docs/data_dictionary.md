# 六都事故資料字典

本版處理 2021–2025 五年六都 A1／A2 傷亡事故，欄位介面沿用既有規格。事故表每案一列；當事者表每筆來源當事者紀錄一列，包含需要另外辨識的非人紀錄。兩表使用衍生 accident_id 連接。

資料來源為[2021 年資料](https://data.gov.tw/dataset/158865)、[2022 年資料](https://data.gov.tw/dataset/161199)、[2023 年資料](https://data.gov.tw/dataset/167905)、[2024 年資料](https://data.gov.tw/dataset/172969)、[2025 年資料](https://data.gov.tw/dataset/177136)。2021–2024 年各 CSV 有 51 欄，2025 年有 52 欄；五年均具備使用的 21 個必要欄位（含事故位置大類與子類）。2025 新增的共享經濟／外送平台欄位不影響目前圖表，原始 ZIP 與 CSV 不改寫。

## 事故表

檔案為 data/processed/accidents.parquet，共 1,309,477 列，分年度筆數見清理紀錄。accident_id 唯一。傷亡、事故數、時間、地圖及主要肇因以這張表為基礎。

| 欄位 | 儲存型別 | 定義 |
| --- | --- | --- |
| `accident_id` | `string` | 衍生案件 ID；日期、時間、類別、警局、地點、座標的 SHA256 前 32 碼加分案序號。僅一筆順位 1 的候選鍵不受列順序影響；同鍵多案採驗證後的來源順位重啟。不是官方案件編號。 |
| `year` | `int16` | 西元年度，例如 2025；用於全站年度篩選。 |
| `city` | `category` | 標準六都名稱，使用臺字；地點優先，缺少地點縣市時才採警局對應。 |
| `accident_type` | `category` | A1：造成人員當場或在 24 小時內死亡；A2：造成人員受傷，或超過 24 小時後死亡。定義見[官方資料集說明](https://data.gov.tw/dataset/177136)。 |
| `deaths` | `int16` | 全案死亡人數，每案計一次。 |
| `injuries` | `int16` | 全案受傷人數，每案計一次。 |
| `date` | `datetime64[ns]` | 來源日期解析後的日期，保留臺灣本地日曆；無效為 NaT。 |
| `datetime` | `datetime64[ns]` | 來源本地日期時間，未轉換 UTC；日期或時間無效為 NaT。 |
| `month` | `Int8` | 有效日期的月份，1–12；無效可空。 |
| `weekday` | `Int8` | 有效日期的星期，0＝週一、6＝週日；無效可空。 |
| `hour` | `Int8` | 有效來源時間的小時，0–23；無效可空。 |
| `date_valid` | `bool` | 日期可解析且年度符合來源。 |
| `time_valid` | `bool` | 時間可解析；00:00:00 保留為有效午夜。 |
| `datetime_valid` | `bool` | 日期與時間皆可解析。 |
| `location` | `string` | 地點文字統一臺字、連續空白及斜線兩側空白；保留縣市、區名等地址內容與路口兩側原有順序，不推定為同一精確事故點。 |
| `location_raw` | `string` | 原始地點文字；供追溯。 |
| `position_type_raw` | `category` | 警方「事故位置大類別名稱」原值，如交叉路口、路段、交流道、其他；取來源順位 1，不由斜線或座標推測。 |
| `position_subtype_raw` | `category` | 警方「事故位置子類別名稱」原值。 |
| `position_type_conflict` | `bool` | 同案任一當事者的上述大類或子類不一致；保留原案並停用進階合併。 |
| `location_district` | `string`／`category` | 可從完整地點明確讀取的行政區；未能明確取得為空字串，不推補另一側區名。 |
| `hotspot_kind` | `category` | 分組類型：`intersection_confirmed`、`intersection_unverified`、`intersection_unspecified`、`road_segment`、`interchange`、`highway`、`other`、`unknown`、`type_conflict` 或 `missing`。 |
| `hotspot_key` | `string` | `hotspot-v1:` 加分組內容的 SHA256；含縣市、位置類型及足以保留位置差異的內容。缺地點為空字串。只供摘要分組，不能取代 `accident_id`。 |
| `hotspot_label` | `string` | 熱點表格顯示文字；正規化只改此顯示與分組鍵，既有 `location`、`location_raw` 均保留。 |
| `hotspot_rule` | `category` | 實際採用的規則代碼，見[進階正規化交接](e_location_normalization.md)。 |
| `hotspot_review_required` | `bool` | 命中未核對路口、路口未指明、分類衝突等待覆核規則；不代表整案應被刪除，也不代表 False 已通過座標驗證。 |
| `hotspot_evidence_id` | `category` | 已確認實際交會路口的證據清單 ID；其餘為空字串。清單與 SHA256 由版本及 metadata 追溯。 |
| `longitude` | `float64` | 解析後經度；不因無效座標刪除整案。 |
| `latitude` | `float64` | 解析後緯度。 |
| `coordinate_valid` | `bool` | 經度 118–124、緯度 20–27 的粗略臺灣範圍檢查；True 僅表示通過此範圍檢查，不保證座標與地址相符。 |
| `longitude_raw` | `string` | 來源經度字串。 |
| `latitude_raw` | `string` | 來源緯度字串。 |
| `date_raw` | `string` | 來源發生日期字串。 |
| `time_raw` | `string` | 來源發生時間字串，保留前導零。 |
| `police_unit` | `category` | 來源處理單位名稱警局層。 |
| `city_method` | `category` | location＝地點文字；police_fallback＝由警局名稱補判。 |
| `city_conflict` | `bool` | 地點與警局皆可對應縣市、但兩者不一致時為真；保留地點判定並明示。 |
| `main_cause` | `category` | 警方研判主要肇因大類；未填顯示未知／未填。 |
| `main_cause_detail` | `category` | 警方研判主要肇因子類；供 F 自行決定排行層級。 |
| `source_file` | `category` | 年度／ZIP 內原始 CSV 名稱。 |
| `source_record` | `int32` | CSV 資料紀錄的 1 起始序號，不含標題；不是物理文字行號。 |
| `participant_records` | `int16` | 此案原始當事者紀錄列數，包含明確非人紀錄。 |
| `person_records` | `int16` | 此案排除明確非人後的人的紀錄列數，包含未查獲者；是人次而非獨立個人數。 |
| `same_key_multiple_cases` | `bool` | 同一組時間地點等欄位有多次來源順位 1，經分組驗證後保留為多案。 |

## E 熱點表格的地點分組規則

完整資料與開發樣本已包含進階正規化欄位。E 以 `city`＋`hotspot_key` 分組，顯示 `hotspot_label` 與 `hotspot_kind`。輸入包含 `position_type_raw` 時，摘要會回傳 `position_type`，可顯示為「警方位置大類」。事故及傷亡依 `accident_id` 每案計一次。使用方式、規則代碼和真實範例見[進階正規化交接](e_location_normalization.md)。舊 `city`＋`location` 口徑仍可作為原始文字對照，不能稱為已完成進階分組。

規則為「先保留地點類型，再合併能確認是同一處的寫法」。警方分類為交叉路口、兩側完整道路均有相同縣市和行政區，且道路組合在有來源依據的核對清單內，才合併反序路口。段、巷、弄保留；未核對、缺行政區或無法明確解析者保留原文字順序，不因含斜線而推定為路口。

同一路名重複可在顯示時寫一次；若警方分類為交叉路口則標為「路口未指明」，與已確認路口分開。路段、門牌、前／對面／距離保留；國道或臺線明確的單一里程寫法可統一，方向、主線、匝道及出入口仍分開。

地圖與表格先套用相同的年度、縣市、事故類別及適用時段、車種等非座標條件。有地點文字但無法在地圖定位的案件照常納入文字排行；不可先套座標篩選再計算文字表格，也不可對當事者連接後重複的全案傷亡加總。

缺地點文字另計件數，不進 Top N。Top N 只限制顯示，榜外與缺地點案件仍保留於適用事故總數。`summarize_hotspots` 同時提供總件數、有地點件數、缺地點件數、顯示件數與榜外件數，並在事故 ID 重複時停止。

完整資料已使用收錄 3 處已核對路口的清單完成分組。未核對的路口保留原文字順序，並標示待覆核。畫面應說明「依警方位置類型及保守地點規則彙整，僅有核對依據的反序路口合併；包含有地點但未能在地圖定位的事故」。

原始事故、當事者、案件 ID、傷亡與座標不因本分組刪除或更改。`coordinate_valid` 仍只做粗範圍檢查，不保證座標與地址相符；座標品質的空間驗證須另行處理。

## 當事者紀錄表

檔案為 data/processed/participants.parquet，共 2,953,984 列，分年度筆數見清理紀錄。participant_id 唯一；accident_id 對應事故表。計算人的紀錄人次時須篩 is_person；年齡分析再篩 age_valid。

| 欄位 | 儲存型別 | 定義 |
| --- | --- | --- |
| `participant_id` | `string` | 衍生案件 ID 加該案來源紀錄順序；唯一，不能用當事者順位直接替代。 |
| `accident_id` | `string` | 衍生案件 ID；日期、時間、類別、警局、地點、座標的 SHA256 前 32 碼加分案序號。僅一筆順位 1 的候選鍵不受列順序影響；同鍵多案採驗證後的來源順位重啟。不是官方案件編號。 |
| `participant_order` | `int16` | 來源當事者順位；可能重複，不作唯一鍵，也不等於法律責任。 |
| `vehicle_type` | `category` | 分析分類：小客車與小貨車的兼用描述名稱各自統一為其大類；原始人類別依子類區分行人、乘客等；無車種的非人紀錄另標記；有車種的無人車保留原車種，人的年齡分析仍排除。 |
| `vehicle_type_raw` | `category` | 來源車種大類原值。 |
| `vehicle_subtype_raw` | `category` | 來源車種子類原值。 |
| `age_raw` | `category` | 來源年齡字串，包含負值與可疑值，不改寫原始值。 |
| `age` | `Int16` | 符合本專案年齡規則的整數；其餘為缺值。 |
| `age_valid` | `bool` | 可辨識人的紀錄、年齡為可解析的 0–120 整數；排除肇逃尚未查獲及明確非人紀錄。120 是專案門檻，不是官方代碼定義。 |
| `age_invalid_reason` | `category` | valid、non_person、unidentified_person、missing、not_numeric、negative、not_integer、over_120。 |
| `age_review_required` | `bool` | 年齡可用，但為 0 或 100 歲以上；原值保留，圖表提供排除選項。 |
| `is_person` | `bool` | 排除原始屬性明示無或物（動物、堆置物）及無人駕駛自動車；未查獲者仍保留於人的紀錄，但不進入年齡圖。 |
| `sex_raw` | `category` | 來源當事者屬性別文字，亦包含非人、未查獲等來源狀態。 |
| `action_type_raw` | `category` | 來源當事者行動狀態大類。 |
| `action_detail_raw` | `category` | 來源當事者行動狀態子類。 |
| `ordinal_repeated` | `bool` | 同一衍生案件中，來源順位重複；不因此刪除不同當事者。 |
| `source_file` | `category` | 年度／ZIP 內原始 CSV 名稱。 |
| `source_record` | `int32` | CSV 資料紀錄的 1 起始序號，不含標題；不是物理文字行號。 |

## 年齡與車種共用規則

年齡圖與 F 的年齡箱型圖都應使用 age 及 age_valid，不再自行套第二套清理規則。0 歲不直接當缺值；對非人紀錄、肇逃未查獲及年齡無效者保留原始資料與原因。0 歲及 100 歲以上另標待覆核。若圖表排除待覆核值，必須同步更新有效樣本數。

vehicle_type 保留原始分類意義；「小貨車(含客、貨兩用)」與「小貨車」統一顯示為小貨車，五年共有 66,810 筆紀錄套用此名稱規則，原始值仍保留在 vehicle_type_raw。乘客不推定為機車或汽車乘客；不同車種各自涉及的事故可能重疊，不能直接相加。車種條件由符合車種的紀錄取得事故 ID，回事故表去重計案；人的年齡圖則只取所選車種的當事者。

## 涵蓋期間與品質資料

coverage.parquet 及 metadata.json 的 coverage 提供月份起訖、calendar_days、covered_calendar_days、A1 年度檔及 A2 月份檔是否存在、全國來源實際出現日期數。完整月份的日平均分母取涵蓋日曆，不只計算所選城市有事故的日期；缺來源月份不可補成零事故。

metadata.json 記錄來源頁面、ZIP SHA256、資料範圍、筆數與版本。data_quality.json 記錄說明列、年齡排除原因、時間與座標品質、同鍵分案及順位重複案例。

data/samples 中是保留整案所有當事者的固定開發小樣本，與正式表同欄位，不能用於正式結論。CSV 來源欄位名稱與意義以來源頁面及保留的 raw 欄位核對。

2021 年 A1 的部分列未按順位排列；唯一含一筆順位 1 的候選案件在共同欄位驗證後合併，保留每筆來源位置。事故表的 source_record 指向順位 1 的原始紀錄，participant_id 的序號則依原始列順序，不等於當事者順位。
