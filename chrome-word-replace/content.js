// Word Replace - content script.
// Replaces every occurrence of up to 8 "find" words with their "replace" words in the page's text,
// keeping each match's letter case (and never touching the page's markup or styling).
// All pairs are applied in ONE pass over each text node, so one pair's output is never
// re-matched by another pair (e.g. cat->dog plus dog->cat swaps correctly).
(() => {
  "use strict";

  const ROWS = 8;
  const DEFAULTS = { caseSensitive: false, wholeWord: true, preserveCase: true };
  const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "TEXTAREA", "NOSCRIPT", "INPUT", "SELECT", "OPTION"]);

  // node -> { original, written }  (written = last value we set, to detect our own edits)
  const originals = new WeakMap();
  let settings = { ...DEFAULTS, pairs: emptyPairs() };
  let matcher = null;          // { regex, byGroup: { g0: pairIndex, ... } } or null when nothing active
  let observer = null;
  let timer = null;
  let pending = new Set();
  let lastCounts = new Array(ROWS).fill(null);

  function emptyPairs() {
    return Array.from({ length: ROWS }, () => ({ find: "", replace: "" }));
  }

  // Accepts the new format ({ pairs: [...] }) and the old single-pair format ({ find, replace }).
  function normalize(raw) {
    const s = { ...DEFAULTS };
    raw = raw || {};
    s.caseSensitive = !!raw.caseSensitive;
    s.wholeWord = raw.wholeWord !== false;
    s.preserveCase = raw.preserveCase !== false;
    let pairs = Array.isArray(raw.pairs) ? raw.pairs : null;
    if (!pairs && (typeof raw.find === "string" || typeof raw.replace === "string")) {
      pairs = [{ find: raw.find || "", replace: raw.replace ?? "" }]; // migrate old format into row 1
    }
    pairs = pairs || [];
    s.pairs = emptyPairs().map((p, i) => {
      const q = pairs[i] || {};
      return { find: String(q.find ?? ""), replace: String(q.replace ?? "") };
    });
    return s;
  }

  function escapeRegExp(s) {
    return s.replace(/[.*+?^$()|[\]{}\\]/g, "\\$&");
  }

  function alternative(find, wholeWord, groupName) {
    let src = escapeRegExp(find);
    if (wholeWord) {
      // Unicode-aware "whole word": no letter/number/underscore on either side.
      const left = /^[\p{L}\p{N}_]/u.test(find) ? "(?<![\\p{L}\\p{N}_])" : "";
      const right = /[\p{L}\p{N}_]$/u.test(find) ? "(?![\\p{L}\\p{N}_])" : "";
      src = left + src + right;
    }
    return "(?<" + groupName + ">" + src + ")";
  }

  // Builds one combined regex. Blank Find rows are skipped. Longest Find first, so that when
  // one Find is a prefix of another ("cat" / "cats") the longer one wins; ties keep row order.
  function buildMatcher(s) {
    const active = [];
    s.pairs.forEach((p, i) => { if (p.find.trim() !== "") active.push({ ...p, row: i }); });
    if (!active.length) return null;
    active.sort((a, b) => b.find.length - a.find.length || a.row - b.row);
    const byGroup = {};
    const parts = active.map((p, k) => {
      const g = "g" + k;
      byGroup[g] = p.row;
      return alternative(p.find, s.wholeWord, g);
    });
    const src = parts.join("|");
    let regex;
    try {
      regex = new RegExp(src, "gu" + (s.caseSensitive ? "" : "i"));
    } catch (e) {
      regex = new RegExp(src, "g" + (s.caseSensitive ? "" : "i"));
    }
    return { regex, byGroup };
  }

  // Make "replacement" follow the case pattern of the matched text:
  //   ALL CAPS match  -> replacement in ALL CAPS
  //   Title Case      -> each word of the replacement capitalized
  //   all lowercase   -> replacement in lowercase
  //   anything else (mixed case, no letters) -> replacement exactly as typed
  function preserveCaseStyle(matched, replacement) {
    const letters = matched.match(/\p{L}/gu);
    if (!letters || !letters.length || !replacement) return replacement;
    const all = letters.join("");
    const hasCase = all.toUpperCase() !== all.toLowerCase();
    if (!hasCase) return replacement;
    if (letters.length > 1 && all === all.toUpperCase()) return replacement.toUpperCase();
    if (all === all.toLowerCase()) return replacement.toLowerCase();
    const words = matched.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
    const isTitle = words.length > 0 && words.every(w => {
      const ls = w.match(/\p{L}/gu) || [];
      if (!ls.length) return true;
      const rest = ls.slice(1).join("");
      return ls[0] === ls[0].toUpperCase() && rest === rest.toLowerCase();
    });
    if (isTitle) {
      return replacement.toLowerCase().replace(/(^|[^\p{L}\p{N}])(\p{L})/gu, (mm, sep, ch) => sep + ch.toUpperCase());
    }
    return replacement;
  }

  // Single pass. Returns { text, counts } where counts[row] = occurrences replaced by that row.
  function replaceText(text, mt, s) {
    const counts = new Array(ROWS).fill(0);
    if (!mt) return { text, counts };
    mt.regex.lastIndex = 0;
    const out = text.replace(mt.regex, (...args) => {
      const match = args[0];
      const groups = args[args.length - 1] || {};
      let row = -1;
      for (const g in mt.byGroup) {
        if (groups[g] !== undefined) { row = mt.byGroup[g]; break; }
      }
      if (row < 0) return match;
      counts[row]++;
      const replacement = s.pairs[row].replace;
      // returned as a string from a function, so "$" sequences are literal
      return s.preserveCase !== false ? preserveCaseStyle(match, replacement) : replacement;
    });
    return { text: out, counts };
  }

  function isSkipped(node) {
    let el = node.parentElement;
    while (el) {
      if (SKIP_TAGS.has(el.tagName.toUpperCase())) return true;
      if (el.isContentEditable) return true;
      const ce = el.getAttribute && el.getAttribute("contenteditable");
      if (ce !== null && ce !== undefined && ce.toLowerCase() !== "false") return true;
      el = el.parentElement;
    }
    return false;
  }

  // Only node.nodeValue is ever changed. Returns per-row occurrence counts for this node.
  function processNode(node) {
    const current = node.nodeValue;
    let rec = originals.get(node);
    if (!rec || current !== rec.written) {
      // first time seen, or the page itself changed the text: treat current as original
      rec = { original: current, written: current };
      originals.set(node, rec);
    }
    let next = rec.original;
    let counts = null;
    if (matcher) {
      const r = replaceText(rec.original, matcher, settings);
      next = r.text; counts = r.counts;
    }
    if (next !== current) node.nodeValue = next;
    rec.written = next;
    return counts;
  }

  function processTree(root, tally) {
    if (!root) return;
    const add = (c) => { if (c && tally) for (let i = 0; i < ROWS; i++) tally[i] += c[i]; };
    if (root.nodeType === Node.TEXT_NODE) {
      if (!isSkipped(root)) add(processNode(root));
      return;
    }
    if (root.nodeType !== Node.ELEMENT_NODE && root.nodeType !== Node.DOCUMENT_NODE &&
        root.nodeType !== Node.DOCUMENT_FRAGMENT_NODE) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(n) {
        return isSkipped(n) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
      }
    });
    const nodes = [];
    let n;
    while ((n = walker.nextNode())) nodes.push(n);
    for (const t of nodes) add(processNode(t));
  }

  // Applies current settings to the whole page and refreshes lastCounts.
  function applyAll() {
    const tally = new Array(ROWS).fill(0);
    processTree(document.body || document.documentElement, tally);
    if (observer) observer.takeRecords(); // drop records caused by our own edits
    lastCounts = settings.pairs.map((p, i) => (p.find.trim() === "" ? null : tally[i]));
    return lastCounts;
  }

  function flushPending() {
    const roots = pending;
    pending = new Set();
    for (const r of roots) {
      if (r.isConnected !== false) processTree(r, null);
    }
    if (observer) observer.takeRecords();
  }

  function schedule() {
    if (timer) return;
    timer = setTimeout(() => { timer = null; flushPending(); }, 150);
  }

  function onMutations(records) {
    for (const rec of records) {
      if (rec.type === "characterData") pending.add(rec.target);
      else if (rec.type === "childList") for (const n of rec.addedNodes) pending.add(n);
    }
    if (pending.size) schedule();
  }

  function startObserver() {
    if (observer || !document.documentElement) return;
    observer = new MutationObserver(onMutations);
    observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true });
  }

  function setSettings(raw) {
    settings = normalize(raw);
    matcher = buildMatcher(settings);
    return applyAll();
  }

  function load(done) {
    chrome.storage.sync.get(null, (items) => {
      const counts = setSettings(chrome.runtime.lastError ? {} : items);
      if (done) done(counts);
    });
  }

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "sync" || area === "local") load();
  });

  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (!msg) return;
    if (msg.type === "wordReplaceNow") {
      // re-read settings, apply now, report per-row counts
      load((counts) => sendResponse({ counts, pairs: settings.pairs }));
      return true;
    }
    if (msg.type === "wordReplaceCounts") {
      // count current state (re-applying from originals is idempotent)
      sendResponse({ counts: applyAll(), pairs: settings.pairs });
    }
  });

  startObserver();
  load();

  // Exposed for testing only (harmless in the page).
  globalThis.__wordReplace = { escapeRegExp, buildMatcher, replaceText, preserveCaseStyle, normalize, ROWS };
})();
