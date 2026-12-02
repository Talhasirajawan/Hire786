"use strict";
const $ = id => document.getElementById(id);
function el(tag, cls, text){
  const e = document.createElement(tag);
  if(tag === "input") e.type = "text";
  if(cls) e.className = cls;
  if(text !== undefined && text !== null) e.textContent = text;
  return e;
}
function safeUrl(u){ return /^https?:\/\//i.test(u||"") ? u : "#"; }

/* ================================================================ THEME TOGGLE */
function initTheme(){
  const btn = $("theme-btn"), icon = $("theme-icon");
  const getTheme = () => localStorage.getItem("hiretron.theme") || "system";
  
  function updateThemeUI(t){
    const isDark = t === "dark" || (t === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.setAttribute("data-theme", isDark ? "dark" : "light");
    btn.title = `Theme: ${t} (click to change)`;
    if(t === "system"){
      icon.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>';
    } else if(t === "dark"){
      icon.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>';
    } else {
      icon.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/></svg>';
    }
  }

  btn.onclick = () => {
    const cur = getTheme();
    const next = cur === "system" ? "dark" : cur === "dark" ? "light" : "system";
    localStorage.setItem("hiretron.theme", next);
    updateThemeUI(next);
    toast(`Theme set to ${next}`);
  };

  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    if(getTheme() === "system") updateThemeUI("system");
  });
  updateThemeUI(getTheme());
}
initTheme();

/* ================================================================ TOAST / ERROR CENTER */
function toast(msg, isErr=false){
  const c = $("toast-container");
  const t = el("div", "toast" + (isErr ? " err" : " ok"));
  
  const icon = el("div", "toast-icon");
  icon.innerHTML = isErr ? '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>' : '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>';
  t.appendChild(icon);
  
  const cnt = el("div", "toast-msg");
  cnt.appendChild(el("div", "", msg));
  t.appendChild(cnt);
  
  const close = el("button", "toast-close", "×");
  close.title = "Dismiss";
  close.onclick = () => {
    t.style.opacity = "0";
    t.style.transform = "translateY(10px) scale(0.95)";
    setTimeout(() => t.remove(), 200);
  };
  t.appendChild(close);
  c.appendChild(t);
  
  // Notice: errors DO NOT auto-dismiss on timer, solving the user's issue!
  if(!isErr){
    setTimeout(() => {
      if(t.isConnected){
        t.style.opacity = "0";
        t.style.transform = "translateY(10px) scale(0.95)";
        setTimeout(() => t.remove(), 200);
      }
    }, 4500);
  }
}

/* ================================================================ API & STORAGE */
async function api(path, body){
  const opt = body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
  const r = await fetch(path, opt);
  let d = {};
  try { d = await r.json(); } catch(e){}
  if(!r.ok){
    const m = d.error || ("HTTP " + r.status);
    const e = new Error(m);
    e.data = d;
    throw e;
  }
  return d;
}

const store = {
  get(k, d){
    try {
      const v = localStorage.getItem("hiretron." + k);
      return v === null ? d : JSON.parse(v);
    } catch(e){ return d; }
  },
  set(k, v){
    try { localStorage.setItem("hiretron." + k, JSON.stringify(v)); } catch(e){}
  }
};

function getPath(o, p){ return p.split(".").reduce((a, k) => a == null ? undefined : a[k], o); }
function setPath(o, p, v){
  const ks = p.split(".");
  let a = o;
  ks.slice(0, -1).forEach(k => {
    if(a[k] == null || typeof a[k] !== "object") a[k] = {};
    a = a[k];
  });
  a[ks[ks.length - 1]] = v;
}
const fmtTime = t => {
  if(!t) return "";
  const d = new Date(t);
  return isNaN(d) ? t : d.toLocaleString([], {dateStyle: "medium", timeStyle: "short"});
};

/* ================================================================ DISPLAY LABELS */
// The words the page shows for stored values, in one place so every view uses the same terms.
const LABELS = {
  status: {new: "New", interested: "Shortlisted", applied: "Applied", interview: "Interviewing", offer: "Offer",
           rejected: "Archived"},
  remote: {remote: "Remote", hybrid: "Hybrid", onsite: "On-site", unknown: "Work mode unknown"},
  seniority: {unspecified: "Mid-level", junior: "Junior", senior: "Senior", very_senior: "Lead and above",
              student: "Student / intern"},
  german: {required: "required", likely: "likely required", plus: "a plus", no: "not required",
           unlikely: "unlikely", unknown: "unknown"},
  language: {de: "German", en: "English", mixed: "Mixed", unknown: "Unknown"},
};
const labelOf = (kind, value) => (LABELS[kind] || {})[value] ?? value ?? "";

/* ================================================================ NAVIGATION */
let currentView = store.get("view", "jobs");
if(!Array.from(document.querySelectorAll("#main-nav button"))
  .some(button => button.dataset.view === currentView)){
  currentView = "jobs";
}
function initNav(){
  const navBtns = document.querySelectorAll("#main-nav button");
  navBtns.forEach(btn => {
    btn.onclick = () => switchView(btn.dataset.view);
  });
}
function switchView(k){
  currentView = k;
  store.set("view", k);
  document.querySelectorAll("#main-nav button").forEach(b => {
    b.classList.toggle("active", b.dataset.view === k);
  });
  // Show filter panel only in jobs view
  const fp = document.getElementById("sidebar-filters");
  const sep = document.getElementById("filter-sep");
  if(fp){ fp.style.display = k === "jobs" ? "" : "none"; }
  if(sep){ sep.style.display = k === "jobs" ? "" : "none"; }
  $("filter-fab").style.display = k === "jobs" ? "" : "none";  // "" = CSS decides (shown only when collapsed)
  document.querySelectorAll(".yt-main > .view").forEach(v => {
    v.classList.toggle("active", v.id === "v-" + k);
  });
  if(k === "jobs") loadJobs(true);
  if(k === "review") loadRelevanceReview(true);
  if(k === "stats") loadStats();
  if(k === "run") loadHistory();
  if(k === "settings") {
    initSettingsSubnav();
    labRun();
    loadCompanies();
  }
}
initNav();

/* ================================================================ SETTINGS SUB-NAV */
const SECTIONS = ["search", "ranking", "exclusions", "sources", "companies", "alerts", "application-profile"];
let currentSettingsTab = store.get("settingsTab", "search");
function initSettingsSubnav(){
  const tabBtns = document.querySelectorAll("#settings-nav button");
  tabBtns.forEach(btn => {
    btn.onclick = () => switchSettingsTab(btn.dataset.tab);
  });
  switchSettingsTab(currentSettingsTab);
}
function switchSettingsTab(tab){
  if(!SECTIONS.includes(tab)) tab = "search";  // e.g. a section id stored by an older version
  currentSettingsTab = tab;
  store.set("settingsTab", tab);
  document.querySelectorAll("#settings-nav button").forEach(b => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });
  document.querySelectorAll(".settings-section").forEach(s => {
    s.classList.toggle("active", s.id === "st-" + tab);
  });
  if(tab === "application-profile") loadApplicationProfiles();
  if(tab === "ranking") labRun();
}

/* ================================================================ APPLICATION PROFILE JSON */
const APPLICATION_PROFILE_FILES = ["personal_information", "profile_data", "experience_data"];
let applicationProfilesLoaded = false;
let applicationProfileDrafts = {};
let applicationProfileSaved = {};
let extractedApplicationProfiles = null;
let extractedApplicationProfileBefore = null;

function applicationProfilesDirty(){
  return APPLICATION_PROFILE_FILES.some(name => applicationProfileDrafts[name] !== applicationProfileSaved[name]);
}
function showApplicationProfile(){
  const name = $("application-profile-file").value;
  $("application-profile-json").value = applicationProfileDrafts[name] || "";
  updateApplicationProfileStatus();
}
function updateApplicationProfileStatus(){
  const name = $("application-profile-file").value;
  const dirty = applicationProfileDrafts[name] !== applicationProfileSaved[name];
  $("application-profile-state").textContent = dirty ? "Unsaved changes" : "Saved";
  $("application-profile-save").disabled = !dirty;
}
async function loadApplicationProfiles(){
  if(applicationProfilesLoaded) return;
  try {
    const d = await api("/api/application-profiles");
    for(const name of APPLICATION_PROFILE_FILES){
      const text = JSON.stringify(d.profiles[name], null, 2);
      applicationProfileDrafts[name] = text;
      applicationProfileSaved[name] = text;
    }
    applicationProfilesLoaded = true;
    showApplicationProfile();
  } catch(e){
    toast(e.message, true);
  }
}
$("application-profile-file").onchange = showApplicationProfile;
$("application-profile-json").oninput = () => {
  applicationProfileDrafts[$("application-profile-file").value] = $("application-profile-json").value;
  updateApplicationProfileStatus();
};
$("application-profile-save").onclick = async () => {
  const name = $("application-profile-file").value;
  const text = $("application-profile-json").value;
  try {
    const profile = JSON.parse(text);
    if(!profile || typeof profile !== "object" || Array.isArray(profile)){
      throw new Error("Profile JSON must be an object.");
    }
    const d = await api("/api/application-profiles", {name, text});
    applicationProfileDrafts[name] = d.text;
    applicationProfileSaved[name] = d.text;
    if(extractedApplicationProfiles){
      extractedApplicationProfiles[name] = JSON.parse(d.text);
      renderApplicationProfileDiff();
    }
    showApplicationProfile();
    toast("Saved " + name + ".json");
  } catch(e){
    toast(e.message, true);
  }
};

$("application-profile-latex").onchange = () => {
  $("application-profile-extract").disabled = !$("application-profile-latex").files.length;
  extractedApplicationProfiles = null;
  extractedApplicationProfileBefore = null;
  $("application-profile-diff").replaceChildren();
};
$("application-profile-extract").onclick = async () => {
  const input = $("application-profile-latex");
  const file = input.files[0];
  if(!file) return;
  try {
    await loadApplicationProfiles();
    const tex = await file.text();
    const d = await api("/api/application-profiles/import", {tex});
    extractedApplicationProfiles = d.profiles;
    extractedApplicationProfileBefore = d.before;
    for(const name of APPLICATION_PROFILE_FILES){
      const previousSaved = applicationProfileSaved[name];
      const wasClean = applicationProfileDrafts[name] === previousSaved;
      applicationProfileSaved[name] = JSON.stringify(d.before[name], null, 2);
      if(wasClean) applicationProfileDrafts[name] = applicationProfileSaved[name];
    }
    showApplicationProfile();
    renderApplicationProfileDiff();
    toast("Review the extracted values, then save each file");
  } catch(e){
    toast(e.message, true);
  }
};

$("application-profile-restore").onclick = async () => {
  try {
    await api("/api/application-profiles/restore");
    applicationProfilesLoaded = false;
    applicationProfileDrafts = {};
    applicationProfileSaved = {};
    extractedApplicationProfiles = null;
    extractedApplicationProfileBefore = null;
    $("application-profile-diff").replaceChildren();
    await loadApplicationProfiles();
    toast("Default profiles restored");
  } catch(e){
    toast(e.message, true);
  }
};

