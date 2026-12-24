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
function toast(msg, isErr=false, action=null){  // action: {label, run} = a button in the message (Undo)
  const c = $("toast-container");
  const t = el("div", "toast" + (isErr ? " err" : " ok"));
  
  const icon = el("div", "toast-icon");
  icon.innerHTML = isErr ? '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>' : '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>';
  t.appendChild(icon);
  
  const cnt = el("div", "toast-msg");
  cnt.appendChild(el("div", "", msg));
  t.appendChild(cnt);
  
  if(action){
    const b = el("button", "link", action.label);
    b.onclick = () => { t.remove(); action.run(); };
    t.appendChild(b);
  }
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
    }, action ? 8000 : 4500);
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

// applied_at: a time, or only a day when you typed it
const appliedOn = t => new Date(t.length === 10 ? t + "T12:00" : t);
const fmtApplied = t => t.length === 10 ? appliedOn(t).toLocaleDateString([], {dateStyle: "medium"}) : fmtTime(t);

/* ================================================================ DISPLAY LABELS */
// The words the page shows for stored values, in one place so every view uses the same terms.
const LABELS = {
  status: {new: "New", interested: "Saved", applied: "Applied", interview: "Interview", offer: "Offer", rejected: "Rejected"},
  remote: {remote: "Remote", hybrid: "Hybrid", onsite: "On-site", unknown: "Work mode unknown"},
  seniority: {unspecified: "Mid-level", junior: "Junior", senior: "Senior", very_senior: "Lead and above",
              student: "Student / intern", working_student: "Working student"},
  german: {required: "required", likely: "likely required", plus: "a plus", no: "not required",
           unlikely: "unlikely", unknown: "unknown"},
  ai_german: {none: "not needed (AI)", nice: "a plus (AI)", required: "required (AI)"},
  language: {de: "German", en: "English", mixed: "Mixed", unknown: "Unknown"},
};
const labelOf = (kind, value) => (LABELS[kind] || {})[value] ?? value ?? "";

/* ================================================================ NAVIGATION */
// Four pages. Names stored by older versions open the page (and tab) that holds their content now.
const VIEWS = ["jobs", "pipeline", "activity", "settings"];
const MOVED = {students: ["jobs"], manual: ["jobs"], run: ["activity", "runs"], review: ["activity", "review"],
               stats: ["activity", "stats"]};
let currentView = store.get("view", "jobs");
if(MOVED[currentView]){
  if(MOVED[currentView][1]) store.set("activityTab", MOVED[currentView][1]);
  currentView = MOVED[currentView][0];
}
if(!VIEWS.includes(currentView)) currentView = "jobs";

document.querySelectorAll("#main-nav button").forEach(b => { b.onclick = () => switchView(b.dataset.view); });
function switchView(k){
  if(k !== currentView) hidePanel();
  currentView = k;
  store.set("view", k);
  $("shell").dataset.view = k;
  document.querySelectorAll("#main-nav button").forEach(b => {
    b.classList.toggle("active", b.dataset.view === k);
    if(b.dataset.view === k) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  });
  VIEWS.forEach(v => $("v-" + v).classList.toggle("active", v === k));
  $("main").scrollTop = 0;
  if(k === "jobs") loadJobs(true);
  if(k === "pipeline") loadPipeline();
  if(k === "activity") ACTIVITY.show();
  if(k === "settings") SETTINGS.show();
}

// The tab bar of a page: one tab open at a time, remembered. `load[tab]` runs each time the tab is shown.
function subTabs(navId, prefix, storeKey, load, moved={}){
  const btns = [...document.querySelectorAll(`#${navId} button`)], tabs = btns.map(b => b.dataset.tab);
  const T = {
    current: store.get(storeKey, tabs[0]),
    show(tab=T.current){
      tab = moved[tab] || tab;
      if(!tabs.includes(tab)) tab = tabs[0];
      T.current = tab;
      store.set(storeKey, tab);
      btns.forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
      tabs.forEach(t => $(prefix + t).classList.toggle("active", t === tab));
      if(load[tab]) load[tab]();
    }
  };
  btns.forEach(b => { b.onclick = () => T.show(b.dataset.tab); });
  return T;
}
const ACTIVITY = subTabs("activity-nav", "av-", "activityTab",
  {runs: () => loadHistory(), review: () => loadRelevanceReview(true), stats: () => loadStats()});
const SETTINGS = subTabs("settings-nav", "st-", "settingsTab",
  {sources: () => loadCompanies(), ranking: () => labRun(), "application-profile": () => loadApplicationProfiles()},
  {exclusions: "search", companies: "sources", alerts: "sources"});
$("runpill").onclick = () => { switchView("activity"); ACTIVITY.show("runs"); };

// Dropdown panels (<details class="pop">): a click elsewhere or Escape closes them
document.addEventListener("click", e => {
  document.querySelectorAll("details.pop[open]").forEach(d => { if(!d.contains(e.target)) d.open = false; });
});
document.querySelectorAll(".menu button").forEach(b => b.addEventListener("click", () => { b.closest("details").open = false; }));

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
  auto_run_hours: "Auto-run every (hours, 0 = off)", rescore_on_save: "Rescore jobs on save",
  keywords: "Search keywords", skip_narrow_keywords: "Skip words a broader word covers",
  results_per_page: "Results per request", budget: "Requests per run (0 = no limit)"
};
["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].forEach(d =>
  NICE[d.slice(0, 3).toLowerCase() + "_interval_hours"] = d + " rest period (hours)");  // replaces the rest period that day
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

