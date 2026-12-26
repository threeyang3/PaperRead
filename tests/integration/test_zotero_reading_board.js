"use strict";

const assert = require("node:assert/strict");
const { PaperFlowReadingBoard } = require("../../integrations/zotero-paperflow/src/reading-board.js");

class Node {
  constructor(tag) {
    this.tag = tag;
    this.textContent = "";
    this.children = [];
    this.ownerDocument = { createElement: tag => new Node(tag) };
  }
  set textContent(text) { this.text = text; this.children = []; }
  get textContent() { return this.text + this.children.map(node => node.textContent).join(""); }
  setAttribute(key, value) { this[key] = value; }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.append(node); }
  addEventListener(event, fn) { this[event] = fn; }
}

function item(id, extras = {}) {
  return {
    id, libraryID: 1, key: String(id).padStart(8, "A"), uid: "arxiv:2601.0000" + id,
    version: 1, isRegularItem: () => true, getField: () => "<title>" + id, ...extras,
  };
}

function summary(item, fields = {}) {
  return { item_key: item.key, paper_uid: item.uid, version: 1,
    analysis_status: "pending", pdf_ready: true, ...fields };
}

async function main() {
  const first = item(1, { version: 2 }), second = item(2), third = item(3), fourth = item(4),
    deleted = item(5, { deleted: true }), group = item(6, { libraryID: 3 }), different = item(7);
  const items = [first, second, third, fourth, deleted, group, different];
  const visits = [], requests = [];
  let selected = second;
  const pane = { selectItem: id => { selected = items.find(item => item.id === id); } };
  const win = { ZoteroPane: pane, Zotero_Tabs: { select: id => assert.equal(id, "zotero-pane") } };
  const zotero = {
    Libraries: {userLibraryID: 1}, getMainWindow: () => win,
    Items: { getByLibraryAndKeyAsync: async (id, key) => {
      assert.equal(id, 1);
      return items.find(item => item.key === key);
    } },
  };
  const page = {
    ok: true, indexed: true, next: first.key,
    items: [
      summary(first, { analysis_status: "complete", needs_review: true, needs_experiment_review: true,
        discussion_count: 3, discussion_latest: "2026-10-03T18:00:00Z" }),
      summary(deleted), summary(group), summary(different, {paper_uid: "unexpected"}),
    ],
  };
  const extra = summary(fourth, { pdf_ready: false, needs_material: true, discussion_count: 1,
    discussion_latest: "2026-10-04T09:00:00+08:00" });
  let client = { readingBoard: async (...args) => {
    requests.push(args);
    return args[1] ? { ...page, next: "", items: [extra] } : page;
  } };
  const board = new PaperFlowReadingBoard(zotero, {
    clientProvider: () => client, identity: item => item,
    queue: async () => ({ jobs: [
      {libraryID: 1, itemKey: third.key, uid: third.uid, status: "waiting"},
      {libraryID: 1, itemKey: fourth.key, uid: fourth.uid, status: "cancelled"},
      {libraryID: 3, itemKey: group.key, uid: group.uid, status: "waiting"},
    ] }),
    selection: async () => selected, onSelected: () => visits.push(selected.id),
  }).mount(new Node("panel"));
  assert.equal(requests.length, 0, "mounting a closed board never enumerates papers");
  await board.refresh();
  assert.deepEqual(requests, [[1, "", second.key]]);
  assert.deepEqual(board.rows.map(row => row.id), [1, 3, 2]);
  assert.equal(board.list.children.length, 3);
  assert.match(board.list.children[0].textContent, /<title>2当前/);
  assert.match(board.list.textContent, /2026-10-04 02:00/);
  board.filters.get("experiment").click();
  assert.equal(board.list.children.length, 1);
  assert.match(board.list.textContent, /实验待复核/);
  for (const [tag, expected] of [["complete", 1], ["active", 3], ["newer", 1], ["review", 1], ["pending", 2]]) {
    board.filters.get(tag).click();
    assert.equal(board.list.children.length, 1);
    assert.ok(board.list.children[0].textContent.includes("<title>" + expected));
  }
  await board.more.click();
  assert.deepEqual(requests[1], [1, first.key, second.key]);
  assert.equal(board.more.hidden, true);
  board.filters.get("material").click();
  assert.match(board.list.textContent, /库中缺少 PDF/);
  board.filters.get("recent").click();
  assert.equal(board.list.children.length, 2);
  assert.match(board.list.children[0].textContent, /<title>4/);
  board.search.value = first.uid;
  board.search.input();
  assert.equal(requests.length, 2, "search and filters operate only on loaded records");
  assert.equal(board.list.children.length, 1);
  const open = board.list.children[0];
  await open.click();
  assert.deepEqual(visits, [1]);
  first.uid = "reassigned";
  await open.click();
  assert.deepEqual(visits, [1], "a reassigned item cannot be opened from a stale row");
  assert.match(board.status.textContent, /已变化/);

  let done;
  client = { readingBoard: () => new Promise(resolve => { done = resolve; }) };
  const pending = board.refresh();
  await new Promise(setImmediate);
  board.clear();
  client = null;
  await board.refresh();
  done(page);
  await pending;
  assert.equal(board.more.hidden, true);
  assert.match(board.status.textContent, /Core 工作台暂不可用/);
  assert.equal(board.records.size, 0);
  assert.equal(board.rows.some(row => row.tags.has("complete")), false);
  assert.equal(board.rows.some(row => row.tags.has("active")), true);
  const stale = board.list.children[0];
  board.clear();
  await stale.click();
  assert.deepEqual(visits, [1]);
  console.log("PaperFlow personal reading board tests passed");
}

main().catch(error => { console.error(error); process.exitCode = 1; });
