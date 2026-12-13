// Unit tests for the replacement logic in content.js, run with plain node (no DOM needed).
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "content.js"), "utf8");
const sandbox = {
  chrome: {
    storage: { sync: { get: (d, cb) => cb({}) }, onChanged: { addListener() {} } },
    runtime: { onMessage: { addListener() {} } }
  },
  document: { documentElement: null, body: null },
  MutationObserver: class { observe() {} takeRecords() { return []; } },
  setTimeout, console
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(src, sandbox);
const { buildMatcher, replaceText, escapeRegExp, preserveCaseStyle, normalize } = sandbox.__wordReplace;

let pass = 0, fail = 0;
function check(name, actual, expected) {
  const a = JSON.stringify(actual), e = JSON.stringify(expected);
  if (a === e) { pass++; console.log("PASS", name); }
  else { fail++; console.log("FAIL", name, "\n  got:     ", a, "\n  expected:", e); }
}
// pairs: array of [find, replace]; returns { text, counts } (counts only for active rows as object row->n)
function run(text, pairs, opts = {}) {
  const s = normalize({ pairs: pairs.map(([find, replace]) => ({ find, replace })), ...opts });
  const r = replaceText(text, buildMatcher(s), s);
  return r;
}
const active = (counts, pairs) => counts.map((c, i) => [i, c]).filter(([i]) => pairs[i] && pairs[i][0].trim() !== "");

// ---- single pair (old behavior) ----
const sample = "The cat sat on the Cat mat. category concatenate CAT! a.b aXb price $5 (x) c++";
check("defaults: whole word, case-insensitive, case kept", run(sample, [["cat", "dog"]]).text,
  "The dog sat on the Dog mat. category concatenate DOG! a.b aXb price $5 (x) c++");
check("case-sensitive", run(sample, [["cat", "dog"]], { caseSensitive: true }).text,
  "The dog sat on the Cat mat. category concatenate CAT! a.b aXb price $5 (x) c++");
check("substring (whole word off)", run(sample, [["cat", "dog"]], { wholeWord: false }).text,
  "The dog sat on the Dog mat. dogegory condogenate DOG! a.b aXb price $5 (x) c++");
check("regex special chars escaped", run(sample, [["a.b", "Z"]], { wholeWord: false }).text,
  "The cat sat on the Cat mat. category concatenate CAT! z aXb price $5 (x) c++");
check("dollar sign in find", run(sample, [["$5", "cheap"]]).text,
  "The cat sat on the Cat mat. category concatenate CAT! a.b aXb price cheap (x) c++");
check("find ending in symbol", run(sample, [["c++", "rust"]]).text,
  "The cat sat on the Cat mat. category concatenate CAT! a.b aXb price $5 (x) rust");
check("parens in find", run(sample, [["(x)", "y"]], { wholeWord: false }).text,
  "The cat sat on the Cat mat. category concatenate CAT! a.b aXb price $5 y c++");
check("replacement with $ kept literal", run("cat", [["cat", "$& $1 $$"]]).text, "$& $1 $$");
check("empty find = no change", run(sample, [["", "dog"]]).text, sample);
check("empty replacement deletes word", run("a cat b", [["cat", ""]]).text, "a  b");
check("phrase", run("hello brave new world, brave", [["brave new", "old"]]).text, "hello old world, brave");
check("unicode whole word", run("café cafés Café", [["café", "tea"]]).text, "tea cafés Tea");
check("escapeRegExp", escapeRegExp("a.b*c?"), "a\\.b\\*c\\?");
check("no cascading when replacement contains find", run("cat", [["cat", "catcat"]]).text, "catcat");

// ---- case-style preservation ----
const pcs = [
  ["cat", "dog", "dog"], ["Cat", "dog", "Dog"], ["CAT", "dog", "DOG"],
  ["cat", "Big Dog", "big dog"], ["Cat", "big dog", "Big Dog"], ["CAT", "big dog", "BIG DOG"],
  ["CAT", "DoG", "DOG"], ["cat", "DoG", "dog"],
  ["cAt", "dog", "dog"], ["CaT", "dog", "dog"], ["cAT", "dog", "dog"],
  ["New York", "los angeles", "Los Angeles"], ["NEW YORK", "los angeles", "LOS ANGELES"],
  ["$5", "cheap", "cheap"], ["123", "abc", "abc"], ["Cat", "", ""],
  ["A", "dog", "Dog"]
];
for (const [mch, r, e] of pcs) check("preserveCaseStyle(" + JSON.stringify(mch) + ", " + JSON.stringify(r) + ")", preserveCaseStyle(mch, r), e);
const cs = "the cat, The Cat, the Cat, CAT and cAt.";
check("page text: default preserves case", run(cs, [["cat", "dog"]]).text, "the dog, The Dog, the Dog, DOG and dog.");
check("page text: preserveCase off uses typed text", run(cs, [["cat", "Dog"]], { preserveCase: false }).text, "the Dog, The Dog, the Dog, Dog and Dog.");
check("page text: case-sensitive + preserve", run("Cat cat", [["Cat", "puppy"]], { caseSensitive: true }).text, "Puppy cat");

// ---- multiple pairs ----
let r = run("cat dog bird", [["cat", "dog"], ["dog", "cat"]]);
check("chained swap cat<->dog", r.text, "dog cat bird");
check("chained swap counts", active(r.counts, [["cat"], ["dog"]]), [[0, 1], [1, 1]]);

r = run("Cats chase dogs. DOG barks at a cat.", [["cat", "dog"], ["dog", "cat"]]);
check("swap keeps case style (whole word: Cats and dogs untouched)", r.text, "Cats chase dogs. CAT barks at a dog.");

r = run("a b c d e f g h i", [["a","1"],["b","2"],["","x"],["c","3"],["d","4"],["e","5"],["  ","y"],["f","6"],["g","7"]]);
check("8 pairs, blank and whitespace-only rows skipped, extra pairs beyond 8 ignored", r.text, "1 2 3 4 5 6 g h i");
check("8 pairs counts", r.counts, [1, 1, 0, 1, 1, 1, 0, 1]);

r = run("red green blue", [["red", "blue"], ["blue", "red"], ["green", ""]]);
check("three pairs incl. deletion", r.text, "blue  red");

r = run("cat cats catfish", [["cat", "dog"], ["cats", "dogs"]]);
check("longest find first (whole word)", r.text, "dog dogs catfish");
r = run("cat cats", [["cat", "dog"], ["cats", "dogs"]], { wholeWord: false });
check("longest find first (substring mode)", r.text, "dog dogs");

r = run("one two", [["one", "two"], ["two", "three"]]);
check("output of one pair not re-matched by later pair", r.text, "two three");

r = run("x", [["", "a"], ["", "b"]]);
check("all blank = unchanged", r.text, "x");
check("all blank = no matcher", buildMatcher(normalize({ pairs: [] })), null);

r = run("Hello world", [["hello", "hi"], ["world", "earth"]]);
check("multi-pair counts per row", r.counts.slice(0, 2), [1, 1]);

// ---- migration / normalize ----
let n = normalize({ find: "cat", replace: "dog", wholeWord: false });
check("migrate old single pair into row 1", [n.pairs[0], n.pairs.length, n.wholeWord], [{ find: "cat", replace: "dog" }, 8, false]);
n = normalize({ pairs: [{ find: "a", replace: "b" }] });
check("normalize pads to 8 rows", n.pairs.length === 8 && n.pairs[7].find === "", true);
n = normalize({});
check("normalize empty storage", n.pairs.every(p => p.find === ""), true);

console.log("\n" + pass + " passed, " + fail + " failed");
process.exit(fail ? 1 : 0);
