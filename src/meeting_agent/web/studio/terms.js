import {
  S,
  api,
  badge,
  btn,
  buttons,
  choice,
  closeModal,
  dialog,
  div,
  fieldError,
  gotoTab,
  h,
  hint,
  input,
  label,
  modal,
  path,
  primary,
  row,
  select,
  spacer,
  span,
  stamp,
  sub,
  uid,
  version,
} from "./ui.js";
import { groupPlayer, canListen } from "./timeline.js";

const key = (s) => s.ref + "." + s.start;

function showText(text, positions, word = null) {
  const points = Array.from(text);
  const fragments = [];
  let cursor = 0;
  for (const { start, end } of positions) {
    fragments.push(points.slice(cursor, start).join(""));
    const source = points.slice(start, end).join("");
    if (word) fragments.push(h("del", {}, source), h("ins", {}, word));
    else fragments.push(h("mark", {}, source));
    cursor = end;
  }
  return h("p", "flow-text", fragments, points.slice(cursor).join(""));
}

export function termPicker(initial, save, suggested = "") {
  const doc = S.doc;
  const original = version(doc);
  const source = input(initial.length <= 80 ? initial : "", {
    maxlength: 80,
    placeholder: "例如  新城",
    autofocus: !initial,
  });
  const replacement = input(suggested, {
    maxlength: 80,
    placeholder: "例如  星程",
    autofocus: !!initial,
  });
  const nearby = input("", { maxlength: 80, placeholder: "例如  验收报告" });
  const sensitive = choice("区分英文大小写", true);
  const scope = select(
    [
      ["", "全部来源文件"],
      ...doc.parts.map((p, i) => [
        String(i),
        "文件 " + (i + 1) + " · " + p.name,
      ]),
    ],
    "",
  );
  const chosen = new Map();
  const statement = div("term-statement");
  const list = div("selection-rows term-places");
  const action = primary("查找位置", proceed, "search");
  const back = btn("取消", previous);
  const count = h("span", { class: "muted tiny", role: "status" });
  const previousPage = btn(
    "上页",
    () => loadPage(current.skip - current.page_size),
    "btn sm",
    "back",
  );
  const nextPage = btn(
    "下页",
    () => loadPage(current.skip + current.page_size),
    "btn sm",
    "right",
  );
  const coverage = span("muted tiny");
  const pager = row(coverage, spacer(), previousPage, nextPage);
  const media = div("term-player");
  let current = null,
    review = false,
    query,
    request,
    player,
    cursor = 0;
  const form = div(
    "term-form",
    sub("只修改当前会议的逐字稿。先找出相同写法，再逐处核对。"),
    div("term-fields", label("原词", source), label("改成", replacement)),
    doc.parts.length > 1 && label("查找范围", scope),
    label("同段还包含（可选）", nearby),
    sensitive.view,
    hint(
      "按字面查找，英文和数字按完整词匹配。跳过常见网址和邮箱。发言人请在逐字稿点击姓名修改。",
    ),
  );
  const body = modal(
    "逐处校词",
    form,
    statement,
    media,
    list,
    pager,
    buttons(count, spacer(), back, action),
  );
  dialog.className = "wide term-dialog";
  function same() {
    return (
      doc === S.doc &&
      original.base_revision === doc.revision &&
      body.isConnected &&
      dialog.open
    );
  }
  function stop() {
    player?.close();
    player = null;
    media.replaceChildren();
  }
  function listen(turn) {
    if (!canListen(turn)) return null;
    return btn(
      "复听",
      () => {
        stop();
        player = groupPlayer(turn.part);
        if (!player) return;
        media.replaceChildren(player.node);
        return player.play(turn);
      },
      "plain link sm",
      "play",
      { "aria-label": "复听第 " + turn.id.slice(1) + " 段" },
    );
  }
  function sync() {
    count.textContent = current
      ? "已选 " + chosen.size + " / " + current.limit + " 处"
      : "";
    action.disabled = !!current && !chosen.size;
  }
  function item(spot, index) {
    const t = S.byId.get(spot.ref);
    const box = choice(
      "第 " + (current.skip + index + 1) + " 处",
      chosen.has(key(spot)),
      ({ target }) => {
        if (target.checked && chosen.size >= current.limit) {
          target.checked = false;
          return fieldError(
            "每次最多校正 " + current.limit + " 处。请分批保存。",
          );
        }
        if (target.checked) chosen.set(key(spot), spot);
        else chosen.delete(key(spot));
        sync();
      },
    );
    return h(
      "article",
      "selection-row",
      div(
        "row wrap",
        box.view,
        span("muted tiny", stamp(t)),
        doc.parts.length > 1 && badge("文件 " + (t.part + 1)),
        t.speaker && span("muted tiny", t.speaker),
        t.text !== t.original_text && badge("已校正", "gold"),
        spacer(),
        listen(t),
      ),
      showText(t.text, [spot]),
    );
  }
  function grouped() {
    const positions = new Map();
    for (const spot of chosen.values()) {
      if (!positions.has(spot.ref)) positions.set(spot.ref, []);
      positions.get(spot.ref).push(spot);
    }
    return doc.turns
      .filter((t) => positions.has(t.id))
      .map((t) => [t, positions.get(t.id).sort((a, b) => a.start - b.start)]);
  }
  function summary(t, spots) {
    return h(
      "article",
      "selection-row",
      div(
        "row wrap",
        badge(stamp(t), "violet"),
        doc.parts.length > 1 && span("muted tiny", "文件 " + (t.part + 1)),
        span("muted tiny", spots.length + " 处"),
        spacer(),
        listen(t),
      ),
      showText(t.text, spots, query.replacement),
    );
  }
  function show() {
    stop();
    form.hidden = !!current;
    statement.hidden = list.hidden = !current;
    pager.hidden = !current || review || current.total <= current.page_size;
    if (!current) {
      back.textContent = "取消";
      action.textContent = "查找位置";
    } else {
      const groups = review && grouped();
      back.textContent = review ? "返回选择" : "更换用词";
      action.textContent = review
        ? "确认校正 " + chosen.size + " 处"
        : "核对更改";
      const ignored = current.skipped_links + current.skipped_size;
      statement.replaceChildren(
        div(
          "row wrap",
          badge(review ? "核对更改" : "逐处选择", "violet"),
          h("strong", "flow-text", query.source + " → " + query.replacement),
          query.context &&
            span("muted tiny", "仅含「" + query.context + "」的发言"),
        ),
        sub(
          review
            ? "将更新 " +
                groups.length +
                " 段发言，重新提取本地纪要。原话和已确认任务保留，旧问答与模型结果退出当前版本。可在版本记录中撤销。"
            : (current.total
                ? "找到 " + current.total + " 处，请只勾选听过或核对过的位置。"
                : "没有可替换的位置。请核对写法、大小写和来源文件。") +
                (ignored
                  ? " 另跳过 " +
                    current.skipped_links +
                    " 处链接或邮箱、" +
                    current.skipped_size +
                    " 处过长发言。"
                  : ""),
        ),
      );
      coverage.textContent =
        current.skip +
        1 +
        "–" +
        (current.skip + current.places.length) +
        " / " +
        current.total;
      previousPage.disabled = !current.skip;
      nextPage.disabled = current.skip + current.page_size >= current.total;
      list.hidden = !current.total;
      list.replaceChildren(
        ...(review
          ? groups.map(([t, v]) => summary(t, v))
          : current.places.map(item)),
      );
      list.scrollTop = 0;
    }
    sync();
    dialog.scrollTop = 0;
  }
  async function loadPage(skip) {
    if (!same()) return fieldError("逐字稿已变化，请重新打开后再核对。");
    const ticket = ++cursor;
    const page = await api(path("/terms/preview", doc), {
      ...original,
      query,
      skip,
    });
    if (!same() || ticket !== cursor) return;
    if (current && page.preview_hash !== current.preview_hash)
      return fieldError("查找结果已更新，请重新查找。");
    current = page;
    show();
  }
  function previous() {
    cursor++;
    if (!current) return closeModal();
    if (review) review = false;
    else {
      current = null;
      chosen.clear();
    }
    show();
  }
  function invalidate() {
    cursor++;
  }
  form.addEventListener("input", invalidate);
  form.addEventListener("change", invalidate);
  async function proceed() {
    if (!same()) return fieldError("逐字稿已变化，请重新打开后再核对。");
    cursor++;
    if (!current) {
      query = {
        source: source.value.trim(),
        replacement: replacement.value.trim(),
        case_sensitive: sensitive.node.checked,
        context: nearby.value.trim(),
        part: scope.value === "" ? null : Number(scope.value),
      };
      if (!query.source || !query.replacement)
        return fieldError("请填写原词和要改成的词。");
      if (query.source === query.replacement)
        return fieldError("改前、改后的文字相同。");
      return loadPage(0);
    }
    if (!chosen.size) return fieldError("请先勾选要校正的位置。");
    if (!review) {
      review = true;
      request = uid();
      show();
      return;
    }
    stop();
    back.disabled = true;
    try {
      return await save(
        "terms",
        "meeting",
        JSON.stringify({
          query,
          preview_hash: current.preview_hash,
          selected: [...chosen.values()].map(({ ref, start }) => ({
            ref,
            start,
          })),
        }),
        request,
      );
    } finally {
      back.disabled = false;
    }
  }
  show();
}