function flattenProfile(value, prefix="", result={}){
  if(value && typeof value === "object"){
    const entries = Array.isArray(value)
      ? value.map((item, index) => [String(index), item])
      : Object.entries(value);
    if(!entries.length && prefix) result[prefix] = Array.isArray(value) ? "[]" : "{}";
    for(const [key, item] of entries){
      flattenProfile(item, Array.isArray(value) ? `${prefix}[${key}]` : (prefix ? `${prefix}.${key}` : key), result);
    }
  } else if(prefix){
    result[prefix] = JSON.stringify(value);
  }
  return result;
}
function profilePathTokens(path){
  return [...path.matchAll(/([^[.\]]+)|\[(\d+)\]/g)].map(match =>
    match[2] === undefined ? match[1] : Number(match[2])
  );
}
function getProfilePath(profile, path){
  return profilePathTokens(path).reduce((value, key) => value == null ? undefined : value[key], profile);
}
function setProfilePath(profile, path, value){
  const tokens = profilePathTokens(path);
  let current = profile;
  for(let i = 0; i < tokens.length - 1; i++){
    current = current[tokens[i]];
    if(current == null) throw new Error("Cannot edit this nested field.");
  }
  if(!tokens.length) throw new Error("Cannot edit the profile root from this field.");
  current[tokens[tokens.length - 1]] = value;
}
function profileTextValue(value){
  return typeof value === "string" ? value : value === undefined ? "" : JSON.stringify(value);
}
function updateProfileDiffSaveButtons(){
  for(const name of APPLICATION_PROFILE_FILES){
    const button = $("application-profile-save-preview-" + name);
    if(!button || !extractedApplicationProfiles) continue;
    const invalid = button.closest(".profile-diff-file").querySelector(".profile-diff-invalid");
    const before = flattenProfile(extractedApplicationProfileBefore[name]);
    const after = flattenProfile(extractedApplicationProfiles[name]);
    const hasChanges = [...new Set([...Object.keys(before), ...Object.keys(after)])]
      .some(path => before[path] !== after[path]);
    const isSaved = JSON.stringify(extractedApplicationProfiles[name], null, 2) === applicationProfileSaved[name];
    button.disabled = Boolean(invalid) || !hasChanges || isSaved;
    button.textContent = isSaved && hasChanges ? "Saved" : hasChanges ? "Save this file" : "No changes";
  }
}
async function saveExtractedApplicationProfile(name){
  const profile = extractedApplicationProfiles[name];
  if(!profile || typeof profile !== "object" || Array.isArray(profile)){
    throw new Error(name + ".json must be an object.");
  }
  const text = JSON.stringify(profile, null, 2);
  const d = await api("/api/application-profiles", {name, text});
  applicationProfileDrafts[name] = d.text;
  applicationProfileSaved[name] = d.text;
  if($("application-profile-file").value === name) showApplicationProfile();
  renderApplicationProfileDiff();
  toast("Saved " + name + ".json");
}
function renderApplicationProfileDiff(){
  const container = $("application-profile-diff");
  container.replaceChildren();
  if(!extractedApplicationProfiles || !extractedApplicationProfileBefore) return;

  for(const name of APPLICATION_PROFILE_FILES){
    const before = flattenProfile(extractedApplicationProfileBefore[name]);
    const after = flattenProfile(extractedApplicationProfiles[name]);
    const fields = [...new Set([...Object.keys(before), ...Object.keys(after)])]
      .filter(path => before[path] !== after[path])
      .sort();
    const section = el("section", "profile-diff-file");
    section.appendChild(el("h3", "", name + ".json"));
    section.appendChild(el("p", "", `${fields.length} changed field${fields.length === 1 ? "" : "s"}`));
    if(!fields.length){
      section.appendChild(el("div", "profile-diff-empty", "No extracted changes for this file."));
      container.appendChild(section);
      continue;
    }

    const table = el("table", "profile-diff-table");
    const head = el("thead");
    const headerRow = el("tr");
    for(const label of ["Field", "Before", "After"]) headerRow.appendChild(el("th", "", label));
    head.appendChild(headerRow);
    table.appendChild(head);
    const body = el("tbody");
    for(const path of fields){
      const row = el("tr");
      row.appendChild(el("td", "", path));
      row.appendChild(el("td", "profile-diff-old", Object.hasOwn(before, path) ? before[path] : "(not set)"));
      const newCell = el("td", "profile-diff-new");
      const editor = document.createElement("textarea");
      editor.className = "profile-diff-edit";
      editor.value = profileTextValue(getProfilePath(extractedApplicationProfiles[name], path));
      editor.setAttribute("aria-label", `Extracted value for ${name}.${path}`);
      editor.oninput = () => {
        const existingValue = getProfilePath(extractedApplicationProfiles[name], path);
        let value = editor.value;
        if(typeof existingValue !== "string"){
          try {
            value = JSON.parse(editor.value);
          } catch(e){
            editor.classList.add("profile-diff-invalid");
            editor.setAttribute("aria-invalid", "true");
            updateProfileDiffSaveButtons();
            return;
          }
        }
        try {
          setProfilePath(extractedApplicationProfiles[name], path, value);
          editor.classList.remove("profile-diff-invalid");
          editor.removeAttribute("aria-invalid");
        } catch(e){
          editor.classList.add("profile-diff-invalid");
          editor.setAttribute("aria-invalid", "true");
        }
        updateProfileDiffSaveButtons();
      };
      newCell.appendChild(editor);
      row.appendChild(newCell);
      body.appendChild(row);
    }
    table.appendChild(body);
    section.appendChild(table);
    const saveButton = el("button", "btn primary profile-diff-save", "Save this file");
    saveButton.id = "application-profile-save-preview-" + name;
    saveButton.onclick = async () => {
      saveButton.disabled = true;
      try {
        await saveExtractedApplicationProfile(name);
      } catch(e){
        toast(e.message, true);
        updateProfileDiffSaveButtons();
      }
    };
    section.appendChild(saveButton);
    container.appendChild(section);
  }
  updateProfileDiffSaveButtons();
}

/* ================================================================ CONFIG STATE */
let CFG = null, SAVED = "", META = {};
async function loadConfig(){
  const d = await api("/api/config");
  META = d;
  CFG = d.config;
  SAVED = JSON.stringify(CFG);
  buildSettings();
  dirty();
}
let PENDING_ENV = {};  // API keys typed but not saved yet (saved to .env by the same save bar)
function unsaved(){  // config edits or typed API keys not saved yet
  return !!CFG && (JSON.stringify(CFG) !== SAVED || Object.keys(PENDING_ENV).length > 0);
}
function dirty(){
  $("savebar").classList.toggle("active", unsaved());
  $("sb-rescore").checked = (CFG.dashboard || {}).rescore_on_save !== false;
}
function changed(){
  dirty();
  clearTimeout(changed.t);
  changed.t = setTimeout(labRun, 300);
}
$("sb-discard").onclick = () => {
  CFG = JSON.parse(SAVED);
  PENDING_ENV = {};
  buildSettings();
  dirty();
  toast("Changes discarded");
};
$("sb-save").onclick = async () => {
  try {
    if(Object.keys(PENDING_ENV).length){
      await api("/api/env", {env: PENDING_ENV});
      PENDING_ENV = {};
      toast("API keys saved");
    }
    if(JSON.stringify(CFG) !== SAVED){
      const d = await api("/api/config", {config: CFG, rescore: $("sb-rescore").checked});
      toast("Settings saved" + (d.rescored !== undefined ? ` · rescored ${d.rescored} jobs` : ""));
      (d.warnings || []).forEach(w => toast(w, true));
      if(currentView === "jobs") loadJobs(true);
    }
    await loadConfig();  // fresh key status chips and saved state
  } catch(e){
    toast(e.message, true);
    ((e.data || {}).warnings || []).forEach(w => toast(w, true));
  }
};

/* ================================================================ FIELD BINDERS */
// Every setting is one row: name (+ help) on the left, its control on the right. Lists are "wide" (control below).
function switchEl(checked, onchange, title){
  const l = el("label", "switch");
  if(title) l.title = title;
  const c = el("input");
  c.type = "checkbox";
  c.checked = !!checked;
  c.onchange = () => onchange(c.checked);
  l.appendChild(c);
  l.appendChild(el("span", "track"));
  return l;
}
function row(host, label, help, control, wide=false){
  host.classList.add("set-host");
  const r = el("div", "set-row" + (wide ? " wide" : ""));
  if(label || help){
    const t = el("div", "set-label", label || "");
    if(help) t.appendChild(el("div", "set-help", help));
    r.appendChild(t);
  }
  const c = el("div", "set-ctl");
  c.appendChild(control);
  r.appendChild(c);
  host.appendChild(r);
  return r;
}
function rxOk(p){ try { new RegExp(p.replace(/\(\?[a-z]+\)/g, ""), "i"); return true; } catch(e){ return false; } }

function tagList(host, path, o={}){
  host.innerHTML = "";
  const box = el("div", "tags");
  row(host, o.label, o.help, box, true);
  const render = () => {
    box.innerHTML = "";
    const arr = getPath(CFG, path) || [];
    arr.forEach((v, i) => {
      const t = el("span", "tag" + (o.rx ? " rx" : "") + (o.rx && !rxOk(v) ? " badrx" : ""));
      t.title = v;
      t.appendChild(el("span", "", v));
      const x = el("button", "", "×");
      x.title = "Remove";
      x.onclick = () => {
        arr.splice(i, 1);
        setPath(CFG, path, arr);
        render();
        changed();
      };
      t.appendChild(x);
      box.appendChild(t);
    });
    const inp = el("input");
    inp.placeholder = o.placeholder || (o.rx ? "Add regex, press Enter" : "Add term, press Enter");
    inp.onkeydown = e => {
      if((e.key === "Enter" || (e.key === "," && !o.rx)) && inp.value.trim()){
        e.preventDefault();
        add([inp.value]);
      } else if(e.key === "Backspace" && !inp.value && arr.length){
        arr.pop();
        setPath(CFG, path, arr);
        render();
        changed();
      }
    };
    inp.onpaste = e => {
      const t = (e.clipboardData || {}).getData ? e.clipboardData.getData("text") : "";
      if(/[\n]/.test(t) || (!o.rx && t.includes(","))){
        e.preventDefault();
        add(t.split(o.rx ? /\n/ : /[\n,]/));
      }
    };
    const add = vals => {
      const cur = getPath(CFG, path) || [];
      vals.map(v => v.trim()).filter(Boolean).forEach(v => {
        if(!cur.includes(v)) cur.push(v);
      });
      setPath(CFG, path, cur);
      render();
      changed();
      box.querySelector("input").focus();
    };
    box.appendChild(inp);
    box.onclick = e => { if(e.target === box) inp.focus(); };
  };
  render();
}

function toggle(host, path, o={}){
  host.innerHTML = "";
  row(host, o.label || path, o.help, switchEl(getPath(CFG, path), on => { setPath(CFG, path, on); changed(); }));
}

// Number box; with slider: true also a slim slider (score weights: dragging updates the lab live).
function num(host, path, o={}){
  host.innerHTML = "";
  const cur = getPath(CFG, path);
  const n = el("input", "numbox");
  n.type = "number";
  n.step = o.step ?? 1;
  n.value = cur ?? "";
  const r = row(host, o.label || path, o.help, n);
  const set = x => {
    const f = parseFloat(x);
    if(isNaN(f)) return;
    setPath(CFG, path, Number.isInteger(f) ? f : Math.round(f * 100) / 100);
    changed();
  };
  let s = null;
  n.oninput = () => { if(s) s.value = n.value; set(n.value); };
  if(o.slider){
    s = el("input");
    s.type = "range";
    s.min = o.min ?? -50;
    s.max = o.max ?? 50;
    s.step = o.step ?? 1;
    s.value = cur ?? 0;
    s.oninput = () => { n.value = s.value; set(s.value); };
    r.querySelector(".set-ctl").prepend(s);
  }
}

function text(host, path, o={}){
  host.innerHTML = "";
  const i = el("input");
  i.value = getPath(CFG, path) ?? "";
  i.oninput = () => { setPath(CFG, path, i.value); changed(); };
  row(host, o.label || path, o.help, i);
}

function bindDeclared(root){
  root.querySelectorAll("[data-tags]").forEach(h => tagList(h, h.dataset.tags, {label: h.dataset.label, help: h.dataset.help, rx: !!h.dataset.rx}));
  root.querySelectorAll("[data-toggle]").forEach(h => toggle(h, h.dataset.toggle, {label: h.dataset.label, help: h.dataset.help}));
  root.querySelectorAll("[data-num]").forEach(h => num(h, h.dataset.num, {label: h.dataset.label, help: h.dataset.help, step: h.dataset.step}));
}

const NICE = {
  enabled: "Enabled", pages: "Page limit per search", size: "Results per page",
  include_remote_search: "Extra remote-work search", max_details_per_run: "Detail requests per run",
  fetch_details: "Fetch job descriptions", visa_only: "Visa sponsorship only", allowed_hosts: "Allowed hosts",
  location: "Location", delay: "Delay between requests (s)", categories: "Categories", tags: "Tags",
  min_interval_hours: "Rest period (hours)", companies_file: "Company list folder",
  min_score: "Minimum score", max_items: "Max jobs per digest", write_file: "Write digest file",
  telegram: "Send to Telegram", email: "Send by email", max_per_run: "Max jobs pushed per run",
  auto_run_hours: "Auto-run every (hours, 0 = off)", rescore_on_save: "Rescore jobs on save",
  keywords: "Search keywords"
};
function generic(host, base, skip=[]){
  host.innerHTML = "";
  const obj = getPath(CFG, base) || {};
  Object.keys(obj).filter(k => !skip.includes(k)).forEach(k => {
    const p = base + "." + k, v = obj[k], h = el("div", "field");
    host.appendChild(h);
    const label = NICE[k] || k;
    if(typeof v === "boolean") toggle(h, p, {label});
    else if(typeof v === "number") num(h, p, {label, step: v % 1 ? 0.1 : 1});
    else if(Array.isArray(v)) tagList(h, p, {label});
    else text(h, p, {label});
  });
}

