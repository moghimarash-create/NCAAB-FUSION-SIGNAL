#!/usr/bin/env python3
r"""
Additive Symmetric `12+1 W2_SYM / W2_3COL` D1 Score-Trajectory & 3-Pillar Engine
for `NCAAB-FUSION-SIGNAL` (`src/ncaab_num_roster12.py`).

STRICT ARCHITECTURAL & SAFETY INVARIANTS:
1. 100% Additive: NEVER mutates `NCAAB_CORE` (`eval_ncaab_gold_cba`: `👑 Tier C ⊂ ⭐ Tier B ⊂ 🟢 Tier A`
   or `pk_m16`), and NEVER vetoes `CORE Tier C` or `CORE Tier B` directional picks.
2. Locked to `NCAAB_DEG1 = 74` (`14° GEMINI` / `74.0°` ecliptic longitude / `AIR`).
3. Strictly Causal (`d < g['d']`, i.e., `<= g-1` completed D1-vs-D1 games only; non-D1 exhibitions
   excluded so D-II/NAIA blowouts cannot distort D1 efficiency or slump metrics).
4. Zero Artificial Skew inside Numerical Referee: `earth_veto` and `not hfav` (`t1`) removed;
   all standardization moments & tier thresholds locked strictly on `Train` (`d <= 2026-02-15`).
5. Exposes the 4 Verified Hybrid Modes & Risk Caps:
   - `⚡ UNION_NUM_B`: Standalone `NUM_3COL Tier B` on `CORE`-skipped games (approved `<= 78¢`)
   - `🎯 SNIPER_LOCK` (`CORE B/C ∩ NUM_A`) & `🎯 TIER_A_PROMOTED` (`CORE A\B ∩ NUM_A`) (approved `<= 78¢`)
   - `🛡️ VETO_TIER_A_ONLY` (`veto_tier_a_clash` on `CORE A\B` clashes / `PillarsForCore <= 1/3`)
   - `⚠ SLUMP_PILLAR_RISK` (`PillarsForCore <= 1/3` & `D1 Slump < -2.0` pts -> strict `<= 65¢` cap)
   - `🔥 ENS_UNION_ELITE` (`🛡️ VETO_TIER_A_ONLY + ⚡ UNION_NUM_B`)
"""
from __future__ import annotations

import datetime
import json
import math
import os
from collections import defaultdict
from typing import Any

import numpy as np
import pytz

from src import astro_ephemeris_core as fpe
from src.ncaab_config import NCAAB_DEG1, NCAAB_ECLIPTIC_LON, NCAAB_ZODIAC, egem
from src.step2b_build_ncaab_features import (
    FastDayPool,
    LazyTbl,
    NcaabEfficiencyTracker,
    auto_filter_fast,
    cached_fawe,
    calc_gf_fin,
    calc_pwr,
    geo_code_from_ef,
)

assert NCAAB_DEG1 == 74 and NCAAB_ECLIPTIC_LON == 74.0 and NCAAB_ZODIAC == "14 GEMINI"

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATA_DIR = os.environ.get("NCAAB_DATA_DIR", os.path.join(ROOT_DIR, "data"))
NUM_STATE_FILE = os.path.join(DATA_DIR, "ncaab_num_roster12_state.json")

BASE_PTS: float = 72.5
BASE_ATR: float = 9.5
ATR_FLOOR: float = 5.5
TRAIN_LOCK_END_DATE: str = "2026-02-15"

# 13 deterministic numerical entities:
# #0 Club (24) + Starters #1..#5 [36,34,32,30,28] + Rotation #6..#8 [24,20,16] (sum #1..#8 = 220) + Bench #9..#12 [10,8,6,4]
BASE_MPG_13: tuple[float, ...] = (
    24.0,  # #0 Club: SMA15_PF (or season-to-date SMA_PF if <15 games)
    36.0,  # #1 Starter PG: O_T (Expected Matchup Score Anchor)
    34.0,  # #2 Starter SG: C_prev (Last Game D1 Score)
    32.0,  # #3 Starter SF: P_T = (H_prev + L_prev + C_prev) / 3.0 (3-Game Score Pivot)
    30.0,  # #4 Starter PF: O_T * exp(+0.50 * ATR10_T / O_T)
    28.0,  # #5 Starter C : O_T * exp(+1.00 * ATR10_T / O_T)
    24.0,  # #6 Rotation 6: H_prev (3-Game High Ceiling)
    20.0,  # #7 Rotation 7: L_prev (3-Game Floor Resilience)
    16.0,  # #8 Rotation 8: O_T * exp(-0.50 * ATR10_T / O_T) (2H Shooting-Slump / Downside Floor)
    10.0,  # #9 Bench 9   : max(Pts_{g-1..g-5}) (5-Game High)
    8.0,   # #10 Bench 10 : min(Pts_{g-1..g-5}) (5-Game Low)
    6.0,   # #11 Bench 11 : 72.5 + (SMA10_PF - SMA10_PA_own) (10-Game Net Margin Level)
    4.0,   # #12 Bench 12 : EMA5_PF (Fast 5-Game Momentum)
)

SLOT_LABELS_13: tuple[str, ...] = (
    "#0 Club (SMA15_PF)",
    "#1 O_T (Matchup Anchor)",
    "#2 C_prev (Last D1 Pts)",
    "#3 P_T (3G Score Pivot)",
    "#4 Upper +0.5 ATR",
    "#5 Upper +1.0 ATR",
    "#6 H_prev (3G High)",
    "#7 L_prev (3G Floor)",
    "#8 Slump Floor (-0.5 ATR)",
    "#9 5G Ceiling",
    "#10 5G Floor",
    "#11 Net10 Margin Lvl",
    "#12 EMA5 Momentum",
)

