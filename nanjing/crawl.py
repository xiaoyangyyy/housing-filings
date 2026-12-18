"""Download public per-unit filing prices.

Nanjing's housing exchange publishes every listed unit's area and filing
price on the building grid. Buyer names and identity numbers are not on
that grid and are not requested. Other cities are separate sites; this
pass walks every Nanjing project the public search returns.
"""

from __future__ import annotations

import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CATALOG = ROOT / "catalog.jsonl"
STATUS = ROOT / "status.json"
PROJECTS = ROOT / "projects"
# Unit grids are large; keep them on the external drive.
UNITS = Path(r"E:\qu\q\econ\house-prices\nanjing")

BASE = "https://www.njhouse.com.cn"
SEARCH = BASE + "/jsmart/nj/web/webProjectSearch"
BUILDING = BASE + "/jsmart/nj/web/webBuildingInfo"
PAGE_SIZE = 100
WORKERS = 8
LOCK = threading.Lock()

STATUS_NAME = {
    0: "未售",
    4: "未售",
    1: "已认购",
    3: "已认购",
    2: "已签约",
    8: "已备案",
}

BUILD_RE = re.compile(
    r'buildId:\s*"([^"]+)"\s*,\s*buildingName:\s*"([^"]*)"',
)

CTX = ssl.create_default_context()


def log(message: str) -> None:
    print(message, flush=True)