// API key box: value goes to PENDING_ENV and is saved by the save bar. Empty = keep the current value.
function keyField(host, k){
  const h = el("div", "field");
  host.appendChild(h);
  const set = !!(META.env || {})[k];
  const i = el("input");
  i.type = /PASS|TOKEN|KEY/.test(k) ? "password" : "text";
  i.dataset.k = k;
  i.autocomplete = "off";
  i.placeholder = set ? "•••••••• saved · leave blank to keep" : "Enter value…";
  i.value = PENDING_ENV[k] || "";
  i.oninput = () => {
    const v = i.value.trim();
    if(v) PENDING_ENV[k] = v; else delete PENDING_ENV[k];
    changed();
  };
  const r = row(h, k, null, i);
  r.querySelector(".set-label").appendChild(el("span", "chip " + (set ? "good" : ""), set ? "Set" : "Not set"));
}
// On/off setting whose API keys are shown below it only while it is on.
function keyGroup(host, path, label, keys){
  const h = el("div", "field");
  host.appendChild(h);
  const box = el("div", "key-group");
  const show = on => { box.style.display = on ? "" : "none"; };
  row(h, label, null, switchEl(getPath(CFG, path), on => { setPath(CFG, path, on); show(on); changed(); }));
  keys.forEach(k => keyField(box, k));
  h.appendChild(box);  // inside the row's container, so the divider comes after the keys
  show(!!getPath(CFG, path));
}

const SRC = {  // name, one-line note, .env keys it needs
  bundesagentur: ["Bundesagentur", "Federal Employment Agency job board. No API key needed."],
  arbeitnow: ["Arbeitnow", "German tech job board with many English listings."],
  adzuna: ["Adzuna", "Job search aggregator.", ["ADZUNA_APP_ID", "ADZUNA_APP_KEY"]],
  jooble: ["Jooble", "Job search aggregator.", ["JOOBLE_API_KEY"]],
  linkedin: ["LinkedIn", "Public job search (no login)."],
  stepstone: ["StepStone", "stepstone.de search results."],
  xing: ["XING", "xing.com job search."],
  remotive: ["Remotive", "Remote jobs open to Germany / EU."],
  jobicy: ["Jobicy", "Remote jobs open to Germany."],
  himalayas: ["Himalayas", "Remote software jobs worldwide."],
  englishjobs: ["EnglishJobs.de", "English-language jobs in Germany."],
  ats_greenhouse: ["Greenhouse", "Company feed: career boards of the Greenhouse companies under Companies."],
  ats_lever: ["Lever", "Company feed: career boards of the Lever companies under Companies."],
  ats_ashby: ["Ashby", "Company feed: career boards of the Ashby companies under Companies."],
  ats_personio: ["Personio", "Company feed: career boards of the Personio companies under Companies."],
  ats_smartrecruiters: ["SmartRecruiters", "Company feed: career boards of the SmartRecruiters companies under Companies."],
  ats_recruitee: ["Recruitee", "Company feed: career boards of the Recruitee companies under Companies."],
  ats_workable: ["Workable", "Company feed: career boards of the Workable companies under Companies."],
  ats_breezy: ["Breezy", "Company feed: career boards of the Breezy companies under Companies."]
};

// Display name of a source key ("adzuna", "ats_greenhouse"), of the platform stored on company-feed jobs
// ("greenhouse"), or of a company-feed job source ("greenhouse:acme" -> "Greenhouse · acme").
function sourceLabel(key){
  const [platform, company] = String(key || "").split(":");
  const entry = SRC[platform] || SRC["ats_" + platform];
  const name = entry ? entry[0] : platform;
  return company ? `${name} · ${company}` : name;
}
// One line per source: status dot, name, note, key status, on/off switch; click to open its settings and keys.
function sourceRow(s){
  const [name, note, keys] = SRC[s] || [s, ""];
  const r = el("div", "src-row");
  r.dataset.src = s;
  const head = el("div", "src-head");
  const dot = el("span", "src-dot" + (getPath(CFG, `sources.${s}.enabled`) ? " on" : ""));
  const txt = el("div", "src-name");
  txt.appendChild(el("b", "", name));
  txt.appendChild(el("span", "src-note", note));
  head.append(dot, txt);
  if(keys){
    const ok = keys.every(k => (META.env || {})[k]);
    head.appendChild(el("span", "chip " + (ok ? "good" : "bad"), ok ? "Keys set" : "Keys missing"));
  }
  head.appendChild(switchEl(getPath(CFG, `sources.${s}.enabled`), on => {
    setPath(CFG, `sources.${s}.enabled`, on);
    dot.classList.toggle("on", on);
    changed();
  }, "Fetch from this source"));
  const chev = el("button", "chev", "▸");
  chev.title = "Settings";
  head.appendChild(chev);
  const body = el("div", "src-body");
  generic(body, "sources." + s, ["enabled"]);
  (keys || []).forEach(k => keyField(body, k));
  if(s.startsWith("ats_")){  // company feeds: one per platform (ats_greenhouse ...)
    const a = el("button", "btn sm ghost", "Edit company list");
    a.onclick = () => switchSettingsTab("companies");
    body.appendChild(a);
  }
  chev.onclick = () => r.classList.toggle("open");
  txt.onclick = () => r.classList.toggle("open");
  r.append(head, body);
  return r;
}

/* ================================================================ BUILD SETTINGS */
const WEIGHTS = [
  ["title_match", "Title matches a search keyword", 0, 60],
  ["skill_each", "Each matched skill", 0, 15],
  ["skill_cap", "Skill points cap", 0, 50],
  ["english_ok", "English OK", 0, 40],
  ["german_required", "German required", -80, 0],
  ["german_likely", "German likely required", -60, 0],
  ["german_unknown", "Language unclear", -40, 10],
  ["remote", "Remote", 0, 30],
  ["hybrid", "Hybrid", 0, 30],
  ["seniority_mid", "Mid-level (or not stated)", 0, 60],
  ["seniority_senior", "Senior", 0, 60],
  ["seniority_junior", "Junior", 0, 60],
  ["seniority_very_senior", "Lead and above (lead, principal, staff, head, director, VP)", 0, 60],
  ["student", "Student / intern", -80, 0],
  ["fresh_7d", "Posted in the last 7 days", 0, 20],
  ["negative_keyword", "Penalty word in title or company", -60, 0]
];

function buildSettings(){
  // Roles
  const R = $("roles");
  R.innerHTML = "";
  const roles = CFG.roles = CFG.roles || {active: []};
  roles.active = roles.active || [];
  Object.keys(roles).filter(k => k !== "active").forEach(k => {
    const box = el("div", "card");
    box.style.background = "var(--surface-subtle)";
    box.style.marginBottom = "10px";
    
    const head = el("div", "row between");
    head.style.display = "flex";
    head.style.justifyContent = "space-between";
    head.style.alignItems = "center";
    
    const l = el("div", "sw-line");
    l.appendChild(switchEl(roles.active.includes(k), on => {
      roles.active = on ? [...new Set([...roles.active, k])] : roles.active.filter(x => x !== k);
      changed();
    }, "Search with this group"));
    l.appendChild(el("b", "", k.toUpperCase()));
    head.appendChild(l);
    
    const del = el("button", "btn sm ghost danger", "Delete group");
    del.onclick = () => {
      if(!confirm(`Delete keyword group "${k}"?`)) return;
      delete roles[k];
      roles.active = roles.active.filter(x => x !== k);
      buildSettings();
      changed();
    };
    head.appendChild(del);
    box.appendChild(head);
    
    const f = el("div", "field");
    f.style.marginTop = "8px";
    box.appendChild(f);
    tagList(f, "roles." + k, {});
    R.appendChild(box);
  });

  // Weights
  const W = $("weights");
  W.innerHTML = "";
  CFG.scoring = CFG.scoring || {};
  WEIGHTS.forEach(([k, l, mn, mx]) => {
    if(CFG.scoring[k] === undefined) CFG.scoring[k] = 0;
    const h = el("div", "field");
    W.appendChild(h);
    num(h, "scoring." + k, {label: l, min: mn, max: mx, slider: true});
  });

  CFG.language = CFG.language || {};
  ["ratio", "min_words"].forEach(k => {
    if(CFG.language[k] === undefined) CFG.language[k] = k === "ratio" ? 1.5 : 4;
  });
  ["extra_ok_patterns", "extra_required_patterns", "extra_likely_patterns"].forEach(k => {
    if(!Array.isArray(CFG.language[k])) CFG.language[k] = [];
  });
  if(CFG.language.german_text_means_likely === undefined) CFG.language.german_text_means_likely = true;
  bindDeclared(document);

  // Sources: one row each
  const SC = $("srccards");
  SC.innerHTML = "";
  Object.keys(CFG.sources || {}).forEach(s => SC.appendChild(sourceRow(s)));

  // Alerts & automation
  const DG = $("digestcfg");
  generic(DG, "digest", ["telegram", "email"]);
  keyGroup(DG, "digest.telegram", NICE.telegram, ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]);
  keyGroup(DG, "digest.email", NICE.email, ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASS", "EMAIL_TO"]);
  generic($("notioncfg"), "notion");
  ["NOTION_TOKEN", "NOTION_DATABASE_ID"].forEach(k => keyField($("notioncfg"), k));
  CFG.dashboard = CFG.dashboard || {auto_run_hours: 0, rescore_on_save: true};
  generic($("dashcfg"), "dashboard");
  $("nextrun").textContent = META.next_auto_run ? "Next auto-run: " + fmtTime(META.next_auto_run * 1000) : "Auto-run is off";

  // Run sources
  const RS = $("run-sources");
  const prev = store.get("runsrc", null);
  RS.innerHTML = "";
  META.sources.filter(s => !!((CFG.sources || {})[s] || {}).enabled).forEach(s => {
    const en = !!((CFG.sources || {})[s] || {}).enabled;
    const l = el("label", "chk" + (en ? "" : " off"));
    const c = el("input");
    c.type = "checkbox";
    c.value = s;
    c.checked = prev ? prev.includes(s) : en;
    c.onchange = () => store.set("runsrc", [...RS.querySelectorAll("input:checked")].map(x => x.value));
    l.appendChild(c);
    l.appendChild(el("span", "", sourceLabel(s)));
    RS.appendChild(l);
  });

  // Source filter
  const fs = $("f-source");
  const cur = fs.value;
  fs.innerHTML = '<option value="any">All sources</option>';
  META.sources.filter(s => !!((CFG.sources || {})[s] || {}).enabled).forEach(s => {
    const o = el("option", "", sourceLabel(s));
    o.value = s;
    fs.appendChild(o);
  });
  fs.value = cur || "any";
  // run options for outputs that are switched off would do nothing: show them only when on
  $("o-digest-row").style.display = (CFG.digest || {}).enabled === false ? "none" : "";
  $("o-notion-row").style.display = (CFG.notion || {}).enabled ? "" : "none";
  (META.warnings || []).forEach(w => toast(w, true));
}

$("addrole").onclick = () => {
  const n = $("newrole").value.trim().toLowerCase().replace(/[^a-z0-9_]+/g, "_");
  if(!n || n === "active" || CFG.roles[n]) return toast("Enter a new, unique group name", true);
  CFG.roles[n] = [];
  CFG.roles.active.push(n);
  $("newrole").value = "";
  buildSettings();
  changed();
};

/* ================================================================ JOBS LOGIC */
const STABS = [...Object.entries(LABELS.status), ["all", "All"]];
const FDEF = {
  q: "", english: "any", remote: "any", seniority: "any",
  source: "any", min_score: 0, days: "0", last_run: false, multi_source: false,
  visa: false, notes: false, closed: false, sort: "newest", skills: []
};

let F = Object.assign({}, FDEF, store.get("filters", {})),
    jobStatus = store.get("jobStatus", "new"),
    offset = 0, shown = [], selected = new Set(), openCards = new Set(), topSkills = [];

const FIDS = ["q", "source", "min_score", "days", "last_run", "multi_source", "visa", "notes", "closed", "sort"];
const CHOICES = {
  remote: [["any", "Any"], ["remote_hybrid", "Remote or hybrid"], ["remote", "Remote"], ["hybrid", "Hybrid"], ["onsite", "On-site"]],
  seniority: [["any", "Any"], ["unspecified", "Mid-level"], ["senior", "Senior"], ["junior", "Junior"],
    ["very_senior", "Lead and above"], ["student", "Student / intern"]]
};
let skillsAll = false;  // "+N more" pressed

// Filters that differ from the defaults (sort is an order, not a filter; all skills count as one).
function activeFilterCount(){
  return Object.keys(FDEF).filter(k => k !== "sort" && k !== "skills" && String(F[k]) !== String(FDEF[k])).length
    + ((F.skills || []).length ? 1 : 0);
}
function updateFilterBadge(){
  const n = activeFilterCount(), b = $("filter-badge"), r = $("f-reset");
  b.textContent = n;
  b.style.display = n ? "" : "none";
  r.textContent = `Reset (${n})`;
  r.style.display = n ? "" : "none";
}