const SRC = {  // name, one-line note, .env keys it needs
  bundesagentur: ["Bundesagentur", "Federal Employment Agency job board. No API key needed."],
  arbeitnow: ["Arbeitnow", "German tech job board with many English listings."],
  adzuna: ["Adzuna", "Job search aggregator.", ["ADZUNA_APP_ID", "ADZUNA_APP_KEY"]],
  jooble: ["Jooble", "Job search aggregator.", ["JOOBLE_API_KEY"]],
  linkedin: ["LinkedIn", "Public job search (no login)."],
  stepstone: ["StepStone", "stepstone.de search results."],
  xing: ["XING", "xing.com job search."],
  englishjobs: ["EnglishJobs.de", "English-language jobs in Germany."],
  manual: ["Added by link", "Jobs you added with Add job link."],
  email: ["Outlook reply", "Applications made outside HIRETRON, known from the reply."],
  ats_greenhouse: ["Greenhouse", "Company feed: career boards of the Greenhouse companies under Companies."],
  ats_lever: ["Lever", "Company feed: career boards of the Lever companies under Companies."],
  ats_personio: ["Personio", "Company feed: career boards of the Personio companies under Companies."],
  ats_smartrecruiters: ["SmartRecruiters", "Company feed: career boards of the SmartRecruiters companies under Companies."],
  ats_ashby: ["Ashby", "Company feed: career boards of the Ashby companies under Companies."],
  ats_recruitee: ["Recruitee", "Company feed: career boards of the Recruitee companies under Companies."]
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
    const a = el("button", "btn sm", "Edit company list");
    a.onclick = () => { $("companies-card").open = true; $("companies-card").scrollIntoView({behavior: "smooth"}); };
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
    const box = el("div", "role");
    const head = el("div", "role-head");
    const l = el("div", "sw-line");
    l.appendChild(switchEl(roles.active.includes(k), on => {
      roles.active = on ? [...new Set([...roles.active, k])] : roles.active.filter(x => x !== k);
      changed();
    }, "Search with this group"));
    l.appendChild(el("b", "", k.toUpperCase()));
    head.appendChild(l);
    
    const del = el("button", "btn sm danger", "Delete group");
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

  // Automation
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
  fs.innerHTML = '<option value="any">All sources</option>';
  [...META.sources.filter(s => !!((CFG.sources || {})[s] || {}).enabled), "manual"].forEach(s => {
    const o = el("option", "", sourceLabel(s));
    o.value = s;
    fs.appendChild(o);
  });
  fs.value = F.source;
  if(fs.selectedIndex < 0) fs.value = F.source = "any";  // that source is switched off now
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

/* ================================================================ JOBS: lists and filters */
// The lists above the jobs. `status` and `count` as /api/jobs knows them; english / ai_hide = where that list's filters
// start: To review shows only jobs worth a look, the other lists show everything they hold.
const LISTS = {
  new: {label: "To review", status: "new", count: "review", english: "ok", ai_hide: true},
  interested: {label: "Saved", status: "interested", count: "interested", english: "any", ai_hide: false},
  passed: {label: "Not a fit", status: "passed", count: "passed", english: "any", ai_hide: false},
  all: {label: "All jobs", status: "all", count: "all", english: "any", ai_hide: false},
};
const FDEF = {
  q: "", remote: "any", seniority: "any", source: "any", min_score: 0, days: "0", students: false, last_run: false,
  multi_source: false, visa: false, top: false, notes: false, closed: false, sort: "newest", skills: [], list: {}
};
const PER_LIST = ["english", "ai_hide"];  // filters whose default depends on the list; choices are kept per list
let F = Object.assign({}, FDEF, store.get("filters2", {})),
    jobStatus = store.get("jobList", "new"),
    shown = [], jobsTotal = 0, selected = new Set(), selecting = false, topSkills = [], skillsAll = false;
if(!LISTS[jobStatus]) jobStatus = "new";

const fdef = k => PER_LIST.includes(k) ? LISTS[jobStatus][k] : FDEF[k];
const fget = k => PER_LIST.includes(k) ? ((F.list[jobStatus] || {})[k] ?? LISTS[jobStatus][k]) : F[k];
function fset(k, v){
  if(PER_LIST.includes(k)) F.list = {...F.list, [jobStatus]: {...F.list[jobStatus], [k]: v}};
  else F[k] = v;
}

const CHOICES = {
  remote: [["any", "Any work mode"], ["remote_hybrid", "Remote or hybrid"], ["remote", "Remote"], ["hybrid", "Hybrid"],
           ["onsite", "On-site"]],
  seniority: [["any", "Any level"], ["unspecified", "Mid-level"], ["senior", "Senior"], ["junior", "Junior"],
              ["very_senior", "Lead and above"], ["student", "Student / intern"]]
};
Object.entries(CHOICES).forEach(([k, options]) => options.forEach(([v, label]) => {
  const o = el("option", "", label);
  o.value = v;
  $("f-" + k).appendChild(o);
}));

const FIDS = ["q", "remote", "seniority", "days", "english", "source", "min_score", "students", "top", "last_run",
              "multi_source", "visa", "notes", "ai_hide", "closed", "sort"];
const inMore = k => !!$("f-" + k).closest("#f-more");

function filtersToUI(){
  FIDS.forEach(k => {
    const e = $("f-" + k), v = fget(k);
    if(e.type === "checkbox") e.checked = !!v;
    else if(document.activeElement !== e || e.type !== "search") e.value = v;
    if(e.tagName === "SELECT" && e.selectedIndex < 0) e.value = fdef(k);  // e.g. a source switched off since
  });
  $("f-min-v").textContent = F.min_score;
  renderSkillFilter();
  renderActiveFilters();
}

// Every filter that differs from the list's start as a chip: click removes it
function renderActiveFilters(){
  const box = $("f-active"), active = [];
  FIDS.filter(k => k !== "sort" && String(fget(k)) !== String(fdef(k))).forEach(k => {
    const e = $("f-" + k);
    const label = k === "q" ? `“${F.q}”` : k === "min_score" ? `Score ${F.min_score}+`
      : e.tagName === "SELECT" ? e.selectedOptions[0].textContent
      : (fget(k) ? "" : "Off: ") + e.closest("label").firstChild.textContent.trim();
    active.push([label, () => fset(k, fdef(k)), inMore(k)]);
  });
  F.skills.forEach(s => active.push([s, () => { F.skills = F.skills.filter(x => x !== s); }, true]));
  FIDS.forEach(k => { if($("f-" + k).tagName === "SELECT") $("f-" + k).classList.toggle("on", k !== "sort" && String(fget(k)) !== String(fdef(k))); });
  const n = active.filter(a => a[2]).length;
  $("f-more").firstElementChild.textContent = "More filters" + (n ? ` (${n})` : "");
  $("f-more").firstElementChild.classList.toggle("on", n > 0);
  box.innerHTML = "";
  box.hidden = !active.length;
  active.forEach(([label, clear]) => {
    const c = el("button", "chip removable", label);
    c.title = "Remove this filter";
    c.appendChild(el("span", "x", "✕"));
    c.onclick = () => { clear(); filtersToUI(); fchange(0); };
    box.appendChild(c);
  });
  if(active.length > 1){
    const all = el("button", "link", "Clear all");
    all.onclick = resetFilters;
    box.appendChild(all);
  }
}
function resetFilters(){
  F = Object.assign({}, FDEF, {skills: [], sort: F.sort, list: {...F.list, [jobStatus]: {}}});
  $("f-q").value = "";
  filtersToUI();
  fchange(0);
}

function renderSkillFilter(){
  const h = $("f-skills");
  h.innerHTML = "";
  const all = [...new Set([...F.skills, ...topSkills])].slice(0, 18);
  if(!all.length) return h.appendChild(el("span", "muted", "No skills found yet"));
  (skillsAll ? all : all.slice(0, 10)).forEach(s => {
    const on = F.skills.includes(s);
    const c = el("button", "chip" + (on ? " primary" : ""), s);
    c.setAttribute("aria-pressed", on);
    c.onclick = e => {
      e.stopPropagation();  // the chip is replaced: the click must not count as "outside" and close the panel
      F.skills = on ? F.skills.filter(x => x !== s) : [...F.skills, s];
      renderSkillFilter();
      fchange();
    };
    h.appendChild(c);
  });
  if(all.length > 10){
    const m = el("button", "link", skillsAll ? "Show less" : `${all.length - 10} more`);
    m.onclick = e => { e.stopPropagation(); skillsAll = !skillsAll; renderSkillFilter(); };
    h.appendChild(m);
  }
}

function params(extra){
  const on = k => fget(k) ? "1" : "0";
  return new URLSearchParams(Object.assign({
    status: LISTS[jobStatus].status, q: F.q, english: fget("english"), remote: F.remote, seniority: F.seniority,
    source: F.source, min_score: F.min_score, days: F.days, last_run: on("last_run"), multi_source: on("multi_source"),
    visa: on("visa"), top: on("top"), notes: on("notes"), closed: on("closed"), ai_hide_nonqa: on("ai_hide"),
    students: on("students"), sort: F.sort, skills: F.skills.join(",")
  }, extra || {}));
}

function fchange(wait=200){
  store.set("filters2", F);
  renderActiveFilters();
  clearTimeout(fchange.t);
  fchange.t = setTimeout(() => loadJobs(true), wait);
}
FIDS.forEach(k => {
  const e = $("f-" + k);
  e.addEventListener(e.type === "checkbox" || e.tagName === "SELECT" ? "change" : "input", () => {
    fset(k, e.type === "checkbox" ? e.checked : e.value);
    if(k === "min_score") $("f-min-v").textContent = e.value;
    fchange();
  });
});
$("f-export").onclick = () => { location.href = "/api/export.csv?" + params(); };

function openList(k){
  jobStatus = k;
  store.set("jobList", k);
  setSelecting(false);
  filtersToUI();
}
function renderTabs(c){
  const t = $("stabs");
  t.innerHTML = "";
  Object.entries(LISTS).forEach(([k, l]) => {
    const b = el("button", "tab" + (k === jobStatus ? " active" : ""), l.label);
    b.dataset.list = k;
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", k === jobStatus);
    b.appendChild(el("span", "n", String(c[l.count] ?? 0)));
    b.onclick = () => { openList(k); $("main").scrollTop = 0; loadJobs(true); };
    t.appendChild(b);
  });
}
function renderCount(){
  $("jcount").textContent = `${jobsTotal} job${jobsTotal === 1 ? "" : "s"}` + (F.students ? " for working students" : "");
  $("more").hidden = shown.length >= jobsTotal;
}

async function loadJobs(reset){
  const ticket = loadJobs.ticket = (loadJobs.ticket || 0) + 1;  // only the newest answer counts
  try {
    const d = await api("/api/jobs?" + params({limit: 60, offset: reset ? 0 : shown.length}));
    if(ticket !== loadJobs.ticket) return;
    shown = reset ? d.jobs : shown.concat(d.jobs);
    if(reset) selected.clear();
    d.jobs.forEach(takeRun);
    jobsTotal = d.total;
    renderTabs(d.counts);
    renderCount();
    renderJobs();
    if(reset && currentView === "jobs") keepPanelFilled();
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

// Filter Review: the kind of reason a run left a job out (worded in pipeline.Run._judge / scoring), with its color.
// First match wins: "hardware testing exclusion" is hardware, not one of your exclusion rules.
const REASON_KINDS = [
  [/run date window/i, "Too old", "muted"],
  [/location is outside|on-site jobs/i, "Location", "info"],
  [/agency/i, "Agency", "violet"],
  [/exclusion rule/i, "Your exclusion rules", "bad"],
  [/english is required/i, "German required", "pink"],
  [/hardware|factor(y|ies)|\blabs?\b/i, "Hardware / lab", "warn"],
  [/missing job url/i, "Incomplete", "muted"],
  [/title/i, "Not a QA title", "teal"],
];
function reasonKind(reason){
  const hit = REASON_KINDS.find(([rx]) => rx.test(reason || ""));
  return hit ? [hit[1], hit[2]] : ["Other", "muted"];
}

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
    $("review-count").textContent = `${d.total.toLocaleString()} job${d.total === 1 ? "" : "s"} a filter left out in the last 7 days, with the reason`;
    const list = $("review-list");
    list.innerHTML = "";
    if(!relevanceReviewRows.length){
      list.appendChild(el("div", "empty-state",
        relevanceReviewQuery ? "No filtered jobs match your search." : "No jobs were filtered out in the last 7 days."));
    }
    relevanceReviewRows.forEach(j => {
      const [kind, kcls] = reasonKind(j.reason);
      const card = el("article", "tile rk");
      const head = el("div", "rk-head");
      const title = el("a", "tile-title", j.title || "Untitled job");
      title.href = safeUrl(j.apply_url || j.url);
      title.target = "_blank";
      title.rel = "noopener noreferrer";
      head.appendChild(title);
      head.appendChild(el("span", "chip " + kcls, kind));
      card.appendChild(head);
      const facts = el("div", "facts");
      facts.appendChild(el("b", "company", j.company || "Unknown company"));
      [j.location, sourceLabel(j.source), j.posted ? "Posted " + fmtDay(j.posted) : "", "Left out " + fmtTime(j.rejected_at)]
        .filter(Boolean).forEach(t => facts.appendChild(el("span", "", t)));
      card.appendChild(facts);
      const why = el("p", "reason");
      why.appendChild(document.createTextNode(j.reason || ""));
      card.appendChild(why);
      if(j.description){
        const details = el("details", "more");
        details.appendChild(el("summary", "", "Description"));
        details.appendChild(el("div", "ad-text", j.description));
        card.appendChild(details);
      }
      list.appendChild(card);
    });
    $("review-more").hidden = relevanceReviewRows.length >= relevanceReviewTotal;
  } catch(e){
    toast("Could not load filter review: " + e.message, true);
  }
}
$("review-more").onclick = () => loadRelevanceReview(false);
$("review-q").oninput = (e) => {
  clearTimeout(relevanceReviewTimer);
  relevanceReviewTimer = setTimeout(() => {
    relevanceReviewQuery = e.target.value.trim();
    loadRelevanceReview(true);
  }, 250);
};
$("review-export").onclick = () => {
  const params = new URLSearchParams({q: relevanceReviewQuery});
  location.href = "/api/filter-rejected.csv?" + params;
};

/* ================================================================ AGE: how fresh a job is */
function localYMD(d){
  const pad = n => String(n).padStart(2, "0");
  return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
}
// When a job was posted (no posting date: first found). Many sources give only a day: timed = false.
function postedAt(j){
  const p = j.posted || j.first_seen || "";
  const timed = /\d[T ]\d/.test(p);
  const at = timed ? new Date(p.replace(" ", "T") + (/Z$|[+-]\d\d:?\d\d$/.test(p) ? "" : "Z"))
                   : new Date(+p.slice(0, 4), +p.slice(5, 7) - 1, +p.slice(8, 10));
  return !p || isNaN(at) ? null : {at, timed, found: !j.posted};
}
function daysAgo(at, now=new Date()){  // calendar days: yesterday evening is 1, however few hours ago
  const day = d => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  return Math.max(0, Math.round((day(now) - day(at)) / 86400000));
}
const AGE_GROUPS = ["Today", "Yesterday", "Last 7 days", "Last 14 days", "Older"];
// {big: "3 h", small: "14:05", heat: "now" | "warm" | "mild" | "cold", group: index in AGE_GROUPS, title}
function age(j, now=new Date()){
  const p = postedAt(j);
  if(!p) return {big: "?", small: "no date", heat: "cold", group: 4, title: "No posting date"};
  const mins = Math.max(0, Math.round((now - p.at) / 60000)), days = daysAgo(p.at, now);
  const recent = p.timed && mins < 24 * 60;
  const date = p.at.toLocaleDateString([], {day: "numeric", month: "short"});
  const clock = p.at.toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
  return {
    big: recent ? (mins < 60 ? `${mins} min` : `${Math.floor(mins / 60)} h`) : days === 0 ? "Today"
      : days < 100 ? `${days} day${days === 1 ? "" : "s"}` : `${Math.round(days / 30)} mo`,
    small: p.found ? "found" : recent ? clock : date,
    heat: recent || days === 0 ? "now" : days <= 3 ? "warm" : days <= 7 ? "mild" : "cold",
    group: days === 0 ? 0 : days === 1 ? 1 : days < 7 ? 2 : days < 14 ? 3 : 4,
    title: (p.found ? "First found " : "Posted ") + p.at.toLocaleDateString([], {dateStyle: "full"}) + (p.timed ? ", " + clock : "")
  };
}
function ageBlock(j){
  const a = age(j), b = el("div", "age " + a.heat);
  b.title = a.title;
  b.appendChild(el("b", "", a.big));
  b.appendChild(el("span", "", a.small));
  return b;
}

/* ================================================================ JOB TILE */
const ICON = {
  pass: '<path d="M18 6 6 18M6 6l12 12"/>',
};
function iconBtn(icon, label, onclick){
  const b = el("button", "btn icon quiet");
  b.innerHTML = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[icon]}</svg>`;
  b.title = label;
  b.setAttribute("aria-label", label);
  b.onclick = onclick;
  return b;
}
// The status moves offered from each status, [new status, button]: beside Open posting on the tile, and in the side panel.
const RESET = ["new", "Back to review"];
const NEXT_STATUS = {
  new: [["interested", "Save"], ["applied", "Mark applied"], ["rejected", "Not a fit"]],
  interested: [["applied", "Mark applied"], ["rejected", "Not a fit"], RESET],
  applied: [["interview", "Interview"], ["rejected", "Rejected"], ["new", "Not applied"]],
  interview: [["offer", "Offer received"], ["rejected", "Rejected"], ["applied", "Back to applied"]],
  offer: [["interview", "Back to interview"]],
  rejected: [RESET],
};
const moveButtons = (j, cls) => (NEXT_STATUS[j.status] || NEXT_STATUS.new).map(([status, label]) => {
  const b = el("button", cls, label);
  b.onclick = () => setStatus([j.id], status);
  return b;
});
const STATUS_CHIP = {interested: "primary", applied: "info", interview: "teal", offer: "offer", rejected: "muted"};
const jobTitle = j => j.title || (String(j.sources || "").includes("email") ? "Role not named in the email" : "Untitled job");
const hasApplied = j => j.applied_at != null || ["applied", "interview", "offer"].includes(j.status);  // "": day unknown
const statusName = j => j.status === "rejected" && j.applied_at == null ? "Not a fit" : labelOf("status", j.status);

// Chips are for exceptions only: what would stop you, and the status where a list mixes them
function jobChips(j, all=false){
  const chips = [];
  if(j.status !== "new" && (all || jobStatus === "all")) chips.push([statusName(j), STATUS_CHIP[j.status]]);
  if(j.closed) chips.push(["Listing closed", "bad"]);
  if(j.ai_german === "required" || (!j.ai_german && j.english_ok === 0)) chips.push(["German required", "bad"]);
  else if(j.ai_german === "nice") chips.push(["German a plus", "warn"]);
  else if(!j.ai_german && j.english_ok == null) chips.push(["Language unclear", "warn"]);
  else if(all || fget("english") !== "ok") chips.push(["English OK", "good"]);
  if(j.ai_qa === "no") chips.push(["Not QA", "bad"]);
  if(j.ai_qa === "unclear") chips.push(["Maybe not QA", "warn"]);
  if(j.visa) chips.push(["Visa / relocation", "good"]);
  return chips.map(([text, cls]) => el("span", "chip " + (cls || ""), text));
}
// company, place and the facts that matter, as separate words with space between them
function jobFacts(j){
  const box = el("div", "facts");
  const c = el("b", "company", j.company || "Unknown company");
  if(j.top_company){
    const star = el("span", "star", " ★");
    star.title = "Top company: on companies/top.yaml or rated large by AI";
    c.appendChild(star);
  }
  box.appendChild(c);
  [j.location, j.remote && j.remote !== "unknown" ? labelOf("remote", j.remote) : "",
   j.seniority && j.seniority !== "unspecified" ? labelOf("seniority", j.seniority) : "",
   j.applicants_level === "few" ? "Few applicants" : j.applicants].filter(Boolean)
    .forEach(t => box.appendChild(el("span", t === "Few applicants" ? "few" : j.applicants_level === "many" && t === j.applicants ? "many" : "", t)));
  return box;
}
function fitNumber(j){  // one number: the AI's fit, or the rules' score until the AI has read the job
  const ai = j.ai_fit != null, v = ai ? j.ai_fit : Math.round(j.score);
  const f = el("div", "fit" + (v >= 70 ? " hi" : v < 40 ? " lo" : ""));
  f.title = ai ? "How well the job fits you, 0-100, rated by AI" : "Score from your settings, 0-100. AI has not read this job yet";
  f.appendChild(el("b", "", String(v)));
  f.appendChild(el("span", "", ai ? "fit" : "score"));
  return f;
}
function openPostingLink(j){
  const a = el("a", "btn outline", "Open posting");
  a.href = safeUrl(j.link);
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}

function jobTile(j){
  const t = el("article", "tile job" + (j.closed || j.status === "rejected" ? " dim" : ""));
  t.dataset.jobCardId = j.id;
  t.classList.toggle("open", !!panelJob && panelJob.id === j.id);
  t.classList.toggle("selected", selected.has(j.id));
  t.onclick = e => { if(!e.target.closest("button, a, input, label") && !String(getSelection())) openJob(j); };
  if(selecting){
    const cb = el("input", "job-cb");
    cb.type = "checkbox";
    cb.checked = selected.has(j.id);
    cb.setAttribute("aria-label", "Select " + j.title);
    cb.onchange = () => {
      cb.checked ? selected.add(j.id) : selected.delete(j.id);
      t.classList.toggle("selected", cb.checked);
      bulkbar();
    };
    t.appendChild(cb);
  }
  t.appendChild(ageBlock(j));

  const mid = el("div", "tile-main");
  const title = el("button", "tile-title", jobTitle(j));
  title.onclick = () => openJob(j);
  mid.appendChild(title);
  mid.appendChild(jobFacts(j));
  const chips = jobChips(j);
  if(chips.length){
    const row = el("div", "chips-row");
    row.append(...chips);
    mid.appendChild(row);
  }
  if(j.ai_reason) mid.appendChild(el("p", "reason", j.ai_reason));
  t.appendChild(mid);
  t.appendChild(fitNumber(j));

  const act = el("div", "tile-actions");
  act.append(generateButton(j), openPostingLink(j), ...moveButtons(j, "btn"));
  t.appendChild(act);
  t.appendChild(progressSlot(j));
  return t;
}

function renderJobs(){
  const L = $("jlist"), top = $("main").scrollTop;
  L.innerHTML = "";
  bulkbar();
  if(!shown.length){
    const e = el("div", "empty-state");
    const filtered = !$("f-active").hidden;
    e.appendChild(el("p", "", filtered ? "No jobs match these filters."
      : jobStatus === "new" ? "Nothing left to review. New jobs arrive every 2 hours."
      : jobStatus === "interested" ? "No saved jobs. Save a job to come back to it later." : "No jobs here."));
    if(filtered){
      const b = el("button", "btn", "Clear filters");
      b.onclick = resetFilters;
      e.appendChild(b);
    }
    L.appendChild(e);
    return;
  }
  let group = -1;
  shown.forEach(j => {
    const g = F.sort === "newest" ? age(j).group : -1;
    if(g > group){  // only onwards: a date without a time can sort next to the neighbouring day
      group = g;
      L.appendChild(el("h2", "day", AGE_GROUPS[g]));
    }
    L.appendChild(jobTile(j));
  });
  $("main").scrollTop = top;
}

/* ================================================================ APPLICATION RUNS (Generate application, Resume) */
// job id -> its last run as the server tells it: `state` (flow.run_state: working, waiting, ready, ask, sent, failed,
// stopped, done; or queued), running, window, stage, ready, message ... plus `busy` = the text while this page waits for
// the server. The job list and the side panel bring `run` along, so a run is still there after a reload and in a second
// tab. Runs work side by side, one per HIRETRON window (applier.browser_windows).
const appRuns = new Map(), appTimers = new Map();
const YOURS = ["ready", "waiting", "ask"];  // it is your turn
const inLine = n => `Waiting for a free HIRETRON window (${n === 1 ? "next" : "#" + n + " in line"})`;

function runText(run){
  if(run.busy) return run.busy;
  const text = {
    queued: () => inLine(run.queued),
    working: () => (run.stage || "Reading the job ad") + "…",
    waiting: () => "Your turn: the application form is not open yet",
    ready: () => run.running ? "Application filled. Check it, then move on or submit it yourself" : run.ready.message,
    ask: () => run.later ? "Waiting until you have sent it" : "Did you send this application?",
    sent: () => "Sent: marked as applied",
    failed: () => run.message || "It stopped before it was done",
    stopped: () => "Stopped",
    done: () => run.ready ? run.ready.message : "CV and cover letter ready",
  }[run.state]();
  return run.running && run.window ? `Window ${run.window}: ${text}` : text;
}
function runTime(started){
  const s = Math.max(0, Math.floor((Date.now() - new Date(started)) / 1000)), m = Math.floor(s / 60);
  return m > 59 ? `${Math.floor(m / 60)} h ${m % 60} min` : m ? `${m} min ${String(s % 60).padStart(2, "0")} s` : `${s} s`;
}
setInterval(() => document.querySelectorAll("[data-run-started]").forEach(e => {
  e.textContent = runTime(e.dataset.runStarted);
}), 1000);

function setRun(j, run){
  if(run) appRuns.set(j.id, run); else appRuns.delete(j.id);
  document.querySelectorAll(`[data-job-card-id="${j.id}"]`).forEach(card => {  // its tile and the side panel
    const generate = card.querySelector(".ai-app-btn"), resume = card.querySelector(".ai-app-resume-btn");
    if(generate) labelGenerate(generate, run);
    if(resume) labelResume(resume, run);
    card.querySelector(".ai-app-progress-slot")?.replaceChildren(...runNote(j));
    card.querySelector(".fill-report-slot")?.replaceChildren(...runReport(j));
  });
}
// The run that came along with a job (list, panel). What this page is doing with it right now knows better.
function takeRun(j){
  const cur = appRuns.get(j.id);
  if(appTimers.has(j.id) || (cur && cur.busy)) return;
  if(j.run) appRuns.set(j.id, j.run);
  else if(cur && !["sent", "stopped"].includes(cur.state)) appRuns.delete(j.id);
  if(j.run && j.run.running) followRun(j);
}
// Ask the server every 2 seconds until the run has ended; a dashboard that restarts meanwhile takes the run over
function followRun(j){
  clearInterval(appTimers.get(j.id));
  appTimers.set(j.id, setInterval(async () => {
    let run;
    try { run = await api("/api/job/generate/status?id=" + j.id); } catch(e){ return; }
    const cur = appRuns.get(j.id) || {};
    if(cur.busy || !appTimers.has(j.id)) return;
    if(!run.running) unfollowRun(j);
    if(!run.found) return setRun(j, null);
    if(cur.later && cur.ask === run.ask) run.later = true;  // "Not yet" holds until the form is gone again
    if(JSON.stringify(run) === JSON.stringify(cur)) return;
    setRun(j, run);
    if(run.state === "sent"){
      toast("Submitted: the job is marked as applied");
      statusChanged([j.id], "applied");
    } else if(run.state === "failed") toast(run.message, true);
    else if(run.ready && JSON.stringify(run.ready) !== JSON.stringify(cur.ready)) toast(run.ready.message);
  }, 2000));
}
function unfollowRun(j){
  clearInterval(appTimers.get(j.id));
  appTimers.delete(j.id);
}

// Generate application, or Resume: Claude fills what is missing on the page open in the HIRETRON window (no new CV)
async function startApplication(j, resume=false){
  unfollowRun(j);
  setRun(j, {busy: "Starting…"});
  openJob(j);  // its progress and what is left for you show there
  try {
    const body = resume ? {resume: true}  // else the stored ad; HIRETRON reads the full one from the job page
      : {description: String((await api("/api/job?id=" + j.id)).description || "").trim()};
    runStarted(j, await api("/api/job/generate", {id: j.id, ...body}), resume ? "Filling the open page" : "");
  } catch(e){
    const run = await api("/api/job/generate/status?id=" + j.id).catch(() => null);
    if(run && run.running){  // started in another tab
      setRun(j, run);
      followRun(j);
    } else setRun(j, {state: "failed", message: e.message, resume});
    toast(e.message, true);
  }
}
function runStarted(j, answer, stage=""){
  setRun(j, {running: true, state: answer.queued ? "queued" : "working", queued: answer.queued, window: answer.window,
             stage, started: new Date().toISOString()});
  followRun(j);
}
async function stopApplication(j){
  const run = appRuns.get(j.id);
  unfollowRun(j);
  setRun(j, {...run, busy: "Stopping…"});
  try {
    const answer = await api("/api/job/generate/cancel", {id: j.id});
    setRun(j, answer.cancelled ? {state: "stopped"} : await api("/api/job/generate/status?id=" + j.id));
  } catch(e){
    setRun(j, run);
    followRun(j);
    toast("Could not stop it: " + e.message, true);
  }
}
async function sentIt(j){
  try {
    const {before} = await api("/api/job/sent", {id: j.id});
    unfollowRun(j);
    setRun(j, null);
    undoToast("Marked as applied", before);
    statusChanged([j.id], "applied");
  } catch(e){ toast(e.message, true); }
}
async function dismissRun(j){
  setRun(j, null);
  await api("/api/job/run/dismiss", {id: j.id}).catch(e => toast(e.message, true));
}

// Generate application on a tile or in the side panel. While a run works the same button stops it.
function labelGenerate(btn, run){
  btn.textContent = !run || !(run.busy || run.running) ? "Generate application" : run.busy
    || (run.state === "queued" ? "Leave the line" : YOURS.includes(run.state) ? "Stop waiting for Submit" : "Stop generating");
  btn.disabled = !!(run && run.busy);
}
function generateButton(j){
  // orange only while there is something to apply to
  const b = el("button", `btn ${hasApplied(j) ? "outline" : "primary"} ai-app-btn`);
  labelGenerate(b, appRuns.get(j.id));
  b.onclick = () => (appRuns.get(j.id) || {}).running ? stopApplication(j) : startApplication(j);
  return b;
}
// Resume: shown once the job has an application; a run that only waits for you makes room for it
function labelResume(btn, run){
  btn.hidden = !(btn.dataset.hasApp || run);
  btn.disabled = !!run && !!(run.busy || (run.running && !YOURS.includes(run.state)));
}
function resumeButton(j){
  const b = el("button", "btn ai-app-resume-btn", "Resume");
  b.title = "Claude checks the page open in the HIRETRON window and fills what is missing there (no new CV) and on the "
    + "next pages, then waits for your Submit. It never sends the application";
  b.dataset.hasApp = j.has_application ? "1" : "";
  b.onclick = () => startApplication(j, true);
  labelResume(b, appRuns.get(j.id));
  return b;
}

// What the run is doing or asking, with its answers: [] or [element]
function runNote(j){
  const run = appRuns.get(j.id);
  if(!run) return [];
  const yours = !run.busy && YOURS.includes(run.state), works = run.busy || (run.running && !yours);
  const box = el("div", "ai-app-progress " + (works ? "is-working" : yours ? "is-yours" : "is-" + run.state));
  const head = el("div", "ai-app-progress-head"), meta = el("span", "ai-app-progress-meta");
  head.append(el("span", "", runText(run)), meta);
  box.appendChild(head);
  if(run.running && run.started && !run.busy){
    const time = el("span", "", runTime(run.started));
    time.dataset.runStarted = run.started;
    meta.appendChild(time);
  }
  if(!run.running && !run.busy){
    const x = el("button", "ai-app-progress-dismiss", "×");
    x.setAttribute("aria-label", x.title = "Dismiss");
    x.onclick = () => dismissRun(j);
    meta.appendChild(x);
  }
  if(works){
    const track = el("div", "ai-app-progress-track");
    track.appendChild(el("div", "ai-app-progress-bar"));
    box.appendChild(track);
  }
  const answers = run.busy ? [] : yours && run.state === "ask" && !run.later ? [
    ["Yes, I sent it", () => sentIt(j), "primary"],
    run.running ? ["Not yet", () => setRun(j, {...run, later: true})] : ["No, resume it", () => startApplication(j, true)],
  ] : yours ? [["I sent it", () => sentIt(j)]]
    : run.state === "failed" ? [["Try again", () => startApplication(j, !!run.resume)]] : [];
  if(answers.length){
    const row = el("div", "ai-app-answers");
    answers.forEach(([label, act, cls]) => {
      const b = el("button", "btn sm " + (cls || ""), label);
      b.onclick = act;
      row.appendChild(b);
    });
    box.appendChild(row);
  }
  return [box];
}
function progressSlot(j){
  const slot = el("div", "ai-app-progress-slot");
  slot.append(...runNote(j));
  return slot;
}

/* ================================================================ SIDE PANEL: the open job */
// Beside the list on wide screens (then the first job opens by itself), over the page on narrow ones and in the Pipeline.
let panelJob = null, panelClosed = store.get("panelClosed", false);
const docked = () => currentView === "jobs" && window.matchMedia("(min-width: 1180px)").matches;

function markOpenTile(){
  document.querySelectorAll(".tile.open").forEach(t => t.classList.remove("open"));
  if(panelJob) document.querySelectorAll(`.tile[data-job-card-id="${panelJob.id}"]`).forEach(t => t.classList.add("open"));
}
// The list has two columns without the panel and one beside it: this job's tile stays where it is on the screen
function togglePanel(show, jobId){
  const top = () => document.querySelector(`#jlist [data-job-card-id="${jobId}"]`)?.getBoundingClientRect().top;
  const before = top();
  $("panel").hidden = !show;
  if(before !== undefined) $("main").scrollTop += top() - before;
}
function hidePanel(){
  togglePanel(false, panelJob && panelJob.id);
  panelJob = null;
  $("panel").innerHTML = "";
  markOpenTile();
}
function closePanel(){  // the user closed it: stays closed until a job is clicked
  if(docked()) store.set("panelClosed", panelClosed = true);
  hidePanel();
}
// After the list loaded: keep the open job, else open the first one (only where the panel has its own column)
function keepPanelFilled(){
  if(panelJob && shown.some(j => j.id === panelJob.id)) return markOpenTile();
  if(!docked()) return;
  if(!shown.length || panelClosed) return hidePanel();
  openJob(shown[0], true);
}
document.addEventListener("keydown", e => {
  if(e.key !== "Escape") return;
  const pop = document.querySelector("details.pop[open]");
  if(pop) pop.open = false;
  else if(!$("ma-dialog").open && !$("panel").hidden && !docked()) closePanel();
});

