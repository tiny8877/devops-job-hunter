/* DevOps Job Hunter dashboard: static, reads data/jobs.json produced by GitHub Actions. */
(() => {
  "use strict";
  const PAGE_SIZE = 12;
  const STORE_KEY = "djh.marks.v1";
  const $ = (id) => document.getElementById(id);
  const state = { data: null, jobs: [], review: [], free: [], tab: "main", page: 1, skills: new Set(), marks: loadMarks() };

  function loadMarks() {
    try { return JSON.parse(localStorage.getItem(STORE_KEY)) || { saved: {}, applied: {}, hidden: {} }; }
    catch { return { saved: {}, applied: {}, hidden: {} }; }
  }
  function saveMarks() { try { localStorage.setItem(STORE_KEY, JSON.stringify(state.marks)); } catch { /* private mode */ } }

  const safeUrl = (u) => (typeof u === "string" && /^https:\/\//i.test(u) ? u : null);
  const fmtDate = (iso) => {
    if (!iso) return "—";
    const d = new Date(iso);
    return isNaN(d) ? "—" : d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  };
  const fmtDateTime = (iso) => {
    if (!iso) return "never";
    const d = new Date(iso);
    return isNaN(d) ? "—" : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  };
  const ago = (iso) => {
    if (!iso) return "";
    const mins = Math.round((Date.now() - new Date(iso)) / 60000);
    if (mins < 60) return `${mins} min ago`;
    if (mins < 1440) return `${Math.round(mins / 60)} h ago`;
    return `${Math.round(mins / 1440)} d ago`;
  };
  const expLabel = (j) => j.exp_min != null && j.exp_max != null ? `${j.exp_min}–${j.exp_max} yrs`
    : j.exp_min != null ? `${j.exp_min}+ yrs` : (j.experience_text || "Not stated");

  function toast(msg) {
    const t = $("toast"); t.textContent = msg; t.classList.add("show");
    clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 1800);
  }
  async function copy(text, label) {
    try { await navigator.clipboard.writeText(text); }
    catch {
      const ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta);
      ta.select(); document.execCommand("copy"); ta.remove();
    }
    toast(`${label} copied`);
  }

  // ---------------------------------------------------------------- overview
  function renderStats() {
    const s = state.data.stats || {};
    const items = [
      ["Total discovered", s.total_discovered], ["Email-apply confirmed", s.confirmed_email_jobs],
      ["Listed matches", s.listed_jobs], ["New today", s.new_today],
      ["Strong matches (80+)", s.strong_matches], ["Avg match score", s.average_match_score],
    ];
    const root = $("stats"); root.replaceChildren();
    for (const [k, v] of items) {
      const el = document.createElement("div"); el.className = "stat";
      const vv = document.createElement("div"); vv.className = "v"; vv.textContent = v ?? 0;
      const kk = document.createElement("div"); kk.className = "k"; kk.textContent = k;
      el.append(vv, kk); root.append(el);
    }
    const meta = $("scanMeta"); meta.replaceChildren();
    const b = document.createElement("strong"); b.textContent = fmtDateTime(state.data.last_successful_scan);
    meta.append("Last successful scan: ", b, ` (${ago(state.data.last_successful_scan)})`);

    const grid = $("sourceStats"); grid.replaceChildren();
    for (const src of s.by_source || []) {
      const el = document.createElement("div"); el.className = "src";
      const name = document.createElement("div"); name.className = "name";
      const n = document.createElement("span"); n.textContent = src.name;
      const pill = document.createElement("span");
      const st = src.last_status || "pending";
      pill.className = "pill " + (st === "ok" ? "ok" : st === "unavailable" ? "warn" : st === "pending" ? "warn" : "bad");
      pill.textContent = st;
      name.append(n, pill);
      const info = document.createElement("div"); info.className = "note";
      info.textContent = `${src.listed} listed · ${src.discovered} seen · last run ${src.last_run ? ago(src.last_run) : "never"}`;
      el.append(name, info);
      const msg = src.last_error || src.last_note;
      if (msg) { const e = document.createElement("div"); e.className = "note"; e.textContent = msg; el.append(e); }
      grid.append(el);
    }
  }

  function buildFilterOptions() {
    const srcSel = $("fSource");
    [...new Set(state.jobs.concat(state.review, state.free).map((j) => j.source_label))].sort().forEach((s) => {
      const o = document.createElement("option"); o.value = s; o.textContent = s; srcSel.append(o);
    });
    const counts = {};
    state.jobs.concat(state.review, state.free).forEach((j) => (j.matched_skills || []).concat(j.skills || []).forEach((s) => { counts[s] = (counts[s] || 0) + 1; }));
    const top = Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, 24).map(([s]) => s);
    const box = $("fSkills"); box.replaceChildren();
    top.forEach((s) => {
      const c = document.createElement("button"); c.type = "button"; c.className = "chip"; c.textContent = s;
      c.setAttribute("aria-pressed", "false");
      c.addEventListener("click", () => {
        if (state.skills.has(s)) state.skills.delete(s); else state.skills.add(s);
        c.setAttribute("aria-pressed", String(state.skills.has(s))); state.page = 1; render();
      });
      box.append(c);
    });
  }

  // ----------------------------------------------------------------- filter
  function filtered() {
    const q = $("q").value.trim().toLowerCase();
    const ft = $("fTitle").value.trim().toLowerCase();
    const fc = $("fCompany").value.trim().toLowerCase();
    const fl = $("fLocation").value.trim().toLowerCase();
    const mode = $("fMode").value, exp = $("fExp").value, minScore = +$("fScore").value;
    const src = $("fSource").value, posted = +$("fPosted").value;
    const view = document.querySelector("input[name=view]:checked").value;
    const now = Date.now();
    const m = state.marks;
    const source = state.tab === "review" ? state.review : state.tab === "free" ? state.free : state.jobs;
    let out = source.filter((j) => {
      if (view === "active" && m.hidden[j.id]) return false;
      if (view === "saved" && !m.saved[j.id]) return false;
      if (view === "applied" && !m.applied[j.id]) return false;
      if (view === "hidden" && !m.hidden[j.id]) return false;
      if (ft && !j.title.toLowerCase().includes(ft)) return false;
      if (fc && !j.company.toLowerCase().includes(fc)) return false;
      if (fl && !(j.location || "").toLowerCase().includes(fl) && !(fl.includes("remote") && j.work_mode === "remote")) return false;
      if (mode && j.work_mode !== mode) return false;
      if (state.tab === "main" && j.match_score < minScore) return false;
      if (src && j.source_label !== src && !(j.sources_seen || []).includes(src)) return false;
      if (exp) {
        const [lo, hi] = exp.split("-").map(Number);
        const jl = j.exp_min ?? null, jh = j.exp_max ?? (jl != null ? jl + 3 : null);
        if (jl == null || jl > hi || jh < lo) return false;
      }
      if (posted) {
        const d = new Date(j.posted_at || j.discovered_at);
        if (isNaN(d) || now - d > posted * 86400000) return false;
      }
      if (state.skills.size) {
        const have = new Set((j.matched_skills || []).concat(j.skills || []));
        for (const s of state.skills) if (!have.has(s)) return false;
      }
      if (q) {
        const hay = [j.title, j.company, j.location, j.recruiter_email, j.application_instructions,
          (j.skills || []).join(" "), j.description_excerpt].join(" ").toLowerCase();
        if (!q.split(/\s+/).every((w) => hay.includes(w))) return false;
      }
      return true;
    });
    const sort = $("fSort").value;
    const t = (x) => new Date(x || 0).getTime();
    if (sort === "posted") out.sort((a, b) => t(b.posted_at || b.discovered_at) - t(a.posted_at || a.discovered_at));
    else if (sort === "discovered") out.sort((a, b) => t(b.discovered_at) - t(a.discovered_at));
    else out.sort((a, b) => b.match_score - a.match_score || t(b.posted_at) - t(a.posted_at));
    return out;
  }

  // ----------------------------------------------------------------- render
  function scoreClass(cat) {
    return { "Excellent Match": "exc", "Strong Match": "strong", "Good Match": "good", "Moderate Match": "mod" }[cat] || "";
  }
  function link(href, text) {
    const u = safeUrl(href); if (!u) return null;
    const a = document.createElement("a"); a.href = u; a.target = "_blank"; a.rel = "noopener noreferrer"; a.textContent = text; return a;
  }
  function chips(el, list, miss) {
    el.replaceChildren();
    (list || []).forEach((s) => { const t = document.createElement("span"); t.className = "tag" + (miss ? " miss" : ""); t.textContent = s; el.append(t); });
    if (!list || !list.length) el.textContent = "—";
  }

  function card(j) {
    const node = $("cardTpl").content.firstElementChild.cloneNode(true);
    const m = state.marks;
    node.classList.toggle("is-applied", !!m.applied[j.id]);
    node.classList.toggle("is-saved", !!m.saved[j.id]);
    node.querySelector(".title").textContent = j.title;
    node.querySelector(".company").textContent = j.company;
    const sc = node.querySelector(".score");
    sc.classList.add(scoreClass(j.match_category));
    sc.setAttribute("aria-label", `Match score ${j.match_score} out of 100, ${j.match_category}`);
    node.querySelector(".score-num").textContent = j.match_score;
    node.querySelector(".score-cat").textContent = j.match_category;
    const meta = node.querySelector(".meta");
    const mode = { remote: "Remote", hybrid: "Hybrid", onsite: "Onsite", unknown: "Mode not stated" }[j.work_mode] || j.work_mode;
    const locText = (j.location || "").toLowerCase().includes(j.work_mode) ? j.location : `${j.location} · ${mode}`;
    [["Location", locText], ["Experience", expLabel(j)], ["Posted", fmtDate(j.posted_at)],
      ["Discovered", fmtDate(j.discovered_at)], ["Source", j.source_label],
      ["Status", j.verification_status + (j.evidence_type === "search_snippet" ? " (from indexed post text)" : "")]]
      .forEach(([k, v]) => { const li = document.createElement("li"); const b = document.createElement("strong"); b.textContent = k + ": "; li.append(b, v); meta.append(li); });
    if (j.freelance_flags && j.freelance_flags.length) { const rr = node.querySelector(".review-reason"); rr.hidden = false; rr.textContent = "Check: " + j.freelance_flags.join(" · "); }
    if (j.review_reason) { const rr = node.querySelector(".review-reason"); rr.hidden = false; rr.textContent = "Needs review: " + j.review_reason; }
    const em = node.querySelector(".email");
    if (j.engagement === "freelance" && j.contact) {
      const row = node.querySelector(".apply-row");
      const parts = [Object.assign(document.createElement("span"), { className: "label", textContent: "Contact" })];
      const fe = j.contact.email || j.recruiter_email;
      if (fe) parts.push(Object.assign(document.createElement("a"), { className: "email", textContent: fe, href: "mailto:" + encodeURIComponent(fe).replace("%40", "@") }));
      (j.contact.whatsapp || []).forEach((n) => { if (/^\d{10,15}$/.test(n)) parts.push(Object.assign(document.createElement("a"), { className: "email", textContent: "WhatsApp +" + n, href: "https://wa.me/" + n, target: "_blank", rel: "noopener" })); });
      if (j.contact.dm) parts.push(link(j.contact.post_url || j.original_url, "DM / comment on LinkedIn post ↗"));
      else if (parts.length === 1) parts.push(link(j.contact.post_url || j.original_url, "No contact shown: open the post ↗"));
      row.replaceChildren(...parts.filter(Boolean));
    } else if (j.recruiter_email) {
      em.textContent = j.recruiter_email; em.href = "mailto:" + encodeURIComponent(j.recruiter_email).replace("%40", "@");
    } else {
      node.querySelector(".apply-row").replaceChildren(Object.assign(document.createElement("span"), { className: "label", textContent: "Email not verified: open the original post to check" }));
    }
    node.querySelector(".instructions").textContent = j.application_instructions || j.evidence_excerpt || "";
    chips(node.querySelector(".matched"), j.matched_skills, false);
    chips(node.querySelector(".missing"), j.missing_skills, true);
    node.querySelector(".why").textContent = [j.match_explanation, j.match_gaps].filter(Boolean).join(" · ");
    const links = node.querySelector(".links");
    const li = link(j.linkedin_url, "Original LinkedIn post ↗");
    const orig = !j.linkedin_url || j.original_url !== j.linkedin_url ? link(j.original_url, "Original job post ↗") : null;
    const car = j.career_url && j.career_url !== j.original_url ? link(j.career_url, "Company careers page ↗") : null;
    const ev = j.evidence_url && j.evidence_url !== j.original_url ? link(j.evidence_url, "Evidence source ↗") : null;
    [li, orig, car, ev].filter(Boolean).forEach((a) => links.append(a));

    const setBtn = (act, key, on, off) => {
      const b = node.querySelector(`[data-act=${act}]`);
      b.textContent = m[key][j.id] ? on : off; b.setAttribute("aria-pressed", String(!!m[key][j.id]));
      b.addEventListener("click", () => {
        if (m[key][j.id]) delete m[key][j.id]; else m[key][j.id] = new Date().toISOString();
        saveMarks(); render();
        toast(m[key][j.id] ? `${off.replace("Mark ", "")}: done` : "Undone");
      });
    };
    setBtn("save", "saved", "Saved ✓", "Save");
    setBtn("applied", "applied", "Applied ✓", "Mark applied");
    setBtn("hide", "hidden", "Unhide", "Hide");
    const ce = node.querySelector("[data-act=copy-email]");
    if (ce) ce.addEventListener("click", () => copy(j.recruiter_email, "Email"));
    node.querySelector("[data-act=copy-instr]").addEventListener("click", () => copy(j.application_instructions || j.evidence_excerpt || "", "Instructions"));
    return node;
  }

  function render() {
    const list = filtered();
    const pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
    state.page = Math.min(state.page, pages);
    const slice = list.slice((state.page - 1) * PAGE_SIZE, state.page * PAGE_SIZE);
    const root = $("jobList"); root.replaceChildren(...slice.map(card));
    $("resultCount").textContent = `${list.length} job${list.length === 1 ? "" : "s"}` + (pages > 1 ? ` · page ${state.page} of ${pages}` : "");
    const empty = $("empty");
    empty.hidden = list.length > 0;
    if (!list.length) {
      empty.textContent = state.tab === "free" ? "No freelance projects found yet." : state.tab === "review" ? "Nothing waiting for review." : state.jobs.length
        ? "No jobs match these filters."
        : "No confirmed email-application jobs yet. The scanner runs every 30 minutes; check Sources for status.";
    }
    const pager = $("pager"); pager.replaceChildren();
    if (pages > 1) {
      const mk = (label, p, disabled, current) => {
        const b = document.createElement("button"); b.type = "button"; b.className = "btn small ghost"; b.textContent = label;
        b.disabled = disabled; if (current) b.setAttribute("aria-current", "page"), b.setAttribute("aria-pressed", "true");
        b.addEventListener("click", () => { state.page = p; render(); window.scrollTo({ top: root.offsetTop - 90, behavior: "smooth" }); });
        pager.append(b);
      };
      mk("‹ Prev", state.page - 1, state.page === 1);
      for (let p = Math.max(1, state.page - 2); p <= Math.min(pages, state.page + 2); p++) mk(String(p), p, false, p === state.page);
      mk("Next ›", state.page + 1, state.page === pages);
    }
  }

  function setTab(t) {
    state.tab = t; state.page = 1;
    $("tabMain").setAttribute("aria-selected", String(t === "main"));
    $("tabReview").setAttribute("aria-selected", String(t === "review"));
    $("reviewNote").hidden = t !== "review";
    $("tabFree").setAttribute("aria-selected", String(t === "free"));
    $("freeNote").hidden = t !== "free";
    render();
  }

  function wire() {
    $("tabMain").addEventListener("click", () => setTab("main"));
    $("tabReview").addEventListener("click", () => setTab("review"));
    $("tabFree").addEventListener("click", () => setTab("free"));
    ["q", "fTitle", "fCompany", "fLocation"].forEach((id) => $(id).addEventListener("input", () => { state.page = 1; render(); }));
    ["fMode", "fExp", "fSource", "fPosted", "fSort"].forEach((id) => $(id).addEventListener("change", () => { state.page = 1; render(); }));
    $("fScore").addEventListener("input", (e) => { $("fScoreOut").textContent = e.target.value; state.page = 1; render(); });
    document.querySelectorAll("input[name=view]").forEach((r) => r.addEventListener("change", () => { state.page = 1; render(); }));
    $("resetFilters").addEventListener("click", () => {
      ["q", "fTitle", "fCompany", "fLocation"].forEach((id) => ($(id).value = ""));
      ["fMode", "fExp", "fSource", "fPosted"].forEach((id) => ($(id).value = ""));
      $("fSort").value = "score"; $("fScore").value = 60; $("fScoreOut").textContent = "60";
      state.skills.clear(); document.querySelectorAll("#fSkills .chip").forEach((c) => c.setAttribute("aria-pressed", "false"));
      document.querySelector("input[name=view][value=active]").checked = true; state.page = 1; render();
    });
    $("toggleFilters").addEventListener("click", (e) => {
      const f = $("filters"); f.classList.toggle("open"); e.currentTarget.setAttribute("aria-expanded", String(f.classList.contains("open")));
    });
  }

  async function init() {
    wire();
    try {
      const res = await fetch("data/jobs.json", { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      state.data = await res.json();
    } catch (e) {
      state.data = { stats: {}, jobs: [] };
      $("scanMeta").textContent = "Could not load data/jobs.json (" + e.message + ")";
    }
    state.jobs = state.data.jobs || [];
    state.review = state.data.review_jobs || [];
    $("cntMain").textContent = `(${state.jobs.length})`;
    $("cntReview").textContent = `(${state.review.length})`;
    state.free = state.data.freelance_jobs || [];
    $("cntFree").textContent = `(${state.free.length})`;
    if (!state.jobs.length && state.review.length) setTab("review");
    if (state.data.stats) renderStats();
    buildFilterOptions();
    render();
  }
  document.addEventListener("DOMContentLoaded", init);
})();