// Single-choice chip row (workplace, seniority) bound to F[key].
function chipGroup(hostId, key, options){
  const h = $(hostId);
  h.innerHTML = "";
  options.forEach(([v, label]) => {
    const c = el("button", "chip" + (F[key] === v ? " primary" : ""), label);
    c.dataset.v = v;
    c.onclick = () => { F[key] = v; chipGroup(hostId, key, options); fchange(); };
    h.appendChild(c);
  });
}

function filtersToUI(){
  FIDS.forEach(k => {
    const e = $("f-" + k);
    if(e.type === "checkbox") e.checked = !!F[k];
    else e.value = F[k];
  });
  $("f-min-v").textContent = F.min_score;
  chipGroup("f-remote", "remote", CHOICES.remote);
  chipGroup("f-seniority", "seniority", CHOICES.seniority);
  updateLangQuickBar();
  renderSkillFilter();
  updateFilterBadge();
}

function updateLangQuickBar(){
  document.querySelectorAll("#lang-quick-bar .yt-chip").forEach(b => {
    b.classList.toggle("active", b.dataset.lang === F.english);
  });
}

// Quick language switcher buttons
document.querySelectorAll("#lang-quick-bar .yt-chip").forEach(btn => {
  btn.onclick = () => {
    F.english = btn.dataset.lang;
    updateLangQuickBar();
    fchange();
  };
});

function renderSkillFilter(){
  const h = $("f-skills");
  h.innerHTML = "";
  const all = [...new Set([...(F.skills || []), ...topSkills])].slice(0, 18);
  if(!all.length){
    h.appendChild(el("span", "card-desc", "No skills found yet"));
    return;
  }
  const list = skillsAll ? all : all.slice(0, 10);
  list.forEach(s => {
    const on = F.skills.includes(s);
    const c = el("button", "chip" + (on ? " primary" : ""), s);
    c.style.cursor = "pointer";
    c.onclick = () => {
      F.skills = on ? F.skills.filter(x => x !== s) : [...F.skills, s];
      renderSkillFilter();
      fchange();
    };
    h.appendChild(c);
  });
  if(all.length > 10){
    const m = el("button", "chip more", skillsAll ? "Show less" : `+${all.length - 10} more`);
    m.onclick = () => { skillsAll = !skillsAll; renderSkillFilter(); };
    h.appendChild(m);
  }
}

function params(extra){
  return new URLSearchParams(Object.assign({
    status: jobStatus, q: F.q, english: F.english,
    remote: F.remote, seniority: F.seniority, source: F.source, min_score: F.min_score,
    days: F.days, last_run: F.last_run ? "1" : "0", multi_source: F.multi_source ? "1" : "0",
    visa: F.visa ? "1" : "0", notes: F.notes ? "1" : "0",
    closed: F.closed ? "1" : "0", sort: F.sort, skills: F.skills.join(",")
  }, extra || {}));
}

function fchange(){
  store.set("filters", F);
  updateFilterBadge();
  clearTimeout(fchange.t);
  fchange.t = setTimeout(() => loadJobs(true), 200);
}

FIDS.forEach(k => {
  const e = $("f-" + k);
  e.addEventListener(e.type === "checkbox" || e.tagName === "SELECT" ? "change" : "input", () => {
    F[k] = e.type === "checkbox" ? e.checked : e.value;
    if(k === "min_score") $("f-min-v").textContent = e.value;
    if(k === "english") updateLangQuickBar();
    fchange();
  });
});

$("f-reset").onclick = () => {
  F = Object.assign({}, FDEF, {skills: [], sort: F.sort});
  filtersToUI();
  fchange();
};
$("f-export").onclick = e => {
  e.preventDefault();
  location.href = "/api/export.csv?" + params();
};

async function loadJobs(reset){
  if(reset){
    offset = 0;
    shown = [];
    selected.clear();
  }
  try {
    const d = await api("/api/jobs?" + params({limit: 60, offset}));
    renderTabs(d.counts);
    shown = reset ? d.jobs : shown.concat(d.jobs);
    offset = shown.length;
    $("jcount").textContent = `${d.total} job${d.total === 1 ? "" : "s"}` + (shown.length < d.total ? ` · showing ${shown.length}` : "");
    $("more").style.display = shown.length < d.total ? "inline-block" : "none";
    renderJobs();
  } catch(e){
    toast("Could not load jobs: " + e.message, true);
  }
}
$("more").onclick = () => loadJobs(false);

let relevanceReviewRows = [];
let relevanceReviewOffset = 0;
let relevanceReviewTotal = 0;
let relevanceReviewQuery = "";
let relevanceReviewTimer = null;

async function loadRelevanceReview(reset){
  if(reset){
    relevanceReviewRows = [];
    relevanceReviewOffset = 0;
  }
  try {
    const d = await api("/api/filter-rejected?" + new URLSearchParams({
      offset: relevanceReviewOffset,
      q: relevanceReviewQuery
    }));
    relevanceReviewRows = reset ? d.jobs : relevanceReviewRows.concat(d.jobs);
    relevanceReviewTotal = d.total;
    relevanceReviewOffset = relevanceReviewRows.length;
    $("review-count").textContent = `${d.total} job${d.total === 1 ? "" : "s"}`;
    const list = $("review-list");
    list.innerHTML = "";
    if(!relevanceReviewRows.length){
      list.appendChild(el("div", "empty-state",
        relevanceReviewQuery ? "No filtered jobs match your search." : "No jobs were filtered out in the last 30 days."));
    }
    relevanceReviewRows.forEach(j => {
      const card = el("article", "job-card");
      const head = el("div", "job-card-header");
      const title = el("a", "review-title", j.title || "Untitled job");
      title.href = safeUrl(j.apply_url || j.url);
      title.target = "_blank";
      title.rel = "noopener noreferrer";
      head.appendChild(title);
      if(j.score != null) head.appendChild(el("span", "score-badge", `Score ${Number(j.score).toFixed(0)}`));
      card.appendChild(head);
      const meta = [j.company, j.location, sourceLabel(j.source), j.posted ? `Posted ${j.posted}` : "", `Filtered ${fmtTime(j.rejected_at)}`]
        .filter(Boolean).join(" · ");
      card.appendChild(el("div", "job-meta-text", meta));
      card.appendChild(el("p", "review-reason", j.reason));
      if(j.description){
        const details = el("details", "review-description");
        details.appendChild(el("summary", "", "Description"));
        details.appendChild(el("p", "", j.description));
        card.appendChild(details);
      } else {
        card.appendChild(el("p", "job-meta-text", "No description available."));
      }
      list.appendChild(card);
    });
    $("review-more").style.display = relevanceReviewRows.length < relevanceReviewTotal ? "inline-block" : "none";
  } catch(e){
    toast("Could not load filter review: " + e.message, true);
  }
}
$("review-more").onclick = () => loadRelevanceReview(false);
$("review-q").oninput = (e) => {
  clearTimeout(relevanceReviewTimer);
  relevanceReviewTimer = setTimeout(() => {
    relevanceReviewQuery = e.target.value.trim();
    $("review-clear").disabled = !relevanceReviewQuery;
    loadRelevanceReview(true);
  }, 250);
};
$("review-clear").onclick = () => {
  $("review-q").value = "";
  relevanceReviewQuery = "";
  $("review-clear").disabled = true;
  loadRelevanceReview(true);
};
$("review-export").onclick = () => {
  const params = new URLSearchParams({q: relevanceReviewQuery});
  location.href = "/api/filter-rejected.csv?" + params;
};

function renderTabs(c){
  const t = $("stabs");
  t.innerHTML = "";
  STABS.forEach(([k, l]) => {
    const b = el("button", "status-tab" + (k === jobStatus ? " active" : ""));
    b.appendChild(el("span", "", l));
    b.appendChild(el("span", "cnt", String(c[k] ?? 0)));
    b.onclick = () => {
      jobStatus = k;
      store.set("jobStatus", k);
      loadJobs(true);
    };
    t.appendChild(b);
  });
}

function localYMD(d){
  const pad = n => String(n).padStart(2, "0");
  return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
}

function timeTag(j){
  const p = j.posted;
  if(!p) return "";
  try {
    const isDateTime = p.includes("T") || p.includes(" ");
    const now = new Date();
    const todayStr = localYMD(now);
    const yesterdayStr = localYMD(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1));

    if(isDateTime){
      const iso = p.endsWith("Z") || p.includes("+") ? p : p.replace(" ", "T") + "Z";
      const d = new Date(iso);
      if(!isNaN(d.getTime())){
        const diffMin = Math.max(0, Math.round((Date.now() - d.getTime())/60000));
        const hm = d.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
        const postYMD = localYMD(d);

        if(diffMin < 60) return "Posted " + diffMin + " min ago (" + hm + ")";
        if(postYMD === todayStr) {
          const hours = Math.max(1, Math.round(diffMin/60));
          return "Posted " + hours + " h ago (" + hm + ")";
        }
        if(postYMD === yesterdayStr) {
          return "Posted yesterday (" + hm + ")";
        }
        const [ty, tm, td] = postYMD.split("-").map(Number);
        const targetD = new Date(ty, tm - 1, td);
        const todayD = new Date(now.getFullYear(), now.getMonth(), now.getDate());
        const diffDays = Math.max(2, Math.round((todayD - targetD) / 86400000));
        return "Posted " + diffDays + " days ago (" + postYMD + ")";
      }
    } else {
      const dateStr = p.slice(0, 10);
      if(dateStr === todayStr) return "Posted today";
      if(dateStr === yesterdayStr) return "Posted yesterday";
      const [ty, tm, td] = dateStr.split("-").map(Number);
      const targetD = new Date(ty, tm - 1, td);
      const todayD = new Date(now.getFullYear(), now.getMonth(), now.getDate());
      const diffDays = Math.max(2, Math.round((todayD - targetD) / 86400000));
      return "Posted " + diffDays + " days ago (" + dateStr + ")";
    }
  } catch(e){}
  return "Posted " + p;
}



const RESET = ["new", "Reset status"];
const NEXT_STATUS = {  // status -> [status, button label] shown on the job card
  new: [["interested", "Shortlist"], ["applied", "Mark applied"], ["rejected", "Not a fit"]],
  interested: [["applied", "Mark applied"], ["rejected", "Not a fit"], RESET],
  applied: [["interview", "Interviewing"], ["rejected", "Rejected"], RESET],
  interview: [["offer", "Offer received"], ["rejected", "Rejected"], RESET],
  offer: [RESET],
  rejected: [RESET],
};

const LANG = j => j.english_ok === 1 ? ["English OK", "good"] : j.english_ok === 0 ? ["German required", "bad"] : ["Language unclear", "warn"];

function renderJobs(){
  const L = $("jlist");
  L.innerHTML = "";
  bulkbar();
  if(!shown.length){
    const e = el("div", "empty-state");
    e.appendChild(el("div", "", "No jobs match these filters."));
    const b = el("button", "btn primary", "Reset filters");
    b.style.marginTop = "14px";
    b.onclick = () => $("f-reset").click();
    e.appendChild(b);
    L.appendChild(e);
    return;
  }
  shown.forEach(j => L.appendChild(createJobCard(j)));
}

const aiAppStates = new Map();

function formatAiElapsed(ms){
  const totalSec = Math.max(0, Math.floor((ms || 0) / 1000));
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return mins > 0 ? `${mins}m ${String(secs).padStart(2, "0")}s` : `${secs}s`;
}

function clearAiAppTimers(st){
  if(!st) return;
  if(st.pollTimer){ clearInterval(st.pollTimer); st.pollTimer = null; }
  if(st.tickTimer){ clearInterval(st.tickTimer); st.tickTimer = null; }
}

// Label + enabled state of a card's AI button for its application state (none / finished = ready to start).
function applyAiButtonState(btn, st){
  const [text, disabled] =
    st && st.agentError ? [st.agentError, true] :
    st && st.phase === "preparing" ? ["Preparing…", true] :
    st && st.phase === "running" ? ["Stop generating", false] :
    st && st.phase === "stopping" ? ["Stopping…", true] :
    ["Generate application", false];
  btn.textContent = text;
  btn.disabled = disabled;
}

function syncAiAppCardUI(jobId){
  const card = document.querySelector(`.job-card[data-job-card-id="${jobId}"]`);
  if(!card) return;
  const st = aiAppStates.get(jobId);
  const btn = card.querySelector(".ai-app-btn");
  if(btn) applyAiButtonState(btn, st);
  const slot = card.querySelector(".ai-app-progress-slot");
  if(slot){
    slot.innerHTML = "";
    const bar = buildAiAppProgressEl(jobId, st);
    if(bar) slot.appendChild(bar);
  }
}

