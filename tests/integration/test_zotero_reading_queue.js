"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const script = require.resolve("../../integrations/zotero-paperflow/src/reading-queue.js");
const { PaperFlowReadingQueue: Queue } = require(script);

const paper = {
  uid: "arxiv:2606.00001", sha256: "a".repeat(64), sourceVersion: 2,
  itemKey: "PAPER001", attachmentKey: "FILE0001", libraryID: 1, provider: "chatgpt-web",
};
const second = { ...paper, uid: "arxiv:2606.00002", itemKey: "PAPER002", attachmentKey: "FILE0002" };

function fixture() {
  const state = { pref: "", clock: 10_000, sent: [], checked: [] };
  state.open = (options = {}) => new Queue({
    read: () => state.pref,
    write: json => { state.pref = json; },
    now: () => state.clock,
    dispatch(job, markSending) { markSending(); state.sent.push(job.id); },
    reconcile(job) { state.checked.push(job.id); return "waiting"; },
    ...options,
  });
  return state;
}

function deferred() {
  let release;
  const promise = new Promise(resolve => { release = resolve; });
  return { promise, release };
}

async function testSerialAndReceipts() {
  const f = fixture();
  const q = f.open();
  const first = q.enqueue({ ...paper, origin: "open", prompt: "secret", url: "secret", title: "secret" });
  const other = q.enqueue({ ...second, origin: "collect" });
  assert.equal(first.added && other.added, true);
  first.job.provider = "secret";
  q.snapshot().jobs[0].uid = "secret";
  assert.equal(q.enqueue({ ...paper, provider: "deepseek-web", sha256: paper.sha256.toUpperCase() }).added, false);
  assert.ok(q.prioritize(other.job.id));
  await Promise.all([q.tick(), q.tick(), q.tick()]);
  assert.deepEqual(f.sent, [other.job.id]);
  assert.ok(q.prioritize(first.job.id));
  await q.tick();
  assert.deepEqual(f.checked, [other.job.id], "a priority change cannot displace an unresolved send");
  assert.equal(q.enqueue(second, { reanalyze: true }).added, false);
  for (const different of [paper, { ...second, sha256: "b".repeat(64) }, { ...second, provider: "gemini-web" },
    { ...second, provider: undefined }, { ...second, askedAt: f.clock - 1 }]) {
    assert.equal(q.complete(different), false);
  }
  assert.ok(q.complete(second));
  assert.equal(q.complete(second), false);
  await q.tick();
  assert.deepEqual(f.sent, [other.job.id, first.job.id]);
  assert.ok(q.complete(paper));
  assert.ok(!f.pref.includes("secret"), "only a copy of whitelisted identity and lifecycle fields may persist");
  const reopened = f.open();
  assert.equal(reopened.enqueue(paper).added, false);
  assert.equal(reopened.retry(first.job.id), false);
  assert.throws(() => reopened.enqueue({ ...paper, origin: "collect" }, { reanalyze: true }));
  const rerun = reopened.enqueue({ ...paper, baseline: "2026-12-12T00:00:00Z" }, { reanalyze: true });
  assert.ok(rerun.added && rerun.job.reanalyze);
  assert.notEqual(rerun.job.id, first.job.id);
  assert.equal(reopened.cancel(first.job.id), false, "a stale action must not affect the replacement job");
  await reopened.tick();
  assert.equal(reopened.complete({ ...paper, baseline: rerun.job.baseline }), false);
  assert.ok(reopened.complete({ ...paper, baseline: "2026-12-13T00:00:00Z" }));
  assert.ok(reopened.enqueue({ ...paper, sha256: "b".repeat(64) }).added);
}

