// This editor runs before preview. Excluded cues stay out of the preview and import payloads.
import {
  $,
  h,
  btn,
  row,
  span,
  div,
  primary,
  dialog,
  modal,
  time,
  badge,
  spacer,
  buttons,
  sub,
  input,
  select,
  fieldError,
  toast,
} from "./ui.js";

const versions = new WeakMap();
export function readAudioDraft(part) {
  if (part.format !== "json" || !part.content.includes('"studio_audio"'))
    return null;
  if (versions.has(part)) return versions.get(part);
  let data;
  try {
    data = JSON.parse(part.content);
  } catch {
    return null;
  }
  if (
    data?.studio_audio !== "v1" ||
    Object.keys(data).some(
      (k) =>
        !["studio_audio", "mode", "duration", "cues", "selection"].includes(k),
    ) ||
    !["auto", "zh", "zh_raw", "en", "en_plus"].includes(data.mode) ||
    (data.selection != null &&
      (!Number.isFinite(data.selection.start) ||
        !Number.isFinite(data.selection.end))) ||
    !Array.isArray(data.cues) ||
    data.cues.length < 1 ||
    data.cues.length > 10000 ||
    !Number.isFinite(data.duration) ||
    data.duration <= 0 ||
    !data.cues.every(
      (c, i) =>
        Number.isFinite(c?.start) &&
        Object.keys(c).every((k) => ["start", "end", "text"].includes(k)) &&
        Number.isFinite(c?.end) &&
        c.start >= (i ? data.cues[i - 1].end : 0) &&
        c.end > c.start &&
        c.end <= data.duration &&
        typeof c.text === "string" &&
        c.text.trim(),
    )
  )
    return null;
  const item = { data, first: 0, last: data.cues.length - 1 };
  versions.set(part, item);
  return item;
}

export function selectedDraft(part, first, last) {
  const { data } = readAudioDraft(part);
  if (
    !Number.isInteger(first) ||
    !Number.isInteger(last) ||
    first < 0 ||
    last < first ||
    last >= data.cues.length
  )
    throw Error("请核对开始和结束段落。");
  const cues = data.cues.slice(first, last + 1);
  const start = first === 0 ? (data.selection?.start ?? 0) : cues[0].start;
  const end =
    last === data.cues.length - 1
      ? (data.selection?.end ?? data.duration)
      : cues.at(-1).end;
  const selection = start || end !== data.duration ? { start, end } : undefined;
  const next = {
    ...part,
    content: JSON.stringify({ ...data, cues, selection }),
  };
  versions.set(next, { data, first, last });
  return next;
}

