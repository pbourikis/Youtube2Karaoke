"use strict";
const $ = (id) => document.getElementById(id);
const token = document.querySelector("meta[name=kyma-token]").content;
const video = $("video"),
  guide = $("guide");
const languages = {
  el: "Ελληνικά",
  en: "Αγγλικά",
  es: "Ισπανικά",
  multi: "Τρεις γλώσσες",
  auto: "Έτοιμοι στίχοι",
};
const themes = {
  random: ["Τυχαίο"],
  violet: ["Βιολετί", "#8750d6", "#351d68", "#d05499"],
  ocean: ["Ωκεανός", "#3677d9", "#123760", "#19b6ac"],
  plum: ["Δαμάσκηνο", "#d7538f", "#561a43", "#8552c5"],
  forest: ["Πετρόλ", "#11af95", "#07443b", "#386fb5"],
  night: ["Νύχτα", "#7157dc", "#242458", "#3f8ddd"],
  ember: ["Ηλιοβασίλεμα", "#e57243", "#512038", "#a83e65"],
};
let mode = "youtube",
  theme = "random",
  project = null,
  jobTimer,
  editing = false;
function icon(name) {
  const shape = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const link = document.createElementNS(shape.namespaceURI, "use");
  link.setAttribute("href", "#" + name);
  shape.append(link);
  return shape;
}
function clock(seconds) {
  const t = Math.floor(seconds || 0);
  return Math.floor(t / 60) + ":" + String(t % 60).padStart(2, "0");
}
function gauge(input) {
  input.style.setProperty("--value", (100 * input.value) / Math.max(1, Number(input.max)) + "%");
}
function notice(message = "", target = "error") {
  $(target).textContent = message;
  $(target).hidden = !message;
}
async function request(path, data, file) {
  const options = { headers: { "X-Kyma-Token": token } };
  if (data) {
    options.method = "POST";
    if (file) {
      const metadata = new TextEncoder().encode(JSON.stringify(data));
      options.headers["X-Kyma-Metadata-Size"] = String(metadata.length);
      options.body = new Blob([metadata, file], { type: "application/octet-stream" });
    } else {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(data);
    }
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("Δεν υπάρχει σύνδεση με το Κύμα. Έλεγξε ότι τρέχει το πρόγραμμα.");
  }
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error || "Η ενέργεια δεν ολοκληρώθηκε.");
  return answer;
}

function sourceSelection(next) {
  mode = next;
  for (const button of document.querySelectorAll("[data-mode]"))
    button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
  $("urlBox").hidden = mode !== "youtube";
  $("localBox").hidden = mode !== "local";
  $("demoBox").hidden = $("demoNote").hidden = mode !== "demo";
  $("url").required = mode === "youtube";
  $("file").required = mode === "local";
  $("asr").hidden = $("audioSettings").hidden = mode === "demo";
  $("generate").querySelector("span").textContent =
    mode === "demo" ? "Δημιουργία δείγματος" : "Δημιουργία καραόκε";
  notice();
}
for (const button of document.querySelectorAll("[data-mode]"))
  button.onclick = () => sourceSelection(button.dataset.mode);
