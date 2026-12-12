/* 主窗和小窗共用 OBS 浏览器源入口。 */
"use strict";
async function openObsSource() {
  const bridge = window.pywebview?.api;
  if (!bridge?.get_obs_source) return;
  const existing = document.getElementById("obs-source-dialog");
  if (existing) { existing.querySelector("input")?.focus(); return; }
  const create = (tag, text, cls) => {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (cls) element.className = cls;
    return element;
  };
  const modal = create("div", null, "obs-link-modal");
  modal.id = "obs-source-dialog";
  const card = create("section", null, "obs-link-card");
  card.setAttribute("role", "dialog"); card.setAttribute("aria-modal", "true");
  card.setAttribute("aria-labelledby", "obs-source-title");
  const heading = create("h2", "OBS 透明歌单"); heading.id = "obs-source-title";
  const content = create("div", null, "obs-link-body");
  content.append(create("p", "在 OBS 添加「浏览器」源，将下方链接粘贴到 URL，宽度 420、高度 620。用它替换原来的歌单窗口采集。"),
    create("p", "背景和文字独立透明度、失焦自动淡出、歌单、主题和精简模式会同步。收起小窗仍继续显示，点歌台需保持运行。"));
  const input = create("input"); input.readOnly = true; input.setAttribute("aria-label", "OBS 浏览器源链接");
  const status = create("p", "正在准备链接…"); status.setAttribute("role", "status");
  const actions = create("div", null, "obs-link-actions");
  const copy = create("button", "复制链接"), close = create("button", "关闭"); copy.disabled = true;
  actions.append(copy, close); content.append(input, status); card.append(heading, content, actions); modal.append(card); document.body.append(modal);
  const previous = document.activeElement;
  const dismiss = () => { modal.remove(); document.removeEventListener("keydown", keydown); previous?.focus(); };
  const keydown = event => {
    if (event.key === "Escape") { event.stopImmediatePropagation(); dismiss(); }
    if (event.key === "Tab") {
      const focusable = [input, copy, close].filter(element => !element.disabled);
      const index = focusable.indexOf(document.activeElement);
      if (event.shiftKey && index <= 0) { event.preventDefault(); focusable.at(-1).focus(); }
      else if (!event.shiftKey && index === focusable.length - 1) { event.preventDefault(); input.focus(); }
    }
  };
  close.onclick = dismiss; modal.onclick = event => { if (event.target === modal) dismiss(); };
  document.addEventListener("keydown", keydown);
  copy.onclick = async () => {
    copy.disabled = true;
    try { await bridge.copy_obs_source(); status.textContent = "已复制，粘贴到 OBS 浏览器源的 URL。"; }
    catch (error) { status.textContent = error.message || String(error); input.focus(); input.select(); }
    finally { copy.disabled = false; }
  };
  try {
    const info = await bridge.get_obs_source();
    input.value = info.url; copy.disabled = false;
    status.textContent = "在小窗调整背景／文字；OBS 跟随小窗焦点自动淡背景。";
    input.focus(); input.select();
  } catch (error) { status.textContent = error.message || String(error); }
}
document.addEventListener("DOMContentLoaded", () => {
  const button = document.getElementById("btn-obs-source");
  if (button) button.addEventListener("click", openObsSource);
});
