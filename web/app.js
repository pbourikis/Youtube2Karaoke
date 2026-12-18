"use strict";
const $ = (id) => document.getElementById(id);
const token = document.querySelector("meta[name=kyma-token]").content;
const video = $("video"),
  guide = $("guide");
const languages = {
  el: "Greek",
  en: "English",
  es: "Spanish",
  multi: "Multilingual",
  auto: "Timed lyrics",
};
const themes = {
  random: ["Random"],
  violet: ["Violet", "#8750d6", "#351d68", "#d05499"],
  ocean: ["Ocean", "#3677d9", "#123760", "#19b6ac"],
  plum: ["Plum", "#d7538f", "#561a43", "#8552c5"],
  forest: ["Teal", "#11af95", "#07443b", "#386fb5"],
  night: ["Midnight", "#7157dc", "#242458", "#3f8ddd"],
  ember: ["Sunset", "#e57243", "#512038", "#a83e65"],
};
let mode = "youtube",
  theme = "random",
  project = null,
  jobTimer,
  editing = false;
let track = null;
let pendingRecognition = null;
let trackRequest = 0;
let matchRequest = 0;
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
    throw new Error("Lost the connection to Kyma. Check that the app is running.");
  }
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error || "Could not complete the request.");
  return answer;
}

function sourceSelection(next) {
  mode = next;
  for (const button of document.querySelectorAll("[data-mode]"))
    button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
  $("urlBox").hidden = mode !== "youtube";
  $("spotifyBox").hidden = mode !== "spotify";
  $("localBox").hidden = mode !== "local";
  $("openRecorder").hidden = mode !== "local";
  $("demoBox").hidden = $("demoNote").hidden = mode !== "demo";
  $("url").required = mode === "youtube";
  $("spotifyUrl").required = mode === "spotify" && !track;
  $("file").required = mode === "local";
  $("asr").hidden = $("audioSettings").hidden = mode === "demo";
  updateSource();
  notice();
}
for (const button of document.querySelectorAll("[data-mode]"))
  button.onclick = () => sourceSelection(button.dataset.mode);

