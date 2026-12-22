/* Material sourcing panels for StoryVision: novels, music, movies and character clips. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const make = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  };
  const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const fmtDuration = (sec) => {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
  };
  const fmtMB = (bytes) => {
    bytes = Number(bytes) || 0;
    if (!bytes) return "";
    if (bytes >= 1024 ** 3) return (bytes / 1024 ** 3).toFixed(2) + " GiB";
    return Math.max(1, Math.round(bytes / 1048576)) + " MiB";
  };
  const sourceLabel = (key) => ({
    netease: "网易云音乐", qq: "QQ音乐", soda: "汽水音乐", bilibili: "哔哩哔哩",
    kugou: "酷狗音乐", kuwo: "酷我音乐", migu: "咪咕音乐",
  }[key] || key);
  const setStatus = (id, text, kind) => {
    const node = $(id);
    if (!node) return;
    node.textContent = text || "";
    node.classList.toggle("error", kind === "error");
    node.classList.toggle("crawl-warning", kind === "warn");
  };
  async function api(url, { method = "GET", data } = {}) {
    const options = { method, headers: {} };
    if (data !== undefined) {
      options.body = JSON.stringify(data);
      options.headers["Content-Type"] = "application/json";
    }
    let response;
    try {
      response = await fetch(url, options);
    } catch (err) {
      throw Error("无法连接 StoryVision 服务：" + err.message);
    }
    let payload = null;
    try { payload = await response.json(); } catch (_) { payload = null; }
    if (!response.ok) {
      const detail = payload && (payload.detail || payload.error || payload.message);
      throw Error(typeof detail === "string" ? detail : (detail ? JSON.stringify(detail) : `HTTP ${response.status}`));
    }
    return payload || {};
  }
  async function waitJob(jobId, onUpdate, isCurrent) {
    for (;;) {
      if (isCurrent && !isCurrent()) return null;
      const job = await api("/api/crawler/jobs/" + encodeURIComponent(jobId));
      if (isCurrent && !isCurrent()) return null;
      try { onUpdate(job); } catch (_) {}
      if (job.status === "done") return job;
      if (job.status === "failed") throw Error(job.error || job.message || "任务失败");
      await delay(750);
    }
  }
  function progressBox(title) {
    const box = make("div", "crawl-job");
    const line = make("div", "crawl-job-line");
    const name = make("b"), percent = make("span", "", "0%");
    line.append(name, percent);
    const bar = make("div", "crawl-progress"), fill = make("i");
    bar.append(fill);
    const note = make("div", "crawl-job-note");
    box.append(line, bar, note);
    return { box, name, percent, fill, note };
  }
  function paintProgress(ui, title, job) {
    const pct = Math.max(0, Math.min(100, Math.round(Number(job.progress) || 0)));
    ui.name.textContent = title;
    ui.percent.textContent = pct + "%";
    ui.fill.style.width = pct + "%";
    ui.note.textContent = job.message || "";
    ui.box.classList.toggle("ok", job.status === "done");
    ui.box.classList.toggle("warn", job.status === "failed");
  }

  const state = {
    novel: { music: null, musicMode: "auto", musicMeta: null, results: [], current: null, detail: null, detailToken: 0, jobToken: 0 },
    edit: {
      music: null, musicMode: "original", musicMeta: null,
      movie: null, movieJobId: "", movieDownloaded: null, movieDownloadJobId: "", movieDownloadState: null, movieResults: null, movieToken: 0,
      clips: new Map(), clipResult: null, clipSearchJobId: "", clipToken: 0,
    },
  };
  const CRAWL_EDIT_KEY = "storyvision.crawler.edit.v1";
  const CRAWL_NOVEL_KEY = "storyvision.crawler.novel.v1";
  let _crawlSaveTimer = null;
  function saveCrawlerStateNow() {
    try {
      const editData = {
        movieQ: $("edit-movie-q")?.value || "",
        movieResults: state.edit.movieResults || null,
        movie: state.edit.movie || null,
        movieJobId: state.edit.movieJobId || "",
        movieDownloaded: state.edit.movieDownloaded || null,
        movieDownloadJobId: state.edit.movieDownloadJobId || "",
        movieDownloadState: state.edit.movieDownloadState || null,
        characterPrompt: $("edit-character-prompt")?.value || "",
        clipSearchJobId: state.edit.clipSearchJobId || "",
        clipResult: state.edit.clipResult || null,
        selectedClipIds: Array.from(state.edit.clips.keys()),
        musicQ: $("edit-music-q")?.value || "",
        music: state.edit.music || null,
        musicMode: state.edit.musicMode || "original",
        savedAt: Date.now(),
      };
      localStorage.setItem(CRAWL_EDIT_KEY, JSON.stringify(editData));
      const novelData = {
        novelQ: $("novel-q")?.value || "",
        musicQ: $("novel-music-q")?.value || "",
        music: state.novel.music || null,
        musicMode: state.novel.musicMode || "auto",
        savedAt: Date.now(),
      };
      localStorage.setItem(CRAWL_NOVEL_KEY, JSON.stringify(novelData));
    } catch (_) {}
  }
  function scheduleSaveCrawlerState() {
    clearTimeout(_crawlSaveTimer);
    _crawlSaveTimer = setTimeout(saveCrawlerStateNow, 120);
  }
  const MUSIC_SOURCES = [
    { key: "netease", label: "网易云音乐" }, { key: "qq", label: "QQ音乐" },
    { key: "soda", label: "汽水音乐" }, { key: "bilibili", label: "哔哩哔哩" },
  ];

  // ------------------------------------------------------------------ music
  function modeLabel(mode) {
    return { auto: "自动配乐", track: "仅用所选配乐", mix: "保留原声 + 所选配乐（混音）", original: "不配乐 · 保留原声" }[mode] || mode;
  }
  function currentMode(prefix) {
    const checked = document.querySelector(`input[name="${prefix}-audio-mode"]:checked`);
    return checked ? checked.value : state[prefix].musicMode;
  }
  function initMusic(prefix) {
    const chips = $(`${prefix}-music-sources`);
    if (!chips) return;
    for (const src of MUSIC_SOURCES) {
      const label = make("label", "crawl-chip");
      const input = document.createElement("input");
      input.type = "checkbox"; input.value = src.key; input.checked = true;
      label.append(input, make("span", "", src.label));
      chips.append(label);
    }
    const button = $(`${prefix}-music-search-btn`), input = $(`${prefix}-music-q`);
    button.addEventListener("click", () => searchMusic(prefix));
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); searchMusic(prefix); }
    });
    document.querySelectorAll(`input[name="${prefix}-audio-mode"]`).forEach((radio) => {
      radio.addEventListener("change", () => {
        state[prefix].musicMode = currentMode(prefix);
        renderSelectedMusic(prefix);
        scheduleSaveCrawlerState();
      });
    });
    state[prefix].musicMode = currentMode(prefix);
    renderSelectedMusic(prefix);
  }
  function renderMusicStatus(prefix, res, found) {
    const box = $(`${prefix}-music-status`), resultsBox = $(`${prefix}-music-results`);
    resultsBox.replaceChildren();
    const warnings = (res && res.warnings) || [];
    if (!found) {
      setStatus(`${prefix}-music-status`, warnings.length ? "没有搜到可播放的歌曲；部分平台返回了提示：" : "没有找到相关歌曲，换个关键词试试。", warnings.length ? "warn" : "");
    } else {
      setStatus(`${prefix}-music-status`, `找到 ${found} 首歌曲${warnings.length ? "（部分平台不可用，见下方提示）" : ""}。点击“选用并下载”即可用于配乐。`, warnings.length ? "warn" : "");
    }
    for (const warning of warnings) resultsBox.append(make("div", "crawl-status crawl-warning", warning));
  }
  function renderMusicResults(prefix) {
    const box = $(`${prefix}-music-results`);
    const meta = state[prefix].musicMeta;
    if (!meta) return;
    box.replaceChildren();
    for (const warning of (meta.warnings || [])) box.append(make("div", "crawl-status crawl-warning", warning));
    if (!meta.results.length) {
      if (!(meta.warnings || []).length) box.append(make("div", "crawl-empty", "没有找到相关歌曲。"));
      return;
    }
    for (const item of meta.results) {
      const row = make("div", "crawl-row");
      if (item.cover) {
        const img = document.createElement("img");
        img.className = "crawl-cover"; img.src = item.cover; img.alt = ""; img.loading = "lazy";
        img.onerror = () => { img.style.display = "none"; };
        row.append(img);
      }
      const main = make("div", "crawl-row-main");
      main.append(make("div", "crawl-row-title", item.name));
      const bits = [item.artist, item.album, item.duration ? fmtDuration(item.duration) : ""].filter(Boolean).join(" · ");
      main.append(make("div", "crawl-row-meta", `${item.source_label || sourceLabel(item.source)} · ${bits}`));
      row.append(main);
      const actions = make("div", "crawl-row-actions");
      const selected = state[prefix].music && state[prefix].music.music_id &&
        ((state[prefix].music.id === item.id && state[prefix].music.source === item.source) ||
         (state[prefix].music.name === item.name && state[prefix].music.source === item.source));
      const button = make("button", selected ? "crawl-primary" : "", selected ? "已选用" : "选用并下载");
      button.type = "button"; button.disabled = !!selected;
      button.addEventListener("click", () => selectMusic(prefix, item, button));
      actions.append(button);
      row.append(actions);
      box.append(row);
    }
  }
  async function searchMusic(prefix) {
    const input = $(`${prefix}-music-q`), button = $(`${prefix}-music-search-btn`);
    const q = input.value.trim();
    if (!q) { setStatus(`${prefix}-music-status`, "请输入歌名、歌手或音乐分享链接。", "error"); input.focus(); return; }
    const sources = [...document.querySelectorAll(`#${prefix}-music-sources input:checked`)].map((x) => x.value);
    if (!sources.length) { setStatus(`${prefix}-music-status`, "请至少勾选一个音乐平台。", "error"); return; }
    button.disabled = true;
    setStatus(`${prefix}-music-status`, `正在搜索 ${sources.map(sourceLabel).join(" / ")}…`);
    $(`${prefix}-music-results`).replaceChildren();
    try {
      const params = new URLSearchParams({ q, limit: "8" });
      sources.forEach((s) => params.append("sources", s));
      const res = await api("/api/crawler/music/search?" + params.toString());
      state[prefix].musicMeta = { results: res.results || [], warnings: res.warnings || [] };
      renderMusicStatus(prefix, res, (res.results || []).length);
      renderMusicResults(prefix);
    } catch (err) {
      state[prefix].musicMeta = { results: [], warnings: [] };
      setStatus(`${prefix}-music-status`, err.message, "error");
    } finally {
      button.disabled = false;
    }
  }
  async function selectMusic(prefix, item, button) {
    const old = button.textContent;
    button.disabled = true; button.textContent = "下载中…";
    setStatus(`${prefix}-music-status`, `正在下载《${item.name}》…`);
    try {
      const rec = await api("/api/crawler/music/download", { method: "POST", data: {
        id: item.id, source: item.source, name: item.name, artist: item.artist || "",
        album: item.album || "", duration: item.duration || 0, cover: item.cover || "", extra: item.extra || {},
      } });
      state[prefix].music = rec;
      const nextMode = prefix === "edit" ? "mix" : "track";
      const radio = document.querySelector(`input[name="${prefix}-audio-mode"][value="${nextMode}"]`);
      if (radio) radio.checked = true;
      state[prefix].musicMode = nextMode;
      setStatus(`${prefix}-music-status`, `已下载并选用：${rec.name}${rec.artist ? " · " + rec.artist : ""}${rec.note ? "（" + rec.note + "）" : ""}`);
      renderMusicResults(prefix);
      renderSelectedMusic(prefix);
      scheduleSaveCrawlerState();
    } catch (err) {
      button.disabled = false; button.textContent = old;
      setStatus(`${prefix}-music-status`, err.message, "error");
    }
  }
  function renderSelectedMusic(prefix) {
    const panel = $(`${prefix}-music-selected`), audio = $(`${prefix}-music-audio`);
    if (!panel || !audio) return;
    const music = state[prefix].music;
    const mode = currentMode(prefix);
    state[prefix].musicMode = mode;
    if (!music) {
      panel.hidden = true; panel.replaceChildren();
      audio.hidden = true; audio.removeAttribute("src"); audio.load?.();
      return;
    }
    panel.hidden = false;
    panel.replaceChildren();
    const main = make("div", "crawl-selected-main");
    main.append(make("div", "crawl-selected-title", `已选配乐：${music.name}${music.artist ? " — " + music.artist : ""}`));
    main.append(make("div", "crawl-selected-meta", `${music.source_label || sourceLabel(music.source)} · ${fmtDuration(music.duration)} · ${fmtMB(music.bytes)}${music.ext ? " · " + String(music.ext).toUpperCase() : ""}`));
    if (music.note) main.append(make("div", "crawl-warning", music.note));
    if (mode !== "track" && mode !== "mix") main.append(make("div", "crawl-warning", `当前模式为“${modeLabel(mode)}”，所选配乐不会进入成片；如需使用请切换到“保留原声 + 所选配乐（混音）”或“仅用所选配乐”。`));
    panel.append(main);
    const actions = make("div", "crawl-selected-actions");
    const link = make("a", "", "下载音频");
    link.href = music.url; link.target = "_blank"; link.rel = "noreferrer";
    const remove = make("button", "", "移除");
    remove.type = "button";
    remove.addEventListener("click", () => {
      state[prefix].music = null;
      const radio = document.querySelector(`input[name="${prefix}-audio-mode"][value="${prefix === "edit" ? "original" : "auto"}"]`);
      if (radio) radio.checked = true;
      state[prefix].musicMode = currentMode(prefix);
      setStatus(`${prefix}-music-status`, "已移除所选配乐。");
      renderMusicResults(prefix);
      renderSelectedMusic(prefix);
      scheduleSaveCrawlerState();
    });
    actions.append(link, remove);
    panel.append(actions);
    if (audio.src !== new URL(music.url, location.href).href) audio.src = music.url;
    audio.hidden = false;
  }
  function getAudio(prefix) {
    const mode = currentMode(prefix);
    const music = state[prefix].music;
    if ((mode === "track" || mode === "mix") && !music) {
      throw Error("请先在配乐搜索结果中选用一首音乐，或切换为“不配乐/自动配乐”。");
    }
    return { audio_mode: mode, music_id: (mode === "track" || mode === "mix") && music ? music.music_id : "" };
  }
  function applyAudioConfig(prefix, audio) {
    if (!audio) return;
    const mode = ["auto", "track", "original", "mix"].includes(audio.audio_mode) ? audio.audio_mode : currentMode(prefix);
    const radio = document.querySelector(`input[name="${prefix}-audio-mode"][value="${mode}"]`);
    if (radio) radio.checked = true;
    state[prefix].musicMode = mode;
    if (audio.music && audio.music.music_id) {
      state[prefix].music = { ...audio.music, url: audio.music.url || `/api/crawler/music/file/${audio.music.music_id}` };
    }
    renderSelectedMusic(prefix);
  }

  // ----------------------------------------------------------------- novels
  function initNovel() {
    const button = $("novel-search-btn"), input = $("novel-q");
    if (!button || !input) return;
    button.addEventListener("click", searchNovels);
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); searchNovels(); }
    });
  }
  async function searchNovels() {
    const button = $("novel-search-btn"), input = $("novel-q");
    const q = input.value.trim();
    if (!q) { setStatus("novel-search-status", "请输入书名或作者。", "error"); input.focus(); return; }
    button.disabled = true;
    setStatus("novel-search-status", "正在跨书源搜索小说…（首次可能需要几秒）");
    $("novel-results").replaceChildren();
    $("novel-detail").hidden = true;
    const jobBox = $("novel-job"); if (jobBox) jobBox.hidden = true;
    try {
      const res = await api("/api/crawler/novels/search?q=" + encodeURIComponent(q) + "&limit=10");
      state.novel.results = res.results || [];
      state.novel.warnings = res.warnings || [];
      renderNovelResults();
    } catch (err) {
      setStatus("novel-search-status", err.message, "error");
    } finally {
      button.disabled = false;
    }
  }
  function renderNovelResults() {
    const box = $("novel-results");
    box.replaceChildren();
    const rows = state.novel.results;
    if (!rows.length) {
      setStatus("novel-search-status", "没有找到相关小说，换个书名或作者试试。", "warn");
      box.append(make("div", "crawl-empty", "未找到作品"));
      return;
    }
    setStatus("novel-search-status", `找到 ${rows.length} 部作品。选择书源后点击“查看章节”。`);
    for (const warning of (state.novel.warnings || [])) {
      box.append(make("div", "crawl-status crawl-warning", "部分书源提示：" + warning));
    }
    for (const item of rows) {
      const row = make("div", "crawl-row");
      const main = make("div", "crawl-row-main");
      main.append(make("div", "crawl-row-title", item.title));
      const bits = [item.author ? "作者：" + item.author : "", `${item.source_count || 1} 个来源`, item.latest_chapter ? "最新：" + item.latest_chapter : ""].filter(Boolean).join(" · ");
      main.append(make("div", "crawl-row-meta", bits));
      if (item.description) main.append(make("div", "crawl-row-desc", item.description));
      row.append(main);
      const actions = make("div", "crawl-row-actions");
      const variants = item.variants && item.variants.length ? item.variants : [{ site: item.site, book_id: item.book_id, source_label: item.source_label }];
      let select = null;
      if (variants.length > 1) {
        select = document.createElement("select");
        select.className = "crawl-variant";
        select.title = "选择书源";
        variants.forEach((variant, index) => {
          const option = document.createElement("option");
          option.value = String(index);
          option.textContent = `${variant.source_label || variant.site} · ${variant.book_id}${index === 0 ? " · 推荐完整源" : ""}`;
          select.append(option);
        });
        main.append(select);
      }
      const button = make("button", "crawl-primary", "查看章节");
      button.type = "button";
      button.addEventListener("click", () => {
        const variant = variants[select ? Number(select.value) : 0] || variants[0];
        openNovelDetail({ site: variant.site, book_id: variant.book_id, title: item.title, author: item.author, source_label: variant.source_label || item.source_label });
      });
      actions.append(button);
      row.append(actions);
      box.append(row);
    }
  }
  async function openNovelDetail(ref) {
    const token = ++state.novel.detailToken;
    state.novel.current = ref;
    state.novel.detail = null;
    const panel = $("novel-detail");
    panel.hidden = false;
    panel.replaceChildren(make("div", "crawl-status", `正在加载《${ref.title}》的目录…`));
    const jobBox = $("novel-job"); if (jobBox) { jobBox.hidden = true; jobBox.replaceChildren(); }
    try {
      const detail = await api(`/api/crawler/novels/detail?site=${encodeURIComponent(ref.site)}&book_id=${encodeURIComponent(ref.book_id)}`);
      if (token !== state.novel.detailToken) return;
      state.novel.detail = detail;
      // The backend may have switched to a same-title complete source; keep the
      // selected ref aligned so chapter ids and the download request match.
      state.novel.current = { ...ref, site: detail.site || ref.site, book_id: detail.book_id || ref.book_id,
        source_label: detail.source_label || ref.source_label };
      renderNovelDetail(detail);
    } catch (err) {
      if (token !== state.novel.detailToken) return;
      panel.replaceChildren(make("div", "crawl-status error", err.message));
    }
  }
  function selectedChapterIds() {
    return [...document.querySelectorAll("#novel-detail .crawl-chapter input:not(:disabled):checked")].map((x) => x.value);
  }
  function updateNovelSelectionUi() {
    const total = state.novel.detail ? state.novel.detail.chapters.filter((c) => !c.locked).length : 0;
    const chosen = selectedChapterIds().length;
    const count = $("novel-selected-count");
    if (count) count.textContent = `已选 ${chosen} / ${total} 章`;
    const selectAll = $("novel-select-all");
    if (selectAll) {
      selectAll.checked = total > 0 && chosen === total;
      selectAll.indeterminate = chosen > 0 && chosen < total;
    }
    for (const id of ["novel-download-selected", "novel-fill-selected"]) {
      const button = $(id); if (button) button.disabled = chosen === 0;
    }
  }
  function renderNovelDetail(detail) {
    const panel = $("novel-detail");
    panel.replaceChildren();
    const head = make("div", "crawl-detail-head");
    const info = make("div");
    info.append(make("div", "crawl-detail-title", detail.title));
    const metaBits = [detail.author ? "作者：" + detail.author : "", detail.source_label, `${detail.total} 章（可下载 ${detail.chapters.filter((c) => !c.locked).length} 章）`].filter(Boolean).join(" · ");
    info.append(make("div", "crawl-detail-meta", metaBits));
    if (detail.description) info.append(make("div", "crawl-row-desc", detail.description));
    if (detail.switched_from) {
      info.append(make("div", "crawl-warning", `原书源（${detail.switched_from.site}）获取失败，已自动切换到 ${detail.source_label} 同名书源。`));
    }
    for (const warning of (detail.warnings || [])) info.append(make("div", "crawl-warning", warning));
    if (detail.variants && detail.variants.length > 1) {
      const recommended = detail.variants[0];
      if (detail.site === recommended.site && detail.book_id === recommended.book_id) {
        info.append(make("div", "crawl-note", `当前使用推荐的完整正文源：${recommended.source_label || recommended.site}；如该来源缺少章节，可在搜索结果中手动切换其他书源。`));
      } else {
        info.append(make("div", "crawl-note", `当前来源：${detail.source_label}；推荐完整正文源：${recommended.source_label || recommended.site}（若正文被截断可重新搜索并选择推荐源）。`));
      }
    }
    head.append(info);
    panel.append(head);

    const selectbar = make("div", "crawl-selectbar");
    const allLabel = make("label");
    const selectAll = document.createElement("input");
    selectAll.type = "checkbox"; selectAll.id = "novel-select-all";
    allLabel.append(selectAll, make("span", "", "全选可下载章节"));
    const count = make("span", "", "已选 0 章"); count.id = "novel-selected-count";
    selectbar.append(allLabel, count);
    panel.append(selectbar);

    const actions = make("div", "crawl-detail-actions");
    const downloadSelected = make("button", "crawl-primary", "下载所选章节并填入正文");
    downloadSelected.type = "button"; downloadSelected.id = "novel-download-selected";
    const fillAll = make("button", "", "下载全部章节并填入正文");
    fillAll.type = "button"; fillAll.id = "novel-download-all";
    actions.append(downloadSelected, fillAll);
    panel.append(actions);
    panel.append(make("div", "crawl-note", "下载完成后会把完整内容填入小说正文框（最多 500000 字，超出部分请下载完整 TXT）；“下载全部”会跳过受限章节，并自动检测、补全被书源截断的正文。"));

    const list = make("div", "crawl-chapters");
    detail.chapters.forEach((chapter, index) => {
      const label = make("label", "crawl-chapter" + (chapter.locked ? " locked" : ""));
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox"; checkbox.value = chapter.id; checkbox.disabled = !!chapter.locked;
      const text = make("span", "", `${chapter.order || index + 1}. ${chapter.title}`);
      label.append(checkbox, text);
      if (chapter.locked) label.append(make("small", "", "受限"));
      list.append(label);
    });
    panel.append(list);

    selectAll.addEventListener("change", () => {
      panel.querySelectorAll(".crawl-chapter input:not(:disabled)").forEach((box) => { box.checked = selectAll.checked; });
      updateNovelSelectionUi();
    });
    list.addEventListener("change", updateNovelSelectionUi);
    downloadSelected.addEventListener("click", () => startNovelDownload(false, true));
    fillAll.addEventListener("click", () => startNovelDownload(true, true));
    updateNovelSelectionUi();
  }
  function setNovelButtonsDisabled(disabled) {
    for (const id of ["novel-download-selected", "novel-fill-selected", "novel-download-all"]) {
      const button = $(id); if (button) button.disabled = disabled;
    }
    if (!disabled) updateNovelSelectionUi();
  }
  function fillNovelResult(result) {
    const modeNovel = $("mode-novel");
    if (modeNovel && $("novel-fields") && $("novel-fields").hidden) modeNovel.click();
    const story = $("story"), title = $("title");
    if (story) {
      story.value = result.fill_text || result.text || "";
      story.dispatchEvent(new Event("input", { bubbles: true }));
    }
    if (title && !title.value.trim()) title.value = result.title || "";
  }
  async function startNovelDownload(allChapters, allowFill) {
    const detail = state.novel.detail, ref = state.novel.current;
    if (!detail || !ref) return;
    const ids = selectedChapterIds();
    if (!allChapters && !ids.length) {
      setStatus("novel-search-status", "请先勾选要下载的章节。", "error");
      return;
    }
    const jobBox = $("novel-job");
    jobBox.hidden = false; jobBox.replaceChildren();
    const ui = progressBox(allChapters ? `下载《${detail.title}》全部章节` : `下载《${detail.title}》所选 ${ids.length} 章`);
    jobBox.append(ui.box);
    const token = ++state.novel.jobToken;
    setNovelButtonsDisabled(true);
    const isCurrent = () => token === state.novel.jobToken;
    try {
      const created = await api("/api/crawler/novels/download", { method: "POST", data: {
        site: ref.site, book_id: ref.book_id, chapter_ids: allChapters ? [] : ids, all: !!allChapters,
      } });
      const job = await waitJob(created.job_id, (j) => { if (isCurrent()) paintProgress(ui, allChapters ? `下载全部章节：${detail.title}` : `下载所选 ${ids.length} 章`, j); }, isCurrent);
      if (!job || !isCurrent()) return;
      const result = job.result;
      paintProgress(ui, `《${result.title}》下载完成`, job);
      ui.note.replaceChildren();
      let summary = `成功 ${result.chapters_ok}/${result.chapters_total} 章，共 ${result.chars} 字`;
      if (result.chapters_failed) summary += `，失败 ${result.chapters_failed} 章`;
      if (result.skipped_locked) summary += `，跳过受限 ${result.skipped_locked} 章`;
      ui.note.append(make("div", "", summary));
      for (const warning of (result.warnings || [])) {
        ui.note.append(make("div", "crawl-warning", warning));
      }
      const link = make("a", "", `下载 TXT（${result.filename}）`);
      link.href = result.download_url; link.setAttribute("download", "");
      ui.note.append(link);
      if (allowFill) {
        fillNovelResult(result);
        const shown = result.fill_text ? result.fill_text.length : 0;
        ui.note.append(make("div", "", result.truncated ? `正文框已填入前 ${shown} 字（上限 ${result.story_limit || 500000}）；完整 ${result.chars} 字请下载 TXT。` : `已把完整 ${shown} 字填入小说正文框。`));
      }
      if (result.errors && result.errors.length) {
        ui.note.append(make("div", "crawl-warning", "部分章节失败：" + result.errors.slice(0, 3).map((e) => `${e.title || e.id}（${e.error}）`).join("；")));
      }
    } catch (err) {
      if (!isCurrent()) return;
      ui.box.classList.add("warn");
      ui.note.replaceChildren();
      ui.note.append(make("div", "crawl-warning", "下载失败：" + err.message));
    } finally {
      if (isCurrent()) setNovelButtonsDisabled(false);
    }
  }

  // --------------------------------------------------------- movies & clips
  function initEdit() {
    const button = $("edit-movie-search-btn"), input = $("edit-movie-q");
    if (button && input) {
      button.addEventListener("click", searchEditMovies);
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") { event.preventDefault(); searchEditMovies(); }
      });
    }
    const clipButton = $("edit-clip-search-btn");
    if (clipButton) clipButton.addEventListener("click", startClipSearch);
    const prompt = $("edit-character-prompt");
    if (prompt) {
      prompt.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); startClipSearch(); }
      });
    }
  }
  async function searchEditMovies() {
    const button = $("edit-movie-search-btn"), input = $("edit-movie-q");
    const q = input.value.trim();
    if (!q) { setStatus("edit-movie-status", "请输入电影名或视频链接。", "error"); input.focus(); return; }
    button.disabled = true;
    setStatus("edit-movie-status", "正在搜索完整版正片…（LibreTV 采集源优先，通常 2–8 秒；下载由 yt-dlp 完成）");
    $("edit-movie-results").replaceChildren();
    try {
      const res = await api("/api/crawler/movies/search?q=" + encodeURIComponent(q) + "&limit=8");
      state.edit.movieResults = res;
      renderMovieResults(res);
      scheduleSaveCrawlerState();
    } catch (err) {
      setStatus("edit-movie-status", err.message, "error");
    } finally {
      button.disabled = false;
    }
  }
  function renderMovieResults(res) {
    const box = $("edit-movie-results");
    box.replaceChildren();
    const providers = res.providers || [];
    const warnings = res.warnings || [];
    const results = res.results || [];
    const providerText = providers.map((p) => `${p.label}${p.status === "error" ? " 失败" : p.status === "empty" ? " 无结果" : p.count !== undefined ? " " + p.count : ""}`).join(" · ");
    if (!results.length) {
      setStatus("edit-movie-status", `没有找到可用的完整版电影${providerText ? "（" + providerText + "）" : ""}。可尝试加上年份或英文原名。`, warnings.length ? "warn" : "");
      box.append(make("div", "crawl-empty", "未找到完整版电影"));
    } else {
      setStatus("edit-movie-status", `找到 ${results.length} 个单集正片候选（${providerText}）。LibreTV 采集源已按片名/年份过滤并排除解说、剧集与预告；点击“下载完整版”，或“仅找片段”跳过全片下载。`, warnings.length ? "warn" : "");
    }
    for (const warning of warnings) box.append(make("div", "crawl-status crawl-warning", warning));
    results.forEach((item) => {
      const row = make("div", "crawl-row");
      if (item.cover) {
        const img = document.createElement("img");
        img.className = "crawl-cover"; img.src = item.cover; img.alt = ""; img.loading = "lazy"; img.referrerPolicy = "no-referrer";
        img.onerror = () => { img.style.display = "none"; };
        row.append(img);
      }
      const main = make("div", "crawl-row-main");
      main.append(make("div", "crawl-row-title", item.title));
      const bits = [item.source_label, item.year || "", item.quality || "", item.duration ? fmtDuration(item.duration) : (item.duration_text || ""), item.source === "cms" ? "" : item.uploader, item.size_bytes ? fmtMB(item.size_bytes) : "", item.full_movie ? "单集正片 · 下载后校验片长" : (item.verified ? "完整版候选" : ""), (item.also_on && item.also_on.length) ? `另见 ${item.also_on.length} 个采集源` : ""].filter(Boolean).join(" · ");
      main.append(make("div", "crawl-row-meta", bits));
      if (item.description) main.append(make("div", "crawl-row-desc", item.description));
      row.append(main);
      const actions = make("div", "crawl-row-actions");
      if (item.local_job_id) {
        const useCached = make("button", "crawl-primary", "使用本机缓存完整版");
        useCached.type = "button";
        useCached.addEventListener("click", () => selectEditMovie(item, false, item.local_job_id));
        actions.append(useCached);
      } else {
        const download = make("button", "crawl-primary", "下载完整版");
        download.type = "button";
        download.addEventListener("click", () => selectEditMovie(item, true));
        actions.append(download);
      }
      const clipOnly = make("button", "", "仅找片段");
      clipOnly.type = "button";
      clipOnly.addEventListener("click", () => selectEditMovie(item, false));
      actions.append(clipOnly);
      row.append(actions);
      box.append(row);
    });
  }
  function renderSelectedMovie() {
    const panel = $("edit-movie-selected");
    const movie = state.edit.movie;
    if (!panel) return;
    if (!movie) { panel.hidden = true; panel.replaceChildren(); return; }
    panel.hidden = false;
    panel.replaceChildren();
    const main = make("div", "crawl-selected-main");
    main.append(make("div", "crawl-selected-title", `当前电影：${movie.title}`));
    const bits = [movie.source_label, movie.duration ? fmtDuration(movie.duration) : "", movie.uploader || "", movie.year || ""].filter(Boolean).join(" · ");
    main.append(make("div", "crawl-selected-meta", bits));
    const downloaded = state.edit.movieDownloaded;
    if (state.edit.movieJobId && downloaded) {
      const extra = downloaded.subtitles ? "已获取字幕，将优先用字幕定位角色片段。" : "将直接使用多模态视觉模型在原片中定位多角色高清镜头（绝不丢弃原片）。";
      main.append(make("div", "crawl-status", `完整版已就绪：${fmtMB(downloaded.size_bytes)} · ${fmtDuration(downloaded.duration_s)} · ${extra}`));
    } else if (state.edit.movieDownloadState && state.edit.movieDownloadState.status === "running") {
      const ui = progressBox("正在下载完整版电影");
      paintProgress(ui, "正在下载完整版电影", state.edit.movieDownloadState);
      panel.append(main, ui.box);
      return;
    } else if (state.edit.movieDownloadState && state.edit.movieDownloadState.status === "failed") {
      main.append(make("div", "crawl-status crawl-warning", "完整版下载未完成：" + (state.edit.movieDownloadState.error || "未知错误") + "。仍可继续用平台片段检索。"));
    } else {
      main.append(make("div", "crawl-status", "未下载完整片：将直接从哔哩哔哩等平台检索角色片段。"));
    }
    panel.append(main);
  }
  function selectEditMovie(item, download, cachedJobId = "") {
    state.edit.movie = item;
    state.edit.movieJobId = cachedJobId || "";
    state.edit.movieDownloaded = cachedJobId ? {
      job_id: cachedJobId, title: item.title, size_bytes: item.local_size_bytes || 0,
      duration_s: item.local_duration_s || item.duration || 0, subtitles: false,
    } : null;
    state.edit.movieDownloadJobId = "";
    state.edit.movieDownloadState = cachedJobId ? { status: "done", progress: 100, message: "命中本机缓存完整版" } : null;
    state.edit.movieToken++;
    state.edit.clips.clear();
    state.edit.clipResult = null;
    state.edit.clipSearchJobId = "";
    state.edit.clipToken++;
    $("edit-clip-results").replaceChildren();
    $("edit-clip-notes").replaceChildren();
    setStatus("edit-clip-status", "");
    renderClipSelection();
    const clipPanel = $("edit-clip-panel");
    clipPanel.hidden = false;
    $("edit-character-prompt").focus();
    renderSelectedMovie();
    scheduleSaveCrawlerState();
    if (download && !cachedJobId) downloadEditMovie(item);
  }
  async function watchMovieDownloadJob(jobId, token, item) {
    const isCurrent = () => token === state.edit.movieToken && state.edit.movie === item;
    try {
      const job = await waitJob(jobId, (j) => {
        if (!isCurrent()) return;
        state.edit.movieDownloadState = { status: j.status, progress: j.progress, message: j.message || "" };
        renderSelectedMovie();
        scheduleSaveCrawlerState();
      }, isCurrent);
      if (!job || !isCurrent()) return;
      state.edit.movieDownloaded = job.result;
      state.edit.movieJobId = job.result.job_id;
      state.edit.movieDownloadJobId = "";
      state.edit.movieDownloadState = { status: "done", progress: 100, message: "完成" };
      renderSelectedMovie();
      scheduleSaveCrawlerState();
    } catch (err) {
      if (!isCurrent()) return;
      state.edit.movieDownloadJobId = "";
      state.edit.movieDownloadState = { status: "failed", progress: 0, message: "", error: err.message };
      renderSelectedMovie();
      scheduleSaveCrawlerState();
    }
  }
  async function downloadEditMovie(item) {
    const token = ++state.edit.movieToken;
    state.edit.movieDownloadState = { status: "running", progress: 2, message: "正在创建下载任务…" };
    renderSelectedMovie();
    scheduleSaveCrawlerState();
    const isCurrent = () => token === state.edit.movieToken && state.edit.movie === item;
    try {
      const created = await api("/api/crawler/movies/download", { method: "POST", data: {
        source: item.source, id: item.id, title: item.title, clip_title: item.clip_title || "",
        url: item.url || item.webpage_url || "",
        duration: item.duration || 0, uploader: item.uploader || "",
        stream_url: item.stream_url || item.play_url || "",
        stream_urls: Array.isArray(item.stream_urls) ? item.stream_urls : [],
        play_url: item.play_url || item.stream_url || "",
        play_from: item.play_from || "",
        direct: !!item.direct,
        source_name: item.source_name || "",
        year: item.year || "",
        stream_candidates: item.stream_candidates || [],
      } });
      if (!isCurrent()) return;
      state.edit.movieDownloadJobId = created.job_id;
      scheduleSaveCrawlerState();
      await watchMovieDownloadJob(created.job_id, token, item);
    } catch (err) {
      if (!isCurrent()) return;
      state.edit.movieDownloadJobId = "";
      state.edit.movieDownloadState = { status: "failed", progress: 0, message: "", error: err.message };
      renderSelectedMovie();
      scheduleSaveCrawlerState();
    }
  }
  async function watchClipSearchJob(jobId, token) {
    const button = $("edit-clip-search-btn");
    const isCurrent = () => token === state.edit.clipToken;
    if (button) button.disabled = true;
    try {
      const job = await waitJob(jobId, (j) => {
        if (!isCurrent()) return;
        setStatus("edit-clip-status", `${j.message || "处理中"}${j.progress != null ? " · " + j.progress + "%" : ""}`);
      }, isCurrent);
      if (!job || !isCurrent()) return;
      state.edit.clipSearchJobId = "";
      state.edit.clipResult = job.result;
      renderClipResults(job.result);
      scheduleSaveCrawlerState();
    } catch (err) {
      if (!isCurrent()) return;
      state.edit.clipSearchJobId = "";
      setStatus("edit-clip-status", err.message, "error");
      scheduleSaveCrawlerState();
    } finally {
      if (isCurrent() && button) button.disabled = false;
    }
  }
  async function startClipSearch() {
    if (!state.edit.movie) {
      setStatus("edit-clip-status", "请先搜索并选择一部电影。", "error");
      return;
    }
    const promptEl = $("edit-character-prompt"), button = $("edit-clip-search-btn");
    const prompt = promptEl.value.trim();
    if (!prompt) { setStatus("edit-clip-status", "请输入要寻找的角色/动作描述，例如“找韦布、于城、黄玲的镜头”。", "error"); promptEl.focus(); return; }
    const token = ++state.edit.clipToken;
    state.edit.clips.clear();
    state.edit.clipResult = null;
    renderClipSelection();
    $("edit-clip-results").replaceChildren();
    $("edit-clip-notes").replaceChildren();
    button.disabled = true;
    setStatus("edit-clip-status", "正在根据提示词定位电影原片角色片段…");
    const isCurrent = () => token === state.edit.clipToken;
    try {
      const created = await api("/api/crawler/movies/clips", { method: "POST", data: {
        movie_job_id: state.edit.movieJobId || "", movie: state.edit.movie, prompt, limit: 12,
      } });
      if (!isCurrent()) return;
      state.edit.clipSearchJobId = created.job_id;
      scheduleSaveCrawlerState();
      await watchClipSearchJob(created.job_id, token);
    } catch (err) {
      if (!isCurrent()) return;
      state.edit.clipSearchJobId = "";
      setStatus("edit-clip-status", err.message, "error");
      button.disabled = false;
      scheduleSaveCrawlerState();
    }
  }
  function renderClipResults(result) {
    const box = $("edit-clip-results"), notes = $("edit-clip-notes");
    box.replaceChildren(); notes.replaceChildren();
    const strategy = { subtitle: "完整版字幕定位", movie_vlm: "电影原片 · 视觉模型多角色定位", bilibili: "B站多角色均衡检索", none: "未找到片段" }[result.strategy] || result.strategy;
    const terms = (result.terms || result.chunks || []).join(" / ");
    setStatus("edit-clip-status", `${strategy} · 找到 ${result.clips.length} 段${terms ? " · 关键词：" + terms : ""}`, result.clips.length ? "" : "warn");
    for (const note of (result.notes || [])) notes.append(make("div", "crawl-status crawl-warning", note));
    if (!result.clips.length) {
      box.append(make("div", "crawl-empty", "没有找到匹配的角色片段；可尝试更具体的角色名 + 动作，或改用已下载的完整版电影。"));
      renderClipSelection();
      return;
    }
    for (const clip of result.clips) {
      const card = make("div", "clip-card");
      if (state.edit.clips.has(clip.clip_id)) card.classList.add("selected");
      const video = document.createElement("video");
      video.controls = true; video.preload = "metadata"; video.playsInline = true;
      video.src = clip.preview_url;
      if (clip.thumb_url) video.poster = clip.thumb_url;
      video.addEventListener("error", () => {
        if (clip.thumb_url && !card.querySelector(".clip-thumb")) {
          const img = document.createElement("img"); img.className = "clip-thumb"; img.src = clip.thumb_url; img.alt = "";
          video.replaceWith(img);
        }
      });
      card.append(video);
      card.append(make("div", "clip-card-title", clip.title));
      const meta = [clip.source_label, clip.duration ? fmtDuration(clip.duration) : "", clip.start_text && ["subtitle", "movie_vlm"].includes(clip.source) ? `${clip.start_text}–${clip.end_text || ""}` : "", clip.uploader || ""].filter(Boolean).join(" · ");
      card.append(make("div", "clip-card-meta", meta));
      if (clip.snippet) card.append(make("div", "clip-card-snippet", clip.snippet));
      const actions = make("div", "clip-card-actions");
      const label = make("label");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox"; checkbox.checked = state.edit.clips.has(clip.clip_id);
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) state.edit.clips.set(clip.clip_id, clip); else state.edit.clips.delete(clip.clip_id);
        card.classList.toggle("selected", checkbox.checked);
        if (checkbox.checked && $("topic") && !$("topic").value.trim()) {
          $("topic").value = `${state.edit.movie ? state.edit.movie.title : (result.movie && result.movie.title) || ""} · 角色片段`.replace(/^ · /, "");
        }
        renderClipSelection();
        scheduleSaveCrawlerState();
      });
      label.append(checkbox, make("span", "", "加入剪辑素材"));
      const link = make("a", "", "下载 MP4");
      link.href = clip.download_url; link.setAttribute("download", "");
      actions.append(label, link);
      card.append(actions);
      box.append(card);
    }
    renderClipSelection();
  }
  function renderClipSelection() {
    const box = $("edit-clip-selection");
    if (!box) return;
    const count = state.edit.clips.size;
    box.hidden = count === 0;
    box.classList.toggle("ready", count >= 2);
    if (!count) { box.replaceChildren(); return; }
    box.replaceChildren();
    const names = [...state.edit.clips.values()].map((c) => c.title).slice(0, 3).join(" / ");
    if (count === 1) {
      box.append(make("div", "", `已选 1 段：${names}。再选至少 1 段，自动剪辑需要至少 2 段片段（与上传文件二选一）。`));
    } else {
      box.append(make("div", "", `已选 ${count} 段，将作为自动剪辑素材（优先于上传文件与 Wikimedia）：${names}${count > 3 ? " …" : ""}`));
    }
  }
  function editPayload() {
    return { ...getAudio("edit"), media_clip_ids: Array.from(state.edit.clips.keys()) };
  }

  // ------------------------------------------------------------------- boot
  initMusic("novel");
  initMusic("edit");
  initNovel();
  initEdit();
  for (const id of ["edit-movie-q", "edit-character-prompt", "edit-music-q", "novel-q", "novel-music-q"]) {
    if ($(id)) $(id).addEventListener("input", scheduleSaveCrawlerState);
  }
  window.addEventListener("pagehide", saveCrawlerStateNow);
  document.querySelectorAll("header nav a, aside.side a.side-link").forEach((a) => a.addEventListener("click", saveCrawlerStateNow));

  (function restoreCrawlerState() {
    try {
      const editSaved = JSON.parse(localStorage.getItem(CRAWL_EDIT_KEY) || "null");
      if (editSaved && $("edit-movie-q")) {
        if (editSaved.movieQ) $("edit-movie-q").value = editSaved.movieQ;
        if (editSaved.characterPrompt && $("edit-character-prompt")) $("edit-character-prompt").value = editSaved.characterPrompt;
        if (editSaved.musicQ && $("edit-music-q")) $("edit-music-q").value = editSaved.musicQ;
        if (editSaved.music) {
          state.edit.music = editSaved.music;
        }
        if (editSaved.musicMode) {
          const r = document.querySelector(`input[name="edit-audio-mode"][value="${editSaved.musicMode}"]`);
          if (r) r.checked = true;
          state.edit.musicMode = editSaved.musicMode;
        }
        renderSelectedMusic("edit");
        if (editSaved.movieResults) {
          state.edit.movieResults = editSaved.movieResults;
          renderMovieResults(editSaved.movieResults);
        }
        if (editSaved.movie) {
          state.edit.movie = editSaved.movie;
          state.edit.movieJobId = editSaved.movieJobId || "";
          state.edit.movieDownloaded = editSaved.movieDownloaded || null;
          state.edit.movieDownloadJobId = editSaved.movieDownloadJobId || "";
          state.edit.movieDownloadState = editSaved.movieDownloadState || null;
          if ($("edit-clip-panel")) $("edit-clip-panel").hidden = false;
          renderSelectedMovie();
          if (state.edit.movieDownloadJobId && state.edit.movieDownloadState?.status === "running") {
            const tok = ++state.edit.movieToken;
            watchMovieDownloadJob(state.edit.movieDownloadJobId, tok, state.edit.movie);
          }
        }
        if (editSaved.clipResult && Array.isArray(editSaved.clipResult.clips)) {
          state.edit.clipResult = editSaved.clipResult;
          const wanted = new Set(editSaved.selectedClipIds || []);
          for (const c of editSaved.clipResult.clips) {
            if (wanted.has(c.clip_id)) state.edit.clips.set(c.clip_id, c);
          }
          renderClipResults(editSaved.clipResult);
        }
        if (editSaved.clipSearchJobId) {
          state.edit.clipSearchJobId = editSaved.clipSearchJobId;
          const tok = ++state.edit.clipToken;
          watchClipSearchJob(editSaved.clipSearchJobId, tok);
        }
      }
      const novelSaved = JSON.parse(localStorage.getItem(CRAWL_NOVEL_KEY) || "null");
      if (novelSaved && $("novel-q")) {
        if (novelSaved.novelQ) $("novel-q").value = novelSaved.novelQ;
        if (novelSaved.musicQ && $("novel-music-q")) $("novel-music-q").value = novelSaved.musicQ;
        if (novelSaved.music) state.novel.music = novelSaved.music;
        if (novelSaved.musicMode) {
          const r = document.querySelector(`input[name="novel-audio-mode"][value="${novelSaved.musicMode}"]`);
          if (r) r.checked = true;
          state.novel.musicMode = novelSaved.musicMode;
        }
        renderSelectedMusic("novel");
      }
    } catch (_) {}
  })();

  window.StoryCrawler = {
    novelAudio: () => getAudio("novel"),
    editPayload,
    applyNovelAudio: (audio) => { applyAudioConfig("novel", audio); scheduleSaveCrawlerState(); },
    applyEditAudio: (audio) => { applyAudioConfig("edit", audio); scheduleSaveCrawlerState(); },
    clipCount: () => state.edit.clips.size,
    saveNow: saveCrawlerStateNow,
  };
})();
