import {
  S,
  h,
  span,
  row,
  div,
  sub,
  btn,
  primary,
  modal,
  label,
  input,
  spacer,
  buttons,
  badge,
  stamp,
  fieldError,
  hint,
  choice,
  closeModal,
  dialog,
} from "./ui.js";
import { groupPlayer } from "./timeline.js";

export function canGroup(turn) {
  return (
    !turn.speaker &&
    !turn.original_speaker &&
    S.doc.turns.some(
      (t) =>
        t.part === turn.part && t !== turn && !t.speaker && !t.original_speaker,
    )
  );
}

export function speakerPicker(anchor, initial, save) {
  const doc = S.doc,
    version = doc.revision;
  const free = doc.turns.filter(
    (t) => t.part === anchor.part && !t.speaker && !t.original_speaker,
  );
  const anchorIndex = free.indexOf(anchor);
  if (anchorIndex < 0) return fieldError("这段刚刚被标注。请重新打开逐字稿。");
  const chosen = new Set([anchor.id]);
  const name = input(initial, {
    autofocus: true,
    maxlength: 100,
    list: "speaker-suggestions",
    placeholder: "输入核对过的姓名或代号",
  });
  const names = h(
    "datalist",
    { id: "speaker-suggestions" },
    Object.keys(doc.speakers).map((n) => h("option", { value: n })),
  );
  const player = groupPlayer(anchor.part);
  const play = (t) =>
    player &&
    t.start != null &&
    t.end != null &&
    btn("复听", () => player.play(t), "plain link sm", "play", {
      "aria-label": "复听第 " + t.id.slice(1) + " 段",
    });
  const list = div("selection-rows speaker-choices");
  const search = input("", {
    type: "search",
    "aria-label": "搜索未标注发言",
    placeholder: "在同一文件的未标注段落中查找",
  });
  const count = h("span", { class: "muted", role: "status" });
  const pages = span("muted");
  let position = 0,
    review = false;
  const prev = btn(
    "上页",
    () => {
      position = Math.max(0, position - 8);
      draw();
    },
    "btn sm",
    "back",
  );
  const next = btn(
    "下页",
    () => {
      position += 8;
      draw();
    },
    "btn sm",
    "right",
  );
  const pager = row(pages, spacer(), prev, next);
  const header = div("speaker-anchor");
  const accept = primary("预览标注", confirm, "right");
  const cancel = btn("取消", () => {
    if (!review) return closeModal();
    review = false;
    draw();
  });
  const eligible = free
    .filter((t) => t !== anchor)
    .sort(
      (a, b) =>
        Math.abs(Number(a.id.slice(1)) - Number(anchor.id.slice(1))) -
        Math.abs(Number(b.id.slice(1)) - Number(anchor.id.slice(1))),
    );
  function sync() {
    count.textContent = "已选 " + chosen.size + " 段（含当前段）";
    accept.disabled = !name.value.trim() || chosen.size < 2;
  }
  function draw() {
    const term = search.value.trim().toLowerCase();
    name.readOnly = review;
    search.hidden = review;
    pager.hidden = review;
    cancel.textContent = review ? "返回选择" : "取消";
    accept.textContent = review
      ? "确认标注 " + chosen.size + " 段"
      : "预览标注";
    const items = review
      ? free.filter((t) => chosen.has(t.id))
      : eligible.filter((t) => t.text.toLowerCase().includes(term));
    position = Math.min(position, Math.max(0, items.length - 1));
    prev.disabled = position === 0;
    next.disabled = position + 8 >= items.length;
    pages.textContent = items.length
      ? "第 " +
        (position + 1) +
        "–" +
        Math.min(position + 8, items.length) +
        " 段 / " +
        items.length
      : "未找到";
    header.replaceChildren(
      ...(review
        ? [
            hint(
              "将以下 " +
                chosen.size +
                " 段标为「" +
                name.value.trim() +
                "」。不修改已确认任务。可在版本记录中撤销。",
              "user",
            ),
          ]
        : [
            row(
              badge("当前段", "sea"),
              span("code", stamp(anchor)),
              play(anchor) || "",
            ),
            h("p", "flow-text", anchor.text),
          ]),
    );
    list.replaceChildren(
      ...(review ? items : items.slice(position, position + 8)).map((t) => {
        const box = choice(
          "第 " + t.id.slice(1) + " 段 · " + stamp(t),
          chosen.has(t.id),
          ({ target }) => {
            if (target.checked && chosen.size >= 50) {
              target.checked = false;
              return fieldError("每次最多标注 50 段，请分组保存。");
            }
            if (target.checked) chosen.add(t.id);
            else chosen.delete(t.id);
            sync();
          },
        );
        return h(
          "article",
          "selection-row",
          row(
            review
              ? span("code", "#" + t.id.slice(1) + " · " + stamp(t))
              : box.view,
            spacer(),
            play(t),
          ),
          h("p", "flow-text", t.text),
        );
      }),
    );
    list.scrollTop = 0;
    sync();
  }
  async function confirm() {
    if (doc !== S.doc || version !== S.doc.revision)
      return fieldError("文稿已变化，请重新打开后核对。");
    if (chosen.size < 2 || !name.value.trim())
      return fieldError("请填写名称并至少选择另一段。");
    if (!review) {
      review = true;
      draw();
      return;
    }
    return save(
      "speakers",
      anchor.id,
      JSON.stringify({
        name: name.value.trim(),
        refs: free.filter((t) => chosen.has(t.id)).map((t) => t.id),
      }),
    );
  }
  name.oninput = sync;
  search.oninput = () => {
    position = 0;
    draw();
  };
  draw();
  modal(
    "标注同一位发言人",
    label("显示名称", name),
    names,
    header,
    player?.node,
    sub("按与当前段的距离排列。请只勾选确认属于同一人的发言。"),
    search,
    list,
    pager,
    buttons(count, spacer(), cancel, accept),
  );
  dialog.className = "wide range-editor";
}
export function groupHistory(edit, save, back) {
  const data = JSON.parse(edit.value);
  const ids = data.refs.map((ref) => ref.slice(1)).join("、");
  const undo = () =>
    modal(
      "撤销这组标注",
      sub(
        "第 " + ids + " 段将恢复未标注。保留文字校正、书签以及已确认的任务。",
      ),
      buttons(
        btn("返回", back),
        primary(
          "确认撤销",
          () => save("undo_speakers", String(edit.revision), ""),
          "history",
        ),
      ),
    );
  return div(
    "group-history",
    sub(data.name + " · 第 " + ids + " 段"),
    edit.kind === "speakers" &&
      (edit.undoable
        ? btn("撤销这组标注", undo, "plain link sm", "history")
        : sub("已撤销或有段落另行调整，请逐条核对。")),
  );
}
