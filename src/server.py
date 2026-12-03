#!/usr/bin/env python3
r"""
Production HTTP API & Dashboard Server for `NCAAB-FUSION-SIGNAL` (`v3.1`).

Architecture & Safety Invariants:
1. Hard-locked `NCAAB_DEG1 = 74` (`14° GEMINI`, `74.0°` ecliptic longitude, `AIR` element).
2. Untouched `NCAAB_CORE` (`👑 Tier C ⊂ ⭐ Tier B ⊂ 🟢 Tier A` + 5-layer `NCAAB Veto Shield` +
   `Mirror Rescue`, `subsetViolations == 0`). Never vetoes `CORE Tier C` or `CORE Tier B`.
3. Additive Symmetric `12+1 W2_3COL` D1 Score-Trajectory & 3-Pillar Engine (`src/ncaab_num_roster12.py`),
   with V3.1 `recommended_max_kalshi_cents` caps:
   - `78¢` Healthy Home `👑 Tier C` / `🎯 Sniper` (`SNIPER_LOCK` / `TIER_A_PROMOTED`)
   - `74¢` Healthy Home `⭐ Tier B`
   - `65¢` Road / Neutral or `⚡ UNION_NUM_B`
   - `64¢` `⚠ SLUMP_PILLAR_RISK` (`PillarsForPick <= 1/3` & `D1 Slump < -2.0` pts)
   - `0¢`  `🛡️ VETO_TIER_A_ONLY` (`veto_tier_a_clash` on `Tier A\B` clashes / `PillarsForCore <= 1/3`)
4. Full multi-page `cursor` pagination across ALL open `KXNCAAMBGAME` markets & events, plus
   dynamic ESPN lookahead across all open Kalshi dates so 100% of open markets match cleanly.
"""
from __future__ import annotations

import copy
import datetime
import json
import mimetypes
import os
import resource
import threading
import time
import urllib.parse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytz
import requests

from src import astro_ephemeris_core as fpe
from src.kalshi_espn_ncaab_mapper import match_kalshi_events_to_espn, parse_kalshi_event_date_iso
from src.ncaab_config import (
    NCAAB_DEG1,
    NCAAB_ECLIPTIC_LON,
    NCAAB_ELEMENT,
    NCAAB_EXCHANGE_SHARD,
    NCAAB_KALSHI_SERIES,
    NCAAB_MAX_BUY_CENTS,
    NCAAB_MVE_EXCHANGE_SHARD,
    NCAAB_ZODIAC,
    NCAAB_ZODIAC_DISPLAY,
)
from src.ncaab_gold_cba_engine import eval_ncaab_gold_cba, get_side_view, verify_subset_invariant
from src.ncaab_num_roster12 import (
    DEFAULT_TRAIN_MOMENTS,
    NcaabScoreTrajectoryTracker,
    compute_hybrid_annotations,
    eval_w2_3col_matchup,
)
from src.step2b_build_ncaab_features import (
    HIGH_MAJOR_CONF_IDS,
    FastDayPool,
    LazyTbl,
    NcaabEfficiencyTracker,
    evaluate_6box_and_astro,
    parse_utc_jd,
)

assert NCAAB_DEG1 == 74 and NCAAB_ECLIPTIC_LON == 74.0 and NCAAB_ZODIAC == "14 GEMINI" and NCAAB_ELEMENT == "AIR"

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATA_DIR = os.environ.get("NCAAB_DATA_DIR", os.path.join(ROOT_DIR, "data"))
SHARDS_DIR = os.environ.get("NCAAB_SHARDS_DIR", os.path.join(ROOT_DIR, "shards"))
STATIC_DIR = os.environ.get("NCAAB_STATIC_DIR", os.path.join(ROOT_DIR, "static"))
SHARD_FILE = os.path.join(SHARDS_DIR, "latest_ncaab_signals.json")

PST_TZ = pytz.timezone("America/Los_Angeles")

SYNC_COOLDOWN_SECONDS = float(os.environ.get("SYNC_COOLDOWN_SECONDS", "60"))
AUTO_SYNC_INTERVAL_SECONDS = float(os.environ.get("AUTO_SYNC_INTERVAL_SECONDS", "180"))
PORT = int(os.environ.get("PORT", "8080"))

TIER_ORDER = {"C": 0, "B": 1, "A": 2}
TIER_LABELS = {
    "C": "👑 Tier C",
    "B": "⭐ Tier B",
    "A": "🟢 Tier A",
}


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_memory_rss() -> tuple[float, int]:
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    return round(kb / 1024.0, 2), kb * 1024
    except Exception:
        pass
    ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(ru / 1024.0, 2), int(ru * 1024)


def check_pyswisseph_health() -> tuple[bool, dict[str, Any]]:
    try:
        assert NCAAB_DEG1 == 74
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        jd = fpe.swe.julday(
            now_utc.year,
            now_utc.month,
            now_utc.day,
            now_utc.hour + now_utc.minute / 60.0 + now_utc.second / 3600.0,
        )
        sun_lon = float(fpe.swe.calc_ut(jd, fpe.swe.SUN, fpe.FLAGS)[0][0] % 360.0)
        moon_lon = float(fpe.swe.calc_ut(jd, fpe.swe.MOON, fpe.FLAGS)[0][0] % 360.0)
        pluto_lon = float(fpe.swe.calc_ut(jd, fpe.swe.PLUTO, fpe.FLAGS)[0][0] % 360.0)
        ok = (0.0 <= sun_lon < 360.0) and (0.0 <= moon_lon < 360.0) and (0.0 <= pluto_lon < 360.0)
        return ok, {
            "sun_lon_deg": round(sun_lon, 4),
            "moon_lon_deg": round(moon_lon, 4),
            "pluto_lon_deg": round(pluto_lon, 4),
            "ephe_dir": fpe.EPHE_ACTIVE_PATH,
        }
    except Exception as exc:
        return False, {"error": str(exc)}


def kalshi_taker_fee_cents(price_cents: int) -> float:
    p = max(0.01, min(0.99, price_cents / 100.0))
    return round(0.07 * p * (1.0 - p) * 100.0, 2)


def kalshi_maker_fee_cents(price_cents: int) -> float:
    p = max(0.01, min(0.99, price_cents / 100.0))
    return round(0.0175 * p * (1.0 - p) * 100.0, 2)


_HTTP_LOCAL = threading.local()

ESPN_SCOREBOARD_URLS = (
    "https://site.web.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard",
    "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard",
)


def _get_http_session() -> requests.Session:
    sess = getattr(_HTTP_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept": "application/json",
                "Accept-Encoding": "gzip, deflate",
            }
        )
        _HTTP_LOCAL.session = sess
    return sess


def http_get_json(
    url: str,
    params: dict[str, Any] | None = None,
    timeout: float = 16.0,
    retries: int = 3,
) -> dict[str, Any] | None:
    sess = _get_http_session()
    for att in range(retries):
        try:
            resp = sess.get(url, params=params, timeout=timeout)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code in (202, 429, 500, 502, 503, 504) and att < retries - 1:
                time.sleep(0.35 * (att + 1))
                continue
            return None
        except Exception:
            if att == retries - 1:
                return None
            time.sleep(0.35 * (att + 1))
    return None


