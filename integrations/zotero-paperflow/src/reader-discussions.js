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

// A placeholder may not have received its provider metadata yet.
const readerCandidate = `COALESCE(json_extract(a.data_json,'$.api'),'') IN
  ('','Zotero GPT Connector','https://api.openai.com/v1/chat/completions')`;

const readerHistoryScopes = `
  SELECT a.scope_key, a.conversation_id, c.metadata_json, MAX(a.created_at) AS newest, COUNT(*) AS count
  FROM messages a JOIN conversations c USING(surface,scope_key,conversation_id)
  WHERE a.surface='sidepanel' AND a.role='assistant' AND a.created_at>=:since
    AND ${readerCandidate}
  GROUP BY a.scope_key,a.conversation_id`;

const readerHistoryTurns = `
  SELECT a.created_at AS time, a.position, a.branch_id, a.variant_index,
    q.created_at AS asked, COALESCE(NULLIF(json_extract(q.data_json,'$.userInput'),''),q.content) AS question,
    a.content AS answer, CASE WHEN instr(json_extract(a.data_json,'$.url'),'#paperflow-') > 0 THEN EXISTS (
      SELECT 1 FROM messages old WHERE old.surface=q.surface AND old.scope_key=q.scope_key
        AND old.role='assistant' AND old.created_at<q.created_at AND old.content=a.content AND old.content!=''
    ) ELSE 0 END AS repeated, json_extract(a.data_json,'$.model') AS model, json_extract(a.data_json,'$.url') AS url,
    json_extract(a.data_json,'$.api') AS api, json_extract(a.data_json,'$.failed') AS failed
  FROM messages a JOIN messages q USING(surface,scope_key,conversation_id,branch_id,variant_index)
  WHERE a.surface='sidepanel' AND a.scope_key=:scope AND a.conversation_id=:conversation
    AND a.role='assistant' AND q.role='user' AND q.position=a.position-1
    AND (a.created_at>=:since OR a.created_at IN (SELECT value FROM json_each(:pendingTimes)))
    AND q.created_at>=:installed
    AND ${readerCandidate}
  ORDER BY a.created_at,a.position,a.variant_index`;

class PaperFlowReaderDiscussions {
  constructor(options) { Object.assign(this, options); this.active = true; }

  async scan(db) {
    let complete = true;
    this.threadIndex = null;
    const rows = await db.execute(readerHistoryScopes, { since: this.state.since });
    for (const row of rows) {
      if (!this.active) return;
      try { await this.scanConversation(db, row); }
      catch (error) { complete = false; this.report(error); }
    }
    return complete;
  }

  saveCursor(key, cursor, pending) {
    const conversations = { ...this.state.conversations, [key]: { ...cursor, pending: { ...pending } } };
    this.checkpoint({ ...this.state, conversations });
    this.state.conversations = conversations;
  }