function buildAiAppProgressEl(jobId, st){
  if(!st) return null;
  const phaseClass = {
    preparing: "is-working",
    running: "is-working",
    stopping: "is-stopping",
    finished: "is-finished",
    stopped: "is-stopped",
    failed: "is-failed",
  }[st.phase] || "";
  const wrap = el("div", `ai-app-progress ${phaseClass}`.trim());
  const head = el("div", "ai-app-progress-head");
  const label = el("span", "", st.message || "Application");
  const meta = el("span", "ai-app-progress-meta");
  if(st.startedAt){
    const end = st.finishedAt || Date.now();
    meta.appendChild(el("span", "", formatAiElapsed(end - st.startedAt)));
  }
  if(["finished", "stopped", "failed"].includes(st.phase)){
    const dismiss = el("button", "ai-app-progress-dismiss", "×");
    dismiss.type = "button";
    dismiss.title = "Dismiss";
    dismiss.onclick = () => {
      clearAiAppTimers(aiAppStates.get(jobId));
      aiAppStates.delete(jobId);
      syncAiAppCardUI(jobId);
    };
    meta.appendChild(dismiss);
  }
  head.appendChild(label);
  head.appendChild(meta);
  wrap.appendChild(head);

  const track = el("div", "ai-app-progress-track");
  track.appendChild(el("div", "ai-app-progress-bar"));
  wrap.appendChild(track);
  return wrap;
}

function startAiAppPolling(j){
  const st = aiAppStates.get(j.id);
  if(!st) return;
  clearAiAppTimers(st);
  st.tickTimer = setInterval(() => {
    const cur = aiAppStates.get(j.id);
    if(!cur || cur.phase !== "running") return;
    syncAiAppCardUI(j.id);
  }, 1000);
  st.pollTimer = setInterval(async () => {
    const cur = aiAppStates.get(j.id);
    if(!cur || cur.phase !== "running") return;
    try {
      const status = await api("/api/job/generate/status?id=" + j.id);
      const latest = aiAppStates.get(j.id);
      if(!latest || latest.phase !== "running") return;
      if(!status.running){
        clearAiAppTimers(latest);
        latest.finishedAt = Date.now();
        if(!status.found){
          latest.phase = "failed";
          latest.message = "Stopped: status unavailable";
          toast("Application generation stopped unexpectedly", true);
        } else if(status.exit_code === 0){
          latest.phase = "finished";
          latest.message = "Résumé and cover letter ready";
          toast("Application ready: résumé and cover letter saved");
          // show the review (Claude applier) in the opened card
          openCards.add(j.id);
          const shown = document.querySelector(`.job-card[data-job-card-id="${j.id}"]`);
          if(shown) shown.replaceWith(createJobCard(j));
        } else {
          // the last line the script printed usually says why (agent not reachable, API error ...)
          const lines = String(status.output || "").split("\n").filter(Boolean);
          latest.phase = "failed";
          latest.message = `Failed (exit code ${status.exit_code})` +
            (lines.length ? ": " + lines[lines.length - 1] : "");
          toast(lines.length ? "Application generation failed:\n" + lines.join("\n") : latest.message, true);
        }
        syncAiAppCardUI(j.id);
      }
    } catch(e){
      const latest = aiAppStates.get(j.id);
      if(!latest) return;
      clearAiAppTimers(latest);
      latest.finishedAt = Date.now();
      latest.phase = "failed";
      latest.message = "Failed: " + e.message;
      syncAiAppCardUI(j.id);
    }
  }, 2000);
}

function createJobCard(j){
  const card = el("div", "job-card" + (selected.has(j.id) ? " selected" : ""));
  card.dataset.jobCardId = j.id;
  const scoreVal = Math.round(j.score);
  const scoreClass = scoreVal >= 60 ? "score-hi" : scoreVal >= 40 ? "score-mid" : "score-low";
  const [lt, lc] = LANG(j);
  const srcList = (j.sources || "").split(",").map(s => s.trim()).filter(Boolean).map(sourceLabel);
  const isMulti = srcList.length > 1;
  const srcDisplay = isMulti ? srcList.slice(0, -1).join(", ") + " & " + srcList[srcList.length - 1] : (srcList[0] || "");
  const isOpen = openCards.has(j.id);
  const tt = timeTag(j);

  // 1. Header Row
  const header = el("div", "job-card-header");
  const hLeft = el("div", "job-card-header-left");

  // Selection Checkbox
  const cb = el("input", "job-cb");
  cb.type = "checkbox";
  cb.checked = selected.has(j.id);
  cb.onchange = () => {
    cb.checked ? selected.add(j.id) : selected.delete(j.id);
    card.classList.toggle("selected", cb.checked);
    bulkbar();
  };
  hLeft.appendChild(cb);

  // Company Name
  hLeft.appendChild(el("span", "job-company", j.company || "Unknown company"));

  // Location
  if(j.location){
    hLeft.appendChild(el("span", "job-dot", "•"));
    hLeft.appendChild(el("span", "job-meta-text", j.location));
  }

  // Publication Recency
  if(tt){
    hLeft.appendChild(el("span", "job-dot", "•"));
    hLeft.appendChild(el("span", "job-meta-text", tt));
  }

  // Source / Cross-post
  hLeft.appendChild(el("span", "job-dot", "•"));
  hLeft.appendChild(el("span", "chip" + (isMulti ? " primary" : ""), srcDisplay));

  header.appendChild(hLeft);

  // Match Score Pill
  const sc = el("div", "score-badge " + scoreClass);
  sc.appendChild(el("span", "", String(scoreVal)));
  sc.appendChild(el("span", "", "Score"));
  header.appendChild(sc);

  card.appendChild(header);

  // 2. Title Row
  const titleRow = el("div", "job-title-row");
  const a = el("a", "job-title", j.title || "(Untitled Posting)");
  a.href = safeUrl(j.link);
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  titleRow.appendChild(a);
  card.appendChild(titleRow);

  // 3. Chips Row
  const chips = el("div", "job-chips");

  // Language Requirement
  chips.appendChild(el("span", "chip " + lc, lt));

  // Remote / Hybrid
  if(j.remote && j.remote !== "unknown"){
    const rc = j.remote === "remote" ? "good" : j.remote === "hybrid" ? "primary" : "";
    chips.appendChild(el("span", "chip " + rc, labelOf("remote", j.remote)));
  }

  // Seniority
  if(j.seniority){
    const level = labelOf("seniority", j.seniority);
    chips.appendChild(el("span", "chip " + (["senior", "very_senior"].includes(j.seniority) ? "warn" : ""), level));
  }

  // Visa
  if(j.visa) chips.appendChild(el("span", "chip good", "Visa / relocation"));

  // Status (if not new)
  if(j.status && j.status !== "new"){
    chips.appendChild(el("span", "chip primary", labelOf("status", j.status)));
  }

  // Personal Notes Indicator
  if(j.has_notes) chips.appendChild(el("span", "chip primary", "Notes"));

  // Closed
  if(j.closed) chips.appendChild(el("span", "chip bad", "Listing closed"));

  // Skills Tags (up to 8)
  (j.skills || []).slice(0, 8).forEach(s => chips.appendChild(el("span", "chip", s)));

  card.appendChild(chips);

  // 4. Actions Toolbar (ALWAYS VISIBLE - NO HOVER!)
  const actBar = el("div", "job-actions-bar");
  const actLeft = el("div", "job-actions-left");

  // Primary Apply Button
  const applyBtn = el("a", "btn sm primary", "Open posting ↗");
  applyBtn.href = safeUrl(j.link);
  applyBtn.target = "_blank";
  applyBtn.rel = "noopener noreferrer";
  actLeft.appendChild(applyBtn);

  const generateBtn = el("button", "btn sm ai-app-btn", "Generate application");
  generateBtn.onclick = async () => {
    const cur = aiAppStates.get(j.id);
    if(cur && cur.phase === "running"){
      clearAiAppTimers(cur);
      cur.phase = "stopping";
      cur.message = "Stopping…";
      syncAiAppCardUI(j.id);
      try {
        const result = await api("/api/job/generate/cancel", {id: j.id});
        cur.finishedAt = Date.now();
        cur.phase = "stopped";
        if(result.engine === "claude"){
          cur.message = result.cancelled ? "Stopped" : "Nothing was running";
          toast(result.cancelled ? "Generation stopped" : "Nothing was running");
        } else if(result.agent_ready){
          cur.message = result.cancelled ? "Stopped · agent ready" : "Nothing was running · agent ready";
          toast(result.cancelled ? "Generation stopped; agent ready" : "Nothing was running; agent ready");
        } else {
          cur.agentError = "Agent not ready";
          cur.message = result.cancelled ? "Stopped, but the agent is not ready" : "Stopped; agent status unknown";
          toast(result.cancelled ? "Stopped, but the agent is not ready" : "Nothing was running; agent status unknown", true);
        }
      } catch(e){
        cur.finishedAt = Date.now();
        cur.phase = "failed";
        cur.agentError = "Agent restart failed";
        cur.message = "Could not stop cleanly: " + e.message;
        toast(e.message, true);
      }
      syncAiAppCardUI(j.id);
      return;
    }

    const st = {
      phase: "preparing",
      startedAt: Date.now(),
      finishedAt: null,
      message: "Preparing…",
      pollTimer: null,
      tickTimer: null,
      agentError: "",
    };
    aiAppStates.set(j.id, st);
    syncAiAppCardUI(j.id);

    try {
      const detail = await api("/api/job?id=" + j.id);
      let description = String(detail.description || "").trim();
      if(!description){
        description = window.prompt("This job has no description. Paste the job description to generate the application:");
        description = description ? description.trim() : "";
        if(!description){
          aiAppStates.delete(j.id);
          syncAiAppCardUI(j.id);
          toast("A job description is required.", true);
          return;
        }
        await api("/api/job/description", {id: j.id, description});
      }
      await api("/api/job/generate", {id: j.id, description, model: modelSel.value, lang: langSel.value});
      st.phase = "running";
      st.startedAt = Date.now();
      st.message = "Generating tailored résumé and cover letter…";
      syncAiAppCardUI(j.id);
      toast("Generating application…");
      startAiAppPolling(j);
    } catch(e){
      clearAiAppTimers(st);
      st.phase = "failed";
      st.finishedAt = Date.now();
      st.message = "Failed: " + e.message;
      syncAiAppCardUI(j.id);
      toast(e.message, true);
    }
  };
  // Claude applier choices (the WorkyAI engine ignores them)
  const modelSel = el("select", "ai-app-model");
  modelSel.title = "Claude model: Sonnet uses less of your plan's limit, Opus writes best";
  for(const [v, t] of [["sonnet", "Sonnet"], ["opus", "Opus"]]){
    const o = el("option", "", t); o.value = v; modelSel.appendChild(o);
  }
  const langSel = el("select", "ai-app-lang");
  langSel.title = "Language of the CV and cover letter (Auto = the job ad's language)";
  for(const [v, t] of [["", "Auto language"], ["en", "English"], ["de", "German"]]){
    const o = el("option", "", t); o.value = v; langSel.appendChild(o);
  }
  actLeft.appendChild(modelSel);
  actLeft.appendChild(langSel);
  actLeft.appendChild(generateBtn);

  // Status buttons: only the next steps from the current status (bulk bar and Reset cover the rest)
  (NEXT_STATUS[j.status] || NEXT_STATUS.new).forEach(([s, label]) => {
    const b = el("button", "btn sm ghost", label);
    b.onclick = async () => { await setStatus([j.id], s); };
    actLeft.appendChild(b);
  });

  actBar.appendChild(actLeft);

  // Right: Details Toggle Button
  const actRight = el("div", "job-actions-right");
  const detailsBtn = el("button", "btn sm ghost", isOpen ? "Hide details" : "Details");
  detailsBtn.onclick = () => {
    if(openCards.has(j.id)) openCards.delete(j.id);
    else openCards.add(j.id);
    card.replaceWith(createJobCard(j));
  };
  actRight.appendChild(detailsBtn);
  actBar.appendChild(actRight);

  card.appendChild(actBar);

  // Claude applier part 2: the HIRETRON browser (you browse, HIRETRON reads the page and fills the form)
  const applyRow = el("div", "apply-row");
  const fillSlot = el("div", "fill-report-slot");
  const rowBtn = (label, title, fn) => {
    const b = el("button", "btn sm ghost", label);
    b.title = title;
    b.onclick = () => fn(b);
    applyRow.appendChild(b);
    return b;
  };
  rowBtn("Open in HIRETRON browser", "Opens the job link in HIRETRON's own Edge window; click through to the full ad or the application form there",
    () => browserOpen(j));
  rowBtn("Use this page for CV", "Reads the full job ad from the page open in the HIRETRON browser, then generates the CV and cover letter",
    () => usePageForCv(j, modelSel, langSel));
  rowBtn("Fill form", "Fills the application form open in the HIRETRON browser. Never submits: you check and submit",
    b => fillForm(j, fillSlot, b));
  rowBtn("Remember answers", "Saves your answers to the questions on the open form for the next application",
    () => rememberAnswers(j));
  rowBtn("Open folder", "Opens the folder with this job's CV and cover letter", () => openFolder(j));
  card.appendChild(applyRow);
  card.appendChild(fillSlot);

  const aiProgressSlot = el("div", "ai-app-progress-slot");
  const existingAiState = aiAppStates.get(j.id);
  applyAiButtonState(generateBtn, existingAiState);
  if(existingAiState){
    const bar = buildAiAppProgressEl(j.id, existingAiState);
    if(bar) aiProgressSlot.appendChild(bar);
  }
  card.appendChild(aiProgressSlot);

  // 5. Expand Drawer (Details, Scoring Breakdown, Notes)
  if(isOpen){
    renderJobDetails(card, j);
  }

  return card;
}