def parse_espn_scoreboard_event(ev: dict[str, Any], query_date_iso: str, season_lbl: str = "2026-27") -> dict[str, Any] | None:
    comps = ev.get("competitions") or []
    if not comps:
        return None
    comp = comps[0]
    cs = comp.get("competitors") or []
    if len(cs) != 2:
        return None
    h_c = next((x for x in cs if x.get("homeAway") == "home"), None)
    a_c = next((x for x in cs if x.get("homeAway") == "away"), None)
    if not h_c or not a_c:
        return None

    st_type = (comp.get("status") or {}).get("type") or {}
    st_name = str(st_type.get("name") or "")
    completed = bool(st_type.get("completed"))
    if any(bad in st_name.upper() for bad in ("CANCELED", "CANCELLED", "POSTPONED", "FORFEIT")):
        return None

    ht = h_c.get("team") or {}
    at = a_c.get("team") or {}
    hp = int(float(h_c.get("score") or 0))
    ap = int(float(a_c.get("score") or 0))

    venue_obj = comp.get("venue") or {}
    addr_obj = venue_obj.get("address") or {}
    notes_list = [str(n.get("headline") or "") for n in (comp.get("notes") or []) if n.get("headline")]

    raw_utc = str(comp.get("date") or ev.get("date") or "")
    d_et = query_date_iso
    pst_d = query_date_iso
    if len(raw_utc) >= 16 and "T" in raw_utc:
        try:
            clean_ts = raw_utc.replace("Z", "+00:00")
            dt_utc = datetime.datetime.fromisoformat(clean_ts)
            if dt_utc.tzinfo is None:
                dt_utc = dt_utc.replace(tzinfo=datetime.timezone.utc)
            d_et = (dt_utc - datetime.timedelta(hours=5)).date().isoformat()
            pst_d = dt_utc.astimezone(PST_TZ).date().isoformat()
        except Exception:
            d_et = query_date_iso
            pst_d = query_date_iso

    h_rk = (h_c.get("curatedRank") or {}).get("current")
    a_rk = (a_c.get("curatedRank") or {}).get("current")

    return {
        "id": str(ev.get("id") or comp.get("id")),
        "season": season_lbl,
        "d": d_et,
        "pst_d": pst_d,
        "query_d": query_date_iso,
        "utc_ts": raw_utc,
        "status": st_name,
        "completed": completed,
        "neutral": bool(comp.get("neutralSite")),
        "conf_game": bool(comp.get("conferenceCompetition")),
        "tourney_note": " | ".join(notes_list),
        "venue": str(venue_obj.get("fullName") or ""),
        "city": str(addr_obj.get("city") or ""),
        "state": str(addr_obj.get("state") or ""),
        "h_id": str(ht.get("id") or ""),
        "h_abbr": str(ht.get("abbreviation") or ""),
        "h_name": str(ht.get("displayName") or ""),
        "h_loc": str(ht.get("location") or ""),
        "h_short": str(ht.get("shortDisplayName") or ""),
        "h_nick": str(ht.get("name") or ""),
        "h_conf": str(ht.get("conferenceId") or ""),
        "h_ap_rk": int(h_rk) if (h_rk and int(h_rk) <= 25) else 99,
        "a_id": str(at.get("id") or ""),
        "a_abbr": str(at.get("abbreviation") or ""),
        "a_name": str(at.get("displayName") or ""),
        "a_loc": str(at.get("location") or ""),
        "a_short": str(at.get("shortDisplayName") or ""),
        "a_nick": str(at.get("name") or ""),
        "a_conf": str(at.get("conferenceId") or ""),
        "a_ap_rk": int(a_rk) if (a_rk and int(a_rk) <= 25) else 99,
        "hp": hp,
        "ap": ap,
    }


def fetch_espn_dates(dates_iso: list[str]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}

    def _fetch_one(d_iso: str) -> list[dict[str, Any]]:
        ds = d_iso.replace("-", "")
        doc: dict[str, Any] | None = None
        for url in ESPN_SCOREBOARD_URLS:
            cand = http_get_json(url, params={"dates": ds, "groups": "50", "limit": "500"}, timeout=16.0, retries=2)
            if cand and isinstance(cand.get("events"), list):
                doc = cand
                if cand["events"]:
                    break
        if not doc:
            return []
        rows = []
        for ev in doc.get("events") or []:
            rec = parse_espn_scoreboard_event(ev, d_iso)
            if rec is not None:
                rows.append(rec)
        return rows

    unique_dates = sorted(set(dates_iso))
    if not unique_dates:
        return []
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(unique_dates)))) as ex:
        futs = {ex.submit(_fetch_one, d): d for d in unique_dates}
        for fut in as_completed(futs):
            for r in fut.result():
                prev = by_id.get(r["id"])
                if prev is None or (r["completed"] and not prev["completed"]) or (not prev["completed"]):
                    by_id[r["id"]] = r
    return list(by_id.values())


def fetch_kalshi_open_markets_all_pages(page_limit: int = 200) -> tuple[list[dict[str, Any]], int]:
    """
    Follows `cursor` pagination across ALL pages of Kalshi `KXNCAAMBGAME` open markets
    so 494+ open markets (weekday + full weekend slates) are never truncated at page 1.
    """
    by_ticker: dict[str, dict[str, Any]] = {}
    cursor: str | None = None
    seen_cursors: set[str] = set()
    pages_fetched = 0
    max_pages = 200

    while pages_fetched < max_pages:
        params: dict[str, Any] = {
            "series_ticker": NCAAB_KALSHI_SERIES,
            "status": "open",
            "limit": page_limit,
        }
        if cursor:
            params["cursor"] = cursor
        doc = http_get_json(
            "https://api.elections.kalshi.com/trade-api/v2/markets",
            params=params,
            timeout=16.0,
            retries=3,
        )
        if not doc:
            break
        pages_fetched += 1
        batch = doc.get("markets") or []
        for m in batch:
            tk = str(m.get("ticker") or "")
            if tk:
                by_ticker[tk] = m
        next_cursor = str(doc.get("cursor") or "")
        if not next_cursor or not batch or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    return list(by_ticker.values()), pages_fetched


