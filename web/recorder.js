"use strict";
// This dialog owns a single explicit getUserMedia session. Never request screen
// capture, store a device identifier or leave an input open between recordings.
(() => {
  const panel = $("recorder"),
    capture = $("capture"),
    picker = $("audioInput");
  let session = null,
    recording = null,
    link = "",
    revision = 0;
  function release() {
    if (!session) return;
    const { stream, context, node } = session;
    session = null;
    node?.disconnect();
    for (const track of stream?.getTracks() || []) {
      track.onended = null;
      track.stop();
    }
    context?.close();
    $("recordLight").classList.remove("live");
    $("meter").value = 0;
  }
  function clearTake() {
    ++revision;
    release();
    $("take").pause();
    $("take").removeAttribute("src");
    $("take").load();
    if (link) URL.revokeObjectURL(link);
    recording = null;
    link = "";
    $("recorded").hidden = true;
    $("inputPicker").hidden = capture.hidden = capture.disabled = false;
    $("recordTime").textContent = "0:00";
    $("recordStatus").textContent = "Allow microphone access when prompted. Up to 10 minutes or 256 MB.";
    capture.textContent = "Start recording";
    notice("", "recordError");
  }
  async function listInputs() {
    const current = revision;
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      if (current !== revision || session) return;
      const inputs = devices.filter((x) => x.kind === "audioinput" && x.deviceId && x.label);
      picker.replaceChildren(new Option("Default microphone or line-in", ""));
      for (const item of inputs) {
        if (item.deviceId !== "default") picker.add(new Option(item.label, item.deviceId));
      }
    } catch {
      picker.replaceChildren(new Option("Default microphone or line-in", ""));
    }
  }
  $("openRecorder").onclick = () => {
    video.pause();
    clearTake();
    panel.showModal();
    listInputs();
  };
  panel.onclose = clearTake;
  window.addEventListener("pagehide", release);
  $("again").onclick = () => {
    clearTake();
    listInputs();
  };
  function fail(error) {
    clearTake();
    const messages = {
      NotAllowedError: "Microphone access was denied. Allow it in your browser or choose a file.",
      NotFoundError: "No audio input found. Connect a microphone or audio interface and try again.",
      NotReadableError: "The audio input is busy. Close other recording apps and try again.",
    };
    notice(messages[error.name] || error.message, "recordError");
  }
  async function encode(take) {
    const current = revision;
    release();
    $("recordStatus").textContent = "Saving your recording as FLAC…";
    try {
      if (take.frames < take.rate / 4) throw new Error("Record at least a quarter second.");
      const response = await fetch("/api/recording", {
        method: "POST",
        headers: {
          "X-Kyma-Token": token,
          "X-Kyma-Channels": String(take.channels),
          "X-Kyma-Sample-Rate": String(take.rate),
        },
        body: new Blob(take.buffers, { type: "application/octet-stream" }),
      });
      if (!response.ok) throw new Error((await response.json()).error);
      const flac = await response.blob();
      if (revision !== current) return;
      const stamp = new Date().toISOString().slice(0, 19).replace(/[T:]/g, "-");
      recording = new File([flac], "Recording-" + stamp + ".flac", { type: "audio/flac" });
      link = URL.createObjectURL(recording);
      $("take").src = $("rawFlac").href = link;
      $("rawFlac").download = recording.name;
      $("recorded").hidden = false;
      capture.hidden = true;
      $("recordStatus").textContent =
        "FLAC · " +
        take.rate.toLocaleString("en-US") +
        " Hz · " +
        (take.channels === 1 ? "Mono" : "Stereo") +
        " · Save a copy or use it for karaoke.";
    } catch (error) {
      if (current === revision) fail(error);
    }
  }
  function stop() {
    if (!session?.node || session.stopping) return;
    session.stopping = true;
    capture.disabled = true;
    session.node.port.postMessage("stop");
  }
  async function start() {
    if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode)
      return fail(new Error("Recording needs a current browser on localhost. Try Chrome, Edge or Firefox."));
    const current = ++revision;
    capture.disabled = true;
    notice("", "recordError");
    $("recordStatus").textContent = "Waiting for audio input…";
    let stream;
    try {
      const audio = {
        echoCancellation: false,
        noiseSuppression: false,
        autoGainControl: false,
        channelCount: { ideal: 2 },
      };
      if (picker.value) audio.deviceId = { exact: picker.value };
      stream = await navigator.mediaDevices.getUserMedia({ video: false, audio });
      if (current !== revision) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const take = (session = { stream, frames: 0, buffers: [], bytes: 0 });
      const ctx = (take.context = new AudioContext());
      take.rate = ctx.sampleRate;
      await ctx.audioWorklet.addModule("/pcm.js");
      if (current !== revision) return;
      await ctx.resume();
      if (current !== revision) return;
      const node = (take.node = new AudioWorkletNode(ctx, "kyma-input"));
      node.onprocessorerror = () => {
        if (session === take) fail(new Error("Audio input stopped unexpectedly."));
      };
      node.port.onmessage = ({ data }) => {
        if (session !== take) return;
        if (data.done) return encode(take);
        if (take.bytes + data.pcm.byteLength > 256 * 1024 ** 2) return stop();
        take.buffers.push(data.pcm.buffer);
        take.bytes += data.pcm.byteLength;
        take.channels = data.channels;
        take.frames += data.pcm.length / data.channels;
        $("meter").value = Math.sqrt(data.peak);
        $("recordTime").textContent = clock(take.frames / ctx.sampleRate);
        if (take.frames / ctx.sampleRate >= 600) stop();
      };
      stream.getAudioTracks()[0].onended = stop;
      ctx.createMediaStreamSource(stream).connect(node).connect(ctx.destination);
      $("inputPicker").hidden = true;
      $("recordLight").classList.add("live");
      $("recordStatus").textContent = "Recording · " + (stream.getAudioTracks()[0].label || "Audio input");
      capture.textContent = "Stop recording";
      capture.disabled = false;
    } catch (error) {
      if (current === revision) fail(error);
    }
  }
  capture.onclick = () => (session ? stop() : start());
  $("useTake").onclick = () => {
    if (!recording) return;
    const files = new DataTransfer();
    files.items.add(recording);
    $("file").files = files.files;
    $("file").onchange();
    panel.close();
    notice();
  };
})();
