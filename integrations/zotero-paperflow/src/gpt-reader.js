/* Only interact with GPT Pro through its mounted Reader controls. Unknown
 * versions must leave the existing manual copy / import path usable. */
"use strict";

(() => {
  const error = (code, retryable = false) => Object.assign(Error(code), { code, retryable });
  const visible = node => node && node.isConnected !== false && node.checkVisibility?.() === true;
  const all = (node, selector) => Array.from(node.querySelectorAll(selector)).filter(visible);
  const one = nodes => nodes.length === 1 ? nodes[0] : null;
  const label = node => [node.value, node.getAttribute("label"), node.getAttribute("aria-label"),
    node.getAttribute("data-l10n-id"), node.textContent].filter(Boolean);
  const fullText = text => /^(?:PDF\s*全文|PDF full text|zoterogpt-pdf-full-text)$/i.test(text.trim());
  const draft = input => String(input.value ?? input.textContent ?? "").replace(/\r\n?/g, "\n");

  class PaperFlowGptReader {
    constructor(win, router) {
      this.win = win;
      this.router = router;
    }

    delay() { return new Promise(resolve => this.win.setTimeout(resolve, 100)); }

    controls() {
      const doc = this.win.document;
      const panel = one(all(doc, "#gpt-side-panel"));
      const tab = this.win.Zotero_Tabs.selectedID;
      const context = doc.getElementById?.(tab + "-context");
      if (!panel || (context && !context.contains(panel))) return null;
      const root = one(all(panel, "#input-area-container"));
      const input = root && one(all(root, "textarea, [contenteditable=true], input[type=text]"));
      return input ? { panel, root, input } : null;
    }

    async reveal(current) {
      if (!current()) throw error("selection-changed");
      const existing = this.controls();
      if (existing) return existing;
      const nav = this.win.document.getElementById("zotero-context-pane-sidenav");
      const button = nav && one(all(nav, "button, toolbarbutton, [role=button], [data-pane]").filter(node =>
        [node.title, node.getAttribute("tooltiptext"), node.getAttribute("aria-label"),
          node.getAttribute("data-pane")].some(value => /^(?:GPT(?: Pro)?|zoterogpt-GPT)$/i.test(value || ""))));
      button?.click?.();
      for (let i = 0; i < 60 && current(); i++) {
        await this.delay();
        const controls = this.controls();
        if (controls && current()) return controls;
      }
      throw error(current() ? "unsupported" : "selection-changed");
    }

    mode({ panel, input }) {
      const placeholder = input.getAttribute("placeholder") || input.getAttribute("data-placeholder") || "";
      if (placeholder) return /PDF\s*全文|PDF full text|full text of (?:the )?PDF|using the full PDF\b/i.test(placeholder);
      const controls = all(panel, "#chat-mode-menulist, [data-context-mode], select, menulist, [aria-checked=true]");
      return controls.some(node => {
        const selected = node.selectedItem || node.selectedOptions?.[0];
        return selected ? label(selected).some(fullText) :
          [node.value, node.getAttribute("data-context-mode")].some(value => value && fullText(value));
      });
    }

    check({ panel, input, root }, expected) {
      if (this.controls()?.input !== input) throw error("selection-changed");
      if (draft(input) !== expected || input.message && Object.keys(input.message).length ||
          panel.querySelectorAll("#items-container .sidepanel-file-context, #all-context-container #items-container > *, #all-context-container [data-item-id]").length)
        throw error("draft");
      if (input.disabled || input.readOnly || root.classList?.contains("agent-awaiting-input") ||
          all(root, ".stop-button, [data-state=stop]").length)
        throw error("busy", true);
    }

    async requireFullText(controls, current) {
      this.check(controls, "");
      if (this.mode(controls)) return;
      const choices = [];
      for (const list of all(controls.panel, "#chat-mode-menulist, select, menulist")) {
        const option = one(Array.from(list.querySelectorAll("option, menuitem")).filter(node =>
          !node.disabled && label(node).some(fullText)));
        if (option) choices.push({ list, option });
      }
      const choice = one(choices);
      if (!current()) throw error("selection-changed");
      if (!choice) throw error("fulltext");
      const { list, option } = choice;
      if (option.doCommand) option.doCommand();
      else {
        list.value = option.value;
        list.dispatchEvent(new this.win.Event("change", { bubbles: true }));
      }
      await this.delay();
      if (!current()) throw error("selection-changed");
      if (!this.mode(controls)) throw error("fulltext");
      this.check(controls, "");
    }

    write(input, text) {
      if ("value" in input) {
        const type = input.localName === "textarea" ? this.win.HTMLTextAreaElement : this.win.HTMLInputElement;
        const setter = Object.getOwnPropertyDescriptor(type?.prototype || {}, "value")?.set;
        if (setter) setter.call(input, text);
        else input.value = text;
      } else input.textContent = text;
      input.dispatchEvent(new this.win.Event("input", { bubbles: true }));
    }

    async send({ attachmentID, job, prompt, current, verify, markSending, progress = () => {} }) {
      const router = this.router;
      const controls = await this.reveal(current);
      await this.requireFullText(controls, current);
      const { input, root } = controls;
      let inserted = false, attempted = false;
      const valid = () => {
        if (!current()) return false;
        this.check(controls, inserted ? prompt : "");
        if (!this.mode(controls)) throw error("fulltext");
        return true;
      };
      try {
        progress("正在连接本篇 ChatGPT 会话");
        await router.prepare(this.win, attachmentID, prompt, valid, () => {
          router.sendPrepared(root, () => {
            if (!inserted || !valid()) throw error("selection-changed");
            markSending();
            attempted = true;
          });
        }, undefined, async paper => {
          if (paper.uid !== job.uid || paper.scope !== "library:" + job.libraryID + ":attachment:" + job.attachmentKey ||
              (job.vaultKey && paper.vaultKey !== job.vaultKey) ||
              (paper.sha256 && (paper.sha256 !== job.sha256 || paper.sourceVersion !== job.sourceVersion)))
            throw error("mapping");
          progress("发送前正在复核 PDF 与会话");
          await verify();
          if (!valid()) throw error("selection-changed");
          inserted = true;
          this.write(input, prompt);
          await this.delay();
        });
        if (!attempted) throw error("selection-changed");
      } catch (cause) {
        if (inserted && !attempted && draft(input) === prompt) this.write(input, "");
        if (attempted || cause.code) throw cause;
        if (!current()) throw error("selection-changed");
        if (/未显示可用的发送按钮/.test(cause.message)) throw error("unsupported");
        if (/对话发生变化|上一轮|关联|历史/.test(cause.message)) throw error("history");
        throw error("connector", true);
      }
    }
  }

  globalThis.PaperFlowGptReader = PaperFlowGptReader;
  if (typeof module !== "undefined") module.exports = { PaperFlowGptReader };
})();
