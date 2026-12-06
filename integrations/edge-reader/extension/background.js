/* Route ordinary ChatGPT pages. GPT Pro owns all prompts and responses. */
"use strict";

const hostName = "io.github.threeyang3.paperflow.reader";
const site = "https://chatgpt.com/";
const thread = /^\/c\/[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\/?$/i;
const marker = /^#paperflow-[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i;

function locationOf(raw) {
  try {
    const u = new URL(raw);
    if (u.origin + "/" !== site || u.username || u.password || (u.pathname !== "/" && !thread.test(u.pathname))) return "";
    return u.origin + (u.pathname.replace(/\/$/, "") || "/");
  } catch { return ""; }
}

async function route(browser, [action, first, second]) {
  if (action === "check" || action === "authorize") return {ready: true};
  if (action === "status") {
    const tabs = await browser.tabs.query({url: site + "*"});
    return {ready: true, chatTabs: tabs.length};
  }
  if (action === "inspect" || action === "refresh") {
    if (!/^\d+$/.test(first)) throw Error("标签页标识无效");
    const tab = await browser.tabs.get(Number(first));
    const url = locationOf(tab.url);
    if (tab.incognito || !url || tab.pendingUrl && tab.pendingUrl !== tab.url) throw Error("论文标签页的位置已改变");
    if (action === "refresh") {
      if (url !== second) throw Error("待刷新的对话已改变");
      await browser.tabs.reload(tab.id);
    }
    return {url, href: tab.url, tab: String(tab.id)};
  }
  if (action !== "ensure" && action !== "prepare") throw Error("未知的页面请求");
  const target = action === "ensure" ? first : second;
  const base = locationOf(target);
  if (!base || !marker.test(new URL(target).hash) || target !== base + new URL(target).hash) throw Error("论文对话地址无效");
  const tabs = (await browser.tabs.query({url: site + "*"})).filter(t => !t.incognito);
  const exact = tabs.filter(t => t.url === target);
  if (exact.length > 1) throw Error("有多个相同的论文页面，暂缓发送");
  if (exact.length) return {tab: String(exact[0].id)};
  const {readerTab} = await browser.storage.session.get("readerTab");
  // Only navigate our own page, or the exact ordinary page reported by GPT Pro.
  // Never replace a selected tab in the user's focused window.
  let tab;
  if (action === "prepare" && locationOf(first)) {
    const connected = tabs.filter(t => t.url === first);
    if (connected.length > 1) throw Error("无法区分 GPT Pro 所连接的标签页，暂缓发送");
    if (connected.length === 1) tab = connected[0];
  }
  if (!tab) tab = tabs.find(t => t.id === readerTab && locationOf(t.url));
  if (tab?.active && (await browser.windows.get(tab.windowId)).focused) tab = undefined;
  if (tab && !tab.pendingUrl) {
    const previous = tab.url;
    await browser.tabs.update(tab.id, {url: target});
    if (locationOf(previous) === base && previous !== target) await browser.tabs.reload(tab.id);
  } else {
    const windows = await browser.windows.getAll({windowTypes: ["normal"]});
    const ordinary = windows.filter(w => !w.incognito);
    const win = ordinary.find(w => w.focused) || ordinary[0];
    if (!win) throw Error("Edge 当前没有普通窗口，问题已保留");
    tab = await browser.tabs.create({windowId: win.id, url: target, active: false});
  }
  await browser.storage.session.set({readerTab: tab.id});
  return {tab: String(tab.id)};
}

if (typeof chrome !== "undefined") {
  let port;
  function connect() {
    if (port) return;
    const current = chrome.runtime.connectNative(hostName);
    port = current;
    current.onDisconnect.addListener(() => {
      void chrome.runtime.lastError;
      if (port === current) port = undefined;
      chrome.alarms.create("reconnect", {delayInMinutes: 1});
    });
    current.onMessage.addListener(async ({id, args}) => {
      let reply;
      try { reply = await route(chrome, args); }
      catch (error) { reply = {error: error.message}; }
      if (port === current) current.postMessage({id, reply});
    });
  }
  chrome.alarms.onAlarm.addListener(a => { if (a.name === "reconnect") connect(); });
  chrome.runtime.onStartup.addListener(connect);
  chrome.runtime.onInstalled.addListener(connect);
  connect();
}
if (typeof module !== "undefined") module.exports = {route, locationOf};
