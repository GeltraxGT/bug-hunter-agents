"use strict";
/* Bug Hunter Agents — in-browser simulation, seeded bugs, toy targets.
   Deterministic: same seed -> same swarm, same findings, same bounties.
   Mirrors the Python hunters at toy scale; no real code runs here. */

var COLS = 12, ROWS = 8;

var HUNTERS = [
  { id: "boundary", label: "Boundary", letter: "B", start: [1, 1],
    blurb: "probing edge values (empty, zero, max, off-by-one)" },
  { id: "mutation", label: "Mutation", letter: "M", start: [10, 2],
    blurb: "flipping corpus fields and bytes" },
  { id: "stateful", label: "Stateful", letter: "S", start: [5, 6],
    blurb: "playing put/get/evict operation sequences" }
];

/* Seeded bug catalogue: signature, toy target, hunter whose strategy
   reaches it, grid cell, and minimisation stages (original -> minimal). */
var BUGS = [
  { sig: "interval-merge/touching-intervals-not-merged", target: "interval merge",
    hunter: "boundary", cell: [2, 1], bounty: 100,
    stages: ["[[1,3],[3,5],[7,9],[12,14]]", "[[1,3],[3,5],[7,9]]", "[[1,3],[3,5]]"] },
  { sig: "csv-parse/quoted-comma-split", target: "CSV parsing",
    hunter: "mutation", cell: [9, 2], bounty: 100,
    stages: ['name,"a,b",city,zip', '"a,b",city', '"a,b"'] },
  { sig: "lru-cache/evicts-most-recent", target: "LRU cache (stateful)",
    hunter: "stateful", cell: [5, 5], bounty: 150,
    stages: ["put a, put b, get a, put c, get a, put d", "put a, put b, get a, put c", "put a, get a, put b, put c"] },
  { sig: "date-arith/leap-day-rollover", target: "date arithmetic",
    hunter: "boundary", cell: [3, 6], bounty: 100,
    stages: ["2024-02-27 + 3 days", "2024-02-28 + 2 days", "2024-02-29 + 1 day"] },
  { sig: "rle-codec/run-over-9-truncated", target: "run-length codec",
    hunter: "boundary", cell: [10, 6], bounty: 100,
    stages: ["aaaaaaaaaaaa bbbb c", "aaaaaaaaaaaa", "aaaaaaaaaa"] },
  { sig: "csv-parse/trailing-empty-field-dropped", target: "CSV parsing",
    hunter: "mutation", cell: [7, 1], bounty: 100,
    stages: ["a,b,c,d,", "a,b,", "a,"] },
  { sig: "lru-cache/update-keeps-stale-order", target: "LRU cache (stateful)",
    hunter: "stateful", cell: [4, 3], bounty: 150,
    stages: ["put a, put b, put a=2, put c, get a", "put a, put b, put a=2, put c", "put a, put a=2, put b, put c"] },
  { sig: "interval-merge/empty-input-crash", target: "interval merge",
    hunter: "boundary", cell: [1, 4], bounty: 100,
    stages: ["[ ] with padding rows", "[ ]", "[]"] }
];

