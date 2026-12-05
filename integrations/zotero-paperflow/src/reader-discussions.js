/* Consume completed GPT Pro Reader history. The source is opened read-only. */
"use strict";

const readerSites = { "chatgpt.com": "chatgpt-web", "gemini.google.com": "gemini-web", "chat.deepseek.com": "deepseek-web" };

function readerSection(question, previous) {
  const topics = [
    ["limitations", /局限|不足|失败原因|限制|limitation|weakness/i],
    ["results", /结果|成功率|提升多少|效果如何|results?|performance gain/i],
    ["experiments", /实验|仿真|消融|评测|训练数据|数据集|基线|experiment|simulat|ablation|benchmark|dataset|evaluat/i],
    ["contributions", /贡献|创新点|新意|contribution|novelty/i],
    ["method", /方法|架构|算法|训练|模型|推导|公式|原理|method|architectur|algorithm|training|mechanism/i],
    ["problem", /研究问题|动机|解决什么|目的|motivation|research question/i],
  ];
  return topics.find(([, pattern]) => pattern.test(question))?.[0] || previous || "problem";
}

function sidebarPacket(turn, source, previous) {
  const host = /^https:\/\/([a-z0-9.-]+)(?:[/?#]|$)/i.exec(turn.url || "")?.[1]?.toLowerCase();
  const provider = Object.hasOwn(readerSites, host) && readerSites[host];
  if (!provider || !turn.model || !turn.question.trim() || !turn.answer.trim()) return null;
  // GPT Pro 3.1.209 can persist its default API setting on a web reply.
  // In that representation require both the site's native URL and its display name.
  if (turn.api !== "Zotero GPT Connector" &&
      !(turn.api === "https://api.openai.com/v1/chat/completions" && turn.model.toLowerCase() === provider.replace("-web", ""))) return null;
  const section = readerSection(turn.question, previous);
  const identity = {
    paper_uid: source.snapshot.paper_uid, source_version: source.sourceVersion || source.snapshot.paper_arxiv_version,
    pdf_sha256: source.sha256, provider, producer: "gpt-pro",
  };
  // A prompted structured reply already carries its own identity and section.
  // Only accept it if the independent Reader evidence agrees.
  const fenced = turn.answer.match(/^```(?:json)?\s*\n([\s\S]*?)\n```\s*$/i);
  let structured;
  try { structured = JSON.parse(fenced ? fenced[1] : turn.answer); } catch (_) {}
  if (["paperflow.discussion.v1", "paperflow.web-analysis.v1"].includes(structured?.protocol)) {
    if (Object.entries(identity).some(([key, value]) => structured[key] !== value)) return null;
    return structured;
  }
  return { ...identity, protocol: "paperflow.discussion.v1", section, model: turn.model,
    discussed_at: new Date(turn.time).toISOString(), question: turn.question, answer: turn.answer };
}

const readerHistoryScopes = `
  SELECT m.scope_key, m.conversation_id, c.metadata_json, MAX(m.created_at) AS newest, COUNT(*) AS count
  FROM messages m JOIN conversations c USING(surface,scope_key,conversation_id)
  WHERE m.surface='sidepanel' AND m.role='assistant' AND m.created_at>=:since
    AND json_extract(m.data_json,'$.api') IN ('Zotero GPT Connector','https://api.openai.com/v1/chat/completions')
  GROUP BY m.scope_key,m.conversation_id`;

const readerHistoryTurns = `
  SELECT a.created_at AS time, a.position, a.branch_id, a.variant_index,
    q.created_at AS asked, COALESCE(NULLIF(json_extract(q.data_json,'$.userInput'),''),q.content) AS question,
    a.content AS answer, json_extract(a.data_json,'$.model') AS model, json_extract(a.data_json,'$.url') AS url,
    json_extract(a.data_json,'$.api') AS api
  FROM messages a JOIN messages q USING(surface,scope_key,conversation_id,branch_id,variant_index)
  WHERE a.surface='sidepanel' AND a.scope_key=:scope AND a.conversation_id=:conversation
    AND a.role='assistant' AND q.role='user' AND q.position=a.position-1
    AND a.created_at>=:since AND q.created_at>=:installed
    AND json_extract(a.data_json,'$.api') IN ('Zotero GPT Connector','https://api.openai.com/v1/chat/completions')
    AND NOT COALESCE(json_extract(a.data_json,'$.failed'),0)
    AND length(trim(a.content))>0
  ORDER BY a.created_at,a.position,a.variant_index`;

class PaperFlowReaderDiscussions {
  constructor(options) { Object.assign(this, options); this.active = true; }

  async scan(db) {
    let complete = true;
    const rows = await db.execute(readerHistoryScopes, { since: this.state.since });
    for (const row of rows) {
      if (!this.active) return;
      const field = key => row.getResultByName(key);
      const scope = field("scope_key"), conversation = field("conversation_id");
      const key = JSON.stringify([scope, conversation]);
      const cursor = this.state.conversations[key] || { time: this.state.since, seen: [] };
      if (cursor.completeThrough === field("newest") && cursor.count === field("count")) continue;
      try {
        const meta = JSON.parse(field("metadata_json") || "{}");
        // Modern Reader scope includes the library. Legacy attachment-only scopes
        // are accepted only with an explicit matching library in the conversation.
        const match = /^library:(\d+):attachment:([A-Z0-9]{8})$/.exec(scope);
        const library = Number(match?.[1] || meta.libraryID);
        const attachment = match?.[2] || scope;
        if (!/^[A-Z0-9]{8}$/.test(attachment) || (meta.attachmentKey && meta.attachmentKey !== attachment)
            || (meta.libraryID && Number(meta.libraryID) !== library)) continue;
        const paper = await this.resolve(library, attachment, meta.parentItemKey);
        if (!paper) continue;
        const turns = await db.execute(readerHistoryTurns, { scope, conversation, since: cursor.time, installed: this.state.since });
        let source;
        for (const record of turns) {
          if (!this.active) return;
          const at = name => record.getResultByName(name);
          const time = at("time");
          const turnKey = JSON.stringify([at("branch_id"), at("variant_index"), at("position")]);
          if (time === cursor.time && cursor.seen.includes(turnKey)) continue;
          if (!source) source = await this.stage(paper);
          if (!source?.sha256 || source.status === "manual-review") throw Error("waiting for matching PDF");
          // Keep later questions usable if an attachment was replaced between turns.
          const changed = source.modified > at("asked");
          if (changed) this.report(Error("PDF 在提问后已更换，原回复保留在 GPT Pro 中"));
          const packet = !changed && sidebarPacket({
            time, url: at("url"), api: at("api"), model: at("model"), question: at("question"), answer: at("answer"),
          }, source, cursor.section);
          if (packet) {
            if (!this.active) return;
            const receipt = await this.save(packet);
            if (receipt?.paper_uid !== source.snapshot.paper_uid) throw Error("missing PaperFlow receipt");
            if (packet.section) cursor.section = packet.section;
          }
          cursor.seen = time === cursor.time ? [...cursor.seen, turnKey] : [turnKey];
          cursor.time = time;
          this.state.conversations[key] = cursor;
          this.checkpoint(this.state);
        }
        cursor.count = field("count");
        cursor.completeThrough = field("newest");
        this.state.conversations[key] = cursor;
        this.checkpoint(this.state);
      } catch (error) { complete = false; this.report(error); }
    }
    return complete;
  }
}
globalThis.PaperFlowReaderDiscussions = PaperFlowReaderDiscussions;
if (typeof module !== "undefined") module.exports = { PaperFlowReaderDiscussions, sidebarPacket, readerSection };
