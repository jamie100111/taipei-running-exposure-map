# 台北市路跑路線環境暴露地圖（健康資訊管理專案）

本專案結合 **Mapbox GL JS 自訂中文街道底圖** 與 **LASS AirBox 高密度微型感測器**，比較台北市三條經典 ~5K 路跑路線在不同時段的 PM2.5 空品暴露與熱指數（Heat Index）風險。

## 專案架構

- `index.html`：前端互動式地圖網頁（可直接部署至 GitHub Pages）
- `data/exposure_data.json`：由資料管線產出之台北市感測器快照與三條路線每 100 公尺分段暴露 GeoJSON
- `skills/running-exposure-pipeline/SKILL.md`：資料處理 Skill 規範文件
- `skills/running-exposure-pipeline/run_pipeline.ps1`：自動化資料抓取、品質清洗、100m 切段、IDW 內插與熱指數計算腳本

## 更新真實資料（執行 Skill 管線）

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\skills\running-exposure-pipeline\run_pipeline.ps1
```

## 部署至 GitHub Pages

1. 在 GitHub 建立新 Repository（例如 `taipei-running-exposure-map`）。
2. 上傳本資料夾內的 `index.html`、`data/` 與 `skills/`。
3. 到 Repository 的 **Settings → Pages**，將 Source 設為 `Deploy from a branch`（`main` / root）。
4. **資安提醒**：公開部署前，建議至 Mapbox 後台為 `pk.` Access Token 設定 **URL restrictions**（僅允許你的 `https://<username>.github.io/*` 網域），避免金鑰額度被他人盜用。
