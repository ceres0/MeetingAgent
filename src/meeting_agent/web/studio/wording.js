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
