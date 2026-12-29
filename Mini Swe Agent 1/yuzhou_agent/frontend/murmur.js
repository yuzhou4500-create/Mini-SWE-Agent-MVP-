/* Murmur Windows. Only the local Yuzhou origin receives audio. Never submit a chat. */
(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const mic = byId("voiceBtn"), input = byId("messageInput"), form = byId("chatForm");
  const preview = byId("voicePreview"), panel = byId("voicePanel"), cancel = byId("voiceCancel");
  const clock = byId("voiceClock"), label = byId("voiceLabel");
  let current, notice;
  if (!["localhost", "127.0.0.1"].includes(location.hostname)) return;
  mic.classList.remove("hidden");
  function sync() {
    mic.disabled = input.disabled || !!current?.finishing;
    if (input.disabled && current) end(current);
  }
  new MutationObserver(sync).observe(input, { attributes: true, attributeFilter: ["disabled"] });
  sync();

  function release(s) {
    clearTimeout(s.limit);
    clearTimeout(s.flushTimer);
    clearInterval(s.tick);
    s.stream?.getTracks().forEach(t => t.stop());
    s.node?.disconnect();
    if (s.ctx && s.ctx.state !== "closed") s.ctx.close().catch(() => {});
    s.ctx = s.stream = s.node = null;
  }

  async function send(s, data, action) {
    const response = await fetch("/api/murmur", {
      method: "POST", mode: "same-origin", redirect: "error", cache: "no-store",
      signal: AbortSignal.timeout(16000), body: data,
      headers: { "Content-Type": "application/octet-stream", "X-Murmur-Id": s.id,
        "X-Murmur-Action": action, "X-Murmur-Seq": String(s.seq++) }
    });
    if (response.status === 404) throw Error("请关闭并重新打开 Yuzhou Agent 以启用语音");
    const result = await response.json();
    if (!response.ok) throw Error(result.error || "本机识别失败，请重试");
    return result.text;
  }

  function end(s, message = "", completed = false) {
    if (s !== current) return;
    current = null;
    release(s);
    if (!completed && s.seq) s.queue.then(() => send(s, new ArrayBuffer(0), "cancel")).catch(() => {});
    mic.setAttribute("aria-pressed", "false");
    label.textContent = "语音输入";
    clock.textContent = "";
    preview.textContent = message;
    panel.dataset.error = String(!!message);
    panel.classList.toggle("hidden", !message);
    cancel.textContent = "关闭";
    if (message) notice = setTimeout(() => panel.classList.add("hidden"), 8000);
    sync();
  }

  function onChunk(s, { data, final }) {
    if (s !== current) return;
    if (final) release(s);
    s.samples += data.byteLength / 2;
    if (s.samples >= 16000 * 90 && !final) finish();
    const extra = s.samples - 16000 * 90;
    if (extra > 0) data = data.slice(0, Math.max(0, data.byteLength - extra * 2));
    if (!data.byteLength && !final) return;
    s.queue = s.queue.then(async () => {
      if (s !== current) return;
      const text = await send(s, data, final ? "finish" : "feed");
      if (s !== current) return;
      if (!final) {
        if (text) {
          preview.textContent = text;
          preview.scrollTop = preview.scrollHeight;
        }
        return;
      }
      if (!text) return end(s, "没有听清，请靠近麦克风再试一次", true);
      if (input.disabled || byId("sessionSelect").value !== s.session)
        return end(s, "会话已切换，本次听写已取消", true);
      end(s, "", true);
      input.focus({ preventScroll: true });
      const unchanged = s.before === input.value;
      const start = unchanged ? s.start : input.selectionStart;
      const stop = unchanged ? s.stop : input.selectionEnd;
      input.setRangeText(text, start, stop, "end");
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.scrollTop = input.scrollHeight;
    }).catch(e => end(s, e.name === "TypeError" ? "无法连接本机识别器，请重新打开 Yuzhou Agent" : e.message));
  }

  async function start(held) {
    if (current || input.disabled) return;
    clearTimeout(notice);
    const s = current = { held, id: crypto.randomUUID().replaceAll("-", ""), seq: 0, samples: 0,
      before: input.value, start: input.selectionStart, stop: input.selectionEnd,
      session: byId("sessionSelect").value, queue: Promise.resolve() };
    panel.classList.remove("hidden");
    panel.dataset.error = "false";
    clock.textContent = "本机听写";
    preview.textContent = "正在打开麦克风，首次使用请允许访问…";
    cancel.textContent = "取消 Esc";
    label.textContent = "停止";
    mic.setAttribute("aria-pressed", "true");
    try {
      s.ctx = new AudioContext({ sampleRate: 16000 });
      await s.ctx.resume();
      if (current !== s) return;
      await s.ctx.audioWorklet.addModule("/murmur-pcm.js");
      if (current !== s) return;
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true }
      });
      if (current !== s) return stream.getTracks().forEach(t => t.stop());
      s.stream = stream;
      stream.getAudioTracks()[0].onended = () => end(s, "麦克风已断开");
      s.node = new AudioWorkletNode(s.ctx, "murmur-pcm", { channelCount: 1, channelCountMode: "explicit" });
      s.node.port.onmessage = e => onChunk(s, e.data);
      s.ctx.createMediaStreamSource(stream).connect(s.node).connect(s.ctx.destination);
      preview.textContent = held ? "正在听，松开 F8 完成" : "正在听，点击停止完成";
      const t0 = performance.now();
      const update = () => {
        const n = Math.floor((performance.now() - t0) / 1000);
        clock.textContent = "● 离线  " + Math.floor(n / 60) + ":" + String(n % 60).padStart(2, "0");
      };
      update();
      s.tick = setInterval(update, 500);
      s.limit = setTimeout(finish, 90000);
    } catch (err) {
      const messages = {
        NotAllowedError: "麦克风访问被拒绝，请在浏览器和 Windows 隐私设置中允许麦克风",
        NotFoundError: "未找到麦克风，请连接设备后重试",
        NotReadableError: "麦克风不可用，请检查是否被其他应用占用"
      };
      end(s, messages[err.name] || "无法启动录音，请检查麦克风并使用新版 Edge 或 Chrome");
    }
  }

  function finish() {
    const s = current;
    if (!s || s.finishing) return;
    if (!s.node) return end(s);
    s.finishing = true;
    label.textContent = "识别中";
    mic.disabled = true;
    s.flushTimer = setTimeout(() => end(s, "录音无响应，请重试"), 2500);
    s.node.port.postMessage("finish");
  }
  function abort() {
    if (current) end(current);
    else panel.classList.add("hidden");
  }
  mic.onclick = () => current ? finish() : start(false);
  cancel.onclick = abort;
  form.addEventListener("submit", e => {
    if (!current) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    finish();
  }, true);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && current) { e.preventDefault(); abort(); }
    if (e.code !== "F8" || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.isComposing) return;
    if (document.querySelector('dialog[open],[role="dialog"]:not(.hidden),.modal:not(.hidden)')) return;
    e.preventDefault();
    if (!e.repeat) start(true);
  });
  document.addEventListener("keyup", e => { if (e.code === "F8" && current?.held) finish(); });
  window.addEventListener("blur", () => { if (current?.held) abort(); });
  window.addEventListener("pagehide", abort);
  document.addEventListener("visibilitychange", () => { if (document.hidden) abort(); });
  byId("sessionSelect").addEventListener("change", abort);
  for (const id of ["newSessionBtn", "clearSessionBtn", "modeSwitch", "providerSwitch", "webSearchBtn", "settingsToggle"])
    byId(id).addEventListener("click", abort, true);
})();