/* ================================================================ HIRETRON BROWSER (Claude applier part 2) */
const FILL_SOURCE = {profile: "your profile", saved: "saved answer", file: "file", claude: "Claude: check it"};
const LEFT_REASON = {sensitive: "personal question: answer it yourself", consent: "consent: tick it yourself",
  choice: "choice: pick it yourself", "no answer": "no answer", file: "other file: upload it yourself",
  "could not fill": "could not fill"};

async function browserOpen(j){
  try {
    await api("/api/browser/open", {id: j.id});
    toast("Opened in the HIRETRON browser. Click through to the full ad or the application form there.");
  } catch(e){ toast(e.message, true); }
}

async function usePageForCv(j, modelSel, langSel){
  let page;
  try { page = await api("/api/browser/page"); } catch(e){ toast(e.message, true); return; }
  if(!window.confirm(`Use this page for "${j.title}" (${j.company || "?"})?\n\n${page.title}\n${page.url}`)) return;
  const st = {phase: "preparing", startedAt: Date.now(), finishedAt: null, message: "Reading the page…",
              pollTimer: null, tickTimer: null, agentError: ""};
  aiAppStates.set(j.id, st);
  syncAiAppCardUI(j.id);
  try {
    await api("/api/job/use-page", {id: j.id, model: modelSel.value, lang: langSel.value});
    st.phase = "running";
    st.startedAt = Date.now();
    st.message = "Generating from the full job ad…";
    syncAiAppCardUI(j.id);
    toast("Generating from the full job ad…");
    startAiAppPolling(j);
  } catch(e){
    clearAiAppTimers(st);
    st.phase = "failed";
    st.finishedAt = Date.now();
    st.message = "Failed: " + e.message;
    syncAiAppCardUI(j.id);
    toast(e.message, true);
  }
}

function renderFillReport(slot, r){
  slot.innerHTML = "";
  const box = el("section", "fill-report");
  box.appendChild(el("div", "fill-report-msg", r.message || ""));
  if((r.filled || []).length){
    box.appendChild(el("h5", "", `Filled (${r.filled.length})`));
    for(const f of r.filled){
      box.appendChild(el("div", "fill-line " + (f.source === "claude" ? "claude" : ""),
        `${f.label} · ${FILL_SOURCE[f.source] || f.source}`));
    }
  }
  if((r.left || []).length){
    box.appendChild(el("h5", "", `Left for you (${r.left.length})`));
    for(const f of r.left) box.appendChild(el("div", "fill-line left", `${f.label} · ${LEFT_REASON[f.reason] || f.reason}`));
  }
  slot.appendChild(box);
}

async function fillForm(j, slot, btn){
  btn.disabled = true;
  btn.textContent = "Filling…";
  try {
    const r = await api("/api/application/fill", {id: j.id});
    renderFillReport(slot, r);
    toast(r.message);
  } catch(e){ toast(e.message, true); }
  btn.disabled = false;
  btn.textContent = "Fill form";
}

async function rememberAnswers(j){
  const sensitive = window.confirm("Also remember your answers to salary, visa or other personal questions on this page?\n\n" +
    "OK = yes, remember those too\nCancel = only the normal questions");
  try {
    const r = await api("/api/application/remember", {id: j.id, include_sensitive: sensitive});
    toast(`Remembered ${r.saved} answer(s) for next time`);
  } catch(e){ toast(e.message, true); }
}

async function openFolder(j){
  try {
    const r = await api("/api/application/open-folder", {id: j.id});
    toast("Opened " + r.opened);
  } catch(e){ toast(e.message === "no application for this job" ? "No CV yet: generate one first" : e.message, true); }
}

/* ================================================================ APPLICATION REVIEW (Claude applier) */
const REVIEW_STATUS = {edited: "Edited", new: "New line", translated: "Translated", unchanged: "From your profile"};

// Load the generated application of a job (if any) into `slot`.
async function loadApplicationReview(slot, jobId){
  let app;
  try {
    app = await api("/api/application?id=" + jobId);
  } catch(e){
    slot.innerHTML = "";  // no application for this job yet
    return;
  }
  renderApplicationReview(slot, jobId, app);
}

async function reviewDecide(slot, jobId, key, action, text){
  try {
    await api("/api/application/decide", {id: jobId, key, action, text});
  } catch(e){
    toast(e.message, true);
  }
  loadApplicationReview(slot, jobId);
}

// One reviewable line: what it was, what it is now, flags, and Approve / Edit / Remove.
function reviewLine(slot, jobId, item){
  const row = el("div", "review-line" + (item.decision ? " decided" : ""));
  const head = el("div", "review-line-head");
  head.appendChild(el("span", "review-chip " + (item.status || "text"), item.label));
  if(item.decision) head.appendChild(el("span", "review-decision", item.decision === "dropped"
    ? "left out to fit 2 pages" : item.decision === "remove" ? "removed" : item.decision + "d"));
  row.appendChild(head);
  if(item.original && item.original !== item.text){
    row.appendChild(el("div", "review-was", "was: " + item.original));
  }
  const now = el("div", "review-now", item.text);
  row.appendChild(now);
  for(const f of item.flags || []) row.appendChild(el("div", "review-flag", "⚠ " + f));

  const actions = el("div", "review-actions");
  const approve = el("button", "btn sm ghost", "Approve");
  approve.onclick = () => reviewDecide(slot, jobId, item.key, "approve");
  const edit = el("button", "btn sm ghost", "Edit");
  edit.onclick = () => {
    const box = document.createElement("textarea");
    box.className = "review-edit";
    box.value = item.text;
    now.replaceWith(box);
    actions.innerHTML = "";
    const save = el("button", "btn sm", "Save");
    save.onclick = () => reviewDecide(slot, jobId, item.key, "edit", box.value);
    const cancel = el("button", "btn sm ghost", "Cancel");
    cancel.onclick = () => loadApplicationReview(slot, jobId);
    actions.append(save, cancel);
    box.focus();
  };
  actions.append(approve, edit);
  if(item.removable){
    const remove = el("button", "btn sm ghost", "Remove");
    remove.onclick = () => reviewDecide(slot, jobId, item.key, "remove");
    actions.appendChild(remove);
  }
  row.appendChild(actions);
  return row;
}

function renderApplicationReview(slot, jobId, app){
  slot.innerHTML = "";
  const c = app.content || {};
  const labels = app.labels || {};
  const box = el("section", "review-box");
  const head = el("div", "review-head");
  head.appendChild(el("h4", "", "Application"));
  head.appendChild(el("span", "review-meta", [
    app.model === "opus" ? "Opus" : "Sonnet", (app.lang || "en").toUpperCase(),
    `CV ${app.cv_pages} page${app.cv_pages === 1 ? "" : "s"}`, `cover letter ${app.letter_pages} page`,
    app.usage && app.usage.output_tokens ? `${app.usage.output_tokens} output tokens` : "",
  ].filter(Boolean).join(" · ")));
  const links = el("div", "review-links");
  for(const [key, label] of [["cv", "Open CV"], ["letter", "Open cover letter"]]){
    if(!(app.files || {})[key]) continue;
    const a = el("a", "btn sm", label);
    a.href = app.files[key] + "&t=" + Date.now();  // a rebuilt PDF is never served from the browser cache
    a.target = "_blank";
    a.rel = "noopener";
    links.appendChild(a);
  }
  const rebuild = el("button", "btn sm ghost", "Rebuild PDFs");
  rebuild.title = "Build the PDFs again with your decisions (no Claude call)";
  rebuild.onclick = async () => {
    rebuild.disabled = true;
    rebuild.textContent = "Rebuilding…";
    try {
      const r = await api("/api/application/rebuild", {id: jobId});
      toast(`PDFs rebuilt: CV ${r.cv_pages} page(s), cover letter ${r.letter_pages} page`);
    } catch(e){
      toast(e.message, true);
    }
    loadApplicationReview(slot, jobId);
  };
  links.appendChild(rebuild);
  head.appendChild(links);
  box.appendChild(head);
  box.appendChild(el("p", "review-hint", "Check every line below, then Rebuild PDFs. Unreviewed lines stay in the " +
    "PDFs. You submit the application yourself."));
  if(app.folder) box.appendChild(el("p", "review-hint", "Saved in " + app.folder));

  for(const n of c.notes || []) box.appendChild(el("div", "review-note", "Note: " + n));

  // profile paragraph and cover letter: written for this job, always shown
  box.appendChild(reviewLine(slot, jobId, {key: "profile", label: "Profile paragraph", text: c.profile || "",
    flags: c.profile_flags, decision: c.profile_decision, status: "text"}));

  const changed = [], translated = [];
  for(const kind of ["work", "projects"]){
    for(const entry of c[kind] || []){
      for(const b of entry.bullets || []){
        const item = {...b, label: `${labels[entry.id] || entry.id} · ${REVIEW_STATUS[b.status] || b.status}`,
                      removable: true};
        if(b.status === "translated" && !(b.flags || []).length) translated.push(item);
        else if(b.status !== "unchanged" || (b.flags || []).length || b.decision === "dropped") changed.push(item);
      }
    }
  }
  if(changed.length){
    box.appendChild(el("h5", "", `CV lines to review (${changed.length})`));
    for(const item of changed) box.appendChild(reviewLine(slot, jobId, item));
  }
  if(translated.length){
    const det = el("details", "review-translated");
    det.appendChild(el("summary", "", `${translated.length} translated lines (no numbers changed)`));
    for(const item of translated) det.appendChild(reviewLine(slot, jobId, item));
    box.appendChild(det);
  }

  const letter = c.cover_letter || {};
  box.appendChild(el("h5", "", "Cover letter"));
  box.appendChild(el("div", "review-meta", `${letter.subject || ""} · ${letter.salutation || ""}`));
  (letter.paragraphs || []).forEach((p, i) => {
    box.appendChild(reviewLine(slot, jobId, {key: "letter." + i, label: `Paragraph ${i + 1}`, text: p,
      flags: (letter.paragraph_flags || [])[i], status: "text", removable: true}));
  });
  slot.appendChild(box);
}

