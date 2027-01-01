(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const video = document.querySelector("video");
  const player = $("player");
  const screen = $("screen");
  const canvas = screen.querySelector("canvas");
  const ctx = canvas.getContext("2d");
  const seek = $("seek");
  const heat = $("heat");
  const bins = $("bins");
  const tracks = JSON.parse($("tracks").textContent);
  const choices = [...document.querySelectorAll("[data-part]")];
  const files = [...document.querySelectorAll("[data-files]")];
  const inputs = [...$("settings").querySelectorAll("input")];
  let index = 0,
    enabled = true,
    running = 0,
    fade = 0;
  let width = 0,
    height = 0,
    entries = [],
    longest = 0;
  const clock = (n) => {
    const t = Number.isFinite(n) ? Math.max(0, Math.floor(n)) : 0;
    const pad = (x) => String(x).padStart(2, "0");
    return (t >= 3600 ? Math.floor(t / 3600) + ":" : "") + pad(Math.floor(t / 60) % 60) + ":" + pad(t % 60);
  };
  function setIcon(id, icon, label) {
    $(id)
      .querySelector("use")
      .setAttribute("href", "#i-" + icon);
    $(id).setAttribute("aria-label", label);
  }
  function showError(message) {
    $("error").textContent = message;
    $("error").hidden = !message;
    $("center").hidden = !!message || !video.paused;
  }
  function font(size) {
    return "600 " + size + 'px -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif';
  }
  // Build a stable timeline. A seek, pause or rate change needs no animation history.
  function layout() {
    const box = screen.getBoundingClientRect();
    const dpr = Math.min(devicePixelRatio || 1, 2);
    width = box.width;
    height = box.height;
    if (!width || !height) return;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.textBaseline = "middle";
    ctx.lineJoin = "round";
    const scale = (Math.max(16, Math.min(42, width / 38)) * Number($("scale").value)) / 100;
    const step = Math.ceil(scale * 1.48 + 4);
    const space = Math.max(step, Math.min(height - 54, (height * Number($("area").value)) / 100) - 10);
    const lanes = Array.from({ length: Math.max(1, Math.floor(space / step)) }, () => null);
    const ready = (prev, dir, speed, start) => {
      if (!prev || start >= prev.end) return true;
      if (!dir || dir !== prev.dir) return false;
      // At entry and exit the following text must remain behind the previous line.
      return (start - prev.start) * prev.speed >= prev.span + 14 && start + width / speed >= prev.end;
    };
    entries = [];
    longest = 0;
    for (const [cs, mode, base, color, text, ds] of tracks[index].events) {
      const start = cs / 100;
      const dir = mode <= 3 ? -1 : mode === 6 ? 1 : 0;
      const size = Math.round(scale * Math.max(0.65, Math.min(1.3, base / 45)));
      ctx.font = font(size);
      const span = Math.ceil(ctx.measureText(text).width) + 6;
      const duration = ds ? Math.min(60, ds / 100) : dir ? Math.min(25, 7.2 * (1 + span / width)) : 4.5;
      const speed = (width + span) / duration;
      let slot = -1;
      for (let j = 0; j < lanes.length; j++) {
        const k = mode === 4 ? lanes.length - 1 - j : j;
        if (ready(lanes[k], dir, speed, start)) {
          slot = k;
          break;
        }
      }
      if (slot < 0) continue;
      const entry = {
        start,
        end: start + duration,
        dir,
        speed,
        span,
        size,
        color,
        text,
        y: 6 + (slot + 0.5) * step,
        border:
          parseInt(color.slice(1, 3), 16) + parseInt(color.slice(3, 5), 16) + parseInt(color.slice(5), 16) <
          170
            ? "#fff"
            : "#172129",
      };
      lanes[slot] = entry;
      entries.push(entry);
      longest = Math.max(longest, duration);
    }
    paint();
  }
  function paint() {
    ctx.clearRect(0, 0, width, height);
    if (!enabled || !entries.length || video.ended || video.error) return;
    const t = video.currentTime - Number($("offset").value);
    let lo = 0,
      hi = entries.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (entries[mid].start < t - longest) lo = mid + 1;
      else hi = mid;
    }
    ctx.globalAlpha = Number($("opacity").value) / 100;
    for (let i = lo; i < entries.length && entries[i].start <= t; i++) {
      const e = entries[i];
      if (t >= e.end) continue;
      const moved = (t - e.start) * e.speed;
      const x = e.dir < 0 ? width - moved : e.dir > 0 ? moved - e.span : Math.max(4, (width - e.span) / 2);
      ctx.font = font(e.size);
      ctx.fillStyle = e.color;
      ctx.strokeStyle = e.border;
      ctx.lineWidth = Math.max(2, e.size * 0.105);
      const maxWidth = e.dir ? e.span : Math.max(1, width - 8);
      ctx.strokeText(e.text, x, e.y, maxWidth);
      ctx.fillText(e.text, x, e.y, maxWidth);
    }
  }
  // Count starts before lane filtering. Dragging only moves the cursor and the highlight.
  let histogram = null,
    dragging = false,
    preview = null;
  function buildHeat(duration, pixels) {
    const step = Math.ceil(duration / Math.max(1, Math.min(220, Math.floor(pixels / 6))));
    const counts = new Uint32Array(Math.ceil(duration / step));
    const offset = Math.round(Number($("offset").value) * 100);
    for (const [cs] of tracks[index].events) {
      const at = (cs + offset) / 100;
      if (at >= 0 && at < duration) counts[Math.floor(at / step)]++;
    }
    const peak = Math.max(1, ...counts);
    const bars = document.createDocumentFragment();
    counts.forEach((count, i) => {
      const bar = document.createElement("i");
      const level = count / peak;
      const seconds = Math.min(step, duration - i * step);
      bar.style.width = (100 * seconds) / duration + "%";
      bar.style.setProperty("--level", level * 100 + "%");
      bar.style.setProperty(
        "--color",
        !count
          ? "#ffffff35"
          : level >= 0.85
            ? "#ff916e"
            : level >= 0.6
              ? "#ffd179"
              : level >= 0.3
                ? "#50dfc1"
                : "#75bce6",
      );
      bars.append(bar);
    });
    bins.replaceChildren(bars);
    return { step, counts, active: -1 };
  }
  function hideHeat() {
    preview = null;
    heat.hidden = true;
    seek.setAttribute("aria-valuetext", $("time").textContent);
  }
  function showHeat(seconds) {
    const duration = video.duration;
    if (!Number.isFinite(duration) || duration <= 0 || !tracks[index].events.length || video.error) {
      hideHeat();
      return;
    }
    preview = Math.min(duration, Math.max(0, seconds));
    if (!histogram) histogram = buildHeat(duration, seek.clientWidth - 12);
    const { step, counts, active } = histogram;
    const i = Math.min(counts.length - 1, Math.floor(preview / step));
    if (i !== active) {
      if (active !== -1) bins.children[active].classList.remove("selected");
      bins.children[i].classList.add("selected");
      histogram.active = i;
      $("heatRange").textContent =
        clock(i * step) + " – " + clock(Math.ceil(Math.min(duration, (i + 1) * step)));
      $("heatCount").textContent = counts[i].toLocaleString() + " 条弹幕";
    }
    heat.style.setProperty("--cursor", (100 * preview) / duration + "%");
    heat.hidden = false;
    seek.setAttribute(
      "aria-valuetext",
      clock(preview) + "，" + $("heatRange").textContent + "，" + $("heatCount").textContent,
    );
  }
  function resetHeat() {
    histogram = null;
    if (preview !== null) showHeat(preview);
  }
  function hoverHeat(event) {
    if (dragging) return;
    const rect = seek.getBoundingClientRect();
    showHeat((video.duration * (event.clientX - rect.left - 6)) / Math.max(1, rect.width - 12));
  }
  function endDrag(event) {
    if (!dragging) return;
    dragging = false;
    if (event.type === "pointerup" && event.pointerType === "mouse" && seek.matches(":hover"))
      hoverHeat(event);
    else hideHeat();
  }
  function updateTime() {
    const duration = video.duration || 0;
    const current = video.currentTime || 0;
    $("center").hidden = !video.paused || !!video.error || (current > 0 && !video.ended);
    $("time").textContent = clock(current) + " / " + clock(duration);
    seek.max = duration || 1;
    seek.value = current;
    seek.style.setProperty("--fill", (100 * current) / (duration || 1) + "%");
    if (heat.hidden) seek.setAttribute("aria-valuetext", $("time").textContent);
    paint();
  }
  function animate() {
    running = 0;
    paint();
    if (!video.paused && !video.ended) running = requestAnimationFrame(animate);
  }
  function wake() {
    player.classList.remove("quiet");
    clearTimeout(fade);
    if (!video.paused)
      fade = setTimeout(() => {
        if (!video.paused && !dragging && !$("controls").matches(":hover") && $("settings").hidden)
          player.classList.add("quiet");
      }, 2700);
  }
  function playState() {
    cancelAnimationFrame(running);
    setIcon("play", video.paused ? "play" : "pause", video.paused ? "播放" : "暂停");
    wake();
    updateTime();
    if (!video.paused) animate();
  }
  async function start() {
    try {
      await video.play();
    } catch (err) {
      if (err.name !== "AbortError")
        showError("无法播放，请检查视频文件或浏览器编码支持。可下载 MP4 后用本地播放器打开。");
    }
  }
  function togglePlay() {
    if (video.paused) start();
    else video.pause();
  }
  function volume() {
    setIcon(
      "mute",
      video.muted || !video.volume ? "muted" : "sound",
      video.muted || !video.volume ? "取消静音" : "静音",
    );
    $("volume").value = video.muted ? 0 : video.volume;
    $("volume").style.setProperty("--fill", Number($("volume").value) * 100 + "%");
  }
  function toggleDM() {
    if ($("dm").disabled) return;
    enabled = !enabled;
    $("dm").setAttribute("aria-checked", String(enabled));
    paint();
  }
  function settings(open) {
    $("settings").hidden = !open;
    $("options").setAttribute("aria-expanded", String(open));
    wake();
  }
  function sliders() {
    for (const input of inputs) {
      const n = Number(input.value);
      input.style.setProperty("--fill", (100 * (n - input.min)) / (input.max - input.min) + "%");
      input.nextElementSibling.value =
        input.id === "offset" ? (n > 0 ? "+" : "") + n.toFixed(1) + " 秒" : n + "%";
    }
  }
  function selectPart(next, autoplay) {
    hideHeat();
    histogram = null;
    dragging = false;
    index = next;
    const track = tracks[index];
    const original = $("originalVideo");
    if (original) original.search = index ? "?p=" + (index + 1) : "";
    for (let i = 0; i < choices.length; i++) {
      choices[i].setAttribute("aria-current", i === index ? "true" : "false");
      files[i].hidden = i !== index;
    }
    const count = track.events.length;
    $("dm").disabled = $("options").disabled = !count;
    $("dm").setAttribute("aria-checked", String(!!count && enabled));
    $("summary").textContent = count
      ? track.format + " · " + count.toLocaleString() + " 条"
      : track.format
        ? "没有可显示的弹幕"
        : track.files.length
          ? "弹幕文件无法读取"
          : "此分 P 未缓存弹幕";
    settings(false);
    if (autoplay) {
      video.pause();
      video.removeAttribute("poster");
      video.src = track.file;
      video.load();
      video.defaultPlaybackRate = video.playbackRate = Number($("rate").value);
      showError("");
    }
    layout();
    updateTime();
    if (autoplay) start();
  }
  async function fullscreen() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else if (player.requestFullscreen) await player.requestFullscreen();
      else player.classList.toggle("expanded");
    } catch {
      player.classList.toggle("expanded");
    }
    fullState();
  }
  function fullState() {
    const full = document.fullscreenElement || player.classList.contains("expanded");
    setIcon("full", full ? "exit" : "full", full ? "退出全屏" : "全屏");
    wake();
  }
  $("play").onclick = $("center").onclick = togglePlay;
  video.onclick = togglePlay;
  video.ondblclick = fullscreen;
  $("full").onclick = fullscreen;
  document.addEventListener("fullscreenchange", fullState);
  $("mute").onclick = () => {
    if (!video.volume) video.volume = 1;
    video.muted = !video.muted;
  };
  $("volume").oninput = () => {
    video.muted = false;
    video.volume = Number($("volume").value);
  };
  $("rate").onchange = () => {
    video.defaultPlaybackRate = video.playbackRate = Number($("rate").value);
    wake();
  };
  seek.onpointerenter = seek.onpointermove = hoverHeat;
  seek.onpointerdown = (event) => {
    if (event.button !== 0) return;
    hoverHeat(event);
    dragging = true;
    wake();
  };
  seek.onpointerleave = () => {
    if (!dragging) hideHeat();
  };
  window.addEventListener("pointerup", endDrag);
  window.addEventListener("pointercancel", endDrag);
  window.addEventListener("blur", () => {
    dragging = false;
    hideHeat();
  });
  seek.onblur = hideHeat;
  seek.oninput = () => {
    const position = Number(seek.value);
    if (video.duration) video.currentTime = position;
    showHeat(position);
    updateTime();
    wake();
  };
  $("dm").onclick = toggleDM;
  $("options").onclick = () => settings($("settings").hidden);
  $("reset").onclick = () => {
    for (const input of inputs) input.value = input.defaultValue;
    sliders();
    resetHeat();
    layout();
  };
  for (const input of inputs)
    input.oninput = () => {
      sliders();
      if (input.id === "offset") resetHeat();
      if (input.id === "area" || input.id === "scale") layout();
      else paint();
    };
  const timeLinks = [...document.querySelectorAll(".time-link")];
  function checkLinks() {
    for (const button of timeLinks) {
      const at = Number(button.dataset.seconds);
      button.disabled = Number.isFinite(video.duration) && at >= video.duration;
      button.title = button.disabled ? "超出当前分 P 时长" : "跳转到 " + button.textContent;
    }
  }
  video.addEventListener("loadedmetadata", checkLinks);
  video.addEventListener("durationchange", checkLinks);
  checkLinks();
  document.querySelector(".comments").addEventListener("click", (event) => {
    const button = event.target.closest(".time-link");
    if (!button || button.disabled) return;
    const position = Number(button.dataset.seconds);
    if (!Number.isFinite(position) || position < 0) return;
    video.currentTime = position;
    player.scrollIntoView({ block: "center" });
    wake();
    updateTime();
    start();
  });
  choices.forEach(
    (a, i) =>
      (a.onclick = (event) => {
        event.preventDefault();
        if (i !== index) selectPart(i, true);
        else togglePlay();
      }),
  );
  document.addEventListener("pointerdown", (event) => {
    if (!$("settings").hidden && !$("dmbar").contains(event.target)) settings(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      settings(false);
      player.classList.remove("expanded");
      fullState();
      return;
    }
    if (event.ctrlKey || event.altKey || event.metaKey || event.target.matches("input,select,textarea"))
      return;
    switch (event.code) {
      case "Space":
        if (event.target.matches("button:focus-visible")) return;
        togglePlay();
        break;
      case "ArrowRight":
        video.currentTime = Math.min(video.duration || 0, video.currentTime + 5);
        break;
      case "ArrowLeft":
        video.currentTime = Math.max(0, video.currentTime - 5);
        break;
      case "KeyD":
        toggleDM();
        break;
      case "KeyF":
        fullscreen();
        break;
      default:
        return;
    }
    event.preventDefault();
    wake();
  });
  player.addEventListener("pointermove", wake);
  player.addEventListener("focusin", wake);
  for (const name of ["play", "pause", "ended"]) video.addEventListener(name, playState);
  for (const name of ["loadedmetadata", "timeupdate", "seeking", "seeked", "durationchange"])
    video.addEventListener(name, updateTime);
  video.addEventListener("volumechange", volume);
  video.addEventListener("durationchange", resetHeat);
  video.addEventListener("error", () =>
    showError("无法读取视频，请检查缓存目录与浏览器的编码支持，或下载 MP4 后播放。"),
  );
  $("library").hidden = !/^https?:$/.test(location.protocol);
  volume();
  sliders();
  selectPart(0, false);
  new ResizeObserver(layout).observe(screen);
  new ResizeObserver(resetHeat).observe(seek);
  player.classList.add("ready");
  video.controls = false;
  playState();
  if (video.error) showError("浏览器无法播放这个视频。请检查文件或用本地播放器打开 MP4。");
})();