function trackName() {
  return track && mode === "spotify"
    ? [track.artist, track.title].filter(Boolean).join(" - ").slice(0, 200)
    : "";
}
function updateSource() {
  $("generate").querySelector("span").textContent =
    mode === "demo" ? "Create demo" : mode === "spotify" && !track ? "Find Spotify track" : "Create karaoke";
  $("title").placeholder = trackName() || "Use the song title";
}
function resetTrack() {
  ++trackRequest;
  ++matchRequest;
  track = null;
  $("spotifyInput").hidden = false;
  $("spotifyResult").hidden = true;
  $("spotifyUrl").required = mode === "spotify";
  $("trackFile").value = $("trackVideo").value = "";
  $("trackAudio").textContent = "Choose a recording you have permission to use.";
  $("matches").replaceChildren();
  $("findTrack").disabled = false;
  $("findTrack").textContent = "Find";
  updateSource();
}
$("url").oninput = () => {
  if (/^(?:(?:https?:\/\/)?open\.spotify\.com\/|spotify:)/i.test($("url").value.trim())) {
    resetTrack();
    $("spotifyUrl").value = $("url").value.trim();
    $("url").value = "";
    sourceSelection("spotify");
    $("spotifyUrl").focus();
  }
};
$("changeTrack").onclick = () => {
  resetTrack();
  notice();
  $("spotifyUrl").select();
};
$("spotifyUrl").oninput = resetTrack;
async function findTrack() {
  if (!$("spotifyUrl").reportValidity() || $("findTrack").disabled) return;
  const seq = ++trackRequest;
  notice();
  $("findTrack").textContent = "Finding…";
  $("findTrack").disabled = true;
  try {
    const data = await request("/api/spotify", { url: $("spotifyUrl").value.trim() });
    if (seq !== trackRequest) return;
    track = data;
    $("spotifyInput").hidden = true;
    $("spotifyResult").hidden = false;
    $("spotifyUrl").required = false;
    $("trackTitle").textContent = data.title;
    $("trackArtist").textContent = [data.artist, data.duration ? clock(data.duration) : ""]
      .filter(Boolean)
      .join(" · ");
    updateSource();
    if (mode === "spotify") $("chooseVideo").focus();
  } catch (error) {
    if (seq === trackRequest && mode === "spotify") notice(error.message);
  } finally {
    if (seq === trackRequest) {
      $("findTrack").disabled = false;
      $("findTrack").textContent = "Find";
    }
  }
}
$("findTrack").onclick = findTrack;
$("trackFile").onchange = () => {
  const file = $("trackFile").files[0];
  if (file) $("trackVideo").value = "";
  $("trackAudio").textContent = file
    ? "File · " + file.name
    : "Choose a recording you have permission to use.";
  notice();
};
$("trackVideo").oninput = () => {
  $("trackFile").value = "";
  $("trackAudio").textContent = $("trackVideo").value.trim()
    ? "Audio from your YouTube link"
    : "Choose a recording you have permission to use.";
  notice();
};
$("recordings").onclose = () => ++matchRequest;
$("chooseVideo").onclick = async () => {
  const seq = ++matchRequest;
  notice();
  $("matches").replaceChildren();
  $("matchingTrack").textContent = [trackName(), track.duration ? clock(track.duration) : ""]
    .filter(Boolean)
    .join(" · ");
  $("matchStatus").textContent = "Looking for recordings on YouTube…";
  $("openSearch").hidden = true;
  $("openSearch").href = "https://www.youtube.com/results?search_query=" + encodeURIComponent(trackName());
  $("recordings").showModal();
  try {
    const { title, artist, duration } = track;
    const rows = await request("/api/matches", { title, artist, duration });
    if (seq !== matchRequest) return;
    $("matchStatus").textContent = rows.length
      ? "Select a recording or open it on YouTube first."
      : "No results. Try a video link or your own file.";
    $("openSearch").hidden = rows.length > 0;
    for (const row of rows) {
      const wrapper = document.createElement("div");
      const button = document.createElement("button");
      button.className = "candidate";
      const name = document.createElement("span");
      const title = document.createElement("strong");
      title.textContent = row.title;
      const channel = document.createElement("small");
      channel.textContent = row.channel;
      name.append(title, channel);
      const time = document.createElement("time");
      time.textContent = row.duration ? clock(row.duration) : "";
      button.append(name, time);
      button.onclick = () => {
        $("trackFile").value = "";
        $("trackVideo").value = row.url;
        $("trackAudio").textContent = "YouTube · " + row.title;
        $("recordings").close();
      };
      const link = document.createElement("a");
      link.href = row.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Open ↗";
      link.setAttribute("aria-label", "Open " + row.title + " on YouTube");
      wrapper.append(button, link);
      $("matches").append(wrapper);
    }
  } catch (error) {
    if (seq === matchRequest) {
      $("matchStatus").textContent = error.message;
      $("openSearch").hidden = false;
    }
  }
};
$("file").onchange = () => {
  $("filename").textContent = $("file").files[0]?.name || "Choose or drop an audio or video file";
};
$("vocals").oninput = () => {
  gauge($("vocals"));
  $("voiceVal").textContent = $("vocals").value + "%";
  $("denoise").disabled = $("vocals").value === "100";
};
$("trim").onchange = () => {
  const choice = $("trim").value;
  $("trimHint").hidden = choice === "off";
  $("trimHint").textContent =
    choice === "smart"
      ? "Also skips short, isolated sounds before or after a long pause. Check the first and last notes."
      : "Removes silence at the start and end. Keeps pauses within the song.";
};
async function refreshModels() {
  try {
    const ready = await request("/api/models");
    for (const option of document.querySelectorAll("#model option, #retryModel option")) {
      option.dataset.label ||= option.textContent;
      option.textContent = ready.includes(option.value)
        ? option.dataset.label.split(" · ")[0] + " · Ready"
        : option.dataset.label;
    }
  } catch {
    // Model availability is a local hint. The export path checks again.
  }
}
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
  $("toggle").setAttribute("aria-label", paused ? "Play" : "Pause");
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
    notice("Use a browser that supports H.264 and AAC to play this MP4.");
  }
};
$("sound").onclick = () => {
  video.muted = !video.muted;
  $("sound").replaceChildren(icon(video.muted ? "mute" : "volume"));
  $("sound").setAttribute("aria-label", video.muted ? "Unmute" : "Mute");
};
$("expand").onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else if (video.requestFullscreen) await video.requestFullscreen();
    else if (video.webkitEnterFullscreen) video.webkitEnterFullscreen();
  } catch {
    notice("Full screen is unavailable in this browser.");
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
  $("preview-title").textContent = "Preview";
  $("badge").textContent = "Demo";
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
  $("badge").textContent = "Ready";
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
    data.words.length + " words",
    themes[data.theme]?.[0],
  ]
    .filter(Boolean)
    .join("  ·  ");
  $("alignmentInfo").textContent = reportText(data.alignment);
  $("trimInfo").hidden = !data.trim?.mode;
  if (data.trim?.mode) {
    $("trimInfo").textContent =
      "Trimmed " +
      data.trim.leading.toFixed(2) +
      "s at the start and " +
      data.trim.trailing.toFixed(2) +
      "s at the end.";
  }
  refreshModels();
  $("alignmentInfo").hidden = !$("alignmentInfo").textContent;
  $("savedPath").textContent = "Saved to · " + data.folder;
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
        if (status.changes.recognition) {
          pendingRecognition = status.changes.recognition;
          refreshModels();
        }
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
  if (mode === "spotify" && !track) return findTrack();
  const source = $(mode === "spotify" ? "trackVideo" : "url").value.trim();
  const file = mode === "spotify" ? $("trackFile").files[0] : mode === "local" ? $("file").files[0] : null;
  if (mode === "spotify" && !source && !file) {
    $("chooseVideo").focus();
    return notice("Choose a YouTube recording, paste a matching video link or select a local file.");
  }
  const options = {
    language: mode === "demo" ? "auto" : $("lang").value,
    vocals: mode === "demo" ? 0 : Number($("vocals").value),
    model: $("model").value,
    height: Number($("height").value),
    title: $("title").value.trim() || trackName(),
    theme,
    denoise: $("denoise").checked,
    trim: mode === "demo" ? "off" : $("trim").value,
  };
  notice();
  video.pause();
  busy(true);
  progress(0, file ? "Reading file" : "Getting ready");
  try {
    if (file) {
      if (!file.size || file.size > 2 * 1024 ** 3) throw new Error("Choose a non-empty file up to 2 GB.");
      await request("/api/local", { name: file.name, options, reference: selection }, file);
    } else
      await request("/api/new", {
        source,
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
    $("step").textContent = "Canceling after the current step…";
  } catch (error) {
    notice(error.message);
  }
};
$("reset").onclick = () => {
  $("create").reset();
  resetTrack();
  selectionVersion = null;
  setSelection({});
  $("vocals").oninput();
  $("trim").onchange();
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
      hint.textContent = "Your exported videos will appear here. Try the demo to create your first project.";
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
  const text = rowInput("text", "Word", w.text, "text");
  const start = rowInput("number", "Start", w.start, "start");
  const end = rowInput("number", "End", w.end, "end");
  const line = rowInput("checkbox", "Break the line after this word", w.break_after, "line");
  const play = rowButton("play", "Play word", async () => {
    const offset = Number($("offset").value);
    guide.currentTime = Math.max(0, Number(start.value) + offset - 0.15);
    stopAt = Number(end.value) + offset + 0.15;
    try {
      await guide.play();
    } catch {
      notice("Audio playback unavailable.", "validation");
    }
  });
  const add = rowButton("plus", "Insert word after", () => addAfter(row));
  const remove = rowButton("close", "Remove word", () => {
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
  $("hearGap").textContent = "Listen";
  cancelAnimationFrame(highlightFrame);
};
$("editBtn").onclick = () => {
  if (!project) return;
  gapDrafts.clear();
  pendingRecognition = null;
  $("retryBtn").hidden = !project.can_relisten;
  video.pause();
  notice("", "validation");
  $("offset").value = project.offset;
  $("editTitle").value = project.title;
  $("editTheme").value = project.theme;
  $("listenLabel").textContent = project.guide
    ? "Listen to the original mix with vocals"
    : "Listen to the backing track";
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
    return notice("Set the offset between −60 and 60 seconds.", "validation");
  for (const row of $("words").children) {
    const start = row.querySelector(".start").valueAsNumber;
    const end = row.querySelector(".end").valueAsNumber;
    const text = row.querySelector(".text").value.trim();
    if (!text || !(start >= previous && start < end && end <= project.duration + 0.003)) {
      row.scrollIntoView({ block: "nearest" });
      row.querySelector(text ? ".start" : ".text").focus();
      return notice(
        "Word " + (words.length + 1) + " · Check the text, duration and overlap with the previous word.",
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
  if (!words.length) return notice("Add at least one word.", "validation");
  return words;
}
$("saveWords").onclick = async () => {
  const words = editorWords();
  if (!words) return;
  const changes = {
    words,
    recognition: pendingRecognition,
    offset: Number($("offset").value),
    theme: $("editTheme").value,
    title: $("editTitle").value.trim(),
    alignment: {
      ...editorStats,
      gaps: editorStats.gaps?.filter(([a, b]) => !words.some((w) => w.end > a && w.start < b)),
    },
  };
  editing = true;
  $("editor").close();
  video.removeAttribute("src");
  video.load();
  busy(true);
  progress(73, "Applying edits");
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
const qualities = { word: "Word timing", line: "Line timing", plain: "Text" };
function reportText(stats) {
  if (!stats) return "";
  const parts = [];
  if (stats.lrclib_id) parts.push("LRCLIB #" + stats.lrclib_id);
  if (stats.catalog_title)
    parts.push([stats.catalog_artist, stats.catalog_title].filter(Boolean).join(" – "));
  if (stats.shift)
    parts.push("Lyrics shifted " + (stats.shift > 0 ? "+" : "") + Number(stats.shift).toFixed(2) + "s");
  if (stats.total) parts.push("Match " + stats.matches + "/" + stats.total);
  if (stats.repeats?.length)
    parts.push("Repeats matched " + stats.repeats.map(([n, target]) => n + " of " + target).join(", "));
  if (stats.timed) parts.push("Timed " + stats.timed);
  if (stats.aligned) parts.push("Aligned to vocals " + stats.aligned);
  if (stats.estimated) parts.push("Estimated " + stats.estimated);
  if (stats.gaps?.length) parts.push("Possible lyric gaps " + stats.gaps.length);
  if (stats.notice) parts.push(stats.notice);
  return parts.join("  ·  ");
}
function updateReport() {
  const count = $("words").querySelectorAll('[data-timing="estimated"]').length;
  editorStats.estimated = count;
  $("report").textContent = reportText(editorStats);
  $("editorReport").hidden = !$("report").textContent;
  $("uncertain").hidden = !count;
  $("reviewGap").hidden = !editorStats.gaps?.length;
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
const gapDrafts = new Map();
function selectedGap() {
  return editorStats.gaps[Number($("gapChoice").value)];
}
$("reviewGap").onclick = () => {
  guide.pause();
  notice("", "gapError");
  $("gapChoice").replaceChildren(
    ...editorStats.gaps.map(([a, b], i) => new Option(clock(a) + " – " + clock(b), i)),
  );
  $("gapChoice").onchange();
  $("gapDialog").showModal();
};
function gapId() {
  return project.id + "-" + selectedGap().join("-");
}
$("gapChoice").onchange = () => {
  guide.pause();
  $("gapWords").value = gapDrafts.get(gapId()) || "";
  notice("", "gapError");
};
$("gapWords").oninput = () => {
  gapDrafts.set(gapId(), $("gapWords").value);
  notice("", "gapError");
};
$("gapDialog").onclose = () => guide.pause();
$("hearGap").onclick = async () => {
  if (!guide.paused) return guide.pause();
  const [start, end] = selectedGap();
  guide.currentTime = Math.max(0, start - 0.2);
  stopAt = end + 0.2;
  try {
    await guide.play();
    $("hearGap").textContent = "Stop";
  } catch {
    notice("Audio playback unavailable.", "gapError");
  }
};
$("fillGap").onclick = () => {
  const text = $("gapWords").value.trim();
  if (!text) return notice("Enter the words you hear in this part.", "gapError");
  $("gapDialog").close();
  previewLyrics({ text }, undefined, selectedGap());
};
function setSelection(ref) {
  selection = ref;
  $("refStatus").textContent = ref.online
    ? "Auto lookup"
    : ref.text
      ? ref.catalog_id
        ? "LRCLIB"
        : selectionVersion?.host
          ? "From a link"
          : ref.partial
            ? "Passage"
            : "Your lyrics"
      : "From vocals";
  $("refAction").textContent = ref.online || ref.text ? "Change" : "Add or search";
}
let referenceRequest = 0;
function referenceTab(tab) {
  ++referenceRequest;
  for (const name of ["paste", "link", "search"]) {
    $(name + "Tab").setAttribute("aria-pressed", String(name === tab));
    $(name + "Panel").hidden = name !== tab;
  }
  $("fetchLyrics").disabled = $("searchBtn").disabled = false;
  $("fetchLyrics").textContent = "Import lyrics";
  $("searchBtn").textContent = "Search";
  $("manualSearch").hidden = $("autoSearch").checked;
  $("autoInfo").hidden = !$("autoSearch").checked;
  $("useRef").hidden = tab === "link" || (tab === "search" && !$("autoSearch").checked);
  $("useRef").textContent = correcting ? "Match" : tab === "search" ? "Enable" : "Use lyrics";
  notice("", "refError");
}
function credit(version) {
  if (!version) return "";
  if (version.host) {
    const parts = [version.host, version.lines + " lines", version.words + " words"];
    if (version.repeat_marks) parts.push("Repeat marks will be checked against the vocals.");
    return parts.join(" · ");
  }
  return version.artist + " · " + version.title + " · " + qualities[version.quality] + " · LRCLIB";
}
function setReferenceText(value, version = null) {
  selectedVersion = version;
  $("refText").value = value;
  $("refText").scrollTop = 0;
  $("sourceCredit").hidden = !version;
  $("sourceCredit").textContent = credit(version);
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
  $("lyricsUrl").value = "";
  const spotifySong = !isEditor && mode === "spotify" && track;
  const previous = isEditor && editorStats.catalog_title ? editorStats : null;
  $("artist").value = spotifySong ? track.artist : previous?.catalog_artist || "";
  const name = isEditor
    ? previous?.catalog_title || $("editTitle").value
    : $("title").value || (mode === "local" ? $("file").files[0]?.name.replace(/\.[^.]*$/, "") : "");
  $("query").value = spotifySong ? track.title : name || "";
  const version = !correcting && ref.text && selectionVersion;
  setReferenceText(version ? version.text : ref.text || "", version || null);
  referenceTab(ref.online ? "search" : "paste");
  $("referenceDialog").showModal();
}
let selectionVersion = null;
$("referenceBtn").onclick = () => openReference(false);
$("alignBtn").onclick = () => openReference(true);
$("retryBtn").onclick = () => {
  guide.pause();
  const source = pendingRecognition || project;
  for (const [from, to] of [
    ["lang", "retryLang"],
    ["model", "retryModel"],
  ]) {
    $(to).replaceChildren(...Array.from($(from).options, (o) => o.cloneNode(true)));
  }
  $("retryLang").value = source.language;
  $("retryModel").value = source.model;
  $("keepText").checked = Boolean(
    editorStats.total || $("words").querySelector('.word-row:not([data-timing="asr"])'),
  );
  $("keepText").onchange();
  $("retryDialog").showModal();
};
$("keepText").onchange = () => {
  const keep = $("keepText").checked;
  $("runRetry").textContent = keep ? "Preview new timing" : "Preview new lyrics";
  $("retryHint").textContent = keep
    ? "Kyma will match your current lyrics against the new transcription."
    : "This replaces the words in the editor. Close the editor without exporting to return to the saved video.";
};
$("runRetry").onclick = () => {
  const retry = { language: $("retryLang").value, model: $("retryModel").value };
  $("retryDialog").close();
  const ref = {};
  if ($("keepText").checked) {
    const words = editorWords();
    if (!words) return;
    ref.text = words
      .map((w) => w.text + (w.break_after ? "\n" : " "))
      .join("")
      .trim();
  }
  previewLyrics(ref, retry);
};
$("pasteTab").onclick = () => referenceTab("paste");
$("searchTab").onclick = () => referenceTab("search");
$("autoSearch").onchange = () => referenceTab("search");
$("linkTab").onclick = () => {
  referenceTab("link");
  $("lyricsUrl").focus();
};
$("lyricsUrl").oninput = () => {
  ++referenceRequest;
  $("fetchLyrics").disabled = false;
  $("fetchLyrics").textContent = "Import lyrics";
  notice("", "refError");
};
$("referenceDialog").onclose = () => {
  ++referenceRequest;
  $("lyricsUrl").value = "";
};
function isPageLink(value) {
  return /^https?:\/\/\S+$/i.test(value.trim());
}
$("refText").onpaste = (event) => {
  const field = $("refText");
  const value = event.clipboardData?.getData("text/plain")?.trim();
  if (!value || !isPageLink(value) || field.selectionEnd - field.selectionStart !== field.value.length)
    return;
  event.preventDefault();
  $("linkTab").click();
  $("lyricsUrl").value = value;
};
$("importPage").onsubmit = async (event) => {
  event.preventDefault();
  const url = $("lyricsUrl").value.trim();
  if (!url) return notice("Paste a link to a lyrics page.", "refError");
  const seq = ++referenceRequest;
  $("fetchLyrics").disabled = true;
  $("fetchLyrics").textContent = "Importing…";
  notice("", "refError");
  try {
    const result = await request("/api/lyrics-url", { url });
    if (seq !== referenceRequest || !$("referenceDialog").open || url !== $("lyricsUrl").value.trim()) return;
    setReferenceText(result.text, { ...result, reference: result.text });
    $("fragment").checked = false;
    $("autoSearch").checked = false;
    $("lyricsUrl").value = "";
    referenceTab("paste");
    $("refText").focus();
    $("refText").setSelectionRange(0, 0);
  } catch (error) {
    if (seq === referenceRequest) notice(error.message, "refError");
  } finally {
    if (seq === referenceRequest) {
      $("fetchLyrics").disabled = false;
      $("fetchLyrics").textContent = "Import lyrics";
    }
  }
};
$("refFile").onchange = async () => {
  const file = $("refFile").files[0];
  if (!file) return;
  if (file.size > 500000) return notice("This file is too large for one song.", "refError");
  const seq = ++referenceRequest;
  const text = await file.text();
  if (seq !== referenceRequest) return;
  if (text.includes("\ufffd")) return notice("Save the file as UTF-8.", "refError");
  setReferenceText(text);
};
$("refText").oninput = () => {
  if (!selectedVersion) return;
  $("sourceCredit").textContent =
    $("refText").value.trim() === selectedVersion.text.trim()
      ? credit(selectedVersion)
      : "Kyma will align your edited text to the vocals.";
};
$("lookup").onsubmit = async (event) => {
  event.preventDefault();
  const seq = ++referenceRequest;
  $("searchBtn").disabled = true;
  $("searchBtn").textContent = "Searching…";
  $("candidates").replaceChildren();
  notice("", "refError");
  try {
    const rows = await request("/api/search", {
      query: $("query").value.trim(),
      artist: $("artist").value.trim(),
    });
    if (seq !== referenceRequest || !$("referenceDialog").open) return;
    if (!rows.length) {
      notice("No lyrics found. Try the title without the artist or paste your lyrics.", "refError");
      return;
    }
    const duration = correcting ? project.duration : mode === "spotify" ? track?.duration : null;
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
        referenceTab("paste");
      };
      $("candidates").append(button);
    }
  } catch (error) {
    if (seq === referenceRequest) notice(error.message, "refError");
  } finally {
    if (seq === referenceRequest) {
      $("searchBtn").disabled = false;
      $("searchBtn").textContent = "Search";
    }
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
  if (!online && !text) return notice("Add lyrics or choose a recording.", "refError");
  if (!online && isPageLink(text)) {
    $("linkTab").click();
    $("lyricsUrl").value = text;
    return;
  }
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
  await previewLyrics(ref);
};
async function previewLyrics(ref, retry, gap) {
  const preserve = ref.partial || gap;
  const current = preserve ? editorWords() : undefined;
  if (preserve && !current) return;
  $("editor").close();
  busy(true);
  editing = true;
  progress(1, retry ? "Preparing saved vocals" : "Matching lyrics");
  try {
    await request("/api/align", {
      id: project.id,
      reference: ref,
      current,
      retry,
      gap,
      previous: pendingRecognition,
    });
    await poll();
  } catch (error) {
    failure(error);
  }
}
refreshModels();
poll(true);