export function termHistory(edit, save, back) {
  const { query, selected } = JSON.parse(edit.value);
  const description =
    "「" +
    query.source +
    "」改为「" +
    query.replacement +
    "」 · " +
    selected.length +
    " 处";
  const undo = () => {
    const request = uid();
    modal(
      "撤销这次校词",
      sub(description),
      hint(
        "所有涉及的发言将恢复到这次校词之前，保留更早的人工校正和已确认任务。",
      ),
      buttons(
        btn("返回", back),
        primary(
          "确认撤销",
          () => save("undo_terms", String(edit.revision), "", request),
          "history",
        ),
      ),
    );
  };
  const refs = [...new Set(selected.map((t) => t.ref))];
  const undone = S.doc.changes.some(
    (c) => c.kind === "undo_terms" && c.target === String(edit.revision),
  );
  return div(
    "term-history",
    sub(
      edit.kind === "undo_terms"
        ? "已恢复这批发言校词前的文字，涉及 " + selected.length + " 处。"
        : description,
    ),
    h(
      "details",
      "details",
      h("summary", {}, "查看涉及的 " + refs.length + " 段发言"),
      div(
        "row wrap",
        refs.map((ref) =>
          btn(
            stamp(S.byId.get(ref)),
            () => {
              closeModal();
              gotoTab("transcript", ref);
            },
            "btn sm",
            "align",
            { "aria-label": "回看当前第 " + ref.slice(1) + " 段" },
          ),
        ),
      ),
    ),
    edit.kind === "terms" &&
      (edit.undoable
        ? btn("撤销这次校词", undo, "plain link sm", "history")
        : sub(
            undone
              ? "这批修改已撤销。"
              : "发言有后续文字修改，不能直接撤销这一批。",
          )),
  );
}