async function openJob(j, auto=false){
  if(!auto && panelClosed) store.set("panelClosed", panelClosed = false);
  const P = $("panel"), same = panelJob && panelJob.id === j.id;
  panelJob = j;
  togglePanel(true, j.id);
  P.dataset.jobCardId = j.id;
  markOpenTile();
  if(same && !auto && P.dataset.loaded === String(j.id)) return;
  P.dataset.loaded = "";
  try {
    const r = await api("/api/job?id=" + j.id);
    if(!panelJob || panelJob.id !== j.id) return;  // another job was opened meanwhile
    panelJob = Object.assign(j, {status: r.status, has_application: r.has_application, applied_at: r.applied_at});
    takeRun(r);
    renderPanel(r);
    P.dataset.loaded = String(j.id);
  } catch(e){
    P.innerHTML = "";
    P.append(iconBtn("pass", "Close", closePanel), el("p", "warnbox", "Could not load this job: " + e.message));
  }
}

function renderPanel(r){
  const P = $("panel");
  P.innerHTML = "";
  P.scrollTop = 0;
  const head = el("div", "panel-head");
  head.appendChild(ageBlock(r));
  const names = el("div", "tile-main");
  names.appendChild(el("h2", "", jobTitle(r)));
  names.appendChild(jobFacts(r));
  const close = iconBtn("pass", "Close", closePanel);
  head.append(names, close);
  P.appendChild(head);

  const main = el("div", "btn-row");
  main.append(generateButton(r), openPostingLink(r), resumeButton(r));
  if(r.has_application){
    const f = el("button", "btn", "Open folder");
    f.title = "The folder with the CV, cover letter and form answers";
    f.onclick = () => openFolder(r);
    main.appendChild(f);
  }
  P.appendChild(main);
  const moves = el("div", "btn-row");
  moves.append(...moveButtons(r, "btn sm"));
  P.appendChild(moves);
  P.appendChild(progressSlot(r));
  const report = el("div", "fill-report-slot");
  report.append(...runReport(r));
  P.appendChild(report);

  if(["applied", "interview", "offer"].includes(r.status)){
    const next = el("div", "panel-sec open-items");
    next.append(el("h3", "", "Next"), ...openItems(r, true));
    P.appendChild(next);
  }

  const facts = el("div", "panel-sec");
  const chips = el("div", "chips-row");
  chips.append(...jobChips(r, true));
  facts.appendChild(chips);
  if(r.ai_reason) facts.appendChild(el("p", "", (r.ai_fit != null ? `Fit ${r.ai_fit}: ` : "") + r.ai_reason));
  const src = (r.sources || "").split(",").map(s => s.trim()).filter(Boolean).map(sourceLabel);
  const lines = [
    [hasApplied(r) ? "Applied" : "", appliedDay(r)],
    ["Language", `Ad in ${labelOf("language", r.detected_language)}, German ` + (r.ai_german
      ? labelOf("ai_german", r.ai_german) + (r.german_reason ? `. Word check: ${r.german_reason}` : "")  // as the tag: the AI first
      : labelOf("german", r.german_required) + (r.german_reason ? ` (${r.german_reason})` : ""))],
    [src.length ? "Found on" : "", src.join(", ")],
    [(r.skills || []).length ? "Skills" : "", (r.skills || []).join(", ")],
  ].filter(([k, v]) => k && v);
  const dl = el("dl", "lines");
  lines.forEach(([k, v]) => { dl.append(el("dt", "", k), v instanceof Node ? v : el("dd", "", v)); });
  facts.appendChild(dl);
  P.appendChild(facts);

  const emails = mailsOf(r);
  if(emails.length){
    const sec = el("div", "panel-sec");
    sec.appendChild(el("h3", "", `Emails (${emails.length})`));
    emails.forEach(e => sec.appendChild(emailItem(e)));
    P.appendChild(sec);
  }

  P.appendChild(notesBox(r));

  const ad = el("div", "panel-sec");
  ad.appendChild(el("h3", "", "Job ad"));
  const description = String(r.description || "").trim();
  ad.appendChild(el("div", description ? "ad-text" : "muted", description || "No ad text stored. Open the posting to read it."));
  P.appendChild(ad);

  const why = el("details", "more panel-sec");
  why.appendChild(el("summary", "", `Score ${Math.round(r.score)}: how it adds up`));
  const tb = el("table", "table");
  r.breakdown.forEach(([reason, pts]) => {
    const tr = el("tr");
    tr.appendChild(el("td", "", reason));
    tr.appendChild(el("td", "num " + (pts > 0 ? "pos" : pts < 0 ? "neg" : ""), (pts > 0 ? "+" : "") + pts));
    tb.appendChild(tr);
  });
  why.appendChild(tb);
  if(Math.abs(r.rescored - r.score) > 0.05) why.appendChild(el("p", "warnbox",
    `With the current settings this job scores ${r.rescored}. Settings, Scoring, "Rescore all jobs now" updates it.`));
  const lab = el("button", "btn sm", "Open in scoring lab");
  lab.onclick = () => {
    $("lab-title").value = r.title;
    $("lab-desc").value = r.description;
    $("lab-remote").value = ["remote", "hybrid"].includes(r.remote) ? r.remote : "";
    switchView("settings");
    SETTINGS.show("ranking");
  };
  why.appendChild(lab);
  P.appendChild(why);
}

