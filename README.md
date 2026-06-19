# 台股盤前晨報自動化

每天台灣時間早上 8 點由 GitHub Actions 執行：

```text
GitHub Actions 排程
  -> Python 抓資料
  -> OpenAI API 分析
  -> 生成 Markdown 報告
  -> Gmail SMTP 推送
```

## GitHub Secrets

到 GitHub repo 的 `Settings -> Secrets and variables -> Actions` 新增：

| 類型 | 名稱 | 說明 |
|---|---|---|
| Secret | `OPENAI_API_KEY` | OpenAI API key |
| Secret | `GMAIL_USER` | 發信 Gmail，例如 `your@gmail.com` |
| Secret | `GMAIL_APP_PASSWORD` | Gmail 兩步驟驗證產生的 App Password |
| Secret | `REPORT_RECIPIENT_EMAIL` | 收件 Gmail |
| Variable | `OPENAI_MODEL` | 可選，預設 `gpt-4.1` |

## Gmail App Password

Gmail 一般登入密碼不能直接用於 SMTP。請先開啟 Google 帳戶兩步驟驗證，再建立 App Password，放到 `GMAIL_APP_PASSWORD`。

## 本機測試

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# 編輯 .env 後執行
python src/daily_report.py
```

報告會同時保存到 `reports/`，並寄到 `REPORT_RECIPIENT_EMAIL`。
