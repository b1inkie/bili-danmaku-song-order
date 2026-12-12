"use strict";
const $ = id => document.getElementById(id);
const obsSourceMode = new URLSearchParams(location.search).has("obs") && location.pathname.startsWith("/obs/");
if (obsSourceMode) document.documentElement.dataset.obsSource = "true";
let stamp = "", currentId = null, busy = false;
function node(tag, cls, text) {
  const element = document.createElement(tag);
  if (cls) element.className = cls;
  if (text != null) element.textContent = String(text);
  return element;
}
let captureThemeRevision = null;
function renderCapture(view) {
  const active = view.customTheme;
  if (active?.payload) {
    if (captureThemeRevision !== active.revision) { ThemeRuntime.apply(active.payload, true); captureThemeRevision = active.revision; }
  } else {
    if (captureThemeRevision !== null) { ThemeRuntime.reset(); delete document.body.dataset.themeCompact; captureThemeRevision = null; }
    const theme = ["dark", "light", "haruka"].includes(active?.id || view.theme) ? (active?.id || view.theme) : "dark";
    document.documentElement.dataset.theme = theme;
  }
  if (view.window && !controlBusy && !opacitySending) applyPreferences(view.window);
  const snapshot = view.snapshot;
  const items = Array.isArray(snapshot?.items) ? snapshot.items : [];
  const current = items.find(item => item.id === snapshot?.current);
  const connected = view.connected === true;
  document.body.dataset.playing = String(!!current && connected && snapshot.playing);
  $("current-state").textContent = !connected ? (snapshot ? "已断开 · 上次播放" : "等待连接网易云") : current ? (snapshot.playing ? "正在播放" : "已暂停") : "尚未播放";
  $("current-name").textContent = current?.name || "尚未播放";
  $("current-singer").textContent = current?.singer || "";
  $("song-count").textContent = items.length + " 首";
  $("connection-note").textContent = view.message || (connected ? "网易云实时歌单" : "等待连接网易云");
  const nextStamp = JSON.stringify([snapshot, connected]);
  if (stamp === nextStamp) return;
  stamp = nextStamp;
  const list = $("songs"), scroll = list.scrollTop;
  list.replaceChildren();
  if (!items.length) list.appendChild(node("li", "empty", connected ? "歌单还是空的" : "连接网易云后显示歌单"));
  items.forEach((item, index) => {
    const active = item.id === snapshot.current;
    const row = node("li", "song" + (active ? " current" : ""));
    row.dataset.songId = item.id;
    if (active) row.setAttribute("aria-current", "true");
    const number = node("span", "song-number");
    if (active) number.appendChild(drawIcon(connected && snapshot.playing ? "play" : "pause"));
    else number.textContent = String(index + 1).padStart(2, "0");
    row.appendChild(number);
    const info = node("div", "song-info");
    info.appendChild(node("span", "song-name", item.name || "未知歌曲"));
    info.appendChild(node("span", "song-detail", [item.singer, item.requester && "点歌：" + item.requester].filter(Boolean).join(" · ")));
    row.appendChild(info);
    list.appendChild(row);
  });
  if (currentId !== snapshot?.current) {
    currentId = snapshot?.current;
    const row = list.querySelector('[aria-current="true"]');
    if (row) list.scrollTop = Math.max(0, row.offsetTop - list.offsetTop - 8);
  } else list.scrollTop = scroll;
}
async function refreshCapture() {
  if (busy || (!obsSourceMode && !window.pywebview?.api)) return;
  busy = true;
  const revision = preferenceRevision;
  try {
    let view;
    if (obsSourceMode) {
      const response = await fetch("state.json", {cache:"no-store", signal:AbortSignal.timeout(4000)});
      if (!response.ok) throw new Error("歌单服务暂不可用");
      view = await response.json();
    } else view = await window.pywebview.api.get_view();
    if (revision !== preferenceRevision) delete view.window;
    renderCapture(view);
  }
  catch (_) {
    document.body.dataset.playing = "false";
    $("current-state").textContent = "同步中断 · 上次播放";
    $("connection-note").textContent = "同步中断 · 显示上次歌单";
  } finally { busy = false; }
}
let controlBusy = false, opacitySending = false, messageTimer;
let preferenceRevision = 0, preferencePolling = false, opacityTarget = "background";
let preferences = {backgroundOpacity:100, textOpacity:100, effectiveBackgroundOpacity:100,
  autoFade:false, fadeDelay:5, fadeOpacity:0, faded:false, pinned:false, compact:false};
