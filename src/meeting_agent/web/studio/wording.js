/** Bounded literal alignment for review only. Indices are Unicode code points. */
const content = /[\p{L}\p{N}+%‰−-]/u;
function letters(chars) {
  const result = [];
  for (let i = 0; i < chars.length; i++) {
    const letter = chars[i].normalize("NFKC").toLowerCase();
    if (content.test(letter)) result.push([i, letter]);
  }
  return result;
}

function segments(chars, tokens, kept) {
  const changed = new Set(
    tokens.filter((_, i) => !kept.has(i)).map(([index]) => index),
  );
  const rows = [];
  for (const [i, char] of chars.entries()) {
    const mark = changed.has(i);
    if (!rows.length || rows.at(-1).mark !== mark)
      rows.push({ mark, text: "" });
    rows.at(-1).text += char;
  }
  return rows;
}

export function wordingChanges(source, draft) {
  if (!source || !draft || source.length > 1200 || draft.length > 1600)
    return null;
  const oldChars = Array.from(source);
  const newChars = Array.from(draft);
  if (oldChars.length > 600 || newChars.length > 800) return null;
  const a = letters(oldChars),
    b = letters(newChars);
  if (!a.length || !b.length) return null;
  const width = b.length + 1;
  const table = new Uint16Array((a.length + 1) * width);
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      const index = i * width + j;
      table[index] =
        a[i][1] === b[j][1]
          ? 1 + table[index + width + 1]
          : Math.max(table[index + 1], table[index + width]);
    }
  }
  if (table[0] === a.length && table[0] === b.length) return null;
  let i = 0,
    j = 0;
  const keptA = new Set(),
    keptB = new Set();
  while (i < a.length && j < b.length) {
    if (a[i][1] === b[j][1]) {
      keptA.add(i++);
      keptB.add(j++);
    } else if (table[(i + 1) * width + j] >= table[i * width + j + 1]) i++;
    else j++;
  }
  return {
    original: segments(oldChars, a, keptA),
    revised: segments(newChars, b, keptB),
  };
}

// A locator for retained multi-source answers. No score, token remapping,
// inferred attribution, or new citation. Compare original code points only.
function longestPassage(source, fragment) {
  const width = fragment.length;
  const suffixes = new Uint16Array(width + 1);
  let end = 0,
    size = 3,
    lastLetter = -1;
  for (let i = 0; i < source.length; i++) {
    const ch = source[i];
    if (/\p{L}/u.test(ch)) lastLetter = i;
    if (!content.test(ch)) {
      suffixes.fill(0);
      continue;
    }
    // Backwards to retain the suffix ending on the preceding source letter.
    for (let j = width; j > 0; j--) {
      const n = fragment[j - 1] === ch ? suffixes[j - 1] + 1 : 0;
      suffixes[j] = n;
      if (n > size && lastLetter > i - n) {
        size = n;
        end = i + 1;
      }
    }
  }
  if (!end) return null;
  const excerpt = source.slice(end - size, end).join("");
  if (/^(?:发言人|提问人|参会者|发言方)[A-Za-z]$/.test(excerpt)) return null;
  return { start: end - size, end, excerpt };
}

export function phraseMatches(text, originals) {
  if (
    typeof text !== "string" ||
    text.length > 1600 ||
    Array.from(text).length > 800 ||
    !Array.isArray(originals) ||
    originals.length < 2 ||
    originals.length > 5 ||
    originals.some(
      (s) =>
        typeof s !== "string" || s.length > 2000 || Array.from(s).length > 1000,
    )
  )
    return [];
  const sources = originals.map((t) => Array.from(t));
  // Do not cut through thousands separators or decimal points.
  const parts = text
    .split(/[，。！？!?；;\n]+|,(?!\d{3}(?:[^0-9]|$))/u)
    .map((t) => t.trim())
    .filter((t) => Array.from(t).length >= 4);
  if (parts.length < 2 || parts.length > 12) return [];
  return parts.map((phrase) => {
    const fragment = Array.from(phrase);
    return { phrase, hits: sources.map((s) => longestPassage(s, fragment)) };
  });
}
