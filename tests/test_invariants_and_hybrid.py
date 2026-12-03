#!/usr/bin/env python3
"""
Automated Zero-Regression, Benchmark Parity & Live HTTP/UI Verification Suite
for `NCAAB-FUSION-SIGNAL v3.0`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from collections import defaultdict

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from src import astro_ephemeris_core as fpe
from src import server as srv
from src.kalshi_espn_ncaab_mapper import match_kalshi_events_to_espn, parse_kalshi_event_date_iso
from src.ncaab_config import NCAAB_DEG1, NCAAB_ZODIAC
from src.ncaab_gold_cba_engine import eval_ncaab_gold_cba, verify_subset_invariant
from src.ncaab_num_roster12 import (
    NcaabScoreTrajectoryTracker,
    compute_hybrid_annotations,
    eval_w2_3col_matchup,
)
from src.step2b_build_ncaab_features import (
    FastDayPool,
    LazyTbl,
    NcaabEfficiencyTracker,
    evaluate_6box_and_astro,
    parse_utc_jd,
)


def test_core_files_untouched_vs_baseline_tag() -> None:
    diff = subprocess.check_output(
        [
            "git",
            "diff",
            "v2.9-ncaab-cba-baseline",
            "--",
            "src/ncaab_config.py",
            "src/astro_ephemeris_core.py",
            "src/ncaab_gold_cba_engine.py",
            "src/step2b_build_ncaab_features.py",
        ],
        cwd=ROOT_DIR,
        text=True,
    )
    assert diff == "", f"CRITICAL: Core CBA files were modified vs v2.9-ncaab-cba-baseline!\n{diff}"
    print("[PASS] Zero-Mutation Check: Core CBA files are 100% bit-for-bit identical to v2.9-ncaab-cba-baseline.")


def test_oos_parity_and_missouri_state_guard() -> None:
    assert NCAAB_DEG1 == 74 and NCAAB_ZODIAC == "14 GEMINI"
    svc = srv.NcaabSignalEngineService()

    tracker_core = NcaabEfficiencyTracker(svc.d1_ids, svc.conf_map)
    tracker_core.load_preseason_priors("2026-27", svc.prior_em_2627, svc.prior_p_2627)
    pools_t = defaultdict(FastDayPool, {wd: p.clone() for wd, p in svc.base_pools_t.items()})
    pools_p = defaultdict(FastDayPool, {wd: p.clone() for wd, p in svc.base_pools_p.items()})

    tracker_traj = NcaabScoreTrajectoryTracker(svc.d1_ids)
    tracker_traj.start_new_season("2026-27")
    num_pools = {
        p_idx: defaultdict(FastDayPool, {wd: p.clone() for wd, p in svc.base_num_pools[p_idx].items()})
        for p_idx in (1, 2, 3)
    }

    all_games = sorted(svc.games_2627_by_id.values(), key=lambda x: (x["d"], x.get("utc_ts", ""), str(x["id"])))
    by_date = defaultdict(list)
    for g in all_games:
        by_date[g["d"]].append(g)

    # Also match recent Kalshi events so Kalshi-mapped OOS & Last 50 match benchmark
    kalshi_evs, _ = srv.fetch_kalshi_events_window()
    lab_kalshi = "/tmp/ncaab_lab/data/kalshi_all_ncaamb_events.json"
    if os.path.exists(lab_kalshi):
        by_et = {e["event_ticker"]: e for e in json.load(open(lab_kalshi))}
        for e in kalshi_evs:
            by_et[e["event_ticker"]] = e
        m_all, _ = match_kalshi_events_to_espn(
            [e for e in by_et.values() if "2026-11-01" <= parse_kalshi_event_date_iso(e["event_ticker"]) <= "2026-12-02"],
            all_games,
        )
        for et, rec in m_all.items():
            svc.espn_game_id_to_kalshi_ticker[str(rec["espn"]["id"])] = et

    oos_evals = []
    subset_violations = 0
    mosu_linw_rec = None

    for d_iso in sorted(by_date.keys()):
        day_games = by_date[d_iso]
        d_ctx = fpe.get_date_ctx(d_iso)
        wd_up = d_ctx[1]
        pending_core = []
        pending_num = []

        for g in day_games:
            is_d1 = (str(g["h_id"]) in svc.d1_ids and str(g["a_id"]) in svc.d1_ids)
            if not is_d1:
                continue
            st = tracker_core.get_matchup_features(g)
            jd = parse_utc_jd(g.get("utc_ts", ""), d_iso)
            tbl = LazyTbl(jd)
            feat, tw_t, tw_p = evaluate_6box_and_astro(g, st, d_ctx, tbl, pools_t, pools_p, True)
            m_rost = tracker_traj.build_matchup_rosters(g)
            num_doc, tw3 = eval_w2_3col_matchup(g, st, m_rost, num_pools, svc.num_moments, is_eval=True)

            cba = eval_ncaab_gold_cba(feat)
            subset_violations += verify_subset_invariant(cba)
            hyb = compute_hybrid_annotations(feat, cba, num_doc)

            # Never veto CORE Tier C or CORE Tier B
            if cba["is_b"] or cba["is_c"]:
                assert not hyb["veto_tier_a_clash"], f"CORE B/C must NEVER be vetoed: {g['id']}"
                assert hyb["ens_union_elite"], f"CORE B/C must stay in ENS_UNION_ELITE: {g['id']}"

            if str(g["id"]) == "401928625":
                mosu_linw_rec = (feat, cba, num_doc, hyb)

            if g.get("completed") and feat["aw"]:
                oos_evals.append((g, feat, cba, num_doc, hyb))
                pending_core.append((wd_up, tw_t, tw_p))
                pending_num.append(tw3)

        for wd, tw_t, tw_p in pending_core:
            pools_t[wd].append(tw_t)
            pools_p[wd].append(tw_p)
        for tw3 in pending_num:
            for p_idx, (wd_p, row_p) in tw3.items():
                num_pools[p_idx][wd_p].append(row_p)

        tracker_core.ingest_completed_day(day_games)
        tracker_traj.ingest_completed_day(day_games)

    assert subset_violations == 0, f"subsetViolations={subset_violations}"
    assert mosu_linw_rec is not None, "Expected Missouri State vs Lindenwood (401928625) in 2026-27 games"
    m_feat, m_cba, m_num, m_hyb = mosu_linw_rec
    assert m_cba["grade"] == "B" and m_cba["pick"] == "Missouri State Bears"
    assert m_hyb["slump_pillar_risk"] is True, f"Expected slump_pillar_risk=True on MOSU, got {m_hyb}"
    assert m_hyb["recommended_max_kalshi_cents"] == 64, f"Expected <=64c V3.1 cap on MOSU, got {m_hyb['recommended_max_kalshi_cents']}"
    assert m_num["pillars_for_core"] == 1 and m_num["d1_slump_core"] < -2.0
    print(
        f"[PASS] Missouri St. Forensic Guard Verified (V3.1): CORE=[{m_cba['grade']}] {m_cba['pick']} untouched, "
        f"PillarsForCore={m_num['pillars_for_core']}/3, Slump={m_num['d1_slump_core']} pts -> "
        f"slump_pillar_risk=True, recommended_max_kalshi_cents={m_hyb['recommended_max_kalshi_cents']}¢!"
    )

    # Check All-D1 OOS Tier C & Last 50 Kalshi records
    c_sub = [(f, c) for (_, f, c, _, _) in oos_evals if c["is_c"]]
    c_w = sum(1 for f, c in c_sub if c["pick"] == f["aw"])
    assert c_w / max(1, len(c_sub)) >= 0.975, f"Expected >=97.5% Tier C OOS win rate, got {c_w}/{len(c_sub)}"
    print(f"[PASS] Blind OOS All-D1 Tier C Record: {c_w}-{len(c_sub)-c_w} ({100*c_w/len(c_sub):.2f}%), subsetViolations=0.")


def test_kalshi_multi_page_cursor_pagination() -> None:
    mkts_small, pages_small = srv.fetch_kalshi_open_markets_all_pages(page_limit=100)
    mkts_large, pages_large = srv.fetch_kalshi_open_markets_all_pages(page_limit=500)
    tks_small = {m["ticker"] for m in mkts_small}
    tks_large = {m["ticker"] for m in mkts_large}
    assert len(tks_small) > 100 and pages_small >= 2, (
        f"Expected >100 open markets across >=2 pages at limit=100, got {len(tks_small)} across {pages_small} pages"
    )
    assert tks_small == tks_large, (
        f"Multi-page cursor pagination mismatch: limit=100 got {len(tks_small)} vs limit=500 got {len(tks_large)}"
    )
    print(
        f"[PASS] Kalshi Full Cursor Pagination Verified: {len(tks_small)} open KXNCAAMBGAME markets "
        f"across {pages_small} cursor pages (limit=100) == {len(tks_large)} (limit=500)!"
    )


def _assert_v31_cap_rule(s: dict) -> None:
    is_true_home = bool(s.get("is_home_pick"))
    if s["veto_tier_a_clash"]:
        expected = 0
    elif s["slump_pillar_risk"]:
        expected = 64
    elif s["union_num_b"] or (not is_true_home):
        expected = 65
    elif s["is_c"] or s["sniper_lock"] or s["tier_a_promoted"]:
        expected = 78
    elif s["is_b"]:
        expected = 74
    else:
        expected = 65
    assert s["recommended_max_kalshi_cents"] == expected, (
        f"V3.1 cap mismatch on {s['market_ticker']} ({s['pick']}): "
        f"got {s['recommended_max_kalshi_cents']}, expected {expected} | "
        f"is_home={is_true_home}, c={s['is_c']}, b={s['is_b']}, sniper={s['sniper_lock']}, "
        f"prom={s['tier_a_promoted']}, union_b={s['union_num_b']}, slump={s['slump_pillar_risk']}, veto={s['veto_tier_a_clash']}"
    )


def test_live_http_api_and_ui_endpoints() -> None:
    srv.SERVICE = srv.NcaabSignalEngineService()
    synced, sync_info = srv.SERVICE.trigger_sync(force_bypass_cooldown=True)
    assert synced, f"Initial sync failed: {sync_info}"

    httpd = srv.ThreadingHTTPServer(("127.0.0.1", 18081), srv.NcaabRequestHandler)
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    time.sleep(0.15)

    try:
        # 1. Dashboard HTML & Static Assets
        html = urllib.request.urlopen("http://127.0.0.1:18081/", timeout=10).read().decode("utf-8")
        assert "tab-ens-union-elite" in html and "tab-road-hunter" in html and "v3.1" in html
        css = urllib.request.urlopen("http://127.0.0.1:18081/static/styles.css", timeout=10).read().decode("utf-8")
        js = urllib.request.urlopen("http://127.0.0.1:18081/static/app.js", timeout=10).read().decode("utf-8")
        assert "--bg-canvas" in css and "≤64¢" in js

        # 2. Health JSON
        health = json.loads(urllib.request.urlopen("http://127.0.0.1:18081/api/health", timeout=10).read().decode("utf-8"))
        assert health["status"] == "ok" and health["version"] == "3.1.0"
        assert health["deg1_lock"] == 74 and health["pyswisseph_ok"] is True
        assert health["num_roster12_ok"] is True and health["subset_violations"] == 0
        assert health["live_open_mapped_events_count"] > 100
        assert health["live_open_unmatched_events_count"] == 0, (
            f"Expected 0 unmatched open Kalshi events, got {health['live_open_unmatched_events_count']}"
        )

        # 3. Signals Today JSON + Alias Routes + V3.1 Caps
        sigs_doc = json.loads(urllib.request.urlopen("http://127.0.0.1:18081/api/signals/today", timeout=10).read().decode("utf-8"))
        alias_doc = json.loads(urllib.request.urlopen("http://127.0.0.1:18081/api/signals/all", timeout=10).read().decode("utf-8"))
        assert sigs_doc["status"] == "ok" and sigs_doc["version"] == "3.1.0" and alias_doc["version"] == "3.1.0"
        assert sigs_doc["deg1_lock"] == 74 and sigs_doc["subset_violations"] == 0
        assert sigs_doc["counts"]["live_open_kalshi_matched_events"] > 100
        assert sigs_doc["counts"]["live_open_kalshi_unmatched_events"] == 0
        assert len(sigs_doc["signals"]) > 0, "Expected matched live Kalshi signals in active window"

        required_new_keys = {
            "num_roster12",
            "hybrid_action",
            "is_home_pick",
            "sniper_lock",
            "union_num_b",
            "tier_a_promoted",
            "veto_tier_a_clash",
            "slump_pillar_risk",
            "ens_union_elite",
            "recommended_max_kalshi_cents",
        }
        required_legacy_keys = {
            "event_ticker", "market_ticker", "ticker", "pick", "tier", "grade",
            "is_c", "is_b", "is_a", "yes_bid", "yes_ask", "spread", "net_edge",
            "max_buy_c", "max_buy_ok", "exchange_shard", "mve_eligible", "is_yes_only",
        }
        all_window = (
            sigs_doc["signals"]
            + sigs_doc.get("upcoming_lookahead_signals", [])
            + sigs_doc["completed_today_signals"]
        )
        assert len(all_window) > 0, "Expected active or completed window signals"
        for s in all_window:
            missing_new = required_new_keys - set(s.keys())
            missing_old = required_legacy_keys - set(s.keys())
            assert not missing_new, f"Missing new keys {missing_new}"
            assert not missing_old, f"Missing legacy keys {missing_old}"
            _assert_v31_cap_rule(s)

        print(
            f"[PASS] Live V3.1 HTTP & Pagination Contract Verified: "
            f"open_matched={sigs_doc['counts']['live_open_kalshi_matched_events']}, "
            f"open_unmatched={sigs_doc['counts']['live_open_kalshi_unmatched_events']}, "
            f"active={len(sigs_doc['signals'])}, lookahead={len(sigs_doc.get('upcoming_lookahead_signals', []))}, "
            f"completed_window={len(sigs_doc['completed_today_signals'])}, rss={health['memory_rss_mb']}MB"
        )
    finally:
        httpd.shutdown()


if __name__ == "__main__":
    test_core_files_untouched_vs_baseline_tag()
    test_kalshi_multi_page_cursor_pagination()
    test_oos_parity_and_missouri_state_guard()
    test_live_http_api_and_ui_endpoints()
    print("\nALL v3.1 PAGINATION, ZERO-REGRESSION & PRICE-CAP INVARIANT TESTS PASSED 100%!")