async function renderJobDetails(c, j){
  const d = el("div", "job-details-drawer");
  d.appendChild(el("div", "card-desc", "Loading details…"));
  c.appendChild(d);
  const review = el("div", "applier-review");
  c.appendChild(review);
  loadApplicationReview(review, j.id);

  try {
    const r = await api("/api/job?id=" + j.id);
    d.innerHTML = "";

    const grid = el("div", "job-details-grid");

    // Left Column: Full Description
    const left = el("div");
    const description = String(r.description || "").trim();
    if(description){
      left.appendChild(el("h4", "", "Job description"));
      left.appendChild(el("div", "desc-viewer", description));
    } else {
      left.appendChild(el("h4", "", "Job description"));
      left.appendChild(el("p", "card-desc", "No description available for this job."));
    }
    grid.appendChild(left);

    // Right Column: Score Breakdown & Analysis
    const right = el("div");

    // Score Table Box
    const scBox = el("div", "details-box");
    scBox.appendChild(el("h4", "", `Score breakdown · ${Math.round(j.score)}/100`));
    const tb = el("table", "score-table");
    r.breakdown.forEach(([reason, pts]) => {
      const tr = el("tr");
      tr.appendChild(el("td", "", reason));
      tr.appendChild(el("td", "num " + (pts > 0 ? "pos" : pts < 0 ? "neg" : ""), (pts > 0 ? "+" : "") + pts));
      tb.appendChild(tr);
    });
    scBox.appendChild(tb);
    right.appendChild(scBox);

    // Language Analysis Box
    const langBox = el("div", "details-box");
    langBox.appendChild(el("h4", "", "Language"));
    const langLine = el("div", "");  // built from nodes: textContent would show "<b>" literally
    langLine.append("Posting language: ", el("b", "", labelOf("language", r.detected_language)), " · German: ",
                    el("b", "", labelOf("german", r.german_required)));
    langBox.appendChild(langLine);
    if(r.german_reason) langBox.appendChild(el("div", "help", r.german_reason));
    if(Math.abs(r.rescored - j.score) > 0.05){
      langBox.appendChild(el("div", "warnbox", `With the current settings this job scores ${r.rescored}. Use "Rescore all jobs now" under Settings › Scoring to update it.`));
    }
    right.appendChild(langBox);

    // Personal Notes Box
    const notesBox = el("div", "details-box");
    notesBox.appendChild(el("h4", "", "Notes"));
    const nt = el("textarea");
    nt.rows = 3;
    nt.value = r.notes || "";
    nt.placeholder = "Interview notes, contact person, follow-up date…";
    const savedIndicator = el("div", "help", "");
    nt.oninput = () => {
      savedIndicator.textContent = "Saving…";
      clearTimeout(nt.timer);
      nt.timer = setTimeout(async () => {
        try {
          await api("/api/notes", {id: j.id, notes: nt.value});
          savedIndicator.textContent = "Saved";
          j.has_notes = !!nt.value;
        } catch(e){
          savedIndicator.textContent = "Not saved: " + e.message + " (keep typing to retry)";
          toast("Could not save notes: " + e.message, true);
        }
      }, 500);
    };
    notesBox.appendChild(nt);
    notesBox.appendChild(savedIndicator);

    // Test in Lab Button
    const labBtn = el("button", "btn sm ghost", "Open in scoring lab");
    labBtn.style.marginTop = "8px";
    labBtn.onclick = () => {
      $("lab-title").value = r.title;
      $("lab-desc").value = r.description;
      $("lab-remote").value = r.remote === "remote" || r.remote === "hybrid" ? r.remote : "";
      switchView("settings");
      switchSettingsTab("ranking");
    };
    notesBox.appendChild(labBtn);

    right.appendChild(notesBox);
    grid.appendChild(right);
    d.appendChild(grid);
  } catch(e){
    d.textContent = "Could not load details: " + e.message;
  }
}

async function setStatus(ids, s){
  try {
    await api("/api/status", {ids, status: s});
    toast(`${ids.length} job${ids.length > 1 ? "s" : ""} moved to ${labelOf("status", s)}`);
    loadJobs(true);
  } catch(e){
    toast(e.message, true);
  }
}

function bulkbar(){
  $("bulk").classList.toggle("active", selected.size > 0);
  $("bulk-n").textContent = selected.size + " selected";
  $("selall").checked = shown.length > 0 && shown.every(j => selected.has(j.id));
}
document.querySelectorAll("[data-bulk]").forEach(b => {
  b.onclick = () => setStatus([...selected], b.dataset.bulk);
});
$("bulk-clear").onclick = () => {
  selected.clear();
  renderJobs();
};
$("selall").onchange = e => {
  shown.forEach(j => e.target.checked ? selected.add(j.id) : selected.delete(j.id));
  renderJobs();
};

/* ================================================================ PIPELINE (RUN) */
let seq = 0, polling = null, wasRunning = false;
// How far back a run looks. A choice applies to the next run only, then it is Auto again.
const RUN_SIZES = [["auto", "Auto (since last fetch)"], ["6h", "6 hours"], ["1d", "24 hours"], ["3d", "3 days"],
                   ["7d", "7 days"], ["15d", "15 days"]];
let runSize = "auto";
function renderRunSize(){
  const h = $("run-size");
  h.innerHTML = "";
  RUN_SIZES.forEach(([v, label]) => {
    const c = el("button", "chip" + (runSize === v ? " primary" : ""), label);
    c.dataset.v = v;
    c.onclick = () => { runSize = v; renderRunSize(); };
    h.appendChild(c);
  });
}
renderRunSize();

// Run option switches (o-<key>), remembered between visits. Rescoring stored jobs lives in Settings > Ranking.
const RUN_OPTIONS = ["force", "dry_run", "backfill", "digest", "notion"];
function runOpts(extra){
  const o = {sources: [...$("run-sources").querySelectorAll("input:checked")].map(x => x.value), size: runSize};
  RUN_OPTIONS.forEach(k => o[k] = $("o-" + k).checked);
  RUN_OPTIONS.forEach(k => store.set("o-" + k, o[k]));
  return Object.assign(o, extra || {});
}
RUN_OPTIONS.forEach(k => {
  const v = store.get("o-" + k, null);
  if(v !== null) $("o-" + k).checked = v;
});

async function startRun(extra){
  if(CFG && JSON.stringify(CFG) !== SAVED && !confirm("You have unsaved settings. Runs use the saved settings. Start anyway?")) return;
  const o = runOpts(extra);
  if(!o.sources.length && !o.backfill_only) return toast("Select at least one source", true);
  try {
    await api("/api/run", o);
    runSize = "auto";
    renderRunSize();
    seq = 0;
    $("console").innerHTML = "";
    toast("Run started");
    poll();
  } catch(e){
    toast(e.message, true);
  }
}

$("run-start").onclick = () => startRun();
$("quickrun").onclick = () => startRun({size: "auto"});  // the top-bar button always runs Auto
$("run-stop").onclick = async () => {
  await api("/api/run/stop", {});
  toast("Stopping after the current request…");
};
$("run-clear-db").onclick = async () => {
  if(!confirm("Delete all jobs, Filter Review entries, run history and fetch metadata? This cannot be undone.")) return;
  const btn = $("run-clear-db");
  btn.disabled = true;
  try {
    const d = await api("/api/db/clear", {});
    const c = d.cleared || {};
    $("run-stats").innerHTML = "";
    $("run-result").textContent = "Database cleared.";
    loadHistory();
    toast(`Database cleared (${c.jobs || 0} jobs, ${c.relevance_rejects || 0} filter rejects, ${c.runs || 0} runs)`);
  } catch(e){
    toast(e.message, true);
  } finally {
    btn.disabled = false;
  }
};

function poll(){
  clearTimeout(polling);
  polling = setTimeout(async () => {
    try {
      const s = await api("/api/run?after=" + seq);
      renderRun(s);
      if(s.running) poll();
      else polling = null;
    } catch(e){ poll(); }
  }, 700);
}

// The server also starts runs on its own (dashboard.auto_run_hours). Check now and then so those show up live
// and the job list refreshes when they finish, without a page reload.
let lastFinished = null;
setInterval(async () => {
  if(polling) return;
  try {
    const s = await api("/api/run?after=" + seq);
    if(s.running){
      renderRun(s);
      poll();
    } else if(s.finished && s.finished !== lastFinished){
      wasRunning = true;  // finished between two checks: refresh history and jobs like after a watched run
      renderRun(s);
    }
  } catch(e){}
}, 20000);

// What a running run is doing right now, in words ("Fetching Adzuna")
const runStep = current => current === "backfill" ? "Filling descriptions" : "Fetching " + sourceLabel(current);

function renderRun(s){
  const pill = $("runpill");
  if(s.running){
    pill.className = "pill live";
    pill.innerHTML = '<span class="dot"></span>';
    pill.appendChild(document.createTextNode("Running" + (s.current ? " · " + runStep(s.current) : "")));
  } else if(s.error){
    pill.className = "pill err";
    pill.innerHTML = '<span class="dot"></span>Failed';
  } else if(s.finished){
    pill.className = "pill ok";
    pill.innerHTML = '<span class="dot"></span>';
    pill.appendChild(document.createTextNode("Finished " + fmtTime(s.finished)));
  } else {
    pill.className = "pill";
    pill.innerHTML = '<span class="dot"></span>Idle';
  }

  $("quickrun").disabled = $("run-start").disabled = $("run-clear-db").disabled = s.running;
  $("run-stop").disabled = !s.running;
  $("run-current").textContent = s.running ? (s.current ? runStep(s.current) : "Starting…") : "Idle";

  const C = $("console");
  (s.log || []).forEach(line => {
    const d = el("div", /ERROR|failed/.test(line) ? "e" : /WARNING/.test(line) ? "w" : "", line);
    C.appendChild(d);
  });
  seq = s.seq;
  if($("autoscroll").checked) C.scrollTop = C.scrollHeight;

  const st = s.running ? s.live_stats : (s.result || {}).stats;
  statsTable(st || {});

  const R = $("run-result");
  R.innerHTML = "";
  if(s.error){
    R.appendChild(el("div", "warnbox", "Run failed: " + s.error));
  } else if(s.result){
    const r = s.result;
    const box = el("div", r.cancelled ? "warnbox" : "okbox",
      (r.cancelled ? "Stopped · " : "") + `${r.new} new job${r.new === 1 ? "" : "s"}` +
      (r.backfill ? ` · descriptions filled ${r.backfill.filled}/${r.backfill.checked}` : "") +
      (r.rescored ? ` · rescored ${r.rescored}` : "") +
      (s.options.dry_run ? " · dry run, nothing saved" : "")
    );
    R.appendChild(box);
    if(!s.options.dry_run && r.new){
      const b = el("button", "btn sm primary", "Show new jobs");
      b.onclick = () => {
        F.last_run = true;
        jobStatus = "all";
        store.set("jobStatus", "all");
        filtersToUI();
        store.set("filters", F);
        switchView("jobs");
      };
      R.appendChild(b);
    }
  } else if(!s.running){
    R.textContent = "No run yet in this session.";
  }
  renderDryPreview(s);

  if(wasRunning && !s.running){
    loadHistory();
    if(currentView === "jobs") loadJobs(true);
    if(currentView === "stats") loadStats();
  }
  wasRunning = s.running;
  lastFinished = s.finished;
}

// A dry run saves nothing, so its results exist only in the run state: the server sends its top jobs as
// result.preview and they are listed in the Dry Run Preview card (hidden for normal runs).
function renderDryPreview(s){
  const preview = s.result && s.options && s.options.dry_run ? (s.result.preview || []) : null;
  $("dry-card").style.display = preview ? "" : "none";
  const L = $("dry-list");
  L.innerHTML = "";
  if(!preview) return;
  if(!preview.length){
    L.appendChild(el("div", "card-desc", "No new jobs passed the filters."));
    return;
  }
  const t = el("table", "score-table");
  preview.forEach(j => {
    const tr = el("tr");
    tr.appendChild(el("td", "num", String(Math.round(j.score))));
    const cell = el("td");
    const a = el("a", "", j.title || "(Untitled Posting)");
    a.href = safeUrl(j.link);
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    cell.appendChild(a);
    tr.appendChild(cell);
    tr.appendChild(el("td", "card-desc", [j.company, j.location].filter(Boolean).join(" · ")));
    t.appendChild(tr);
  });
  L.appendChild(t);
}

function statsTable(st){
  const T = $("run-stats");
  T.innerHTML = "";
  const ks = Object.keys(st);
  if(!ks.length) return;
  const hr = el("tr");
  ["Source", "Fetched", "New", "Known", "Duplicates", "Filtered", "Capped", ""].forEach((h, i) => hr.appendChild(el("th", i && i < 7 ? "num" : "", h)));
  T.appendChild(hr);
  ks.forEach(k => {
    const s = st[k], tr = el("tr");
    tr.appendChild(el("td", "", sourceLabel(k)));
    ["fetched", "new", "seen", "dup", "filtered"].forEach(f => tr.appendChild(el("td", "num" + (f === "new" && s.new ? " pos" : ""), String(s[f]))));
    const capped = el("td", "num" + (s.capped ? " neg" : ""), String(s.capped || 0));
    capped.title = "Searches stopped at the page limit: some jobs may be missed";
    tr.appendChild(capped);
    tr.appendChild(el("td", s.error && !s.error.startsWith("skipped") ? "neg" : "card-desc", s.error || ""));
    T.appendChild(tr);
  });
}

async function loadHistory(){
  try {
    const d = await api("/api/stats");
    const T = $("run-hist");
    T.innerHTML = "";
    if(!d.runs.length){
      T.appendChild(el("tr")).appendChild(el("td", "card-desc", "No runs yet."));
      return;
    }
    const hr = el("tr");
    ["Started", "Window", "Sources", "Fetched", "New", "Errors"].forEach((h, i) => hr.appendChild(el("th", i === 3 || i === 4 ? "num" : "", h)));
    T.appendChild(hr);
    d.runs.forEach(r => {
      const tr = el("tr");
      tr.appendChild(el("td", "", fmtTime(r.started) + (r.dry_run ? " · dry run" : "")));
      tr.appendChild(el("td", "", r.size && r.size !== "auto" ? (RUN_SIZES.find(x => x[0] === r.size) || [0, r.size])[1] : "Auto"));
      tr.appendChild(el("td", "", r.sources === "all" ? "All enabled" : (r.sources || "").split(",").map(sourceLabel).join(", ")));
      tr.appendChild(el("td", "num", String(r.fetched)));
      tr.appendChild(el("td", "num" + (r.new ? " pos" : ""), String(r.new)));
      tr.appendChild(el("td", "neg", r.errors || ""));
      T.appendChild(tr);
    });
  } catch(e){}
}

