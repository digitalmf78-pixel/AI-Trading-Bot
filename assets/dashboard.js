(() => {
  "use strict";
  const DATA_ROOT = "./data";
  const state = { nse: null, ecms: null, ecmsMode: "eod", view: "overview" };
  const $ = (id) => document.getElementById(id);
  const safe = (value) => value === null || value === undefined || value === "" ? "—" : String(value);
  const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
  const dateText = (value) => {
    if (!value) return "—";
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString("en-IN", { timeZone:"Asia/Kolkata", dateStyle:"medium", timeStyle:"short" }) + " IST";
  };
  const pillClass = (value) => {
    const s = String(value || "").toUpperCase();
    if (["SUCCESS","AVAILABLE","PASS","COMPLETE","VALID"].some(x => s.includes(x))) return "good";
    if (["SKIP","STALE","WAIT","PARTIAL","UNKNOWN","NO DATA"].some(x => s.includes(x))) return "warn";
    if (["FAIL","ERROR","FAILED","INVALID"].some(x => s.includes(x))) return "bad";
    return "muted";
  };
  async function getJson(path) {
    try {
      const response = await fetch(path + "?t=" + Date.now(), { cache:"no-store" });
      if (!response.ok) return null;
      return await response.json();
    } catch (_) { return null; }
  }
  function rowsOf(dataset, key) {
    const value = dataset?.tables?.[key] ?? dataset?.[key] ?? [];
    return Array.isArray(value) ? value : [];
  }
  function runOf(dataset) { return dataset?.run || {}; }
  function statusOf(dataset) { return dataset?.data_status || {}; }
  function renderPill(el, value) {
    if (!el) return;
    el.className = "pill " + pillClass(value);
    el.textContent = safe(value || "NO DATA").toUpperCase();
  }
  function tableRender(headId, bodyId, rows, columns, searchText = "", detailId = "") {
    const head = $(headId), body = $(bodyId);
    if (!head || !body) return;
    const filtered = rows.filter(row => !searchText || Object.values(row).some(v => String(v ?? "").toLowerCase().includes(searchText)));
    head.innerHTML = "<tr>" + columns.map(c => "<th>" + escapeHtml(c.label) + "</th>").join("") + "</tr>";
    if (!filtered.length) {
      body.innerHTML = '<tr><td colspan="' + columns.length + '" class="empty">No matching published rows.</td></tr>';
      return;
    }
    body.innerHTML = filtered.slice(0, 500).map((row, index) => "<tr data-row-index=\"" + index + "\">" + columns.map(c => "<td>" + escapeHtml(row[c.key]) + "</td>").join("") + "</tr>").join("");
    if (detailId && $(detailId)) {
      body.querySelectorAll("tr[data-row-index]").forEach(tr => tr.addEventListener("click", () => {
        const selected = filtered[Number(tr.dataset.rowIndex)];
        $(detailId).innerHTML = "<h3>" + escapeHtml(selected.TckrSymb || "Selected stock") + "</h3><dl>" + Object.entries(selected).map(([key,value]) => "<dt>" + escapeHtml(key) + "</dt><dd>" + escapeHtml(safe(value)) + "</dd>").join("") + "</dl>";
      }));
    }
  }
  function filesRender(id, files) {
    const el = $(id); if (!el) return;
    el.innerHTML = (files || []).map(f => '<a class="file-chip" href="./' + escapeHtml(f.path || "") + '" download>' + escapeHtml(f.name || f.path || "Report") + "</a>").join("");
  }
  function renderOverview() {
    const nse = state.nse, ecms = state.ecms, nr = runOf(nse), er = runOf(ecms);
    const nseRows = rowsOf(nse, "watchlist"), ecmsRows = rowsOf(ecms, state.ecmsMode === "morning" ? "morning_research" : state.ecmsMode === "manual-observation" ? "manual_research" : "eod_research");
    renderPill($("nse-status-pill"), nse?.data_status?.status || "NO DATA");
    renderPill($("ecms-status-pill"), ecms?.data_status?.status || "NO DATA");
    $("nse-symbol-count").textContent = nse ? nseRows.length : "—";
    $("nse-asof").textContent = safe(nse?.data_status?.as_of_date);
    $("nse-run-time").textContent = nr.completed_at ? dateText(nr.completed_at) : "—";
    $("ecms-symbol-count").textContent = ecms ? ecmsRows.length : "—";
    $("ecms-asof").textContent = safe(ecms?.data_status?.as_of_date);
    $("ecms-run-time").textContent = er.completed_at ? dateText(er.completed_at) : "—";
    $("overview-updated").textContent = "Refreshed " + new Date().toLocaleTimeString("en-IN",{timeZone:"Asia/Kolkata"});
    const events = [];
    if (nse) events.push({system:"NSE V8",run:nr,scanner:nse?.data_status?.scanner_status || "UNKNOWN",data:nse});
    if (ecms) events.push({system:"ECMS",run:er,scanner:ecms?.data_status?.scanner_status || "UNKNOWN",data:ecms});
    $("activity-table").innerHTML = events.length ? events.map(e => "<tr><td>"+e.system+"</td><td>"+escapeHtml(e.run.run_number || e.run.id || "—")+"</td><td>"+escapeHtml(e.run.mode || "EOD")+"</td><td>"+escapeHtml(e.run.conclusion || "—")+"</td><td><span class='pill "+pillClass(e.scanner)+"'>"+escapeHtml(e.scanner)+"</span></td><td>"+escapeHtml(dateText(e.run.completed_at))+"</td><td>"+(e.run.url?'<a href="'+escapeHtml(e.run.url)+'" target="_blank" rel="noopener">Open run ↗</a>':"—")+"</td></tr>").join("") : '<tr><td colspan="7" class="empty">No published runs yet. The first completed scan will appear here.</td></tr>';
  }
  function renderNse() {
    const d=state.nse, run=runOf(d), status=statusOf(d), rows=rowsOf(d,"watchlist"), summary=d?.summary||{};
    renderPill($("nse-detail-status"),status.status||"NO DATA");
    $("nse-detail-rows").textContent=d?rows.length:"—";
    $("nse-watch-count").textContent=safe(summary.watch_count);
    $("nse-wait-count").textContent=safe(summary.wait_for_data_count);
    $("nse-last-success").textContent=dateText(status.last_success_at);
    $("nse-data-banner").textContent=d?(status.message||("Data date: "+safe(status.as_of_date)+" · Scanner: "+safe(status.scanner_status)+" · Workflow: "+safe(run.conclusion))):"NSE V8 data has not been published yet.";
    $("nse-data-banner").className="data-banner "+pillClass(status.status);
    const cols=[["TckrSymb","Symbol"],["EODWatchlistStatus","Watchlist"],["DeliveryCategory","Delivery"],["LiquidityTier","Liquidity"],["RVOL","RVOL"],["SetupType","Setup"],["TrendClassification","Trend"],["FundamentalAssessmentStatus","Fundamentals"],["PublicationDateStatus","Filing date"],["V8Score","V8 Score"],["ClsPric","Close"]];
    tableRender("nse-table-head","nse-table-body",rows,cols,$("nse-search").value.trim().toLowerCase(),"nse-stock-detail");
    filesRender("nse-files",d?.files);
    const allOutcomes=rowsOf(d,"signal_outcomes");
    const horizon=String($("nse-outcome-horizon")?.value||"5");
    const outcomes=allOutcomes.filter(row=>String(row.HorizonSessions)===horizon);
    const complete=outcomes.filter(row=>String(row.OutcomeStatus||"").toUpperCase()==="COMPLETE");
    const positive=complete.filter(row=>Number(row.CloseReturnPct)>0).length;
    const returns=complete.map(row=>Number(row.CloseReturnPct)).filter(Number.isFinite);
    $("nse-outcome-count").textContent=outcomes.length;
    $("nse-outcome-complete").textContent=complete.length;
    $("nse-outcome-positive").textContent=complete.length?((positive/complete.length)*100).toFixed(1)+"%":"—";
    $("nse-outcome-average").textContent=returns.length?(returns.reduce((a,b)=>a+b,0)/returns.length).toFixed(2)+"%":"—";
    tableRender("nse-outcomes-head","nse-outcomes-body",outcomes,[["EODDate","Signal date"],["TckrSymb","Symbol"],["EODWatchlistStatus","V8 status"],["V8Score","V8 score"],["HorizonEndDate","Outcome date"],["OutcomeStatus","Status"],["CloseReturnPct","Close return %"],["MFE_Pct","MFE %"],["MAE_Pct","MAE %"],["ObservedSessionCount","Sessions"],["PriceSource","Price source"]]);
    $("nse-health").innerHTML=healthRows(d);
  }
  function renderEcms() {
    const d=state.ecms, run=runOf(d), status=statusOf(d);
    const key=state.ecmsMode==="morning"?"morning_research":state.ecmsMode==="manual-observation"?"manual_research":"eod_research";
    const rows=rowsOf(d,key), pageRows=rowsOf(d,state.ecmsMode==="morning"?"morning_page":state.ecmsMode==="manual-observation"?"manual_page":"eod_page");
    renderPill($("ecms-detail-status"),status.status||"NO DATA");
    $("ecms-detail-rows").textContent=d?rows.length:"—";
    $("ecms-page-rows").textContent=d?pageRows.length:"—";
    $("ecms-mode-label").textContent=safe(run.mode||state.ecmsMode.toUpperCase());
    $("ecms-last-success").textContent=dateText(status.last_success_at);
    $("ecms-data-banner").textContent=d?(status.message||("Data date: "+safe(status.as_of_date)+" · Scanner: "+safe(status.scanner_status)+" · Workflow: "+safe(run.conclusion))):"ECMS data has not been published yet.";
    $("ecms-data-banner").className="data-banner "+pillClass(status.status);
    const cols=state.ecmsMode==="eod" ? [["TckrSymb","Symbol"],["EODResearchStatus","Research status"],["FundamentalShortlistStatus","Fundamentals"],["FundamentalVerificationStatus","XBRL verification"],["FundamentalMetricsCoverageStatus","Metric coverage"],["RVOL","RVOL"],["PageVolume","Page volume"],["LTP","LTP"],["ChangePct","Change %"],["NewsResearchStatus","News"],["UpcomingEventsResearchStatus","Events"],["ResearchContinuationStatus","Research continuation"]] : [["TckrSymb","Symbol"],["MorningStatus","Morning status"],["ConfirmationStatus","Confirmation"],["EODPageVolume","Prior EOD volume"],["MorningPageVolume","Morning volume"],["EODRVOL","EOD RVOL"],["MorningRVOL","Morning RVOL"],["MorningFundamentalGateStatus","Fundamental gate"],["MorningResearchContinuationStatus","Research continuation"],["MorningPageVolumeDataStatus","Page data"]];
    tableRender("ecms-table-head","ecms-table-body",rows,cols,$("ecms-search").value.trim().toLowerCase(),"ecms-stock-detail");
    const pageCols=[["TckrSymb","Symbol"],["Symbol","Page symbol"],["CompanyName","Company"],["Series","Series"],["LTP","LTP"],["LastPrice","Last price"],["ChangePct","Change %"],["PageVolume","Page volume"],["Volume","Volume"],["MainBoardEligible","Main Board eligible"],["PageUniverseStatus","Universe status"]];
    const availablePageCols=pageCols.filter(c=>pageRows.some(r=>Object.prototype.hasOwnProperty.call(r,c[0])));
    tableRender("ecms-page-table-head","ecms-page-table-body",pageRows,availablePageCols.length?availablePageCols:[["TckrSymb","Symbol"]],$("ecms-search").value.trim().toLowerCase());
    filesRender("ecms-files",d?.files);
    $("ecms-health").innerHTML=healthRows(d);
  }
  function healthRows(d) {
    if(!d)return "<dt>Status</dt><dd>Not published</dd>";
    const s=statusOf(d),r=runOf(d);
    const pairs=[["Data status",s.status],["Scanner status",s.scanner_status],["As-of date",s.as_of_date],["Last successful scan",dateText(s.last_success_at)],["Last workflow",r.conclusion],["Workflow run",r.url?'<a href="'+escapeHtml(r.url)+'" target="_blank" rel="noopener">'+escapeHtml(r.id||r.run_number||"Open run")+'</a>':r.id],["Source",s.source],["Warnings",(s.warnings||[]).join("; ")||"None reported"]];
    return pairs.map(p=>"<dt>"+escapeHtml(p[0])+"</dt><dd>"+(p[0]==="Workflow run"?p[1]:escapeHtml(safe(p[1])))+"</dd>").join("");
  }
  function renderHistory() {
    for(const [key,id] of [["nse","nse-history"],["ecms","ecms-history"]]){
      const el=$(id), d=state[key], history=d?.history||[];
      el.innerHTML=history.length?history.slice(0,30).map(item=>'<div class="timeline-item"><strong>'+escapeHtml(item.mode||item.system||key.toUpperCase())+' · '+escapeHtml(item.scanner_status||item.status||"UNKNOWN")+'</strong><small>'+escapeHtml(dateText(item.completed_at))+' · '+escapeHtml(item.conclusion||"—")+(item.url?' · <a href="'+escapeHtml(item.url)+'" target="_blank" rel="noopener">Run ↗</a>':"")+'</small></div>').join(""):'<p class="empty">No history published.</p>';
    }
  }
  let refreshInProgress = false;
  async function refresh() {
    if (refreshInProgress) return;
    refreshInProgress = true;
    const button = $("refresh-button");
    const status = $("refresh-status");
    if (button) { button.disabled = true; button.textContent = "↻ Fetching…"; }
    if (status) status.textContent = "Checking published files…";
    $("connection-label").textContent="Refreshing published datasets…";
    const [nse,ecms]=await Promise.all([getJson(DATA_ROOT+"/nse-v8/latest.json"),getJson(DATA_ROOT+"/ecms/latest.json")]);
    const nseLoaded = !!nse, ecmsLoaded = !!ecms;
    if (nseLoaded) state.nse=nse;
    if (ecmsLoaded) state.ecms=ecms;
    const publishedMode=String(ecms?.run?.mode||"").toLowerCase();
    if(["eod","morning","manual-observation"].includes(publishedMode)) state.ecmsMode=publishedMode;
    document.querySelectorAll("[data-ecms-mode]").forEach(b=>b.classList.toggle("active",b.dataset.ecmsMode===state.ecmsMode));
    $("connection-dot").classList.toggle("online",!!(nse||ecms));
    $("connection-label").textContent=state.nse||state.ecms?"Published data connected":"No published data feed found";
    renderOverview();renderNse();renderEcms();renderHistory();
    const loaded = [nseLoaded ? "NSE V8" : "", ecmsLoaded ? "ECMS" : ""].filter(Boolean);
    if (status) status.textContent = loaded.length ? "Updated: " + loaded.join(" + ") + " · " + new Date().toLocaleTimeString("en-IN",{timeZone:"Asia/Kolkata"}) : "Fetch failed · showing last loaded data";
    if (button) { button.disabled = false; button.textContent = "↻ Refresh data"; }
    refreshInProgress = false;
  }

  const API_BASE = String(window.NSE_API_BASE_URL || "").replace(/\/+$/, "");
  const SESSION_KEY = "nse_terminal_session";
  let pendingScanSystem = "";
  let scanInProgress = false;
  function setScanStatus(message) {
    const status = $("refresh-status");
    if (status) status.textContent = message;
  }
  function openAdminDialog(system) {
    pendingScanSystem = system;
    if (!API_BASE) {
      setScanStatus("Cloudflare Worker URL is not configured yet.");
      return;
    }
    const dialog = $("admin-dialog");
    $("admin-login-error").textContent = "";
    $("admin-passcode").value = "";
    if (typeof dialog.showModal === "function") dialog.showModal();
    else setScanStatus("This browser does not support secure login dialogs.");
  }
  async function launchScan(system) {
    if (scanInProgress) return;
    if (!API_BASE) return setScanStatus("Cloudflare Worker URL is not configured yet.");
    const token = sessionStorage.getItem(SESSION_KEY);
    if (!token) return openAdminDialog(system);
    scanInProgress = true;
    const buttons = document.querySelectorAll('[data-scan-system="' + system + '"]');
    buttons.forEach(button => { button.disabled = true; });
    setScanStatus("Sending " + (system === "nse-v8" ? "NSE V8 EOD" : "ECMS") + " trigger…");
    const startedAt = Date.now();
    try {
      const response = await fetch(API_BASE + "/api/scans/" + system, {
        method: "POST",
        headers: { "authorization": "Bearer " + token, "content-type": "application/json" },
        body: system === "nse-v8" ? JSON.stringify({ scan_mode: "EOD" }) : "{}",
        cache: "no-store"
      });
      const result = await response.json().catch(() => ({}));
      if (response.status === 401) {
        sessionStorage.removeItem(SESSION_KEY);
        return openAdminDialog(system);
      }
      if (!response.ok) throw new Error(result.message || result.error || ("HTTP " + response.status));
      setScanStatus(result.message + " Checking GitHub Actions status…");
      void pollScanStatus(system, token, startedAt);
    } catch (error) {
      setScanStatus("Scan trigger failed: " + (error instanceof Error ? error.message : "Unknown error"));
    } finally {
      scanInProgress = false;
      buttons.forEach(button => { button.disabled = false; });
    }
  }
  async function pollScanStatus(system, token, startedAt) {
    for (let attempt = 0; attempt < 60; attempt += 1) {
      await new Promise(resolve => window.setTimeout(resolve, 30000));
      try {
        const response = await fetch(API_BASE + "/api/scans/runs?system=" + encodeURIComponent(system), {
          headers: { "authorization": "Bearer " + token },
          cache: "no-store"
        });
        if (response.status === 401) {
          sessionStorage.removeItem(SESSION_KEY);
          setScanStatus("Session expired. Sign in again to check scan status.");
          return;
        }
        if (!response.ok) throw new Error("Status check HTTP " + response.status);
        const result = await response.json();
        const run = (result.runs || []).find(item => {
          const created = Date.parse(item.created_at || "");
          return Number.isFinite(created) && created >= startedAt - 120000;
        });
        if (!run) {
          setScanStatus("GitHub accepted the request. Waiting for the new workflow run to appear…");
          continue;
        }
        const label = system === "nse-v8" ? "NSE V8" : "ECMS";
        if (run.status === "completed") {
          setScanStatus(label + " scan " + String(run.conclusion || "completed").toUpperCase() +
            (run.html_url ? " · " + run.html_url : "") + ". Refresh dashboard data to load published results.");
          return;
        }
        setScanStatus(label + " scan: " + String(run.status || "pending").replaceAll("_", " ") +
          (run.html_url ? " · " + run.html_url : ""));
      } catch (error) {
        setScanStatus("Scan was dispatched; status check will retry. " +
          (error instanceof Error ? error.message : ""));
      }
    }
    setScanStatus("Scan is still running or status polling timed out. Check Scan History and refresh data later.");
  }
  async function authenticateAndRun(event) {
    event.preventDefault();
    const passcode = $("admin-passcode").value;
    const submit = $("admin-login-form").querySelector('button[type="submit"]');
    submit.disabled = true;
    $("admin-login-error").textContent = "Authenticating…";
    try {
      const response = await fetch(API_BASE + "/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ passcode }),
        cache: "no-store"
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.message || result.error || ("HTTP " + response.status));
      sessionStorage.setItem(SESSION_KEY, result.token);
      $("admin-dialog").close();
      const system = pendingScanSystem;
      pendingScanSystem = "";
      await launchScan(system);
    } catch (error) {
      $("admin-login-error").textContent = error instanceof Error ? error.message : "Authentication failed.";
    } finally {
      submit.disabled = false;
    }
  }
  function openView(view) {
    state.view=view;
    document.querySelectorAll(".view").forEach(el=>el.classList.toggle("active",el.id==="view-"+view));
    document.querySelectorAll(".nav-item").forEach(el=>el.classList.toggle("active",el.dataset.view===view));
    const titles={"overview":["Overview","A unified view of two independent research systems."],"nse-v8":["NSE V8 Swing Research","Mainboard EOD selection and research outputs."],"ecms":["ECMS Volume Gainers","Independent Morning and EOD volume-origin research."],"history":["Scan History","Separate execution timelines for each system."],"paper-trading":["Paper Trading","A separate ledger is not configured in this repository."],"strategy-rules":["Strategy Rules","Read-only access to the repository rulebook and data contracts."],"data-health":["Data Health","Freshness, provenance and workflow integrity."]};
    $("page-title").textContent=titles[view][0];$("page-subtitle").textContent=titles[view][1];
    window.scrollTo({top:0,behavior:"smooth"});
  }
  document.querySelectorAll("[data-view]").forEach(el=>el.addEventListener("click",()=>openView(el.dataset.view)));
  document.querySelectorAll("[data-open-view]").forEach(el=>el.addEventListener("click",()=>openView(el.dataset.openView)));
  document.querySelectorAll("[data-ecms-mode]").forEach(el=>el.addEventListener("click",()=>{state.ecmsMode=el.dataset.ecmsMode;document.querySelectorAll("[data-ecms-mode]").forEach(b=>b.classList.toggle("active",b===el));renderEcms();}));
  $("refresh-button").addEventListener("click",refresh);
  document.querySelectorAll("[data-scan-system]").forEach(button=>button.addEventListener("click",()=>launchScan(button.dataset.scanSystem)));
  $("admin-login-form").addEventListener("submit",authenticateAndRun);
  $("admin-cancel").addEventListener("click",()=>{$("admin-dialog").close();pendingScanSystem="";});
  $("nse-search").addEventListener("input",renderNse);$("ecms-search").addEventListener("input",renderEcms);$("nse-outcome-horizon").addEventListener("change",renderNse);
  refresh();
  window.setInterval(refresh,60000);
})();