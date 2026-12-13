// End-to-end test: loads the unpacked extension in Chrome for Testing (Playwright) and checks page behavior.
import { chromium } from "/Users/john/Projects/llm-test/node_modules/playwright/index.mjs";
import http from "http";
import fs from "fs";
import os from "os";
import path from "path";
import { fileURLToPath } from "url";

const here = path.dirname(fileURLToPath(import.meta.url));
const ext = process.env.EXT_DIR || path.resolve(here, "..");
const exe = path.join(os.homedir(), "Library/Caches/ms-playwright/chromium-1255/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing");
const html = fs.readFileSync(path.join(here, "page.html"));
const server = http.createServer((req, res) => { res.writeHead(200, { "content-type": "text/html" }); res.end(html); }).listen(0);
await new Promise(r => server.on("listening", r));
const url = "http://127.0.0.1:" + server.address().port + "/";

const headless = process.env.HEADED !== "1";
const userDir = fs.mkdtempSync(path.join(os.tmpdir(), "wr-profile-"));
const ctx = await chromium.launchPersistentContext(userDir, {
  executablePath: exe,
  headless,
  args: ["--disable-extensions-except=" + ext, "--load-extension=" + ext]
});

let pass = 0, fail = 0;
const check = (name, a, e) => { if (JSON.stringify(a) === JSON.stringify(e)) { pass++; console.log("PASS", name); } else { fail++; console.log("FAIL", name, "got:", JSON.stringify(a), "expected:", JSON.stringify(e)); } };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const P = (...pairs) => { const a = []; for (let i = 0; i < 8; i++) a.push({ find: pairs[i]?.[0] ?? "", replace: pairs[i]?.[1] ?? "" }); return a; };
const OPTS = { caseSensitive: false, wholeWord: true, preserveCase: true };