// The day you applied, to correct: HIRETRON does not see what you send outside it
function appliedDay(r){
  const dd = el("dd", "", r.applied_at ? fmtApplied(r.applied_at) : "Date unknown");
  const edit = el("button", "link", r.applied_at ? "Change" : "Set date");
  edit.onclick = () => {
    const day = el("input"), save = el("button", "btn sm", "Save date");
    day.type = "date";
    day.max = localYMD(new Date());
    day.value = r.applied_at ? localYMD(appliedOn(r.applied_at)) : "";
    day.setAttribute("aria-label", "Day you applied");
    save.onclick = () => change("/api/applied-date", {id: r.id, date: day.value}, day.value ? "Date saved" : "Date removed");
    day.onkeydown = e => { if(e.key === "Enter") save.click(); };
    dd.replaceChildren(day, save);
    dd.className = "day-edit";
    day.focus();
  };
  dd.append(" ", edit);
  return dd;
}
function refreshPanel(id){
  if(!panelJob || panelJob.id !== id) return;
  $("panel").dataset.loaded = "";
  openJob(panelJob, true);
}
// After a change of its details: the panel and the card on the Pipeline page
function reloadJob(id){
  if(currentView === "pipeline") loadPipeline();
  refreshPanel(id);
}
// A change the server can undo: it answers `before`
async function change(path, body, text){
  try {
    const {before} = await api(path, body);
    undoToast(text, before);
    before.forEach(b => reloadJob(b.id));
  } catch(e){ toast(e.message, true); }
}

