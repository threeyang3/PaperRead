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

// Versioned keys are kept in PaperFlow's own preferences. Never infer
// ownership of a new PDF from an older URL that only names the paper.
function conversationKey(paper, kind = "reading") {
  if (!paper.sha256 && !paper.sourceVersion && !paper.vaultKey) return paper.uid;
  if (!paper.uid || !paper.vaultKey || !Number.isSafeInteger(paper.libraryID) || paper.libraryID < 1 ||
      !Number.isSafeInteger(paper.sourceVersion) || paper.sourceVersion < 1 ||
      !/^[0-9a-f]{64}$/.test(paper.sha256)) throw Error("请先核对当前论文库、PDF 和版本。");
  return JSON.stringify([paper.vaultKey, paper.libraryID, paper.uid, paper.sourceVersion, paper.sha256, kind]);
}

function activeKey(paper, bindings, comparison = false) {
  if (comparison) return conversationKey(paper, "comparison");
  const previous = conversationKey(paper, "previous");
  return bindings[previous] ? previous : conversationKey(paper);
}

function otherBinding(bindings, key, target) {
  return Object.entries(bindings).some(([owner, value]) => {
    if (owner === key || value !== target) return false;
    // Explicit continuations may share an existing thread only within
    // the same Vault, Zotero library and paper, never with a comparison.
    if (bindings[key] === target && owner.startsWith("[") && key.startsWith("[")) {
      const a = JSON.parse(owner), b = JSON.parse(key);
      if (a[0] === b[0] && a[1] === b[1] && a[2] === b[2] &&
          (a[5] === "previous" || b[5] === "previous") && a[5] !== "comparison" && b[5] !== "comparison") return false;
    }
    return true;
  });
}

function sameTurn(a, b) {
  return a && b && a.detached === b.detached && a.uid === b.uid && a.scope === b.scope && a.since === b.since &&
    a.questionHash === b.questionHash && a.question === b.question && a.routeKey === b.routeKey &&
    a.jobId === b.jobId && a.sha256 === b.sha256 && a.vaultKey === b.vaultKey;
}

class PaperFlowMacReaderRouter {
  constructor(options) { Object.assign(this, options); this.busy = false; }

  static async questionHash(question, webCrypto = globalThis.crypto || globalThis.Zotero?.getMainWindow?.()?.crypto) {
    const text = new TextEncoder().encode(question.trim());
    const hash = await webCrypto.subtle.digest("SHA-256", text);
    return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
  }

  pendingRecords() {
    const saved = this.pending();
    return saved?.uid ? [saved] : Object.values(saved?.byPaper || {});
  }

  pendingFor(uid, paper = null, comparison = false) {
    const records = this.pendingRecords().filter(record => !record.detached && record.uid === uid);
    if (!paper) return records[0] || null;
    return records.find(record => record.routeKey === conversationKey(paper, comparison ? "comparison" : "reading") ||
      !record.routeKey && !comparison && record.scope === paper.scope) || null;
  }

  pendingTurn(uid, packet, askedAt) {
    // A discussion can arrive while another version of this paper is
    // pending. Give the history consumer only a turn from that PDF.
    return [this.dispatching, ...this.pendingRecords()].filter(r => r && !r.released &&
      r.uid === uid && (!r.sha256 || !packet || r.sha256 === packet.pdf_sha256 &&
        r.sourceVersion === packet.source_version) && (askedAt == null || r.since <= askedAt) &&
      (!r.detached || askedAt <= r.detachedAt))
      .sort((a, b) => b.since - a.since)[0] || null;
  }

  savePending(request, clear = false, replacement = null) {
    // Legacy requests used uid alone. Keep them readable while preserving
    // independent versions and comparisons across restarts.
    const records = this.pendingRecords().filter(record => !sameTurn(record, request));
    if (replacement) records.push(replacement);
    else if (!clear) records.push(request);
    this.setPending(records.length > 1 ? { byPaper: Object.fromEntries(records.map(record =>
      [record.detached ? JSON.stringify(["detached", record.routeKey || record.uid, record.since]) :
        record.routeKey || record.uid, record])) } : records[0] || null);
  }

  pendingReading(job, vaultKey) {
    const matches = request => request?.uid === job.uid && request.questionHash && !request.released && !request.detached &&
      request.scope === "library:" + job.libraryID + ":attachment:" + job.attachmentKey &&
      Math.abs(request.since - job.sentAt) <= 1000 &&
      (!request.vaultKey || request.vaultKey === vaultKey) &&
      (!request.sha256 || request.sha256 === job.sha256 && request.sourceVersion === job.sourceVersion) &&
      (request.jobId === job.id || !request.routeKey && request.jobId == null);
    return this.pendingRecords().find(matches) || (matches(this.dispatching) ? this.dispatching : null);
  }

  releaseReading(job, vaultKey) {
    const request = this.pendingReading(job, vaultKey);
    if (!request) return false;
    if (sameTurn(this.dispatching, request)) this.dispatching.released = true;
    this.savePending(request, true);
    return true;
  }