/* ================================================================ LANGUAGE LAB ================================================================ */
async function labRun(){
  if(currentView !== "settings" || currentSettingsTab !== "ranking" || !CFG) return;  // the lab lives in Ranking
  const t = $("lab-title").value, dsc = $("lab-desc").value;
  const O = $("lab-out");
  if(!t && !dsc){
    O.className = "card-desc";
    O.textContent = "Paste a job title and description to see how it scores.";
    return;
  }
  try {
    const r = await api("/api/lab", {title: t, description: dsc, remote_hint: $("lab-remote").value, config: CFG});
    O.className = "";
    O.innerHTML = "";
    const v = r.english_ok === true ? ["English OK", "pos"] : r.english_ok === false ? ["German required", "neg"] : ["Language unclear", ""];
    
    const top = el("div", "");
    top.style.display = "flex";
    top.style.justifyContent = "space-between";
    top.style.alignItems = "center";
    top.style.marginBottom = "8px";
    
    top.appendChild(el("div", "chip " + (v[1] ? (v[1] === "pos" ? "good" : "bad") : "warn"), v[0]));
    top.appendChild(el("div", "chip primary", "Score: " + Math.round(r.score)));
    O.appendChild(top);

    O.appendChild(el("div", "help", `Posting language: ${labelOf("language", r.language)} · German: ${labelOf("german", r.german_required)} · ${r.german_reason}`));
    
    const ch = el("div", "chips-row");
    ch.style.margin = "8px 0";
    [labelOf("remote", r.remote), labelOf("seniority", r.seniority),
     r.title_match ? "Title matches a search keyword" : "No search keyword in title", ...r.skills].forEach(x => {
      ch.appendChild(el("span", "chip" + (x === "No search keyword in title" ? " bad" : ""), x));
    });
    O.appendChild(ch);

    const tb = el("table", "score-table");
    r.breakdown.forEach(([w, p]) => {
      const tr = el("tr");
      tr.appendChild(el("td", "", w));
      tr.appendChild(el("td", "num " + (p > 0 ? "pos" : "neg"), (p > 0 ? "+" : "") + p));
      tb.appendChild(tr);
    });
    O.appendChild(tb);
  } catch(e){
    O.className = "warnbox";
    O.textContent = e.message;
  }
}

["lab-title", "lab-desc"].forEach(i => $(i).addEventListener("input", () => {
  clearTimeout(labRun.t);
  labRun.t = setTimeout(labRun, 250);
}));
$("lab-remote").onchange = labRun;

$("lab-pick").onfocus = async () => {
  if($("lab-pick").options.length > 1) return;
  const d = await api("/api/jobs?" + new URLSearchParams({status: "all", min_score: 0, has_desc: "1", limit: 80}));
  d.jobs.forEach(j => {
    const o = el("option", "", `[${Math.round(j.score)}] ${j.title} · ${j.company}`);
    o.value = j.id;
    $("lab-pick").appendChild(o);
  });
};
$("lab-pick").onchange = async () => {
  const id = $("lab-pick").value;
  if(!id) return;
  const r = await api("/api/job?id=" + id);
  $("lab-title").value = r.title;
  $("lab-desc").value = r.description;
  $("lab-remote").value = r.remote === "remote" || r.remote === "hybrid" ? r.remote : "";
  labRun();
};

$("preview").onclick = async () => {
  const O = $("preview-out");
  O.textContent = "Calculating…";
  try {
    const r = await api("/api/preview", {config: CFG});
    O.innerHTML = "";
    O.appendChild(el("div", "okbox", `${r.n} open jobs · score ${r.threshold}+: ${r.above_now} now, ${r.above_new} with your unsaved settings · English OK: ${r.english_ok_new} · language unclear: ${r.unknown_new}`));
    const t = el("table", "score-table");
    const hr = el("tr");
    ["Top 15 jobs", "", "Now", "New"].forEach((h, i) => hr.appendChild(el("th", i > 1 ? "num" : "", h)));
    t.appendChild(hr);
    r.top.forEach(j => {
      const tr = el("tr");
      tr.appendChild(el("td", "", j.title));
      tr.appendChild(el("td", "card-desc", j.company));
      tr.appendChild(el("td", "num", String(j.old)));
      const diff = j.new - j.old;
      tr.appendChild(el("td", "num " + (diff > 0 ? "pos" : diff < 0 ? "neg" : ""), String(j.new)));
      t.appendChild(tr);
    });
    O.appendChild(t);
  } catch(e){
    O.textContent = e.message;
  }
};

// Rescore every stored job with the saved settings (also done on save, at dashboard start and by `main.py rescore`)
$("rescore-now").onclick = async () => {
  if(unsaved() && !confirm("Rescoring uses the saved settings, not your unsaved changes. Continue?")) return;
  const btn = $("rescore-now");
  btn.disabled = true;
  try {
    const d = await api("/api/rescore", {});
    toast(`Rescored ${d.rescored} job${d.rescored === 1 ? "" : "s"} with the saved settings`);
  } catch(e){
    toast(e.message, true);
  } finally {
    btn.disabled = false;
  }
};

/* ================================================================ COMPANIES ================================================================ */
async function loadCompanies(){
  try {
    const d = await api("/api/companies");
    if(!$("comp-text").dataset.loaded){
      $("comp-text").value = d.text;
      $("comp-text").dataset.loaded = "1";
      companiesSaved = d.text;
    }
  } catch(e){ toast(e.message, true); }
}
let companiesSaved = null;  // editor text as last loaded / saved, to tell whether Check slugs would test unsaved edits
async function saveCompanies(){
  const text = $("comp-text").value;
  const d = await api("/api/companies", {text});
  companiesSaved = text;
  toast(`Saved ${d.count} companies`);
}
$("comp-save").onclick = () => saveCompanies().catch(e => toast(e.message, true));
$("ac-add").onclick = () => {
  const n = $("ac-name").value.trim(), s = $("ac-slug").value.trim(), a = $("ac-ats").value;
  if(!n || !s) return toast("Company name and slug are required", true);
  let extra = "";
  if($("ac-eu").checked && a === "lever") extra += ", eu: true";
  if($("ac-en").checked && a === "personio") extra += ", lang: en";
  const line = `  - {name: ${JSON.stringify(n)}, ats: ${a}, slug: ${JSON.stringify(s)}${extra}}`;
  let t = $("comp-text").value;
  if(/companies:\s*\[\]/.test(t)) t = t.replace(/companies:\s*\[\]/, "companies:\n" + line);
  else if(/^companies:\s*$/m.test(t)) t = t.replace(/^companies:\s*$/m, "companies:\n" + line);
  else t += "\ncompanies:\n" + line;
  $("comp-text").value = t;
  $("ac-name").value = $("ac-slug").value = "";
  toast("Added to the list. Save the list to keep it.");
};
$("comp-check").onclick = async () => {
  const O = $("comp-out");
  try {
    // the check reads the saved company files: ask before saving editor changes instead of saving silently
    if(companiesSaved !== null && $("comp-text").value !== companiesSaved){
      if(!confirm("The feed check uses the saved company list. Save your edits first?\n\nCancel = check the saved list as it is.")){
        toast("Checking the saved list; your edits are not saved");
      } else {
        await saveCompanies();
      }
    }
    O.textContent = "Checking every company feed (this can take a minute)…";
    const d = await api("/api/check-slugs", {});
    O.innerHTML = "";
    if(!d.results.length){
      O.textContent = "No companies in the list.";
      return;
    }
    const t = el("table", "score-table");
    d.results.forEach(r => {
      const tr = el("tr");
      tr.appendChild(el("td", r.ok ? "pos" : "neg", r.ok ? "OK" : "Failed"));
      tr.appendChild(el("td", "", `${r.name} · ${sourceLabel(r.ats)} · ${r.slug}`));
      tr.appendChild(el("td", "num", r.ok ? r.jobs + " open jobs" : r.error));
      t.appendChild(tr);
    });
    O.appendChild(t);
  } catch(e){ O.textContent = e.message; }
};

/* ================================================================ ANALYTICS (STATS) ================================================================ */
function bars(id, rows, label){
  const B = $(id);
  B.innerHTML = "";
  if(!rows.length){
    B.appendChild(el("div", "card-desc", "No data yet"));
    return;
  }
  const mx = Math.max(...rows.map(r => r.c));
  rows.forEach(r => {
    const b = el("div", "b");
    b.appendChild(el("div", "l", label ? label(r) : String(r.k ?? "—")));
    const t = el("div", "t");
    const i = el("i");
    i.style.width = (r.c / mx * 100) + "%";
    t.appendChild(i);
    b.appendChild(t);
    b.appendChild(el("div", "c", String(r.c)));
    B.appendChild(b);
  });
}

async function loadStats(){
  try {
    const d = await api("/api/stats");
    const K = $("kpis");
    K.innerHTML = "";
    const g = (a, k) => (a.find(x => x.k === k) || {}).c || 0;
    [
      ["Open jobs", d.open],
      ["English OK", g(d.by_language, "English OK")],
      ["Remote or hybrid", g(d.by_remote, "remote") + g(d.by_remote, "hybrid")],
      ["Shortlisted", g(d.by_status, "interested")],
      ["Applied", g(d.by_status, "applied")],
      ["Interviewing", g(d.by_status, "interview")],
      ["Last run", d.last_run_ts ? fmtTime(d.last_run_ts) : "Never"]
    ].forEach(([k, v]) => {
      const c = el("div", "kpi");
      c.appendChild(el("div", "v", String(v)));
      c.appendChild(el("div", "k", k));
      if(k === "Last run") c.querySelector(".v").style.fontSize = "15px";
      K.appendChild(c);
    });

    const W = $("stat-warn");
    W.innerHTML = "";
    if(d.no_description){
      const w = el("div", "warnbox");
      w.style.display = "flex";
      w.style.justifyContent = "space-between";
      w.style.alignItems = "center";
      w.appendChild(el("span", "", `${d.no_description} Bundesagentur jobs have no description yet.`));
      const b = el("button", "btn sm", "Fetch descriptions");
      b.onclick = () => {
        switchView("run");
        startRun({backfill_only: true});
      };
      w.appendChild(b);
      W.appendChild(w);
    }

    bars("b-source", d.by_source, r => `${sourceLabel(r.k)} · avg ${r.avg}`);
    bars("b-lang", d.by_language);
    bars("b-remote", d.by_remote, r => labelOf("remote", r.k));
    bars("b-score", d.score_buckets, r => `${r.k}–${r.k + 9}`);
    bars("b-skills", d.top_skills);
    bars("b-day", d.per_day.slice(0, 14));
    topSkills = d.top_skills.map(x => x.k);
    renderSkillFilter();

    const dg = await api("/api/digest");
    $("dg-name").textContent = dg.name || "None yet";
    $("dg-text").textContent = dg.text || "No digest written yet.";
  } catch(e){
    toast(e.message, true);
  }
}

/* ================================================================ KEYBOARD SHORTCUTS & BOOT ================================================================ */
document.addEventListener("keydown", e => {
  if(e.target.matches("input, textarea, select")) return;
  if(e.key === "/" && currentView === "jobs"){
    e.preventDefault();
    $("f-q").focus();
  }
  if(e.key === "r" && (e.ctrlKey || e.metaKey) && e.shiftKey){
    e.preventDefault();
    startRun();
  }
});

window.addEventListener("beforeunload", e => {
  if(unsaved() || applicationProfilesDirty()){
    e.preventDefault();
    e.returnValue = "";
  }
});

(async () => {
  filtersToUI();
  await loadConfig().catch(e => toast(e.message, true));
  switchView(currentView);
  api("/api/stats").then(d => {
    topSkills = d.top_skills.map(x => x.k);
    renderSkillFilter();
  }).catch(() => {});
  const s = await api("/api/run").catch(() => null);
  if(s){
    seq = 0;
    renderRun(s);
    if(s.running) poll();
  }
})();

// Sidebar: collapsed/expanded is remembered; narrow windows start collapsed
function setSidebar(collapsed){
  $("yt-shell").classList.toggle("sidebar-collapsed", collapsed);
  store.set("sidebar", collapsed);
}
$("sidebar-toggle").onclick = () => setSidebar(!$("yt-shell").classList.contains("sidebar-collapsed"));
$("filter-fab").onclick = () => setSidebar(false);
setSidebar(store.get("sidebar", window.innerWidth < 1024));
updateFilterBadge();
