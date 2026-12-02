from dotenv import load_dotenv
load_dotenv()

from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional, Union
import os
import json
import re
import sqlite3
import sys
from pathlib import Path

from ais_service import SITES, ais_poller

# scripts/ is on PYTHONPATH in the container; add it for local runs too.
sys.path.append(str(Path(__file__).resolve().parents[1] / "scripts"))
from monitoring.data_health import build_history, build_report  # noqa: E402


class ClipResult(BaseModel):
    id: int
    site: str
    date: str
    # Stored as INTEGER in the records table (e.g. 369970253).
    mmsi: Optional[Union[int, str]]
    shipname: Optional[str]
    t_cpa: Optional[str]
    # Stored as a label: "high" / "medium" / "low".
    confidence: Optional[str]
    s3_bucket: Optional[str]
    segment_details: Optional[str]
    hls_url: Optional[str]
    start_offset_sec: Optional[int]
    end_offset_sec: Optional[int]
    center_segment_index: int


class ClipsSearchResponse(BaseModel):
    count: int
    start_date: str
    end_date: str
    shipname_query: Optional[str]
    sites: List[str]
    limit_per_site: int
    results: List[ClipResult]


class VesselsSearchResponse(BaseModel):
    results: List[str]

@asynccontextmanager
async def lifespan(app: FastAPI):
    ais_poller.start()
    yield
    await ais_poller.stop()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- Database Connection ---
DB_PATH = os.getenv("DATABASE_PATH", "/app/data/shipnoise.db")

def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

# --- Constants ---
ORCASOUND_BASE_URL = "https://audio-orcasound-net.s3.amazonaws.com"
SEG_DUR = 10  # seconds per .ts segment

DEFAULT_SITES = ["bush_point", "orcasound_lab", "port_townsend", "sunset_bay"]

SITES_DIR = os.getenv("SITES_DIR", "/app/Sites")
PROCESS_HOUR_UTC = int(os.getenv("PROCESS_HOUR_UTC", "10"))


# ============================================================
#  ENDPOINT: Data health (read by the hourly watchdog workflow)
# ============================================================
@app.get("/health/data")
def data_health():
    """Per-site status of AIS collection, message volume and daily processing.

    Always 200 so the watchdog can read the details; the verdict is in "status".
    """
    return build_report(
        sites=DEFAULT_SITES,
        sites_dir=Path(SITES_DIR),
        db_path=DB_PATH,
        process_hour_utc=PROCESS_HOUR_UTC,
    )


@app.get("/health/history")
def data_history():
    """Per-site AIS messages per hour (48 h) and ship passages per day (7 days)."""
    return build_history(
        sites=DEFAULT_SITES,
        sites_dir=Path(SITES_DIR),
        db_path=DB_PATH,
        process_hour_utc=PROCESS_HOUR_UTC,
    )

# --- Helper Function ---
def parse_hls_info(s3_bucket, segment_details):
    """
    Derives HLS manifest URL and playback offsets from segment_details.
    segment format: "1539203407/live004.ts"
    Returns (hls_url, start_offset_sec, end_offset_sec) or (None, None, None).
    """
    if not s3_bucket or not segment_details:
        return None, None, None

    if isinstance(segment_details, str):
        try:
            segment_details = json.loads(segment_details)
        except Exception:
            return None, None, None

    if not isinstance(segment_details, list) or not segment_details:
        return None, None, None

    seg_nums = []
    folder_id = None
    for seg in segment_details:
        m = re.match(r'^(\d+)/live(\d+)\.ts$', str(seg))
        if m:
            if folder_id is None:
                folder_id = m.group(1)
            seg_nums.append(int(m.group(2)))

    if folder_id is None or not seg_nums:
        return None, None, None

    hls_url = f"{ORCASOUND_BASE_URL}/{s3_bucket}/hls/{folder_id}/live.m3u8"
    start_offset_sec = min(seg_nums) * SEG_DUR
    end_offset_sec = (max(seg_nums) + 1) * SEG_DUR
    return hls_url, start_offset_sec, end_offset_sec


# ============================================================
#  ENDPOINT: Search Clips (Main Search)
# ============================================================
@app.get("/clips/search", response_model=ClipsSearchResponse)
def search_clips(
    shipname: str = Query(None),
    start_date: str = Query(...),
    end_date: str = Query(...),
    sites: List[str] = Query(None),
    limit_per_site: int = Query(5, ge=1, le=50),
):
    if sites is None:
        sites = DEFAULT_SITES
    else:
        sites = [s.lower() for s in sites]

    site_params = {f"site_{i}": s for i, s in enumerate(sites)}
    site_placeholders = ",".join(f":site_{i}" for i in range(len(sites)))

    sql = f"""
        SELECT * FROM (
            SELECT
                id,
                site,
                date,
                mmsi,
                shipname,
                t_cpa,
                confidence,
                s3_bucket,
                segment_details,
                ROW_NUMBER() OVER (
                    PARTITION BY site
                    ORDER BY t_cpa DESC
                ) AS rk
            FROM records
            WHERE site IN ({site_placeholders})
              AND date BETWEEN :start AND :end
              AND (:ship IS NULL OR LOWER(shipname) LIKE LOWER(:ship))
        ) ranked
        WHERE rk <= :limit_per_site
        ORDER BY site, t_cpa DESC;
    """

    p_start = start_date.replace("-", "")
    p_end = end_date.replace("-", "")
    p_ship = f"%{shipname}%" if shipname else None

    params = {
        **site_params,
        "start": p_start,
        "end": p_end,
        "ship": p_ship,
        "limit_per_site": limit_per_site,
    }

    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()

    results = []
    for row in rows:
        row_dict = dict(row)
        hls_url, start_offset_sec, end_offset_sec = parse_hls_info(row_dict["s3_bucket"], row_dict["segment_details"])
        results.append({
            **row_dict,
            "hls_url": hls_url,
            "start_offset_sec": start_offset_sec,
            "end_offset_sec": end_offset_sec,
            "center_segment_index": 1
        })

    return {
        "count": len(results),
        "start_date": start_date,
        "end_date": end_date,
        "shipname_query": shipname,
        "sites": sites,
        "limit_per_site": limit_per_site,
        "results": results,
    }

# ============================================================
#  ENDPOINT: Vessel Autocomplete
# ============================================================
@app.get("/vessels/search", response_model=VesselsSearchResponse)
def vessel_suggestions(
    q: str = Query(..., min_length=1),
    limit: int = Query(20, ge=1, le=50)
):
    sql = """
        SELECT DISTINCT shipname
        FROM records
        WHERE LOWER(shipname) LIKE LOWER(:q)
        ORDER BY shipname ASC
        LIMIT :limit;
    """
    params = {"q": f"%{q}%", "limit": limit}

    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()

    results = [r[0] for r in rows]
    return {"results": results}


# ============================================================
#  ENDPOINTS: AIS Vessel Traffic Near Hydrophone Sites
# ============================================================
@app.get("/ais/sites")
def list_ais_sites():
    return [
        {"slug": s.slug, "name": s.name, "lat": s.lat, "lon": s.lon, "radius_nm": s.radius_nm}
        for s in SITES
    ]


@app.get("/ais/sites/{slug}")
def get_ais_site(slug: str):
    entry = ais_poller.get(slug)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"Unknown site: {slug}")

    # Cached data is served immediately; if it's missing or stale this also
    # bumps the site to the front of the poller's queue for its next tick.
    ais_poller.request_refresh(slug)

    return {"site": slug, **entry.as_dict()}
