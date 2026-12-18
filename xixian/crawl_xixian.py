"""Save Xixian New Area commodity-housing price notices.

The host does not answer directly from this machine. Pages and PDF
attachments are read through the public reader. PDF bodies are the
reader's text, not the original file bytes.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CATALOG = ROOT / "xixian_catalog.jsonl"
STATUS = ROOT / "xixian_status.json"
HTML = Path(r"E:\qu\q\econ\house-prices\xixian")
BASE = "http://www.xixianxinqu.gov.cn"
PAUSE = 2.0


def jina(url: str, html: bool = True) -> bytes:
    global PAUSE
    delay = 20.0
    last = None
    headers = {"User-Agent": "Mozilla/5.0"}
    if html:
        headers["X-Return-Format"] = "html"
    for _ in range(6):
        req = urllib.request.Request("https://r.jina.ai/" + url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=70) as response:
                raw = response.read()
            text = raw.decode("utf-8", "replace")
            if "CloudWAF" in text or "Your IP is not allowed" in text or "网站防火墙" in text:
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


def housing_links(raw: bytes) -> list[tuple[str, str]]:
    text = raw.decode("utf-8", "replace")
    found = re.findall(
        r'href="(/zwgk/fdzdgknr/fdcydsc/zfgl/(\d+)\.html)"[^>]*title="([^"]*)"',
        text,
    )
    rows = []
    seen = set()
    for href, number, title in found:
        if len(number) < 8 or href in seen or "商品住房价格" not in title:
            continue
        seen.add(href)
        rows.append((BASE + href, title))
    return rows


def attachments(article_url: str, raw: bytes) -> list[tuple[str, str]]:
    text = raw.decode("utf-8", "replace")
    found = re.findall(r'href="([^"]+\.(?:pdf|xlsx|xls))"', text, flags=re.I)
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
    articles: dict[str, str] = {}
    pages = 0
    for page in range(1, 20):
        raw = jina(f"{BASE}/zwgk/fdzdgknr/fdcydsc/zfgl/{page}.html")
        rows = housing_links(raw)
        new = [(url, title) for url, title in rows if url not in articles]
        print(f"page {page} bytes {len(raw)} housing {len(rows)} new {len(new)}", flush=True)
        if page > 1 and not new:
            break
        save(HTML / f"index_{page}.html", raw)
        for url, title in new:
            articles[url] = title
        pages = page
        write_status(city="西咸新区", phase="index", pages=pages, articles=len(articles))
        time.sleep(PAUSE)

    saved = 0
    done_ids = set()
    if CATALOG.exists():
        for line in CATALOG.read_text(encoding="utf-8").splitlines():
            if line.strip():
                done_ids.add(json.loads(line)["id"])
    with CATALOG.open("a", encoding="utf-8") as catalog:
        for url, title in articles.items():
            doc_id = Path(urllib.parse.urlparse(url).path).stem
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
            files = []
            for file_url, name in attachments(url, raw):
                dest = HTML / doc_id / (Path(name).stem + ".txt")
                if not dest.exists() or dest.stat().st_size < 80:
                    body = jina(file_url, html=False)
                    save(dest, body)
                    time.sleep(PAUSE)
                else:
                    body = dest.read_bytes()
                files.append(
                    {
                        "name": name,
                        "url": file_url,
                        "bytes": len(body),
                        "form": "reader_text",
                        "unit_price_mentions": body.decode("utf-8", "replace").count("单价"),
                    }
                )
            catalog.write(
                json.dumps(
                    {
                        "city": "西咸新区",
                        "id": doc_id,
                        "title": title,
                        "url": url,
                        "html_bytes": len(raw),
                        "attachments": files,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            catalog.flush()
            saved += 1
            print(f"saved {saved}/{len(articles)} files {len(files)} {title}", flush=True)
            write_status(city="西咸新区", phase="articles", pages=pages, articles=len(articles), saved=saved)
    write_status(city="西咸新区", phase="done", pages=pages, articles=len(articles), saved=saved)
    print("done", pages, len(articles), saved, flush=True)


if __name__ == "__main__":
    main()
