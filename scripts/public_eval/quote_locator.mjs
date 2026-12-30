/** Offline process. Only the speaker turn numbers and counts leave this helper. */
import { readFileSync } from "node:fs";
import { searchOtherTurns } from "../../src/meeting_agent/web/studio/quote-search.js";

const cases = JSON.parse(readFileSync(0, "utf8"));
const result = [];
for (const [text, refs, lines] of cases) {
  const turns = lines.map(([speaker, line], i) => ({
    id: i + 1,
    part: 0,
    text: line,
    speaker,
  }));
  const cited = refs.map((i) => turns[i - 1]);
  const both = [];
  for (const context of [false, true]) {
    const row = await searchOtherTurns(
      text,
      cited,
      turns,
      () => true,
      async () => {},
      context,
    );
    if (!row) throw new Error("unavailable local text");
    both.push([row.total, row.matches.map((v) => v.turn.id)]);
  }
  result.push(both);
}
process.stdout.write(JSON.stringify(result));
