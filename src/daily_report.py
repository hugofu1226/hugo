from __future__ import annotations

import os
import json
import smtplib
import textwrap
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import feedparser
import requests
import yfinance as yf
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from openai import OpenAI


TAIPEI_TZ = timezone(timedelta(hours=8))
REPORT_DIR = Path("reports")


@dataclass
class Quote:
    symbol: str
    name: str
    close: float | None
    pct_change: float | None
    volume: int | None
    source_time: str


def now_taipei() -> datetime:
    return datetime.now(TAIPEI_TZ)


def clean_html(value: str) -> str:
    return BeautifulSoup(value or "", "html.parser").get_text(" ", strip=True)


def fetch_yahoo_quotes(symbols: dict[str, str]) -> list[Quote]:
    quotes: list[Quote] = []
    for symbol, name in symbols.items():
        try:
            hist = yf.Ticker(symbol).history(period="5d", interval="1d", auto_adjust=False)
            hist = hist.dropna(subset=["Close"])
            if len(hist) < 2:
                raise ValueError("not enough history")
            last = hist.iloc[-1]
            prev = hist.iloc[-2]
            pct = (float(last["Close"]) / float(prev["Close"]) - 1) * 100
            source_time = str(hist.index[-1])
            quotes.append(
                Quote(
                    symbol=symbol,
                    name=name,
                    close=round(float(last["Close"]), 4),
                    pct_change=round(pct, 2),
                    volume=int(last.get("Volume", 0)) if "Volume" in last else None,
                    source_time=source_time,
                )
            )
        except Exception as exc:
            quotes.append(Quote(symbol, name, None, None, None, f"資料不足: {exc}"))
    return quotes


def fetch_twse_json(url: str) -> dict[str, Any] | None:
    try:
        resp = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        data = resp.json()
        if data.get("stat") not in (None, "OK"):
            return None
        return data
    except Exception:
        return None


def previous_taiwan_business_day(today: datetime) -> str:
    day = today.date() - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day.strftime("%Y%m%d")


def fetch_twse_market() -> dict[str, Any]:
    date = previous_taiwan_business_day(now_taipei())
    index_url = (
        "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"
        f"?date={date}&type=ALLBUT0999&response=json"
    )
    institution_url = (
        "https://www.twse.com.tw/rwd/zh/fund/BFI82U"
        f"?dayDate={date}&response=json"
    )
    t86_url = (
        "https://www.twse.com.tw/rwd/zh/fund/T86"
        f"?date={date}&selectType=ALL&response=json"
    )

    index_data = fetch_twse_json(index_url)
    institution_data = fetch_twse_json(institution_url)
    t86_data = fetch_twse_json(t86_url)

    market_indexes: list[dict[str, str]] = []
    if index_data:
        for table in index_data.get("tables", []):
            if "價格指數" not in table.get("title", ""):
                continue
            for row in table.get("data", []):
                if row[0] in {
                    "發行量加權股價指數",
                    "電子工業類指數",
                    "半導體類指數",
                    "電腦及週邊設備類指數",
                    "電子零組件類指數",
                    "通信網路類指數",
                    "食品類指數",
                    "建材營造類指數",
                    "塑膠類指數",
                }:
                    market_indexes.append(
                        {
                            "name": row[0],
                            "close": row[1],
                            "change": row[3],
                            "pct_change": row[4],
                        }
                    )

    institutions = []
    if institution_data:
        for row in institution_data.get("data", []):
            institutions.append(
                {
                    "name": row[0],
                    "buy": row[1],
                    "sell": row[2],
                    "net": row[3],
                }
            )

    stock_flows = []
    if t86_data:
        for row in t86_data.get("data", []):
            code = row[0].strip()
            if not code.isdigit() or len(code) != 4:
                continue
            try:
                total = int(row[18].replace(",", ""))
            except Exception:
                continue
            stock_flows.append({"code": code, "name": row[1].strip(), "net_shares": total})

    stock_flows.sort(key=lambda item: item["net_shares"], reverse=True)
    return {
        "date": date,
        "indexes": market_indexes,
        "institutions": institutions,
        "top_buys": stock_flows[:10],
        "top_sells": list(reversed(stock_flows[-10:])),
        "source": "TWSE rwd API",
    }


def fetch_news() -> list[dict[str, str]]:
    queries = [
        "AI semiconductor cloud EV defense Reuters Bloomberg",
        "China economy property technology consumer Reuters Bloomberg",
        "Taiwan semiconductor AI exchange rate financial policy MoneyDJ 鉅亨網",
        "台股 半導體 AI 法說會 股利 庫藏股 公開資訊觀測站",
    ]
    news: list[dict[str, str]] = []
    seen: set[str] = set()
    for query in queries:
        url = "https://news.google.com/rss/search?q=" + requests.utils.quote(
            f"{query} when:1d"
        )
        feed = feedparser.parse(url)
        for entry in feed.entries[:8]:
            title = clean_html(entry.get("title", ""))
            if not title or title in seen:
                continue
            seen.add(title)
            news.append(
                {
                    "title": title,
                    "link": entry.get("link", ""),
                    "published": entry.get("published", "資料不足"),
                    "source": entry.get("source", {}).get("title", "Google News RSS"),
                }
            )
            if len(news) >= 20:
                return news
    return news


