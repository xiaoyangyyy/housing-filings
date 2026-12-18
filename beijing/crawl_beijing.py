"""Save Beijing residential presale unit filing prices.

The host does not answer directly from this machine. List, project, building,
and unit pages come through the public reader. The building grid shows room
numbers and a reference average. The per-unit filing price is on the unit
page. The building links a unit template the reader rejects; the same room
opens on the portal's other public unit template, and that is the page saved.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CATALOG = Path(r"E:\qu\q\econ\house-prices\beijing_catalog.jsonl")
STATUS = Path(r"E:\qu\q\econ\house-prices\beijing_status.json")
HTML = Path(r"E:\qu\q\econ\house-prices\beijing")
BASE = "http://bjjs.zjw.beijing.gov.cn"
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
            with urllib.request.urlopen(req, timeout=120) as response:
                raw = response.read()
            text = raw.decode("utf-8", "replace")
            if any(k in text for k in ("CloudWAF", "网站防火墙", "Your IP is not allowed", "403 Forbidden", "禁止访问")):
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


def load(path: Path, url: str, minimum: int) -> bytes:
    if path.exists() and path.stat().st_size >= minimum:
        return path.read_bytes()
    raw = jina(url)
    save(path, raw)
    time.sleep(PAUSE)
    return raw


def list_url(page: int) -> str:
    return f"{BASE}/eportal/ui?isTrue=0&pageId=307678&currentPage={page}"


def projects(raw: bytes) -> list[tuple[str, str, str, str]]:
    text = raw.decode("utf-8", "replace")
    found = re.findall(
        r'projectID=(\d+)&systemID=2&srcId=1">([^<]*)</a></td>\s*'
        r'<td[^>]*><a[^>]*>京房售证字([^<]*)</a></td>\s*'
        r"<td[^>]*>(\d{4}-\d{2}-\d{2})</td>",
        text,
    )
    rows = []
    seen = set()
    for project_id, name, permit, day in found:
        if project_id in seen:
            continue
        seen.add(project_id)
        rows.append((project_id, name.strip(), "京房售证字" + permit.strip(), day))
    return rows


def project_url(project_id: str) -> str:
    return f"{BASE}/eportal/ui?pageId=320801&projectID={project_id}&systemID=2&srcId=1"


def buildings(raw: bytes) -> list[str]:
    text = raw.decode("utf-8", "replace")
    ids = re.findall(r"pageId=393547&systemId=2&categoryId=1&salePermitId=\d+&buildingId=(\d+)", text)
    return list(dict.fromkeys(ids))


def building_url(project_id: str, building_id: str) -> str:
    return (
        f"{BASE}/eportal/ui?pageId=393547&systemId=2&categoryId=1"
        f"&salePermitId={project_id}&buildingId={building_id}"
    )


def houses(raw: bytes) -> list[tuple[str, str, str]]:
    text = raw.decode("utf-8", "replace")
    found = re.findall(
        r'href="(/eportal/ui\?pageId=393549&houseId=(\d+)&houseNo=([^"&]+)&categoryId=1&salePermitId=(\d+)&systemId=2)"',
        text,
    )
    rows = []
    seen = set()
    for _href, house_id, house_no, permit_id in found:
        if house_id in seen:
            continue
        seen.add(house_id)
        rows.append((house_id, urllib.parse.unquote(house_no), permit_id))
    return rows


def unit_url(house_id: str, house_no: str, permit_id: str) -> str:
    query = urllib.parse.urlencode(
        [
            ("categoryId", "1"),
            ("houseId", house_id),
            ("houseNo", house_no),
            ("pageId", "373432"),
            ("salePermitId", permit_id),
            ("systemId", "2"),
        ]
    )
    return f"{BASE}/eportal/ui?{query}"


def write_status(**kwargs) -> None:
    STATUS.write_text(json.dumps(kwargs, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    HTML.mkdir(parents=True, exist_ok=True)
    project_rows: list[tuple[str, str, str, str]] = []
    seen_projects: set[str] = set()
    pages = 0
    for page in range(1, 401):
        raw = load(HTML / "list" / f"page_{page}.html", list_url(page), 8000)
        rows = projects(raw)
        fresh = [row for row in rows if row[0] not in seen_projects]
        print(f"page {page} projects {len(rows)} new {len(fresh)}", flush=True)
        if not fresh:
            break
        project_rows.extend(fresh)
        seen_projects.update(row[0] for row in fresh)
        pages = page
        write_status(city="北京", phase="index", pages=pages, projects=len(project_rows))

    done_ids = set()
    if CATALOG.exists():
        for line in CATALOG.read_text(encoding="utf-8").splitlines():
            if line.strip():
                done_ids.add(json.loads(line)["house_id"])
    saved = len(done_ids)
    with CATALOG.open("a", encoding="utf-8") as catalog:
        for project_id, name, permit, day in project_rows:
            project = load(HTML / "projects" / f"{project_id}.html", project_url(project_id), 8000)
            for building_id in buildings(project):
                grid = load(
                    HTML / "buildings" / f"{building_id}.html",
                    building_url(project_id, building_id),
                    8000,
                )
                for house_id, house_no, permit_id in houses(grid):
                    if house_id in done_ids:
                        continue
                    url = unit_url(house_id, house_no, permit_id)
                    page = load(HTML / "units" / f"{house_id}.html", url, 1500)
                    text = page.decode("utf-8", "replace")
                    catalog.write(
                        json.dumps(
                            {
                                "city": "北京",
                                "project_id": project_id,
                                "project": name,
                                "permit": permit,
                                "date": day,
                                "building_id": building_id,
                                "house_id": house_id,
                                "house_no": house_no,
                                "url": url,
                                "html_bytes": len(page),
                                "unit_price_mentions": text.count("拟售单价"),
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    catalog.flush()
                    done_ids.add(house_id)
                    saved += 1
                    if saved % 20 == 0:
                        print(f"saved {saved} {name} {house_no}", flush=True)
                        write_status(
                            city="北京",
                            phase="units",
                            pages=pages,
                            projects=len(project_rows),
                            saved=saved,
                        )
    write_status(city="北京", phase="done", pages=pages, projects=len(project_rows), saved=saved)
    print("done", pages, len(project_rows), saved, flush=True)


if __name__ == "__main__":
    main()
