/* Prepare the connected page before letting GPT Pro handle its own Reader submit. */
"use strict";

const chatHome = "https://chatgpt.com/";
function readerLocation(value) {
  if (/^https:\/\/chatgpt\.com\/?(?:[?#][^\s]*)?$/.test(value || "")) return chatHome;
  return globalThis.PaperFlowReaderThreads.url(value);
}

function liveChatPage(connection) {
  const age = Date.now() / 1000 - Number(connection?.time);
  return connection?.AI === "ChatGPT" && age >= -1 && age < 90 && readerLocation(connection.url)
    ? connection.url : "";
}

function connectorBusy(connection) {
  return connection?.tasks?.some(task => !["completed", "failed", "cancelled", "error"].includes(task?.status));
}

const submittedReaderRequest = `SELECT 1 FROM messages q
  WHERE q.surface='sidepanel' AND q.scope_key=:scope AND q.role='user' AND q.created_at>=:since
    AND trim(COALESCE(NULLIF(json_extract(q.data_json,'$.userInput'),''),q.content))=:question LIMIT 1`;

function readerSendControl(root) {
  const buttons = Array.from(root.querySelectorAll(".send-button, #generate-stop, button[type=submit], [title], [aria-label]"));
  return buttons.find(button => {
    const label = [button.title, button.getAttribute("aria-label"), button.dataset?.state, button.textContent].join(" ");
    return (button.matches(".send-button, #generate-stop, button[type=submit]") || /^(send|submit|发送|提问)\b/i.test(label.trim()) || /^(发送|提问)/.test(label.trim()))
      && !button.matches(".stop-button, :disabled, [aria-disabled=true]") && !/停止|\bstop\b/i.test(label)
      && button.checkVisibility() && typeof button.click === "function";
  });
}

const completedReaderRequest = `SELECT a.content != '' AS answered, json_extract(a.data_json,'$.url') AS url,
  trim(COALESCE(NULLIF(json_extract(q.data_json,'$.userInput'),''),q.content)) AS question,
  json_extract(a.data_json,'$.failed') AS failed, json_extract(a.data_json,'$.model') AS model
  , EXISTS (SELECT 1 FROM messages old
    WHERE old.surface=q.surface AND old.scope_key=q.scope_key AND old.role='assistant'
      AND old.created_at<q.created_at AND old.content=a.content AND old.content!='') AS repeated
  FROM messages q JOIN messages a USING(surface,scope_key,conversation_id,branch_id,variant_index)
  WHERE q.surface='sidepanel' AND q.scope_key=:scope AND q.role='user' AND a.role='assistant'
    AND a.position=q.position+1 AND q.created_at>=:since
    AND (:question IS NULL OR trim(COALESCE(NULLIF(json_extract(q.data_json,'$.userInput'),''),q.content))=:question)
  ORDER BY q.created_at LIMIT 2`;

class PaperFlowMacReaderRouter {
  constructor(options) { Object.assign(this, options); this.busy = false; }

  static async questionHash(question, webCrypto = globalThis.crypto) {
    const text = new TextEncoder().encode(question.trim());
    const hash = await webCrypto.subtle.digest("SHA-256", text);
    return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
  }

  pendingFor(uid) {
    const saved = this.pending();
    return saved?.uid === uid ? saved : saved?.byPaper?.[uid] || null;
  }

  savePending(uid, request) {
    // Keep the original single-request preference readable across upgrades.
    // A failed verification must not be cleared by another paper's success.
    const saved = this.pending();
    const byPaper = saved?.uid ? { [saved.uid]: saved } : { ...saved?.byPaper };
    if (request) byPaper[uid] = request;
    else delete byPaper[uid];
    const records = Object.values(byPaper);
    this.setPending(records.length > 1 ? { byPaper } : records[0] || null);
  }

  attach(win) {
    const capture = event => {
      if (!this.enabled()) return;
      const path = event.composedPath?.() || [event.target];
      if (event.type === "click" && this.submitting && path.includes(this.submitting)) return;
      const leaf = path.find(node => node?.closest);
      const panel = path.find(node => node?.id === "gpt-side-panel") || leaf?.closest("#gpt-side-panel");
      const root = panel?.querySelector("#input-area-container");
      if (!root || (!path.includes(root) && !root.contains(leaf))) return;
      const reader = win.Zotero_Tabs && this.reader(win.Zotero_Tabs.selectedID);
      // GPT Pro's isConnector() also returns false when the configured web
      // connector is simply waiting for its first browser tab.
      if (!reader) return;
      const input = root.querySelector("textarea, [contenteditable=true], input[type=text]");
      const draft = () => String(input?.value ?? input?.textContent ?? "").trim();
      if (!draft()) return;
      if (event.type === "keydown") {
        if (!path.includes(input) && !input?.contains(leaf)) return;
        if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
      } else {
        const button = (leaf.closest(".send-button, .stop-button") || leaf.closest("button, [role=button], toolbarbutton, #generate-stop, [title], [aria-label]"));
        const label = button && [button.id, button.getAttribute("class"), button.title, button.getAttribute("aria-label"),
          button.getAttribute("data-l10n-id"), button.textContent].join(" ");
        if (!button || button.classList?.contains("stop-button") || !/(send|submit|generate-stop|发送|提问|回答)/i.test(label) ||
            /停止|\bstop\b/i.test([button.title, button.textContent, button.dataset.state].join(" "))) return;
      }
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!this.browserMode() || !win.Meet) {
        this.notice(panel, "ChatGPT 论文模式需要 GPT Pro 的浏览器扩展连接，问题仍在输入框中。");
        return;
      }
      if (this.busy || event.repeat) {
        if (!event.repeat) this.notice(panel, "正在处理上一轮，已保留当前输入。");
        return;
      }
      this.busy = true;
      const question = draft(), tabID = win.Zotero_Tabs.selectedID, attachmentID = reader.itemID;
      const sameReader = () => !this.closed && input?.isConnected && win.Zotero_Tabs.selectedID === tabID
        && this.reader(tabID)?.itemID === attachmentID;
      const current = () => sameReader() && draft() === question;
      const send = () => {
        const button = readerSendControl(root);
        if (!button) throw Error("GPT Pro 侧栏当前没有可用的发送按钮，问题仍在输入框中。");
        this.submitting = button;
        try { button.click(); } finally { this.submitting = null; }
      };
      this.prepare(win, attachmentID, question, current, send, message => {
        if (sameReader()) this.notice(panel, message);
      }).catch(error => {
        if (sameReader()) this.notice(panel, String(error.message || error));
      }).finally(() => { this.dispatching = null; this.busy = false; });
    };
    for (const type of ["keydown", "click"]) win.addEventListener(type, capture, true);
    return () => { for (const type of ["keydown", "click"]) win.removeEventListener(type, capture, true); };
  }

  // Both manual questions and an approved full reading must pass the same
  // connector, attachment and exact browser-tab checks. A resume only routes.
  async route(win, attachmentID, current, status = () => {}, beforeInspect = null) {
    const paper = await this.paper(attachmentID);
    if (!paper || !current()) return;
    const previous = this.pendingFor(paper.uid);
    if (previous) await this.finish(win, previous);
    if (!current()) return;
    const index = await this.history(db => this.threads.read(db));
    const bindings = this.bindings();
    const learned = bindings[paper.uid];
    let target = learned && !this.threads.conflicts(index, paper.uid, learned)
      ? learned : globalThis.PaperFlowReaderThreads.destination(index, paper.uid).url;
    if (Object.entries(bindings).some(([uid, url]) => uid !== paper.uid && url === target)) target = chatHome;
    const connected = () => win.Meet?.Connector;
    const confirmed = liveChatPage(connected());
    const initialProvider = connected()?.AI;
    if (connectorBusy(connected())) throw Error("GPT Pro 仍在处理网页任务，已保留当前输入。");
    let marked = this.opening?.uid === paper.uid ? this.opening.url : "";
    if (readerLocation(marked) !== target) marked = target + "#paperflow-" + win.crypto.randomUUID();
    if (target !== chatHome && readerLocation(confirmed) === target && /#paperflow-[0-9a-f-]{36}$/.test(confirmed)) marked = confirmed;
    this.opening = { uid: paper.uid, url: marked };
    if (!confirmed) status("正在等待 GPT Pro 连接对应的 ChatGPT 页面，问题仍在侧栏。");
    const { tab } = confirmed ? await this.edge("prepare", confirmed, marked) : await this.edge("ensure", marked);
    const end = Date.now() + 45000;
    while (current() && liveChatPage(connected()) !== marked) {
      const provider = connected()?.AI;
      if (provider && provider !== initialProvider && !["ChatGPT", "Disconnected"].includes(provider))
        throw Error("GPT Pro 已切换到其他服务，已保留当前输入。");
      if (Date.now() >= end) throw Error("GPT Pro 尚未连接本篇 ChatGPT 对话，问题仍在输入框中。");
      await this.delay(win);
    }
    if (!current()) return;
    // GPT Pro can acknowledge the URL before the restored conversation renders.
    // Give its connector time to establish the previous-answer baseline.
    if (confirmed !== marked && target !== chatHome && this.settlePage) await this.settlePage(win);
    if (beforeInspect && current()) await beforeInspect(paper);
    const page = await this.edge("inspect", tab);
    if (page.href !== marked || page.url !== target || !current() || !this.browserMode() ||
        connectorBusy(connected()) || liveChatPage(connected()) !== marked)
      throw Error("发送前对话发生变化，问题仍在输入框中。");
    this.opening = null;
    return { paper, tab, target, marked };
  }

  async prepare(win, attachmentID, question, current, send, status = () => {}, beforeInspect = null) {
    // Only automated readings use the pre-inspection hook. Keep their full
    // prompt in memory and store a digest for recovery after a restart.
    const identity = beforeInspect
      ? { questionHash: await PaperFlowMacReaderRouter.questionHash(question, win.crypto) }
      : { question };
    const route = await this.route(win, attachmentID, current, status, beforeInspect);
    if (!route || !current()) return;
    const { paper, tab, target, marked } = route;
    const connected = () => win.Meet?.Connector;
    const request = { ...paper, ...identity, since: Date.now(), tab, target };
    if (this.closed || win.closed || !this.browserMode() || connectorBusy(connected()) ||
        liveChatPage(connected()) !== marked) throw Error("发送前对话发生变化，问题仍在输入框中。");
    this.dispatching = request;
    send(request);
    status("正在确认 GPT Pro 是否已接收问题。");
    const deadline = Date.now() + 15000;
    while (!connectorBusy(connected())) {
      const submitted = await this.history(db => db.execute(submittedReaderRequest, {
        scope: request.scope, since: request.since, question,
      }));
      if (submitted.length) break;
      if (this.closed || win.closed || Date.now() >= deadline)
        throw Error("GPT Pro 尚未确认发送，请核对侧栏草稿和网页。");
      await this.delay(win);
    }
    this.savePending(request.uid, request);
    status("");
    await this.finish(win, request, question);
  }

  async withReader(action) {
    if (this.busy || this.closed) throw Object.assign(Error("阅读侧栏正在处理上一轮。"), { retryable: true });
    this.busy = true;
    try { return await action(); }
    finally { this.dispatching = null; this.busy = false; }
  }

  sendPrepared(root, beforeClick) {
    const button = readerSendControl(root);
    if (!button) throw Error("GPT Pro 未显示可用的发送按钮。");
    this.submitting = button;
    try {
      beforeClick();
      button.click();
    } finally { this.submitting = null; }
  }

  async inspectReplyPage(win, request) {
    const deadline = Date.now() + 15000;
    for (;;) {
      try { return await this.edge("inspect", request.tab); }
      catch (error) {
        // The native host reports a changing URL while ChatGPT replaces the
        // homepage with /c/<id>. Retry only this read, on the same browser tab.
        if (request.target !== chatHome || error.message !== "论文标签页的位置已改变" ||
            this.closed || win.closed || Date.now() >= deadline) throw error;
        await this.delay(win);
      }
    }
  }

  async finish(win, request, question = request.question) {
    const end = Date.now() + 180000;
    let nextObservation = 0;
    while (!this.closed && !win.closed && Date.now() < end) {
      if (request.target === chatHome && Date.now() >= nextObservation) {
        const { url } = await this.inspectReplyPage(win, request);
        if (request.observed && request.observed !== url)
          throw Error("等待首轮回复时网页切换了对话，已暂停绑定。");
        if (url !== chatHome && !request.observed) {
          request = { ...request, observed: url };
          this.savePending(request.uid, request);
        }
        nextObservation = Date.now() + 2500;
      }
      const rows = await this.history(db => db.execute(completedReaderRequest, {
        scope: request.scope, since: request.since, question: question ?? null,
      }));
      if (rows.length > 1) throw Error("发现重复提问，请先核对 GPT Pro 的回复。");
      const get = key => rows[0]?.getResultByName(key);
      if (rows.length && question == null) {
        // If the process restarted, only a unique turn in the same attachment
        // and time range with the exact original prompt can release the hold.
        const actual = get("question");
        if (!actual || await PaperFlowMacReaderRouter.questionHash(actual, win.crypto) !== request.questionHash)
          throw Error("GPT Pro 历史中的问题与本轮不符，请先核对。");
        question = actual;
      }
      if (get("failed")) { this.savePending(request.uid, null); throw Error("GPT Pro 本轮回复失败。"); }
      if (get("repeated") && !connectorBusy(win.Meet?.Connector)) {
        this.savePending(request.uid, null);
        throw Error("GPT Pro 返回了这篇论文已有的答复，已暂停归档，请核对网页本轮回答。");
      }
      if (!get("repeated") && get("answered") && String(get("model")).toLowerCase() === "chatgpt" && get("url")) {
        const recorded = readerLocation(get("url"));
        const actual = (await this.inspectReplyPage(win, request)).url;
        if (actual === chatHome && request.target === chatHome && !request.observed) {
          await this.delay(win);
          continue;
        }
        const linked = readerLocation(win.Meet?.Connector?.url);
        const allowed = value => value === actual || (request.target === chatHome && value === chatHome);
        if (win.Meet?.Connector?.AI !== "ChatGPT" || actual === chatHome || !allowed(recorded) || !allowed(linked) ||
            (request.observed && actual !== request.observed) ||
            (request.target !== chatHome && actual !== request.target))
          throw Error("网页地址与本轮 GPT Pro 回复不一致，已暂停会话绑定。");
        const bindings = this.bindings();
        const index = await this.history(db => this.threads.read(db));
        if (this.threads.conflicts(index, request.uid, actual) ||
            Object.entries(bindings).some(([uid, url]) => uid !== request.uid && url === actual))
          throw Error("网页对话已关联其他论文，已暂停会话绑定。");
        if (linked === chatHome) {
          await this.edge("refresh", request.tab, actual);
          const deadline = Date.now() + 20000;
          while (win.Meet?.Connector?.AI !== "ChatGPT" || readerLocation(win.Meet.Connector.url) !== actual) {
            if (this.closed || win.closed || Date.now() >= deadline)
              throw Error("GPT Pro 尚未确认新建对话的地址。");
            await this.delay(win);
          }
        }
        this.setBindings({ ...bindings, [request.uid]: actual });
        this.savePending(request.uid, null);
        return;
      }
      await this.delay(win);
    }
    throw Error("仍在等 GPT Pro 保存上一轮回复，已保留提问，未再次发送。");
  }
}
globalThis.PaperFlowMacReaderRouter = PaperFlowMacReaderRouter;
if (typeof module !== "undefined") module.exports = { PaperFlowMacReaderRouter };
