/* Only read GPT Pro's Reader history. Web thread URLs stay on this device. */
"use strict";

function chatGPTThread(url) {
  const match = /^https:\/\/chatgpt\.com\/c\/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\/?(?:[?#][^\s]*)?$/i.exec(url || "");
  return match ? "https://chatgpt.com/c/" + match[1].toLowerCase() : "";
}

// Include legacy and unidentified owners when checking exclusivity, but only
// adopt links from successful Reader web replies with known paper identity.
const threadHistory = `SELECT a.scope_key, c.metadata_json, json_extract(a.data_json,'$.url') AS url,
  MAX(CASE WHEN json_extract(a.data_json,'$.api')='Zotero GPT Connector' OR
    (json_extract(a.data_json,'$.api')='https://api.openai.com/v1/chat/completions'
     AND lower(json_extract(a.data_json,'$.model'))='chatgpt') THEN a.created_at ELSE 0 END) AS verified
  FROM messages a LEFT JOIN conversations c USING(surface,scope_key,conversation_id)
  WHERE a.surface='sidepanel' AND a.role='assistant' AND a.content != ''
    AND NOT COALESCE(json_extract(a.data_json,'$.failed'),0)
    AND json_extract(a.data_json,'$.url') LIKE :threadPattern
  GROUP BY a.scope_key,c.metadata_json,url`;

class PaperFlowReaderThreads {
  static url(value) { return chatGPTThread(value); }
  constructor(resolvePaper) { this.resolvePaper = resolvePaper; }

  async read(db) {
    const threads = new Map(), identities = new Map();
    for (const row of await db.execute(threadHistory, { threadPattern: "https://chatgpt.com/c/%" })) {
      const get = name => row.getResultByName(name);
      const url = chatGPTThread(get("url"));
      if (!url) continue;
      const scope = String(get("scope_key"));
      let meta;
      try { meta = JSON.parse(get("metadata_json") || "{}") || {}; }
      catch (_) { meta = {}; }
      const match = /^library:(\d+):attachment:([A-Z0-9]{8})$/.exec(scope);
      const library = Number(match?.[1] || meta.libraryID);
      const key = match?.[2] || scope;
      let paper = "";
      if (library > 0 && /^[A-Z0-9]{8}$/.test(key) && (!meta.libraryID || Number(meta.libraryID) === library)
          && (!meta.attachmentKey || meta.attachmentKey === key)) {
        const id = JSON.stringify([library, key, meta.parentItemKey || ""]);
        if (!identities.has(id)) identities.set(id, await this.resolvePaper(library, key, meta.parentItemKey));
        paper = identities.get(id) || "";
      }
      const entry = threads.get(url) || { owners: new Set(), verified: 0 };
      entry.owners.add(paper);
      if (paper) entry.verified = Math.max(entry.verified, Number(get("verified")) || 0);
      threads.set(url, entry);
    }
    return threads;
  }

  static destination(threads, paper) {
    if (!paper) throw Error("无法确定当前 PDF 对应的论文");
    let latest = 0, url = "";
    for (const [candidate, entry] of threads) {
      if (entry.owners.size === 1 && entry.owners.has(paper) && entry.verified > latest) {
        latest = entry.verified;
        url = candidate;
      }
    }
    return { mode: url ? "resume" : "new", url: url || "https://chatgpt.com/" };
  }

  conflicts(threads, paper, url) {
    const owners = threads.get(chatGPTThread(url))?.owners;
    return Boolean(owners && [...owners].some(owner => owner && owner !== paper));
  }
}

globalThis.PaperFlowReaderThreads = PaperFlowReaderThreads;
if (typeof module !== "undefined") module.exports = { PaperFlowReaderThreads, chatGPTThread, threadHistory };
