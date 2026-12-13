const ROWS = 8;
const DEFAULTS = { caseSensitive: false, wholeWord: true, preserveCase: true };
const $ = (id) => document.getElementById(id);
const DASH = "\u2013";

function emptyPairs() {
  return Array.from({ length: ROWS }, () => ({ find: "", replace: "" }));
}

// New format { pairs: [...] }; old single-pair format { find, replace } migrates into row 1.
function normalize(raw) {
  raw = raw || {};
  const s = {
    caseSensitive: !!raw.caseSensitive,
    wholeWord: raw.wholeWord !== false,
    preserveCase: raw.preserveCase !== false
  };
  let pairs = Array.isArray(raw.pairs) ? raw.pairs : null;
  if (!pairs && (typeof raw.find === "string" || typeof raw.replace === "string")) {
    pairs = [{ find: raw.find || "", replace: raw.replace ?? "" }];
  }
  pairs = pairs || [];
  s.pairs = emptyPairs().map((p, i) => {
    const q = pairs[i] || {};
    return { find: String(q.find ?? ""), replace: String(q.replace ?? "") };
  });
  s.legacy = !Array.isArray(raw.pairs) && !!pairs.length;
  return s;
}

function buildRows() {
  const rows = $("rows");
  for (let i = 0; i < ROWS; i++) {
    const d = document.createElement("div");
    d.className = "grid";
    d.innerHTML =
      '<span class="num">' + (i + 1) + '</span>' +
      '<input class="find" id="find' + i + '" type="text" placeholder="word' + (2 * i + 1) + '" autocomplete="off">' +
      '<input class="replace" id="replace' + i + '" type="text" placeholder="word' + (2 * i + 2) + '" autocomplete="off">' +
      '<span class="count skip" id="count' + i + '">' + DASH + '</span>';
    rows.appendChild(d);
  }
}

function show(s) {
  for (let i = 0; i < ROWS; i++) {
    $("find" + i).value = s.pairs[i].find;
    $("replace" + i).value = s.pairs[i].replace;
  }
  $("caseSensitive").checked = s.caseSensitive;
  $("wholeWord").checked = s.wholeWord;
  $("preserveCase").checked = s.preserveCase;
}

function readForm() {
  const pairs = [];
  for (let i = 0; i < ROWS; i++) pairs.push({ find: $("find" + i).value, replace: $("replace" + i).value });
  return {
    pairs,
    caseSensitive: $("caseSensitive").checked,
    wholeWord: $("wholeWord").checked,
    preserveCase: $("preserveCase").checked
  };
}

// counts[i] is a number, or null for a skipped (blank Find) row.
function showCounts(counts, pairs) {
  for (let i = 0; i < ROWS; i++) {
    const el = $("count" + i);
    const skipped = !pairs || String(pairs[i].find).trim() === "";
    if (skipped || !counts || counts[i] === null || counts[i] === undefined) {
      el.textContent = DASH;
      el.classList.add("skip");
    } else {
      el.textContent = String(counts[i]);
      el.classList.remove("skip");
    }
  }
}

function status(text, isError) {
  $("status").textContent = text;
  $("status").style.color = isError ? "#b00020" : "#2a7a2a";
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

// Ask the active tab's content script for counts. type: "wordReplaceNow" re-applies first.
async function queryCounts(type) {
  try {
    const tab = await activeTab();
    if (!tab || tab.id === undefined) return null;
    return await chrome.tabs.sendMessage(tab.id, { type });
  } catch (e) {
    return null; // e.g. chrome:// page, or page opened before the extension was installed
  }
}

document.addEventListener("DOMContentLoaded", () => {
  buildRows();
  chrome.storage.sync.get(null, async (items) => {
    const s = normalize(items);
    show(s);
    if (s.legacy) {
      // persist migration to the new format and drop the old keys
      chrome.storage.sync.set({ pairs: s.pairs, caseSensitive: s.caseSensitive, wholeWord: s.wholeWord, preserveCase: s.preserveCase }, () => {
        chrome.storage.sync.remove(["find", "replace"]);
      });
    }
    const res = await queryCounts("wordReplaceCounts");
    if (res) showCounts(res.counts, res.pairs);
  });

  $("save").addEventListener("click", async () => {
    const data = readForm();
    chrome.storage.sync.set(data, async () => {
      if (chrome.runtime.lastError) { status("Error saving", true); return; }
      status("Saved");
      setTimeout(() => status(""), 1500);
      await new Promise(r => setTimeout(r, 250)); // let open pages react to the storage change
      const res = await queryCounts("wordReplaceCounts");
      if (res) showCounts(res.counts, res.pairs);
    });
  });

  $("replaceNow").addEventListener("click", () => {
    const data = readForm();
    chrome.storage.sync.set(data, async () => {
      const res = await queryCounts("wordReplaceNow");
      if (!res) { status("Can't run on this page (reload it or try another)", true); return; }
      showCounts(res.counts, res.pairs);
      const active = res.counts.filter(c => c !== null);
      if (!active.length) { status("All Find boxes blank: page restored"); return; }
      const total = active.reduce((a, b) => a + b, 0);
      status(total + (total === 1 ? " substitution" : " substitutions"));
    });
  });

  $("rows").addEventListener("keydown", (e) => { if (e.key === "Enter") $("replaceNow").click(); });
});