function notesBox(r){
  const sec = el("div", "panel-sec");
  sec.appendChild(el("h3", "", "Notes"));
  const nt = el("textarea"), saved = el("div", "muted small", "");
  nt.rows = 2;
  nt.value = r.notes || "";
  nt.placeholder = "Interview notes, contact person, follow-up date…";
  nt.setAttribute("aria-label", "Notes");
  nt.oninput = () => {
    saved.textContent = "Saving…";
    clearTimeout(nt.timer);
    nt.timer = setTimeout(async () => {
      try {
        await api("/api/notes", {id: r.id, notes: nt.value});
        saved.textContent = "Saved";
      } catch(e){
        saved.textContent = "Not saved: " + e.message + " (keep typing to retry)";
        toast("Could not save notes: " + e.message, true);
      }
    }, 500);
  };
  sec.append(nt, saved);
  return sec;
}

/* ================================================================ HIRETRON BROWSER (Claude applier part 2) */
const FILL_SOURCE = {profile: "your profile", saved: "saved answer", file: "file", claude: "Claude: check it"};
const LEFT_REASON = {sensitive: "personal question: answer it yourself", consent: "consent: tick it yourself",
  choice: "choice: pick it yourself", "no answer": "no answer", file: "other file: upload it yourself",
  "could not fill": "could not fill"};