$("file").onchange = () => {
  $("filename").textContent = $("file").files[0]?.name || "Επίλεξε ή σύρε αρχείο ήχου ή βίντεο";
};
$("vocals").oninput = () => {
  gauge($("vocals"));
  $("voiceVal").textContent = $("vocals").value + "%";
  $("denoise").disabled = $("vocals").value === "100";
};
for (const [key, [label, light, dark, low]] of Object.entries(themes)) {
  const button = document.createElement("button");
  button.type = "button";
  button.title = label;
  button.setAttribute("aria-label", label);
  button.setAttribute("aria-pressed", String(key === theme));
  if (light) {
    button.style.setProperty("--light", light);
    button.style.setProperty("--dark", dark);
    button.style.setProperty("--low", low);
  }
  button.append(icon(key === "random" ? "shuffle" : "check"));
  button.onclick = () => {
    theme = key;
    $("themeName").textContent = label;
    for (const item of $("themes").children) item.setAttribute("aria-pressed", String(item === button));
  };
  $("themes").append(button);
  $("editTheme").add(new Option(label, key));
}
function playButton() {
  const paused = video.paused;
  $("toggle").replaceChildren(icon(paused ? "play" : "pause"));
  $("toggle").setAttribute("aria-label", paused ? "Αναπαραγωγή" : "Παύση");
}
function syncPlayer() {
  const duration = Number.isFinite(video.duration) ? video.duration : 0;
  $("length").textContent = clock(duration);
  $("elapsed").textContent = clock(video.currentTime);
  $("seek").max = duration;
  $("seek").value = video.currentTime;
  gauge($("seek"));
}
$("toggle").onclick = video.onclick = async () => {
  if (!video.paused) {
    video.pause();
    return;
  }
  try {
    await video.play();
  } catch {
    notice("Η αναπαραγωγή MP4 χρειάζεται browser με υποστήριξη H.264 και AAC.");
  }
};
$("sound").onclick = () => {
  video.muted = !video.muted;
  $("sound").replaceChildren(icon(video.muted ? "mute" : "volume"));
  $("sound").setAttribute("aria-label", video.muted ? "Ήχος" : "Σίγαση");
};
$("expand").onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else if (video.requestFullscreen) await video.requestFullscreen();
    else if (video.webkitEnterFullscreen) video.webkitEnterFullscreen();
  } catch {
    notice("Δεν υποστηρίζεται η πλήρης οθόνη.");
  }
};
document.addEventListener("fullscreenchange", () => {
  video.controls = document.fullscreenElement === video;
});
video.onplay = video.onpause = playButton;
video.ontimeupdate = video.onloadedmetadata = syncPlayer;
$("seek").oninput = () => {
  video.currentTime = Number($("seek").value);
  gauge($("seek"));
};
syncPlayer();

function busy(active) {
  $("setup").disabled = active;
  $("generate").hidden = active;
  $("job").hidden = !active;
  $("library").disabled = $("editBtn").disabled = $("reset").disabled = active;
  for (const button of $("themes").children) button.disabled = active;
  $("cancel").disabled = false;
}
function progress(percent, message) {
  $("step").textContent = message;
  $("percent").textContent = Math.floor(percent) + "%";
  $("progress").value = percent;
}
function sample() {
  project = null;
  video.pause();
  video.poster = "/poster.jpg";
  video.src = "/sample.mp4";
  $("preview-title").textContent = "Προεπισκόπηση";
  $("badge").textContent = "Δείγμα";
  $("badge").classList.remove("done");
  $("result").hidden = true;
  $("themeBox").hidden = false;
}
async function showProject(id) {
  const data = await request("/api/project/" + id);
  project = { ...data, id };
  const base = "/files/" + id + "/";
  video.pause();
  video.removeAttribute("poster");
  video.src = base + "karaoke.mp4?v=" + Date.now();
  $("preview-title").textContent = data.title;
  $("badge").textContent = "Έτοιμο";
  $("badge").classList.add("done");
  $("result").hidden = false;
  $("themeBox").hidden = true;
  for (const [element, name] of Object.entries({
    download: "karaoke.mp4",
    flac: "music.flac",
    lrc: "lyrics.lrc",
    json: "lyrics.json",
  }))
    $(element).href = base + name + "?download=1";
  $("about").textContent = [
    languages[data.language],
    data.height + "p",
    data.words.length + " λέξεις",
    themes[data.theme]?.[0],
  ]
    .filter(Boolean)
    .join("  ·  ");
  $("alignmentInfo").textContent = reportText(data.alignment);
  $("alignmentInfo").hidden = !$("alignmentInfo").textContent;
  $("savedPath").textContent = "Αποθήκευση · " + data.folder;
  if (window.innerWidth <= 860) $("preview-title").scrollIntoView({ block: "start" });
}
function failure(error) {
  busy(false);
  if (editing && project) {
    if (!$("editor").open) $("editor").showModal();
    notice(error.message, "validation");
    video.src = "/files/" + project.id + "/karaoke.mp4";
  } else {
    notice(error.message);
    $("error").scrollIntoView({ block: "nearest" });
  }
  editing = false;
}
async function poll(fromLoad = false) {
  clearTimeout(jobTimer);
  try {
    const status = await request("/api/status");
    if (status.state === "running") {
      if (fromLoad) busy(true);
      progress(status.percent, status.message);
      jobTimer = setTimeout(() => poll(), 600);
    } else if (status.state === "aligned") {
      busy(false);
      if (!fromLoad && project && project.id === status.id) {
        editing = false;
        showWords(status.changes.words, status.changes.alignment);
        $("editor").showModal();
      }
    } else if (status.state === "done") {
      busy(false);
      editing = false;
      await showProject(status.id);
    } else if (status.state === "error" && !fromLoad) {
      failure(new Error(status.message));
    } else busy(false);
  } catch (error) {
    failure(error);
  }
}
$("create").onsubmit = async (event) => {
  event.preventDefault();
  const options = {
    language: mode === "demo" ? "auto" : $("lang").value,
    vocals: mode === "demo" ? 0 : Number($("vocals").value),
    model: $("model").value,
    height: Number($("height").value),
    title: $("title").value.trim(),
    theme,
    denoise: $("denoise").checked,
  };
  notice();
  video.pause();
  busy(true);
  progress(0, mode === "local" ? "Ανάγνωση αρχείου" : "Προετοιμασία");
  try {
    if (mode === "local") {
      const file = $("file").files[0];
      if (!file || file.size > 2 * 1024 ** 3) throw new Error("Επίλεξε ένα αρχείο έως 2 GB.");
      await request("/api/local", { name: file.name, options, reference: selection }, file);
    } else
      await request("/api/new", {
        source: $("url").value.trim(),
        demo: mode === "demo",
        options,
        reference: mode === "demo" ? {} : selection,
      });
    await poll();
  } catch (error) {
    failure(error);
  }
};
$("cancel").onclick = async () => {
  try {
    $("cancel").disabled = true;
    await request("/api/cancel", {});
    $("step").textContent = "Ακύρωση μετά το τρέχον βήμα…";
  } catch (error) {
    notice(error.message);
  }
};
$("reset").onclick = () => {
  $("create").reset();
  selectionVersion = null;
  setSelection({});
  $("vocals").oninput();
  $("file").onchange();
  $("themes").firstElementChild.click();
  sourceSelection("youtube");
  sample();
  $("url").focus();
};
document
  .querySelectorAll(".close")
  .forEach((button) => (button.onclick = () => button.closest("dialog").close()));
