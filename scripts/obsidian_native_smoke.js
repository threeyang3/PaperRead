// Installed only in the copied native test vault.
const { Plugin } = require("obsidian");
const fs = require("node:fs/promises");

function check(condition, message) {
  if (!condition) throw new Error(message);
}

async function waitFor(read, message) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    const value = read();
    if (value) return value;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(message);
}

async function openNote(app, path, options) {
  const file = app.vault.getAbstractFileByPath(path);
  check(file?.extension === "md", "Missing Markdown note: " + path);
  const leaf = app.workspace.getLeaf(false);
  await leaf.openFile(file);
  await app.workspace.revealLeaf(leaf);
  app.workspace.setActiveLeaf(leaf, { focus: true });
  check(app.workspace.getActiveFile()?.path === path, "Obsidian did not display " + path);
  const data = await waitFor(() => app.metadataCache.getFileCache(file)?.frontmatter,
    "Obsidian did not index " + path);
  check(data.paper_uid === options.uid, "Unexpected note UID: " + path);
  check(data.ai_analysis_model === options.model, "Unexpected model: " + path);
  return { path: file.path, model: data.ai_analysis_model };
}

module.exports = class NativeSmoke extends Plugin {
  async onload() {
    const options = await this.loadData();
    const report = async (phase, fields = {}) => {
      const partial = options.report + ".tmp";
      await fs.writeFile(partial, JSON.stringify({ phase, ...fields }));
      await fs.rename(partial, options.report);
    };
    await report("waiting for workspace layout");
    this.app.workspace.onLayoutReady(() => {
      void this.inspect(options, report).catch(error => {
        console.error("PaperFlow native smoke could not save the result", error);
      });
    });
  }

  async inspect(options, report) {
    const { app } = this;
    let phase = "loading the candidate plugin and its reading command";
    try {
      await report(phase);
      check(await fs.realpath(app.vault.adapter.getBasePath()) === await fs.realpath(options.vault),
        "Unexpected native vault");
      const commandId = "paperflow-automation:open-paper-reading-workspace";
      const reading = await waitFor(() => app.commands.commands[commandId],
        "PaperFlow did not register its reading command");
      const plugin = app.plugins.plugins["paperflow-automation"];
      check(plugin?.manifest.version === options.version, "Packaged PaperFlow plugin did not load");

      phase = "inspecting the native Zotero paper";
      await report(phase);
      const inspected = await plugin.spawnPaperFlow(
        plugin.settings.pythonExecutable, "", plugin.vaultRoot(),
        ["-m", "paperflow.cli", "paper", "inspect", options.uid]
      );
      check(inspected.code === 0, "paper inspect failed: " + inspected.stderr);
      const paper = JSON.parse(inspected.stdout);
      check(paper.exists && paper.paper_uid === options.uid, "Unexpected paper inspect result");
      check(paper.ai.model === options.model, "Unexpected model in paper inspect");
      check(paper.pdf.sha256 === options.pdf_sha256, "PDF differs from the native Zotero fixture");

      phase = "opening the paper hub and its native reading workspace";
      await report(phase);
      const hub = await openNote(app, paper.paper_hub.path, options);
      const previous = plugin.settings.runtime.lastControlAt;
      await reading.callback();
      const runtime = plugin.settings.runtime;
      check(runtime.lastControlAt !== previous && runtime.lastControlAction === "annotation-index" &&
        runtime.lastControlExitCode === 0, "Reading command failed to refresh the annotation index");
      await waitFor(() => app.workspace.getActiveFile()?.path === paper.pdf.path &&
        app.workspace.getLeavesOfType("pdf").find(leaf => leaf.view.file?.path === paper.pdf.path),
        "Reading command did not display the Zotero PDF");

      phase = "opening the analysis note and reading its model";
      await report(phase);
      const analysis = await openNote(app, paper.ai.markdown_path, options);
      await report("complete", { ok: true, paper_uid: paper.paper_uid,
        plugin_version: plugin.manifest.version, inspect_model: paper.ai.model, hub, analysis,
        pdf: paper.pdf.path, pdf_sha256: paper.pdf.sha256 });
    } catch (error) {
      await report(phase, { ok: false, error: String(error.stack || error) });
    }
  }
};
