# NCAAB-FUSION-SIGNAL v3.0 (`KXNCAAMBGAME`)

Production 3-Tier Astro-Efficiency Signal Engine (`ncaab_gold_cba`: `👑 Tier C ⊂ ⭐ Tier B ⊂ 🟢 Tier A`) + Additive **Symmetric `12+1 W2_3COL` D1 Score-Trajectory & 3-Pillar Engine** (`src/ncaab_num_roster12.py`) for Kalshi Men's College Basketball (`KXNCAAMBGAME`).

## Hard Architectural & Ephemeris Invariants

- **Locked Sport Radix:** `NCAAB_DEG1 = 74` (`14° GEMINI` / `74.0°` ecliptic longitude / `AIR` element), strictly isolated from NBA (`53/56`) and NHL (`88`).
- **Zero-Mutation Core Lock:** Raw `NCAAB_CORE` (`👑 Tier C ⊂ ⭐ Tier B ⊂ 🟢 Tier A`, `pk_m16`, `subsetViolations == 0`) is 100% untouched vs. `v2.9-ncaab-cba-baseline`. `CORE Tier C` and `CORE Tier B` directional picks are never vetoed.
- **D1-Filtered Zero-Lookahead `12+1 W2_3COL` (`src/ncaab_num_roster12.py`):** Excludes non-D1 exhibitions/D2 blowouts, removes `earth_veto` & `not hfav`, and locks all standardization moments strictly on `Train` (`d <= 2026-02-15`).

## Verified Out-of-Sample & Hybrid Regimes

| Regime / Mode | Blind OOS (`Nov 2–Dec 1, 2026`) | Last 50 Kalshi Games | Recommended Max Kalshi Cap |
| --- | :---: | :---: | :---: |
| **`👑 CORE Tier C` (Untouched)** | `256-5` (**98.08%**, `+1.33%` ROI) | **`9-0` (100.0%)** | `≤ 78¢` (`65¢` if Slump Flag) |
| **`🎯 SNIPER_LOCK` (`CORE B/C ∩ NUM_A`)** | `253-16` (**94.05%**) | **`12-0` (100.0%, `+4.31%` ROI)** | `≤ 78¢` (`65¢` if Slump Flag) |
| **`⚡ UNION_NUM_B` (`CORE`-Skipped Road-Hunter)** | `35-18` (**`+4.57%` Net ROI**; `93.8%` `>72¢`) | **`3-0` (100.0%, `+45.93%` ROI)** | `≤ 78¢` (`65¢` if Slump Flag) |
| **`🛡️ VETO_TIER_A_ONLY` (`Protect B/C, Veto A\B`)** | `464-44` (**91.34%**) | **`14-1` (93.3%, `+0.22%` ROI)** | `0¢` on Vetoed `A\B` Clash |
| **`🔥 ENS_UNION_ELITE` (`Veto-A + UNION_NUM_B`)** | `500-62` (**88.97%**) | **`17-1` (94.4%, `+6.08%` ROI)** | Per-game (`78¢ / 70¢ / 65¢`) |

## Dashboard & HTTP API (`PORT=8080`)

- `GET /` — Interactive `NCAAB-FUSION-SIGNAL v3.0` Dashboard with selectable regime views (`🔥 ENS_UNION_ELITE`, `👑 Tier C`, `⭐ Tier B`, `🟢 Tier A`, `🎯 SNIPER_LOCK`, `⚡ ROAD_HUNTER`), hybrid badges, and expandable **`12+1` Score-Trajectory & 3-Pillar Drawer**.
- `GET /api/health` — Returns `status: "ok"`, `deg1_lock: 74`, `pyswisseph_ok: true`, `num_roster12_ok: true`, `subset_violations: 0`, and `memory_rss_mb`.
- `GET /api/signals/today` — Backward-compatible signal feed with additive `num_roster12`, `hybrid_action`, `sniper_lock`, `union_num_b`, `tier_a_promoted`, `veto_tier_a_clash`, `slump_pillar_risk`, and `recommended_max_kalshi_cents`.
- `POST /api/sync` — Refreshes ESPN (`groups=50&limit=500`, `neutralSite`) + Kalshi v2 `KXNCAAMBGAME` L5 orderbooks with a 60s cooldown lock and exports `shards/latest_ncaab_signals.json`.