$("helpBtn").onclick = () => $("helpDialog").showModal();
$("library").onclick = async () => {
  try {
    const rows = await request("/api/projects");
    const list = $("projectList");
    list.replaceChildren();
    if (rows.length === 0) {
      const hint = document.createElement("p");
      hint.textContent = "Εδώ θα βρεις όσα βίντεο δημιουργήσεις. Για αρχή μπορείς να δοκιμάσεις το Δείγμα.";
      list.append(hint);
    }
    for (const row of rows) {
      const button = document.createElement("button");
      button.className = "project";
      const title = document.createElement("span");
      title.textContent = row.name;
      const duration = document.createElement("time");
      duration.textContent = clock(row.duration);
      button.append(icon("music"), title, duration, icon("right"));
      button.onclick = async () => {
        $("libraryDialog").close();
        notice();
        try {
          await showProject(row.id);
        } catch (error) {
          notice(error.message);
        }
      };
      list.append(button);
    }
    $("libraryDialog").showModal();
  } catch (error) {
    notice(error.message);
  }
};

// The editor listens to the original mix on the same timeline as the export.
let stopAt = null;
function rowButton(name, label, listener) {
  const button = document.createElement("button");
  button.setAttribute("aria-label", label);
  button.title = label;
  button.append(icon(name));
  button.onclick = listener;
  return button;
}
function rowInput(type, label, value, key) {
  const field = document.createElement("input");
  field.type = type;
  field.setAttribute("aria-label", label);
  field.title = label;
  field.className = key;
  if (type === "checkbox") field.checked = value;
  else {
    field.value = value;
    if (type === "text") field.maxLength = 160;
    else {
      field.step = ".001";
      field.min = 0;
      field.max = project.duration;
    }
  }
  return field;
}
function rowFor(w) {
  const row = document.createElement("div");
  row.className = "word-row";
  row.dataset.timing = w.timing || "edited";
  row.oninput = () => {
    row.dataset.timing = "edited";
    updateReport();
  };
  const text = rowInput("text", "Λέξη", w.text, "text");
  const start = rowInput("number", "Αρχή", w.start, "start");
  const end = rowInput("number", "Τέλος", w.end, "end");
  const line = rowInput("checkbox", "Αλλαγή γραμμής μετά τη λέξη", w.break_after, "line");
  const play = rowButton("play", "Ακρόαση", async () => {
    const offset = Number($("offset").value);
    guide.currentTime = Math.max(0, Number(start.value) + offset - 0.15);
    stopAt = Number(end.value) + offset + 0.15;
    try {
      await guide.play();
    } catch {
      notice("Δεν είναι διαθέσιμη η ακρόαση.", "validation");
    }
  });
  const add = rowButton("plus", "Προσθήκη μετά", () => addAfter(row));
  const remove = rowButton("close", "Αφαίρεση λέξης", () => {
    row.remove();
    updateReport();
  });
  row.append(play, text, start, end, line, add, remove);
  return row;
}
function addAfter(previous) {
  const priorEnd = previous?.querySelector(".end");
  let a = priorEnd ? Number(priorEnd.value) : 0;
  const next = previous?.nextElementSibling;
  const limit = next ? Number(next.querySelector(".start").value) : project.duration;
  let b = Math.min(a + 0.35, limit);
  if (b - a < 0.05 && previous) {
    b = a;
    a = (Number(previous.querySelector(".start").value) + a) / 2;
    priorEnd.value = a.toFixed(3);
  }
  const row = rowFor({ text: "", start: a.toFixed(3), end: b.toFixed(3), break_after: false });
  if (previous) previous.after(row);
  else $("words").append(row);
  row.querySelector(".text").focus();
}
$("addWord").onclick = () => addAfter($("words").lastElementChild);
let highlightFrame = 0,
  activeWord = null;