# Default Train-locked (`2025-11-03 .. 2026-02-15`, N=4,434 D1 games) standardization moments
DEFAULT_TRAIN_MOMENTS: dict[str, float] = {
    "mu_p1": 0.228276,
    "sd_p1": 0.330267,
    "mu_p2": 0.222323,
    "sd_p2": 0.325975,
    "mu_p3": 0.231050,
    "sd_p3": 0.330680,
    "mu_traj": 3.683418,
    "sd_traj": 8.621658,
    "mu_fl8": 4.897149,
    "sd_fl8": 8.767354,
}

STATE_TO_TZ_NAME: dict[str, str] = {
    "CA": "America/Los_Angeles", "WA": "America/Los_Angeles", "OR": "America/Los_Angeles", "NV": "America/Los_Angeles",
    "AZ": "America/Phoenix",
    "CO": "America/Denver", "UT": "America/Denver", "NM": "America/Denver", "WY": "America/Denver",
    "MT": "America/Denver", "ID": "America/Denver",
    "TX": "America/Chicago", "OK": "America/Chicago", "KS": "America/Chicago", "NE": "America/Chicago",
    "SD": "America/Chicago", "ND": "America/Chicago", "MN": "America/Chicago", "IA": "America/Chicago",
    "MO": "America/Chicago", "AR": "America/Chicago", "LA": "America/Chicago", "WI": "America/Chicago",
    "IL": "America/Chicago", "MS": "America/Chicago", "AL": "America/Chicago", "TN": "America/Chicago",
    "HI": "Pacific/Honolulu",
    "AK": "America/Anchorage",
    "PR": "America/Puerto_Rico", "VI": "America/St_Thomas",
}
_TZ_OBJ_CACHE: dict[str, Any] = {}


def get_campus_tz(state_str: str, city_str: str = "") -> Any:
    st = (state_str or "").strip().upper()
    tz_name = STATE_TO_TZ_NAME.get(st, "America/New_York")
    city_low = (city_str or "").strip().lower()
    if st == "TN" and city_low in ("knoxville", "chattanooga", "johnson city", "bristol"):
        tz_name = "America/New_York"
    elif st == "KY" and city_low in ("bowling green", "murray", "paducah", "owensboro"):
        tz_name = "America/Chicago"
    tz = _TZ_OBJ_CACHE.get(tz_name)
    if tz is None:
        tz = pytz.timezone(tz_name)
        _TZ_OBJ_CACHE[tz_name] = tz
    return tz


def get_utc_and_campus_ephemeris(utc_ts: str, d_iso: str, state_str: str, city_str: str):
    """
    Returns `(d_ctx_utc, tbl_utc, d_ctx_loc, tbl_loc, loc_tz_name)` strictly from scheduled tipoff & venue.
    - Pillar 1 (`TIPOFF_UTC`): Tipoff UTC Julian day + UTC calendar date context.
    - Pillar 2 (`CAMPUS_LOCAL`): Arena/Campus local calendar date context + Campus Local Solar Julian day.
    """
    tz_loc = get_campus_tz(state_str, city_str)
    tz_name = getattr(tz_loc, "zone", "America/New_York")
    if utc_ts and len(utc_ts) >= 16 and "T" in utc_ts:
        try:
            dt_utc = datetime.datetime.fromisoformat(utc_ts.replace("Z", "+00:00"))
            if dt_utc.tzinfo is None:
                dt_utc = dt_utc.replace(tzinfo=datetime.timezone.utc)
            jd_utc = fpe.swe.julday(
                dt_utc.year, dt_utc.month, dt_utc.day,
                dt_utc.hour + dt_utc.minute / 60.0,
            )
            utc_d_iso = dt_utc.date().isoformat()
            dt_loc = dt_utc.astimezone(tz_loc)
            loc_d_iso = dt_loc.date().isoformat()
            jd_loc_solar = fpe.swe.julday(
                dt_loc.year, dt_loc.month, dt_loc.day,
                dt_loc.hour + dt_loc.minute / 60.0,
            )
            return (
                fpe.get_date_ctx(utc_d_iso),
                LazyTbl(jd_utc),
                fpe.get_date_ctx(loc_d_iso),
                LazyTbl(jd_loc_solar),
                tz_name,
            )
        except Exception:
            pass
    y, m, d = map(int, d_iso.split("-"))
    jd_u = fpe.swe.julday(y, m, d, 23.0)
    jd_l = fpe.swe.julday(y, m, d, 18.0)
    ctx = fpe.get_date_ctx(d_iso)
    return ctx, LazyTbl(jd_u), ctx, LazyTbl(jd_l), tz_name