async function testBeforeSend() {
  const f = fixture();
  const offline = Object.assign(Error("secret question"), { retryable: true, code: "connector" });
  const options = { dispatch() { throw offline; } };
  let q = f.open(options);
  const { job } = q.enqueue(paper);
  for (const delay of [5000, 10000, 20000, 40000, 80000, 160000, 300000, 300000]) {
    await q.tick();
    const current = q.snapshot().jobs[0];
    assert.equal(current.status, "retrying");
    assert.match(current.reason, /浏览器/);
    assert.equal(current.nextAt, f.clock + delay);
    assert.ok(!f.pref.includes("secret"));
    q = f.open(options);
    f.clock += delay - 1;
    assert.equal(await q.tick(), false);
    f.clock++;
  }
  q = f.open({ dispatch() { throw Object.assign(Error("secret draft"), { code: "draft" }); } });
  await q.tick();
  assert.equal(q.snapshot().jobs[0].status, "failed");
  assert.match(q.snapshot().jobs[0].reason, /草稿/);
  assert.ok(!f.pref.includes("secret"));
  assert.equal(await q.tick(), false);
  assert.ok(q.retry(job.id));
  q = f.open();
  await q.tick();
  assert.deepEqual(f.sent, [job.id]);
  q.pause();
  q = f.open();
  assert.ok(q.snapshot().paused);
  assert.equal(await q.tick(), false);
  assert.ok(q.complete(paper), "a receipt may arrive while paused");
  q.resume();
  q.enqueue(second);
  await f.open({ dispatch: () => "done" }).tick();
  assert.deepEqual(f.sent, [job.id], "skip papers already verified by the adapter");
}

async function testBackoffDoesNotBlock() {
  const f = fixture();
  const q = f.open({ dispatch(job, send) {
    if (job.uid === paper.uid) throw Object.assign(Error(), { retryable: true });
    send();
    f.sent.push(job.id);
  } });
  const first = q.enqueue(paper).job;
  const other = q.enqueue(second).job;
  await q.tick();
  assert.equal(q.snapshot().jobs[0].status, "retrying");
  const resumed = f.open();
  assert.ok(resumed.prioritize(first.id));
  await resumed.tick();
  assert.deepEqual(f.sent, [other.id], "a deferred retry cannot stall another ready paper");
  f.clock += 5000;
  await resumed.tick();
  assert.deepEqual(f.checked, [other.id], "a retry must never bypass a pending receipt");
  assert.deepEqual(f.sent, [other.id]);
  assert.ok(resumed.complete(second));
  await resumed.tick();
  assert.deepEqual(f.sent, [other.id, first.id]);
}

async function testCapacity() {
  const f = fixture();
  const q = f.open({ dispatch: () => "done" });
  const input = i => ({ ...paper, uid: "paper-" + i });
  for (let i = 0; i < 40; i++) {
    q.enqueue(input(i));
    await q.tick();
  }
  assert.equal(q.snapshot().jobs.length, 32);
  assert.equal(q.snapshot().jobs[0].uid, input(8).uid);
  assert.equal(q.enqueue(input(39)).added, false);
  const resumed = f.open();
  const cancelled = resumed.enqueue(paper).job;
  await resumed.tick();
  resumed.cancel(cancelled.id);
  resumed.enqueue(second);
  await resumed.tick();
  for (let i = 40; i < 294; i++) resumed.enqueue(input(i));
  assert.ok(resumed.enqueue(input(294)).added, "cancelled history does not block an active slot");
  const saved = f.pref;
  assert.throws(() => resumed.enqueue(input(295)), /队列已满/);
  assert.equal(f.pref, saved, "a full queue must not overwrite outstanding work");
  const full = f.open();
  assert.equal(full.snapshot().jobs.length, 256);
  assert.equal(full.enqueue({ ...paper, origin: "open" }).added, false, "a cancelled send stays protected");
  assert.ok(full.complete(second), "at capacity, a pending send can still be acknowledged");
  assert.ok(full.enqueue(input(295)).added, "only the completed job may be discarded");
  assert.equal(full.snapshot().jobs.filter(job => job.status === "queued").length, 256);
  assert.equal(full.snapshot().guards[0].sentAt, f.clock);
  assert.equal(full.enqueue(paper).added, false);
  full.cancel(full.snapshot().jobs[0].id);
  assert.ok(full.enqueue(paper, { reanalyze: true }).added, "an explicit confirmed retry supersedes this guard only");
  assert.ok(!f.open().snapshot().guards.some(row => row.uid === paper.uid));
}