function followVoice() {
  cancelAnimationFrame(highlightFrame);
  if (stopAt !== null && guide.currentTime >= stopAt) {
    guide.pause();
    stopAt = null;
  }
  const time = guide.currentTime - Number($("offset").value);
  const rows = $("words").children;
  // Binary search stays responsive even for a long track with many words.
  let lo = 0,
    hi = rows.length;
  while (lo < hi) {
    const mid = Math.floor((lo + hi) / 2);
    if (Number(rows[mid].querySelector(".start").value) <= time) lo = mid + 1;
    else hi = mid;
  }
  const row = lo > 0 && time < Number(rows[lo - 1].querySelector(".end").value) ? rows[lo - 1] : null;
  if (activeWord !== row) {
    activeWord?.classList.remove("active");
    activeWord = row;
    row?.classList.add("active");
    if (row && !guide.paused && !$("words").contains(document.activeElement)) {
      const area = $("words").parentNode;
      const panel = area.getBoundingClientRect(),
        selected = row.getBoundingClientRect();
      if (selected.bottom > panel.bottom || selected.top < panel.top + 32)
        area.scrollTop += selected.top - panel.top - panel.height * 0.5;
    }
  }
  if (!guide.paused) highlightFrame = requestAnimationFrame(followVoice);
}
guide.onplay = guide.onseeked = followVoice;
guide.onpause = () => {
  stopAt = null;
  cancelAnimationFrame(highlightFrame);
};
$("editBtn").onclick = () => {
  if (!project) return;
  video.pause();
  notice("", "validation");
  $("offset").value = project.offset;
  $("editTitle").value = project.title;
  $("editTheme").value = project.theme;
  $("listenLabel").textContent = project.guide ? "Ακρόαση αρχικής μίξης με τη φωνή" : "Ακρόαση μουσικής";
  guide.src = "/files/" + project.id + "/" + (project.guide ? "guide.m4a" : "music.flac");
  showWords(project.words, project.alignment);
  $("editor").showModal();
  $("words").parentNode.scrollTop = 0;
};
$("editor").onclose = () => guide.pause();
function editorWords() {
  const words = [];
  let previous = 0;
  const offset = Number($("offset").value);
  if (!Number.isFinite(offset) || Math.abs(offset) > 60)
    return notice("Η μετατόπιση πρέπει να είναι από −60 έως 60 δευτ.", "validation");
  for (const row of $("words").children) {
    const start = row.querySelector(".start").valueAsNumber;
    const end = row.querySelector(".end").valueAsNumber;
    const text = row.querySelector(".text").value.trim();
    if (!text || !(start >= previous && start < end && end <= project.duration + 0.003)) {
      row.scrollIntoView({ block: "nearest" });
      row.querySelector(text ? ".start" : ".text").focus();
      return notice(
        "Λέξη " +
          (words.length + 1) +
          " · Έλεγξε το κείμενο, τη διάρκεια και την επικάλυψη με την προηγούμενη λέξη.",
        "validation",
      );
    }
    words.push({
      text,
      start,
      end,
      break_after: row.querySelector(".line").checked,
      timing: row.dataset.timing,
    });
    previous = end;
  }
  if (!words.length) return notice("Πρόσθεσε τουλάχιστον μία λέξη.", "validation");
  return words;
}
$("saveWords").onclick = async () => {
  const words = editorWords();
  if (!words) return;
  const changes = {
    words,
    offset: Number($("offset").value),
    theme: $("editTheme").value,
    title: $("editTitle").value.trim(),
    alignment: editorStats,
  };
  editing = true;
  $("editor").close();
  video.removeAttribute("src");
  video.load();
  busy(true);
  progress(73, "Εφαρμογή διορθώσεων");
  notice();
  try {
    await request("/api/revise", { id: project.id, changes });
    await poll();
  } catch (error) {
    failure(error);
  }
};