class NcaabScoreTrajectoryTracker:
    """
    Strictly causal (`d < g['d']`, zero lookahead) NCAAB 40-minute Score/Pace Roster Tracker
    across all 365 D1 schools (`BASE_PTS = 72.5`, `BASE_ATR = 9.5`, `ATR_FLOOR = 5.5`).
    Excludes non-D1 exhibition/D2/NAIA games so weak non-D1 blowouts cannot distort D1 anchors.
    """
    def __init__(self, d1_ids: set[str]):
        self.d1_ids = d1_ids
        self.season: str | None = None
        self.hist: dict[str, list[dict[str, float]]] = defaultdict(list)

    def start_new_season(self, season_lbl: str) -> None:
        self.season = season_lbl
        self.hist = defaultdict(list)

    def _causal_season_pa_prior(self, tid: str) -> float:
        arr = self.hist.get(tid) or []
        n = len(arr)
        if n == 0:
            return BASE_PTS
        obs_pa = sum(x["pa"] for x in arr) / n
        if n < 3:
            return (n * obs_pa + (3 - n) * BASE_PTS) / 3.0
        return obs_pa

    def ingest_completed_day(self, day_games: list[dict[str, Any]]) -> None:
        """Commit completed D1-vs-D1 games strictly at end of day (`d < next_d`)."""
        pre_day_pa: dict[str, float] = {}
        touched_ids: set[str] = set()
        valid_games: list[tuple[str, str, float, float]] = []

        for g in day_games:
            if not g.get("completed"):
                continue
            hp, ap = int(g["hp"]), int(g["ap"])
            if hp == ap or (hp == 0 and ap == 0):
                continue
            hid, aid = str(g["h_id"]), str(g["a_id"])
            if hid not in self.d1_ids or aid not in self.d1_ids:
                continue
            touched_ids.add(hid)
            touched_ids.add(aid)
            valid_games.append((hid, aid, float(hp), float(ap)))

        for tid in touched_ids:
            pre_day_pa[tid] = self._causal_season_pa_prior(tid)

        for hid, aid, hp, ap in valid_games:
            h_prev_pf = self.hist[hid][-1]["pf"] if self.hist[hid] else BASE_PTS
            a_prev_pf = self.hist[aid][-1]["pf"] if self.hist[aid] else BASE_PTS

            self.hist[hid].append({
                "pf": hp,
                "pa": ap,
                "adj_diff": hp - pre_day_pa[aid],
                "rng": abs(hp - h_prev_pf),
            })
            self.hist[aid].append({
                "pf": ap,
                "pa": hp,
                "adj_diff": ap - pre_day_pa[hid],
                "rng": abs(ap - a_prev_pf),
            })

    def _team_rolling_stats(self, tid: str) -> dict[str, Any]:
        arr = self.hist.get(tid) or []
        n = len(arr)
        if n < 3:
            if n == 0:
                ema5_pf = sma10_pf = sma15_pf = ema5_pa = sma10_pa = BASE_PTS
                sos_adj = 0.0
                h_prev = l_prev = c_prev = p_t = h5 = l5 = BASE_PTS
            else:
                w_obs = n / 3.0
                w_base = (3 - n) / 3.0
                mean_pf = sum(x["pf"] for x in arr) / n
                mean_pa = sum(x["pa"] for x in arr) / n
                mean_adj = sum(x["adj_diff"] for x in arr) / n
                ema5_pf = sma10_pf = sma15_pf = w_obs * mean_pf + w_base * BASE_PTS
                ema5_pa = sma10_pa = w_obs * mean_pa + w_base * BASE_PTS
                sos_adj = w_obs * mean_adj
                c_prev = w_obs * arr[-1]["pf"] + w_base * BASE_PTS
                h_prev = w_obs * max(x["pf"] for x in arr) + w_base * BASE_PTS
                l_prev = w_obs * min(x["pf"] for x in arr) + w_base * BASE_PTS
                p_t = (h_prev + l_prev + c_prev) / 3.0
                h5, l5 = h_prev, l_prev
            return {
                "gp_d1": n,
                "warmup_fallback": True,
                "ema5_pf": ema5_pf,
                "sma10_pf": sma10_pf,
                "sma15_pf": sma15_pf,
                "ema5_pa": ema5_pa,
                "sma10_pa": sma10_pa,
                "sos_adj": sos_adj,
                "atr10": BASE_ATR,
                "atr20": BASE_ATR,
                "h_prev": h_prev,
                "l_prev": l_prev,
                "c_prev": c_prev,
                "p_t": p_t,
                "h5": h5,
                "l5": l5,
            }

        pf_list = [x["pf"] for x in arr]
        pa_list = [x["pa"] for x in arr]
        adj_list = [x["adj_diff"] for x in arr]
        rng_list = [x["rng"] for x in arr]

        alpha = 2.0 / 6.0
        ema5_pf = pf_list[0]
        ema5_pa = pa_list[0]
        for k in range(1, n):
            ema5_pf = alpha * pf_list[k] + (1.0 - alpha) * ema5_pf
            ema5_pa = alpha * pa_list[k] + (1.0 - alpha) * ema5_pa

        sma10_pf = sum(pf_list[-10:]) / len(pf_list[-10:])
        sma15_pf = sum(pf_list[-15:]) / len(pf_list[-15:])
        sma10_pa = sum(pa_list[-10:]) / len(pa_list[-10:])
        sos_adj = sum(adj_list[-10:]) / len(adj_list[-10:])

        atr10 = max(ATR_FLOOR, sum(rng_list[-10:]) / len(rng_list[-10:]))
        atr20 = max(ATR_FLOOR, sum(rng_list[-20:]) / len(rng_list[-20:]))

        p3 = pf_list[-3:]
        h_prev = max(p3)
        l_prev = min(p3)
        c_prev = pf_list[-1]
        p_t = (h_prev + l_prev + c_prev) / 3.0

        p5 = pf_list[-5:]
        h5 = max(p5)
        l5 = min(p5)

        return {
            "gp_d1": n,
            "warmup_fallback": False,
            "ema5_pf": ema5_pf,
            "sma10_pf": sma10_pf,
            "sma15_pf": sma15_pf,
            "ema5_pa": ema5_pa,
            "sma10_pa": sma10_pa,
            "sos_adj": sos_adj,
            "atr10": atr10,
            "atr20": atr20,
            "h_prev": h_prev,
            "l_prev": l_prev,
            "c_prev": c_prev,
            "p_t": p_t,
            "h5": h5,
            "l5": l5,
        }

    def build_matchup_rosters(self, g: dict[str, Any]) -> dict[str, Any]:
        hid, aid = str(g["h_id"]), str(g["a_id"])
        rh = self._team_rolling_stats(hid)
        ra = self._team_rolling_stats(aid)

        hca = 0.0 if g.get("neutral") else 1.8
        o_home = 0.5 * (rh["ema5_pf"] + ra["sma10_pa"]) + 0.25 * rh["sos_adj"] + hca
        o_away = 0.5 * (ra["ema5_pf"] + rh["sma10_pa"]) + 0.25 * ra["sos_adj"] - hca

        def _make_13(r: dict[str, Any], o_t: float) -> tuple[list[float], list[float]]:
            o_safe = max(35.0, o_t)
            atr10 = r["atr10"]
            lvls = [
                r["sma15_pf"],
                o_safe,
                r["c_prev"],
                r["p_t"],
                o_safe * math.exp(+0.50 * atr10 / o_safe),
                o_safe * math.exp(+1.00 * atr10 / o_safe),
                r["h_prev"],
                r["l_prev"],
                o_safe * math.exp(-0.50 * atr10 / o_safe),
                r["h5"],
                r["l5"],
                max(35.0, BASE_PTS + (r["sma10_pf"] - r["sma10_pa"])),
                r["ema5_pf"],
            ]
            rel_atr = max(0.02, atr10 / o_safe)
            w_eff = [
                BASE_MPG_13[i] / (1.0 + 0.5 * (abs(math.log(max(20.0, lv) / o_safe)) / rel_atr))
                for i, lv in enumerate(lvls)
            ]
            return lvls, w_eff

        h_lvls, h_weff = _make_13(rh, o_home)
        a_lvls, a_weff = _make_13(ra, o_away)

        min_gp = min(rh["gp_d1"], ra["gp_d1"])
        comp_flag = "FULL_5PLUS" if min_gp >= 5 else ("PARTIAL_3_4" if min_gp >= 3 else "WARMUP_LT3")

        return {
            "rh": rh,
            "ra": ra,
            "o_home": o_home,
            "o_away": o_away,
            "h_lvls": h_lvls,
            "a_lvls": a_lvls,
            "h_weff": h_weff,
            "a_weff": a_weff,
            "min_gp_d1": min_gp,
            "completeness": comp_flag,
        }


