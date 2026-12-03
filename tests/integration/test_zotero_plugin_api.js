"use strict";

const assert = require("node:assert/strict");
const { createHash, webcrypto } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const manifest = JSON.parse(fs.readFileSync(
  path.resolve(__dirname, "../../integrations/zotero-paperflow/manifest.json"),
  "utf8"
));

const source = fs.readFileSync(
  path.resolve(__dirname, "../../integrations/zotero-paperflow/src/zotero-api.js"),
  "utf8"
);
const sandbox = {
  console,
  crypto: webcrypto,
  IOUtils: { write: async () => {} },
  TextEncoder,
};
vm.runInNewContext(source, sandbox, { filename: "zotero-api.js" });
const Api = sandbox.PaperFlowZoteroApi;

async function main() {
  assert.equal(manifest.applications.zotero.id, "paperflow-zotero@threeyang");
  assert.equal(manifest.applications.zotero.strict_min_version, "9.0");
  assert.equal(manifest.applications.zotero.strict_max_version, "10.99.99");
  const saved = [];
  const collection = {
    key: "PFCOLL01",
    name: "PaperFlow",
    deleted: false,
    saveTx: async () => saved.push("save"),
    addItem: async (id) => saved.push(`add:${id}`),
    hasItem: () => false
  };
  const Zotero = {
    Libraries: { userLibraryID: 1 },
    Collections: { getByLibrary: () => [] },
    Collection: function Collection() {
      this.key = "PFCOLL01";
      this.saveTx = async () => saved.push("save");
      this.addItem = async (id) => saved.push(`add:${id}`);
      this.hasItem = () => false;
    },
    Items: { getByLibraryAndKey: (_library, key) => ({ id: 5, key }) }
  };
  const api = new Api(Zotero);
  const parent = { id: 9 }, attachment = { id: 10, parentItemID: 9 };
  const win = { Zotero_Tabs: { selectedID: "reader-tab" }, ZoteroPane: { getSelectedItems: () => [collection] } };
  const currentApi = new Api({ getMainWindow: () => win, Reader: { getByTabID: () => ({ itemID: 10 }) },
    Items: { get: id => id === 10 ? attachment : parent } });
  assert.equal(await currentApi.currentReplyPaper(), parent);
  win.Zotero_Tabs.selectedID = "zotero-pane";
  win.ZoteroPane.getSelectedItems = () => [attachment];
  assert.equal(await currentApi.currentReplyPaper(), parent);
  win.ZoteroPane.getSelectedItems = () => [parent, attachment];
  assert.equal(await currentApi.currentReplyPaper(), undefined);
  const created = await api.ensureCollection();
  assert.equal(created.status, "created");
  assert.equal(created.libraryID, 1);
  assert.deepEqual(saved, ["save"]);
  const added = await api.addItemToCollection(collection, { id: 9, key: "ITEM0001" });
  assert.equal(added.status, "added");
  collection.hasItem = () => true;
  const existing = await api.addItemToCollection(collection, { id: 9, key: "ITEM0001" });
  assert.equal(existing.status, "already-member");
  assert.equal(api.findItemByKey("ITEM0001").key, "ITEM0001");
  const item = {
    key: "ABCD1234",
    itemType: "journalArticle",
    isRegularItem: () => true,
    getField: (field) => field === "url" ? "https://arxiv.org/abs/2504.16054v2" : "",
    getAttachments: () => [21],
    getCollections: () => [],
  };
  const pdfAttachment = {
    key: "PDF00001",
    getField: (field) => field === "contentType" ? "application/pdf" : field === "title" ? "paper.pdf" : "",
  };
  const eventApi = new Api({
    Libraries: { userLibraryID: 1 },
    Items: {
      getByLibraryAndKey: () => item,
      getAsync: async (id) => id === "ABCD1234" ? item : (id === 21 || id === "21") ? pdfAttachment : annotation,
    },
    Collections: { get: () => null },
  });
  const payload = await eventApi.eventPayload("ABCD1234");
  assert.equal(payload.paper_uid, "arxiv:2504.16054");
  assert.equal(payload.has_pdf, true);
  assert.equal(payload.pdf_stable, false);
  assert.equal(payload.identity_resolved, true);
  assert.equal(await eventApi.hasPdfAttachment(item), true);
  const noPdf = { ...item, getAttachments: () => [22] };
  const noPdfApi = new Api({
    Libraries: { userLibraryID: 1 },
    Items: { getByLibraryAndKey: () => noPdf, getAsync: async () => ({ getField: (field) => field === "contentType" ? "text/plain" : "notes.txt" }) },
    Collections: { get: () => null },
  });
  assert.equal(await noPdfApi.hasPdfAttachment(noPdf), false);
  const annotation = {
    key: "ANN00001",
    parentID: 11,
    isAnnotation: () => true,
    annotationType: "highlight",
    annotationText: "A quoted result",
    annotationComment: "Important",
    annotationColor: "#ffff00",
    annotationPageLabel: "4",
    annotationPosition: '{"rects":[[1,2,3,4]]}',
    // Zotero 9 does not expose annotation properties through getField().
    getField: () => "",
    getTags: () => [{ tag: "evidence" }],
  };
  const annotationPdf = {
    id: 11,
    key: "PDF00001",
    parentID: 10,
    isAttachment: () => true,
    getAnnotations: () => [annotation],
  };
  item.id = 10;
  const migrationSnapshot = await eventApi.migrationSnapshot([item]);
  assert.equal(migrationSnapshot.items.length, 1);
  assert.equal(migrationSnapshot.items[0].paper_uid, "arxiv:2504.16054");
  assert.equal(migrationSnapshot.items[0].attachments.length, 1);
  const annotationApi = new Api({
    Libraries: { userLibraryID: 1 },
    Items: {
      getByLibraryAndKey: (_library, key) => key === "ANN00001" ? annotation : null,
      getAsync: async (id) => id === 11 ? annotationPdf : id === 10 ? item : annotation,
    },
    Collections: { get: () => null },
  });
  const annotationPayload = await annotationApi.annotationPayload("ANN00001");
  assert.equal(annotationPayload.paper_uid, "arxiv:2504.16054");
  assert.equal(annotationPayload.parent_item_key, "ABCD1234");
  assert.equal(annotationPayload.annotation_type, "highlight");
  assert.equal(annotationPayload.text, "A quoted result");
  assert.equal(annotationPayload.comment, "Important");
  assert.equal(annotationPayload.page, "4");
  assert.equal(JSON.stringify(annotationPayload.position), JSON.stringify({ rects: [[1, 2, 3, 4]] }));
  const annotationParent = { ...item, getAttachments: () => [11] };
  const discoveredAnnotations = await annotationApi.annotationsForItems([annotationParent, annotation]);
  assert.equal(JSON.stringify(discoveredAnnotations.map((value) => value.key)), JSON.stringify(["ANN00001"]));
  const selectedAnnotation = { isAnnotation: () => true, key: "ANN00001" };
  const selectedApi = new Api({
    getMainWindow: () => ({ ZoteroPane: { getSelectedItems: () => [selectedAnnotation] } }),
  });
  assert.deepEqual(selectedApi.selectedAnnotations(), [selectedAnnotation]);
  const createdCalls = [];
  const libraryItems = [];
  const imported = [];
  const createApi = new Api({
    Libraries: { userLibraryID: 1 },
    DB: {
      executeTransaction: async (callback) => {
        createdCalls.push("transaction");
        await callback();
      },
    },
    Items: { getAll: async () => libraryItems },
    Attachments: {
      importFromFile: async (file, options) => { imported.push({ file, options }); return { id: 88, key: "MD000001", setField: () => {}, saveTx: async () => {} }; },
    },
    Collections: {
      getByLibrary: async () => [],
    },
    Collection: function Collection() {
      this.key = "PFCOLL02";
      this.name = "PaperFlow";
      this.deleted = false;
      this.saveTx = async () => createdCalls.push("collection-save");
      this.hasItem = () => false;
      this.addItem = async (id) => createdCalls.push(`collection-add:${id}`);
    },
    Item: function Item(type) {
      this.itemType = type;
      this.fields = {};
      this.setField = (field, value) => { this.fields[field] = value; };
      this.setCreators = (value) => { this.creators = value; };
      this.saveTx = async () => {
        if (!this.key) {
          this.id = 77 + libraryItems.length;
          this.key = `ITEM${this.id}`;
          libraryItems.push(this);
        }
        createdCalls.push("item-save");
      };
      this.getCollections = () => ["PFCOLL02"];
      this.getAttachments = () => [];
      this.getField = (field) => this.fields[field] || "";
    },
  });
  const createdItem = await createApi.createBibliographicItem({
    paper_uid: "arxiv:2504.16054",
    paper_source: "arxiv",
    paper_arxiv_id: "2504.16054",
    paper_title: "π0.5",
    paper_authors: ["Physical Intelligence"],
    paper_abs_url: "https://arxiv.org/abs/2504.16054",
  });
  assert.equal(createdItem.status, "created");
  assert.equal(createdItem.item.fields.title, "π0.5");
  assert.ok(createdCalls.includes("item-save"));
  assert.ok(createdCalls.includes("transaction"));
  assert.ok(createdCalls.some((value) => value.startsWith("collection-add:")));

  function urlPaper(url) {
    const digest = createHash("sha256").update(url).digest("hex").slice(0, 16);
    return { paper_uid: `url:${digest}`, paper_title: "A direct PDF", paper_abs_url: url };
  }

  const urlFixture = urlPaper("https://fixture.invalid/paper.pdf");
  const urlItem = await createApi.createBibliographicItem(urlFixture);
  assert.equal(urlItem.status, "created");
  assert.equal(urlItem.item.getField("extra"), `PaperFlow UID: ${urlFixture.paper_uid}`);
  assert.equal(createApi.paperUid(urlItem.item), urlFixture.paper_uid);
  assert.equal(createApi.paperSnapshot(urlItem.item).paper_source, "url");
  assert.equal((await createApi.migrationSnapshot([urlItem.item])).items[0].paper_uid, urlFixture.paper_uid);
  const repeatedUrl = await createApi.createBibliographicItem(urlFixture);
  assert.equal(repeatedUrl.status, "reused");
  assert.equal(repeatedUrl.item, urlItem.item);
  assert.equal(libraryItems.length, 2);

  // A partial import from an older plugin already has the exact source URL.
  // Reuse it and retain the reader's existing notes in Extra.
  const legacyFixture = urlPaper("https://fixture.invalid/legacy.pdf");
  const extraText = "Reader note\nKeep this reference";
  const legacyItem = {
    id: 99,
    key: "LEGACY01",
    fields: { url: legacyFixture.paper_abs_url, extra: extraText },
    getField(field) { return this.fields[field] || ""; },
    setField(field, value) { this.fields[field] = value; },
    saveTx: async () => {},
  };
  libraryItems.push(legacyItem);
  assert.equal(createApi.paperUid(legacyItem), "");
  assert.equal((await createApi.createBibliographicItem(legacyFixture)).item, legacyItem);
  assert.equal(legacyItem.fields.extra, `${extraText}\nPaperFlow UID: ${legacyFixture.paper_uid}`);
  assert.equal(createApi.paperUid(legacyItem), legacyFixture.paper_uid);
  legacyItem.fields.DOI = "10.1000/Preferred";
  assert.equal(createApi.paperUid(legacyItem), "doi:10.1000/preferred");
  legacyItem.fields.url = "https://arxiv.org/abs/2504.16054v2";
  assert.equal(createApi.paperUid(legacyItem), "arxiv:2504.16054");
  await assert.rejects(createApi.createBibliographicItem({ ...urlFixture, paper_abs_url: legacyFixture.paper_abs_url }), /URL does not match its identity/);
  const ambiguousFixture = urlPaper("https://fixture.invalid/ambiguous.pdf");
  libraryItems.push(
    { ...legacyItem, fields: { url: ambiguousFixture.paper_abs_url, extra: "reader A" } },
    { ...legacyItem, fields: { url: ambiguousFixture.paper_abs_url, extra: "reader B" } },
  );
  await assert.rejects(createApi.createBibliographicItem(ambiguousFixture), /Multiple Zotero items/);
  assert.equal(libraryItems.length, 5);

  const markdownApi = new Api({
    Libraries: { userLibraryID: 1 },
    Items: { getAsync: async () => null },
    getTempDirectory: () => ({ clone: () => ({ path: "C:/tmp/paperflow", append: (name) => { imported.push({ name }); }, remove: () => {} }), append: () => {} }),
    Attachments: { importFromFile: async (options) => { imported.push(options); return { id: 99, key: "MD000002", setField: () => {}, saveTx: async () => {} }; } },
  });
  const markdownResult = await markdownApi.attachAiMarkdown({ id: 77, getAttachments: () => [] }, "# AI", { filename: "paper.analysis.md", sha256: "a".repeat(64) });
  assert.equal(markdownResult.status, "created");
  assert.equal(imported.some((value) => value.parentItemID === 77 && value.contentType === "text/markdown"), true);
  const pdfBytes = new TextEncoder().encode("%PDF-1.7\nPaperFlow\n%%EOF\n");
  const pdfResult = await markdownApi.attachStoredPdf(
    { id: 78, getAttachments: () => [] },
    pdfBytes,
    { filename: "pi0.5.pdf" }
  );
  assert.equal(pdfResult.status, "created");
  assert.equal(pdfResult.sha256.length, 64);
  assert.equal(imported.some((value) => value.parentItemID === 78 && value.contentType === "application/pdf"), true);
  const deletedPayload = await annotationApi.annotationPayload("ANN00001", "delete");
  assert.equal(JSON.stringify(deletedPayload), JSON.stringify({
    event: "delete",
    paper_uid: "arxiv:2504.16054",
    annotation_id: "ANN00001",
    item_key: "ANN00001",
    parent_item_key: "ABCD1234",
    annotation_type: "highlight",
    text: "A quoted result",
    comment: "Important",
    color: "#ffff00",
    page: "4",
    position: { rects: [[1, 2, 3, 4]] },
    tags: ["evidence"],
    created_at: "",
    updated_at: "",
    deleted: true,
  }));
  console.log("PaperFlow Zotero public API adapter tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