async function testCancelledHistory() {
  const input = i => ({ ...paper, uid: "queued-" + i, origin: "collect", attachmentKey: "attachment" + i });
  for (const explicit of [false, true]) {
    const f = fixture();
    const q = f.open();
    const ids = [q.waitForDownload(input(0)).job.id];
    for (let i = 1; i < 256; i++) ids.push(q.enqueue(input(i)).job.id);
    if (explicit) for (const id of ids) q.cancel(id);
    else q.revokeAutomatic();
    const restarted = f.open();
    assert.equal(restarted.snapshot().jobs.length, 32);
    assert.equal(restarted.snapshot().guards.length, explicit ? 224 : 0);
    assert.ok(restarted.enqueue(input(256)).added);
    assert.equal(restarted.waitForDownload(input(0)).added, !explicit);
    assert.equal(restarted.enqueue(input(0)).added, !explicit);
    assert.equal(restarted.enqueue(input(1)).added, !explicit);
    if (explicit) {
      assert.ok(restarted.enqueue({ ...input(1), origin: "manual" }).added);
      assert.equal(f.open().enqueue(input(2)).added, false);
    }
  }
}

async function testAttachmentDiscovery() {
  const f = fixture();
  const collected = { ...paper, origin: "collect" };
  let ready = false, checked = 0;
  const options = { download() { checked++; return ready ? collected : null; } };
  let q = f.open(options);
  assert.throws(() => q.waitForDownload(paper));
  const { job } = q.waitForDownload({ ...collected, prompt: "private" });
  assert.equal(q.waitForDownload(collected).added, false);
  assert.ok(!f.pref.includes("private") && !f.pref.includes(paper.sha256));
  assert.equal(q.delay(), 5000);
  const corrupt = JSON.parse(f.pref);
  corrupt.jobs[0].status = "queued";
  assert.throws(() => f.open({ read: () => JSON.stringify(corrupt) }));
  for (const delay of [5000, 5000, 10000, 20000, 40000, 80000]) {
    f.clock += delay;
    q = f.open(options);
    await q.tick();
    assert.equal(q.snapshot().jobs[0].status, "downloading");
    assert.equal(f.sent.length, 0);
  }
  assert.equal(checked, 6);
  q.enqueue(second);
  await q.tick();
  assert.equal(f.sent.length, 1, "a slow download cannot block a ready paper");
  assert.ok(q.complete(second));
  ready = true;
  f.clock += q.delay();
  q = f.open(options);
  await q.tick();
  assert.equal(q.snapshot().jobs.find(row => row.id === job.id).status, "queued");
  await q.tick();
  assert.equal(f.sent[1], job.id);
  assert.ok(q.complete(paper));
  q.waitForDownload(collected);
  f.clock += 5000;
  await q.tick();
  assert.equal(q.snapshot().jobs.length, 2, "a prior result suppresses the resolved duplicate");
  assert.equal(await q.tick(), false);
  assert.equal(f.sent.length, 2);
}

async function testCancelledDownload() {
  const f = fixture(), file = deferred();
  const input = { ...paper, origin: "collect" };
  const q = f.open({ download: () => file.promise });
  const { job } = q.waitForDownload(input);
  assert.ok(q.retry(job.id));
  const tick = q.tick();
  assert.ok(q.cancel(job.id));
  file.release(input);
  await tick;
  const restored = f.open();
  assert.equal(restored.snapshot().jobs[0].status, "cancelled");
  assert.equal(restored.enqueue(input).added, false);
  assert.equal(restored.returnToReader(job.id), false);
  assert.equal(await restored.tick(), false);
  assert.equal(restored.enqueue(paper).added, true);
  await restored.tick();
  assert.equal(f.sent.length, 1);
}