def eval_symmetric_pillar_signal(
    h12: tuple[str, ...],
    h_fin: str,
    h_dyn: str,
    h_tab: str,
    f30_sym: float,
    dpool: FastDayPool,
) -> dict[str, Any]:
    """Symmetric Twin-Pool Referee (`earth_veto` removed & `not hfav` removed)."""
    if len(dpool) < 5:
        return {"twin_signed": 0.0, "guard_sym": False, "hfav": f30_sym >= 0.0}

    sd = auto_filter_fast(h12, h_dyn, dpool, False, "h_dyn", 3)
    gd3 = auto_filter_fast(h12, h_dyn, dpool, True, "h_dyn", 3)
    sa = (sd["hw"] >= sd["aw"]) == (f30_sym >= 0.0)
    ga = (gd3["hw"] >= gd3["aw"]) == (f30_sym >= 0.0)
    pick_geo = (
        False if (sd["pct"] < 60 or (sa and not ga and sd["pct"] >= 55))
        else True if (not sa and ga and gd3["pct"] >= 55)
        else (gd3["pct"] > sd["pct"] or (gd3["pct"] == sd["pct"] and gd3["mv"] > sd["mv"]))
    )
    ch = gd3 if pick_geo else sd
    hw, aw_v, nat = ch["hw"], ch["aw"], ch["nat"]
    tot = hw + aw_v
    pct_int = round(max(hw, aw_v) * 100 / tot) if tot else 50
    hfav = True if hw > aw_v else (False if aw_v > hw else f30_sym >= 0.0)
    sgn = 1 if hfav else -1
    f30_o = f30_sym * sgn
    agree = (hfav and f30_sym > 0) or (not hfav and f30_sym < 0)
    both100 = sd["pct"] == 100.0 and gd3["pct"] == 100.0 and ((sd["hw"] > 0) == (gd3["hw"] > 0))
    v71 = 5 <= tot <= 7 and pct_int >= 71 and abs(hw - aw_v) >= 3
    bcombo = v71 and (agree or both100)

    c1 = auto_filter_fast(h12, h_fin, dpool, False, "h_fin", 5)
    c2 = auto_filter_fast(h12, h_fin, dpool, True, "h_fin", 5)
    c3 = auto_filter_fast(h12, h_dyn, dpool, True, "h_dyn", 5)
    c4 = auto_filter_fast(h12, h_tab, dpool, True, "h_tab", 5)
    ds4 = [c1["ds"], c2["ds"], c3["ds"], c4["ds"]]
    ds4_o = [v * sgn for v in ds4]
    vh4 = sum(1 for v in ds4 if v > 0)
    va4 = sum(1 for v in ds4 if v < 0)
    fav_v4 = vh4 if hfav else va4
    opp_v4 = va4 if hfav else vh4
    fav_v3 = sum(1 for v in ds4_o[:3] if v > 0)
    opp_v3 = sum(1 for v in ds4_o[:3] if v < 0)
    c4_vote_opp = ((c4["hw"] - c4["aw"]) * sgn < 0)

    t2 = (opp_v3 >= 2 and f30_o < 8) or (opp_v4 >= 2 and f30_o < 10)
    t4 = (not nat) and fav_v3 < 3 and fav_v4 < 3 and f30_o < 12
    t5 = (fav_v4 == 0) or (c4_vote_opp and f30_o < 12)
    guard_sym = bool(bcombo and not (t2 or t4 or t5))

    win_frac_diff = (hw - aw_v) / max(1, tot)
    ds_diff = sum(ds4) / 8.0
    twin_signed = win_frac_diff + 0.35 * ds_diff + (0.65 * sgn if guard_sym else 0.0)
    return {"twin_signed": round(twin_signed, 4), "guard_sym": guard_sym, "hfav": hfav}


