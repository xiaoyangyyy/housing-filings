"""Save raw 宿州市发改委 房地产备案价格 pages. The host does not complete TLS from this machine, so pages are read through the public reader."""

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CATALOG = ROOT / "suzhou_ah_catalog.jsonl"
STATUS = ROOT / "suzhou_ah_status.json"
HTML = Path(r"E:\qu\q\econ\house-prices\suzhou-ah")
INDEX = "https://fagaiwei.ahsz.gov.cn/jgzc/fdcbajg/index.html"
PAUSE = 1.0


def jina(url: str) -> bytes:
    target = "https://r.jina.ai/" + url
    delay = 2.0
    last = None
    for _ in range(5):
        req = urllib.request.Request(
            target,
            headers={"User-Agent": "Mozilla/5.0", "X-Return-Format": "html"},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code not in (408, 422, 429, 500, 502, 503, 504):
                raise
        except Exception as exc:
            last = exc
        time.sleep(delay)
        delay = min(delay * 2, 30)
    raise RuntimeError(f"{url} {last}")


def save(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)


def articles(raw: bytes) -> list[tuple[str, str, str]]:
    text = raw.decode("utf-8", "replace")
    found = re.findall(
        r'href="(https://fagaiwei\.ahsz\.gov\.cn/jgzc/fdcbajg/(\d+)\.html)"[^>]*title="([^"]*)"',
        text,
    )
    dates = re.findall(
        r'href="https://fagaiwei\.ahsz\.gov\.cn/jgzc/fdcbajg/(\d+)\.html"[\s\S]{0,400}?date">(\d{4}-\d{2}-\d{2})',
        text,
    )
    by_id = {item[1]: item for item in found}
    dated = {doc_id: day for doc_id, day in dates}
    rows = []
    for doc_id, (url, _, title) in by_id.items():
        rows.append((doc_id, url, title, dated.get(doc_id, "")))
    return rows


def main() -> None:
    HTML.mkdir(parents=True, exist_ok=True)
    seen = {}
    page = 0
    while page < 30:
        url = INDEX if page == 0 else INDEX.replace("index.html", f"index_{page}.html")
        try:
            raw = jina(url)
        except urllib.error.HTTPError as exc:
            if page > 0 and exc.code in (404, 410):
                print(f"page {page} {exc.code}", flush=True)
                break
            raise
        text = raw.decode("utf-8", "replace")
        rows = articles(raw)
        new = [row for row in rows if row[0] not in seen]
        print(f"page {page} bytes {len(raw)} rows {len(rows)} new {len(new)}", flush=True)
        if page > 0 and (not new or "房地产备案价格" not in text):
            break
        save(HTML / f"index_{page}.html", raw)
        for doc_id, url, title, day in new:
            seen[doc_id] = {"url": url, "title": title, "date": day}
        if page > 0 and len(new) == 0:
            break
        page += 1
        time.sleep(PAUSE)

    done = 0
    with CATALOG.open("a", encoding="utf-8") as catalog:
        for doc_id, meta in seen.items():
            path = HTML / f"{doc_id}.html"
            if path.stat().st_size >= 800 if path.exists() else False:
                done += 1
                continue
            raw = jina(meta["url"])
            save(path, raw)
            text = raw.decode("utf-8", "replace")
            catalog.write(
                json.dumps(
                    {
                        "city": "宿州",
                        "id": doc_id,
                        "title": meta["title"],
                        "date": meta["date"],
                        "url": meta["url"],
                        "bytes": len(raw),
                        "unit_price_mentions": text.count("单价"),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            catalog.flush()
            done += 1
            print(f"saved {doc_id} {len(raw)} 单价{text.count('单价')} {meta['title']}", flush=True)
            time.sleep(PAUSE)
    STATUS.write_text(
        json.dumps({"city": "宿州", "pages": page, "articles": len(seen), "saved": done}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print("done", len(seen), flush=True)


if __name__ == "__main__":
    main()