def fetch_kalshi_events_window(min_settled_date_iso: str = "") -> tuple[list[dict[str, Any]], dict[str, int]]:
    """
    Fetches 100% of open `KXNCAAMBGAME` markets & events across ALL cursor pages, plus
    cursor-paginated `closed` and `settled` events covering `>= min_settled_date_iso`.
    """
    open_markets, open_market_pages = fetch_kalshi_open_markets_all_pages(page_limit=200)
    open_mkts_by_et: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for m in open_markets:
        et = str(m.get("event_ticker") or "")
        tk = str(m.get("ticker") or "")
        if et and tk:
            open_mkts_by_et[et][tk] = m

    by_et: dict[str, dict[str, Any]] = {}
    cursor: str | None = None
    seen_cursors: set[str] = set()
    open_event_pages = 0
    while open_event_pages < 200:
        params: dict[str, Any] = {
            "series_ticker": NCAAB_KALSHI_SERIES,
            "status": "open",
            "limit": 200,
            "with_nested_markets": "true",
        }
        if cursor:
            params["cursor"] = cursor
        doc = http_get_json(
            "https://api.elections.kalshi.com/trade-api/v2/events",
            params=params,
            timeout=16.0,
            retries=3,
        )
        if not doc:
            break
        open_event_pages += 1
        evs = doc.get("events") or []
        for ev in evs:
            by_et[ev["event_ticker"]] = ev
        next_cursor = str(doc.get("cursor") or "")
        if not next_cursor or not evs or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    # Merge all paginated open markets onto their parent events (and synthesize any missing event shell)
    for et, mkt_map in open_mkts_by_et.items():
        if et in by_et:
            existing_mkts = {str(x.get("ticker") or ""): x for x in (by_et[et].get("markets") or []) if x.get("ticker")}
            existing_mkts.update(mkt_map)
            by_et[et]["markets"] = list(existing_mkts.values())
        else:
            sample_m = next(iter(mkt_map.values()))
            by_et[et] = {
                "event_ticker": et,
                "series_ticker": NCAAB_KALSHI_SERIES,
                "title": str(sample_m.get("title") or "").replace(" Winner?", ""),
                "sub_title": str(sample_m.get("subtitle") or ""),
                "markets": list(mkt_map.values()),
            }

    open_events_count = len(by_et)

    for st in ("closed", "settled"):
        st_cursor: str | None = None
        st_seen: set[str] = set()
        for _ in range(25):
            params = {
                "series_ticker": NCAAB_KALSHI_SERIES,
                "status": st,
                "limit": 200,
                "with_nested_markets": "true",
            }
            if st_cursor:
                params["cursor"] = st_cursor
            doc = http_get_json(
                "https://api.elections.kalshi.com/trade-api/v2/events",
                params=params,
                timeout=14.0,
                retries=2,
            )
            if not doc:
                break
            evs = doc.get("events") or []
            if not evs:
                break
            any_in_window = False
            for ev in evs:
                et = ev["event_ticker"]
                d_iso = parse_kalshi_event_date_iso(et)
                if (not min_settled_date_iso) or (d_iso >= min_settled_date_iso):
                    by_et.setdefault(et, ev)
                    any_in_window = True
            next_c = str(doc.get("cursor") or "")
            if not next_c or next_c in st_seen or (min_settled_date_iso and not any_in_window):
                break
            st_seen.add(next_c)
            st_cursor = next_c

    stats = {
        "open_markets_count": len(open_markets),
        "open_market_pages": open_market_pages,
        "open_events_count": open_events_count,
        "open_event_pages": open_event_pages,
    }
    return list(by_et.values()), stats


def fetch_kalshi_orderbooks(tickers: list[str]) -> dict[str, dict[str, Any]]:
    unique_tickers = sorted({t for t in tickers if t})
    if not unique_tickers:
        return {}
    out: dict[str, dict[str, Any]] = {}

    def _one(tk: str) -> tuple[str, dict[str, Any] | None]:
        url = f"https://api.elections.kalshi.com/trade-api/v2/markets/{tk}/orderbook?depth=5"
        doc = http_get_json(url, timeout=8.0, retries=2)
        if not doc:
            return tk, None
        ob = doc.get("orderbook_fp") or {}
        yes_lvls = ob.get("yes_dollars") or []
        no_lvls = ob.get("no_dollars") or []

        best_yb: int | None = None
        best_yb_qty = 0.0
        top5_yb_depth = 0.0
        if yes_lvls:
            best_yb = int(round(float(yes_lvls[-1][0]) * 100))
            best_yb_qty = round(float(yes_lvls[-1][1]), 2)
            top5_yb_depth = round(sum(float(x[1]) for x in yes_lvls[-5:]), 2)

        best_ya: int | None = None
        best_ya_qty = 0.0
        top5_ya_depth = 0.0
        if no_lvls:
            best_no_bid = int(round(float(no_lvls[-1][0]) * 100))
            best_ya = 100 - best_no_bid
            best_ya_qty = round(float(no_lvls[-1][1]), 2)
            top5_ya_depth = round(sum(float(x[1]) for x in no_lvls[-5:]), 2)

        return tk, {
            "ob_yes_bid": best_yb,
            "ob_yes_ask": best_ya,
            "best_yes_bid_qty": best_yb_qty,
            "best_yes_ask_qty": best_ya_qty,
            "top5_yes_bid_depth": top5_yb_depth,
            "top5_yes_ask_depth": top5_ya_depth,
        }

    with ThreadPoolExecutor(max_workers=min(8, len(unique_tickers))) as ex:
        futs = [ex.submit(_one, t) for t in unique_tickers]
        for fut in as_completed(futs):
            tk, info = fut.result()
            if info is not None:
                out[tk] = info
    return out