def eval_w2_pillar_one_side(
    d_ctx: tuple,
    tbl: Any,
    lvls: list[float],
    weff: list[float],
    atr10: float,
    atr20: float,
    static_deg: int,
    sos_adj: float,
    o_t: float,
    fawe: tuple[int, int, int, int],
    harmonic_p3: bool = False,
) -> dict[str, Any]:
    tot_w = sum(weff) or 1.0
    ep_acc = [0.0, 0.0, 0.0, 0.0]
    m_keys = ("qdeg", "qfin", "qdec", "qdecf", "gd", "rul")
    m_acc = {k: 0.0 for k in m_keys}

    w_gff = 0.0
    c_gff = 0.0
    all_gff = 0.0
    all_pwr = 0.0
    bip_0011 = 0.0
    sos_anchor = o_t + 0.50 * sos_adj

    for i in range(13):
        lv = lvls[i]
        wi = weff[i] / tot_w
        if not harmonic_p3:
            d2 = int(round((lv * 36.0) / atr20 + static_deg + 29 * i)) % 360
            d3 = int(round((lv * 36.0) / atr10)) % 360
        else:
            d2 = int(round(((lv + 0.25 * sos_adj) * 24.0) / atr20 + static_deg + round(sos_anchor) + 29 * i)) % 360
            d3 = int(round((lv * 24.0) / atr10 + round(sos_adj * 6.0))) % 360

        ep, ef, _, md = fpe.fast_eval_entity(d_ctx, NCAAB_DEG1, d2, d3, fawe, tbl)
        gf_s = geo_code_from_ef(ef)
        gff_v = calc_gf_fin(ef, gf_s)
        pwr_v = calc_pwr(md)

        for j in range(4):
            ep_acc[j] += wi * ep[j]
        for k in m_keys:
            m_acc[k] += wi * (md[k][0] + md[k][1])

        all_gff += wi * gff_v
        all_pwr += wi * pwr_v
        if gf_s[0] == "1":
            w_gff += wi * gff_v
        else:
            c_gff += wi * gff_v
        if gf_s == "0011":
            bip_0011 += wi * pwr_v

    ele_date_sum = d_ctx[7]
    ep_tm = tuple(min(4, max(0, int(round(ep_acc[j])))) for j in range(4))
    ef_tm = tuple(ep_tm[j] + ele_date_sum[j] for j in range(4))
    ed_tm = tuple(ep_tm[j] + ef_tm[j] for j in range(4))
    gf_fin_code = geo_code_from_ef(ef_tm)
    gf_dyn_code = geo_code_from_ef(ed_tm)
    gff_tot = calc_gf_fin(ef_tm, gf_fin_code)

    h12 = tuple(
        [f"{ed_tm[j]} {('FIRE','AIR','WATER','EARTH')[j]}" for j in range(4)]
        + [f"{ef_tm[j]} {('FIRE','AIR','WATER','EARTH')[j]}" for j in range(4)]
        + [f"{ep_tm[j]} {('FIRE','AIR','WATER','EARTH')[j]}" for j in range(4)]
    )
    return {
        "m_acc": m_acc,
        "w_gff": w_gff,
        "c_gff": c_gff,
        "all_gff": all_gff,
        "all_pwr": all_pwr,
        "bip_0011": bip_0011,
        "gff_tot": gff_tot,
        "ef_tm": ef_tm,
        "h12": h12,
        "gf_fin": gf_fin_code,
        "gf_dyn": gf_dyn_code,
    }


