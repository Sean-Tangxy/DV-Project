"""Project-bound depth adapters; each function exercises its declared target."""
import hashlib
import json
import os
import sqlite3
import subprocess

UI_PROBE = r"""const fs = require('node:fs');
const { pathToFileURL } = require('node:url');
const { createHash } = require('node:crypto');
const { chromium } = require(process.env.TRACEATLAS_PLAYWRIGHT_MODULE || 'playwright');

(async () => {
  const path = process.argv[1];
  const url = pathToFileURL(path).href;
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const context = await browser.newContext({ offline: true, viewport: { width: 1600, height: 1040 } });
    let outside = 0;
    await context.route('**/*', route => {
      if (route.request().url().split('?')[0] === url) return route.continue();
      outside++;
      return route.abort();
    });
    const page = await context.newPage();
    await page.goto(url);
    await page.locator('#timeline [data-time-run]').first().waitFor();
    const state = async () => ({
      project: await page.locator('#review-dataset').inputValue(),
      counts: await page.locator('#data-counts').innerText(),
      unit: await page.locator('#unit-label').innerText(),
    });
    const before = await state();
    await page.locator('#review-dataset').selectOption('sszx');
    await page.waitForFunction(() => document.querySelector('#data-counts')?.textContent.includes('858'));
    const after = await state();
    const run = page.locator('#timeline [data-time-run]').first();
    await run.focus();
    await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.querySelector('#detail')?.textContent.includes('R001'));
    after.detail_kind = await page.locator('#detail-kind').innerText();
    after.run_detail = (await page.locator('#detail').innerText()).slice(0, 160);
    const cdp = await context.newCDPSession(page);
    const identity = await cdp.send('Browser.getVersion');
    console.log(JSON.stringify({
      html_sha256: createHash('sha256').update(fs.readFileSync(path)).digest('hex'),
      driver_pid: process.pid, browser_version: identity.product, protocol_version: identity.protocolVersion,
      action: 'select SSZX in UI, focus first timeline run, send Enter via Chromium keyboard input',
      headless: true, before, after, outside_requests: outside,
    }));
  } finally {
    await browser.close();
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
"""


def sqlite_engine(checks):
    # This sample names SQLite as its integration boundary. Its database is
    # isolated and ephemeral, and all values originate here.
    with sqlite3.connect(":memory:") as db:
        version, = db.execute("SELECT sqlite_version()").fetchone()
        db.execute("CREATE TABLE sample(id INTEGER, value TEXT)")
        db.execute("INSERT INTO sample VALUES (?, ?)", (7, "observed"))
        db.commit()
        actual = db.execute("SELECT value FROM sample WHERE id = ?", (7,)).fetchone()
        verified = (type(db) is sqlite3.Connection and version == sqlite3.sqlite_version and actual == ("observed",))
        checks._record_check("sqlite_engine_check", {"verified": verified, "target": "SQLite",
                                "adapter_version": "reference-sqlite/1", "engine_version": version,
                                "identity": type(db).__module__ + "." + type(db).__name__,
                                "action": "CREATE TABLE, INSERT, COMMIT, SELECT BY KEY", "result": actual,
                                "assertion_passed": verified, "relation_type": "behavior_check"})
        assert verified


def traceatlas_ui(checks):
    if checks.plugin is None:
        raise RuntimeError('The TraceAtlas reference UI check needs an active project store')
    # Run a fresh Chromium process and send keyboard input to the timeline control.
    page = checks.plugin.store.project / "index.html"
    if page.is_symlink() or not page.is_file():
        raise ValueError("UI reference requires a local index.html regular file")
    digest = hashlib.sha256(page.read_bytes()).hexdigest()
    cmd = [os.environ.get("TRACEATLAS_NODE", "node"), "-e", UI_PROBE, str(page)]
    proc = subprocess.run(cmd, cwd=page.parent, capture_output=True, text=True, timeout=45)
    assert proc.returncode == 0, proc.stderr[-4000:]
    observed = json.loads(proc.stdout)
    verified = (observed["html_sha256"] == digest and bool(observed["browser_version"]) and
                observed["before"]["project"] == "sts2" and "2,234" in observed["before"]["counts"] and
                observed["after"]["project"] == "sszx" and "858" in observed["after"]["counts"] and
                "检查目标条目" in observed["after"]["unit"] and "R001" in observed["after"]["run_detail"] and
                "运行" in observed["after"]["detail_kind"] and observed["outside_requests"] == 0)
    checks._record_check("traceatlas_ui_check", {"verified": verified, "target": "TraceAtlas offline submission",
                            "adapter_version": "reference-traceatlas-ui/1", "driver_pid": observed["driver_pid"],
                            "assertion_passed": verified, "relation_type": "behavior_check", **observed})
    assert verified, observed
