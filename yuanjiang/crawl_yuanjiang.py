"""Save Yuanjiang NDRC housing-price filings.

Filings sit in three columns on the same host. The host does not complete
TLS from this machine, so list pages, notices, and attachments come through
the public reader. Attachment bytes are the reader's text. Files stay on E:.
"""

import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
HTML = Path(r"E:\qu\q\econ\house-prices\yuanjiang")
CATALOG = Path(r"E:\qu\q\econ\house-prices\yuanjiang_catalog.jsonl")
STATUS = Path(r"E:\qu\q\econ\house-prices\yuanjiang_status.json")
LISTS = [
    "http://www.yuanjiang.gov.cn/20399/index.htm",
    "http://www.yuanjiang.gov.cn/20763/index.htm",
    "http://www.yuanjiang.gov.cn/22482/22483/index.htm",
]
PAUSE = 2.0


def jina(url: str, html: bool = True) -> bytes:
    global PAUSE
    target = "https://r.jina.ai/" + url
    delay = 20.0
    last = None
    headers = {"User-Agent": "Mozilla/5.0"}
    if html:
        headers["X-Return-Format"] = "html"
    for _ in range(6):
        req = urllib.request.Request(target, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=90) as response:
                raw = response.read()
            text = raw.decode("utf-8", "replace")
            if any(k in text for k in ("CloudWAF", "网站防火墙", "Your IP is not allowed", "403 Forbidden", "禁止访问")):
                raise RuntimeError("waf")
            return raw
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code == 429:
                PAUSE = min(PAUSE + 1.0, 8.0)
            if exc.code == 422 and delay >= 30:
                raise RuntimeError(f"{url} HTTP Error 422") from exc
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


def list_url(base: str, page: int) -> str:
    if page == 1:
        return base
    return base.replace("index.htm", f"index_{page - 1}.htm")


def notices(page_url: str, raw: bytes) -> list[tuple[str, str, str, str]]:
    text = raw.decode("utf-8", "replace")
    found = re.findall(
        r'href="([^"]*content_(\d+)\.html)"[^>]*>([^<]*)</a>\s*<span>\s*(\d{4}-\d{2}-\d{2})\s*</span>',
        text,
    )
    rows = []
    seen = set()
    for href, doc_id, title, day in found:
        if doc_id in seen:
            continue
        seen.add(doc_id)
        rows.append((doc_id, urllib.parse.urljoin(page_url, href), html.unescape(" ".join(title.split())), day))
    return rows


def attachments(article_url: str, raw: bytes) -> list[tuple[str, str]]:
    text = raw.decode("utf-8", "replace")
    found = re.findall(r'href="([^"]+\.(?:xlsx|xls|docx|doc|pdf))"', text, flags=re.I)
    rows = []
    seen = set()
    for href in found:
        url = urllib.parse.urljoin(article_url, href)
        if url in seen:
            continue
        seen.add(url)
        rows.append((url, Path(urllib.parse.urlparse(url).path).name))
    return rows


def write_status(**kwargs) -> None:
    STATUS.write_text(json.dumps(kwargs, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    HTML.mkdir(parents=True, exist_ok=True)
    articles: dict[str, tuple[str, str, str]] = {}
    seen_ids: set[str] = set()
    seen_titles: set[str] = set()
    done_ids: set[str] = set()
    if CATALOG.exists():
        for line in CATALOG.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                done_ids.add(row["id"])
                seen_titles.add(html.unescape(" ".join(row["title"].split())))
    pages = 0
    for base in LISTS:
        slug = base.strip("/").split("/")[-2]
        for page in range(1, 9):
            raw = jina(list_url(base, page))
            rows = notices(list_url(base, page), raw)
            fresh = [row for row in rows if row[0] not in seen_ids]
            filings = [row for row in fresh if "商品住房" in row[2] and "备案" in row[2]]
            print(
                f"{slug} page {page} bytes {len(raw)} links {len(rows)} fresh {len(fresh)} filings {len(filings)}",
                flush=True,
            )
            if not fresh:
                break
            save(HTML / f"{slug}_{page}.html", raw)
            for doc_id, url, title, day in filings:
                if title in seen_titles:
                    continue
                seen_titles.add(title)
                articles[doc_id] = (url, title, day)
            seen_ids.update(row[0] for row in fresh)
            pages += 1
            write_status(city="沅江", phase="index", pages=pages, articles=len(articles))
            time.sleep(PAUSE)

    saved = 0
    with CATALOG.open("a", encoding="utf-8") as catalog:
        for doc_id, (url, title, day) in articles.items():
            if doc_id in done_ids:
                saved += 1
                continue
            page_path = HTML / f"{doc_id}.html"
            if not page_path.exists() or page_path.stat().st_size < 800:
                page = jina(url)
                save(page_path, page)
                time.sleep(PAUSE)
            else:
                page = page_path.read_bytes()
            files = []
            for file_url, name in attachments(url, page):
                dest = HTML / doc_id / (Path(name).stem + ".txt")
                if not dest.exists() or dest.stat().st_size < 200:
                    try:
                        body = jina(file_url, html=False)
                    except RuntimeError as exc:
                        if "422" not in str(exc):
                            raise
                        files.append({"name": name, "url": file_url, "error": "reader_422"})
                        continue
                    save(dest, body)
                    time.sleep(PAUSE)
                else:
                    body = dest.read_bytes()
                sheet = body.decode("utf-8", "replace")
                files.append(
                    {
                        "name": name,
                        "url": file_url,
                        "bytes": len(body),
                        "form": "reader_text",
                        "unit_price_mentions": sheet.count("单价"),
                        "room_mentions": sheet.count("房号"),
                    }
                )
            catalog.write(
                json.dumps(
                    {
                        "city": "沅江",
                        "id": doc_id,
                        "title": title,
                        "date": day,
                        "url": url,
                        "html_bytes": len(page),
                        "attachments": files,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            catalog.flush()
            saved += 1
            print(f"saved {saved}/{len(articles)} {day} {title}", flush=True)
            write_status(city="沅江", phase="articles", pages=pages, articles=len(articles), saved=saved)
    write_status(city="沅江", phase="done", pages=pages, articles=len(articles), saved=saved)
    print("done", pages, len(articles), saved, flush=True)


if __name__ == "__main__":
    main()