def eval_w2_3col_matchup(
    g: dict[str, Any],
    st: dict[str, Any],
    m_rost: dict[str, Any],
    num_pools: dict[int, dict[str, FastDayPool]],
    moments: dict[str, float] = DEFAULT_TRAIN_MOMENTS,
    is_eval: bool = True,
) -> tuple[dict[str, Any] | None, dict[int, tuple[str, dict[str, Any]]]]:
    """
    Evaluates all 3 symmetric pillars (`TIPOFF_UTC`, `CAMPUS_LOCAL`, `SOS_PACE_HARMONIC`)
    at `NCAAB_DEG1 = 74` and applies Train-locked standardization (`d <= 2026-02-15`).
    """
    h_name = g.get("h_name") or g.get("h") or ""
    a_name = g.get("a_name") or g.get("a") or ""
    h_static_deg = egem(h_name) % 360
    a_static_deg = egem(a_name) % 360
    h_fawe = cached_fawe(h_name)
    a_fawe = cached_fawe(a_name)

    d_ctx_u, tbl_u, d_ctx_l, tbl_l, tz_name = get_utc_and_campus_ephemeris(
        g.get("utc_ts", ""), g["d"], g.get("state", ""), g.get("city", "")
    )
    rh, ra = m_rost["rh"], m_rost["ra"]

    pillar_specs = [
        (1, d_ctx_u, tbl_u, False),
        (2, d_ctx_l, tbl_l, False),
        (3, d_ctx_u, tbl_u, True),
    ]

    mg_val = int(g["hp"]) - int(g["ap"])
    twins_to_commit: dict[int, tuple[str, dict[str, Any]]] = {}
    pillar_raw_astro: dict[int, float] = {}
    pillar_guard_sym: dict[int, bool] = {}

    for p_idx, d_ctx_p, tbl_p, is_p3 in pillar_specs:
        wd_p = d_ctx_p[1]
        hs = eval_w2_pillar_one_side(
            d_ctx_p, tbl_p, m_rost["h_lvls"], m_rost["h_weff"],
            rh["atr10"], rh["atr20"], h_static_deg, rh["sos_adj"], m_rost["o_home"], h_fawe, is_p3,
        )
        as_ = eval_w2_pillar_one_side(
            d_ctx_p, tbl_p, m_rost["a_lvls"], m_rost["a_weff"],
            ra["atr10"], ra["atr20"], a_static_deg, ra["sos_adj"], m_rost["o_away"], a_fawe, is_p3,
        )

        twins_to_commit[p_idx] = (
            wd_p,
            {
                "d": g["d"],
                "mg": mg_val,
                "h12": list(hs["h12"]),
                "h_fin": hs["gf_fin"],
                "h_dyn": hs["gf_dyn"],
                "h_tab": st["h_tab"],
            },
        )
        if not is_eval:
            continue

        v6 = 0.0
        for km in ("qdeg", "qfin", "qdec", "qdecf", "gd", "rul"):
            dh = hs["m_acc"][km] - as_["m_acc"][km]
            v6 += 1.0 if dh > 0.05 else (-1.0 if dh < -0.05 else 0.0)
        f30_sym = v6 * 5.0

        pol_all_gff = (as_["all_gff"] - hs["all_gff"]) / 3.0
        pol_all_pwr = (as_["all_pwr"] - hs["all_pwr"]) / 4.0
        pol_warm = (as_["w_gff"] - hs["w_gff"]) / 3.0
        pol_cold = (as_["c_gff"] - hs["c_gff"]) / 3.0
        pol_bip = (as_["bip_0011"] - hs["bip_0011"]) / 2.5
        pol_tot = (as_["gff_tot"] - hs["gff_tot"]) / 4.0
        lead_diff = (
            sum(1 for j in range(4) if hs["ef_tm"][j] > as_["ef_tm"][j])
            - sum(1 for j in range(4) if as_["ef_tm"][j] > hs["ef_tm"][j])
        ) / 3.0

        tw_res = eval_symmetric_pillar_signal(
            hs["h12"], hs["gf_fin"], hs["gf_dyn"], st["h_tab"], f30_sym, num_pools[p_idx][wd_p]
        )
        pillar_guard_sym[p_idx] = tw_res["guard_sym"]

        pillar_raw_astro[p_idx] = (
            0.22 * (v6 / 3.0)
            + 0.20 * pol_all_gff
            + 0.16 * pol_all_pwr
            + 0.12 * pol_warm
            + 0.12 * pol_cold
            + 0.08 * pol_bip
            + 0.10 * pol_tot
            + 0.10 * lead_diff
            + 0.30 * tw_res["twin_signed"]
        )

    if not is_eval:
        return None, twins_to_commit

    o_diff = m_rost["o_home"] - m_rost["o_away"]
    floor8_diff = m_rost["h_lvls"][8] - m_rost["a_lvls"][8]
    floor3_diff = m_rost["h_lvls"][7] - m_rost["a_lvls"][7]
    pivot_diff = m_rost["h_lvls"][3] - m_rost["a_lvls"][3]
    net10_diff = m_rost["h_lvls"][11] - m_rost["a_lvls"][11]
    h_slump = (rh["c_prev"] - rh["sma15_pf"]) + 0.5 * (rh["l_prev"] - rh["ema5_pf"])
    a_slump = (ra["c_prev"] - ra["sma15_pf"]) + 0.5 * (ra["l_prev"] - ra["ema5_pf"])
    slump_diff = h_slump - a_slump

    raw_traj = (
        0.42 * o_diff
        + 0.24 * floor8_diff
        + 0.14 * net10_diff
        + 0.10 * pivot_diff
        + 0.10 * slump_diff
    )

    # Apply Train-locked standardization (`d <= 2026-02-15`)
    zp1 = (pillar_raw_astro[1] - moments["mu_p1"]) / max(1e-6, moments["sd_p1"])
    zp2 = (pillar_raw_astro[2] - moments["mu_p2"]) / max(1e-6, moments["sd_p2"])
    zp3 = (pillar_raw_astro[3] - moments["mu_p3"]) / max(1e-6, moments["sd_p3"])
    za3 = (zp1 + zp2 + zp3) / 3.0
    zt = (raw_traj - moments["mu_traj"]) / max(1e-6, moments["sd_traj"])
    zfl8 = (floor8_diff - moments["mu_fl8"]) / max(1e-6, moments["sd_fl8"])

    sc_sym = 0.65 * zt + 0.35 * zp1
    sc_3col = 0.65 * zt + 0.35 * za3
    unam_3col = ((zp1 >= 0) == (zp2 >= 0) == (zp3 >= 0))
    same_dir = (zt * za3 > 0)

    pk_sym = h_name if sc_sym >= 0 else a_name
    pk_3col = h_name if sc_3col >= 0 else a_name
    pk_astro = h_name if za3 >= 0 else a_name

    # Strict Nested Subset Tiers for NUM_12P1_3COL: C ⊂ B ⊂ A
    num_is_a = bool(abs(sc_3col) >= 0.45 and (same_dir or abs(sc_3col) >= 0.75))
    num_is_b = bool(num_is_a and abs(sc_3col) >= 0.75 and same_dir and unam_3col)
    num_is_c = bool(num_is_b and abs(sc_3col) >= 1.05)
    assert not (num_is_c and not num_is_b) and not (num_is_b and not num_is_a)
    num_tier = "C" if num_is_c else ("B" if num_is_b else ("A" if num_is_a else ""))

    # Calibrated probability estimate for standalone NUM_3COL picks
    base_l5_pk = st["l5h"] if pk_3col == h_name else round(100.0 - st["l5h"], 1)
    num_prob = round(min(94.0, max(54.0, 0.55 * base_l5_pk + 0.45 * (50.0 + 18.0 * math.tanh(abs(sc_3col))))), 1)

    num_doc: dict[str, Any] = {
        "deg1": NCAAB_DEG1,
        "campus_tz": tz_name,
        "p1_astro": round(pillar_raw_astro[1], 5),
        "p2_astro": round(pillar_raw_astro[2], 5),
        "p3_astro": round(pillar_raw_astro[3], 5),
        "zp1": round(zp1, 3),
        "zp2": round(zp2, 3),
        "zp3": round(zp3, 3),
        "za3": round(za3, 3),
        "zt": round(zt, 3),
        "zfl8": round(zfl8, 3),
        "sc_sym": round(sc_sym, 4),
        "sc_3col": round(sc_3col, 4),
        "unanimous_3col": unam_3col,
        "pk_sym": pk_sym,
        "pk_3col": pk_3col,
        "pk_astro": pk_astro,
        "num_is_a": num_is_a,
        "num_is_b": num_is_b,
        "num_is_c": num_is_c,
        "num_tier": num_tier,
        "num_prob": num_prob,
        "pillar_votes": {
            "tipoff_utc": h_name if zp1 >= 0 else a_name,
            "campus_local": h_name if zp2 >= 0 else a_name,
            "sos_pace_harmonic": h_name if zp3 >= 0 else a_name,
            "home_pillars": int(zp1 >= 0) + int(zp2 >= 0) + int(zp3 >= 0),
            "away_pillars": int(zp1 < 0) + int(zp2 < 0) + int(zp3 < 0),
        },
        "o_home": round(m_rost["o_home"], 2),
        "o_away": round(m_rost["o_away"], 2),
        "o_diff": round(o_diff, 2),
        "floor8_home": round(m_rost["h_lvls"][8], 2),
        "floor8_away": round(m_rost["a_lvls"][8], 2),
        "floor8_diff": round(floor8_diff, 2),
        "h_slump": round(h_slump, 2),
        "a_slump": round(a_slump, 2),
        "raw_traj": round(raw_traj, 4),
        "h_sos_adj": round(rh["sos_adj"], 2),
        "a_sos_adj": round(ra["sos_adj"], 2),
        "h_atr10": round(rh["atr10"], 2),
        "a_atr10": round(ra["atr10"], 2),
        "gp_d1_home": rh["gp_d1"],
        "gp_d1_away": ra["gp_d1"],
        "min_gp_d1": m_rost["min_gp_d1"],
        "completeness": m_rost["completeness"],
        "slot_labels": list(SLOT_LABELS_13),
        "base_mpg": list(BASE_MPG_13),
        "h_lvls": [round(x, 2) for x in m_rost["h_lvls"]],
        "a_lvls": [round(x, 2) for x in m_rost["a_lvls"]],
        "h_weff": [round(x, 2) for x in m_rost["h_weff"]],
        "a_weff": [round(x, 2) for x in m_rost["a_weff"]],
    }
    return num_doc, twins_to_commit