async function testUncertainSend() {
  const f = fixture();
  let repeated;
  let q = f.open({ dispatch(job, markSending) {
    markSending();
    assert.equal(JSON.parse(f.pref).jobs[0].status, "waiting");
    repeated = markSending;
    f.sent.push(job.id);
    throw Object.assign(Error("secret reply"), { retryable: true });
  } });
  const { job } = q.enqueue(paper);
  q.enqueue(second);
  await q.tick();
  assert.throws(repeated);
  assert.equal(q.snapshot().jobs[0].status, "waiting");
  assert.ok(!f.pref.includes("secret"));
  q.close();
  q = f.open({ reviewAfterMs: 2000 });
  await q.tick();
  f.clock += 2100;
  await q.tick();
  assert.equal(q.snapshot().jobs[0].status, "review");
  assert.deepEqual(f.checked, [job.id, job.id]);
  assert.equal(await q.tick(), false, "a manual history check is required before advancing");
  q = f.open({ reconcile(task) { f.checked.push(task.id); return "done"; } });
  assert.equal(q.enqueue(paper, { reanalyze: true }).added, false);
  assert.ok(q.retry(job.id));
  await q.tick();
  assert.deepEqual(f.sent, [job.id], "retry after a send can only inspect history");
  assert.equal(q.snapshot().jobs[0].status, "done");
  await q.tick();
  assert.equal(f.sent.length, 2);
  assert.ok(q.cancel(f.sent[1]));
  assert.equal(q.enqueue(second).added, false);
  assert.equal(q.retry(f.sent[1]), false);
}

async function testInterruptedPreflight() {
  for (const operation of ["pause", "cancel", "shutdown", "replacement"]) {
    const f = fixture(), ready = deferred();
    let stopped;
    const q = f.open({ async dispatch(job, send) {
      await ready.promise;
      try { send(); f.sent.push(job.id); }
      catch (error) { stopped = error; throw error; }
    } });
    const { job } = q.enqueue({ ...paper, origin: "open" });
    const tick = q.tick();
    assert.equal(q.snapshot().jobs[0].status, "preparing");
    assert.equal(await q.tick(), false);
    if (operation === "pause") { q.pause(); q.resume(); }
    if (operation === "cancel") q.cancel(job.id);
    if (operation === "shutdown") q.close();
    if (operation === "replacement") await f.open().tick();
    ready.release();
    if (operation === "replacement") await assert.rejects(tick);
    else await tick;
    assert.ok(stopped);
    const restarted = f.open();
    await restarted.tick();
    assert.deepEqual(f.sent, operation === "cancel" ? [] : [job.id], operation);
    if (operation === "cancel") {
      assert.equal(restarted.enqueue({ ...paper, origin: "open" }).added, false);
      assert.ok(restarted.enqueue(paper).added, "allow a manual start after cancelling an unsent automatic task");
    }
  }
}

async function testLateCallbacksAndStorageFailure() {
  const f = fixture(), pending = deferred();
  const q = f.open({ async dispatch(job, send) {
    send();
    f.sent.push(job.id);
    await pending.promise;
    throw Error("timeout");
  } });
  q.enqueue(paper);
  const tick = q.tick();
  assert.ok(q.complete(paper));
  pending.release();
  await tick;
  assert.equal(q.snapshot().jobs[0].status, "done");

  for (const failedWrite of [() => false, () => {}, () => { throw Error("write failed"); }]) {
    const g = fixture();
    const blocked = g.open({ write(raw) {
      if (JSON.parse(raw).jobs[0].status === "waiting") return failedWrite();
      g.pref = raw;
    } });
    blocked.enqueue(paper);
    await blocked.tick();
    assert.equal(blocked.snapshot().jobs[0].status, "failed");
    assert.deepEqual(g.sent, [], "a missing durable marker must prevent submission");
  }
  const bad = fixture();
  bad.pref = "{broken";
  assert.throws(() => bad.open());
  assert.equal(bad.pref, "{broken");
  for (const damaged of [{ sha256: "" }, { origin: "random" }, { provider: "other" }, { itemKey: "" }]) {
    assert.throws(() => q.enqueue({ ...paper, ...damaged }));
  }
}

async function main() {
  const sandbox = {};
  vm.runInNewContext(fs.readFileSync(script, "utf8"), sandbox, { filename: script });
  assert.equal(typeof sandbox.PaperFlowReadingQueue, "function");
  await testSerialAndReceipts();
  await testBeforeSend();
  await testBackoffDoesNotBlock();
  await testCapacity();
  await testCancelledHistory();
  await testAttachmentDiscovery();
  await testCancelledDownload();
  await testUncertainSend();
  await testInterruptedPreflight();
  await testLateCallbacksAndStorageFailure();
  console.log("PaperFlow serialized Zotero reading queue tests passed");
}
main().catch(error => { console.error(error); process.exitCode = 1; });