try {
  let id = null;
  for (let i = 0; i < 30 && !id; i++) {
    await sleep(500);
    for (const f of ["Default/Secure Preferences", "Default/Preferences"]) {
      try {
        const prefs = JSON.parse(fs.readFileSync(path.join(userDir, f), "utf8"));
        const settings = (prefs.extensions && prefs.extensions.settings) || {};
        for (const [k, v] of Object.entries(settings)) {
          if (v.path && path.resolve(v.path) === path.resolve(ext)) id = k;
        }
      } catch (e) {}
    }
  }
  if (!id) throw new Error("extension id not found");
  console.log("extension id:", id, "headless:", headless);

  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", e => errors.push(String(e)));
  page.on("console", msg => { if (msg.type() === "error") errors.push(msg.text()); });
  await page.goto(url);
  await sleep(500);
  check("no settings: page untouched", await page.textContent("#h"), "Hello cat and Cat and CAT");

  const popup = await ctx.newPage();
  popup.on("pageerror", e => errors.push("popup: " + e));
  const openPopup = async () => { await popup.goto("chrome-extension://" + id + "/popup.html"); await sleep(300); };
  await openPopup();
  check("popup has 8 rows", await popup.locator("#rows .grid").count(), 8);
  check("popup default wholeWord checked", await popup.isChecked("#wholeWord"), true);
  check("popup default caseSensitive unchecked", await popup.isChecked("#caseSensitive"), false);
  check("popup default preserveCase checked", await popup.isChecked("#preserveCase"), true);

  // ---- migration from old single-pair storage ----
  await popup.evaluate(() => chrome.storage.sync.set({ find: "bird", replace: "owl" }));
  await sleep(400);
  await openPopup(); // reopening runs migration
  await sleep(400);
  check("migration: old pair shown in row 1", [await popup.inputValue("#find0"), await popup.inputValue("#replace0")], ["bird", "owl"]);
  const mig = await popup.evaluate(() => chrome.storage.sync.get(null));
  check("migration: stored as pairs, old keys removed", [mig.pairs?.[0], "find" in mig, "replace" in mig], [{ find: "bird", replace: "owl" }, false, false]);
  check("migration: page uses migrated pair", await page.textContent("#multi"), "The dog chased the owl. Dogs and birds.");
  await popup.evaluate(() => chrome.storage.sync.set({ pairs: [], find: undefined }));
  await popup.evaluate(() => chrome.storage.sync.clear());
  await sleep(300);

  // ---- row 1 via popup Save ----
  await openPopup();
  await popup.fill("#find0", "cat");
  await popup.fill("#replace0", "dog");
  await popup.click("#save");
  await sleep(800);
  check("popup shows Saved", await popup.textContent("#status"), "Saved");
  const stored = await popup.evaluate(() => chrome.storage.sync.get(null));
  check("stored settings", [stored.pairs?.[0], stored.pairs?.length, stored.caseSensitive, stored.wholeWord, stored.preserveCase],
    [{ find: "cat", replace: "dog" }, 8, false, true, true]);

  check("live update heading, case style kept", await page.textContent("#h"), "Hello dog and Dog and DOG");
  check("nested markup intact (bold/underline tags kept)", await page.innerHTML("#nested"), "a <b>dog</b> in <i>bold <u>dog</u></i>");
  check("whole word leaves category/concatenate", await page.textContent("#p"), "category concatenate, the dog.");
  check("script content untouched", await page.evaluate(() => window.scriptVar), "cat");
  check("textarea untouched", await page.inputValue("#ta"), "cat in textarea");
  check("input untouched", await page.inputValue("#in"), "cat in input");
  check("contenteditable untouched", await page.textContent("#ce"), "cat editable");
  // cat->dog also hits "dog" originally? No: single pass over original, original has "dog" in #multi
  check("existing 'dog' text: row1 find cat doesn't touch it", await page.textContent("#multi"), "The dog chased the bird. Dogs and birds.");

  // Dynamic content
  await page.evaluate(() => { const d = document.createElement("div"); d.innerHTML = "<span>new cat here</span>"; document.getElementById("dyn").appendChild(d); });
  await sleep(500);
  check("dynamically added element replaced", await page.textContent("#dyn"), "new dog here");
  await page.evaluate(() => { document.getElementById("changing").firstChild.nodeValue = "changed cat text"; });
  await sleep(500);
  check("changed text node replaced", await page.textContent("#changing"), "changed dog text");
  await page.evaluate(() => { document.getElementById("dyn").insertAdjacentHTML("beforeend", "<p>late cat</p>"); });
  await sleep(500);
  check("second dynamic insert", await page.textContent("#dyn"), "new dog herelate dog");

  await popup.evaluate(() => chrome.storage.sync.set({ caseSensitive: true }));
  await sleep(500);
  check("case-sensitive re-applied from original", await page.textContent("#h"), "Hello dog and Cat and CAT");

  await popup.evaluate(() => chrome.storage.sync.set({ caseSensitive: false, wholeWord: false }));
  await sleep(500);
  check("substring mode", await page.textContent("#p"), "dogegory condogenate, the dog.");

  await popup.evaluate((o) => chrome.storage.sync.set({ ...o, pairs: [{ find: "cat", replace: "catdog" }] }), OPTS);
  await sleep(800);
  check("replacement containing find, no cascade, case kept", await page.textContent("#h"), "Hello catdog and Catdog and CATDOG");

  await page.reload();
  await sleep(500);
  check("after reload", await page.textContent("#h"), "Hello catdog and Catdog and CATDOG");

  // ---- multiple pairs ----
  const setPairs = async (...pairs) => { await popup.evaluate(([p, o]) => chrome.storage.sync.set({ pairs: p, ...o }), [P(...pairs), OPTS]); await sleep(600); };

  await setPairs(["cat", "dog"], ["dog", "cat"]);
  check("swap: heading cat->dog", await page.textContent("#h"), "Hello dog and Dog and DOG");
  check("swap: original dog->cat, case kept", await page.textContent("#multi"), "The cat chased the bird. Dogs and birds.");

  await setPairs(["cat", "fox"], ["", "ignored"], ["bird", "owl"], ["dog", "wolf"], ["   ", "x"], ["chased", "saw"]);
  check("multiple pairs with blank rows skipped (heading)", await page.textContent("#h"), "Hello fox and Fox and FOX");
  check("multiple pairs with blank rows skipped (multi)", await page.textContent("#multi"), "The wolf saw the owl. Wolves and birds.".replace("Wolves", "Dogs"));

  // 8 rows all used
  await setPairs(["hello", "hi"], ["cat", "dog"], ["dog", "pup"], ["chased", "saw"], ["bird", "owl"], ["birds", "owls"], ["bold", "strong"], ["nothing", "something"]);
  check("8 pairs: heading", await page.textContent("#h"), "Hi dog and Dog and DOG");
  check("8 pairs: multi", await page.textContent("#multi"), "The pup saw the owl. Dogs and owls.");
  check("8 pairs: nested bold text", await page.textContent("#nested"), "a dog in strong dog");
  check("8 pairs: changing paragraph (nothing->something)", await page.textContent("#changing"), "something yet");

  // all blank restores
  await setPairs();
  check("all blank restores heading", await page.textContent("#h"), "Hello cat and Cat and CAT");
  check("all blank restores multi", await page.textContent("#multi"), "The dog chased the bird. Dogs and birds.");

  // ---- counts ----
  // Tab URLs aren't visible without the "tabs" permission, so find the test page's tab by asking each tab.
  const ids = await popup.evaluate(async () => (await chrome.tabs.query({})).map(t => t.id));
  let pageTabId = null;
  for (const tid of ids) {
    try { const r = await popup.evaluate(async (i) => chrome.tabs.sendMessage(i, { type: "wordReplaceCounts" }), tid); if (r) { pageTabId = tid; break; } } catch (e) {}
  }
  check("found test page tab", pageTabId !== null, true);

  // Fill popup rows and press the real "Replace on this page" button, but route its message to the test page tab
  // (in this test the popup is its own tab, so the active tab is the popup itself).
  const fillRows = async (pairs) => {
    for (let i = 0; i < 8; i++) {
      await popup.fill("#find" + i, pairs[i]?.[0] ?? "");
      await popup.fill("#replace" + i, pairs[i]?.[1] ?? "");
    }
  };
  const countsShown = () => popup.evaluate(() => Array.from({ length: 8 }, (_, i) => document.getElementById("count" + i).textContent));
  const clickReplaceRouted = async () => {
    await popup.evaluate((tid) => {
      window.__origSend = window.__origSend || chrome.tabs.sendMessage.bind(chrome.tabs);
      chrome.tabs.sendMessage = (tabId, msg) => window.__origSend(tid, msg);
    }, pageTabId);
    await popup.click("#replaceNow");
    await sleep(700);
  };

  await openPopup();
  await fillRows([["cat", "dog"], ["", "zzz"], ["bird", "owl"]]);
  await clickReplaceRouted();
  // cat occurrences: h 3 + p 1 + nested 2 + dyn 2 + changing 1 = 9; bird: multi "bird" + "birds"? whole word => birds no => 1
  check("button: per-row counts shown after Replace with (blank row = dash)", await countsShown(), ["6", "\u2013", "1", "\u2013", "\u2013", "\u2013", "\u2013", "\u2013"]);
  check("button: status total", await popup.textContent("#status"), "7 substitutions");
  check("button: page updated", await page.textContent("#multi"), "The dog chased the owl. Dogs and birds.");

  // popup opens: counts are filled by querying the content script. Route active-tab lookup to the page tab.
  await popup.evaluate((tid) => {
    chrome.tabs.query = async () => [{ id: tid }];
  }, pageTabId);
  await popup.goto("about:blank");
  await popup.evaluate((tid) => { window.__routeTid = tid; }, pageTabId);
  await popup.addInitScript((tid) => {
    // test only: make the popup think the test page is the active tab
    const patch = () => { if (window.chrome && chrome.tabs) chrome.tabs.query = async () => [{ id: tid }]; };
    patch(); document.addEventListener("readystatechange", patch);
  }, pageTabId);
  await popup.goto("chrome-extension://" + id + "/popup.html");
  await sleep(800);
  check("popup open: rows reloaded", [await popup.inputValue("#find0"), await popup.inputValue("#find2")], ["cat", "bird"]);
  check("popup open: counts filled", await countsShown(), ["6", "\u2013", "1", "\u2013", "\u2013", "\u2013", "\u2013", "\u2013"]);

  // swap counts
  await fillRows([["cat", "dog"], ["dog", "cat"]]);
  await clickReplaceRouted();
  // dog occurrences in original: multi "dog" 1 (Dogs no) = 1
  check("swap per-row counts", await countsShown(), ["6", "1", "\u2013", "\u2013", "\u2013", "\u2013", "\u2013", "\u2013"]);
  check("swap page", await page.textContent("#multi"), "The cat chased the bird. Dogs and birds.");

  // all blank via button
  await fillRows([]);
  await clickReplaceRouted();
  check("all blank via button: counts all dashes", await countsShown(), Array(8).fill("\u2013"));
  check("all blank via button: status", await popup.textContent("#status"), "All Find boxes blank: page restored");
  check("all blank via button: restored", await page.textContent("#h"), "Hello cat and Cat and CAT");

  // Real button click while the popup tab itself is active: content script is not on the popup page
  await popup.goto("chrome-extension://" + id + "/popup.html");
  await popup.bringToFront();
  await popup.click("#replaceNow");
  await sleep(500);
  console.log("INFO button clicked with popup as active tab ->", JSON.stringify(await popup.textContent("#status")));

  // Fresh popup screenshot with example data
  await popup.evaluate(() => chrome.storage.sync.set({ pairs: [
    { find: "cat", replace: "dog" }, { find: "dog", replace: "cat" }, { find: "bird", replace: "owl" },
    { find: "", replace: "" }, { find: "hello", replace: "hi" }, { find: "", replace: "" }, { find: "", replace: "" }, { find: "", replace: "" }
  ], caseSensitive: false, wholeWord: true, preserveCase: true }));
  await sleep(600);
  await popup.goto("about:blank");
  await popup.evaluate((tid) => { window.__routeTid = tid; }, pageTabId);
  await popup.addInitScript((tid) => {
    // test only: make the popup think the test page is the active tab
    const patch = () => { if (window.chrome && chrome.tabs) chrome.tabs.query = async () => [{ id: tid }]; };
    patch(); document.addEventListener("readystatechange", patch);
  }, pageTabId);
  await popup.goto("chrome-extension://" + id + "/popup.html");
  await sleep(300);
  // counts request may have happened before the override; ask again the same way the popup does
  await popup.evaluate(async (tid) => {
    const res = await chrome.tabs.sendMessage(tid, { type: "wordReplaceCounts" });
    showCounts(res.counts, res.pairs);
  }, pageTabId);
  await sleep(200);
  console.log("INFO screenshot counts:", JSON.stringify(await countsShown()));
  await popup.locator("body").screenshot({ path: path.join(here, "popup.png") });
  await page.screenshot({ path: path.join(here, "page-replaced.png") });

  check("no page/popup errors", errors.join(" | "), "");
} catch (e) {
  fail++; console.log("ERROR", e);
} finally {
  await ctx.close();
  server.close();
  fs.rmSync(userDir, { recursive: true, force: true });
}
console.log("\n" + pass + " passed, " + fail + " failed");
process.exit(fail ? 1 : 0);