def fetch(url: str, form: dict | None = None, pause: float = 0.0) -> bytes:
    delay = 1.5
    last = "no attempt"
    data = None
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "text/html,application/json,*/*",
        "Referer": BASE + "/project-list.html",
    }
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    for _ in range(6):
        req = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, context=CTX, timeout=40) as response:
                raw = response.read()
            if pause:
                time.sleep(pause)
            return raw
        except urllib.error.HTTPError as exc:
            last = f"HTTP {exc.code}"
            if exc.code not in (408, 417, 429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last = str(exc)
        log(f"retry {last} {url}")
        time.sleep(delay)
        delay = min(delay * 2, 20)
    raise RuntimeError(last)


def write_status(**extra: object) -> None:
    catalog_lines = extra.pop("catalog_lines", None)
    if catalog_lines is None and CATALOG.exists():
        catalog_lines = sum(1 for _ in CATALOG.open(encoding="utf-8"))
    payload = {
        "city": "南京",
        "catalog_lines": catalog_lines or 0,
        "workers": WORKERS,
        **extra,
    }
    STATUS.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def load_catalog() -> dict[str, dict]:
    found: dict[str, dict] = {}
    if not CATALOG.exists():
        return found
    with CATALOG.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            found[str(row["project_id"])] = row
    return found


def index_projects() -> dict[str, dict]:
    found = load_catalog()
    page = 1
    total = None
    with CATALOG.open("a", encoding="utf-8") as handle:
        while True:
            raw = fetch(
                SEARCH,
                {
                    "searchable.dist": "",
                    "searchable.usage": "",
                    "searchable.saleDateStart": "",
                    "searchable.saleDateEnd": "",
                    "searchable.keywords": "",
                    "searchable.sfmjmx": "",
                    "page.pageNumber": str(page),
                    "page.pageSize": str(PAGE_SIZE),
                },
            )
            payload = json.loads(raw.decode("utf-8"))
            if str(payload.get("code")) != "0":
                raise RuntimeError(payload.get("message"))
            rows = payload.get("data") or []
            info = payload.get("page") or {}
            total = info.get("totalSize", total)
            added = 0
            for row in rows:
                project_id = str(row.get("prjId") or "")
                if not project_id or project_id in found:
                    continue
                record = {
                    "city": "南京",
                    "project_id": project_id,
                    "project_name": row.get("projectName") or "",
                    "district": row.get("dist") or "",
                    "address": row.get("location") or "",
                    "usage": row.get("usage") or "",
                    "permit_no": row.get("permitNO") or "",
                    "sale_date": row.get("saleDate") or "",
                }
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                found[project_id] = record
                added += 1
            log(f"projects page {page} rows {len(rows)} new {added} catalog {len(found)} of {total}")
            write_status(phase="index", page=page, projects=len(found), catalog_lines=len(found))
            if not rows or (total is not None and len(found) >= int(total)):
                break
            if len(rows) < PAGE_SIZE:
                break
            page += 1
    return found


def building_ids(project_id: str) -> list[tuple[str, str]]:
    dest = PROJECTS / f"{project_id}.json"
    if dest.exists() and dest.stat().st_size > 2:
        saved = json.loads(dest.read_text(encoding="utf-8"))
        return [(item["build_id"], item["building_name"]) for item in saved]
    raw = fetch(f"{BASE}/project/info/{project_id}/saleInfo.html", pause=0.05)
    text = raw.decode("utf-8", "replace")
    pairs = BUILD_RE.findall(text)
    # One building id can be repeated when a later permit refreshes the same tower.
    seen: dict[str, str] = {}
    for build_id, name in pairs:
        seen.setdefault(build_id, name)
    records = [{"build_id": build_id, "building_name": name} for build_id, name in seen.items()]
    dest.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    return [(item["build_id"], item["building_name"]) for item in records]


def slim_units(payload: dict) -> list[dict]:
    data = payload.get("data") or {}
    floors = data.get("houseWindow") or []
    if isinstance(floors, dict):
        floors = list(floors.values())
    units = []
    for floor in floors:
        for room in floor.get("housewindowList") or []:
            code = room.get("presaleid")
            try:
                code_int = int(code)
            except (TypeError, ValueError):
                code_int = None
            units.append(
                {
                    "room": room.get("room") or "",
                    "floor": room.get("layerno1"),
                    "unit_no": room.get("unitid") or "",
                    "build_area": room.get("buildarea"),
                    "inner_area": room.get("usearea"),
                    "share_area": room.get("otherarea"),
                    "usage": room.get("usage") or "",
                    "house_type": room.get("housetype") or "",
                    "price": room.get("price"),
                    "status_code": code_int if code_int is not None else code,
                    "status": STATUS_NAME.get(code_int, ""),
                    "permit_no": room.get("permitno") or "",
                    "address": room.get("location") or "",
                }
            )
    return units


def unit_path(project_id: str, build_id: str) -> Path:
    return UNITS / f"{project_id}-{build_id}.json"


def have_units(path: Path) -> bool:
    return path.exists() and path.stat().st_size >= 40


def save_building(project: dict, build_id: str, building_name: str) -> str:
    project_id = project["project_id"]
    dest = unit_path(project_id, build_id)
    if have_units(dest):
        return "skip"
    raw = fetch(BUILDING, {"projectId": project_id, "buildId": build_id})
    payload = json.loads(raw.decode("utf-8"))
    if str(payload.get("code")) != "0":
        raise RuntimeError(payload.get("message") or "bad code")
    info = (payload.get("data") or {}).get("buildingInfo") or {}
    record = {
        "city": "南京",
        "project_id": project_id,
        "project_name": project.get("project_name") or "",
        "district": project.get("district") or "",
        "building_id": build_id,
        "building_name": info.get("buildingName") or building_name,
        "fitment": info.get("fitment") or "",
        "units": slim_units(payload),
    }
    tmp = dest.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    tmp.replace(dest)
    return "saved"


def download_units(projects: dict[str, dict]) -> None:
    missing = [project_id for project_id in projects if not (PROJECTS / f"{project_id}.json").exists()]
    log(f"sale pages to fetch {len(missing)} workers {WORKERS}")
    if missing:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futures = {pool.submit(building_ids, project_id): project_id for project_id in missing}
            got = 0
            for future in as_completed(futures):
                project_id = futures[future]
                try:
                    future.result()
                    got += 1
                except Exception as exc:  # noqa: BLE001
                    log(f"project fail {project_id} {exc}")
                if got and got % 50 == 0:
                    log(f"sale pages {got}/{len(missing)}")
    jobs = []
    skipped = 0
    for project in projects.values():
        try:
            buildings = building_ids(project["project_id"])
        except Exception as exc:  # noqa: BLE001
            log(f"project fail {project['project_id']} {exc}")
            continue
        for build_id, building_name in buildings:
            if have_units(unit_path(project["project_id"], build_id)):
                skipped += 1
                continue
            jobs.append((project, build_id, building_name))
    log(f"pending buildings {len(jobs)} already {skipped}")
    write_status(phase="download", pending=len(jobs), skipped=skipped, catalog_lines=len(projects))
    done = 0
    failed = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {
            pool.submit(save_building, project, build_id, building_name): (project, build_id, building_name)
            for project, build_id, building_name in jobs
        }
        for future in as_completed(futures):
            project, build_id, building_name = futures[future]
            try:
                result = future.result()
            except Exception as exc:  # noqa: BLE001
                failed += 1
                log(f"building fail {project['project_id']} {build_id} {exc}")
                continue
            if result == "saved":
                done += 1
            else:
                skipped += 1
            if done and done % 100 == 0:
                log(
                    f"saved {done} failed {failed} left {len(jobs) - done - failed} "
                    f"{project.get('project_name')} {building_name}"
                )
                write_status(
                    phase="download",
                    saved=done,
                    failed=failed,
                    pending=len(jobs),
                    skipped=skipped,
                    catalog_lines=len(projects),
                )
    write_status(
        phase="done",
        saved=done,
        failed=failed,
        pending=len(jobs),
        skipped=skipped,
        catalog_lines=len(projects),
    )


def main() -> None:
    PROJECTS.mkdir(parents=True, exist_ok=True)
    UNITS.mkdir(parents=True, exist_ok=True)
    projects = index_projects()
    log(f"projects {len(projects)}")
    download_units(projects)
    log("done")


if __name__ == "__main__":
    main()
