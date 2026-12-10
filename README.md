# 學測英文訂正本｜Smart GSAT Vocab

拍照上傳學測英文訂正筆記，自動抓出手寫標記的單字與片語，補齊大考中心 Level 1～6 分級策略、熟詞僻義、詞性家族、易混淆字與作文萬用句型，並支援 SM-2 間隔重複複習、弱點統計與考前 A4 急救精華單。

## 本機啟動

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

- 電腦開啟：`http://127.0.0.1:8000`
- 手機（同一個 Wi-Fi）：開啟畫面右上角「手機連線」顯示的區網網址
- 管理模式：點擊右上角「管理」或開啟 `/admin`，可管理全站安全鎖、API 金鑰、批次清理資料，以及一鍵下載／還原 `.zip` 完整備份。

## 換電腦搬家

1. 在舊電腦打開 `/admin` → 點擊 **「下載完整備份 (.zip)」**（包含資料庫與所有訂正照片）。
2. 在新電腦安裝 Python 3.12 並複製專案檔案（不需複製 `.venv/`），啟動伺服器後打開 `/admin` 上傳該 `.zip` 檔即可無痛還原。

## 雲端部署（讓手機出門也能隨時使用）

本專案已附帶 `Dockerfile`，可部署到支援 **持久化磁碟（Persistent Volume）** 的雲端平台（如 **Zeabur / Railway / Fly.io**）：

1. 將專案推送至 GitHub（`.env` 與 `data/` 已透過 `.gitignore` 排除，不會外洩金鑰）。
2. 在雲端平台新增服務並掛載持久化磁碟到 **`/app/data`**（確保重啟後資料庫與照片保留）。
3. 設定環境變數：
   - `GEMINI_API_KEY`：你的 Gemini API Key
   - `ADMIN_PASSWORD`：管理模式密碼（強烈建議設定）
   - `SITE_LOCK_ENABLED=true` 與 `SITE_PASSCODE=你的網站密碼`（防止外人進入消耗額度）
4. 部署完成取得 `https://` 網址後，可在手機瀏覽器點選「加入主畫面」當成 App 使用；若有舊資料，進入 `/admin` 上傳本機匯出的 `.zip` 備份即可同步。

## 執行測試

```powershell
pytest -v
```