  status(win, paper) {
    const connection = win?.Meet?.Connector;
    const url = readerLocation(liveChatPage(connection));
    const bindings = this.bindings();
    const key = paper && activeKey(paper, bindings);
    const bound = key && globalThis.PaperFlowReaderThreads.url(bindings[key]);
    const other = paper?.sha256 && conversationKey(paper, "comparison");
    const comparison = other && globalThis.PaperFlowReaderThreads.url(bindings[other]);
    return {
      connected: Boolean(url), busy: Boolean(this.busy || connectorBusy(connection)),
      pending: Boolean(paper && this.pendingFor(paper.uid, paper)),
      comparisonPending: Boolean(other && this.pendingFor(paper.uid, paper, true)),
      comparisonBound: Boolean(comparison),
      comparisonMatched: Boolean(comparison && url === comparison && !otherBinding(bindings, other, comparison)),
      bound: Boolean(bound), matched: Boolean(bound && url === bound && !otherBinding(bindings, key, bound)),
      mode: paper && key !== conversationKey(paper) ? "previous" : "independent",
    };
  }

  async setConversation(paper, mode, previous) {
    const comparison = mode === "reset-comparison", reset = mode === "reset" || comparison;
    if (!paper?.sha256 || !reset && !["independent", "previous"].includes(mode)) throw Error("请先核对当前 PDF。");
    const pending = this.pendingFor(paper.uid, paper, comparison);
    // A legacy hashed prompt was always a full reading. Only an actual
    // receipt can clear it or a pending versioned reading with a job ID.
    if (this.closed || this.busy || pending && (!reset || pending.jobId != null || !pending.routeKey && pending.questionHash))
      throw Error("请先处理本篇尚未确认的回复。");
    const own = conversationKey(paper, comparison ? "comparison" : "reading");
    const bindings = { ...this.bindings() };
    const snapshot = JSON.stringify(bindings);
    if (!comparison) delete bindings[conversationKey(paper, "previous")];
    if (mode === "previous") {
      if (!previous || previous.uid !== paper.uid || previous.vaultKey !== paper.vaultKey ||
          previous.libraryID !== paper.libraryID || previous.sourceVersion >= paper.sourceVersion ||
          previous.sha256 === paper.sha256) throw Error("上一版与当前论文或文库不符。");
      const key = activeKey(previous, bindings);
      const url = globalThis.PaperFlowReaderThreads.url(bindings[key]);
      if (!url || this.pendingFor(previous.uid, previous)) throw Error("暂无已核对的上一版会话，请使用独立会话。");
      const index = await this.history(db => this.threads.read(db));
      if (this.closed || this.busy || JSON.stringify(this.bindings()) !== snapshot ||
          this.pendingFor(paper.uid, paper) || this.pendingFor(previous.uid, previous) ||
          this.threads.conflicts(index, paper.uid, url) || otherBinding(bindings, key, url)) throw Error("上版对话归属未能确认，请核对。");
      bindings[conversationKey(paper, "previous")] = url;
    }
    if (reset) {
      if (pending) {
        // A disconnected follow-up must not reappear as a verified reply.
        // Retain a time-bounded fingerprint for the history consumer, not
        // the old browser tab, conversation URL or the question itself.
        const { uid, scope, vaultKey, sha256, sourceVersion, routeKey, since } = pending;
        const questionHash = pending.questionHash || await PaperFlowMacReaderRouter.questionHash(pending.question);
        if (this.closed || this.busy || JSON.stringify(this.bindings()) !== snapshot ||
            !sameTurn(pending, this.pendingFor(uid, paper, comparison))) throw Error("会话状态已变化，请重新核对。");
        const detached = { uid, scope, vaultKey, sha256, sourceVersion, routeKey, since, questionHash,
          detached: true, detachedAt: Math.max(since, Date.now()) };
        this.savePending(pending, true, detached);
      }
      delete bindings[own];
    }
    this.setBindings(bindings);
    return mode === "previous" ? "已选择沿用上一版会话。" :
      reset ? "已断开本版关联，下次将新建会话。原对话仍保留。" : "已选择本版独立会话。";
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
    const { comparison = false, job } = this.context || {};
    if (comparison && !paper.sha256) throw Error("请先核对版本对比的 PDF。");
    if (job && paper.sha256 && (job.sha256 !== paper.sha256 || job.sourceVersion !== paper.sourceVersion ||
        job.libraryID !== paper.libraryID)) throw Object.assign(Error("论文版本已更改。"), { code: "pdf-changed" });
    const previous = this.pendingFor(paper.uid, paper, comparison);
    if (previous) await this.finish(win, previous);
    if (!current()) return;
    const index = await this.history(db => this.threads.read(db));
    const bindings = this.bindings();
    const routeKey = conversationKey(paper, comparison ? "comparison" : "reading");
    const bindingKey = activeKey(paper, bindings, comparison);
    const learned = globalThis.PaperFlowReaderThreads.url(bindings[bindingKey]);
    let target = learned && !this.threads.conflicts(index, paper.uid, learned)
      ? learned : routeKey === paper.uid ? globalThis.PaperFlowReaderThreads.destination(index, paper.uid).url : chatHome;
    if (otherBinding(bindings, bindingKey, target)) target = chatHome;
    if (bindingKey !== routeKey && target === chatHome) throw Error("上版对话关联已变化，请重新核对。");
    const connected = () => win.Meet?.Connector;
    const confirmed = liveChatPage(connected());
    const initialProvider = connected()?.AI;
    if (connectorBusy(connected())) throw Error("GPT Pro 仍在处理网页任务，已保留当前输入。");
    let marked = this.opening?.key === bindingKey ? this.opening.url : "";
    if (readerLocation(marked) !== target) marked = target + "#paperflow-" + win.crypto.randomUUID();
    if (target !== chatHome && readerLocation(confirmed) === target && /#paperflow-[0-9a-f-]{36}$/.test(confirmed)) marked = confirmed;
    this.opening = { key: bindingKey, url: marked };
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
    else if (paper.sha256 && current()) {
      // The user may have replaced a PDF while the Connector was warming up.
      const latest = await this.paper(attachmentID);
      if (!latest || latest.scope !== paper.scope || activeKey(latest, this.bindings(), comparison) !== bindingKey)
        throw Error("PDF 或版本关联已变化，请重新核对。");
    }
    const page = await this.edge("inspect", tab);
    if (page.href !== marked || page.url !== target || !current() || !this.browserMode() ||
        connectorBusy(connected()) || liveChatPage(connected()) !== marked)
      throw Error("发送前对话发生变化，问题仍在输入框中。");
    this.opening = null;
    const { uid, scope, sha256, libraryID, sourceVersion, vaultKey } = paper;
    const owner = sha256 ? { uid, scope, sha256, libraryID, sourceVersion, vaultKey, routeKey, bindingKey } : paper;
    return { paper: owner, tab, target, marked };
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
    if (this.context?.job) request.jobId = this.context.job.id;
    if (this.closed || win.closed || !this.browserMode() || connectorBusy(connected()) ||
        liveChatPage(connected()) !== marked) throw Error("发送前对话发生变化，问题仍在输入框中。");
    this.dispatching = request;
    send(request);
    status("正在确认 GPT Pro 是否已接收问题。");
    const deadline = Date.now() + 15000;
    while (!connectorBusy(connected())) {
      if (request.released) return;
      const submitted = await this.history(db => db.execute(submittedReaderRequest, {
        scope: request.scope, since: request.since, question,
      }));
      if (submitted.length) break;
      if (this.closed || win.closed || Date.now() >= deadline)
        throw Error("GPT Pro 尚未确认发送，请核对侧栏草稿和网页。");
      await this.delay(win);
    }
    if (request.released) return;
    this.savePending(request);
    status("");
    await this.finish(win, request, question);
  }

  async withReader(action, context = {}) {
    if (this.busy || this.closed) throw Object.assign(Error("阅读侧栏正在处理上一轮。"), { retryable: true });
    this.busy = true;
    this.context = context;
    try { return await action(); }
    finally { this.context = null; this.dispatching = null; this.busy = false; }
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
    const pending = () => this.pendingRecords().some(record => sameTurn(record, request));
    while (!this.closed && !win.closed && Date.now() < end) {
      if (!pending()) return;
      if (request.target === chatHome && Date.now() >= nextObservation) {
        const { url } = await this.inspectReplyPage(win, request);
        if (!pending()) return;
        if (request.observed && request.observed !== url)
          throw Error("等待首轮回复时网页切换了对话，已暂停绑定。");
        if (url !== chatHome && !request.observed) {
          request = { ...request, observed: url };
          this.savePending(request);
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
      if (get("failed")) { this.savePending(request, true); throw Error("GPT Pro 本轮回复失败。"); }
      if (get("repeated") && !connectorBusy(win.Meet?.Connector)) {
        this.savePending(request, true);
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
        const key = request.bindingKey || request.uid;
        if (!pending()) return;
        if (this.threads.conflicts(index, request.uid, actual) || otherBinding(bindings, key, actual))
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
        if (!pending()) return;
        const current = this.bindings();
        if (otherBinding(current, key, actual) || current[key] !== bindings[key])
          throw Error("对话关联已变化，请重新核对。");
        this.setBindings({ ...current, [key]: actual });
        this.savePending(request, true);
        return;
      }
      await this.delay(win);
    }
    throw Error("仍在等 GPT Pro 保存上一轮回复，已保留提问，未再次发送。");
  }
}
globalThis.PaperFlowMacReaderRouter = PaperFlowMacReaderRouter;
if (typeof module !== "undefined") module.exports = { PaperFlowMacReaderRouter };
