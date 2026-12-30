// Read only a caller-supplied public fixture from standard input. The only
// return values are source positions, never the words or participant labels.
import { readFileSync } from "node:fs";
import {
  findSpeech,
  resultPage,
  SOURCE_PAGE_SIZE,
} from "../../src/meeting_agent/web/studio/speaker-search.js";

const samples = JSON.parse(readFileSync(0, "utf8"));
const counts = samples.map(([blocks, names]) => {
  const turns = blocks.map(([speaker, text], i) => ({
    part: 0,
    id: i + 1,
    speaker,
    text,
  }));
  return names.map((label) => {
    const old = turns
      .filter(
        (t) =>
          t.speaker.toLocaleLowerCase().includes(label.toLocaleLowerCase()) ||
          t.text.toLocaleLowerCase().includes(label.toLocaleLowerCase()),
      )
      .map((t) => t.id);
    const rows = findSpeech(turns, 0, label, true);
    const items = [];
    const { pages } = resultPage(rows);
    for (let i = 0; i < pages; i++)
      items.push(...resultPage(rows, i).items.map((r) => r.turn.id));
    if (SOURCE_PAGE_SIZE !== 6 || rows.length !== items.length)
      throw Error("unexpected pagination");
    return [items, old];
  });
});
process.stdout.write(JSON.stringify(counts));
