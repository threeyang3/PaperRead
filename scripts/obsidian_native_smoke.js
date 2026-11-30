// Executed by the official Obsidian CLI in the running test vault.
async function inspectOpenPaper(app, options) {
  if (app.vault.adapter.getBasePath() !== options.vault) throw new Error("Unexpected vault");
  const { workspace, metadataCache } = app;
  const check = (condition, message) => { if (!condition) throw new Error(message); };

  async function openNote(path) {
    const file = app.vault.getAbstractFileByPath(path);
    check(file?.extension === "md", "Missing Markdown note: " + path);
    const leaf = workspace.getLeaf(false);
    await leaf.openFile(file);
    await workspace.revealLeaf(leaf);
    workspace.setActiveLeaf(leaf, { focus: true });
    check(workspace.getActiveFile()?.path === path, "Obsidian did not display " + path);
    const deadline = Date.now() + 15000;
    while (!metadataCache.getFileCache(file)?.frontmatter && Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    const data = metadataCache.getFileCache(file)?.frontmatter;
    check(data?.paper_uid === options.uid, "Unexpected note UID: " + path);
    check(data.ai_analysis_model === options.model, "Unexpected model: " + path);
    return { path: file.path, model: data.ai_analysis_model };
  }

  let result;
  try {
    const plugin = app.plugins.plugins["paperflow-automation"];
    check(plugin?.manifest.version === options.version, "Packaged PaperFlow plugin did not load");
    const reading = app.commands.commands["paperflow-automation:open-paper-reading-workspace"];
    check(typeof reading?.callback === "function", "PaperFlow reading command was not registered");
    const inspected = await plugin.spawnPaperFlow(
      plugin.settings.pythonExecutable, "", plugin.vaultRoot(),
      ["-m", "paperflow.cli", "paper", "inspect", options.uid]
    );
    check(inspected.code === 0, "paper inspect failed: " + inspected.stderr);
    const paper = JSON.parse(inspected.stdout);
    check(paper.exists && paper.paper_uid === options.uid, "paper inspect returned a different record");
    check(paper.ai.model === options.model, "paper inspect reported an unexpected model");
    const hub = await openNote(paper.paper_hub.path);
    await reading.callback();
    check(plugin.settings.runtime.lastControlAction === "annotation-index" &&
          plugin.settings.runtime.lastControlExitCode === 0, "Reading command did not refresh the index");
    const pdf = workspace.getActiveFile()?.path;
    check(pdf === paper.pdf.path &&
          workspace.getLeavesOfType("pdf").some(leaf => leaf.view.file?.path === pdf),
          "Reading command did not open the paper PDF");
    const analysis = await openNote(paper.ai.markdown_path);
    result = { ok: true, paper_uid: paper.paper_uid, plugin_version: plugin.manifest.version,
               inspect_model: paper.ai.model, hub, analysis, pdf };
  } catch (error) {
    result = { ok: false, error: String(error.stack || error) };
  }
  const partial = options.report + ".tmp";
  await app.vault.adapter.write(partial, JSON.stringify(result));
  await app.vault.adapter.rename(partial, options.report);
}