export function chooseRange(part, file, done) {
  let { data, first, last } = readAudioDraft(part);
  const cues = data.cues;
  const url = file ? URL.createObjectURL(file) : null;
  const player = url
    ? h("audio", {
        controls: true,
        preload: "metadata",
        src: url,
        "aria-label": "试听选段",
      })
    : null;
  const caption = h("div", { class: "selection-caption", role: "status" });
  const status = h("div", { class: "muted", role: "status" });
  const rows = div("selection-rows");
  let index = first;
  const search = input("", {
    type: "search",
    "aria-label": "查找录音文字",
    placeholder: "查找开场、散会或具体内容",
  });
  const skip = (i) => {
    search.value = "";
    index = i;
    render();
    if (player) player.currentTime = cues[i].start;
  };
  const gaps = [];
  for (let i = 1; i < cues.length; i++) {
    const gap = cues[i].start - cues[i - 1].end;
    if (gap >= 5)
      gaps.push([
        String(i),
        time(cues[i].start) + " · 停顿约 " + Math.round(gap) + " 秒后",
      ]);
  }
  const pauses = select([["", "检查长空档之后的文字"], ...gaps], "", {
    "aria-label": "跳到长空档之后",
  });
  pauses.onchange = () => {
    if (pauses.value) skip(Number(pauses.value));
    pauses.value = "";
  };
  const action = primary(
    "应用选段",
    () => done(selectedDraft(part, first, last)),
    "check",
  );
  const back = btn(
    "上页",
    () => {
      index = Math.max(0, index - 10);
      render();
    },
    "btn sm",
    "back",
  );
  const next = btn(
    "下页",
    () => {
      index += 10;
      render();
    },
    "btn sm",
    "right",
  );
  function render() {
    const key = search.value.trim().toLowerCase();
    const values = cues
      .map((_, i) => i)
      .filter((i) => !key || cues[i].text.toLowerCase().includes(key));
    index = Math.min(index, Math.max(0, values.length - 1));
    const visible = values.slice(index, index + 10);
    back.disabled = index === 0;
    next.disabled = index + 10 >= values.length;
    caption.replaceChildren(
      badge("保留 " + (last - first + 1) + " / " + cues.length + " 段", "sea"),
      btn(
        "起点 " + time(cues[first].start),
        () => skip(first),
        "plain sm link",
      ),
      btn("终点 " + time(cues[last].end), () => skip(last), "plain sm link"),
    );
    status.textContent = visible.length
      ? index + 1 + "–" + (index + visible.length) + " / " + values.length
      : "没有匹配";
    rows.replaceChildren(
      ...visible.map((i) => {
        const item = cues[i];
        const outside = i < first || i > last;
        function change(toStart) {
          if ((toStart && i > last) || (!toStart && i < first))
            return fieldError("起点需在终点之前，可先恢复全段。");
          if (toStart) first = i;
          else last = i;
          const error = $(".form-error", dialog);
          if (error) error.hidden = true;
          render();
          $(
            "#range-" + i + " .range-" + (toStart ? "from" : "to"),
            dialog,
          )?.focus({ preventScroll: true });
        }
        const stamp = time(item.start);
        return h(
          "article",
          {
            id: "range-" + i,
            class: "selection-row" + (outside ? " outside" : ""),
          },
          div(
            "row wrap",
            player
              ? btn(
                  stamp,
                  async () => {
                    player.currentTime = item.start;
                    await player
                      .play()
                      .catch(() => toast("请使用播放器试听。", true));
                  },
                  "plain link sm",
                  "play",
                  { "aria-label": "从第 " + (i + 1) + " 段播放" },
                )
              : span("code", stamp),
            outside
              ? badge("不导入")
              : i === first || i === last
                ? badge(
                    first === last ? "仅此段" : i === first ? "起点" : "终点",
                    "sea",
                  )
                : null,
            spacer(),
            btn("从这段起", () => change(true), "btn sm range-from", null, {
              "aria-label": "从第 " + (i + 1) + " 段起",
            }),
            btn("到这段止", () => change(false), "btn sm range-to", null, {
              "aria-label": "到第 " + (i + 1) + " 段止",
            }),
          ),
          h("p", "flow-text", item.text),
        );
      }),
    );
    rows.scrollTop = 0;
  }
  search.oninput = () => {
    index = 0;
    render();
  };
  render();
  const body = modal(
    "选择会议范围",
    sub(
      "只把选中的文字和原始时间交给工作台预览。原文件不会被裁剪。确认导入后，排除的文字无法从会议库找回。",
    ),
    player,
    caption,
    div("selection-search", search, gaps.length > 0 && pauses),
    rows,
    row(status, spacer(), back, next),
    buttons(
      btn(
        "恢复全段",
        () => {
          first = 0;
          last = cues.length - 1;
          skip(0);
        },
        "plain sm link",
      ),
      spacer(),
      btn("返回", () => done(null)),
      action,
    ),
  );
  dialog.className = "wide range-editor";
  function release() {
    if (dialog.open && body.isConnected) return;
    dialog.removeEventListener("close", release);
    if (player) {
      player.pause();
      player.removeAttribute("src");
      player.load();
      URL.revokeObjectURL(url);
    }
  }
  dialog.addEventListener("close", release);
}