// What HIRETRON filled on the page and what it left for you: [] or [element]
function runReport(j){
  const r = (appRuns.get(j.id) || {}).ready;
  if(!r) return [];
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
  const folder = el("button", "btn sm", "Open folder");
  folder.onclick = () => openFolder(j);
  box.appendChild(folder);
  return [box];
}

async function openFolder(j){
  try {
    const r = await api("/api/application/open-folder", {id: j.id});
    toast("Opened " + r.opened);
  } catch(e){ toast(e.message === "no application for this job" ? "No CV yet: generate one first" : e.message, true); }
}

/* ================================================================ STATUS CHANGES */
// A message with Undo: `before` = the server's answer to the change (/api/status puts it back)
function undoToast(text, before){
  toast(text, false, {label: "Undo", run: async () => {
    try {
      await api("/api/status", {restore: before});
      if(currentView === "pipeline") loadPipeline(); else loadJobs(true);
      before.forEach(b => refreshPanel(b.id));
    } catch(e){ toast(e.message, true); }
  }});
}
async function setStatus(ids, s){
  let before;
  try {
    before = (await api("/api/status", {ids, status: s})).before;
  } catch(e){
    return toast(e.message, true);
  }
  const what = {interested: "Saved", applied: "Marked as applied", new: "Back in To review", interview: "Moved to Interview",
                offer: "Moved to Offer", rejected: currentView === "pipeline" ? "Moved to Rejected" : "Moved to Not a fit"}[s];
  undoToast(ids.length > 1 ? `${what}: ${ids.length} jobs` : what, before);
  statusChanged(ids, s);
}

// Jobs moved to status s (by a button, or an application that was sent): they leave the list in place and the next job
// opens, so you keep your spot.
function statusChanged(ids, s){
  if(panelJob && ids.includes(panelJob.id)) $("panel").dataset.loaded = "";
  if(currentView === "pipeline"){
    loadPipeline();
    if(panelJob && ids.includes(panelJob.id)) openJob(panelJob, true);
    return;
  }
  if(currentView !== "jobs") return;
  shown.filter(j => ids.includes(j.id)).forEach(j => { j.status = s; if(["new", "interested"].includes(s)) j.applied_at = null; });
  ids.forEach(id => selected.delete(id));
  const stays = j => !ids.includes(j.id) || jobStatus === "all" || LISTS[jobStatus].status === s;
  const at = panelJob ? shown.findIndex(j => j.id === panelJob.id) : -1;
  const next = panelJob && at >= 0 && !stays(shown[at]) ? shown.slice(at).find(stays) || shown.slice(0, at).reverse().find(stays) : null;
  const leaves = at >= 0 && !stays(shown[at]);
  shown = shown.filter(stays);
  if(leaves && docked() && next) openJob(next, true);
  else if(leaves) hidePanel();
  else if(panelJob && ids.includes(panelJob.id)) openJob(panelJob, true);
  renderJobs();
  api("/api/jobs?" + params({limit: 1})).then(d => {
    jobsTotal = d.total;
    renderTabs(d.counts);
    renderCount();
    if(shown.length < 10 && shown.length < jobsTotal) loadJobs(false);
  }).catch(() => {});
}

function setSelecting(on){
  selecting = on;
  if(!on) selected.clear();
  $("bulk").hidden = !on;
  $("sel-toggle").textContent = on ? "Stop selecting" : "Select several jobs";
}
function bulkbar(){
  $("bulk-n").textContent = selected.size + " selected";
  document.querySelectorAll("[data-bulk]").forEach(b => { b.disabled = !selected.size; });
  $("selall").checked = shown.length > 0 && shown.every(j => selected.has(j.id));
}
document.querySelectorAll("[data-bulk]").forEach(b => { b.onclick = () => setStatus([...selected], b.dataset.bulk); });
$("sel-toggle").onclick = () => { setSelecting(!selecting); renderJobs(); };
$("bulk-clear").onclick = () => { setSelecting(false); renderJobs(); };
$("selall").onchange = e => {
  shown.forEach(j => e.target.checked ? selected.add(j.id) : selected.delete(j.id));
  renderJobs();
};

/* ================================================================ PIPELINE (RUN) */
let seq = 0, polling = null, wasRunning = false;
// How far back a run looks. A choice applies to the next run only, then it is Auto again.
const RUN_SIZES = [["auto", "Since the last fetch"], ["6h", "Last 6 hours"], ["1d", "Last 24 hours"], ["3d", "Last 3 days"],
                   ["7d", "Last 7 days"], ["15d", "Last 15 days"]];
let runSize = "auto";
function renderRunSize(){ $("run-size").value = runSize; }
RUN_SIZES.forEach(([v, label]) => {
  const o = el("option", "", label);
  o.value = v;
  $("run-size").appendChild(o);
});
$("run-size").onchange = e => { runSize = e.target.value; };
renderRunSize();

// Run option switches (o-<key>), remembered between visits. Rescoring stored jobs lives in Settings > Ranking.
const RUN_OPTIONS = ["force", "dry_run", "backfill"];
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

// The server also starts runs on its own (dashboard.auto_run_hours) and merges the cloud run's new jobs
// (CloudSync, every sync.check_minutes). Check now and then so those show up live and the job list refreshes,
// without a page reload.
let lastFinished = null, lastSyncMerged = null;
const pageLoadedAt = Date.now();
setInterval(async () => {
  if(polling) return;
  try {
    const s = await api("/api/run?after=" + seq);
    const merged = (s.sync || {}).merged || null;  // when the last merge brought new or updated jobs
    if(merged && merged !== lastSyncMerged && new Date(merged).getTime() > pageLoadedAt){
      if(s.sync.new) toast(`${s.sync.new} new job${s.sync.new === 1 ? "" : "s"} from the cloud`);
      if(currentView === "jobs") loadJobs(true);
      refreshRank();  // the AI ranking starts right after a merge
    }
    lastSyncMerged = merged;
    renderCloudLate(s.sync);
    if(s.running){
      renderRun(s);
      poll();
    } else if(s.finished && s.finished !== lastFinished){
      wasRunning = true;  // finished between two checks: refresh history and jobs like after a watched run
      renderRun(s);
    }
  } catch(e){}
}, 20000);

// The cloud saves new jobs every 2 hours. When its runs fail, the list only looks quiet: say so on the Jobs page.
function renderCloudLate(sync){
  const box = $("cloud-late");
  box.hidden = !(sync && sync.late);
  box.innerHTML = "";
  if(box.hidden) return;
  box.appendChild(el("span", "", `The cloud has saved no new jobs since ${fmtTime(sync.saved)}. Its runs on GitHub seem to fail. “Run now” fetches jobs on this PC.`));
  if(!sync.page) return;
  const a = el("a", "btn", "Open GitHub");
  a.href = safeUrl(sync.page);
  a.target = "_blank";
  a.rel = "noopener";
  box.appendChild(a);
}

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
      const b = el("button", "btn sm", "Show new jobs");
      b.onclick = () => {
        F.last_run = true;
        store.set("filters2", F);
        openList("all");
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
    if(currentView === "activity" && ACTIVITY.current === "stats") loadStats();
  }
  wasRunning = s.running;
  lastFinished = s.finished;
}