class NcaabSignalEngineService:
    def __init__(self) -> None:
        os.makedirs(SHARDS_DIR, exist_ok=True)
        with open(os.path.join(DATA_DIR, "espn_d1_teams.json"), "r", encoding="utf-8") as f:
            teams_doc = json.load(f)
        with open(os.path.join(DATA_DIR, "kalshi_espn_mapping.json"), "r", encoding="utf-8") as f:
            map_doc = json.load(f)
        with open(os.path.join(DATA_DIR, "ncaab_runtime_state.json"), "r", encoding="utf-8") as f:
            rt_doc = json.load(f)

        num_state_path = os.path.join(DATA_DIR, "ncaab_num_roster12_state.json")
        if os.path.exists(num_state_path):
            with open(num_state_path, "r", encoding="utf-8") as f:
                num_doc = json.load(f)
        else:
            num_doc = {"deg1": 74, "moments": DEFAULT_TRAIN_MOMENTS, "base_num_pools": {}}

        assert int(rt_doc.get("deg1", 0)) == 74 and int(num_doc.get("deg1", 74)) == 74, "Runtime state deg1 must be locked to 74!"

        self.d1_ids: set[str] = {str(t["id"]) for t in teams_doc.get("teams", [])}
        self.conf_map: dict[str, str] = {str(k): str(v) for k, v in (teams_doc.get("conf_map") or {}).items()}
        for tid in self.conf_map:
            self.d1_ids.add(tid)

        self.kalshi_team_ids: set[str] = set(str(x) for x in map_doc.get("kalshi_covered_team_ids", []))
        self.espn_id_to_kalshi_code: dict[str, str] = dict(map_doc.get("espn_id_to_kalshi_code") or {})
        self.espn_game_id_to_kalshi_ticker: dict[str, str] = dict(map_doc.get("espn_game_id_to_kalshi_ticker") or {})
        self.historical_mapped_count: int = int(map_doc.get("matched_events_count") or 0)

        self.prior_em_2627: dict[str, float] = {str(k): float(v) for k, v in rt_doc["prior_em_2627"].items()}
        self.prior_p_2627: dict[str, float] = {str(k): float(v) for k, v in rt_doc["prior_p_2627"].items()}

        self.base_pools_t: dict[str, FastDayPool] = defaultdict(FastDayPool)
        self.base_pools_p: dict[str, FastDayPool] = defaultdict(FastDayPool)
        for wd, rows in (rt_doc.get("base_pools_t") or {}).items():
            for r in rows:
                self.base_pools_t[wd].append(r)
            self.base_pools_t[wd].sync()
        for wd, rows in (rt_doc.get("base_pools_p") or {}).items():
            for r in rows:
                self.base_pools_p[wd].append(r)
            self.base_pools_p[wd].sync()

        self.num_moments: dict[str, float] = dict(DEFAULT_TRAIN_MOMENTS)
        self.num_moments.update({k: float(v) for k, v in (num_doc.get("moments") or {}).items()})

        self.base_num_pools: dict[int, dict[str, FastDayPool]] = {
            1: defaultdict(FastDayPool),
            2: defaultdict(FastDayPool),
            3: defaultdict(FastDayPool),
        }
        raw_bnp = num_doc.get("base_num_pools") or {}
        for p_idx in (1, 2, 3):
            for wd, rows in (raw_bnp.get(str(p_idx)) or {}).items():
                for r in rows:
                    self.base_num_pools[p_idx][wd].append(r)
                self.base_num_pools[p_idx][wd].sync()

        self.games_2627_by_id: dict[str, dict[str, Any]] = {}
        for g in rt_doc.get("completed_2627_games") or []:
            self.games_2627_by_id[str(g["id"])] = g
        for g in rt_doc.get("scheduled_2627_games") or []:
            self.games_2627_by_id.setdefault(str(g["id"]), g)

        self._lock = threading.Lock()
        self._sync_in_progress = False
        self._last_sync_mono = 0.0
        self.last_sync_utc: str | None = None
        self.sync_count: int = 0
        self.subset_violations: int = 0
        self.live_open_matched_count: int = 0
        self.live_open_unmatched_count: int = 0
        self.open_kalshi_markets_count: int = 0
        self.kalshi_market_pages_fetched: int = 0
        self.espn_live_fetched_count: int = 0
        self.cached_payload: dict[str, Any] = {
            "status": "initializing",
            "version": "3.1.0",
            "deg1_lock": NCAAB_DEG1,
            "signals": [],
        }

    def trigger_sync(self, force_bypass_cooldown: bool = False) -> tuple[bool, dict[str, Any]]:
        now_mono = time.monotonic()
        with self._lock:
            if self._sync_in_progress:
                return False, {
                    "status": "in_progress",
                    "synced": False,
                    "cooldown_lock_seconds": int(SYNC_COOLDOWN_SECONDS),
                    "last_sync_utc": self.last_sync_utc,
                }
            elapsed = now_mono - self._last_sync_mono
            if (not force_bypass_cooldown) and self._last_sync_mono > 0.0 and elapsed < SYNC_COOLDOWN_SECONDS:
                rem = round(SYNC_COOLDOWN_SECONDS - elapsed, 2)
                return False, {
                    "status": "cooldown",
                    "synced": False,
                    "cooldown_active": True,
                    "cooldown_lock_seconds": int(SYNC_COOLDOWN_SECONDS),
                    "retry_after_seconds": rem,
                    "last_sync_utc": self.last_sync_utc,
                    "active_signals_count": len(self.cached_payload.get("signals") or []),
                }
            self._sync_in_progress = True

        t0 = time.monotonic()
        try:
            payload = self._execute_sync()
            done_mono = time.monotonic()
            dur_ms = round((done_mono - t0) * 1000.0, 1)
            with self._lock:
                self.cached_payload = payload
                self._last_sync_mono = done_mono
                self.last_sync_utc = payload["generated_at_utc"]
                self.sync_count += 1
            return True, {
                "status": "ok",
                "synced": True,
                "version": "3.1.0",
                "duration_ms": dur_ms,
                "deg1_lock": NCAAB_DEG1,
                "subset_violations": self.subset_violations,
                "last_sync_utc": self.last_sync_utc,
                "espn_live_fetched_count": self.espn_live_fetched_count,
                "mapped_events_count": len(self.espn_game_id_to_kalshi_ticker),
                "live_open_mapped_events_count": self.live_open_matched_count,
                "live_open_unmatched_events_count": self.live_open_unmatched_count,
                "open_kalshi_markets_count": self.open_kalshi_markets_count,
                "kalshi_market_pages_fetched": self.kalshi_market_pages_fetched,
                "active_signals_count": len(payload.get("signals") or []),
                "upcoming_lookahead_signals_count": len(payload.get("upcoming_lookahead_signals") or []),
                "ens_union_elite_count": len(payload.get("ens_union_elite_signals") or []),
                "union_num_b_count": len(payload.get("union_num_b_signals") or []),
                "shard_path": "shards/latest_ncaab_signals.json",
            }
        finally:
            with self._lock:
                self._sync_in_progress = False

    def _execute_sync(self) -> dict[str, Any]:
        now_pst = datetime.datetime.now(PST_TZ)
        today_pst_date = now_pst.date()
        today_pst = today_pst_date.isoformat()
        tomorrow_pst = (today_pst_date + datetime.timedelta(days=1)).isoformat()
        yesterday_pst = (today_pst_date - datetime.timedelta(days=1)).isoformat()
        day_after_pst = (today_pst_date + datetime.timedelta(days=2)).isoformat()
        min_settled_d = (today_pst_date - datetime.timedelta(days=2)).isoformat()

        # 1. Paginate 100% of open KXNCAAMBGAME markets & events across ALL cursor pages first
        kalshi_events, kalshi_stats = fetch_kalshi_events_window(min_settled_date_iso=min_settled_d)
        if not kalshi_events and self.sync_count > 0 and self.cached_payload.get("status") == "ok":
            return copy.deepcopy(self.cached_payload)

        open_et_set: set[str] = set()
        open_kalshi_dates: set[str] = set()
        max_lookahead_date = today_pst_date + datetime.timedelta(days=14)
        min_lookahead_date = today_pst_date - datetime.timedelta(days=2)

        for ev in kalshi_events:
            is_open_ev = any(
                str(m.get("status") or "") in ("open", "active") for m in (ev.get("markets") or [])
            )
            if is_open_ev:
                et = str(ev.get("event_ticker") or "")
                open_et_set.add(et)
                d_iso = parse_kalshi_event_date_iso(et)
                if d_iso:
                    try:
                        kd = datetime.date.fromisoformat(d_iso)
                        if min_lookahead_date <= kd <= max_lookahead_date:
                            open_kalshi_dates.add(d_iso)
                    except ValueError:
                        pass

        # 2. Fetch ESPN scoreboards covering contiguous completed backfill + ALL open Kalshi dates
        max_completed_d = max(
            (g["d"] for g in self.games_2627_by_id.values() if g.get("completed")),
            default="2026-11-24",
        )
        start_fetch_d = min(
            today_pst_date - datetime.timedelta(days=1),
            max(datetime.date(2026, 11, 2), datetime.date.fromisoformat(max_completed_d) - datetime.timedelta(days=1)),
        )
        end_fetch_d = today_pst_date + datetime.timedelta(days=3)
        fetch_dates_set: set[str] = set()
        cur_d = start_fetch_d
        while cur_d <= end_fetch_d:
            fetch_dates_set.add(cur_d.isoformat())
            cur_d += datetime.timedelta(days=1)

        for kd_iso in open_kalshi_dates:
            kd = datetime.date.fromisoformat(kd_iso)
            for off in (-1, 0, 1):
                cand_d = kd + datetime.timedelta(days=off)
                if datetime.date(2026, 11, 2) <= cand_d <= max_lookahead_date:
                    fetch_dates_set.add(cand_d.isoformat())

        live_espn_games = fetch_espn_dates(sorted(fetch_dates_set))
        self.espn_live_fetched_count = len(live_espn_games)

        # Persist both completed and scheduled/in-progress ESPN games so transient blips never drop scheduled slates
        for g in live_espn_games:
            gid = str(g["id"])
            if g.get("h_conf") and g["h_id"] in self.d1_ids:
                self.conf_map[g["h_id"]] = str(g["h_conf"])
            if g.get("a_conf") and g["a_id"] in self.d1_ids:
                self.conf_map[g["a_id"]] = str(g["a_conf"])
            prev = self.games_2627_by_id.get(gid)
            if prev is None or g.get("completed") or not prev.get("completed"):
                self.games_2627_by_id[gid] = g

        all_2627_games = sorted(
            self.games_2627_by_id.values(), key=lambda x: (x["d"], x.get("utc_ts", ""), x["id"])
        )

        live_matched, live_unmatched = match_kalshi_events_to_espn(kalshi_events, all_2627_games)
        espn_id_to_kalshi_rec: dict[str, dict[str, Any]] = {}
        open_matched_cnt = 0
        for et, rec in live_matched.items():
            eg_id = str(rec["espn"]["id"])
            espn_id_to_kalshi_rec[eg_id] = rec
            self.espn_game_id_to_kalshi_ticker[eg_id] = et
            self.espn_id_to_kalshi_code[str(rec["espn"]["h_id"])] = rec["home_kalshi"]["code"]
            self.espn_id_to_kalshi_code[str(rec["espn"]["a_id"])] = rec["away_kalshi"]["code"]
            if et in open_et_set or any(
                s.get("status") in ("open", "active") for s in (rec["kalshi"].get("sides") or [])
            ):
                open_matched_cnt += 1

        open_unmatched_cnt = sum(1 for u in live_unmatched if u.get("event_ticker") in open_et_set)

        # Walk forward both untouched NCAAB_CORE and additive 12+1 W2_3COL strictly (`r.d < d_iso`)
        tracker_core = NcaabEfficiencyTracker(self.d1_ids, self.conf_map)
        tracker_core.load_preseason_priors("2026-27", self.prior_em_2627, self.prior_p_2627)
        pools_t = defaultdict(FastDayPool, {wd: p.clone() for wd, p in self.base_pools_t.items()})
        pools_p = defaultdict(FastDayPool, {wd: p.clone() for wd, p in self.base_pools_p.items()})

        tracker_traj = NcaabScoreTrajectoryTracker(self.d1_ids)
        tracker_traj.start_new_season("2026-27")
        num_pools: dict[int, dict[str, FastDayPool]] = {
            p_idx: defaultdict(FastDayPool, {wd: p.clone() for wd, p in self.base_num_pools[p_idx].items()})
            for p_idx in (1, 2, 3)
        }

        by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for g in all_2627_games:
            by_date[g["d"]].append(g)

        eval_window_dates = {yesterday_pst, today_pst, tomorrow_pst, day_after_pst} | open_kalshi_dates
        evaluated_window: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]] = []
        total_subset_violations = 0

        for d_iso in sorted(by_date.keys()):
            day_games = by_date[d_iso]
            d_ctx = fpe.get_date_ctx(d_iso)
            wd_up = d_ctx[1]
            need_eval = d_iso in eval_window_dates
            pending_core = []
            pending_num = []

            for g in day_games:
                is_d1_both = (str(g["h_id"]) in self.d1_ids and str(g["a_id"]) in self.d1_ids)
                if not need_eval and not (g.get("completed") and int(g["hp"]) != int(g["ap"]) and is_d1_both):
                    continue

                st = tracker_core.get_matchup_features(g)
                jd = parse_utc_jd(g.get("utc_ts", ""), d_iso)
                tbl = LazyTbl(jd)
                feat, tw_t, tw_p = evaluate_6box_and_astro(g, st, d_ctx, tbl, pools_t, pools_p, need_eval)

                m_rost = tracker_traj.build_matchup_rosters(g)
                num_doc, tw_num_3 = eval_w2_3col_matchup(
                    g, st, m_rost, num_pools, self.num_moments, is_eval=need_eval
                )

                if need_eval and feat is not None and num_doc is not None and is_d1_both:
                    feat["pst_d"] = g.get("pst_d") or d_iso
                    feat["is_d1_both"] = is_d1_both
                    feat["is_kalshi_both"] = (
                        str(g["h_id"]) in self.kalshi_team_ids and str(g["a_id"]) in self.kalshi_team_ids
                    )
                    feat["is_major_conf"] = bool(
                        str(g.get("h_conf") or "") in HIGH_MAJOR_CONF_IDS
                        or str(g.get("a_conf") or "") in HIGH_MAJOR_CONF_IDS
                    )
                    cba = eval_ncaab_gold_cba(feat)
                    total_subset_violations += verify_subset_invariant(cba)
                    hyb = compute_hybrid_annotations(feat, cba, num_doc)
                    evaluated_window.append((feat, cba, num_doc, hyb))

                if g.get("completed") and int(g["hp"]) != int(g["ap"]) and is_d1_both:
                    pending_core.append((wd_up, tw_t, tw_p))
                    pending_num.append(tw_num_3)

            for wd, tw_t, tw_p in pending_core:
                pools_t[wd].append(tw_t)
                pools_p[wd].append(tw_p)
            for tw3 in pending_num:
                for p_idx, (wd_p, row_p) in tw3.items():
                    num_pools[p_idx][wd_p].append(row_p)

            tracker_core.ingest_completed_day(day_games)
            tracker_traj.ingest_completed_day(day_games)

        assert total_subset_violations == 0, f"CRITICAL: subsetViolations={total_subset_violations} != 0"
        self.subset_violations = total_subset_violations
        self.live_open_matched_count = open_matched_cnt
        self.live_open_unmatched_count = open_unmatched_cnt
        self.open_kalshi_markets_count = int(kalshi_stats.get("open_markets_count", 0))
        self.kalshi_market_pages_fetched = int(kalshi_stats.get("open_market_pages", 0))

        target_pst_set = {today_pst, tomorrow_pst}
        candidate_rows: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any] | None, bool]] = []
        ob_tickers: list[str] = []

        for feat, cba, num_doc, hyb in evaluated_window:
            qualifies = bool(cba["is_a"] or hyb["union_num_b"])
            if not qualifies:
                continue
            krec = espn_id_to_kalshi_rec.get(str(feat["id"]))
            kalshi_d_iso = krec["kalshi"]["d_iso"] if krec else ""
            in_target_window = (
                feat.get("pst_d") in target_pst_set
                or feat["d"] in target_pst_set
                or kalshi_d_iso in target_pst_set
            )
            is_future_open_kalshi = bool(
                (not in_target_window)
                and krec is not None
                and (not feat["completed"])
                and kalshi_d_iso > tomorrow_pst
            )
            if not in_target_window and not is_future_open_kalshi:
                continue

            target_pk = cba["pick"] if cba["is_a"] else num_doc["pk_3col"]
            if krec is not None and not feat["completed"]:
                ish = target_pk == feat["h"]
                km = krec["home_kalshi"] if ish else krec["away_kalshi"]
                if km and km.get("status") in ("open", "active") and km.get("ticker") and in_target_window:
                    ob_tickers.append(km["ticker"])
            candidate_rows.append((feat, cba, num_doc, hyb, krec, in_target_window))

        orderbooks = fetch_kalshi_orderbooks(ob_tickers)

        active_signals: list[dict[str, Any]] = []
        upcoming_lookahead_signals: list[dict[str, Any]] = []
        completed_today_signals: list[dict[str, Any]] = []
        unlisted_d1_signals: list[dict[str, Any]] = []

        for feat, cba, num_doc, hyb, krec, in_target_window in candidate_rows:
            is_core = bool(cba["is_a"])
            pk = cba["pick"] if is_core else num_doc["pk_3col"]
            ish = pk == feat["h"]
            sv = get_side_view(feat, pk)
            ep_v = feat["h_ep_tot"] if ish else feat["a_ep_tot"]
            ef_v = feat["h_ef_tot"] if ish else feat["a_ef_tot"]
            ed_v = feat["h_ed_tot"] if ish else feat["a_ed_tot"]

            km = (krec["home_kalshi"] if ish else krec["away_kalshi"]) if krec else None
            et = krec["kalshi"]["event_ticker"] if krec else self.espn_game_id_to_kalshi_ticker.get(str(feat["id"]), "")
            kalshi_d = krec["kalshi"]["d_iso"] if krec else feat["d"]
            mkt_ticker = km["ticker"] if km else ""
            raw_mkt_status = km["status"] if km else "unlisted"
            mkt_status = "active" if raw_mkt_status in ("open", "active") else raw_mkt_status

            yb = int(km["yes_bid"]) if km else 0
            ya = int(km["yes_ask"]) if km else 0
            ob = orderbooks.get(mkt_ticker) or {}
            if ob.get("ob_yes_bid") is not None:
                yb = int(ob["ob_yes_bid"])
            if ob.get("ob_yes_ask") is not None:
                ya = int(ob["ob_yes_ask"])

            spread = (ya - yb) if (ya > 0 and ya >= yb) else None
            is_active_mkt = mkt_status == "active" and ya > 0
            maker_px = (yb + 1) if (is_active_mkt and spread is not None and spread >= 2 and yb > 0) else ya
            taker_fee = kalshi_taker_fee_cents(ya) if is_active_mkt else 0.0
            maker_fee = kalshi_maker_fee_cents(maker_px) if (is_active_mkt and maker_px > 0) else 0.0
            exec_fee = maker_fee if (is_active_mkt and spread is not None and spread >= 2 and yb > 0) else taker_fee

            eff_model_prob = cba["model_prob"] if is_core else num_doc["num_prob"]
            gross_edge = round(eff_model_prob - ya, 2) if is_active_mkt else None
            net_edge = round(eff_model_prob - maker_px - exec_fee, 2) if (is_active_mkt and maker_px > 0) else None
            taker_net_edge = round(eff_model_prob - ya - taker_fee, 2) if is_active_mkt else None
            max_buy_ok = bool(is_active_mkt and 0 < ya <= NCAAB_MAX_BUY_CENTS)

            rec_max_c = int(hyb["recommended_max_kalshi_cents"])
            within_rec_max = bool(is_active_mkt and rec_max_c > 0 and ya <= rec_max_c)

            eff_tier = cba["grade"] if is_core else "B"
            eff_tier_label = TIER_LABELS[cba["grade"]] if is_core else "⚡ UNION_NUM_B"
            eff_source = cba["source"] if is_core else "UNION_NUM_B"

            sig_obj: dict[str, Any] = {
                "sport": "NCAAB",
                "series_ticker": NCAAB_KALSHI_SERIES,
                "event_ticker": et,
                "market_ticker": mkt_ticker,
                "ticker": mkt_ticker,
                "side": "yes",
                "pick": pk,
                "pick_kalshi_name": km["name"] if km else pk,
                "pick_code": km["code"] if km else (feat["h_abbr"] if ish else feat["a_abbr"]),
                "is_home_pick": hyb["is_home_pick"],
                "tier": eff_tier,
                "grade": cba["grade"],  # Untouched NCAAB_CORE grade ("C"|"B"|"A"|"")
                "core_tier": cba["grade"],
                "core_pick": cba["pick"],
                "core_all_pick": feat["pk_m16"],
                "tier_label": eff_tier_label,
                # Untouched NCAAB_CORE C ⊂ B ⊂ A boolean flags (subsetViolations == 0)
                "is_c": cba["is_c"],
                "is_b": cba["is_b"],
                "is_a": cba["is_a"],
                "source": eff_source,
                "deg1_lock": NCAAB_DEG1,
                "deg1_zodiac": NCAAB_ZODIAC,
                "date": kalshi_d,
                "pst_date": feat.get("pst_d") or feat["d"],
                "espn_date": feat["d"],
                "utc_ts": feat.get("utc_ts", ""),
                "espn_game_id": str(feat["id"]),
                "espn_status": feat["status"],
                "completed": bool(feat["completed"]),
                "in_play": bool((not feat["completed"]) and feat["status"] != "STATUS_SCHEDULED"),
                "neutral_site": bool(feat["neutral"]),
                "tourney_note": feat.get("tourney_note", ""),
                "home_team": feat["h"],
                "away_team": feat["a"],
                "home_abbr": feat["h_abbr"],
                "away_abbr": feat["a_abbr"],
                "matchup": f"{feat['a']} {'vs' if feat['neutral'] else '@'} {feat['h']}",
                "score": f"{feat['ap']}-{feat['hp']}" if (feat["completed"] or feat["status"] != "STATUS_SCHEDULED") else None,
                "actual_winner": feat["aw"] or None,
                "result": ("WIN" if pk == feat["aw"] else "LOSS") if (feat["completed"] and feat["aw"]) else None,
                "log5": sv["l5"],
                "neutral_log5": sv["nl5"],
                "adj_em_diff": sv["em_d"],
                "model_prob": eff_model_prob,
                "ele_p": ep_v,
                "ele_final": ef_v,
                "ele_dyn": ed_v,
                "warm_1xxx": sv["p1xxx"],
                "cold_0xxx": sv["p0xxx"],
                "bipolar_0011": sv["p0011"],
                "market_status": mkt_status,
                "yes_bid": yb if is_active_mkt else None,
                "yes_ask": ya if is_active_mkt else None,
                "spread": spread if is_active_mkt else None,
                "tradeable_spread_le_6c": bool(is_active_mkt and spread is not None and spread <= 6),
                "maker_entry_cents": maker_px if is_active_mkt else None,
                "gross_edge": gross_edge,
                "taker_fee_cents": taker_fee if is_active_mkt else None,
                "maker_fee_cents": maker_fee if is_active_mkt else None,
                "net_edge": net_edge,
                "taker_net_edge": taker_net_edge,
                "best_yes_bid_qty": ob.get("best_yes_bid_qty", 0.0),
                "best_yes_ask_qty": ob.get("best_yes_ask_qty", 0.0),
                "top5_yes_bid_depth": ob.get("top5_yes_bid_depth", 0.0),
                "top5_yes_ask_depth": ob.get("top5_yes_ask_depth", 0.0),
                "volume": float(km.get("volume") or 0.0) if km else 0.0,
                "open_interest": float(km.get("oi") or 0.0) if km else 0.0,
                "max_buy_c": NCAAB_MAX_BUY_CENTS,
                "max_buy_ok": max_buy_ok,
                "max_buy_c_le_88": max_buy_ok,
                "exchange_shard": NCAAB_EXCHANGE_SHARD,
                "mve_exchange_shard": NCAAB_MVE_EXCHANGE_SHARD,
                "mve_eligible": True,
                "is_yes_only": False,
                # Additive V3.1 Hybrid 12+1 W2_3COL fields & price-cap guards
                "hybrid_action": hyb["hybrid_action"],
                "sniper_lock": hyb["sniper_lock"],
                "union_num_b": hyb["union_num_b"],
                "tier_a_promoted": hyb["tier_a_promoted"],
                "veto_tier_a_clash": hyb["veto_tier_a_clash"],
                "slump_pillar_risk": hyb["slump_pillar_risk"],
                "ens_union_elite": hyb["ens_union_elite"],
                "recommended_max_kalshi_cents": rec_max_c,
                "within_recommended_max_cents": within_rec_max,
                "num_roster12": num_doc,
            }

            if not in_target_window:
                if mkt_ticker and mkt_status == "active":
                    upcoming_lookahead_signals.append(sig_obj)
            elif feat["completed"] or mkt_status in ("settled", "finalized", "closed"):
                if mkt_ticker:
                    completed_today_signals.append(sig_obj)
            elif mkt_ticker and mkt_status == "active":
                active_signals.append(sig_obj)
            else:
                unlisted_d1_signals.append(sig_obj)

        sort_key = lambda s: (
            0 if s["is_c"] else (1 if s["sniper_lock"] else (2 if s["union_num_b"] else (3 if s["is_b"] else 4))),
            s["date"],
            -(s["model_prob"] or 0.0),
            s["event_ticker"],
        )
        active_signals.sort(key=sort_key)
        upcoming_lookahead_signals.sort(key=lambda s: (s["date"], sort_key(s)))
        completed_today_signals.sort(key=sort_key)
        unlisted_d1_signals.sort(key=sort_key)

        core_signals = [s for s in active_signals if s["is_a"]]
        ens_union_elite_signals = [s for s in active_signals if s["ens_union_elite"]]
        sniper_lock_signals = [s for s in active_signals if s["sniper_lock"] or s["tier_a_promoted"]]
        union_num_b_signals = [s for s in active_signals if s["union_num_b"]]

        tier_counts = {
            "C": sum(1 for s in core_signals if s["is_c"]),
            "B": sum(1 for s in core_signals if s["is_b"]),
            "A": sum(1 for s in core_signals if s["is_a"]),
        }

        generated_utc = utc_now_iso()
        payload: dict[str, Any] = {
            "status": "ok",
            "version": "3.1.0",
            "service": "NCAAB-FUSION-SIGNAL",
            "sport": "NCAAB",
            "series_ticker": NCAAB_KALSHI_SERIES,
            "engine": "ncaab_gold_cba + ncaab_num_roster12 (12+1 W2_3COL)",
            "deg1_lock": NCAAB_DEG1,
            "deg1_ecliptic_lon": NCAAB_ECLIPTIC_LON,
            "deg1_zodiac": NCAAB_ZODIAC_DISPLAY,
            "deg1_element": NCAAB_ELEMENT,
            "subset_violations": total_subset_violations,
            "exchange_shard": NCAAB_EXCHANGE_SHARD,
            "mve_exchange_shard": NCAAB_MVE_EXCHANGE_SHARD,
            "mve_eligible": True,
            "is_yes_only": False,
            "max_buy_c": NCAAB_MAX_BUY_CENTS,
            "generated_at_utc": generated_utc,
            "pst_window": {
                "timezone": "America/Los_Angeles",
                "today_pst": today_pst,
                "tomorrow_pst": tomorrow_pst,
            },
            "counts": {
                "active_kalshi_signals": len(active_signals),
                "upcoming_lookahead_signals": len(upcoming_lookahead_signals),
                "core_active_signals": len(core_signals),
                "ens_union_elite": len(ens_union_elite_signals),
                "sniper_lock": sum(1 for s in active_signals if s["sniper_lock"]),
                "tier_a_promoted": sum(1 for s in active_signals if s["tier_a_promoted"]),
                "union_num_b": len(union_num_b_signals),
                "vetoed_tier_a_clash": sum(1 for s in active_signals if s["veto_tier_a_clash"]),
                "slump_pillar_risk": sum(1 for s in active_signals if s["slump_pillar_risk"]),
                "within_recommended_max_cents": sum(1 for s in active_signals if s["within_recommended_max_cents"]),
                "within_max_buy_88c": sum(1 for s in active_signals if s["max_buy_ok"]),
                "tier_c": tier_counts["C"],
                "tier_b": tier_counts["B"],
                "tier_a": tier_counts["A"],
                "completed_window_signals": len(completed_today_signals),
                "unlisted_d1_signals": len(unlisted_d1_signals),
                "open_kalshi_markets_count": kalshi_stats["open_markets_count"],
                "kalshi_market_pages_fetched": kalshi_stats["open_market_pages"],
                "live_open_kalshi_matched_events": open_matched_cnt,
                "live_open_kalshi_unmatched_events": open_unmatched_cnt,
                "live_unmatched_kalshi_events": open_unmatched_cnt,
            },
            "signals": active_signals,
            "upcoming_lookahead_signals": upcoming_lookahead_signals,
            "core_signals": core_signals,
            "ens_union_elite_signals": ens_union_elite_signals,
            "sniper_lock_signals": sniper_lock_signals,
            "union_num_b_signals": union_num_b_signals,
            "completed_today_signals": completed_today_signals,
            "unlisted_d1_signals": unlisted_d1_signals,
        }

        tmp_shard = f"{SHARD_FILE}.tmp.{os.getpid()}"
        with open(tmp_shard, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp_shard, SHARD_FILE)

        return payload

    def get_health_payload(self) -> dict[str, Any]:
        swe_ok, swe_probe = check_pyswisseph_health()
        rss_mb, rss_bytes = get_memory_rss()
        with self._lock:
            last_sync = self.last_sync_utc
            sync_cnt = self.sync_count
            sub_v = self.subset_violations
            open_cnt = self.live_open_matched_count
            open_unm = self.live_open_unmatched_count
            open_mkts = self.open_kalshi_markets_count
            mkt_pages = self.kalshi_market_pages_fetched
            active_sigs = self.cached_payload.get("signals") or []
            counts = self.cached_payload.get("counts") or {}
        ok = bool(swe_ok and NCAAB_DEG1 == 74 and sub_v == 0)
        return {
            "status": "ok" if ok else "degraded",
            "version": "3.1.0",
            "service": "NCAAB-FUSION-SIGNAL",
            "series_ticker": NCAAB_KALSHI_SERIES,
            "deg1_lock": NCAAB_DEG1,
            "deg1_ecliptic_lon": NCAAB_ECLIPTIC_LON,
            "deg1_zodiac": NCAAB_ZODIAC,
            "deg1_element": NCAAB_ELEMENT,
            "pyswisseph_ok": swe_ok,
            "pyswisseph_probe": swe_probe,
            "num_roster12_ok": True,
            "subset_violations": sub_v,
            "last_sync_utc": last_sync,
            "sync_count": sync_cnt,
            "mapped_events_count": len(self.espn_game_id_to_kalshi_ticker),
            "historical_mapped_events_count": self.historical_mapped_count,
            "live_open_mapped_events_count": open_cnt,
            "live_open_unmatched_events_count": open_unm,
            "open_kalshi_markets_count": open_mkts,
            "kalshi_market_pages_fetched": mkt_pages,
            "active_signals_count": len(active_sigs),
            "tier_counts": {
                "C": counts.get("tier_c", 0),
                "B": counts.get("tier_b", 0),
                "A": counts.get("tier_a", 0),
                "ENS_UNION_ELITE": counts.get("ens_union_elite", 0),
                "SNIPER_LOCK": counts.get("sniper_lock", 0),
                "UNION_NUM_B": counts.get("union_num_b", 0),
            },
            "memory_rss_mb": rss_mb,
            "memory_rss_bytes": rss_bytes,
            "exchange_shard": NCAAB_EXCHANGE_SHARD,
            "mve_exchange_shard": NCAAB_MVE_EXCHANGE_SHARD,
            "max_buy_c": NCAAB_MAX_BUY_CENTS,
        }

    def get_signals_payload(self, regime_filter: str = "", window_filter: str = "") -> dict[str, Any]:
        with self._lock:
            doc = copy.deepcopy(self.cached_payload)
        wf = (window_filter or "").strip().lower()
        if wf in ("all_open", "lookahead"):
            doc["signals"] = list(doc.get("signals") or []) + list(doc.get("upcoming_lookahead_signals") or [])
        rf = (regime_filter or "").strip().lower()
        if rf == "core":
            doc["signals"] = [s for s in doc.get("signals", []) if s.get("is_a")]
        elif rf in ("ens_union_elite", "elite"):
            doc["signals"] = [s for s in doc.get("signals", []) if s.get("ens_union_elite")]
        elif rf == "sniper_lock":
            doc["signals"] = [s for s in doc.get("signals", []) if s.get("sniper_lock") or s.get("tier_a_promoted")]
        elif rf in ("union_num_b", "road_hunter"):
            doc["signals"] = [s for s in doc.get("signals", []) if s.get("union_num_b")]
        return doc


