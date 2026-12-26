"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(
  path.resolve(__dirname, "../../integrations/zotero-paperflow/src/core-client.js"),
  "utf8"
);

const requests = [];
const sandbox = {
  console,
  URL,
  fetch: async (url, options) => {
    requests.push({ url, options });
    if (url.includes("/zotero/pdf/")) {
      const bytes = new TextEncoder().encode("%PDF-1.7\nPaperFlow\n%%EOF\n");
      return {
        ok: true,
        status: 200,
        headers: {
          get(name) {
            if (name === "X-PaperFlow-Sha256") return "a".repeat(64);
            if (name === "X-PaperFlow-Filename") return "arxiv_2504.16054.pdf";
            return "";
          },
        },
        async arrayBuffer() { return bytes.buffer; },
      };
    }
    return {
      ok: true,
      status: 200,
      async json() { return { ok: true, url }; },
    };
  },
};
vm.runInNewContext(source, sandbox, { filename: "core-client.js" });

async function main() {
  const token = "0123456789abcdef0123456789abcdef";
  const client = new sandbox.PaperFlowCoreClient("http://127.0.0.1:23140/", token);
  await client.health();
  await client.getPaper("arxiv:2504.16054");
  const pdf = await client.paperPdf("arxiv:2504.16054");
  assert.equal(pdf.filename, "arxiv_2504.16054.pdf");
  assert.equal(pdf.sha256, "a".repeat(64));
  assert.equal(new TextDecoder().decode(pdf.bytes).startsWith("%PDF-"), true);
  await client.itemStatus("ABCD1234");
  await client.itemWorkspace("ABCD1234");
  await client.annotations("arxiv:2504.16054");
  await client.importPaper({ paper_uid: "arxiv:2504.16054", paper_title: "π0.5" });
  await client.uploadPdfChunk("arxiv:2504.16054", new Uint8Array([37, 80, 68, 70, 45]), {
    offset: 0, total: 5, sha256: "a".repeat(64), filename: "pi05.pdf", itemKey: "ABCD1234",
  });
  await client.sendEvent({ item_key: "ABCD1234", event: "modify" });
  await client.enqueueAnalysis({ paper_uid: "arxiv:2504.16054" });
  await client.jobs(5);
  await client.job("zotero-analysis-abc");
  await client.migrationResults({ items: [] });
  await client.publishCommunity({ paper_uid: "arxiv:2504.16054", confirm: true });
  await client.communityPaper("arxiv:2504.16054");
  await client.subscriptionInbox({ status: "pending-confirmation", limit: 10 });
  await client.subscriptionInboxItem("arxiv:2504.16054");
  await client.subscriptionStatus();
  await client.subscriptionDecision({ paper_uid: "arxiv:2504.16054", decision: "approve" });
  assert.equal(requests[0].options.headers.Authorization, undefined);
  assert.match(requests[1].url, /papers\/arxiv%3A2504\.16054$/);
  assert.equal(requests[1].options.headers.Authorization, `Bearer ${token}`);
  assert.match(requests[2].url, /zotero\/pdf\/arxiv%3A2504\.16054$/);
  assert.equal(requests[2].options.headers.Authorization, `Bearer ${token}`);
  assert.match(requests[4].url, /zotero\/items\/ABCD1234\/workspace$/);
  assert.match(requests[5].url, /zotero\/annotations/);
  assert.match(requests[6].url, /zotero\/papers\/import$/);
  assert.match(requests[7].url, /zotero\/staging\/arxiv%3A2504\.16054$/);
  assert.equal(requests[7].options.headers["Content-Type"], "application/pdf");
  assert.match(requests[8].url, /zotero\/events$/);
  assert.match(requests[9].url, /analysis\/jobs$/);
  assert.match(requests[10].url, /jobs\?limit=5$/);
  assert.match(requests[11].url, /jobs\/zotero-analysis-abc$/);
  assert.match(requests[12].url, /zotero\/migration\/results$/);
  assert.match(requests[13].url, /community\/publish$/);
  assert.match(requests[14].url, /community\/papers\/arxiv%3A2504\.16054$/);
  assert.match(requests[15].url, /subscriptions\/inbox\?limit=10&status=pending-confirmation$/);
  assert.match(requests[16].url, /subscriptions\/inbox\/arxiv%3A2504\.16054$/);
  assert.match(requests[17].url, /subscriptions\/status$/);
  assert.match(requests[18].url, /subscriptions\/inbox\/decision$/);
  await client.readingBoard(1, "ABCD1234", "HJKL5678");
  assert.equal(requests.at(-1).url, "http://127.0.0.1:23140/zotero/reading-board?library_id=1&after=ABCD1234&selected=HJKL5678");
  assert.equal(requests.at(-1).options.headers.Authorization, `Bearer ${token}`);
  assert.equal(requests.at(-1).options.method, "GET");
  assert.throws(() => client.readingBoard(0), /文库/);
  assert.throws(() => client.readingBoard(1, "../?bad"), /条目/);
  await client.importCopiedReply("doi:10.0/paper", "copyable GPT Pro reply");
  assert.match(requests.at(-1).url, /web-result\/doi%3A10.0%2Fpaper$/);
  assert.equal(requests.at(-1).options.body, "copyable GPT Pro reply");
  assert.equal(requests.at(-1).options.headers.Authorization, `Bearer ${token}`);
  const upgrade = { item_key: "ABCD1234", library_id: 1, paper_uid: "arxiv:2504.16054",
    previous_version: 1, previous_sha256: "a".repeat(64), source_version: 2, pdf_sha256: "b".repeat(64) };
  const beforeVersion = requests.length;
  for (const confirmed of [false, undefined, 1, "true"])
    assert.throws(() => client.confirmVersion({ ...upgrade, confirmed }), /确认/);
  assert.equal(requests.length, beforeVersion);
  const confirmation = { ...upgrade, confirmed: true };
  assert.equal((await client.confirmVersion(confirmation)).ok, true);
  const request = requests.at(-1);
  assert.equal(request.url, "http://127.0.0.1:23140/zotero/versions/confirm");
  assert.equal(request.options.method, "POST");
  assert.equal(request.options.headers.Authorization, `Bearer ${token}`);
  assert.equal(request.options.headers["Content-Type"], "application/json; charset=utf-8");
  assert.deepEqual(JSON.parse(request.options.body), confirmation);
  assert.throws(() => new sandbox.PaperFlowCoreClient("https://example.com", token), /loopback/);
  assert.throws(() => client.setToken("short"), /invalid/);
  const noToken = new sandbox.PaperFlowCoreClient();
  await assert.rejects(() => noToken.itemStatus("ABCD1234"), /not configured/);

  const delays = [];
  const sent = [];
  let busy = 2;
  sandbox.setTimeout = (fn, ms) => { delays.push(ms); fn(); };
  const originalFetch = sandbox.fetch;
  sandbox.fetch = async () => ({ ok: false, status: 409,
    json: async () => ({ status: "version-conflict", error: "PDF changed" }) });
  await assert.rejects(client.confirmVersion(confirmation),
    error => error.httpStatus === 409 && error.receipt.status === "version-conflict");
  assert.equal(delays.length, 0, "confirming a version conflict must not retry a write");
  sandbox.fetch = async (url, options) => {
    sent.push([url, options.body]);
    if (busy-- > 0) return { ok: false, status: 409, json: async () => ({status: "workspace-busy"}) };
    return { ok: true, status: 200, json: async () => ({ paper_uid: "doi:paper" }) };
  };
  await client.importCopiedReply("doi:paper", "original", "gemini-web");
  assert.deepEqual(delays, [300, 900]);
  assert.ok(sent.every(([url, body]) => url.endsWith("doi%3Apaper?accept_provider=gemini-web") && body === "original"));
  busy = 10;
  await assert.rejects(() => client.importCopiedReply("doi:paper", "original"), /409/);
  assert.deepEqual(delays.slice(2), [300, 900, 1800]);
  sandbox.fetch = async () => ({ ok: false, status: 409, json: async () => ({status: "handoff-mismatch"}) });
  await assert.rejects(() => client.importCopiedReply("doi:paper", "original"), /409/);
  assert.equal(delays.length, 5);
  sandbox.fetch = async () => ({ ok: false, status: 400, json: async () => ({ error: "Invalid web analysis result" }) });
  await assert.rejects(() => client.importCopiedReply("doi:paper", "incomplete"), { httpStatus: 400 });
  for (const json of [async () => { throw new Error("interrupted"); }, async () => null, async () => []]) {
    sandbox.fetch = async () => ({ ok: true, status: 200, json });
    await assert.rejects(() => client.jobs(1), /Core.*无效/);
  }
  sandbox.fetch = async () => ({ ok: false, status: 503, json: async () => { throw new Error(); } });
  await assert.rejects(() => client.jobs(1), /Core HTTP 503/);
  sandbox.fetch = originalFetch;

  const refreshRequests = [];
  let protectedCalls = 0;
  let savedSession = "";
  const refreshSandbox = {
    console,
    URL,
    fetch: async (url, options) => {
      refreshRequests.push({ url, options });
      if (url.endsWith("/zotero/session/refresh")) {
        return {
          ok: true,
          status: 200,
          async json() {
            return { ok: true, session_token: "fedcba9876543210fedcba9876543210" };
          },
        };
      }
      protectedCalls += 1;
      if (protectedCalls === 1) {
        return {
          ok: false,
          status: 401,
          async json() { return { ok: false, error: "authentication required" }; },
        };
      }
      return {
        ok: true,
        status: 200,
        async json() { return { ok: true, jobs: [] }; },
      };
    },
  };
  vm.runInNewContext(source, refreshSandbox, { filename: "core-client-refresh.js" });
  const refreshing = new refreshSandbox.PaperFlowCoreClient(
    "http://127.0.0.1:23140",
    token,
    {
      pairingId: "pairing-1",
      pairingSecret: "pairing-secret-0123456789",
      onSession: (value) => { savedSession = value; },
    }
  );
  const refreshedJobs = await refreshing.jobs(1);
  assert.equal(refreshedJobs.ok, true);
  assert.equal(savedSession, "fedcba9876543210fedcba9876543210");
  assert.equal(refreshRequests.length, 3);
  assert.match(refreshRequests[1].url, /zotero\/session\/refresh$/);
  assert.equal(
    refreshRequests[2].options.headers.Authorization,
    "Bearer fedcba9876543210fedcba9876543210"
  );
  let live = { baseUrl: "http://127.0.0.1:24561", instanceId: "first", token };
  let expected = live.instanceId;
  const managedRequests = [];
  sandbox.fetch = async (url, options) => {
    managedRequests.push({ url, options });
    return { ok: true, async json() { return url.endsWith("/health")
      ? { service: "paperflow-core", status: "ready", instance_id: expected }
      : { ok: true, jobs: [] }; } };
  };
  const managed = new sandbox.PaperFlowCoreClient(undefined, "", { localSession: async () => live });
  for (const id of ["first", "second"]) {
    live = { ...live, instanceId: id, token: token + id };
    expected = id;
    assert.equal((await managed.jobs(1)).ok, true);
    const [proof, jobs] = managedRequests.splice(0);
    assert.equal(proof.url, live.baseUrl + "/health");
    assert.equal(proof.options.headers?.Authorization, undefined);
    assert.equal(jobs.options.headers.Authorization, "Bearer " + live.token);
    assert.equal(jobs.options.redirect, "error");
  }
  expected = "different";
  await assert.rejects(() => managed.jobs(1), /会话已改变/);
  assert.equal(managedRequests.length, 1);
  assert.equal(managedRequests[0].options.headers?.Authorization, undefined);
  console.log("PaperFlow Zotero Core client tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
