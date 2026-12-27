import {
  S,
  h,
  div,
  span,
  sub,
  row,
  badge,
  btn,
  icon,
  spacer,
  stamp,
  gotoTab,
} from "./ui.js";

const labels = {
  personal: "个人跟进待核实",
  followup: "后续安排",
  request: "请托待确认",
  conditional: "语气或条件待核对",
};

function quoteText(turn, entry) {
  const chars = Array.from(turn.text);
  const { start, end, quote } = entry;
  if (chars.slice(start, end).join("") !== quote) return turn.text;
  const first = Math.max(0, start - 38);
  const last = Math.min(chars.length, end + 32);
  return [
    first > 0 && "…",
    chars.slice(first, start).join(""),
    h("mark", {}, quote),
    chars.slice(end, last).join(""),
    last < chars.length && "…",
  ];
}

function remembered(state, key, head, content, count) {
  if (!content.length) return null;
  const box = h(
    "details",
    { class: "cue-fold", open: state[key] },
    h("summary", {}, icon("down", 15), h("strong", {}, head), badge(count)),
    ...content,
  );
  box.ontoggle = () => {
    if (box.isConnected) state[key] = box.open;
  };
  return box;
}

export function spokenWork(
  doc,
  { citations, correct, prepareTasks, approvedFor, editTask },
) {
  const main = doc.minutes.followup_cues || [];
  const additional = doc.minutes.followup_extra || [];
  if (!main.length && !additional.length) return null;
  const id = doc.meeting_id + ":" + doc.content_revision;
  if (S.leadView?.id !== id) S.leadView = { id };
  const view = S.leadView;
  const later = new Set(doc.deferred_cues || []);
  const top = [],
    more = [],
    pending = [],
    accounted = [];
  for (const cue of [...main, ...additional]) {
    const t = S.byId.get(cue.ref);
    if (!t) continue;
    const source = cue.ref;
    const linked = approvedFor({
      refs: [source],
      text: cue.quote,
      review_marker: true,
    });
    const parked = later.has(source);
    const weak = !main.includes(cue);
    const change = async () => {
      if (S.doc !== doc) return;
      if (parked && weak) view.more = true;
      if (!parked) view.pending = true;
      await correct("cue_review", source, parked ? "restore" : "later");
    };
    const start = () => {
      const condition =
        /(如果|若|只有|待.{1,12}(?:批准|通过|通過|同意)|前提|視情況|条件|條件)/.test(
          t.text,
        );
      return prepareTasks([
        {
          text: cue.quote,
          refs: [source],
          owner: null,
          condition: condition ? cue.quote : null,
          source_hint: true,
        },
      ]);
    };
    const entry = h(
      "article",
      { class: "speech-cue followup-cue", "data-turn": source },
      div(
        "row wrap",
        badge(labels[cue.kind] || "请核对", linked ? "sea" : "gold"),
        span("muted tiny flow-text", t.speaker || "发言人未标注"),
        citations([source], true),
        t.edited && badge("含校正"),
      ),
      h("p", "flow-text", quoteText(t, cue)),
      div(
        "row wrap cue-buttons",
        btn(
          "核对整段",
          () => gotoTab("transcript", source),
          "plain link sm",
          "align",
          { "aria-label": "核对整段 · " + stamp(t) },
        ),
        spacer(),
        !linked &&
          btn(
            parked ? "恢复线索" : "暂不跟进",
            change,
            "plain link sm",
            parked ? "history" : null,
          ),
        !parked &&
          btn(
            linked ? "查看已有任务" : "拟为行动",
            () => (linked ? editTask(linked) : start()),
            "btn sm",
            linked ? "checked" : "plus",
          ),
      ),
    );
    if (linked) accounted.push(entry);
    else if (parked) pending.push(entry);
    else if (weak) more.push(entry);
    else top.push(entry);
  }
  const panel = h(
    "section",
    { "aria-label": "会后线索", class: "lead-panel" },
    row(
      icon("chat", 18),
      h("h3", "section-title", "会后线索"),
      top.length > 0 && badge(top.length + " 条待看", "violet"),
      spacer(),
      span("muted tiny", "仅本机"),
    ),
    sub(
      "标亮可能需要跟进的原话。请核对前后文并确认承接人，线索不参与批量创建。",
    ),
    top,
    remembered(view, "more", "补充线索", more, more.length),
    remembered(view, "pending", "暂不跟进的线索", pending, pending.length),
    remembered(view, "accounted", "本段已有任务", accounted, accounted.length),
    (pending.length > 0 || top.length > 0) &&
      span(
        "muted tiny",
        "暂不跟进仅影响当前工作区的提示。校正该段文字或发言人后会重新检查。",
      ),
  );
  return panel;
}