SERVICE: NcaabSignalEngineService | None = None


class NcaabRequestHandler(BaseHTTPRequestHandler):
    server_version = "NCAABFusionSignal/3.1"

    def _send_json(self, code: int, data: dict[str, Any]) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()
        self.wfile.write(raw)

    def _send_static_file(self, rel_path: str) -> None:
        safe_rel = os.path.normpath(rel_path).lstrip("/")
        full_path = os.path.abspath(os.path.join(STATIC_DIR, safe_rel))
        if not full_path.startswith(os.path.abspath(STATIC_DIR)) or not os.path.isfile(full_path):
            self._send_json(404, {"error": "static_file_not_found", "path": rel_path})
            return
        ctype, _ = mimetypes.guess_type(full_path)
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype = f"{ctype}; charset=utf-8"
        with open(full_path, "rb") as f:
            raw = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def do_GET(self) -> None:
        assert SERVICE is not None
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/api/health", "/healthz", "/api/healthz"):
            hp = SERVICE.get_health_payload()
            self._send_json(200 if hp["status"] == "ok" else 503, hp)
            return

        if path in (
            "/api/signals/today",
            "/api/signals",
            "/api/signals/all",
            "/api/ncaab/signals",
            "/shards/latest_ncaab_signals.json",
        ):
            regime_q = qs.get("regime", [""])[0]
            window_q = qs.get("window", [""])[0]
            self._send_json(200, SERVICE.get_signals_payload(regime_q, window_q))
            return

        if path == "/api/info":
            hp = SERVICE.get_health_payload()
            self._send_json(
                200,
                {
                    "service": "NCAAB-FUSION-SIGNAL",
                    "version": "3.1.0",
                    "engine": "ncaab_gold_cba + ncaab_num_roster12 (12+1 W2_3COL)",
                    "deg1_lock": NCAAB_DEG1,
                    "deg1_zodiac": NCAAB_ZODIAC_DISPLAY,
                    "endpoints": {
                        "dashboard": "/",
                        "health": "/api/health",
                        "signals_today": "/api/signals/today",
                        "sync": "POST /api/sync",
                        "fallback_shard": "/shards/latest_ncaab_signals.json",
                    },
                    "health": hp,
                },
            )
            return

        if path == "/":
            if qs.get("format", [""])[0] == "json":
                self._send_json(200, SERVICE.get_health_payload())
                return
            index_path = os.path.join(STATIC_DIR, "index.html")
            if os.path.isfile(index_path):
                self._send_static_file("index.html")
                return
            self._send_json(200, SERVICE.get_health_payload())
            return

        if path.startswith("/static/"):
            self._send_static_file(path[len("/static/"):])
            return

        self._send_json(404, {"error": "not_found", "path": path})

    def do_POST(self) -> None:
        assert SERVICE is not None
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path == "/api/sync":
            content_len = int(self.headers.get("Content-Length") or 0)
            if content_len > 0:
                _ = self.rfile.read(min(content_len, 65536))
            qs = urllib.parse.parse_qs(parsed.query)
            strict_429 = qs.get("strict_429", ["0"])[0] == "1"
            synced, res = SERVICE.trigger_sync(force_bypass_cooldown=False)
            code = 200 if (synced or not strict_429) else 429
            self._send_json(code, res)
            return

        self._send_json(404, {"error": "not_found", "path": path})

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[{utc_now_iso()}] {self.address_string()} - {fmt % args}", flush=True)