/* mulberry32: small deterministic PRNG, seeded per hunt. */
function rng32(seed) {
  var a = seed >>> 0;
  return function () {
    a = (a + 0x6d2b79f5) >>> 0;
    var t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

var reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
var els = {};
["loading","grid","status","btn-play","btn-step","btn-reset","seed","speed",
 "stat-found","stat-exec","stat-bounty","stat-tick","board-body","findings",
 "findings-empty","shrink-status","shrink-input","shrink-stage","shrink-size"
].forEach(function (id) { els[id] = document.getElementById(id); });

var state = null;
var timer = null;

function buildPlan(seed) {
  /* Discovery schedule derived from the seed: order shuffled by rng,
     ticks spaced so the swarm visibly works between finds. A duplicate
     of the first bug is scheduled late to show novelty decay. */
  var rng = rng32(seed);
  var order = BUGS.map(function (_, i) { return i; });
  for (var i = order.length - 1; i > 0; i--) {
    var j = Math.floor(rng() * (i + 1));
    var tmp = order[i]; order[i] = order[j]; order[j] = tmp;
  }
  var plan = [], tick = 5;
  order.forEach(function (bugIdx) {
    tick += 4 + Math.floor(rng() * 5);
    plan.push({ tick: tick, bug: BUGS[bugIdx], duplicate: false });
  });
  plan.push({ tick: tick + 8, bug: BUGS[order[0]], duplicate: true });
  return { plan: plan, moveRng: rng };
}

function reset() {
  stop();
  var seed = parseInt(els.seed.value, 10);
  if (!isFinite(seed) || seed < 0) { seed = 42; els.seed.value = "42"; }
  var built = buildPlan(seed);
  state = {
    seed: seed, tick: 0, executions: 0, credits: 0,
    plan: built.plan, rng: built.moveRng, planIdx: 0,
    hunters: HUNTERS.map(function (h) {
      return { id: h.id, label: h.label, letter: h.letter, blurb: h.blurb,
               x: h.start[0], y: h.start[1],
               finds: 0, unique: 0, credits: 0, executions: 0 };
    }),
    foundSigs: {}, probed: {}, bugCells: {},
    shrink: null, finished: false
  };
  els.findings.innerHTML = "";
  els["findings-empty"].hidden = false;
  setShrink(null);
  renderGrid(); renderBoard(); renderStats();
  setStatus("Ready — seed " + seed + ". Press Play hunt, or Step once to advance one tick.");
  els["btn-play"].textContent = "▶ Play hunt";
  els["btn-play"].setAttribute("aria-pressed", "false");
}

function setStatus(text) { els.status.textContent = text; }

function hunterById(id) {
  return state.hunters.filter(function (h) { return h.id === id; })[0];
}

function nextEventFor(hunterId) {
  for (var i = state.planIdx; i < state.plan.length; i++) {
    if (state.plan[i].bug.hunter === hunterId) return state.plan[i];
  }
  return null;
}

function moveHunter(h) {
  var ev = nextEventFor(h.id);
  var steer = ev && (ev.tick - state.tick) <= 3;
  if (steer) {
    var tx = ev.bug.cell[0], ty = ev.bug.cell[1];
    if (h.x !== tx) h.x += Math.sign(tx - h.x);
    else if (h.y !== ty) h.y += Math.sign(ty - h.y);
  } else {
    var dx = Math.floor(state.rng() * 3) - 1;
    var dy = Math.floor(state.rng() * 3) - 1;
    h.x = Math.min(COLS - 1, Math.max(0, h.x + dx));
    h.y = Math.min(ROWS - 1, Math.max(0, h.y + dy));
  }
  state.probed[h.x + "," + h.y] = true;
}

function step() {
  if (!state || state.finished) return;
  state.tick += 1;
  state.hunters.forEach(function (h) {
    moveHunter(h);
    /* Toy execution cost per tick, by strategy. */
    var cost = h.id === "stateful" ? 14 : h.id === "mutation" ? 11 : 7;
    h.executions += cost; state.executions += cost;
  });

  var ev = state.plan[state.planIdx];
  if (ev && state.tick >= ev.tick) {
    state.planIdx += 1;
    awardFinding(ev);
  } else if (state.shrink && state.shrink.stage < 2) {
    advanceShrink();
  } else {
    var h = state.hunters[state.tick % state.hunters.length];
    setStatus("Tick " + state.tick + ": " + h.label + " hunter is " + h.blurb +
      ". " + Object.keys(state.foundSigs).length + " of " + BUGS.length +
      " signatures found so far.");
  }

  if (state.planIdx >= state.plan.length &&
      (!state.shrink || state.shrink.stage >= 2)) {
    state.finished = true;
    stop();
    els["btn-play"].textContent = "▶ Play hunt";
    els["btn-play"].setAttribute("aria-pressed", "false");
    setStatus("Hunt complete: " + Object.keys(state.foundSigs).length + " of " +
      BUGS.length + " seeded signatures found in " + state.executions +
      " executions, " + state.credits + " credits paid. Reset to replay, or change the seed.");
  }
  renderGrid(); renderBoard(); renderStats();
}

function awardFinding(ev) {
  var bug = ev.bug, h = hunterById(bug.hunter);
  h.x = bug.cell[0]; h.y = bug.cell[1];
  var seen = state.foundSigs[bug.sig] || 0;
  var novelty = 1 / (1 + seen);               /* duplicates decay */
  var bounty = Math.round(bug.bounty * novelty);
  state.foundSigs[bug.sig] = seen + 1;
  state.bugCells[bug.cell[0] + "," + bug.cell[1]] = bug.sig;
  h.finds += 1; if (seen === 0) h.unique += 1;
  h.credits += bounty; state.credits += bounty;

  els["findings-empty"].hidden = true;
  var li = document.createElement("li");
  li.className = "finding " + bug.hunter + (reducedMotion.matches ? "" : " pop");
  li.innerHTML =
    '<span class="sig"></span><br>' +
    '<span class="meta"></span><br>' +
    'minimal case: <code></code>';
  li.querySelector(".sig").textContent = bug.sig;
  li.querySelector(".meta").textContent =
    h.label + " hunter · " + bug.target + " · " +
    (seen === 0 ? "novel signature" : "duplicate sighting, novelty decayed") +
    " · bounty ";
  var b = document.createElement("span");
  b.className = "bounty"; b.textContent = "+" + bounty + " credits";
  li.querySelector(".meta").appendChild(b);
  li.querySelector("code").textContent = bug.stages[bug.stages.length - 1];
  els.findings.prepend(li);

  setStatus(h.label + " hunter found " + bug.sig + " in " + bug.target +
    " — " + (seen === 0 ? "novel" : "duplicate") + ", bounty " + bounty +
    " credits. Minimising the failing input now.");
  setShrink({ bug: bug, stage: 0 });
  if (reducedMotion.matches) { advanceShrink(); advanceShrink(); }
}

function setShrink(shrink) {
  state.shrink = shrink;
  if (!shrink) {
    els["shrink-status"].textContent =
      "No finding yet — when a hunter scores, its input shrinks here to the minimal failing case.";
    els["shrink-input"].textContent = "—";
    els["shrink-input"].style.width = "100%";
    els["shrink-stage"].textContent = "Stage: idle";
    els["shrink-size"].textContent = "size: —";
    return;
  }
  renderShrink();
}

function advanceShrink() {
  if (!state.shrink || state.shrink.stage >= 2) return;
  state.shrink.stage += 1;
  renderShrink();
  if (state.shrink.stage >= 2) {
    setStatus("Minimised: " + state.shrink.bug.sig + " still fails on " +
      state.shrink.bug.stages[2] + " — the minimal case is kept with the finding.");
  }
}

function renderShrink() {
  var s = state.shrink, bug = s.bug;
  var names = ["original failing input", "chunk removal", "minimal failing case"];
  var widths = ["100%", "68%", "42%"];
  els["shrink-status"].textContent =
    "Shrinking " + bug.sig + " (" + bug.target + ") while preserving the failure signature.";
  els["shrink-input"].textContent = bug.stages[s.stage];
  els["shrink-input"].style.width = widths[s.stage];
  els["shrink-input"].classList.toggle("shrinking", s.stage < 2);
  els["shrink-stage"].textContent = "Stage " + (s.stage + 1) + " of 3: " + names[s.stage];
  els["shrink-size"].textContent = "size: " + bug.stages[s.stage].length +
    " chars (from " + bug.stages[0].length + ")";
}

function renderGrid() {
  var html = "";
  for (var y = 0; y < ROWS; y++) {
    for (var x = 0; x < COLS; x++) {
      var key = x + "," + y;
      var cls = "cell" + (state.probed[key] ? " probed" : "") +
                (state.bugCells[key] ? " bug" : "");
      var label = state.bugCells[key] ? "BUG" : String(y * COLS + x + 1);
      var tokens = state.hunters.filter(function (h) { return h.x === x && h.y === y; })
        .map(function (h) {
          return '<span class="token hunter-' + h.id + '" title="' + h.label + ' hunter">' +
                 h.letter + "</span>";
        }).join("");
      html += '<div class="' + cls + '">' + label + tokens + "</div>";
    }
  }
  els.grid.innerHTML = html;
}

function renderBoard() {
  var rows = state.hunters.slice().sort(function (a, b) {
    return b.credits - a.credits || b.unique - a.unique;
  });
  els["board-body"].innerHTML = rows.map(function (h, i) {
    return "<tr><td><span class=\"rank\">#" + (i + 1) + "</span> " +
      '<span class="badge hunter-' + h.id + '" aria-hidden="true">' + h.letter + "</span> " +
      h.label + "</td><td>" + h.finds + "</td><td>" + h.unique +
      "</td><td>" + h.credits + "</td></tr>";
  }).join("");
}

function renderStats() {
  els["stat-found"].textContent =
    Object.keys(state.foundSigs).length + " / " + BUGS.length;
  els["stat-exec"].textContent = String(state.executions);
  els["stat-bounty"].textContent = String(state.credits);
  els["stat-tick"].textContent = String(state.tick);
}

function intervalMs() { return 650 / parseFloat(els.speed.value || "1"); }
function play() {
  if (state.finished) reset();
  stop();
  timer = window.setInterval(step, intervalMs());
  els["btn-play"].textContent = "❚❚ Pause";
  els["btn-play"].setAttribute("aria-pressed", "true");
  setStatus("Hunt running at " + els.speed.value + "× speed, seed " + state.seed + ".");
}
function stop() {
  if (timer !== null) { window.clearInterval(timer); timer = null; }
}

els["btn-play"].addEventListener("click", function () {
  if (timer !== null) {
    stop();
    els["btn-play"].textContent = "▶ Play hunt";
    els["btn-play"].setAttribute("aria-pressed", "false");
    setStatus("Paused at tick " + state.tick + ". Step once, or Play to resume.");
  } else { play(); }
});
els["btn-step"].addEventListener("click", function () {
  stop();
  els["btn-play"].textContent = "▶ Play hunt";
  els["btn-play"].setAttribute("aria-pressed", "false");
  step();
});
els["btn-reset"].addEventListener("click", reset);
els.seed.addEventListener("change", reset);
els.speed.addEventListener("change", function () { if (timer !== null) play(); });

/* Keyboard: native buttons/inputs are tabbable; add [space] handled by
   buttons natively, plus "s" step / "r" reset when not typing. */
document.addEventListener("keydown", function (e) {
  var tag = (e.target && e.target.tagName) || "";
  if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
  if (e.key === "s" || e.key === "S") { els["btn-step"].click(); }
  if (e.key === "r" || e.key === "R") { reset(); }
});

reset();
/* Loading state first, then reveal (instant under reduced motion). */
window.setTimeout(function () {
  els.loading.classList.add("done");
  window.setTimeout(function () { els.loading.remove(); }, reducedMotion.matches ? 0 : 300);
}, reducedMotion.matches ? 0 : 450);
