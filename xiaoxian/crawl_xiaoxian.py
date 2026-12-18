"""Save Xiaoxian county NDRC housing-price filings.

The host does not complete TLS from this machine. List pages and notice HTML
come through the public reader. The unit prices are in the notice HTML.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CATALOG = ROOT / "xiaoxian_catalog.jsonl"
STATUS = ROOT / "xiaoxian_status.json"
HTML = Path(r"E:\qu\q\econ\house-prices\xiaoxian")
BASE = "https://www.ahxx.gov.cn"
PAUSE = 2.0


def jina(url: str) -> bytes:
    global PAUSE
    target = "https://r.jina.ai/" + url
    delay = 20.0
    last = None
    for _ in range(6):
        req = urllib.request.Request(
            target,
            headers={"User-Agent": "Mozilla/5.0", "X-Return-Format": "html"},
        )
        try:
            with urllib.request.urlopen(req, timeout=70) as response:
                raw = response.read()
            text = raw.decode("utf-8", "replace")
            if any(k in text for k in ("CloudWAF", "网站防火墙", "Your IP is not allowed", "403 Forbidden")):
                raise RuntimeError("waf")
            return raw
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code == 429:
                PAUSE = min(PAUSE + 1.0, 8.0)
            if exc.code not in (408, 422, 429, 500, 502, 503, 504):
                raise
        except Exception as exc:
            last = exc
            if "waf" in str(exc):
                raise
        time.sleep(delay)
        delay = min(delay * 1.5, 90)
    raise RuntimeError(f"{url} {last}")


def save(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)


def list_url(page: int) -> str:
    return (
        "https://www.ahxx.gov.cn/public/column/23"
        f"?catId=60778011&action=list&type=4&pageIndex={page}"
    )


def notices(raw: bytes) -> list[tuple[str, str, str, str]]:
    text = raw.decode("utf-8", "replace")
    found = re.findall(
        r'href="(/public/23/(\d+)\.html)" class="title" target="_blank" title="([^"]*)"'
        r'[\s\S]{0,500}?<span class="date">(\d{4}-\d{2}-\d{2})</span>',
        text,
    )
    rows = []
    seen = set()
    for href, doc_id, title, day in found:
        if doc_id in seen:
            continue
        seen.add(doc_id)
        rows.append((doc_id, BASE + href, title, day))
    return rows


def write_status(**kwargs) -> None:
    STATUS.write_text(json.dumps(kwargs, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    HTML.mkdir(parents=True, exist_ok=True)
    articles: dict[str, tuple[str, str, str]] = {}
    seen_ids: set[str] = set()
    pages = 0
    for page in range(1, 12):
        raw = jina(list_url(page))
        rows = notices(raw)
        fresh = [row for row in rows if row[0] not in seen_ids]
        filings = [row for row in fresh if "备案" in row[2]]
        print(
            f"page {page} bytes {len(raw)} links {len(rows)} fresh {len(fresh)} filings {len(filings)}",
            flush=True,
        )
        if not fresh:
            break
        save(HTML / f"index_{page}.html", raw)
        for doc_id, url, title, day in filings:
            articles[doc_id] = (url, title, day)
        seen_ids.update(row[0] for row in fresh)
        pages = page
        write_status(city="萧县", phase="index", pages=pages, articles=len(articles))
        time.sleep(PAUSE)

    saved = 0
    done_ids = set()
    if CATALOG.exists():
        for line in CATALOG.read_text(encoding="utf-8").splitlines():
            if line.strip():
                done_ids.add(json.loads(line)["id"])
    with CATALOG.open("a", encoding="utf-8") as catalog:
        for doc_id, (url, title, day) in articles.items():
            if doc_id in done_ids:
                saved += 1
                continue
            page_path = HTML / f"{doc_id}.html"
            if not page_path.exists() or page_path.stat().st_size < 800:
                raw = jina(url)
                save(page_path, raw)
                time.sleep(PAUSE)
            else:
                raw = page_path.read_bytes()
            text = raw.decode("utf-8", "replace")
            if saved == 0 and text.count("单价") == 0 and text.count("房号") == 0:
                raise RuntimeError(f"{url} has no unit-price table")
            catalog.write(
                json.dumps(
                    {
                        "city": "萧县",
                        "id": doc_id,
                        "title": title,
                        "date": day,
                        "url": url,
                        "html_bytes": len(raw),
                        "unit_price_mentions": text.count("单价"),
                        "room_mentions": text.count("房号"),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            catalog.flush()
            saved += 1
            if saved % 10 == 0:
                print(f"saved {saved}/{len(articles)} {day} {title}", flush=True)
                write_status(city="萧县", phase="articles", pages=pages, articles=len(articles), saved=saved)
    write_status(city="萧县", phase="done", pages=pages, articles=len(articles), saved=saved)
    print("done", pages, len(articles), saved, flush=True)


if __name__ == "__main__":
    main()