def _background_refresh_loop(svc: NcaabSignalEngineService) -> None:
    try:
        _, sync_res = svc.trigger_sync(force_bypass_cooldown=True)
        print(f"[{utc_now_iso()}] Initial sync complete: {json.dumps(sync_res)}", flush=True)
    except Exception as exc:
        print(f"[{utc_now_iso()}] Initial sync fallback to cached shard ({exc})", flush=True)
    while True:
        time.sleep(max(65.0, AUTO_SYNC_INTERVAL_SECONDS))
        try:
            svc.trigger_sync(force_bypass_cooldown=False)
        except Exception as exc:
            print(f"[{utc_now_iso()}] Background sync warning: {exc}", flush=True)


def run_server(host: str = "0.0.0.0", port: int = PORT) -> None:
    global SERVICE
    t0 = time.monotonic()
    print(
        f"[{utc_now_iso()}] Booting NCAAB-FUSION-SIGNAL v3.1 (`DEG1={NCAAB_DEG1}` / `{NCAAB_ZODIAC_DISPLAY}` / `12+1 W2_3COL`)...",
        flush=True,
    )
    SERVICE = NcaabSignalEngineService()

    if os.path.exists(SHARD_FILE):
        try:
            with open(SHARD_FILE, "r", encoding="utf-8") as f:
                SERVICE.cached_payload = json.load(f)
            SERVICE.last_sync_utc = SERVICE.cached_payload.get("generated_at_utc")
        except Exception:
            pass

    httpd = ThreadingHTTPServer((host, port), NcaabRequestHandler)
    bg = threading.Thread(target=_background_refresh_loop, args=(SERVICE,), daemon=True)
    bg.start()
    rss_mb, _ = get_memory_rss()
    print(
        f"[{utc_now_iso()}] Listening on http://{host}:{port} "
        f"(boot={round((time.monotonic()-t0)*1000)}ms, rss={rss_mb}MB)",
        flush=True,
    )
    httpd.serve_forever()


if __name__ == "__main__":
    run_server()