// A dry run saves nothing, so its results exist only in the run state: the server sends its top jobs as
// result.preview and they are listed in the Dry Run Preview card (hidden for normal runs).
function renderDryPreview(s){
  const preview = s.result && s.options && s.options.dry_run ? (s.result.preview || []) : null;
  $("dry-card").hidden = !preview;
  const L = $("dry-list");
  L.innerHTML = "";
  if(!preview) return;
  if(!preview.length){
    L.appendChild(el("div", "card-desc", "No new jobs passed the filters."));
    return;
  }
  const t = el("table", "table");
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
    ["Started", "New", "Fetched", "Problems"].forEach((h, i) => hr.appendChild(el("th", i === 1 || i === 2 ? "num" : "", h)));
    T.appendChild(hr);
    d.runs.forEach(r => {
      const tr = el("tr");
      // the usual run (every source, since the last fetch) needs no words; anything else is said under the time
      const special = [r.dry_run ? "dry run" : "", r.size && r.size !== "auto" ? (RUN_SIZES.find(x => x[0] === r.size) || [0, r.size])[1] : "",
        r.sources && r.sources !== "all" ? r.sources.split(",").map(sourceLabel).join(", ") : ""].filter(Boolean).join(", ");
      const when = el("td", "nowrap", fmtTime(r.started));
      if(special) when.appendChild(el("div", "muted small", special));
      tr.appendChild(when);
      tr.appendChild(el("td", "num" + (r.new ? " pos" : ""), String(r.new)));
      tr.appendChild(el("td", "num", String(r.fetched)));
      tr.appendChild(el("td", "neg", r.errors || ""));
      T.appendChild(tr);
    });
  } catch(e){}
}

/* ================================================================ LANGUAGE LAB ================================================================ */
async function labRun(){
  if(currentView !== "settings" || SETTINGS.current !== "ranking" || !CFG) return;  // the lab lives in Scoring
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

    const tb = el("table", "table");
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
    const t = el("table", "table");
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
    const t = el("table", "table");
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
      ["Saved", g(d.by_status, "interested")],
      ["Applied", g(d.by_status, "applied")],
      ["Interviews", g(d.by_status, "interview")],
      ["Last run", d.last_run_ts ? fmtWhen(d.last_run_ts) : "Never"]
    ].forEach(([k, v]) => {
      const c = el("div", "tile stat");
      c.appendChild(el("span", "", k));
      c.appendChild(el("b", "", typeof v === "number" ? v.toLocaleString() : v));
      K.appendChild(c);
    });

    const W = $("stat-warn");
    W.innerHTML = "";
    if(d.no_description){
      const w = el("div", "warnbox row");
      w.appendChild(el("span", "", `${d.no_description} Bundesagentur jobs have no description yet.`));
      const b = el("button", "btn sm", "Fetch descriptions");
      b.onclick = () => {
        switchView("activity");
        ACTIVITY.show("runs");
        startRun({backfill_only: true});
      };
      w.appendChild(b);
      W.appendChild(w);
    }

    bars("b-source", d.by_source, r => `${sourceLabel(r.k)} (avg ${Math.round(r.avg)})`);
    bars("b-lang", d.by_language);
    bars("b-remote", d.by_remote, r => labelOf("remote", r.k));
    bars("b-score", d.score_buckets, r => `${r.k}–${r.k + 9}`);
    bars("b-skills", d.top_skills);
    bars("b-day", d.per_day.slice(0, 14), r => fmtDay(r.k + "T12:00:00"));
    topSkills = d.top_skills.map(x => x.k);
    renderSkillFilter();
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
  await loadConfig().catch(e => toast(e.message, true));
  filtersToUI();
  switchView(currentView);
  api("/api/stats").then(d => {
    topSkills = d.top_skills.map(x => x.k);
    renderSkillFilter();
  }).catch(() => {});
  const s = await api("/api/run").catch(() => null);
  if(s){
    seq = 0;
    renderRun(s);
    renderCloudLate(s.sync);
    if(s.running) poll();
  }
})();

/* ================================================================ AI RANKING */
// Status of the background ranking (/api/rank): button "Rank with AI (N)", progress while it runs, reload when done.
let rankRunning = false, rankTimer = null;
async function refreshRank(){
  clearTimeout(rankTimer);
  let s = null;
  try { s = await api("/api/rank"); } catch(e){}
  const btn = $("rank-btn"), st = $("rank-status");
  if(s && s.enabled){
    btn.hidden = !(s.running || s.pending > 0);
    btn.textContent = s.running ? "Stop ranking" : `Rank with AI (${s.pending})`;
    st.textContent = s.running ? (s.message || "Ranking…") : (s.error ? "AI ranking: " + s.error : "");
    st.classList.toggle("is-error", !s.running && !!s.error);
    if(rankRunning && !s.running && currentView === "jobs") loadJobs(true);
    rankRunning = s.running;
  } else {
    btn.hidden = true;
    st.textContent = "";
  }
  rankTimer = setTimeout(refreshRank, rankRunning ? 4000 : 20000);
}
$("rank-btn").onclick = async () => {
  try {
    await api(rankRunning ? "/api/rank/stop" : "/api/rank", {});
  } catch(e){ $("rank-status").textContent = e.message; }
  setTimeout(refreshRank, 300);
};
refreshRank();

/* ================================================================ ADD JOB LINK (manual apply) */
// A job link from anywhere: the server reads the page in the HIRETRON browser, adds the job (Saved) and starts
// Generate application. It answers {need: [...]} when the page lacks the ad text or the title / company: only those
// fields are shown, and the next click sends them along. Jobs added this way: More filters, Source, Manual.
let maNeed = [];
function maReset(){
  maNeed = [];
  $("ma-extra").hidden = true;
  ["title", "company", "description"].forEach(k => { $("ma-" + k).value = ""; });
  $("ma-go").textContent = "Generate application";
}
async function manualApply(){
  const url = $("ma-url").value.trim();
  if(!url) return toast("Paste the job's link first", true);
  const body = {url};
  ["title", "company", "description"].forEach(k => {  // empty unless the server asked (or suggested) them
    const v = $("ma-" + k).value.trim();
    if(v) body[k] = v;
  });
  const btn = $("ma-go");
  btn.disabled = true;
  btn.textContent = "Reading the page…";
  try {
    const r = await api("/api/job/manual", body);
    if(r.need){
      maNeed = r.need;
      $("ma-reason").textContent = r.reason;
      if(!$("ma-title").value) $("ma-title").value = r.title || "";
      if(!$("ma-company").value) $("ma-company").value = r.company || "";
      ["title", "company", "description"].forEach(k => { $("ma-" + k + "-row").hidden = !r.need.includes(k); });
      $("ma-extra").hidden = false;
      $("ma-" + (r.need.includes("description") ? "description" : r.need[0])).focus();
      return;
    }
    maReset();
    $("ma-url").value = "";
    $("ma-dialog").close();
    runStarted({id: r.job_id}, r);
    openList("interested");
    if(currentView === "jobs") await loadJobs(true); else switchView("jobs");
    openJob(shown.find(j => j.id === r.job_id) || {id: r.job_id, status: "interested"});
  } catch(e){
    toast(e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = "Generate application";
  }
}
$("ma-open").onclick = () => { $("ma-dialog").showModal(); $("ma-url").focus(); };
$("ma-close").onclick = () => $("ma-dialog").close();
$("ma-go").onclick = manualApply;
$("ma-url").addEventListener("keydown", e => { if(e.key === "Enter") manualApply(); });
$("ma-url").addEventListener("input", () => { if(maNeed.length) maReset(); });  // another link starts over

/* ================================================================ PIPELINE (replies from Outlook) */
// /api/pipeline: the applications per stage with their emails (jobhunter/mailwatch.py reads them, read only)
const PL_COLUMNS = [["applied", "Applied"], ["interview", "Interview"], ["offer", "Offer"], ["rejected", "Rejected"]];
const MAIL_KIND = {confirmation: ["Confirmed", "good"], update: ["Update", "info"], interview: ["Interview", "teal"],
                   assessment: ["Test", "warn"], offer: ["Offer", "offer"], rejection: ["Rejected", "muted"],
                   my_reply: ["You replied", "muted"], my_application: ["You applied", "info"]};
const mailsOf = j => (j.emails || []).filter(e => e.kind !== "manual");  // manual: a date you set on the card
let plPoll = null;
const fmtDay = t => {
  const d = new Date(t);
  return !t || isNaN(d) ? (t || "") : d.toLocaleDateString([], {day: "numeric", month: "short"});
};
const fmtWhen = t => {
  const d = new Date(t);
  return isNaN(d) ? (t || "") : d.toLocaleString([], {weekday: "short", day: "numeric", month: "short",
                                                     hour: "numeric", minute: "2-digit"});
};
const daysUntil = at => Math.round((new Date(at.getFullYear(), at.getMonth(), at.getDate()) - new Date().setHours(0, 0, 0, 0)) / 86400000);
const inDays = n => n === 0 ? "today" : n === 1 ? "tomorrow" : `in ${n} days`;
// text with its web links clickable (meeting links), built without innerHTML
function linkify(text, cls){
  const box = el("div", cls);
  String(text).split(/(https?:\/\/[^\s,;]*[^\s,;.)\]])/).forEach((part, i) => {  // not the ")" around a link
    if(!part) return;
    if(i % 2){
      const a = el("a", "", part.length > 48 ? part.slice(0, 45) + "…" : part);
      a.href = safeUrl(part); a.target = "_blank"; a.rel = "noopener";
      box.appendChild(a);
    } else box.appendChild(document.createTextNode(part));
  });
  return box;
}

