---
name: running-exposure-pipeline
description: 資料處理 Skill：將台北市路跑路線依每 100 公尺切段，串接 LASS AirBox 微型感測器並進行品質過濾與 IDW 空間內插，計算 PM2.5、熱指數（Heat Index）與綜合暴露分數後輸出標準化 GeoJSON/JSON。
---

# 台北市路跑路線環境暴露資料管線（Running Exposure Pipeline）

本 Skill 定義《健康資訊管理》專案「台北市路跑路線環境暴露地圖」的標準化資料處理流程，確保每次更新感測器快照或路線時，皆能以一致、可重現且具資料治理紀錄的方式產出前端視覺化資料。

## 輸入資料（Inputs）

1. **路線幾何（Mapbox Directions API - `walking` 模式）**
   - 透過路線關鍵點（Waypoints）取得沿真實街道與人行道之 GeoJSON LineString：
     - `city-landmark`：中正紀念堂－總統府／凱道－仁愛路市區線（約 5K）
     - `daan-park`：大安森林公園周邊綠帶線（約 5K）
     - `guting-riverside`：古亭河濱公園水岸線（約 5K）
2. **空氣品質微型感測器（LASS AirBox / IIS-NRL）**
   - 端點：`https://pm25.lass-net.org/data/last-all-airbox.json`
   - 空間範圍過濾：台北市核心範圍（`lat: 25.00..25.10`, `lon: 121.49..121.60`）

## 處理步驟（Pipeline Steps）

1. **資料品質過濾與治理紀錄（Data Governance & QC）**
   - 記錄原始感測器數量（`rawCount`）與清洗後數量（`cleanCount`），並統計剔除原因：
     - PM2.5（`s_d0`）：排除 `<= 0` 或 `> 300` μg/m³ 之異常值（若有效點不足 5 點則放寬下限至 `>= 0.5`）。
     - 溫度（`s_t0`）：排除 `< 5°C` 或 `> 45°C` 之離群值。
     - 相對濕度（`s_h0`）：排除 `<= 10%` 或 `>= 99.5%` 之飽和／故障讀值。
   - 獨立保留有效 PM2.5 點集與有效溫濕度點集，避免單一感測器單一欄位異常而浪費另一欄位的有效觀測。
2. **路線每 100 公尺切段（100m Segmentation）**
   - 使用 Haversine 球面距離計算路線總長，沿線性插值切成約 **100 公尺一段**，並記錄每段起訖里程（km）與中點座標。
3. **空間內插（IDW, Inverse Distance Weighting）**
   - 以每段中點為中心，取距離最近的 `K = 5` 個有效感測器，使用權重 $w_i = 1 / d_i^2$ 計算該路段的估算 `pm25`、`temp` 與 `rh`。
4. **熱指數計算（Heat Index, NWS / Rothfusz）**
   - 當估算氣溫 $T \ge 27^\circ\text{C}$ 且濕度 $RH \ge 40\%$ 時套用美國國家氣象局（NWS）Rothfusz 回歸公式；其餘情況採用 Steadman 體感近似公式，輸出攝氏熱指數（°C）。
5. **三時段情境與綜合暴露分數**
   - 產出 `06:00 晨跑`、`12:00 午跑`、`18:00 夜跑尖峰` 三時段資料，並計算 0–100 分綜合暴露風險指標（PM2.5 與熱指數標準化加權），於 `metadata.scenarioNote` 明確揭露為基於即時快照之日變化情境模擬。

## 輸出（Output）

- `data/exposure_data.json`：包含 `metadata`（快照時間、治理統計、情境說明）、`sensors`（清洗後台北市感測器 GeoJSON 點位）與 `routes`（3 條路線摘要統計與每 100m 分段 GeoJSON Features）。

## 執行方式

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\skills\running-exposure-pipeline\run_pipeline.ps1
```