def compute_hybrid_annotations(
    feat: dict[str, Any],
    cba: dict[str, Any],
    num_doc: dict[str, Any],
) -> dict[str, Any]:
    """
    Computes additive hybrid badges, Missouri-State Slump/Pillar warning,
    `🔥 ENS_UNION_ELITE` membership, and `recommended_max_kalshi_cents` WITHOUT
    mutating any `NCAAB_CORE` (`cba`) field.
    """
    h_name = feat["h"]
    core_pk = cba["pick"]
    core_is_c = bool(cba["is_c"])
    core_is_b = bool(cba["is_b"])
    core_is_a = bool(cba["is_a"])

    pk_3col = num_doc["pk_3col"]
    pk_astro = num_doc["pk_astro"]
    num_is_a = bool(num_doc["num_is_a"])
    num_is_b = bool(num_doc["num_is_b"])

    # Effective candidate pick for evaluating slump/pillar support
    active_pk = core_pk if core_is_a else (pk_3col if num_is_b else pk_3col)
    sgn_pk = 1 if active_pk == h_name else -1
    zp1, zp2, zp3 = num_doc["zp1"], num_doc["zp2"], num_doc["zp3"]
    pillars_for_pick = int(zp1 * sgn_pk > 0) + int(zp2 * sgn_pk > 0) + int(zp3 * sgn_pk > 0)
    d1_slump_pick = num_doc["h_slump"] if sgn_pk == 1 else num_doc["a_slump"]

    pillars_for_core = pillars_for_pick if core_is_a else 0
    d1_slump_core = d1_slump_pick if core_is_a else 0.0

    # 1) ⚡ UNION_NUM_B: Standalone NUM_3COL Tier B on CORE-Skipped games
    union_num_b = bool((not core_is_a) and num_is_b)

    # 2) 🎯 SNIPER_LOCK & 🎯 TIER_A_PROMOTED
    sniper_lock = bool(core_is_b and num_is_a and pk_3col == core_pk)
    tier_a_promoted = bool(core_is_a and (not core_is_b) and num_is_a and pk_3col == core_pk)

    # 3) 🛡️ VETO_TIER_A_ONLY: Protect B/C (NEVER veto B/C!), veto Tier A\B clashes & Pillars<=1/3
    veto_tier_a_clash = bool(
        core_is_a
        and (not core_is_b)
        and (pk_3col != core_pk or pk_astro != core_pk or pillars_for_core <= 1)
    )

    # 4) ⚠ SLUMP_PILLAR_RISK (Missouri-State Forensic Warning Badge: PillarsForPick <= 1/3 & D1 Slump < -2.0 pts)
    slump_pillar_risk = bool((core_is_a or union_num_b) and pillars_for_pick <= 1 and d1_slump_pick < -2.0)

    # 5) 🔥 ENS_UNION_ELITE = 🛡️ VETO_TIER_A_ONLY + ⚡ UNION_NUM_B
    ens_union_elite = bool(core_is_b or (core_is_a and not veto_tier_a_clash) or union_num_b)

    if core_is_a:
        if veto_tier_a_clash:
            hybrid_action = "VETOED_A_CLASH"
        elif sniper_lock:
            hybrid_action = "SNIPER_LOCK"
        elif tier_a_promoted:
            hybrid_action = "TIER_A_PROMOTED"
        elif core_is_c:
            hybrid_action = "CORE_TIER_C"
        elif core_is_b and pk_3col == core_pk:
            hybrid_action = "AGREE_BC"
        elif core_is_b and pk_3col != core_pk:
            hybrid_action = "BC_CLASH_KEEP"  # Never veto CORE Tier B/C!
        else:
            hybrid_action = "TIER_A_CLEAN"
    elif union_num_b:
        hybrid_action = "UNION_NUM_B"
    else:
        hybrid_action = "HOLD"

    is_true_home = bool((active_pk == h_name) and (not feat.get("neutral")))

    # V3.1 Recommended Kalshi Max Buy Cap (cents):
    # - 0¢ : Vetoed Tier A-Only Clash (`veto_tier_a_clash`) or `HOLD`
    # - 64¢: Slump + Pillar Warning (`⚠ SLUMP_PILLAR_RISK`)
    # - 65¢: Road / Neutral (`not is_true_home`) or `⚡ UNION_NUM_B` (or unpromoted Tier A)
    # - 78¢: Healthy Home `Tier C` / `Sniper` (`👑 Tier C`, `🎯 SNIPER_LOCK`, `🎯 TIER_A_PROMOTED`)
    # - 74¢: Healthy Home `Tier B` (`⭐ Tier B`)
    if veto_tier_a_clash or hybrid_action == "HOLD":
        rec_max_c = 0
    elif slump_pillar_risk:
        rec_max_c = 64
    elif union_num_b or (not is_true_home):
        rec_max_c = 65
    elif core_is_c or sniper_lock or tier_a_promoted:
        rec_max_c = 78
    elif core_is_b:
        rec_max_c = 74
    else:
        rec_max_c = 65

    num_doc["pillars_for_pick"] = pillars_for_pick
    num_doc["pillars_for_core"] = pillars_for_core
    num_doc["d1_slump_pick"] = round(d1_slump_pick, 2)
    num_doc["d1_slump_core"] = round(d1_slump_core, 2)

    return {
        "hybrid_action": hybrid_action,
        "is_home_pick": is_true_home,
        "sniper_lock": sniper_lock,
        "union_num_b": union_num_b,
        "tier_a_promoted": tier_a_promoted,
        "veto_tier_a_clash": veto_tier_a_clash,
        "slump_pillar_risk": slump_pillar_risk,
        "ens_union_elite": ens_union_elite,
        "recommended_max_kalshi_cents": rec_max_c,
    }