function mailLink(url, label, cls){
  const a = el("a", cls, label);
  a.href = safeUrl(url);
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}
// What is open for an application (mailwatch.open_items): the next interview or test, and what you still have to do.
// `edit` (side panel): the date can be changed, removed or added, for what was arranged on the phone.
function openItems(j, edit=false){
  const out = [], ev = j.next_event;
  if(ev){
    const at = new Date(ev.event_at), box = el("div", "event"), test = ev.kind === "assessment";
    box.appendChild(el("b", "", fmtWhen(ev.event_at)));
    box.appendChild(el("div", "", (test ? "Test " : "Interview ") + (at < new Date() ? "now" : inDays(daysUntil(at)))));
    const where = [ev.location, ev.contact].filter(Boolean).join(", ");
    if(where) box.appendChild(linkify(where, "small"));
    const row = el("div", "btn-row");
    if(ev.link) row.appendChild(mailLink(ev.link, test ? "Open test" : "Join call", "btn primary sm"));
    if(edit) row.append(textButton("Change date", () => box.replaceWith(dateForm(j))),
      textButton("Remove date", () => change("/api/job/date", {id: j.id, at: ""}, "Date removed")));
    if(row.children.length) box.appendChild(row);
    out.push(box);
  }
  (j.tasks || []).forEach(t => {
    const box = el("div", "task");
    box.appendChild(el("b", "", t.next_step));
    if(t.deadline){
      const day = appliedOn(t.deadline), n = daysUntil(day);
      box.appendChild(el("div", n < 0 ? "muted" : "due", n < 0 ? "Was due " + fmtDay(day) : "Due " + (n > 14 ? fmtDay(day) : inDays(n))));
    }
    const row = el("div", "btn-row");
    if(t.link) row.appendChild(mailLink(t.link, "Open link", "btn sm"));
    row.appendChild(textButton("Done", () => change("/api/job/task", {message_id: t.message_id}, "Done")));
    box.appendChild(row);
    out.push(box);
  });
  if(edit && !ev){
    const add = textButton("Add interview date", () => add.replaceWith(dateForm(j)));
    out.push(add);
  }
  return out;
}
function textButton(label, act){
  const b = el("button", "btn sm", label);
  b.onclick = act;
  return b;
}
function dateForm(j){
  const form = el("div", "date-form"), at = el("input"), link = el("input"), ev = j.next_event || {};
  at.type = "datetime-local";
  at.setAttribute("aria-label", "Day and time");
  if(ev.event_at){
    const d = new Date(ev.event_at), two = n => String(n).padStart(2, "0");
    at.value = `${localYMD(d)}T${two(d.getHours())}:${two(d.getMinutes())}`;
  }
  link.type = "url";
  link.value = ev.link || "";
  link.placeholder = "Link to join (if there is one)";
  link.setAttribute("aria-label", "Link to join");
  const save = textButton("Save", () => at.value ? change("/api/job/date", {id: j.id, at: at.value, link: link.value.trim()}, "Date saved")
    : toast("Pick a day and a time", true));
  form.append(at, link, save, textButton("Cancel", () => refreshPanel(j.id)));
  return form;
}

function renderMailStatus(m){
  const p = $("pl-mail"), btn = $("pl-check");
  let line = m.running ? (m.message || "Reading your Outlook mail…")
    : !m.enabled ? "Mail checks are off (mail.enabled in config.yaml)."
    : (m.checked ? "Mail checked " + fmtTime(m.checked) : "Mail not checked yet")
      + (m.error ? `. The last check failed (${m.error}).` + (m.next ? " Next try " + fmtTime(m.next) : "") : "");
  p.textContent = line;
  p.classList.toggle("err", !!m.error && !m.running);
  btn.disabled = !!m.running || !m.enabled;
  btn.textContent = m.running ? "Checking…" : "Check mail now";
  if(m.running && !plPoll) plPoll = setInterval(pollMail, 3000);
}
async function pollMail(){
  try {
    const m = await api("/api/mail");
    if(m.running) return renderMailStatus(m);
    clearInterval(plPoll); plPoll = null;
    if(m.error) toast("Mail check failed: " + m.error, true);
    else toast(`Mail checked: ${m.emails} new email${m.emails === 1 ? "" : "s"}, ${m.moved} card${m.moved === 1 ? "" : "s"} moved`);
    if(currentView === "pipeline") loadPipeline(); else renderMailStatus(m);
  } catch(e){
    clearInterval(plPoll); plPoll = null;
  }
}
$("pl-check").onclick = async () => {
  try {
    await api("/api/mail/check", {});
    renderMailStatus({running: true, enabled: true, message: "Reading your Outlook mail…"});
  } catch(e){
    toast(e.message, true);
  }
};

async function loadPipeline(){
  try {
    const d = await api("/api/pipeline");
    renderMailStatus(d.mail);
    renderUnmatched(d.unmatched || []);
    const board = $("pl-board");
    board.innerHTML = "";
    PL_COLUMNS.forEach(([k, label]) => {
      const jobs = d.columns[k] || [];
      if(k === "interview"){  // the next interview first, then what waits for you
        const at = j => j.next_event ? new Date(j.next_event.event_at).getTime() : (j.tasks || []).length ? 8e15 : 9e15;
        jobs.sort((a, b) => at(a) - at(b));
      }
      const col = el("div", "pl-col");
      const head = el("h2", "pl-col-head", label);
      head.appendChild(el("span", "n", String(jobs.length)));
      col.appendChild(head);
      if(!jobs.length) col.appendChild(el("p", "muted", "None yet"));
      jobs.forEach(j => col.appendChild(pipelineTile(j)));
      board.appendChild(col);
    });
    markOpenTile();
  } catch(e){
    toast(e.message, true);
  }
}

// One email: what it is, when, the subject, one line of content, a link to it (Pipeline list and side panel)
function emailItem(e, from=false){
  const item = el("div", "email");
  const head = el("div", "email-head");
  const [l, c] = MAIL_KIND[e.kind] || [e.kind, "muted"];
  head.appendChild(el("span", "chip " + c, l));
  head.appendChild(el("span", "", fmtTime(e.received)));
  if(from) head.appendChild(el("span", "", [e.company, e.sender].filter(Boolean).join(", ")));
  item.appendChild(head);
  item.appendChild(el("b", "", e.subject || "(no subject)"));
  if(e.summary) item.appendChild(el("div", "", e.summary));
  if(e.event_at) item.appendChild(el("div", "", fmtWhen(e.event_at)));
  const where = [e.location, e.contact].filter(Boolean).join(", ");
  if(where) item.appendChild(linkify(where, "muted"));
  const links = el("div", "facts");
  if(e.web_link) links.appendChild(mailLink(e.web_link, "Open in Outlook"));
  if(e.link) links.appendChild(mailLink(e.link, "Open link"));
  item.appendChild(links);
  return item;
}

// replies no application was found for (no employer named, or several applications at that employer)
function renderUnmatched(list){
  $("pl-unmatched").hidden = !list.length;
  $("pl-unmatched-sum").textContent = `${list.length} repl${list.length === 1 ? "y" : "ies"} not matched to an application`;
  const box = $("pl-unmatched-list");
  box.innerHTML = "";
  list.forEach(e => box.appendChild(emailItem(e, true)));
}

function pipelineTile(j){
  const emails = mailsOf(j);
  const card = el("article", "tile pl" + (j.status === "rejected" ? " dim" : ""));
  card.dataset.jobCardId = j.id;
  card.onclick = e => { if(!e.target.closest("button, a") && !String(getSelection())) openJob(j); };
  const title = el("button", "tile-title", j.title || "Role not named in the email");
  title.onclick = () => openJob(j);
  card.appendChild(title);
  const facts = el("div", "facts");
  facts.appendChild(el("b", "company", j.company || "Unknown company"));
  const days = j.applied_at ? daysAgo(appliedOn(j.applied_at)) : null;
  const when = el("span", "", "Applied" + (days === null ? ", date unknown" : days === 0 ? " today" : days === 1 ? " yesterday" : ` ${days} days ago`));
  if(j.applied_at) when.title = fmtApplied(j.applied_at);
  facts.appendChild(when);
  card.appendChild(facts);

  card.append(...openItems(j));
  const last = el("div", "email-head");
  if(emails.length){
    const [lbl, cls] = MAIL_KIND[emails[0].kind] || [emails[0].kind, "muted"];
    last.appendChild(el("span", "chip " + cls, lbl));
    last.appendChild(el("span", "", fmtDay(emails[0].received) + (emails.length > 1 ? `, ${emails.length} emails` : "")));
  } else last.appendChild(el("span", "chip muted", "No reply yet"));
  card.appendChild(last);
  return card;
}