// Users may supply complete lyrics, a short correction or a specific LRCLIB version.
let selection = {},
  selectedVersion = null,
  correcting = false,
  editorStats = {};
let estimateIndex = -1;
const qualities = { word: "Ανά λέξη", line: "Ανά στίχο", plain: "Κείμενο" };
function reportText(stats) {
  if (!stats) return "";
  const parts = [];
  if (stats.lrclib_id) parts.push("LRCLIB #" + stats.lrclib_id);
  if (stats.total) parts.push("Αντιστοίχιση " + stats.matches + "/" + stats.total);
  if (stats.timed) parts.push("Χρόνοι στίχων " + stats.timed);
  if (stats.aligned) parts.push("Με τη φωνή " + stats.aligned);
  if (stats.estimated) parts.push("Εκτιμήσεις " + stats.estimated);
  if (stats.notice) parts.push(stats.notice);
  return parts.join("  ·  ");
}
function updateReport() {
  const count = $("words").querySelectorAll('[data-timing="estimated"]').length;
  editorStats.estimated = count;
  $("report").textContent = reportText(editorStats);
  $("editorReport").hidden = !$("report").textContent;
  $("uncertain").hidden = !count;
}
function showWords(list, stats) {
  editorStats = { ...stats };
  estimateIndex = -1;
  $("words").replaceChildren(...list.map(rowFor));
  $("words").parentNode.scrollTop = 0;
  notice("", "validation");
  updateReport();
}
$("uncertain").onclick = () => {
  const list = $("words").querySelectorAll('[data-timing="estimated"]');
  if (!list.length) return;
  estimateIndex = (estimateIndex + 1) % list.length;
  list[estimateIndex].scrollIntoView({ block: "center" });
  list[estimateIndex].querySelector(".start").focus();
};
function setSelection(ref) {
  selection = ref;
  $("refStatus").textContent = ref.online
    ? "Αυτόματα και online"
    : ref.text
      ? ref.catalog_id
        ? "LRCLIB"
        : ref.partial
          ? "Απόσπασμα"
          : "Δικό μου κείμενο"
      : "Από τη φωνή";
  $("refAction").textContent = ref.online || ref.text ? "Αλλαγή" : "Προσθήκη ή αναζήτηση";
}
function toggleSearch(enabled) {
  $("searchTab").setAttribute("aria-pressed", String(enabled));
  $("pasteTab").setAttribute("aria-pressed", String(!enabled));
  $("pastePanel").hidden = enabled;
  $("searchPanel").hidden = !enabled;
  $("manualSearch").hidden = $("autoSearch").checked;
  $("autoInfo").hidden = !$("autoSearch").checked;
  $("useRef").hidden = enabled && !$("autoSearch").checked;
  $("useRef").textContent = correcting ? "Αντιστοίχιση" : enabled ? "Ενεργοποίηση" : "Χρήση στίχων";
  notice("", "refError");
}
function setReferenceText(value, version = null) {
  selectedVersion = version;
  $("refText").value = value;
  $("sourceCredit").hidden = !version;
  $("sourceCredit").textContent = version
    ? version.artist + " · " + version.title + " · " + qualities[version.quality] + " · LRCLIB"
    : "";
}
function openReference(isEditor) {
  correcting = isEditor;
  const ref = isEditor ? {} : selection;
  guide.pause();
  $("autoSearch").checked = Boolean(ref.online);
  $("fragment").checked = Boolean(ref.partial);
  $("clearRef").hidden = correcting;
  $("candidates").replaceChildren();
  $("refFile").value = "";
  $("artist").value = "";
  const name = isEditor
    ? $("editTitle").value
    : $("title").value || (mode === "local" ? $("file").files[0]?.name.replace(/\.[^.]*$/, "") : "");
  $("query").value = name || "";
  const version = !correcting && ref.catalog_id && selectionVersion;
  setReferenceText(version ? version.text : ref.text || "", version || null);
  toggleSearch(Boolean(ref.online));
  $("referenceDialog").showModal();
}
let selectionVersion = null;
$("referenceBtn").onclick = () => openReference(false);
$("alignBtn").onclick = () => openReference(true);
$("pasteTab").onclick = () => toggleSearch(false);
$("searchTab").onclick = () => toggleSearch(true);
$("autoSearch").onchange = () => toggleSearch(true);
$("refFile").onchange = async () => {
  const file = $("refFile").files[0];
  if (!file) return;
  if (file.size > 500000) return notice("Το αρχείο είναι πολύ μεγάλο για ένα τραγούδι.", "refError");
  const text = await file.text();
  if (text.includes("\ufffd")) return notice("Αποθήκευσε το αρχείο σε UTF-8.", "refError");
  setReferenceText(text);
};
$("refText").oninput = () => {
  if (selectedVersion && $("refText").value.trim() !== selectedVersion.text.trim()) {
    $("sourceCredit").textContent = "Θα συγχρονιστεί το διορθωμένο κείμενο με τη φωνή.";
  }
};
$("lookup").onsubmit = async (event) => {
  event.preventDefault();
  $("searchBtn").disabled = true;
  $("searchBtn").textContent = "Αναζήτηση…";
  $("candidates").replaceChildren();
  notice("", "refError");
  try {
    const rows = await request("/api/search", {
      query: $("query").value.trim(),
      artist: $("artist").value.trim(),
    });
    if (!rows.length) {
      notice("Δεν βρέθηκαν στίχοι. Δοκίμασε τον τίτλο χωρίς καλλιτέχνη ή επικόλλησε το κείμενο.", "refError");
      return;
    }
    const duration = correcting ? project.duration : null;
    if (duration) rows.sort((a, b) => Math.abs(a.duration - duration) - Math.abs(b.duration - duration));
    for (const row of rows) {
      const button = document.createElement("button");
      button.className = "candidate";
      const names = document.createElement("span");
      const title = document.createElement("strong");
      title.textContent = row.title;
      const artist = document.createElement("small");
      artist.textContent = [row.artist, row.album].filter(Boolean).join(" · ");
      names.append(title, artist);
      const time = document.createElement("time");
      time.textContent = row.duration ? clock(row.duration) : "";
      const quality = document.createElement("span");
      quality.textContent = qualities[row.quality];
      button.append(names, time, quality);
      button.onclick = () => {
        setReferenceText(row.text, row);
        $("fragment").checked = false;
        toggleSearch(false);
      };
      $("candidates").append(button);
    }
  } catch (error) {
    notice(error.message, "refError");
  } finally {
    $("searchBtn").disabled = false;
    $("searchBtn").textContent = "Αναζήτηση";
  }
};
$("clearRef").onclick = () => {
  selectionVersion = null;
  setSelection({});
  $("referenceDialog").close();
};
$("useRef").onclick = async () => {
  const online = !$("searchPanel").hidden && $("autoSearch").checked;
  const text = $("refText").value.trim();
  if (!online && !text) return notice("Πρόσθεσε στίχους ή διάλεξε εκτέλεση.", "refError");
  const chosen = selectedVersion && text === selectedVersion.text.trim() ? selectedVersion : null;
  const ref = online
    ? { online: true }
    : {
        text: chosen ? chosen.reference : text,
        partial: $("fragment").checked,
        catalog_id: chosen?.id || null,
      };
  if (!correcting) {
    selectionVersion = chosen;
    setSelection(ref);
    $("referenceDialog").close();
    return;
  }
  $("referenceDialog").close();
  const current = ref.partial ? editorWords() : undefined;
  if (ref.partial && !current) return;
  $("editor").close();
  busy(true);
  editing = true;
  progress(1, "Αντιστοίχιση στίχων");
  try {
    await request("/api/align", { id: project.id, reference: ref, current });
    await poll();
  } catch (error) {
    failure(error);
  }
};
poll(true);
