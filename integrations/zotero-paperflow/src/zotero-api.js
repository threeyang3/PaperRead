/* Public Zotero object API adapter.  This file never opens zotero.sqlite. */

"use strict";

const PAPERFLOW_URL_UID = /^url:[0-9a-f]{16}$/;
const PAPERFLOW_URL_UID_FIELD = /^PaperFlow UID:[ \t]*(url:[0-9a-f]{16})[ \t]*$/m;

const LOCAL_PAPER_UID = /^local:[0-9a-f]{8}-[0-9a-f]{4}-[45][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const BOUND_UID = /^PaperFlow UID \[([A-Z0-9]{8})\]: ([^\s]+)$/m;
// Only recognize identifier fields and dedicated lines in Extra. A citation
// in a reader's prose or a URL containing arxiv.org is not a paper identity.
const ARXIV_PREFIXES = [
  /^(?:https?:\/\/)?(?:(?:www|export)\.)?arxiv\.org\/(?:abs|pdf|html)\//i,
  /^arxiv(?:\s+id)?\s*:\s*/i,
  /^(?:doi:\s*)?(?:https?:\/\/(?:dx\.)?doi\.org\/)?10\.48550\/arxiv\./i,
];
function arxivReference(value) {
  const text = value.trim();
  const prefix = ARXIV_PREFIXES.find(pattern => pattern.test(text));
  if (!prefix) return null;
  return text.replace(prefix, "").match(/^([0-9]{4}\.[0-9]{4,5}|[a-z.-]+\/[0-9]{7})(?:v([0-9]+))?(?:\.pdf)?\/?(?:[?#].*|\s+\[[^\]]+\])?$/i);
}

function normalizedDoi(value) {
  const normalized = String(value || "").trim()
    .replace(/^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)/i, "").trim().toLowerCase();
  return /^10\.\d{4,9}\/\S+$/.test(normalized) ? normalized : "";
}

function validPaperUid(uid) {
  return LOCAL_PAPER_UID.test(uid) || PAPERFLOW_URL_UID.test(uid) ||
    /^arxiv:(?:[0-9]{4}\.[0-9]{4,5}|[a-z.-]+\/[0-9]{7})$/i.test(uid) ||
    /^doi:10\.\d{4,9}\/\S+$/i.test(uid);
}

// RFC 9562 URL namespace for UUIDv5.
const URL_NAMESPACE = Uint8Array.of(
  0x6b, 0xa7, 0xb8, 0x11, 0x9d, 0xad, 0x11, 0xd1,
  0x80, 0xb4, 0x00, 0xc0, 0x4f, 0xd4, 0x30, 0xc8
);
const pendingIdentities = new WeakMap();

// The notifier, archive poll and menu actions use separate adapter instances.
// Serialize the whole lookup + write, including the lookup on every retry.
const pendingWrites = new WeakMap();
async function serializedWrite(runtime, key, operation) {
  if (!pendingWrites.has(runtime)) pendingWrites.set(runtime, new Map());
  const writes = pendingWrites.get(runtime);
  const previous = writes.get(key) || Promise.resolve();
  const current = previous.then(operation, operation);
  writes.set(key, current);
  try { return await current; }
  finally { if (writes.get(key) === current) writes.delete(key); }
}

function collectionNameKey(value) {
  return String(value || "").trim().normalize("NFC").toLowerCase();
}

function verifiedList(values, kind) {
  if (!values || typeof values === "string" || typeof values[Symbol.iterator] !== "function") {
    throw new Error("Cannot enumerate Zotero " + kind + "; refusing to risk a duplicate");
  }
  return Array.from(values);
}

class PaperFlowZoteroApi {
  constructor(zotero) {
    if (!zotero) throw new Error("Zotero runtime is required");
    this.Zotero = zotero;
  }

  _libraryID() {
    const id = this.Zotero.Libraries && this.Zotero.Libraries.userLibraryID;
    if (!id) throw new Error("Zotero user library is unavailable");
    return id;
  }

  async ensureCollection(name = "PaperFlow", collectionKey = "") {
    const clean = String(name || "").trim();
    if (!clean || clean.length > 200) throw new Error("Collection name is invalid");
    const libraryID = this._libraryID();
    return serializedWrite(this.Zotero, "collection:" + libraryID,
      () => this._ensureCollection(libraryID, clean, collectionKey));
  }

  async _ensureCollection(libraryID, clean, collectionKey) {
    const collections = this.Zotero.Collections;
    if (typeof collections?.getByLibrary !== "function") {
      throw new Error("Zotero Collections API is unavailable");
    }
    const listed = await collections.getByLibrary(libraryID, true);
    const active = verifiedList(listed, "collections").filter(value => {
      if (typeof value.name !== "string") throw new Error("Cannot inspect Zotero collection name");
      return !value.deleted && (value.libraryID == null || value.libraryID === libraryID);
    });
    if (collectionKey) {
      const keyed = active.find(value => value.key === collectionKey || String(value.id) === String(collectionKey));
      if (keyed) return { status: "reused", collection: keyed, libraryID };
    }
    const nameKey = collectionNameKey(clean);
    const matches = active.filter(value => collectionNameKey(value.name) === nameKey);
    if (matches.length > 1) throw new Error("Multiple Zotero collections share this name; resolve the duplicates before importing");
    if (matches.length) return { status: "reused", collection: matches[0], libraryID };
    if (typeof this.Zotero.Collection !== "function") {
      throw new Error("Zotero Collection constructor is unavailable");
    }
    const collection = new this.Zotero.Collection();
    collection.libraryID = libraryID;
    collection.name = clean;
    if (typeof collection.saveTx !== "function") throw new Error("Zotero Collection save API is unavailable");
    await collection.saveTx();
    return { status: "created", collection, libraryID };
  }

  findItemByKey(key, libraryID = this._libraryID()) {
    if (!key || typeof this.Zotero.Items?.getByLibraryAndKey !== "function") return null;
    return this.Zotero.Items.getByLibraryAndKey(libraryID, String(key)) || null;
  }

  async getItemByKey(key, libraryID = this._libraryID()) {
    if (!key) return null;
    if (typeof this.Zotero.Items?.getAsync === "function") {
      try {
        const value = await this.Zotero.Items.getAsync(String(key));
        if (Array.isArray(value)) return value[0] || null;
        if (value) return value;
      } catch (_error) {}
    }
    return this.findItemByKey(key, libraryID);
  }

  async getItemById(id) {
    if (!id) return null;
    if (typeof this.Zotero.Items?.getAsync === "function") {
      try {
        const value = await this.Zotero.Items.getAsync(id);
        if (Array.isArray(value)) return value[0] || null;
        if (value) return value;
      } catch (_error) {}
    }
    if (typeof this.Zotero.Items?.get === "function") {
      try { return this.Zotero.Items.get(id) || null; } catch (_error) {}
    }
    return null;
  }

  _field(item, name) {
    if (!item || typeof item.getField !== "function") return "";
    try { return String(item.getField(name) || "").trim(); } catch (_error) { return ""; }
  }

  paperUid(item) {
    return this._identity(item).uid;
  }

  _identity(item) {
    const extra = this._field(item, "extra");
    const doi = this._doi(item);
    const values = [this._field(item, "url"), ...extra.split("\n")];
    for (const field of ["archiveLocation", "archiveID"]) {
      const location = this._field(item, field);
      if (!location) continue;
      values.push(location);
      const archive = this._field(item, "archive") || this._field(item, "repository");
      if (!archive || /^arxiv(?:\.org)?$/i.test(archive)) values.push("arXiv:" + location);
    }
    values.push(doi);
    const refs = values.map(arxivReference).filter(Boolean);
    const binding = extra.match(BOUND_UID);
    let uid = "";
    if (binding && binding[1] === item?.key && validPaperUid(binding[2])) uid = binding[2];
    else if (refs.length) uid = "arxiv:" + refs[0][1];
    else if (doi) uid = "doi:" + doi;
    else uid = extra.match(PAPERFLOW_URL_UID_FIELD)?.[1] || "";
    return { uid, doi, refs };
  }

  explicitPaperVersion(item) {
    const { uid, refs: [reference] } = this._identity(item);
    return reference && uid === "arxiv:" + reference[1] ? Number(reference[2]) || null : null;
  }

  _doi(item) {
    const doi = this._field(item, "DOI") || this._field(item, "doi");
    const url = this._field(item, "url");
    const candidate = doi || (/^https?:\/\/(?:dx\.)?doi\.org\//i.test(url) ? url : "");
    return normalizedDoi(candidate);
  }

  // Resolve only papers actually used by PaperFlow. Looking through a library
  // for an existing match must never assign IDs to unrelated items.
  async ensurePaperUid(item) {
    if (!item || item.isAttachment?.() || item.isNote?.() || item.isAnnotation?.() ||
        (item.isRegularItem && !item.isRegularItem())) return "";
    const pending = pendingIdentities.get(item);
    if (pending) return pending;
    const operation = this._bindPaperUid(item);
    pendingIdentities.set(item, operation);
    try { return await operation; }
    finally { pendingIdentities.delete(item); }
  }

  async _bindPaperUid(item) {
    let uid = this.paperUid(item);
    if (!/^[A-Z0-9]{8}$/.test(item.key || "")) return uid;
    const extra = this._field(item, "extra");
    const binding = extra.match(BOUND_UID);
    if (uid && binding?.[1] === item.key && binding[2] === uid) return uid;
    const writable = typeof item.setField === "function" && typeof item.saveTx === "function" &&
      this.Zotero.Libraries?.get?.(item.libraryID)?.editable !== false;
    if (!uid) {
      // UUIDv5 over Zotero's library-scoped URI gives concurrent clients the
      // same ID for a synced item, without disclosing account or item keys.
      const uri = this.Zotero.URI?.getItemURI?.(item);
      if (uri) {
        const name = new TextEncoder().encode(uri);
        const bytes = new Uint8Array(URL_NAMESPACE.length + name.length);
        bytes.set(URL_NAMESPACE);
        bytes.set(name, URL_NAMESPACE.length);
        const hash = new Uint8Array(await crypto.subtle.digest("SHA-1", bytes));
        hash[6] = (hash[6] & 15) | 0x50;
        hash[8] = (hash[8] & 63) | 0x80;
        const hex = Array.from(hash.slice(0, 16), b => b.toString(16).padStart(2, "0")).join("");
        uid = "local:" + [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
      } else if (writable) {
        uid = "local:" + crypto.randomUUID();
      }
    }
    if (!uid || !writable) return uid;
    // Re-read Extra after hashing and preserve unrelated user edits.
    const before = String(item.getField("extra") || "");
    const line = `PaperFlow UID [${item.key}]: ${uid}`;
    const after = BOUND_UID.test(before) ? before.replace(BOUND_UID, () => line)
      : before + (before && !before.endsWith("\n") ? "\n" : "") + line;
    item.setField("extra", after);
    try { await item.saveTx(); }
    catch (error) {
      if (item.getField("extra") === after) item.setField("extra", before);
      throw error;
    }
    return uid;
  }

  _attachmentKeys(item) {
    if (!item || typeof item.getAttachments !== "function") return [];
    try {
      return (item.getAttachments() || []).map((value) => String(value)).filter(Boolean);
    } catch (_error) { return []; }
  }

  _tags(item) {
    if (!item || typeof item.getTags !== "function") return [];
    try {
      return (item.getTags() || []).map((tag) => String(tag && (tag.tag || tag) || "").trim()).filter(Boolean);
    } catch (_error) { return []; }
  }

  _attachmentInfo(attachment) {
    const contentType = String(attachment.attachmentContentType || this._field(attachment, "contentType")).toLowerCase();
    const filename = attachment.attachmentFilename || this._field(attachment, "filename") || this._field(attachment, "title");
    return { contentType, filename, isPdf: contentType === "application/pdf" || /\.pdf$/i.test(filename) };
  }

  async _isPdfAttachment(rawKey) {
    const attachment = await this.getItemById(rawKey);
    return Boolean(attachment && this._attachmentInfo(attachment).isPdf);
  }

  async hasPdfAttachment(item) {
    const parent = item && typeof item === "object" ? item : await this.getItemByKey(item);
    if (!parent) return false;
    for (const rawKey of this._attachmentKeys(parent)) {
      if (await this._isPdfAttachment(rawKey)) return true;
    }
    return false;
  }

  _creators(item) {
    if (!item || typeof item.getCreators !== "function") return [];
    try {
      return (item.getCreators() || []).map((creator) => {
        if (!creator || typeof creator !== "object") return String(creator || "").trim();
        const first = String(creator.firstName || "").trim();
        const last = String(creator.lastName || "").trim();
        return String(creator.name || [first, last].filter(Boolean).join(" ")).trim();
      }).filter(Boolean);
    } catch (_error) { return []; }
  }

  async paperSnapshot(item) {
    const paper = item && typeof item === "object" ? item : null;
    if (!paper) throw new Error("Zotero paper item is required");
    const paperUid = await this.ensurePaperUid(paper);
    if (!paperUid) throw new Error("Zotero item has no verifiable paper identity");
    // Core also uses paper_arxiv_id to locate versioned files. Only an arXiv
    // primary has this storage key. A later arXiv link stays in paper_abs_url.
    const arxivKey = paperUid.startsWith("arxiv:") ? paperUid.slice(6) : "";
    const arxiv = arxivKey ? this._identity(paper).refs[0] : null;
    const title = this._field(paper, "title");
    if (!title) throw new Error("Zotero item has no title");
    const authors = this._creators(paper);
    const date = this._field(paper, "date");
    const yearMatch = date.match(/\b(19|20)\d{2}\b/);
    const doi = this._doi(paper);
    const url = this._field(paper, "url");
    const abstract = this._field(paper, "abstractNote");
    return {
      paper_uid: paperUid,
      paper_source: paperUid.split(":", 1)[0],
      paper_arxiv_id: arxivKey,
      paper_arxiv_version: arxiv?.[1] === arxivKey ? Number(arxiv[2]) || 1 : 1,
      paper_doi: doi,
      paper_title: title,
      paper_authors: authors,
      paper_first_author: authors[0] || "",
      paper_year: yearMatch ? Number(yearMatch[0]) : null,
      paper_submitted_date: /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : null,
      paper_abstract: abstract,
      paper_abs_url: url,
      paper_pdf_url: url && /arxiv\.org\/abs\//i.test(url) ? url.replace(/\/abs\//i, "/pdf/") + ".pdf" : "",
    };
  }

  async readerPaper(library, key, parentKey) {
    if (library !== this.Zotero.Libraries.userLibraryID) return null;
    const attachment = await this.Zotero.Items.getByLibraryAndKeyAsync(library, key);
    const parent = attachment?.parentItem;
    if (!attachment?.isPDFAttachment?.() || attachment.deleted || !parent?.isRegularItem?.()
        || parent.deleted || (parentKey && parentKey !== parent.key)) return null;
    return { attachment, parent };
  }

  async _attachmentPath(attachment) {
    try {
      if (typeof attachment.getFilePathAsync === "function") return await attachment.getFilePathAsync();
      if (typeof this.Zotero.Attachments?.getFilePath === "function") {
        return await this.Zotero.Attachments.getFilePath(attachment.id);
      }
      return await attachment.getFilePath?.();
    } catch (_error) { return ""; }
  }

  async pdfAttachment(item, preferredID) {
    const parent = item && typeof item === "object" ? item : await this.getItemByKey(item);
    if (!parent) return null;
    const keys = this._attachmentKeys(parent);
    for (const rawKey of keys) {
      if (preferredID && rawKey !== String(preferredID)) continue;
      const attachment = await this.getItemById(rawKey);
      if (!attachment || attachment.deleted || attachment.isPDFAttachment?.() === false) continue;
      const parentID = attachment.parentID || attachment.parentItemID || attachment.parentItem?.id;
      if (parentID && String(parentID) !== String(parent.id)) continue;
      const { filename, isPdf } = this._attachmentInfo(attachment);
      if (!isPdf) continue;
      const filePath = await this._attachmentPath(attachment);
      if (!filePath || typeof IOUtils === "undefined" || typeof IOUtils.read !== "function") continue;
      const bytes = await IOUtils.read(filePath);
      if (!bytes || !bytes.length || bytes.length > 100 * 1024 * 1024) throw new Error("PDF attachment is empty or exceeds 100 MB");
      if (bytes[0] !== 0x25 || bytes[1] !== 0x50 || bytes[2] !== 0x44 || bytes[3] !== 0x46 || bytes[4] !== 0x2d) {
        throw new Error("Zotero attachment is not a PDF");
      }
      const sha256 = await this._sha256(bytes);
      return { id: attachment.id, key: String(attachment.key || rawKey), filename, bytes, sha256 };
    }
    return null;
  }

  async _sha256(bytes) {
    if (typeof crypto === "undefined" || !crypto.subtle) throw new Error("WebCrypto is required for checksum verification");
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return [...new Uint8Array(digest)].map((value) => value.toString(16).padStart(2, "0")).join("");
  }

  async _sha256File(path) {
    // Zotero/Firefox exposes IOUtils and WebCrypto in modern builds.  If a
    // build does not expose them, return an empty digest and let Core mark the
    // attachment as pending verification instead of guessing.
    try {
      if (!path || typeof IOUtils === "undefined" || typeof IOUtils.read !== "function") return "";
      return await this._sha256(await IOUtils.read(path));
    } catch (_error) { return ""; }
  }

  async archiveItem(key) {
    const libraryID = this._libraryID();
    const item = typeof this.Zotero.Items?.getByLibraryAndKeyAsync === "function"
      ? await this.Zotero.Items.getByLibraryAndKeyAsync(libraryID, key)
      : this.findItemByKey(key, libraryID);
    return item?.key === key && item.libraryID === libraryID ? item : null;
  }

  async archiveDigests(parent) {
    // Inspect stored files without creating a missing UID, collection, item
    // or attachment. Never read an unrelated large linked document.
    const files = [];
    for (const id of verifiedList(parent.getAttachments?.(), "attachments")) {
      const file = await this.getItemById(id);
      if (!file || file.deleted || file.isLinkedURLAttachment?.()) continue;
      const { isPdf, contentType, filename } = this._attachmentInfo(file);
      const isMarkdown = contentType === "text/markdown" || /\.md$/i.test(filename)
        || /\.analysis\.md$/i.test(this._field(file, "title"));
      if (!(isPdf || isMarkdown)) continue;
      const path = await this._attachmentPath(file);
      let digest = "";
      try {
        if (path && (await IOUtils.stat(path)).size <= 100 * 1024 * 1024) digest = await this._sha256File(path);
      } catch (_error) {}
      files.push({ key: String(file.key), kind: isPdf ? "pdf" : "markdown", sha256: digest });
    }
    return files;
  }

  async attachmentSnapshot(item) {
    const parent = item && typeof item === "object" ? item : await this.getItemByKey(item);
    if (!parent) return [];
    const result = [];
    for (const rawKey of this._attachmentKeys(parent)) {
      const attachment = await this.getItemById(rawKey);
      if (!attachment) continue;
      const filePath = await this._attachmentPath(attachment);
      let size = null;
      let mtime = null;
      try {
        if (filePath && typeof IOUtils !== "undefined" && typeof IOUtils.stat === "function") {
          const stat = await IOUtils.stat(filePath);
          size = stat.size || null;
          mtime = Number.isFinite(Number(stat.lastModified)) ? Number(stat.lastModified) : null;
        }
      } catch (_error) {}
      const linkMode = attachment.attachmentLinkMode ?? this._field(attachment, "attachmentLinkMode");
      const { contentType, filename } = this._attachmentInfo(attachment);
      result.push({
        key: String(attachment.key || rawKey),
        item_key: String(attachment.key || rawKey),
        content_type: contentType,
        filename,
        mode: String(linkMode) === "1" ? "linked" : "stored",
        sha256: await this._sha256File(filePath),
        size,
        mtime,
      });
    }
    return result;
  }

  async _existingAttachment(parent, kind, digest) {
    if (parent.deleted) throw new Error("Zotero parent item is deleted");
    const keys = verifiedList(parent.getAttachments?.(), "attachments");
    let hasVersions = false, unreadable = false;
    for (const id of keys) {
      const attachment = await this.getItemById(id);
      if (!attachment) { unreadable = true; continue; }
      if (attachment.deleted || attachment.isLinkedURLAttachment?.()) continue;
      const { contentType, filename, isPdf } = this._attachmentInfo(attachment);
      const isMarkdown = contentType === "text/markdown" || /\.md$/i.test(filename) ||
        /\.analysis\.md$/i.test(this._field(attachment, "title"));
      if (!(kind === "PDF" ? isPdf : isMarkdown)) continue;
      hasVersions = true;
      const actual = await this._sha256File(await this._attachmentPath(attachment));
      if (actual === digest) return { match: attachment, filename };
      if (!actual) unreadable = true;
    }
    // A missing local file can be an attachment still being synced by Zotero.
    // Never discard it or import another copy while its identity is unknown.
    if (unreadable) throw new Error("Cannot verify existing Zotero " + kind + " attachment; retry after file sync");
    return { hasVersions };
  }

  async _temporaryFile(bytes, filename) {
    if (typeof IOUtils === "undefined" || typeof IOUtils.write !== "function") throw new Error("Zotero 9 IOUtils.write is unavailable");
    const runtime = this.Zotero;
    let file = null;
    if (runtime && typeof runtime.getTempDirectory === "function") {
      file = runtime.getTempDirectory();
    } else if (typeof Services !== "undefined" && Services.dirsvc?.get) {
      // Zotero 9 exposes the standard Firefox directory service rather than
      // a Zotero-specific getTempDirectory helper.  Keep the file in the OS
      // temp directory and import it through Zotero's public attachment API.
      const iface = typeof Ci !== "undefined" ? Ci.nsIFile
        : (typeof Components !== "undefined" ? Components.interfaces.nsIFile : null);
      if (iface) file = Services.dirsvc.get("TmpD", iface);
    }
    if (!file) throw new Error("Zotero temporary directory API is unavailable");
    if (!file || typeof file.clone !== "function" || typeof file.append !== "function") throw new Error("Zotero temporary file API is unavailable");
    const target = file.clone();
    target.append(`paperflow-${Date.now()}-${Math.random().toString(16).slice(2)}-${filename}`);
    const value = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    await IOUtils.write(target.path, value);
    return target;
  }

  async _temporaryMarkdownFile(content, filename) {
    return this._temporaryFile(new TextEncoder().encode(String(content)), filename);
  }

  async attachStoredPdf(item, bytes, { filename = "paperflow-paper.pdf", sha256 = "" } = {}) {
    const parent = item && typeof item === "object" ? item : await this.getItemByKey(item);
    if (!parent || !parent.id) throw new Error("Zotero parent item is required");
    const value = bytes instanceof Uint8Array
      ? bytes
      : bytes instanceof ArrayBuffer
        ? new Uint8Array(bytes)
        : ArrayBuffer.isView(bytes)
          ? new Uint8Array(bytes.buffer, bytes.byteOffset, bytes.byteLength)
          : null;
    if (!value || value.length <= 5 || value.length > 100 * 1024 * 1024 ||
        value[0] !== 0x25 || value[1] !== 0x50 || value[2] !== 0x44 ||
        value[3] !== 0x46 || value[4] !== 0x2d) {
      throw new Error("PaperFlow PDF is invalid or exceeds 100 MB");
    }
    const actual = await this._sha256(value);
    const expected = String(sha256 || "").trim().toLowerCase();
    if (expected && actual !== expected) throw new Error("PaperFlow PDF SHA-256 mismatch");
    return serializedWrite(this.Zotero, "attachments:" + parent.id,
      () => this._attachStoredPdf(parent, value, filename, actual));
  }

  async _attachStoredPdf(parent, value, filename, actual) {
    const existing = await this._existingAttachment(parent, "PDF", actual);
    if (existing.match) {
      return { status: "up-to-date", attachment: existing.match, sha256: actual };
    }
    if (!this.Zotero.Attachments || typeof this.Zotero.Attachments.importFromFile !== "function") {
      throw new Error("Zotero Attachments.importFromFile API is unavailable");
    }
    const safeName = String(filename || "paperflow-paper.pdf")
      .replace(/[^A-Za-z0-9._-]+/g, "_")
      .replace(/\.pdf$/i, "") + ".pdf";
    const temp = await this._temporaryFile(value, safeName);
    try {
      const attachment = await this.Zotero.Attachments.importFromFile({
        file: temp,
        parentItemID: parent.id,
        title: safeName,
        contentType: "application/pdf",
      });
      if (!attachment) throw new Error("Zotero did not return the imported PDF attachment");
      if (typeof attachment.setField === "function") {
        try { attachment.setField("title", safeName); } catch (_error) {}
      }
      if (typeof attachment.saveTx === "function") await attachment.saveTx();
      return { status: existing.hasVersions ? "new-version" : "created", attachment, sha256: actual };
    } finally {
      try { if (temp && typeof temp.remove === "function") temp.remove(false); } catch (_error) {}
    }
  }

  async attachAiMarkdown(item, content, { filename = "paperflow-ai.analysis.md", sha256 = "" } = {}) {
    const parent = item && typeof item === "object" ? item : await this.getItemByKey(item);
    if (!parent || !parent.id) throw new Error("Zotero parent item is required");
    const actual = await this._sha256(new TextEncoder().encode(String(content)));
    if (sha256 && actual !== String(sha256).trim().toLowerCase()) throw new Error("PaperFlow Markdown SHA-256 mismatch");
    return serializedWrite(this.Zotero, "attachments:" + parent.id,
      () => this._attachAiMarkdown(parent, content, filename, actual));
  }

  async _attachAiMarkdown(parent, content, filename, expected) {
    const existing = await this._existingAttachment(parent, "Markdown", expected);
    if (existing.match) {
      return { status: "up-to-date", attachment: existing.match, filename: existing.filename, sha256: expected };
    }
    if (!this.Zotero.Attachments || typeof this.Zotero.Attachments.importFromFile !== "function") {
      throw new Error("Zotero Attachments.importFromFile API is unavailable");
    }
    const safeName = String(filename || "paperflow-ai.analysis.md").replace(/[^A-Za-z0-9._-]+/g, "_");
    const temp = await this._temporaryMarkdownFile(content, safeName);
    try {
      // Zotero 9's public signature is the options object form.  Supplying
      // content type/charset here avoids relying on filename sniffing for a
      // Markdown attachment and lets Zotero create the managed child item.
      const attachment = await this.Zotero.Attachments.importFromFile({
        file: temp,
        parentItemID: parent.id,
        title: safeName,
        contentType: "text/markdown",
        charset: "utf-8",
      });
      if (!attachment) throw new Error("Zotero did not return the imported Markdown attachment");
      if (typeof attachment.setField === "function") {
        try { attachment.setField("title", safeName); } catch (_error) {}
        // Zotero derives attachmentContentType from the imported file.  Some
        // Zotero 9 builds expose contentType as read-only, so do not make a
        // successful import fail merely because that optional field cannot be
        // assigned.
        try { attachment.setField("extra", `PaperFlow projection sha256=${expected}`); } catch (_error) {}
      }
      if (typeof attachment.saveTx === "function") await attachment.saveTx();
      return { status: existing.hasVersions ? "new-version" : "created", attachment, filename: safeName, sha256: expected };
    } finally {
      try { if (typeof temp.remove === "function") temp.remove(false); } catch (_error) {}
    }
  }

  async pdfFingerprint(item) {
    const snapshots = await this.attachmentSnapshot(item);
    const pdf = snapshots.find((value) => {
      const type = String(value.content_type || "").toLowerCase();
      const name = String(value.filename || "").toLowerCase();
      return type === "application/pdf" || name.endsWith(".pdf");
    });
    if (!pdf) return null;
    return {
      attachment_key: String(pdf.item_key || pdf.key || ""),
      size: Number.isFinite(Number(pdf.size)) ? Number(pdf.size) : null,
      mtime: Number.isFinite(Number(pdf.mtime)) ? Number(pdf.mtime) : null,
      sha256: String(pdf.sha256 || "").toLowerCase(),
    };
  }

  async migrationSnapshot(items = this.selectedItems(), collectionName = "PaperFlow") {
    const libraryID = this._libraryID();
    const output = [];
    for (const item of items || []) {
      if (!item || item.isAttachment?.() || item.isNote?.()) continue;
      const collections = typeof item.getCollections === "function" ? item.getCollections() || [] : [];
      output.push({
        paper_uid: await this.ensurePaperUid(item),
        item_key: String(item.key || ""),
        library_id: libraryID,
        collection_keys: collections.map((value) => String(value)),
        in_collection: this.inCollection(item, collectionName),
        attachments: await this.attachmentSnapshot(item),
      });
    }
    return { schema_version: 1, library_id: libraryID, collection_name: collectionName, items: output };
  }

  _annotationField(item, name) {
    if (!item) return "";
    // Zotero annotation data is exposed as direct Zotero.Item properties
    // (annotationText, annotationComment, annotationPosition, ...), not as
    // bibliographic fields accepted by getField(). Keep getField() only as a
    // compatibility fallback for older/mocked runtimes.
    try {
      const value = item[name];
      if (value !== undefined && value !== null) return String(value);
    } catch (_error) {}
    return this._field(item, name);
  }

  async annotationPayload(annotationKey, event = "modify") {
    const annotation = await this.getItemByKey(annotationKey);
    if (!annotation) {
      return event === "delete" ? { event, annotation_id: String(annotationKey), item_key: String(annotationKey), deleted: true } : null;
    }
    if (typeof annotation.isAnnotation === "function" && !annotation.isAnnotation()) return null;
    const parentID = annotation.parentID || this._annotationField(annotation, "parentItem");
    const attachment = await this.getItemById(parentID);
    let parent = attachment;
    if (
      attachment
      && typeof attachment.isAttachment === "function"
      && attachment.isAttachment()
      && attachment.parentID
    ) {
      parent = await this.getItemById(attachment.parentID);
    }
    const paperUid = event === "delete" ? this.paperUid(parent) : await this.ensurePaperUid(parent);
    if (event !== "delete" && !paperUid) return null;
    const position = this._annotationField(annotation, "annotationPosition");
    let parsedPosition = position;
    if (position) {
      try { parsedPosition = JSON.parse(position); } catch (_error) {}
    }
    return {
      event,
      paper_uid: paperUid,
      annotation_id: String(annotation.key || annotationKey),
      item_key: String(annotation.key || annotationKey),
      parent_item_key: String(parent && parent.key || ""),
      annotation_type: this._annotationField(annotation, "annotationType"),
      text: this._annotationField(annotation, "annotationText"),
      comment: this._annotationField(annotation, "annotationComment"),
      color: this._annotationField(annotation, "annotationColor"),
      page: this._annotationField(annotation, "annotationPageLabel") || this._annotationField(annotation, "page"),
      position: parsedPosition || {},
      tags: this._tags(annotation),
      created_at: String(annotation.dateAdded || this._annotationField(annotation, "dateAdded") || ""),
      updated_at: String(annotation.dateModified || this._annotationField(annotation, "dateModified") || ""),
      deleted: event === "delete" || Boolean(annotation.deleted),
    };
  }

  async annotationsForItems(items = []) {
    const output = [];
    const seen = new Set();
    const add = async (value) => {
      const item = value && typeof value === "object" ? value : await this.getItemById(value);
      if (!item || typeof item.isAnnotation !== "function" || !item.isAnnotation()) return;
      const key = String(item.key || item.id || "");
      if (!key || seen.has(key)) return;
      seen.add(key);
      output.push(item);
    };
    for (const item of items || []) {
      if (!item) continue;
      if (typeof item.isAnnotation === "function" && item.isAnnotation()) {
        await add(item);
        continue;
      }
      const attachments = [];
      if (typeof item.isAttachment === "function" && item.isAttachment()) {
        attachments.push(item);
      } else if (typeof item.getAttachments === "function") {
        for (const id of item.getAttachments() || []) {
          const attachment = await this.getItemById(id);
          if (attachment) attachments.push(attachment);
        }
      }
      for (const attachment of attachments) {
        if (typeof attachment.getAnnotations !== "function") continue;
        const annotations = await attachment.getAnnotations(false, false);
        const values = Array.isArray(annotations)
          ? annotations
          : annotations && typeof annotations[Symbol.iterator] === "function"
            ? Array.from(annotations)
            : [];
        for (const annotation of values) await add(annotation);
      }
    }
    return output;
  }

  inCollection(item, collectionName) {
    if (!collectionName || !item || typeof item.getCollections !== "function") return false;
    const collections = this.Zotero.Collections;
    if (!collections || typeof collections.get !== "function") return false;
    try {
      return (item.getCollections() || []).some((id) => {
        const collection = collections.get(id);
        return collection && !collection.deleted && collectionNameKey(collection.name) === collectionNameKey(collectionName);
      });
    } catch (_error) { return false; }
  }

  async eventPayload(itemKey, event = "modify", options = {}) {
    const item = await this.getItemByKey(itemKey);
    if (!item) throw new Error(`Zotero item ${itemKey} was not found`);
    const attachmentKeys = this._attachmentKeys(item);
    const firstPdf = await this.pdfFingerprint(item);
    const secondPdf = await this.pdfFingerprint(item);
    const hasPdf = Boolean(firstPdf || secondPdf);
    const pdfStable = Boolean(
      firstPdf && secondPdf && firstPdf.sha256 && secondPdf.sha256
      && firstPdf.sha256 === secondPdf.sha256
      && (firstPdf.size === null || secondPdf.size === null || firstPdf.size === secondPdf.size)
      && (firstPdf.mtime === null || secondPdf.mtime === null || firstPdf.mtime === secondPdf.mtime)
    );
    const isRegular = typeof item.isRegularItem === "function" ? item.isRegularItem() : !item.isAttachment?.();
    const inCollection = this.inCollection(item, options.collectionName || "PaperFlow");
    const uid = isRegular && inCollection ? await this.ensurePaperUid(item) : this.paperUid(item);
    return {
      item_key: String(item.key || itemKey),
      event: String(event),
      item_type: String(item.itemType || "regular"),
      attachment_keys: attachmentKeys,
      timestamp: new Date().toISOString(),
      is_regular: Boolean(isRegular),
      in_collection: inCollection,
      has_pdf: hasPdf,
      // A PDF is stable only after two public-object snapshots agree.  The
      // Core still validates the staged bytes before analysis.
      pdf_stable: pdfStable,
      pdf_sha256: secondPdf?.sha256 || firstPdf?.sha256 || "",
      identity_resolved: Boolean(uid),
      paper_uid: uid,
      analysis_profile: String(options.analysisProfile || ""),
    };
  }

  async addItemToCollection(collection, item) {
    if (!collection || !item) throw new Error("Collection and item are required");
    const id = typeof item === "object" ? item.id : item;
    if (!id) throw new Error("Zotero item id is required");
    if (typeof collection.hasItem === "function" && collection.hasItem(id)) {
      return { status: "already-member", itemId: id };
    }
    if (typeof collection.addItem !== "function") throw new Error("Zotero Collection membership API is unavailable");
    const add = async () => collection.addItem(id);
    if (typeof this.Zotero.DB?.executeTransaction === "function") {
      // Zotero 9 enforces an active DB transaction for collection membership
      // changes even though item/collection creation use saveTx().
      await this.Zotero.DB.executeTransaction(add);
    } else {
      // Retain compatibility with test doubles and older Zotero builds whose
      // public collection API manages its own transaction.
      await add();
    }
    return { status: "added", itemId: id };
  }

  async addItemsToCollection(collection, items) {
    const results = [];
    for (const item of items || []) results.push(await this.addItemToCollection(collection, item));
    return results;
  }

  async findItemByPaperUid(paperUid, { legacyUrl = "", doi = "", title = "" } = {}) {
    const libraryID = this._libraryID();
    if (typeof this.Zotero.Items?.getAll !== "function") {
      throw new Error("Zotero item enumeration API is unavailable; refusing to risk a duplicate item");
    }
    const items = verifiedList(await this.Zotero.Items.getAll(libraryID), "items");
    const matches = [];
    const arxiv = paperUid.startsWith("arxiv:");
    const titleKey = value => value.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
    const expectedTitle = arxiv && titleKey(title);
    const expectedDoi = arxiv && normalizedDoi(doi);
    let similarTitle = false;
    let conflictingUid = "";
    for (const item of items) {
      if (item.deleted || (item.libraryID != null && item.libraryID !== libraryID) ||
          item.isAttachment?.() || item.isNote?.() || item.isAnnotation?.() ||
          item.isRegularItem?.() === false) continue;
      if (typeof item.getField !== "function") throw new Error("Cannot inspect Zotero item identity");
      // Unlike optional bibliographic fields, the title must be readable.
      // A library still loading its data must not look empty during import.
      const itemTitle = String(item.getField("title") || "");
      const { uid: currentUid, doi: itemDoi, refs } = this._identity(item);
      const urlMatch = legacyUrl && legacyUrl === this._field(item, "url");
      if (currentUid === paperUid || (!currentUid && urlMatch)) {
        if (arxiv && refs.some(ref => "arxiv:" + ref[1] !== paperUid)) {
          throw new Error("Conflicting arXiv identifiers on the same Zotero item");
        }
        matches.push(item);
        continue;
      }
      if (currentUid && (paperUid === "doi:" + itemDoi || urlMatch ||
          refs.some(ref => "arxiv:" + ref[1] === paperUid) ||
          (expectedDoi && expectedDoi === itemDoi))) conflictingUid = currentUid;
      if (expectedTitle && titleKey(itemTitle) === expectedTitle) similarTitle = true;
    }
    if (matches.length > 1) throw new Error("Multiple Zotero items share this paper identity; resolve the duplicates before importing");
    if (conflictingUid) throw new Error(`Zotero already links this source to ${conflictingUid}; check the existing paper`);
    if (!matches.length && similarTitle) throw new Error("A Zotero item has this title without a matching identity; please review it");
    return matches[0] || null;
  }

  _creatorForZotero(value) {
    const name = String(value || "").trim();
    if (!name) return null;
    const parts = name.split(/\s+/).filter(Boolean);
    if (parts.length < 2) return { name, creatorType: "author" };
    return {
      firstName: parts.slice(0, -1).join(" "),
      lastName: parts[parts.length - 1],
      creatorType: "author",
    };
  }

  async createBibliographicItem(paper, collectionName = "PaperFlow") {
    return serializedWrite(this.Zotero, "items:" + this._libraryID(),
      () => this._createBibliographicItem(paper, collectionName));
  }

  async _createBibliographicItem(paper, collectionName) {
    if (!paper || typeof paper !== "object") throw new Error("PaperFlow paper snapshot is required");
    const paperUid = String(paper.paper_uid || "").trim();
    const title = String(paper.paper_title || paper.title || "").trim();
    if (!validPaperUid(paperUid) || !title) throw new Error("PaperFlow paper identity and title are required");
    const isUrlPaper = PAPERFLOW_URL_UID.test(paperUid);
    const url = String(paper.paper_abs_url || paper.url || "");
    const uidField = isUrlPaper ? `PaperFlow UID: ${paperUid}` : "";
    if (isUrlPaper) {
      const digest = await this._sha256(new TextEncoder().encode(url));
      if (!url || paperUid !== `url:${digest.slice(0, 16)}`) {
        throw new Error("PaperFlow paper URL does not match its identity");
      }
    }
    const existing = await this.findItemByPaperUid(paperUid, {
      legacyUrl: isUrlPaper ? url : "", doi: paper.paper_doi || paper.doi, title,
    });
    const ensured = await this.ensureCollection(collectionName);
    if (existing) {
      if (isUrlPaper && this.paperUid(existing) !== paperUid) {
        // Recover older partial imports using the verified, exact URL.
        const extra = String(existing.getField("extra") || "");
        const separator = extra && !extra.endsWith("\n") ? "\n" : "";
        existing.setField("extra", `${extra}${separator}${uidField}`);
        await existing.saveTx();
      }
      await this.ensurePaperUid(existing);
      const membership = await this.addItemToCollection(ensured.collection, existing);
      return { status: "reused", item: existing, collection: ensured, membership };
    }
    if (typeof this.Zotero.Item !== "function") throw new Error("Zotero Item constructor is unavailable");
    const item = new this.Zotero.Item("journalArticle");
    item.libraryID = this._libraryID();
    const fields = {
      title,
      abstractNote: String(paper.paper_abstract || paper.abstract || ""),
      url,
      date: String(paper.paper_submitted_date || paper.published_at || ""),
      DOI: String(paper.paper_doi || paper.doi || ""),
      archive: paper.paper_source === "arxiv" ? "arXiv" : "",
      archiveLocation: String(paper.paper_arxiv_id || ""),
      extra: [paper.paper_arxiv_id ? `arXiv:${paper.paper_arxiv_id}` : "", uidField].filter(Boolean).join("\n"),
    };
    for (const [field, value] of Object.entries(fields)) {
      if (!value || typeof item.setField !== "function") continue;
      item.setField(field, value);
    }
    const authors = Array.isArray(paper.paper_authors) ? paper.paper_authors : (Array.isArray(paper.authors) ? paper.authors : []);
    const creators = authors.map((value) => this._creatorForZotero(value)).filter(Boolean);
    if (creators.length && typeof item.setCreators === "function") item.setCreators(creators);
    if (typeof item.saveTx !== "function") throw new Error("Zotero Item save API is unavailable");
    // Zotero assigns a key on the first save. Save both the item and its
    // binding in a single DB transaction when restoring a PaperFlow paper.
    const save = async () => {
      await item.save();
      const extra = this._field(item, "extra");
      item.setField("extra", (extra ? extra + "\n" : "") + `PaperFlow UID [${item.key}]: ${paperUid}`);
      await item.save();
    };
    if (!this.Zotero.DB?.executeTransaction || typeof item.save !== "function") {
      throw new Error("Zotero transaction API is required to import a paper identity");
    }
    await this.Zotero.DB.executeTransaction(save);
    const membership = await this.addItemToCollection(ensured.collection, item);
    return { status: "created", item, collection: ensured, membership };
  }

  async currentReplyContext() {
    const win = this.Zotero.getMainWindow?.();
    const tabID = win?.Zotero_Tabs?.selectedID;
    let item, reader;
    if (tabID && tabID !== "zotero-pane") {
      reader = this.Zotero.Reader?.getByTabID?.(tabID);
      item = await this.getItemById(reader?.itemID);
    } else {
      const items = win?.ZoteroPane?.getSelectedItems?.() || [];
      if (items.length === 1) item = items[0];
    }
    const parentID = item?.parentID || item?.parentItemID;
    const parent = item?.parentItem || (parentID ? await this.getItemById(parentID) : null);
    const paper = parent || (parentID ? null : item);
    return { win, tabID, reader, item: paper, attachment: parent ? item : null };
  }

  async currentReplyPaper() {
    return (await this.currentReplyContext()).item;
  }

  selectedItems(win = this.Zotero.getMainWindow && this.Zotero.getMainWindow()) {
    const pane = win && win.ZoteroPane;
    if (!pane || typeof pane.getSelectedItems !== "function") return [];
    return pane.getSelectedItems().filter((item) => item && !item.isAttachment?.() && !item.isNote?.());
  }

  selectedAnnotations(win = this.Zotero.getMainWindow && this.Zotero.getMainWindow()) {
    return this.selectedItems(win).filter((item) => {
      try { return typeof item.isAnnotation === "function" && item.isAnnotation(); } catch (_error) { return false; }
    });
  }

  async ensureSelectedItemsInCollection(name = "PaperFlow") {
    const selected = this.selectedItems();
    if (!selected.length) return { status: "no-selection", added: [] };
    const ensured = await this.ensureCollection(name);
    const results = await this.addItemsToCollection(ensured.collection, selected);
    return { status: ensured.status, collectionKey: ensured.collection.key || "", added: results };
  }
}

globalThis.PaperFlowZoteroApi = PaperFlowZoteroApi;
