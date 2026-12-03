(() => {
  "use strict";

  const state = {
    payload: null,
    health: null,
    regime: "ens_union_elite",
    scope: "active",
    query: "",
    openDrawers: new Set(),
  };

  const els = {
    container: document.getElementById("signals-container"),
    toast: document.getElementById("status-toast"),
    btnSync: document.getElementById("btn-sync-live"),
    syncLabel: document.getElementById("sync-label"),
    metaWindow: document.getElementById("meta-window"),
    metaRss: document.getElementById("meta-rss"),
    metaSync: document.getElementById("meta-sync"),
    invSubset: document.getElementById("inv-subset"),
    search: document.getElementById("search-filter"),
    counts: {
      ens_union_elite: document.getElementById("cnt-ens-union-elite"),
      tier_c: document.getElementById("cnt-tier-c"),
      tier_b: document.getElementById("cnt-tier-b"),
      tier_a: document.getElementById("cnt-tier-a"),
      sniper_lock: document.getElementById("cnt-sniper-lock"),
      union_num_b: document.getElementById("cnt-road-hunter"),
    },
  };

  function showToast(msg, ms = 4200) {
    if (!els.toast) return;
    els.toast.textContent = msg;
    els.toast.classList.remove("hidden");
    window.clearTimeout(showToast._tid);
    showToast._tid = window.setTimeout(() => {
      els.toast.classList.add("hidden");
    }, ms);
  }

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtSigned(n, digits = 2) {
    if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
    const v = Number(n);
    return (v >= 0 ? "+" : "") + v.toFixed(digits);
  }

  function matchesRegime(sig, regime) {
    switch (regime) {
      case "ens_union_elite":
        return Boolean(sig.ens_union_elite);
      case "tier_c":
        return Boolean(sig.is_c);
      case "tier_b":
        return Boolean(sig.is_b);
      case "tier_a":
        return Boolean(sig.is_a);
      case "sniper_lock":
        return Boolean(sig.sniper_lock || sig.tier_a_promoted);
      case "union_num_b":
        return Boolean(sig.union_num_b);
      default:
        return true;
    }
  }

  function getPoolByScope() {
    if (!state.payload) return [];
    const active = state.payload.signals || [];
    const completed = state.payload.completed_today_signals || [];
    if (state.scope === "active") return active;
    if (state.scope === "cap_ok") {
      return active.filter(
        (s) =>
          s.yes_ask !== null &&
          s.yes_ask > 0 &&
          s.recommended_max_kalshi_cents > 0 &&
          s.yes_ask <= s.recommended_max_kalshi_cents
      );
    }
    if (state.scope === "completed") return completed;
    return [...active, ...completed];
  }

  function updateTabCounts() {
    const pool = getPoolByScope();
    Object.keys(els.counts).forEach((rk) => {
      const node = els.counts[rk];
      if (!node) return;
      node.textContent = String(pool.filter((s) => matchesRegime(s, rk)).length);
    });
  }

  function renderHybridBadges(s) {
    const out = [];
    if (s.is_c) {
      out.push('<span class="badge badge-gold">👑 CORE Tier C</span>');
    } else if (s.is_b) {
      out.push('<span class="badge badge-gold">⭐ CORE Tier B</span>');
    } else if (s.is_a) {
      out.push('<span class="badge badge-emerald">🟢 CORE Tier A</span>');
    }

    if (s.sniper_lock) {
      out.push('<span class="badge badge-emerald">🎯 SNIPER_LOCK</span>');
    }
    if (s.union_num_b) {
      out.push('<span class="badge badge-teal">⚡ UNION_NUM_B</span>');
    }
    if (s.tier_a_promoted) {
      out.push('<span class="badge badge-emerald">🎯 TIER_A_PROMOTED</span>');
    }
    if (s.veto_tier_a_clash) {
      out.push('<span class="badge badge-crimson">🛡️ VETOED_A_CLASH</span>');
    }
    if (s.slump_pillar_risk) {
      out.push('<span class="badge badge-amber">⚠ SLUMP_PILLAR_RISK (≤64¢)</span>');
    }

    const nr = s.num_roster12;
    if (nr) {
      const nt = nr.num_tier ? `NUM Tier ${nr.num_tier}` : "NUM raw";
      out.push(
        `<span class="badge badge-neutral mono">12+1 ${esc(nt)} (${fmtSigned(nr.sc_3col, 2)})</span>`
      );
    }

    if (s.completed && s.result) {
      const cls = s.result === "WIN" ? "badge-emerald" : "badge-crimson";
      out.push(`<span class="badge ${cls} mono">${esc(s.result)} (${esc(s.score || "")})</span>`);
    } else if (s.in_play) {
      out.push(`<span class="badge badge-amber mono">LIVE ${esc(s.score || "")}</span>`);
    }
    return out.join("");
  }

  function renderDrawer(s, cardKey) {
    const nr = s.num_roster12;
    if (!nr) return "";
    const isOpen = state.openDrawers.has(cardKey);
    const pv = nr.pillar_votes || {};
    const labels = nr.slot_labels || [];
    const mpgs = nr.base_mpg || [];
    const hLvls = nr.h_lvls || [];
    const aLvls = nr.a_lvls || [];
    const hWeff = nr.h_weff || [];
    const aWeff = nr.a_weff || [];

    let rowsHtml = "";
    for (let i = 0; i < hLvls.length; i += 1) {
      const rowCls = i === 1 ? "slot-anchor" : i === 8 ? "slot-floor" : "";
      const diff = (Number(hLvls[i]) - Number(aLvls[i])).toFixed(2);
      rowsHtml += `
        <tr class="${rowCls}">
          <td class="mono">${esc(labels[i] || "#" + i)}</td>
          <td class="mono">${Number(mpgs[i] || 0).toFixed(0)}</td>
          <td class="mono">${Number(hLvls[i]).toFixed(2)} <span style="color:var(--text-muted)">(w=${Number(hWeff[i] || 0).toFixed(1)})</span></td>
          <td class="mono">${Number(aLvls[i]).toFixed(2)} <span style="color:var(--text-muted)">(w=${Number(aWeff[i] || 0).toFixed(1)})</span></td>
          <td class="mono">${Number(diff) >= 0 ? "+" + diff : diff}</td>
        </tr>`;
    }

    return `
      <div class="roster-drawer ${isOpen ? "" : "hidden"}" id="drawer-${esc(cardKey)}">
        <div class="drawer-summary-row">
          <div class="drawer-stat">
            <div class="drawer-stat-k">Matchup Score Anchor (O_HOME vs O_AWAY)</div>
            <div class="drawer-stat-v mono">${Number(nr.o_home).toFixed(2)} vs ${Number(nr.o_away).toFixed(2)} (Δ ${fmtSigned(nr.o_diff, 2)})</div>
          </div>
          <div class="drawer-stat">
            <div class="drawer-stat-k">#8 Slump Downside Floor (-0.5 ATR)</div>
            <div class="drawer-stat-v mono">H ${Number(nr.floor8_home).toFixed(2)} vs A ${Number(nr.floor8_away).toFixed(2)} (Δ ${fmtSigned(nr.floor8_diff, 2)})</div>
          </div>
          <div class="drawer-stat">
            <div class="drawer-stat-k">D1 Scoring Slump (Pick: ${fmtSigned(nr.d1_slump_pick, 1)} pts)</div>
            <div class="drawer-stat-v mono">H ${fmtSigned(nr.h_slump, 1)} / A ${fmtSigned(nr.a_slump, 1)} • ${esc(nr.completeness)}</div>
          </div>
          <div class="drawer-stat">
            <div class="drawer-stat-k">D1 SOS_Adj &amp; 40-Min ATR10</div>
            <div class="drawer-stat-v mono">SOS ${fmtSigned(nr.h_sos_adj, 1)}/${fmtSigned(nr.a_sos_adj, 1)} • ATR ${Number(nr.h_atr10).toFixed(1)}/${Number(nr.a_atr10).toFixed(1)}</div>
          </div>
        </div>

        <div class="pillars-strip">
          <div class="pillar-box">
            <span>Pillar 1 • TIPOFF_UTC</span>
            <span class="mono"><strong>${esc(pv.tipoff_utc || "—")}</strong> (${fmtSigned(nr.zp1, 2)}σ)</span>
          </div>
          <div class="pillar-box">
            <span>Pillar 2 • CAMPUS_LOCAL (${esc(nr.campus_tz || "Local")})</span>
            <span class="mono"><strong>${esc(pv.campus_local || "—")}</strong> (${fmtSigned(nr.zp2, 2)}σ)</span>
          </div>
          <div class="pillar-box">
            <span>Pillar 3 • SOS_PACE_HARMONIC</span>
            <span class="mono"><strong>${esc(pv.sos_pace_harmonic || "—")}</strong> (${fmtSigned(nr.zp3, 2)}σ)</span>
          </div>
        </div>

        <div class="table-scroll">
          <table class="slots-table">
            <thead>
              <tr>
                <th>12+1 Numerical Slot</th>
                <th>BaseMPG</th>
                <th>HOME: ${esc(s.home_team)} (W_eff)</th>
                <th>AWAY: ${esc(s.away_team)} (W_eff)</th>
                <th>HOME - AWAY</th>
              </tr>
            </thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>
      </div>`;
  }

  function renderCards() {
    updateTabCounts();
    const pool = getPoolByScope();
    const q = state.query.trim().toLowerCase();

    const filtered = pool.filter((s) => {
      if (!matchesRegime(s, state.regime)) return false;
      if (!q) return true;
      const hay = [
        s.matchup,
        s.pick,
        s.market_ticker,
        s.event_ticker,
        s.hybrid_action,
        s.tourney_note,
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });

    if (!filtered.length) {
      els.container.innerHTML =
        '<div class="empty-state">No games match the selected regime &amp; filter in the current PST window.</div>';
      return;
    }

    els.container.innerHTML = filtered
      .map((s) => {
        const cardKey = s.market_ticker || s.espn_game_id;
        const nr = s.num_roster12 || {};
        const hasQuote = s.yes_ask !== null && s.yes_ask > 0;
        const quoteStr = hasQuote
          ? `${s.yes_bid}¢ / ${s.yes_ask}¢ (Sp ${s.spread}¢)`
          : `[${s.market_status || "settled"}]`;
        const recCap = Number(s.recommended_max_kalshi_cents || 0);
        const capOk = hasQuote && recCap > 0 && s.yes_ask <= recCap;
        const capCls = recCap === 0 ? "bad" : !hasQuote ? "" : capOk ? "ok" : "warn";
        const capText =
          recCap === 0
            ? "PASS (0¢ Vetoed)"
            : hasQuote
            ? `≤ ${recCap}¢ (${capOk ? "CAP OK" : `Ask ${s.yes_ask}¢ > ${recCap}¢`})`
            : `≤ ${recCap}¢`;
        const edgeStr =
          s.net_edge !== null && s.net_edge !== undefined ? `${fmtSigned(s.net_edge, 2)}%` : "—";
        const isOpen = state.openDrawers.has(cardKey);

        return `
        <article class="signal-card" id="card-${esc(cardKey)}">
          <div class="card-top">
            <div class="matchup-block">
              <div class="matchup-meta mono">
                <span>${esc(s.date)}</span>
                <span>•</span>
                <span>${esc(s.market_ticker || s.event_ticker)}</span>
                ${s.neutral_site ? '<span>• NEUTRAL COURT</span>' : ""}
                ${s.tourney_note ? `<span>• ${esc(s.tourney_note)}</span>` : ""}
              </div>
              <h2 class="matchup-title">${esc(s.matchup)}</h2>
            </div>
            <div class="badges-row">${renderHybridBadges(s)}</div>
          </div>

          <div class="card-metrics">
            <div class="metric-item">
              <span class="metric-k">Target Pick (${esc(s.hybrid_action)})</span>
              <span class="metric-v pick-highlight">${esc(s.pick)} (YES)</span>
            </div>
            <div class="metric-item">
              <span class="metric-k">Kalshi Bid / Ask</span>
              <span class="metric-v mono">${esc(quoteStr)}</span>
            </div>
            <div class="metric-item">
              <span class="metric-k">Recommended Max ¢</span>
              <span class="metric-v mono ${capCls}">${esc(capText)}</span>
            </div>
            <div class="metric-item">
              <span class="metric-k">Model Prob / Net Edge</span>
              <span class="metric-v mono">${Number(s.model_prob || 0).toFixed(1)}% / ${esc(edgeStr)}</span>
            </div>
            <div class="metric-item">
              <span class="metric-k">Log5 / AdjEM Δ</span>
              <span class="metric-v mono">${Number(s.log5 || 0).toFixed(1)}% / ${fmtSigned(s.adj_em_diff, 2)}</span>
            </div>
            <div class="metric-item">
              <span class="metric-k">12+1 W2_3COL Pick</span>
              <span class="metric-v mono">${esc(nr.pk_3col || "—")} (${nr.pillars_for_pick ?? 0}/3 Pillars)</span>
            </div>
          </div>

          <div class="card-actions">
            <div class="pillar-mini mono">
              <span>O_H/A: ${nr.o_home ?? "—"}/${nr.o_away ?? "—"}</span>
              <span>•</span>
              <span>#8 Floor: ${nr.floor8_home ?? "—"}/${nr.floor8_away ?? "—"}</span>
              <span>•</span>
              <span>D1 Slump: ${fmtSigned(nr.d1_slump_pick, 1)} pts</span>
              <span>•</span>
              <span>Shard ${s.exchange_shard} (MVE: ${s.mve_eligible ? "Yes" : "No"})</span>
            </div>
            <button type="button" class="btn-drawer" data-drawer-toggle="${esc(cardKey)}">
              ${isOpen ? "Hide 12+1 & 3-Pillar Drawer ▴" : "Inspect 12+1 & 3-Pillar Drawer ▾"}
            </button>
          </div>

          ${renderDrawer(s, cardKey)}
        </article>`;
      })
      .join("");
  }

  async function loadAllData() {
    try {
      const [sigResp, hlthResp] = await Promise.all([
        fetch("/api/signals/today", { cache: "no-store" }),
        fetch("/api/health", { cache: "no-store" }),
      ]);
      state.payload = await sigResp.json();
      state.health = await hlthResp.json();

      if (state.payload && state.payload.pst_window) {
        const w = state.payload.pst_window;
        els.metaWindow.textContent = `PST: ${w.today_pst} → ${w.tomorrow_pst}`;
      }
      if (state.health) {
        els.metaRss.textContent = `RSS: ${state.health.memory_rss_mb ?? "--"} MB`;
        els.metaSync.textContent = `Synced: ${state.health.last_sync_utc ?? "--"}`;
        els.invSubset.textContent = `✓ C ⊂ B ⊂ A Violations: ${state.health.subset_violations ?? 0}`;
      }
      renderCards();
    } catch (err) {
      els.container.innerHTML = `<div class="empty-state">Failed to load API payload: ${esc(err.message)}</div>`;
    }
  }

  document.getElementById("regime-tabs")?.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-regime]");
    if (!btn) return;
    state.regime = btn.getAttribute("data-regime");
    document.querySelectorAll(".regime-btn").forEach((b) => {
      const active = b === btn;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", active ? "true" : "false");
    });
    renderCards();
  });

  document.getElementById("scope-toggles")?.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-scope]");
    if (!btn) return;
    state.scope = btn.getAttribute("data-scope");
    document.querySelectorAll(".scope-btn").forEach((b) => b.classList.toggle("active", b === btn));
    renderCards();
  });

  els.search?.addEventListener("input", (ev) => {
    state.query = ev.target.value || "";
    renderCards();
  });

  els.container?.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-drawer-toggle]");
    if (!btn) return;
    const key = btn.getAttribute("data-drawer-toggle");
    if (state.openDrawers.has(key)) {
      state.openDrawers.delete(key);
    } else {
      state.openDrawers.add(key);
    }
    renderCards();
  });

  els.btnSync?.addEventListener("click", async () => {
    els.btnSync.disabled = true;
    els.syncLabel.textContent = "Syncing...";
    try {
      const resp = await fetch("/api/sync", { method: "POST" });
      const data = await resp.json();
      if (data.synced) {
        showToast(`Synced live ESPN + Kalshi orderbooks in ${data.duration_ms}ms (${data.active_signals_count} active signals).`);
        await loadAllData();
      } else if (data.cooldown_active) {
        showToast(`60s cooldown lock active — retry in ${data.retry_after_seconds}s.`);
      } else {
        showToast(`Sync status: ${data.status}`);
      }
    } catch (err) {
      showToast(`Sync error: ${err.message}`);
    } finally {
      els.btnSync.disabled = false;
      els.syncLabel.textContent = "Sync ESPN + Kalshi L5";
    }
  });

  loadAllData();
})();
