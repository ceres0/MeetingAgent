// Work only on the visible local file. Exact labels are compared as printed,
// never resolved to a person or inferred from words in the body.
export const SOURCE_PAGE_SIZE = 6;

export function findSpeech(turns, part, query, exact = false) {
  const term = query.trim();
  if (!term) return [];
  const lower = term.toLowerCase();
  const matches = [];
  for (const turn of turns) {
    if (turn.part !== part) continue;
    const who = turn.speaker?.trim() || "";
    if (exact) {
      if (who === term) matches.push({ turn, at: -1 });
    } else {
      const at = turn.text.toLowerCase().indexOf(lower);
      if (at >= 0 || who.toLowerCase().includes(lower))
        matches.push({ turn, at });
    }
  }
  return matches;
}

export function resultPage(matches, page = 0) {
  const pages = Math.ceil(matches.length / SOURCE_PAGE_SIZE);
  const cursor = Math.max(
    0,
    Math.min(Number.isInteger(page) ? page : 0, pages - 1),
  );
  const start = cursor * SOURCE_PAGE_SIZE;
  return {
    cursor,
    pages,
    start,
    items: matches.slice(start, start + SOURCE_PAGE_SIZE),
  };
}

export function sourcePreview({ turn, at }) {
  const text = turn.text;
  let left = Math.max(0, at - 14);
  if (left && /[\uDC00-\uDFFF]/.test(text.charAt(left))) left--;
  let end = left + 70;
  if (/[\uD800-\uDBFF]/.test(text.charAt(end - 1))) end++;
  return (
    (left ? "…" : "") + text.slice(left, end) + (end < text.length ? "…" : "")
  );
}