const pendingControls = new Map();
function toolMessage(text) {
  clearTimeout(messageTimer); $("tool-message").textContent = text;
  messageTimer = setTimeout(() => { $("tool-message").textContent = ""; }, 3500);
}
function applyPreferences(value) {
  preferences = value;
  document.body.dataset.compact = String(value.compact);
  document.body.dataset.faded = String(value.faded);
  const root = document.documentElement;
  root.style.setProperty("--capture-background-opacity", String(value.effectiveBackgroundOpacity / 100));
  root.style.setProperty("--capture-text-opacity", String(value.textOpacity / 100));
  if (obsSourceMode) root.dataset.obsReady = "true";
  const backgroundLabel = "背景不透明度 " + value.backgroundOpacity + "%";
  const textLabel = "文字不透明度 " + value.textOpacity + "%";
  $("btn-background-opacity").title = backgroundLabel;
  $("btn-background-opacity").setAttribute("aria-label", backgroundLabel);
  $("btn-text-opacity").title = textLabel;
  $("btn-text-opacity").setAttribute("aria-label", textLabel);
  $("opacity-output").textContent = (opacityTarget === "background" ? value.backgroundOpacity : value.textOpacity) + "%";
  $("opacity-range").value = opacityTarget === "background" ? value.backgroundOpacity : value.textOpacity;
  $("fade-delay-range").value = value.fadeDelay;
  $("fade-delay-output").textContent = value.fadeDelay + " 秒";
  $("fade-opacity-range").value = value.fadeOpacity;
  $("fade-opacity-output").textContent = value.fadeOpacity + "%";
  const fadeIcon = value.autoFade ? "fade" : "lock";
  if ($("btn-auto-fade").firstElementChild?.dataset.icon !== fadeIcon) $("btn-auto-fade").replaceChildren(drawIcon(fadeIcon));
  $("btn-auto-fade").setAttribute("aria-pressed", String(value.autoFade));
  $("btn-auto-fade").title = value.autoFade
    ? `自动：失焦 ${value.fadeDelay} 秒后背景 ${value.fadeOpacity}%；点击固定显示`
    : "已固定：失焦不改变背景；调整淡出滑杆启用自动";
  $("btn-auto-fade").setAttribute("aria-label", $("btn-auto-fade").title);
  $("fade-status").textContent = value.autoFade
    ? `自动 · 失焦 ${value.fadeDelay} 秒后背景 ${value.fadeOpacity}%${value.faded ? "（已淡出）" : value.focused ? "（聚焦已恢复）" : "（等待失焦延时）"}；点击时钟按钮可固定。`
    : "已固定 · 失焦不改变背景；调整滑杆即启用自动淡出。";
  $("btn-pin").setAttribute("aria-pressed", String(value.pinned));
  $("btn-pin").title = value.pinned ? "取消置顶" : "置顶小窗";
  $("btn-compact").setAttribute("aria-pressed", String(value.compact));
}
async function changePreference(method, ...args) {
  if (!window.pywebview?.api) return;
  pendingControls.set(method, args);
  preferenceRevision++;
  if (controlBusy) return;
  controlBusy = opacitySending = true;
  try {
    while (pendingControls.size) {
      const [name, values] = pendingControls.entries().next().value;
      pendingControls.delete(name);
      const result = await window.pywebview.api[name](...values);
      if (!pendingControls.size) applyPreferences(result);
    }
  } catch (error) { pendingControls.clear(); toolMessage(error.message || String(error)); }
  finally { controlBusy = opacitySending = false; preferenceRevision++; }
}
function changeOpacity(value) {
  $("opacity-output").textContent = value + "%";
  return changePreference(opacityTarget === "background" ? "set_background_opacity" : "set_text_opacity", Number(value));
}
function changeFadeSettings() {
  const delay = Number($("fade-delay-range").value), opacity = Number($("fade-opacity-range").value);
  $("fade-delay-output").textContent = delay + " 秒";
  $("fade-opacity-output").textContent = opacity + "%";
  return changePreference("set_fade_settings", delay, opacity);
}
async function refreshPreferences() {
  if (obsSourceMode || themePreview || controlBusy || preferencePolling || !window.pywebview?.api?.get_preferences) return;
  preferencePolling = true;
  const revision = preferenceRevision;
  try {
    const result = await window.pywebview.api.get_preferences();
    if (revision === preferenceRevision && !controlBusy) applyPreferences(result);
  } catch (_) { /* 关闭时不写入已释放的窗口 */ }
  finally { preferencePolling = false; }
}
function closeOpacity() {
  $("opacity-panel").classList.add("hidden");
  $("fade-panel").classList.add("hidden");
  ["btn-background-opacity", "btn-text-opacity", "btn-fade-settings"].forEach(id => $(id).setAttribute("aria-expanded", "false"));
}
function openOpacity(target) {
  const same = opacityTarget === target && !$("opacity-panel").classList.contains("hidden");
  closeOpacity();
  opacityTarget = target;
  if (same) return;
  $("opacity-title").textContent = target === "background" ? "背景不透明度" : "文字不透明度";
  applyPreferences(preferences);
  $("opacity-panel").classList.remove("hidden");
  $("btn-" + target + "-opacity").setAttribute("aria-expanded", "true");
}
function bindTools() {
  initDrawnIcons();
  if (themePreview || obsSourceMode) return;
  $("btn-background-opacity").onclick = () => openOpacity("background");
  $("btn-text-opacity").onclick = () => openOpacity("text");
  $("btn-auto-fade").onclick = () => changePreference("set_auto_fade", !preferences.autoFade);
  $("btn-fade-settings").onclick = () => {
    const open = $("fade-panel").classList.contains("hidden");
    closeOpacity();
    if (open) { $("fade-panel").classList.remove("hidden"); $("btn-fade-settings").setAttribute("aria-expanded", "true"); }
  };
  $("opacity-range").oninput = event => changeOpacity(event.target.value);
  document.querySelectorAll("[data-opacity]").forEach(button => { button.onclick = () => changeOpacity(button.dataset.opacity); });
  $("fade-delay-range").oninput = $("fade-opacity-range").oninput = changeFadeSettings;
  $("btn-pin").onclick = () => changePreference("set_pinned", !preferences.pinned);
  $("btn-compact").onclick = () => changePreference("set_compact", !preferences.compact);
  $("btn-current").onclick = () => {
    closeOpacity(); const row = $("songs").querySelector('[aria-current="true"]');
    if (row) $("songs").scrollTop = Math.max(0, row.offsetTop - $("songs").offsetTop - 8);
    else toolMessage("当前没有正在播放的歌曲");
  };
  $("btn-hide").onclick = async () => {
    closeOpacity();
    try { await window.pywebview.api.hide_window(); } catch(e) { toolMessage(e.message || String(e)); }
  };
  document.addEventListener("click", e => {
    if (!e.target.closest(".opacity-panel,#btn-background-opacity,#btn-text-opacity,#btn-auto-fade,#btn-fade-settings")) closeOpacity();
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") closeOpacity(); });
  document.querySelectorAll("[data-edge]").forEach(handle => {
    handle.addEventListener("pointerdown", async event => {
      if (!window.pywebview?.api) return;
      event.preventDefault(); handle.setPointerCapture(event.pointerId);
      const x = event.screenX, y = event.screenY, edge = handle.dataset.edge;
      let geom = null, queued = null, sending = false;
      const send = async () => {
        if (sending || !geom || !queued) return;
        sending = true;
        try {
          while (queued) {
            const [px, py] = queued; queued = null;
            const width = Math.max(300, Math.min(5000, geom.w + (edge.includes("e") ? px-x : edge.includes("w") ? x-px : 0)));
            const height = Math.max(280, Math.min(5000, geom.h + (edge.includes("s") ? py-y : edge.includes("n") ? y-py : 0)));
            await window.pywebview.api.resize_window(Math.round(width), Math.round(height), edge);
          }
        } catch(e) { toolMessage(e.message || String(e)); }
        finally { sending = false; }
      };
      handle.onpointermove = e => { queued = [e.screenX, e.screenY]; send(); };
      const stop = e => {
        if (e.type === "pointerup") { queued = [e.screenX, e.screenY]; send(); }
        handle.onpointermove = handle.onpointerup = handle.onpointercancel = null;
      };
      handle.onpointerup = handle.onpointercancel = stop;
      try { geom = await window.pywebview.api.get_geometry(); send(); }
      catch(e) { toolMessage(e.message || String(e)); }
    });
  });
}
document.addEventListener("DOMContentLoaded", bindTools);
if (themePreview) document.addEventListener("DOMContentLoaded", () => renderCapture({theme:"haruka",connected:true,message:"预览 · 模拟歌单",snapshot:{current:"2",playing:true,items:[{id:"1",name:"晴天",singer:"周杰伦"},{id:"2",name:"Lemon",singer:"米津玄師"}]}}));
window.addEventListener("pywebviewready", () => {
  if (themePreview) return;
  refreshCapture();
  refreshPreferences();
  setInterval(refreshPreferences, 150);
  setInterval(refreshCapture, 1500);
});
if (obsSourceMode) document.addEventListener("DOMContentLoaded", () => {
  refreshCapture();
  setInterval(refreshCapture, 500);
});