def build_market_payload() -> dict[str, Any]:
    index_symbols = {
        "^GSPC": "S&P 500",
        "^IXIC": "Nasdaq Composite",
        "^DJI": "Dow Jones",
        "^RUT": "Russell 2000",
        "^SOX": "Philadelphia Semiconductor Index",
    }
    tech_symbols = {
        "NVDA": "Nvidia",
        "AMD": "AMD",
        "INTC": "Intel",
        "TSM": "TSMC ADR",
        "AAPL": "Apple",
        "MSFT": "Microsoft",
        "AMZN": "Amazon",
        "GOOGL": "Alphabet",
        "META": "Meta",
        "TSLA": "Tesla",
    }
    macro_symbols = {
        "^TNX": "US 10Y Treasury Yield",
        "^IRX": "US 13W Treasury Bill Yield Proxy",
        "^VIX": "VIX",
        "DX-Y.NYB": "DXY",
        "GC=F": "Gold Futures",
        "CL=F": "WTI Crude Futures",
    }
    return {
        "generated_at": now_taipei().isoformat(),
        "us_indexes": [quote.__dict__ for quote in fetch_yahoo_quotes(index_symbols)],
        "tech_stocks": [quote.__dict__ for quote in fetch_yahoo_quotes(tech_symbols)],
        "macro": [quote.__dict__ for quote in fetch_yahoo_quotes(macro_symbols)],
        "twse": fetch_twse_market(),
        "news": fetch_news(),
        "source_note": (
            "Market quotes: Yahoo Finance via yfinance. Taiwan market and institutional "
            "flows: TWSE official rwd API. News: Google News RSS query results; the model "
            "must mark unreliable or insufficient items as 資料不足."
        ),
    }


REPORT_INSTRUCTIONS = """
你是一位專業的台股研究員、量化分析師與產業分析師。
請根據輸入資料產出「台股盤前晨報」，使用繁體中文 Markdown。

硬性規則：
- 所有數據都要標示來源與資料時間。
- 僅能根據輸入資料分析；資料不足請明確寫「資料不足」，不要自行補數字。
- 避免引用論壇、PTT、社群媒體未證實消息。
- 對每個預測都要給出理由，不要寫成投資保證。

必須包含：
1. 美股盤後分析：S&P500、Nasdaq、Dow Jones、Russell 2000、SOX，表格欄位「指數、收盤、漲跌幅、評價」，並給 Risk-On/Neutral/Risk-Off。
2. 科技巨頭分析：Nvidia、AMD、Intel、TSMC ADR、Apple、Microsoft、Amazon、Alphabet、Meta、Tesla，表格欄位「公司、漲跌幅、重要消息、市場解讀」。
3. 總體經濟分析：美債、VIX、DXY、黃金、WTI、Fed/利率政策；給 1~5 星總經評級。
4. 最近24小時重要新聞前10則：標題、摘要、利多/利空、影響產業、影響個股。
5. 美股連動台股分析。
6. 台股財報/重大事件整理；資料不足則標示。
7. 法人與籌碼分析：外資、投信、自營商、合計、買超/賣超前10。
8. 台指期夜盤與今日開盤預估；若缺夜盤資料請標示資料不足。
9. 今日強勢族群前5。
10. 今日弱勢族群前5。
11. 今日重點關注股10檔。
12. 今日盤勢預測：偏多/中性/偏空、信心分數、開盤/盤中/收盤方向。
13. 最後三段話：【今日一句話結論】、【今日最值得關注族群】、【今日最值得關注股票】。
"""


def generate_report(payload: dict[str, Any]) -> str:
    client = OpenAI()
    model = os.getenv("OPENAI_MODEL", "gpt-4.1")
    response = client.responses.create(
        model=model,
        instructions=REPORT_INSTRUCTIONS,
        input=(
            "以下是今日可取得的市場資料，請產出完整晨報：\n\n"
            f"{json.dumps(payload, ensure_ascii=False, indent=2)}"
        ),
        max_output_tokens=8000,
    )
    return response.output_text


def save_report(report: str) -> Path:
    REPORT_DIR.mkdir(exist_ok=True)
    path = REPORT_DIR / f"taiwan-stock-morning-report-{now_taipei():%Y-%m-%d}.md"
    path.write_text(report, encoding="utf-8")
    return path


def send_email(subject: str, markdown_body: str, attachment_path: Path) -> None:
    sender = os.environ["GMAIL_USER"]
    password = os.environ["GMAIL_APP_PASSWORD"]
    recipient = os.environ["REPORT_RECIPIENT_EMAIL"]

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(markdown_body)

    msg.add_attachment(
        attachment_path.read_bytes(),
        maintype="text",
        subtype="markdown",
        filename=attachment_path.name,
    )

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(sender, password)
        smtp.send_message(msg)


def validate_env() -> None:
    required = [
        "OPENAI_API_KEY",
        "GMAIL_USER",
        "GMAIL_APP_PASSWORD",
        "REPORT_RECIPIENT_EMAIL",
    ]
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError("Missing required environment variables: " + ", ".join(missing))


def main() -> None:
    load_dotenv()
    validate_env()
    payload = build_market_payload()
    report = generate_report(payload)
    path = save_report(report)
    subject = f"台股盤前晨報 {now_taipei():%Y-%m-%d}"
    intro = textwrap.dedent(
        f"""
        以下為 {now_taipei():%Y-%m-%d %H:%M} 台灣時間自動產出的台股盤前晨報。

        {report}
        """
    ).strip()
    send_email(subject, intro, path)
    print(f"Report sent and saved to {path}")


if __name__ == "__main__":
    main()