  async scanConversation(db, row) {
    const field = key => row.getResultByName(key);
    const scope = field("scope_key"), conversation = field("conversation_id");
    const key = JSON.stringify([scope, conversation]);
    const cursor = { time: this.state.since, seen: [], ...this.state.conversations[key] };
    if (cursor.pending && !Object.keys(cursor.pending).length &&
        cursor.completeThrough === field("newest") && cursor.count === field("count")) return;
    const meta = JSON.parse(field("metadata_json") || "{}");
    // Modern Reader scope includes the library. Legacy attachment-only scopes
    // are accepted only with an explicit matching library in the conversation.
    const match = /^library:(\d+):attachment:([A-Z0-9]{8})$/.exec(scope);
    const library = Number(match?.[1] || meta.libraryID);
    const attachment = match?.[2] || scope;
    if (!/^[A-Z0-9]{8}$/.test(attachment) || (meta.attachmentKey && meta.attachmentKey !== attachment)
        || (meta.libraryID && Number(meta.libraryID) !== library)) return;
    const paper = await this.resolve(library, attachment, meta.parentItemKey);
    if (!paper) return;
    // A reply can complete in place after a later turn is already archived.
    // Older checkpoints need one scan to discover outstanding placeholders.
    const since = cursor.pending ? cursor.time : this.state.since;
    const pendingTurns = { ...cursor.pending };
    const turns = await db.execute(readerHistoryTurns, {
      scope, conversation, since, installed: this.state.since,
      pendingTimes: JSON.stringify([...new Set(Object.values(pendingTurns).map(p => p.time))]),
    });
    const remaining = {};
    let source;
    for (const record of turns) {
      if (!this.active) return;
      const at = name => record.getResultByName(name);
      const time = at("time");
      const position = at("position");
      const turnKey = JSON.stringify([at("branch_id"), at("variant_index"), position]);
      const pending = pendingTurns[turnKey];
      if (!at("api") || at("failed") || at("repeated") || !at("answer")?.trim() ||
          (at("api") === "Zotero GPT Connector" && (!at("url") || !at("model")))) {
        const placeholder = { time, section: pending?.section ?? cursor.section ?? "problem" };
        remaining[turnKey] = placeholder;
        pendingTurns[turnKey] = placeholder;
        continue;
      }
      if (!pending && (time < cursor.time || (time === cursor.time && cursor.seen.includes(turnKey)))) continue;
      if (!source) source = await this.stage(paper);
      if (!source?.sha256 || source.status === "manual-review") throw Error("waiting for matching PDF");
      if (!this.active) return;
      const section = await this.deliverTurn(at, source, pending?.section ?? cursor.section, db);
      if (!this.active) return;
      // A recovered reply can share the later turn's millisecond timestamp.
      const updatesTopic = time > cursor.time || (time === cursor.time &&
        (!pending || cursor.seen.every(seen => JSON.parse(seen)[2] <= position)));
      if (section && updatesTopic) cursor.section = section;
      delete pendingTurns[turnKey];
      if (time >= cursor.time) {
        cursor.seen = time === cursor.time ? [...cursor.seen, turnKey] : [turnKey];
        cursor.time = time;
      }
      this.saveCursor(key, cursor, pendingTurns);
    }
    if (!this.active) return;
    cursor.count = field("count");
    cursor.completeThrough = field("newest");
    this.saveCursor(key, cursor, remaining);
  }

  async deliverTurn(at, source, previousSection, db) {
    if (source.modified > at("asked")) {
      this.report(Error("PDF 在提问后已更换，原回复保留在 GPT Pro 中"));
      return;
    }
    const packet = sidebarPacket({
      time: at("time"), url: at("url"), api: at("api"), model: at("model"),
      question: at("question"), answer: at("answer"),
    }, source, previousSection);
    if (!packet) return;
    const waiting = this.pendingRoute?.();
    if (waiting && waiting.uid === packet.paper_uid && waiting.question === at("question").trim() &&
        at("asked") >= waiting.since) {
      if (packet.provider !== "chatgpt-web") {
        this.report(Error("本轮选择了 ChatGPT，其他服务的回复保留在 GPT Pro 中。"));
        return;
      }
      throw Error("正在核对本轮 ChatGPT 对话归属");
    }
    if (packet.provider === "chatgpt-web" && this.threads) {
      this.threadIndex ??= await this.threads.read(db);
      if (this.threads.conflicts(this.threadIndex, packet.paper_uid, at("url"))) {
        this.report(Error("同一个 ChatGPT 对话关联了不同论文。这条回复保留在 GPT Pro 中，已暂停自动归档。"));
        return;
      }
    }
    const receipt = await this.save(packet);
    if (receipt?.paper_uid !== source.snapshot.paper_uid) throw Error("missing PaperFlow receipt");
    return packet.section;
  }
}
globalThis.PaperFlowReaderDiscussions = PaperFlowReaderDiscussions;
if (typeof module !== "undefined") module.exports = { PaperFlowReaderDiscussions, sidebarPacket, readerSection };
