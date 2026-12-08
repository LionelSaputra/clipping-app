const $ = s => document.querySelector(s);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = s => new Date(s * 1000).toISOString().substr(11, 8);
  const parseTime = s => /^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(String(s).trim())
    ? String(s).trim().split(":").reduce((acc, p) => acc * 60 + Number(p), 0) : NaN;
  let uiLang = (() => { try { return localStorage.getItem("lang") === "en" ? "en" : "id"; } catch { return "id"; } })();
  const t = (id, en) => uiLang === "en" ? en : id;
  const EN = {
    "Utama": "Main", "Buat clip": "Create clip", "Riwayat": "History", "Pengaturan": "Settings",
    "Link livestream YouTube (yang sudah selesai)": "Finished YouTube livestream link", "Tempel": "Paste",
    "Pengaturan clip": "Clip settings", "Jumlah clip maksimal": "Max clips",
    "Durasi minimum (detik)": "Min duration (seconds)", "Durasi maksimum (detik)": "Max duration (seconds)",
    "Pilih sendiri dulu sebelum render": "Review and pick before rendering",
    "Instruksi tambahan untuk AI (opsional)": "Extra instructions for AI (optional)",
    "mis. pilih momen lucu saja, hindari bagian baca donasi": "e.g. funny moments only, skip donation reads",
    "Opsi lanjutan (crop, subtitle, sinyal AI)": "Advanced options (crop, subtitles, AI signals)",
    "Seleksi AI": "AI selection", "Skor AI minimum (0-100)": "Minimum AI score (0-100)",
    "Bahasa judul & caption": "Title & caption language", "Ikuti video": "Follow video",
    "Pakai live chat untuk mencari momen paling ramai": "Use live chat to find the busiest moments",
    "Deteksi teriakan & momen heboh dari audio": "Detect hype & loud moments from audio",
    "Editor AI: buang momen yang kurang menarik (lebih ketat)": "AI editor: drop weaker moments (stricter)",
    "Tampilan video": "Video layout", "Mode crop": "Crop mode",
    "Otomatis (pilih sesuai isi video)": "Auto (pick based on video)",
    "Gaming: facecam di atas, layar game utuh di bawah": "Gaming: facecam on top, full gameplay below",
    "Ikuti wajah": "Follow face", "Potong tengah": "Center crop", "Video utuh + latar blur": "Full video + blurred background",
    "Tampilkan teks hook di atas video": "Show hook text on top of video",
    "Teaser: buka clip dengan 1–4 detik paling heboh, lalu putar dari awal": "Teaser: open with the best 1–4s, then play from start",
    "Potong jeda hening (suara game yang keras tidak dipotong)": "Cut silent pauses (keeps loud game audio)",
    "Subtitle": "Subtitles", "Tampilkan subtitle": "Show subtitles",
    "Rapikan ejaan & tanda baca dengan AI": "Fix spelling & punctuation with AI",
    "Ukuran huruf:": "Font size:", "Warna kata yang diucapkan": "Active word color",
    "Kata per baris": "Words per line", "Posisi": "Position", "Bawah": "Bottom", "Tengah": "Middle", "Atas": "Top",
    "HURUF BESAR": "ALL CAPS", "Penyimpanan": "Storage",
    "Upload ke Google Drive (file di server langsung dihapus setelah upload)": "Upload to Google Drive (deletes server file right after)",
    "Binder tim": "Team binder", "Semua job, terbaru di atas": "All jobs, newest first",
    "Tampilan & bahasa hanya untuk browser ini. Sisanya berlaku untuk seluruh tim di server ini.": "Appearance & language apply only to this browser. Everything else applies to the whole team on this server.",
    "Tampilan": "Appearance", "Tema": "Theme", "Ikuti sistem": "Follow system", "Gelap": "Dark", "Terang": "Light",
    "Bahasa": "Language", "API Claude": "Claude API",
    "Alamat server API (kosongkan kalau memakai API resmi Anthropic)": "API base URL (leave empty for official Anthropic API)",
    "Model Claude": "Claude model",
    "Groq Whisper": "Groq Whisper",
    "Groq API key (opsional, untuk transkripsi cepat)": "Groq API key (optional, for fast transcription)",
    "Folder Google Drive (nama-remote:folder, mis. gdrive:Clipper)": "Google Drive folder (remote:folder, e.g. gdrive:Clipper)",
    "Simpan video di server (hari)": "Keep videos on server (days)",
    "Pantau channel": "Watch channels",
    'Setelah stream baru selesai, Clipper menunggu sekitar 3 jam sampai caption YouTube siap (atau ~10 menit jika Groq Whisper aktif), lalu AI memilih momen dan berhenti di "Menunggu pilihanmu". Stream lama tidak ikut diproses.':
      'After a new stream ends, Clipper waits about 3 hours for YouTube captions (or ~10 minutes if Groq Whisper is set), picks moments, and stops at "Waiting for your picks". Older streams are skipped.',
    "Channel YouTube (satu link per baris, maks 10)": "YouTube channels (one link per line, max 10)",
    "https://www.youtube.com/@namachannel": "https://www.youtube.com/@channelname",
    "Cek setiap (menit)": "Check every (minutes)",
    "Simpan untuk seluruh tim": "Save for whole team", "Hapus API key tersimpan": "Remove saved API key",
    "Hapus Groq API key": "Remove Groq API key",
    "Cookies YouTube": "YouTube Cookies",
    'Pakai ini kalau YouTube memblokir server ("Sign in to confirm you\'re not a bot"), atau untuk video member dan batas umur. Ekspor cookies.txt dari browser yang sudah login YouTube (mis. ekstensi "Get cookies.txt LOCALLY"), lalu upload di sini.':
      'Use this if YouTube blocks the server ("Sign in to confirm you\'re not a bot"), or for members-only and age-restricted videos. Export cookies.txt from a logged-in browser (e.g. "Get cookies.txt LOCALLY") and upload it here.',
    "Upload cookies.txt": "Upload cookies.txt", "Hapus cookies": "Remove cookies"
  };
  const norm = s => s.replace(/\s+/g, " ").trim();
  function applyStaticLang() {
    const skip = el => el.closest("#clips, #joblist, #review, #jobbox, #storage, #setsum, #key-hint, #groq-hint, #watch-hint, #cookie-hint, #cfg-msg, #announce, script, style");
    const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n; (n = w.nextNode());) {
      if (!n.parentElement || skip(n.parentElement)) continue;
      if (n._id === undefined) n._id = n.nodeValue;
      const k = norm(n._id);
      if (!k || !(k in EN)) continue;
      if (uiLang === "en") {
        const lead = n._id.match(/^\s*/)[0], trail = n._id.match(/\s*$/)[0];
        n.nodeValue = lead + EN[k] + trail;
      } else n.nodeValue = n._id;
    }
    document.querySelectorAll("[placeholder],[title],[aria-label]").forEach(el => {
      if (skip(el)) return;
      for (const a of ["placeholder", "title", "aria-label"]) {
        if (!el.hasAttribute(a)) continue;
        el._a ??= {};
        if (!(a in el._a)) el._a[a] = el.getAttribute(a);
        const k = norm(el._a[a]);
        if (k in EN) el.setAttribute(a, uiLang === "en" ? EN[k] : el._a[a]);
      }
    });
  }

  const fmtDate = s => s ? new Date(s).toLocaleString(uiLang === "en" ? "en-US" : "id-ID", { dateStyle: "medium", timeStyle: "short" }) : "";
  const LABEL_ID = {
    queued: "Antre", captions: "Membaca caption", transcribing: "Transkripsi", chat: "Membaca live chat",
    audio: "Menganalisis audio",
    picking: "AI memilih momen", review: "Menunggu pilihanmu", downloading: "Mengunduh", subtitle: "Subtitle",
    rendering: "Render", uploading: "Upload ke Drive", done: "Selesai", error: "Gagal", cancelled: "Dibatalkan"
  };
  const LABEL_EN = {
    queued: "Queued", captions: "Reading captions", transcribing: "Transcribing", chat: "Reading live chat",
    audio: "Analyzing audio",
    picking: "AI picking moments", review: "Waiting for your picks", downloading: "Downloading", subtitle: "Subtitles",
    rendering: "Rendering", uploading: "Uploading to Drive", done: "Done", error: "Failed", cancelled: "Cancelled"
  };
  const labelOf = s => (uiLang === "en" ? LABEL_EN : LABEL_ID)[s] || s;
  // the job's journey; the current stage is the only thing drawn in the reserved run colour
  const stagesList = () => [
    [t("Ambil video + caption", "Fetch video + captions"), ["queued", "captions", "transcribing"]],
    [t("Analisis audio & live chat", "Analyze audio & live chat"), ["audio", "chat"]],
    [t("AI memilih momen", "AI picks moments"), ["picking"]],
    [t("Pilih momen", "Review moments"), ["review"]],
    [t("Render clip", "Render clips"), ["downloading", "subtitle", "rendering"]],
    [t("Upload ke Google Drive", "Upload to Google Drive"), ["uploading"]]
  ];
  const THUMB = d => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"${d ? ' style="transform:rotate(180deg)"' : ""}><path d="M7 10v11H4a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1h3Zm0 0 4-7a2.5 2.5 0 0 1 2.5 2.5V9h5.2a2 2 0 0 1 2 2.3l-1.3 7.5a2 2 0 0 1-2 1.7H7"/></svg>`;
  // rarity is ranked within the job: AI scores bunch together (often all 70), so fixed cut-offs paint every card alike
  const COPY_SVG = `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 3.5v-.5a1 1 0 0 0-1-1h-6a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h.5"/></svg>`;
  const copyLabel = () => COPY_SVG + t("Salin caption", "Copy caption");
  const CHECK_SVG = `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 8.5l3.2 3L13 4.5"/></svg>`;
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  function scorePool(items) {
    return (items || []).map(c => +c.score).filter(n => !isNaN(n)).sort((a, b) => a - b);
  }
  function hasSpread(items) {
    const pool = scorePool(items);
    return pool.length > 1 && pool[pool.length - 1] > pool[0];
  }
  function rarity(score, items) {
    const pool = scorePool(items);
    if (!hasSpread(items)) return ["common", t(`Skor ${score} (semua bernilai sama)`, `Score ${score} (all tied)`)];
    const top = pool[pool.length - 1], mid = pool[Math.floor((pool.length - 1) / 2)];
    return score >= top ? ["super", t(`Skor tertinggi di job ini (${score})`, `Highest score in this job (${score})`)]
      : score > mid ? ["rare", t(`Di atas rata-rata job ini (${score})`, `Above average in this job (${score})`)]
        : ["common", t(`Skor biasa untuk job ini (${score})`, `Standard score in this job (${score})`)];
  }
  const form = $("#f");
  const flash = {};  // one-shot card notes that must survive the card's redraw
  const copied = new Set();  // remembers which cards were already copied in this session
  let timer, currentId = null, cards = [], reviewKey = "", statusKey = "", actionsKey = "", histKey = "", emptyKey = "", latestJob = null, driveReady = false, cfgVersion = null, cfgDirty = false;

  function fill(s) {
    for (const el of form.elements)
      if (el.name in s) el.type === "checkbox" ? (el.checked = s[el.name]) : (el.value = s[el.name]);
    $("#size-out").textContent = form.elements.sub_size.value;
    summarize();
  }
  function summarize() {  // the current settings at a glance, without opening the panel
    const s = collect();
    $("#setsum").textContent = [
      `${s.max_clips} ${t("clip", "clips")}`, `${s.min_sec}–${s.max_sec} ${t("dtk", "s")}`, `${t("skor min", "min score")} ${s.min_score}`,
      s.teaser ? "teaser" : t("tanpa teaser", "no teaser"), s.cut_silence ? t("potong jeda", "cut silence") : "", s.review ? t("pilih sendiri", "manual review") : "",
      s.subtitles ? t("subtitle", "subtitles") : t("tanpa subtitle", "no subtitles")
    ].filter(Boolean).join(" · ");
  }
  form.addEventListener("input", summarize);
  function collect() {
    const s = {};
    for (const el of form.elements) {
      if (!el.name || el.name === "url") continue;
      s[el.name] = el.type === "checkbox" ? el.checked : ["number", "range"].includes(el.type) ? +el.value : el.value;
    }
    return s;
  }
  // paste in one tap (phones especially); hidden where the browser can't read the clipboard
  if (navigator.clipboard?.readText) {
    $("#paste").hidden = false;
    $("#paste").onclick = async () => {
      try { form.elements.url.value = (await navigator.clipboard.readText()).trim(); form.elements.url.focus(); say($("#go"), ""); }
      catch { say($("#go"), t("Browser tidak mengizinkan membaca clipboard. Tempel manual dengan Ctrl+V atau tahan lalu Tempel.", "Clipboard access was blocked. Paste manually with Ctrl+V or long-press Paste.")); }
    };
  }
  form.elements.sub_size.oninput = e => $("#size-out").textContent = e.target.value;

  async function loadSettings(fillForm = false) {
    const s = await (await fetch("/api/settings")).json();
    if (fillForm) fill(s);
    driveReady = s.drive === "ready";
    $("#drive-row").hidden = $("#drive-head").hidden = !driveReady;
    $("#storage").textContent = s.drive === "ready"
      ? t(`Job baru diupload otomatis ke Google Drive (${s.drive_remote}), lalu file di server dihapus.`,
        `New jobs upload automatically to Google Drive (${s.drive_remote}), then delete the server file.`)
      : t(`Job baru disimpan di server selama ${s.keep_days} hari. `, `New jobs are kept on this server for ${s.keep_days} days. `) +
      (s.drive === "setup"
        ? t("Google Drive belum terhubung. Minta pemilik server menghubungkannya.", "Google Drive isn't connected yet. Ask the server owner to set it up.")
        : t("Hubungkan Google Drive di Pengaturan supaya penyimpanan server tidak cepat penuh.", "Connect Google Drive in Settings so server storage doesn't fill up."));
  }

  function emptyBinder(job = null) {
    const working = !!(job && !job.idle);
    const key = `${uiLang}|` + (working ? "run" : `idle|${!job && latestJob ? latestJob.id : ""}|${latestJob?.status || ""}`);
    if (key === emptyKey && $("#clips .empty")) return;
    emptyKey = key;
    document.body.classList.remove("has-clips");
    if (working) {
      $("#clips").innerHTML = `<div class="empty"><div class="ghosts" aria-hidden="true"><i></i><i></i><i></i></div><b>${t("Clip sedang disiapkan", "Preparing clips")}</b>
    <p class="worknote">${t("Halaman ini boleh ditutup, job tetap jalan di server. Clip langsung muncul di sini begitu selesai.", "You can close this tab; the job keeps running on the server. Clips appear here as soon as they finish.")}</p></div>`;
    } else {
      const pick = !job && latestJob;
      const lbl = !pick ? "" : !pick.idle ? t("Buka job berjalan", "Open running job") : pick.status === "review" ? t("Lanjutkan review", "Continue review") : t("Buka job terbaru", "Open latest job");
      $("#clips").innerHTML = `<div class="empty"><div class="ghosts" aria-hidden="true"><i></i><i></i><i></i></div><b>${t("Binder masih kosong", "Binder is empty")}</b>
    <ol class="howto">
      <li><b>1</b><span>${t("Tempel link livestream YouTube yang sudah selesai, lalu klik <strong>Buat clip</strong>.", "Paste a finished YouTube livestream link, then click <strong>Create clip</strong>.")}</span></li>
      <li><b>2</b><span>${t("AI mencari momen terbaik dari caption, live chat, dan audio. Biasanya beberapa menit.", "AI finds the best moments from captions, live chat, and audio. Usually takes a few minutes.")}</span></li>
      <li><b>3</b><span>${t("Clip masuk ke sini sebagai kartu: salin caption, unduh atau buka di Drive, lalu upload.", "Clips arrive here as cards: copy caption, download or open in Drive, then post.")}</span></li>
    </ol>
    ${pick ? `<button type="button" class="btn latest" id="open-latest"><strong>${lbl}:</strong> <span>${esc(pick.title || pick.url)}</span></button>` : ""}</div>`;
      if (pick) $("#open-latest").onclick = () => go(pick.id);
    }
    $("#binder-note").textContent = "";
  }

  function view(name) {
    for (const v of ["create", "hist", "conf"]) {
      $("#" + v).hidden = name !== v;
      const nav = $("#nav-" + v);
      if (name === v) nav.setAttribute("aria-current", "page");
      else nav.removeAttribute("aria-current");
    }
  }
  // The URL hash decides what is shown (#riwayat, #pengaturan, #<job id>, or empty), so back/forward and reloads work.
  function route() {
    clearTimeout(timer);
    const h = location.hash.slice(1);
    if (h === "riwayat") { view("hist"); loadHistory(); }
    else if (h === "pengaturan") { view("conf"); if (!cfgDirty) loadConfig(); }
    else if (/^[0-9a-f]{12}$/.test(h)) { view("create"); poll(h); }
    else { view("create"); if (currentId) forget(); }
  }
  const go = hash => location.hash.slice(1) === hash ? route() : (location.hash = hash);
  window.onhashchange = route;
  $("#nav-create").onclick = e => { e.preventDefault(); go(currentId || ""); };
  $("#nav-hist").onclick = e => { e.preventDefault(); go("riwayat"); };
  $("#nav-conf").onclick = e => { e.preventDefault(); go("pengaturan"); };

  // theme: per browser, so each teammate picks their own
  const themeNow = () => { try { return localStorage.getItem("theme") || ""; } catch { return ""; } };
  document.querySelectorAll("input[name=theme]").forEach(r => {
    r.checked = r.value === themeNow();
    r.onchange = () => {
      if (r.value) document.documentElement.dataset.theme = r.value; else delete document.documentElement.dataset.theme;
      try { r.value ? localStorage.setItem("theme", r.value) : localStorage.removeItem("theme"); } catch { }
    };
  });

  // language: per browser, just like theme
  function applyLang(lang) {
    uiLang = lang === "en" ? "en" : "id";
    document.documentElement.lang = uiLang;
    try { localStorage.setItem("lang", uiLang); } catch { }
    applyStaticLang();
    reviewKey = statusKey = actionsKey = emptyKey = histKey = ""; cards = []; $("#clips").innerHTML = "";
    if (!currentId) emptyBinder();
    summarize();
    loadSettings().catch(() => { });
    if (location.hash === "#pengaturan") { if (!cfgDirty) loadConfig(); }
    else if (location.hash === "#riwayat") loadHistory();
    else if (currentId) poll(currentId);
  }
  document.querySelectorAll("input[name=ui_lang]").forEach(r => {
    r.checked = r.value === uiLang;
    r.onchange = () => applyLang(r.value);
  });

  // server settings: shared by the whole team
  const cfgForm = $("#cfg");
  const cfgDefaults = () => ({ anthropic_base_url: t("API resmi Anthropic", "Official Anthropic API"), claude_model: "claude-opus-5-5", drive_remote: t("tidak memakai Google Drive", "Google Drive disabled"), keep_days: "3" });
  function fillCookies(c) {
    $("#cookie-hint").textContent = c.cookies === "upload" ? t("Memakai cookies.txt yang diupload di halaman ini.", "Using cookies.txt uploaded on this page.")
      : c.cookies === ".env" ? t("Memakai file cookies bawaan server.", "Using the server's default cookies file.") : t("Belum ada cookies.txt.", "No cookies.txt uploaded.");
    $("#cookie-del").hidden = c.cookies !== "upload";
  }
  function fillConfig(c) {
    cfgVersion = c.version ?? null;
    cfgDirty = false;
    const f = cfgForm.elements;
    for (const [k, dflt] of Object.entries(cfgDefaults())) {
      f[k].value = c[k] ?? "";
      f[k].placeholder = c.env[k] ? `${t("Bawaan server", "Server default")}: ${c.env[k]}` : `${t("Bawaan", "Default")}: ${dflt}`;
    }
    f.watch_channels.value = c.watch_channels.join("\n");
    f.watch_minutes.value = c.watch_minutes;
    f.anthropic_api_key.value = "";
    f.anthropic_api_key.placeholder = c.api_key ? t("Kosongkan kalau tidak mau mengganti", "Leave empty to keep current key") : t("Tempel API key di sini", "Paste API key here");
    $("#key-hint").textContent = c.api_key
      ? t(`Tersimpan (${c.api_key}), dari ${c.api_key_from === "pengaturan" ? "halaman ini" : "file .env"}. Kunci tidak pernah dikirim balik ke browser.`,
        `Saved (${c.api_key}), from ${c.api_key_from === "pengaturan" ? "this page" : ".env file"}. The key is never sent back to the browser.`)
      : t("Belum ada API key. Tanpa ini AI tidak bisa memilih momen.", "No API key yet. AI cannot pick moments without one.");
    $("#key-hint").classList.toggle("bad", !c.api_key);
    $("#key-del").hidden = c.api_key_from !== "pengaturan";
    f.groq_api_key.value = "";
    f.groq_api_key.placeholder = c.groq_api_key ? t("Kosongkan kalau tidak mau mengganti", "Leave empty to keep current key") : t("Tempel Groq API key (gsk_...) di sini", "Paste Groq API key (gsk_...) here");
    $("#groq-hint").textContent = c.groq_api_key
      ? t(`Tersimpan (${c.groq_api_key}), dari ${c.groq_api_key_from === "pengaturan" ? "halaman ini" : "file .env"}. Kunci tidak pernah dikirim balik ke browser.`,
        `Saved (${c.groq_api_key}), from ${c.groq_api_key_from === "pengaturan" ? "this page" : ".env file"}. The key is never sent back to the browser.`)
      : t("Opsional. Tanpa ini, Clipper menunggu caption YouTube atau memakai Whisper lokal untuk video pendek.",
        "Optional. Without this, Clipper waits for YouTube captions or uses local Whisper for short videos.");
    $("#groq-del").hidden = c.groq_api_key_from !== "pengaturan";
    const errs = Object.entries(c.watch_errors);
    $("#watch-hint").textContent = !c.watch_channels.length ? "" : [
      c.watch_last ? `${t("Terakhir dicek", "Last checked")} ${fmtDate(c.watch_last)}.` : t("Belum pernah dicek.", "Never checked yet."),
      c.watch_pending ? t(`${c.watch_pending} stream selesai sedang menunggu caption.`, `${c.watch_pending} finished stream(s) waiting for captions.`) : "",
      ...errs.map(([ch, e]) => `${ch}: ${e}`)].filter(Boolean).join(" ");
    $("#watch-hint").classList.toggle("bad", errs.length > 0);
    fillCookies(c);
  }
  async function loadConfig() {
    try { const r = await fetch("/api/config"); if (!r.ok) throw 0; fillConfig(await r.json()); $("#cfg-msg").textContent = ""; }
    catch { $("#cfg-msg").textContent = t("Gagal memuat pengaturan server.", "Failed to load server settings."); }
  }
  async function sendConfig(body, done) {
    try {
      fillConfig(await post("/api/config", body));
      $("#cfg-msg").textContent = done;
      say($("#cfg .cfgacts"), "");
      loadSettings().catch(() => { });  // the Drive folder decides the storage note on the form
    } catch (err) { $("#cfg-msg").textContent = ""; say($("#cfg .cfgacts"), err.message); }
  }
  function cfgBody() {  // the API key is sent only when typed: empty means "keep the saved one"
    const f = cfgForm.elements;
    const body = {
      anthropic_base_url: f.anthropic_base_url.value.trim(), claude_model: f.claude_model.value.trim(),
      drive_remote: f.drive_remote.value.trim(), keep_days: f.keep_days.value ? +f.keep_days.value : null,
      watch_minutes: +f.watch_minutes.value || 30, watch_channels: f.watch_channels.value.split("\n").map(s => s.trim()).filter(Boolean)
    };
    if (f.anthropic_api_key.value.trim()) body.anthropic_api_key = f.anthropic_api_key.value.trim();
    if (f.groq_api_key.value.trim()) body.groq_api_key = f.groq_api_key.value.trim();
    if (cfgVersion !== null) body.version = cfgVersion;
    return body;
  }
  cfgForm.addEventListener("input", () => { cfgDirty = true; $("#cfg-msg").textContent = t("Ada perubahan belum disimpan.", "Unsaved changes."); });
  cfgForm.addEventListener("keydown", e => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); $("#cfg-save").click(); } });
  form.addEventListener("keydown", e => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); $("#go").click(); } });
  window.addEventListener("beforeunload", e => { if (cfgDirty || $(".editbox")) { e.preventDefault(); e.returnValue = ""; } });

  function confirmBtn(btn, prompt, action) {
    let armed = false, tid, orig = "";
    const disarm = () => {
      armed = false; clearTimeout(tid);
      btn.textContent = orig; btn.classList.remove("danger");
      if (btn._cancel) { btn._cancel.remove(); btn._cancel = null; }
    };
    btn.onclick = async ev => {
      ev.stopPropagation();
      if (!armed) {
        orig = btn.textContent;
        armed = true;
        btn.textContent = typeof prompt === "function" ? prompt() : prompt;
        btn.classList.add("danger");
        const cancel = Object.assign(document.createElement("button"), { type: "button", className: "btn ghost", textContent: t("Batal", "Cancel") });
        cancel.onclick = e => { e.stopPropagation(); disarm(); btn.focus(); };
        btn.after(cancel);
        btn._cancel = cancel;
        tid = setTimeout(disarm, 6000);
        return;
      }
      disarm();
      btn.disabled = true;
      try { await action(); } finally { btn.disabled = false; }
    };
  }

  cfgForm.onsubmit = async e => {
    e.preventDefault();
    $("#cfg-save").disabled = true;
    await sendConfig(cfgBody(), t("Tersimpan.", "Saved."));
    $("#cfg-save").disabled = false;
  };
  confirmBtn($("#key-del"), () => t("Ya, hapus API key", "Yes, remove API key"), () => sendConfig({ ...cfgBody(), anthropic_api_key: "", anthropic_base_url: "" }, t("API key dihapus.", "API key removed.")));
  confirmBtn($("#groq-del"), () => t("Ya, hapus Groq API key", "Yes, remove Groq API key"), () => sendConfig({ ...cfgBody(), groq_api_key: "" }, t("Groq API key dihapus.", "Groq API key removed.")));
  $("#cookie-up").onclick = () => $("#cookie-file").click();
  $("#cookie-file").onchange = async e => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const acts = $("#cookie-del").parentElement;
    try {
      fillCookies(await api("/api/cookies", { method: "PUT", body: file }));
      say(acts, t("cookies.txt tersimpan dan langsung dipakai.", "cookies.txt saved and active immediately."), false);
    } catch (err) { say(acts, err.message); }
  };
  confirmBtn($("#cookie-del"), () => t("Ya, hapus cookies", "Yes, remove cookies"), async () => {
    const acts = $("#cookie-del").parentElement;
    try {
      fillCookies(await api("/api/cookies", { method: "DELETE" }));
      say(acts, t("cookies.txt dihapus.", "cookies.txt removed."), false);
    } catch (err) { say(acts, err.message); }
  });

  function errorText(detail) {
    return Array.isArray(detail) ? detail.map(d => d.msg.replace(/^Value error, /, "")).join("\n") : detail;
  }
  // inline message right after `after` (an error is red and announced; "" clears it)
  function say(after, text, bad = true) {
    let m = after.nextElementSibling;
    if (!m || !m.classList.contains("say")) {
      if (!text) return;
      m = document.createElement("p");
      m.className = "say";
      after.after(m);
    }
    m.classList.toggle("bad", bad);
    m.setAttribute("role", bad ? "alert" : "status");
    m.textContent = text;
    m.hidden = !text;
  }
  const announce = text => { $("#announce").textContent = ""; setTimeout(() => $("#announce").textContent = text, 50); };
  async function send(url, init) {  // fetch, with a message the team can act on when the server can't be reached
    try { return await fetch(url, init); }
    catch { throw new Error(t("Server tidak bisa dihubungi. Cek koneksi internet atau apakah Clipper masih berjalan, lalu coba lagi.", "Can't reach the server. Check your connection or whether Clipper is still running, then try again.")); }
  }
  async function api(url, init) {
    const r = await send(url, init);
    const data = await r.json().catch(() => ({ detail: `Server error (HTTP ${r.status})` }));  // e.g. a proxy's 502 page
    if (!r.ok) throw new Error(errorText(data.detail));
    return data;
  }
  const post = (url, body) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

  form.onsubmit = async e => {
    e.preventDefault();
    let url = form.elements.url.value.trim();
    if (!url) { say($("#go"), t("Tempel link video YouTube dulu.", "Paste a YouTube video link first.")); form.elements.url.focus(); return; }
    if (/^(www\.|m\.)?(youtube\.com|youtu\.be)\//i.test(url)) url = "https://" + url;
    $("#go").disabled = true;
    try {
      const job = await post("/api/jobs", { url, settings: collect() });
      say($("#go"), "");
      go(job.id);
      refreshCount();
    } catch (err) {
      say($("#go"), err.message);  // under the button, not in #status: polling another job would overwrite it
    } finally { $("#go").disabled = false; }
  };

  function clipCard(job, c, n) {
    const id = job.id;
    const el = document.createElement("div");
    el.className = "pocket";
    const src = `/api/jobs/${id}/${c.file}`;
    const thumb = c.thumb ? `/api/jobs/${id}/${c.thumb}` : "";
    const driveUrl = /^https:\/\//.test(c.drive_url || "") ? c.drive_url : "";
    const media = c.local ? `<video class="art" controls preload="none" src="${src}" poster="${thumb}"></video>`
      : c.drive_id ? `<button type="button" class="art poster" style="background-image:url('${thumb}')" aria-label="${t("Putar preview", "Play preview")}: ${esc(c.title)}"><svg viewBox="0 0 56 56" aria-hidden="true"><circle cx="28" cy="28" r="27" style="fill:var(--art-scrim)" stroke="currentColor" stroke-width="1.5"/><path d="M23 18l15 10-15 10z" fill="currentColor"/></svg></button>`
        : c.drive_path ? `<div class="art gone" style="background-image:linear-gradient(var(--art-scrim),var(--art-scrim)),url('${thumb}')" title="${esc(c.drive_path)}">${t("Ada di Google Drive, tanpa link berbagi", "Saved on Google Drive, no share link")}</div>`
          : `<div class="art gone" style="background-image:linear-gradient(var(--art-scrim),var(--art-scrim)),url('${thumb}')">${t("Video sudah dihapus dari server", "Video was removed from server")}</div>`;
    const [tier, tierName] = rarity(c.score, job.clips);
    if (tier === "super") el.classList.add("best");
    const dur = c.duration || (c.end_seconds - c.start_seconds);
    const max = (job.settings && job.settings.max_sec) || 60;
    const note = [`${fmt(c.start_seconds)}–${fmt(c.end_seconds)}`, c.pauses_cut >= 1 ? `${Math.round(c.pauses_cut)} ${t("dtk jeda dipotong", "s silence cut")}` : ""].filter(Boolean).join(" · ");
    const caption = c.post_text || `${c.caption}\n\n${c.hashtags.map(h => "#" + h).join(" ")}`;
    const cardKey = `${id}/${n}`;
    const wasCopied = copied.has(cardKey);
    el.innerHTML = `<div class="card">
  ${media}
  <div class="name"><h3 title="${esc(c.title)}">${esc(c.title)}</h3><span class="pip ${tier}" role="img" aria-label="${tierName}" title="${tierName}"></span></div>
  <div class="stats">
    <div class="row3 num"><div><div class="k">${t("SKOR", "SCORE")}</div><div class="v">${esc(c.score)}</div></div><div><div class="k">${t("DURASI", "DURATION")}</div><div class="v">${Math.round(dur)} ${t("dtk", "s")}</div></div><div><div class="k">TEASER</div><div class="v">${c.teaser ? t("Ada", "Yes") : t("Tidak", "No")}</div></div></div>
    <div class="bar" title="${Math.round(dur)} ${t("dari maks", "of max")} ${max} ${t("dtk", "s")}"><b style="width:${Math.min(100, dur / max * 100).toFixed(1)}%"></b></div>
    <div class="note num">${note}</div>
  </div>
  ${c.drive_error ? `<p class="err">${t("Upload Drive gagal", "Drive upload failed")}: ${esc(c.drive_error)}</p>` : ""}
  <div class="acts">
    <div class="get">
      <button type="button" class="btn copy${wasCopied ? " copied" : ""}">${wasCopied ? CHECK_SVG + t("Salin lagi", "Copy again") : copyLabel()}</button>
      ${driveUrl ? `<a class="btn" href="${esc(driveUrl)}" target="_blank" rel="noopener">${t("Buka di Drive", "Open in Drive")}</a>` : ""}
      ${c.local ? `<a class="btn" href="${src}" download>Download</a>` : ""}
    </div>
    <div class="rates">
      <span class="rlabel">${t("Nilai untuk AI", "Rate for AI")}</span>
      <button type="button" class="btn rate" data-r="1" aria-label="${t("Bagus, buat yang seperti ini lagi", "Good, make more like this")}" title="${t("Bagus, buat yang seperti ini lagi", "Good, make more like this")}">${THUMB(false)}</button>
      <button type="button" class="btn rate" data-r="-1" aria-label="${t("Kurang bagus, hindari yang seperti ini", "Not great, avoid moments like this")}" title="${t("Kurang bagus, hindari yang seperti ini", "Not great, avoid moments like this")}">${THUMB(true)}</button>
    </div>
  </div>
  <div class="more">
    <p class="capprev" title="${t("Pratinjau caption yang disalin", "Preview of copied caption")}">${esc(caption)}</p>
    <p class="reason">${esc(c.reason)}</p>
    <button type="button" class="linkbtn edit-txt">${t("Ubah judul &amp; caption", "Edit title &amp; caption")}</button>
  </div></div>`;
    const poster = el.querySelector(".poster");  // Drive previews load only on tap: lighter on a phone
    if (poster) poster.onclick = () => {
      const f = Object.assign(document.createElement("iframe"), {
        allow: "autoplay", title: c.title,
        src: `https://drive.google.com/file/d/${encodeURIComponent(c.drive_id)}/preview?autoplay=1`
      });
      const frame = Object.assign(document.createElement("div"), { className: "art frame" });
      frame.append(f);
      poster.replaceWith(frame);
      new ResizeObserver(() => frame.style.setProperty("--k", frame.clientWidth / 360)).observe(frame);
      f.focus();  // keyboard users keep their place
    };
    if (flash[cardKey]) { say(el.querySelector(".acts"), flash[cardKey], false); delete flash[cardKey]; }
    const editBtn = el.querySelector(".edit-txt");
    editBtn.onclick = () => {  // the hook is burned into the video, so only the title and post text can change here
      const box = document.createElement("div");
      box.className = "editbox";
      box.innerHTML = `<label>${t("Judul", "Title")} <input maxlength="150"></label>
    <label>${t("Caption untuk diposting", "Caption to post")} <textarea rows="6" maxlength="4000"></textarea></label>
    <div class="row"><button type="button" class="btn primary">${t("Simpan", "Save")}</button><button type="button" class="btn">${t("Batal", "Cancel")}</button></div>`;
      const [title, text] = [box.querySelector("input"), box.querySelector("textarea")];
      title.value = c.title; text.value = caption;
      const [save, back] = box.querySelectorAll("button");
      back.onclick = () => { box.replaceWith(editBtn); editBtn.focus(); };
      box.onkeydown = e => {
        if (e.key === "Escape") { e.preventDefault(); back.click(); }
        else if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); save.click(); }
      };
      save.onclick = async () => {
        save.disabled = true;
        try {
          const r = await post(`/api/jobs/${id}/clips/${n}/text`, { title: title.value.trim(), post_text: text.value.trim() });
          flash[`${id}/${n}`] = (c.drive_id || c.drive_path) && r.drive_txt !== true
            ? t("Tersimpan di Clipper, tapi file caption .txt di Google Drive tidak ikut diperbarui.", "Saved in Clipper, but the .txt caption file on Google Drive wasn't updated.")
            : t("Judul dan caption tersimpan.", "Title and caption saved.");
          cards[n].sig = "";  // redraw even when nothing changed (the editor closes, the note shows now)
          poll(id);
        } catch (err) { say(box.querySelector(".row"), err.message); save.disabled = false; }
      };
      editBtn.replaceWith(box);
      title.focus();
    };
    el.querySelector(".copy").onclick = async ev => {
      const b = ev.currentTarget;
      try {
        await navigator.clipboard.writeText(caption);
        copied.add(cardKey);
        b.innerHTML = CHECK_SVG + t("Tersalin", "Copied");
        b.classList.add("done", "copied");
        announce(t("Caption disalin", "Caption copied"));
        setTimeout(() => { b.innerHTML = CHECK_SVG + t("Salin lagi", "Copy again"); b.classList.remove("done"); }, 2000);
      } catch {  // plain-http address or a denied permission: hand over the text, already selected
        const acts = el.querySelector(".acts");
        if (!el.querySelector(".manual")) {
          const ta = Object.assign(document.createElement("textarea"), { className: "manual", readOnly: true, value: caption });
          ta.setAttribute("aria-label", t("Caption untuk disalin manual", "Caption to copy manually"));
          acts.after(ta);
        }
        say(acts, t("Browser memblokir salin otomatis. Teksnya sudah dipilih di bawah: tekan Ctrl+C, atau tahan lalu pilih Salin.", "Browser blocked automatic copy. The text is selected below: press Ctrl+C or long-press Copy."));
        el.querySelector(".manual").focus();
        el.querySelector(".manual").select();
      }
    };
    el.querySelectorAll(".rate").forEach(b => {
      const sync = r => el.querySelectorAll(".rate").forEach(x => { x.classList.toggle("on", r === +x.dataset.r); x.setAttribute("aria-pressed", r === +x.dataset.r); });
      sync(c.rating);
      b.onclick = async () => {
        const rating = c.rating === +b.dataset.r ? 0 : +b.dataset.r;  // click again to clear
        try {
          await post(`/api/jobs/${id}/clips/${n}/rate`, { rating }); c.rating = rating; sync(rating); say(el.querySelector(".acts"), "");
          announce(rating > 0 ? t("Dinilai bagus untuk AI", "Rated good for AI") : rating < 0 ? t("Dinilai kurang bagus untuk AI", "Rated not great for AI") : t("Penilaian dihapus", "Rating cleared"));
          if (rating)  // the thumb answers the tap (a gentle fade when the OS asks for less motion)
            b.querySelector("svg").animate(calm.matches ? [{ opacity: 1 }, { opacity: .3 }, { opacity: 1 }]
              : [{ transform: "scale(1)" }, { transform: "scale(1.35) rotate(-8deg)" }, { transform: "scale(1)" }], { duration: 360, easing: "cubic-bezier(.16,1,.3,1)" });
        }
        catch (err) { say(el.querySelector(".acts"), err.message); }
      };
    });
    return el;
  }

  function jobActions(job) {
    const box = $("#jobactions");
    box.innerHTML = "";
    const btn = (label, onclick) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "btn"; b.textContent = label; box.append(b);
      b.onclick = async () => { b.disabled = true; try { await onclick(); } finally { b.disabled = false; } };  // no double requests
    };
    if (!job.idle) {
      const b = document.createElement("button");
      b.type = "button"; b.className = "btn ghost"; b.textContent = t("Batalkan", "Cancel"); box.append(b);
      confirmBtn(b, () => t("Ya, batalkan job", "Yes, cancel job"), async () => { try { await post(`/api/jobs/${job.id}/cancel`); poll(job.id); } catch (err) { say(box, err.message); } });
    } else {
      if (driveReady && (job.clips || []).some(c => c.local && !c.drive_id && !c.drive_path))
        btn(t("Pindahkan ke Google Drive", "Move to Google Drive"), async () => { try { await post(`/api/jobs/${job.id}/upload`); poll(job.id); } catch (err) { say(box, err.message); } });
      btn(t("Jalankan ulang dengan pengaturan ini", "Re-run with these settings"), () => {
        fill(job.settings || {});
        form.elements.url.value = job.url;
        form.querySelector("details.settings").open = true;
        form.scrollIntoView({ behavior: "smooth" });
        form.elements.url.focus();
        $("#status").className = ""; statusKey = "";  // reopening the job must redraw its real status
        $("#status").textContent = t("Pengaturan job ini sudah dimuat. Ubah kalau perlu, lalu klik Buat clip.", "Loaded this job's settings. Adjust if needed, then click Create clip.");
      });
    }
  }

  function stagesView(job) {
    const running = !job.idle || job.status === "review";
    $("#stages").hidden = $("#track").hidden = !running;
    if (!running) return;
    const shown = stagesList().filter(([, ss]) => !ss.includes("review") || job.settings?.review || job.status === "review");
    // a re-render or upload waiting for the lock is past the analysis, not back at the start
    const status = { render: "downloading", upload: "uploading" }[job.queued_for] || job.status;
    const idx = shown.findIndex(([, ss]) => ss.includes(status));
    $("#stages").innerHTML = shown.map(([label, ss], i) => {
      const cls = i < idx ? "ok" : i === idx ? (job.status === "review" ? "wait" : "now") : "";
      return `<li class="${cls}"${i === idx ? ' aria-current="step"' : ""}><span class="dot"></span>${esc(label)}</li>`;
    }).join("");
    $("#track b").style.transform = `scaleX(${Math.max(0.04, (idx + (job.status === "review" ? 1 : 0.5)) / shown.length)})`;
  }

  function reviewPanel(job) {
    const box = $("#review");
    const cands = job.candidates || [];
    if (!cands.length || !job.idle) { box.innerHTML = ""; return; }  // failed renders can be retried
    const inReview = job.status === "review";
    const made = new Set((job.clips || []).map(c => c.candidate));
    const left = cands.filter((c, i) => !made.has(i)).length;
    if (job.status === "done" && !left) { box.innerHTML = ""; return; }  // every candidate is already a card
    const title = inReview ? `${t("Pilih clip yang mau dibuat", "Pick clips to render")} <span class="num">(${cands.length})</span>`
      : job.status === "done" ? `${t("Kandidat yang belum dibuat", "Unrendered candidates")} <span class="num">(${left} ${t("dari", "of")} ${cands.length})</span>`
        : `${t("Render ulang dari kandidat", "Re-render from candidates")} <span class="num">(${left} ${t("belum dibuat", "left")})</span>`;
    const s = job.settings || {};
    const preselect = job.editor_rejected ? new Set() : new Set(cands.map((c, i) => [c, i]).filter(([c]) => c.score >= (s.min_score ?? 0))
      .sort((a, b) => b[0].score - a[0].score).slice(0, s.max_clips || 5).map(([, i]) => i));
    box.innerHTML = `<details ${inReview ? "open" : ""}>
  <summary><span>${title}</span></summary>
  ${job.proposed > cands.length ? `<p class="muted">${t(`Editor AI menyimpan ${cands.length} dari ${job.proposed} momen yang diusulkan; sisanya dinilai kurang menarik.`, `AI editor kept ${cands.length} of ${job.proposed} proposed moments; the rest were dropped as weaker.`)}</p>` : ""}
  <p class="muted">${t("Centang momen yang mau dibuat. Ubah waktu mulai/selesai kalau perlu (jam:menit:detik), atau klik Preview untuk cek di YouTube.", "Check the moments you want. Adjust start/end times if needed (h:m:s), or click Preview to check on YouTube.")}</p>
  <div class="cands"></div>
  <button type="button" class="btn primary" id="render-btn">${t("Render clip yang dicentang", "Render selected clips")}</button>
</details>`;
    const list = box.querySelector(".cands");
    cands.forEach((c, i) => {
      const row = document.createElement("div");
      row.className = "cand";
      const [tier, tierName] = rarity(c.score, cands);
      row.innerHTML = `<label class="check"><input type="checkbox" ${inReview && preselect.has(i) ? "checked" : ""}>
      <span><span class="ctitle">${esc(c.title)}</span><span class="cmeta num"><span class="pip ${tier}" role="img" aria-label="${tierName}" title="${tierName}"></span>${t("skor", "score")} ${esc(c.score)}</span>
      ${made.has(i) ? ` <span class="rendered">${t("sudah dibuat", "rendered")}</span>` : ""}</span></label>
    <p>${esc(c.reason)}</p>
    <div class="times">
      <label>${t("Mulai", "Start")} <input class="t-start" value="${fmt(c.start_seconds)}"></label>
      <label>${t("Selesai", "End")} <input class="t-end" value="${fmt(c.end_seconds)}"></label>
      <button type="button" class="btn prev">Preview</button>
    </div>
    <details class="edit"><summary>${t("Ubah judul, teks di video &amp; caption", "Edit title, hook text &amp; caption")}</summary><div>
      <label>${t("Judul", "Title")} <input class="e-title" maxlength="150"></label>
      <label>${t("Teks di video (hook, 3–7 kata)", "Video hook text (3–7 words)")} <input class="e-hook" maxlength="80"></label>
      <label>Caption <textarea class="e-cap" maxlength="2200" rows="3"></textarea></label>
    </div></details>
    <div class="pv"></div>`;
      row.querySelector(".e-title").value = c.title || "";  // .value, not markup: no escaping to get wrong
      row.querySelector(".e-hook").value = c.hook_text || "";
      row.querySelector(".e-cap").value = c.caption || "";
      row.querySelector(".prev").onclick = () => {
        const a = Math.floor(parseTime(row.querySelector(".t-start").value)), b = Math.ceil(parseTime(row.querySelector(".t-end").value));
        row.querySelector(".pv").innerHTML = job.video_id && !isNaN(a) && !isNaN(b)
          ? `<iframe src="https://www.youtube.com/embed/${encodeURIComponent(job.video_id)}?start=${a}&end=${b}&autoplay=1" allow="autoplay; encrypted-media" referrerpolicy="strict-origin-when-cross-origin" allowfullscreen title="Preview"></iframe>`
          : `<p class="muted">${t("Format waktu salah. Contoh: 0:12:30", "Invalid time format. Example: 0:12:30")}</p>`;
      };
      list.append(row);
    });
    box.querySelector("#render-btn").onclick = async ev => {
      // only what the team changed: unchanged (or emptied) fields keep the AI's text, whatever its length
      const text = (row, sel, was) => { const v = row.querySelector(sel).value.trim(); return v && v !== (was || "").trim() ? v : undefined; };
      const picks = [...list.children].map((row, i) => row.querySelector("input[type=checkbox]").checked && {
        index: i, start_seconds: parseTime(row.querySelector(".t-start").value), end_seconds: parseTime(row.querySelector(".t-end").value),
        title: text(row, ".e-title", cands[i].title), hook_text: text(row, ".e-hook", cands[i].hook_text), caption: text(row, ".e-cap", cands[i].caption),
      }).filter(Boolean);
      const b = ev.currentTarget;
      if (!picks.length) return say(b, t("Centang minimal satu momen.", "Select at least one moment."));
      if (picks.some(p => isNaN(p.start_seconds) || isNaN(p.end_seconds))) return say(b, t("Format waktu salah. Contoh: 0:12:30", "Invalid time format. Example: 0:12:30"));
      b.disabled = true;  // a double click would get a false "not waiting for picks" error
      try { await post(`/api/jobs/${job.id}/render`, { picks }); say(b, ""); poll(job.id); } catch (err) { say(b, err.message); }
      finally { b.disabled = false; }
    };
  }

  function show(job) {
    if (job.id !== currentId) { currentId = job.id; cards = []; reviewKey = statusKey = actionsKey = emptyKey = ""; $("#clips").innerHTML = ""; }
    $("#jobbox").hidden = false;
    document.body.classList.add("has-job");
    const tm = timing(job);  // outside the redraw key: it changes every poll, and plain text keeps focus intact
    $("#timing").textContent = tm;
    $("#timing").hidden = !tm;
    const sk = JSON.stringify([uiLang, job.status, job.idle, job.message, job.error, job.title]);
    if (sk !== statusKey) {
      statusKey = sk;
      const st = $("#status");
      st.className = job.status === "error" ? "error" : job.idle ? "" : "run";
      st.setAttribute("role", job.status === "error" ? "alert" : "status");
      st.innerHTML = `<span class="stag">${esc(labelOf(job.status))}</span>${esc(job.message || "")}` + (job.error ? "\n" + esc(job.error) : "");
      $("#jobhead").innerHTML = job.title ? `<a href="${esc(job.url)}" target="_blank" rel="noopener">${esc(job.title)}</a>` : esc(job.url || "");
      $("#jobdate").textContent = fmtDate(job.created);
      stagesView(job);
    }
    // redraw action buttons only when available actions change, so an armed "Ya, batalkan job" survives progress updates
    const canUpload = driveReady && (job.clips || []).some(c => c.local && !c.drive_id && !c.drive_path);
    const ak = JSON.stringify([uiLang, job.id, job.idle, canUpload]);
    if (ak !== actionsKey) {
      actionsKey = ak;
      say($("#jobactions"), "");
      jobActions(job);
    }
    const key = `${job.status}|${job.idle}|${(job.candidates || []).length}|${(job.clips || []).length}`;
    if (key !== reviewKey) {  // redraw only on change, so ticks and edits survive polling
      reviewKey = key;
      reviewPanel(job);
      // keep the active job header first; picking leads during review, binder leads once clips exist
      job.status === "review" ? $("#jobbox").after($("#review")) : $(".work").append($("#review"));
    }
    const clips = job.clips || [];
    if (!clips.length && !$("#clips .pocket")) emptyBinder(job);
    else if (clips.length && $("#clips .empty")) { emptyKey = ""; $("#clips").innerHTML = ""; }
    document.body.classList.toggle("has-clips", clips.length > 0);
    const spread = hasSpread(clips);
    $("#binder-note").innerHTML = clips.length ? [
      `${clips.length} ${t("kartu", clips.length === 1 ? "card" : "cards")}`,
      spread ? `<span class="legend"><span class="pip super" aria-hidden="true"></span>${t("skor tertinggi di job ini", "highest score in this job")}</span>` : "",
      `${t("bar = durasi dari batas", "bar = duration of")} ${(job.settings && job.settings.max_sec) || 60} ${t("dtk", "s max")}`,
    ].filter(Boolean).join(" · ") : "";
    clips.forEach((c, i) => {  // redraw a card only when its clip changed (e.g. moved to Drive)
      const sig = JSON.stringify([uiLang, c.file, c.local, c.drive_id, c.drive_error, c.title, c.post_text, c.rating]);
      if (cards[i] && cards[i].sig === sig) return;
      const el = clipCard(job, c, i);
      if (cards[i]) el.classList.add("dealt");  // a changed card swaps in place
      else {  // a card arriving is dealt once; showing the tab again must not replay it
        el.style.setProperty("--i", Math.min(i, 6));
        setTimeout(() => el.classList.add("dealt"), 2500);
      }
      cards[i] ? cards[i].el.replaceWith(el) : $("#clips").append(el);
      cards[i] = { sig, el };
    });
  }

  // elapsed time, and once a clip is done an estimate for the rest (average time per clip so far)
  const mins = s => { const m = Math.round(s / 60); return s < 60 ? t("kurang dari 1 mnt", "under 1 min") : m < 60 ? `${m} ${t("mnt", "min")}` : `${Math.floor(m / 60)} ${t("j", "h")} ${m % 60} ${t("mnt", "min")}`; };  // round once, then split: never "60 mnt"
  function timing(job) {
    if (!job.run_started || !job.server_now || job.idle || job.status === "queued") return "";
    const r = job.render, parts = [`${mins(job.server_now - job.run_started)} ${t("berjalan", "elapsed")}`];
    if (r && r.done > 0 && r.done < r.total) {
      parts.push(`${t("clip", "clips")} ${r.done}/${r.total} ${t("jadi", "done")}`, `${t("sisa", "left")} ±${mins((job.server_now - r.since) / r.done * (r.total - r.done))}`);
    }
    return parts.join(" · ");
  }
  function forget() {  // drop the open job from the view (deleted, or a link to a job that no longer exists)
    currentId = null; cards = []; reviewKey = statusKey = actionsKey = emptyKey = "";
    document.body.classList.remove("has-job");
    $("#review").innerHTML = ""; $("#jobhead").textContent = $("#jobdate").textContent = ""; $("#status").textContent = "";
    $("#jobactions").innerHTML = ""; say($("#jobactions"), "");
    $("#stages").hidden = $("#track").hidden = $("#jobbox").hidden = $("#timing").hidden = true;
    emptyBinder();
  }
  async function poll(id) {
    clearTimeout(timer);
    let job;
    try {
      const r = await fetch("/api/jobs/" + id);
      if (r.status === 404) {  // a stale link: the previous job's buttons must not stay under this message
        if (location.hash.slice(1) !== id) return;  // a late answer for a page the user already left
        forget();
        $("#jobbox").hidden = false; $("#status").className = "error"; $("#status").textContent = t("Job tidak ditemukan. Mungkin sudah dihapus.", "Job not found. It may have been deleted.");
        return;
      }
      if (!r.ok) throw new Error(r.status);
      job = await r.json();
    } catch {  // network blip or busy server: keep checking instead of freezing the status
      if (location.hash.slice(1) === id) { clearTimeout(timer); timer = setTimeout(() => poll(id), 5000); }
      return;
    }
    if (location.hash.slice(1) !== id) return;  // user moved on while we were fetching
    show(job);
    if (!job.idle) { clearTimeout(timer); timer = setTimeout(() => poll(id), 3000); }
  }

  const BADGE = s => s === "done" ? "done" : s === "error" ? "error" : s === "review" ? "review" : s === "cancelled" ? "" : "run";
  async function loadHistory() {
    clearTimeout(timer);
    let jobs;
    try {
      const r = await fetch("/api/jobs");
      if (!r.ok) throw new Error(r.status);
      jobs = await r.json();
    } catch {  // server restarting or the PC just woke up: try again instead of freezing the badges
      if (location.hash === "#riwayat") { clearTimeout(timer); timer = setTimeout(loadHistory, 5000); }
      return;
    }
    if (location.hash !== "#riwayat") return;  // user moved on while we were fetching
    $("#count").textContent = jobs.length ? `(${jobs.length})` : "";
    latestJob = jobs.find(x => !x.idle) || jobs[0] || null;
    const list = $("#joblist");
    const sig = JSON.stringify([uiLang, ...jobs.map(j => [j.id, j.title, j.url, j.created, j.clips, j.source, j.status, j.idle, j.thumb, j.idle ? j.message : ""])]);
    if (sig !== histKey) {
      const again = !!list.querySelector(".jobrow");  // a poll refresh: rows were already on screen
      histKey = sig;
      list.innerHTML = jobs.length ? "" : `<div class="panel empty"><b>${t("Belum ada job", "No jobs yet")}</b>${t("Clip yang kamu buat akan tercatat di sini.", "Clips you create will appear here.")}</div>`;
      for (const j of jobs) {
        const running = !j.idle;
        const row = document.createElement("div");
        row.className = "jobrow";
        if (again) row.style.animation = "none"; else row.style.setProperty("--i", Math.min(list.children.length, 8));
        row.innerHTML = `${j.thumb ? `<img src="/api/jobs/${j.id}/${j.thumb}" alt="" loading="lazy" decoding="async" width="54" height="96">` : `<div class="ph"></div>`}
      <div class="info">
        <b>${esc(j.title || j.url)}</b>
        <span class="meta num">${esc(fmtDate(j.created))} · ${j.clips} ${t("clip", j.clips === 1 ? "clip" : "clips")}${j.source === "watch" ? ` · ${t("otomatis dari pantauan channel", "auto from channel watch")}` : ""}</span>
        <div class="jstat"><span class="badge ${BADGE(j.status)}">${esc(labelOf(j.status))}</span>${j.message ? `<span class="jmsg">${esc(j.message)}</span>` : ""}</div>
      </div>
      <div class="acts2"><button type="button" class="btn open">${t("Buka", "Open")}</button>
      <button type="button" class="btn ghost del" ${running ? "disabled" : ""}>${t("Hapus", "Delete")}</button></div>`;
        row.onclick = e => { if (!e.target.closest(".acts2")) go(j.id); };
        row.querySelector(".open").onclick = e => { e.stopPropagation(); go(j.id); };
        confirmBtn(row.querySelector(".del"), () => t("Ya, hapus job", "Yes, delete job"), async () => {
          try {
            await api("/api/jobs/" + j.id, { method: "DELETE" });
            if (j.id === currentId) forget();  // "Buat clip" must open a clean form, not the deleted job
            loadHistory();
          } catch (err) { say($("#hist .bhead"), err.message); }
        });
        list.append(row);
      }
    }
    if (jobs.some(j => !j.idle)) { clearTimeout(timer); timer = setTimeout(loadHistory, 4000); }
  }

  function refreshCount() {
    fetch("/api/jobs").then(r => r.json()).then(j => {
      $("#count").textContent = j.length ? `(${j.length})` : "";
      latestJob = j.find(x => !x.idle) || j[0] || null;
      if (!currentId && $("#clips .empty")) emptyBinder();
    }).catch(() => { });
  }

  applyStaticLang();
  emptyBinder();
  route();
  loadSettings(true).then(() => { if (currentId && location.hash.slice(1) === currentId) poll(currentId); }).catch(() => { });
  refreshCount();
