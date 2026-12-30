/** Read-only search for phrases which the retained answer did not cite.
 * Prefer five adjacent letters/digits. Weaker clues require multiple distinct
 * two-character matches containing Han. Never elide punctuation
 * or glue the end of one utterance to the beginning of the next.
 */
const lexical = /[\p{L}\p{N}]/u;
function windows(text, visit, points = Array.from(text)) {
  let run = 0;
  for (let i = 0; i < points.length; i++) {
    run = lexical.test(points[i]) ? run + 1 : 0;
    if (run < 5) continue;
    const start = i - 4;
    const key = points.slice(start, i + 1).join("");
    if (!/\p{L}/u.test(key) || /(?:发言人|提问|参会者)[A-Z]/iu.test(key))
      continue;
    visit(key, start);
  }
  return points;
}

function overlap(text, needles, answer) {
  const matched = new Set();
  let start = -1,
    end = -1,
    first = -1,
    last = -1;
  const points = Array.from(text);
  windows(
    text,
    (key, i) => {
      if (!needles.has(key)) return;
      matched.add(key);
      if (last < 0 || i !== last + 1) first = i;
      last = i;
      if (end - start < 24 && i + 5 - first > end - start) {
        const value = points.slice(first, i + 5).join("");
        if (answer.includes(value)) {
          start = first;
          end = i + 5;
        } else first = i;
      }
    },
    points,
  );
  if (!matched.size) return null;
  return { start, end, weight: matched.size, points };
}

// Ignore synthetic role tags. A word split by punctuation cannot count twice.
function pairs(points, visit) {
  let last = "";
  for (let i = 0; i < points.length; i++) {
    const ch = points[i];
    if (!lexical.test(ch)) {
      last = "";
      continue;
    }
    const key = last + ch;
    if (last && /\p{Script=Han}/u.test(key)) {
      const local = points.slice(Math.max(0, i - 3), i + 4).join("");
      if (!/(?:发言人|提问|参会者)[A-Z]/iu.test(local)) visit(key, i - 1);
    }
    last = ch;
  }
}

function nearby(turn, next, cited, unused) {
  const named = (t) =>
    typeof t?.speaker === "string" && t.speaker.trim().length > 0;
  const question =
    named(turn) &&
    named(next) &&
    cited.includes(next) &&
    turn.speaker !== next.speaker &&
    /[？?]/u.test(turn.text);
  const same = named(turn) && cited.some((ref) => ref.speaker === turn.speaker);
  const needed = question ? 2 : same ? 3 : 5;
  if (unused.size < needed) return null;
  const points = Array.from(turn.text);
  const shared = new Map();
  pairs(points, (k, index) => {
    if (unused.has(k) && !shared.has(k)) shared.set(k, index);
  });
  if (shared.size < needed) return null;
  const [start] = shared.values();
  const kind = question ? "上一问" : same ? "同名发言" : "其他发言";
  return {
    start,
    end: start + 2,
    weight: shared.size,
    points,
    kind,
    pieces: Array.from(shared.keys()).slice(0, 5),
  };
}

export async function searchOtherTurns(
  answer,
  cited,
  turns,
  current,
  pause,
  withContext = true,
) {
  if (
    !current() ||
    typeof answer !== "string" ||
    Array.from(answer).length > 800 ||
    !Array.isArray(cited) ||
    !cited.length ||
    cited.length > 5 ||
    !Array.isArray(turns)
  )
    return null;
  const ids = new Set(cited.map((t) => t.id));
  const file = cited[0].part;
  if (
    ids.size !== cited.length ||
    !Number.isInteger(file) ||
    file < 0 ||
    cited.some(
      (t) =>
        !turns.includes(t) ||
        t.part !== file ||
        typeof t.text !== "string" ||
        Array.from(t.text).length > 1000,
    )
  )
    return null;
  const needles = new Set();
  windows(answer, (k) => needles.add(k));
  for (const ref of cited) windows(ref.text, (k) => needles.delete(k));
  const unused = new Set();
  if (withContext) {
    pairs(Array.from(answer), (k) => unused.add(k));
    for (const ref of cited)
      pairs(Array.from(ref.text), (k) => unused.delete(k));
  }
  const matches = [];
  let total = 0,
    skipped = 0,
    processed = 0;
  if (needles.size || unused.size >= 2) {
    for (const [i, turn] of turns.entries()) {
      if (turn.part !== file || ids.has(turn.id)) continue;
      if (
        typeof turn.text !== "string" ||
        turn.text.length > 2000 ||
        Array.from(turn.text).length > 1000
      ) {
        skipped++;
        continue;
      }
      const hit =
        (needles.size && overlap(turn.text, needles, answer)) ||
        nearby(turn, turns[i + 1], cited, unused);
      if (hit) {
        total++;
        matches.push({ turn, ...hit });
        // Stable ties remain in the order of the actual meeting.
        matches.sort(
          (a, b) => Number(!!a.kind) - Number(!!b.kind) || b.weight - a.weight,
        );
        if (matches.length > 3) matches.pop();
      }
      processed += turn.text.length + 25;
      if (processed >= 17500) {
        processed = 0;
        await pause();
        if (!current()) return null;
      }
    }
  }
  return current()
    ? { matches, total, skipped, unmatched: needles.size }
    : null;
}