def export_num_roster12_runtime_state(
    lab_data_dir: str = "/tmp/ncaab_lab/data",
    out_data_dir: str = DATA_DIR,
) -> None:
    """
    Builds and saves `data/ncaab_num_roster12_state.json` containing:
      1) Exact Train-locked (`2025-11-03 .. 2026-02-15`) standardization moments
      2) Pre-`2026-11-02` 3-Pillar Numerical Twin Pools (`base_num_pools` from `2024-25` + `2025-26`)
    for 100% bit-for-bit runtime parity and <3s server startup.
    """
    os.makedirs(out_data_dir, exist_ok=True)
    with open(os.path.join(out_data_dir, "espn_d1_teams.json"), "r", encoding="utf-8") as f:
        t_doc = json.load(f)
    d1_ids = {str(t["id"]) for t in t_doc["teams"]}
    conf_map = {str(k): str(v) for k, v in (t_doc.get("conf_map") or {}).items()}
    for tid in conf_map:
        d1_ids.add(tid)

    g_2425 = json.load(open(os.path.join(lab_data_dir, "espn_games_2425_warmup.json"), "r", encoding="utf-8"))
    g_2526 = json.load(open(os.path.join(lab_data_dir, "espn_games_2526_train.json"), "r", encoding="utf-8"))

    tracker_core = NcaabEfficiencyTracker(d1_ids, conf_map)
    tracker_traj = NcaabScoreTrajectoryTracker(d1_ids)
    num_pools: dict[int, dict[str, FastDayPool]] = {
        1: defaultdict(FastDayPool),
        2: defaultdict(FastDayPool),
        3: defaultdict(FastDayPool),
    }

    train_p1, train_p2, train_p3, train_trj, train_fl8 = [], [], [], [], []

    for season_lbl, games, collect_train in [("2024-25", g_2425, False), ("2025-26", g_2526, True)]:
        tracker_core.start_new_season(season_lbl)
        tracker_traj.start_new_season(season_lbl)
        by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for g in games:
            by_date[g["d"]].append(g)

        for d_iso in sorted(by_date.keys()):
            day_games = by_date[d_iso]
            pending_num = []
            is_train_day = collect_train and (d_iso <= TRAIN_LOCK_END_DATE)

            for g in day_games:
                is_d1_both = (str(g["h_id"]) in d1_ids and str(g["a_id"]) in d1_ids)
                if not is_train_day and not (g.get("completed") and int(g["hp"]) != int(g["ap"]) and is_d1_both):
                    continue
                st = tracker_core.get_matchup_features(g)
                m_rost = tracker_traj.build_matchup_rosters(g)
                num_doc, tw_3 = eval_w2_3col_matchup(
                    g, st, m_rost, num_pools, DEFAULT_TRAIN_MOMENTS, is_eval=is_train_day
                )
                if is_train_day and num_doc is not None and g.get("completed") and int(g["hp"]) != int(g["ap"]) and is_d1_both:
                    train_p1.append(num_doc["p1_astro"])
                    train_p2.append(num_doc["p2_astro"])
                    train_p3.append(num_doc["p3_astro"])
                    train_trj.append(num_doc["raw_traj"])
                    train_fl8.append(num_doc["floor8_diff"])
                if g.get("completed") and int(g["hp"]) != int(g["ap"]) and is_d1_both:
                    pending_num.append(tw_3)

            for tw3 in pending_num:
                for p_idx, (wd_p, row_p) in tw3.items():
                    num_pools[p_idx][wd_p].append(row_p)

            tracker_core.ingest_completed_day(day_games)
            tracker_traj.ingest_completed_day(day_games)

    moments = {
        "mu_p1": round(float(np.mean(train_p1)), 6),
        "sd_p1": round(float(np.std(train_p1)), 6),
        "mu_p2": round(float(np.mean(train_p2)), 6),
        "sd_p2": round(float(np.std(train_p2)), 6),
        "mu_p3": round(float(np.mean(train_p3)), 6),
        "sd_p3": round(float(np.std(train_p3)), 6),
        "mu_traj": round(float(np.mean(train_trj)), 6),
        "sd_traj": round(float(np.std(train_trj)), 6),
        "mu_fl8": round(float(np.mean(train_fl8)), 6),
        "sd_fl8": round(float(np.std(train_fl8)), 6),
    }

    state_doc = {
        "deg1": NCAAB_DEG1,
        "deg1_zodiac": NCAAB_ZODIAC,
        "train_lock_end_date": TRAIN_LOCK_END_DATE,
        "train_games_count": len(train_p1),
        "moments": moments,
        "base_num_pools": {
            str(p_idx): {wd: pool.rows for wd, pool in num_pools[p_idx].items()}
            for p_idx in (1, 2, 3)
        },
    }
    out_path = os.path.join(out_data_dir, "ncaab_num_roster12_state.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(state_doc, f, separators=(",", ":"))
    print(f"Exported {out_path} (train_n={len(train_p1)}, moments={moments})")


if __name__ == "__main__":
    export_num_roster12_runtime_state()
