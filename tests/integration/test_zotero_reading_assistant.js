"use strict";

const assert = require("node:assert/strict");
const { PaperFlowReadingAssistant: Assistant } = require("../../integrations/zotero-paperflow/src/reading-assistant.js");
const { sidebarPacket } = require("../../integrations/zotero-paperflow/src/reader-discussions.js");
const { PaperFlowGptReader } = require("../../integrations/zotero-paperflow/src/gpt-reader.js");

function fixture() {
  const uid = "arxiv:2606.12345", sha256 = "a".repeat(64), result = "b".repeat(64);
  const paper = { uid, sha256, sourceVersion: 2, libraryID: 1, vaultKey: "c".repeat(64),
    scope: "library:1:attachment:PDF00002", attachmentKey: "PDF00002" };
  const review = {
    coverage: [{section: "limitations", question: "请核对失败条件。"}],
    supplements: [{kind: "equation", question: "请核对公式。"}],
  };
  const state = {
    paper: { web_result_sha256: result, system_content_hash: sha256, paper_arxiv_version: 2,
      user_notes: "never include my notes" },
    reading_status: { review, pdf_ready: true, publication_enabled: false, analysis_status: "complete",
      version_comparison: { previous_version: 1, previous_sha256: "1".repeat(64), source_version: 2,
        pdf_sha256: sha256, previous_note_path: "never include paths", changes: [
          {source: "pdf", section: "results", status: "changed", before_page: 8, before: "85%", after_page: 9, after: "90%"},
          {source: "analysis", before: "never include an old analysis", after: "summary"},
        ] } },
  };
  const target = { uid, provider: "chatgpt-web", libraryID: 1, attachmentID: 2, kind: "coverage",
    index: 0, question: review.coverage[0].question, result, sha256 };
  const mem = {}, sent = [], changed = [], file = { id: 2, key: paper.attachmentKey };
  const env = { valid: true, active: true, archive: true, queue: {paused: false, jobs: []},
    route: {connected: true, bound: true, matched: true, mode: "independent", pending: false} };
  const router = {
    status: () => ({ ...env.route }), setConversation: async (...args) => { changed.push(args); },
    async withReader(fn, meta) {
      assert.ok(!this.busy);
      this.busy = true;
      this.comparison = meta.comparison;
      try { return await fn(); } finally { this.busy = false; }
    },
    async prepare(win, id, text, current, send, status, before) {
      assert.equal(id, file.id);
      await before(paper);
      assert.equal(current(), true);
      send();
      sent.push({ text, comparison: this.comparison });
      if (env.timeout) throw Error("timeout");
    },
    sendPrepared(root, marker) { marker(); },
  };
  class Adapter extends PaperFlowGptReader {
    controls() { return env.absent ? null : {input: {value:"",dispatchEvent() {}},root:{}}; }
    async reveal() { return this.controls(); }
    mode() { return true; }
    check() {}
    async delay() {}
    write(input, text) { input.value = text; }
  }
  const flow = {
    router, Adapter, win:{}, valid: () => env.valid, current: id => id === file.id && env.active,
    selection: async () => ({item:{},attachment:file}), singlePdf: async () => file,
    client: {jobs: async () => ({ok:true})}, canSend: () => true, snapshot: () => env.queue,
    workspace: async () => state, read: k => mem[k], write: (k,v) => { mem[k]=v; },
  };
  const options = { workflow: () => flow, addon: async () => "3.1.209", archiving: () => env.archive,
    identity: async () => ({...paper}), isMac:true };
  return { assistant:new Assistant(options), options, flow, env, paper, state, target, sent, changed, mem };
}

async function main() {
  const {assistant, env, state, target, sent, mem, changed, paper, options} = fixture();
  assert.ok((await assistant.inspect(target)).items.every(item => item.ok));
  env.absent = true;
  assert.equal((await assistant.inspect(target)).items.find(row=>row.label==="阅读侧栏").ok,false);
  assert.equal(sent.length,0);
  env.absent=false;
  const noCore = new Assistant({...options,workflow:()=>null});
  assert.equal((await noCore.inspect({})).items[0].ok,false);
  const reset=await assistant.plan({...target,kind:"reset"});
  assert.equal(changed.length,0);
  await reset.apply();
  assert.equal(changed[0][1],"reset");
  const previous=await assistant.plan({...target,kind:"previous"});
  await previous.apply();
  assert.equal(changed[1][2].sourceVersion,1);
  const invalid=await assistant.plan(target);
  state.reading_status.publication_enabled=true;
  await assert.rejects(invalid.apply(), /变/);
  const stale=await assistant.plan(target);
  assert.match(stale.message,/公开/);
  state.paper.web_result_sha256="c".repeat(64);
  await assert.rejects(stale.apply(), /变/);
  state.paper.web_result_sha256=target.result;
  env.active=false;
  await assert.rejects(assistant.plan(target), /手动/);
  env.active=true;
  env.queue.paused=true;
  await assert.rejects(assistant.plan(target),/暂停/);
  env.queue.paused=false;
  env.queue.jobs=[{status:"review",uid:"other"}];
  await assert.rejects(assistant.plan(target),/任务/);
  env.queue.jobs=[];
  const plan=await assistant.plan(target);
  const duplicate=await assistant.plan(target);
  assert.equal(sent.length,0);
  await plan.apply();
  await assert.rejects(plan.apply(),/已尝试/);
  await assert.rejects(duplicate.apply());
  assert.equal(sent.length,1);
  assert.ok(!sent[0].comparison && sent[0].text.includes(target.question));
  const turn = {url:"https://chatgpt.com/", api:"Zotero GPT Connector", model:"ChatGPT", time:1,
    question:sent[0].text,answer:"第一版未展示误差条，需核对原图。"};
  const source = { snapshot:{paper_uid:target.uid}, sha256:paper.sha256, sourceVersion:2 };
  const packet = sidebarPacket(turn,source);
  assert.equal(packet.section,"limitations");
  assert.equal(packet.question,target.question);
  assert.equal(sidebarPacket({...turn, answer:JSON.stringify({...packet,protocol:"paperflow.web-analysis.v1"})},source),null);
  assert.equal(sidebarPacket(turn,{...source,sourceVersion:1}), null);
  env.timeout=true;
  const failed = await assistant.plan({...target,kind:"visual",question:"请核对公式。"});
  await assert.rejects(failed.apply(),/不会自动重发/);
  env.timeout=false;
  await (await assistant.plan(target)).apply();
  await assert.rejects(assistant.plan(target),/上限/);
  assert.equal(sent.length,3);
  const compare={...target,kind:"comparison"};
  const proposal=await assistant.plan(compare);
  assert.match(proposal.message,/85%/);
  assert.doesNotMatch(proposal.message,/never include/);
  await proposal.apply();
  assert.ok(sent[3].comparison && sent[3].text.includes("90%"));
  assert.doesNotMatch(sent[3].text,/never include/);
  await assert.rejects(assistant.plan(compare),/上限/);
  const comparison = sidebarPacket({...turn,question:sent[3].text},source);
  assert.equal(comparison.section,"results");
  assert.doesNotMatch(comparison.question,/85%|90%|paper_uid/);
  assert.doesNotMatch(JSON.stringify(mem),/核对|90%|never include/);
  console.log("PaperFlow diagnostics, version consent, follow-ups and archive checks passed");
}
main().catch(error=>{console.error(error);process.exitCode=1;});
