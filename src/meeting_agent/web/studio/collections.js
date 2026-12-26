import {
  S,
  api,
  badge,
  btn,
  buttons,
  choice,
  dialog,
  div,
  fieldError,
  h,
  hint,
  input,
  label,
  modal,
  navigate,
  primary,
  projectName,
  row,
  span,
  spacer,
  sub,
  toast,
  uid,
} from "./ui.js";

const warnings = {
  notice: "可能是延期或取消通知",
  verify_date: "日期需核对",
  same_day: "当天还有其他记录",
  possible_duplicate: "疑似重复",
};
const flags = (r) =>
  r.flags.map((f) =>
    badge(
      warnings[f] +
        (f === "possible_duplicate" ? " · 见第 " + r.repeat_of + " 行" : ""),
      "gold",
    ),
  );
const keep = (r) =>
  !r.flags.some((f) => ["possible_duplicate", "notice"].includes(f));
const range = (r) => "第 " + r.first + "–" + r.last + " 行";
const active = (el) => el.isConnected && dialog.open;
const pageSize = 6;

function numbered(content) {
  const split = content.split(/\r\n|[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]/);
  if (split.at(-1) === "") split.pop();
  return split;
}

export async function collectionImport(source, settings, back, stillHere) {
  if (!source.content.trim()) return fieldError("请先粘贴包含多场会议的文字。");
  if (
    new Blob([source.content]).size > 800000 ||
    Array.from(source.content).length > 500000
  )
    return fieldError("分场导入最多处理 800 KB 和 50 万字。");
  const base = {
    name: Array.from(source.name).slice(0, 200).join(""),
    content: source.content,
  };
  const lines = numbered(base.content);
  if (lines.length > 40000)
    return fieldError("分场导入最多处理 4 万行，请分文件导入。");
  let state,
    data = [],
    page = 0,
    filter = "",
    attention = false;
  const inspect = await api("/collections/inspect", base);
  if (!stillHere()) return;
  update(inspect, null);

  function update(result, cuts) {
    if (result.line_count !== lines.length)
      throw Error("文字行号无法对应，请转为 UTF-8 纯文本后重试。");
    state = { ...base, cuts };
    const prior = new Map(
      data.map((item) => [item.first + "-" + item.last, item]),
    );
    data = result.sessions.map(
      (x) => prior.get(x.first + "-" + x.last) || { ...x, selected: keep(x) },
    );
    page = 0;
    attention = false;
    filter = "";
    choose(result.limited);
  }
  function payload() {
    return {
      ...state,
      project_id: settings.project || null,
      meeting_timezone: settings.zone.trim() || null,
      picks: data
        .filter((r) => r.selected)
        .map((r) => ({
          first: r.first,
          title: r.title.trim(),
          meeting_date: r.meeting_date || null,
        })),
    };
  }
  function choose(limited = false) {
    const list = div("collection-items");
    const count = span("muted");
    count.setAttribute("role", "status");
    const number = span("muted");
    const prev = btn(
      "上一页",
      () => {
        page--;
        draw();
      },
      "btn sm",
      "back",
    );
    const next = btn(
      "下一页",
      () => {
        page++;
        draw();
      },
      "btn sm",
      "right",
    );
    const pager = row(number, spacer(), prev, next);
    const search = input(filter, {
      type: "search",
      placeholder: "按标题或日期筛选",
      "aria-label": "筛选会议",
    });
    const attentionOnly = choice("只看有提醒的段落", attention, () => {
      attention = attentionOnly.node.checked;
      page = 0;
      draw();
    });
    const review = primary("预览所选会议", openPreview, "right");
    function refresh() {
      const selected = data.filter((d) => d.selected);
      count.textContent =
        "已选 " + selected.length + " / " + data.length + " 段";
      review.disabled = !selected.length;
    }
    function rows() {
      const keyword = filter.trim().toLowerCase();
      return data.filter(
        (d) =>
          (!attention || d.flags.length) &&
          (d.title + " " + (d.meeting_date || ""))
            .toLowerCase()
            .includes(keyword),
      );
    }
    function pickAll(selected) {
      for (const item of rows()) item.selected = selected;
      draw();
    }
    function draw() {
      const matches = rows(),
        total = Math.max(1, Math.ceil(matches.length / pageSize));
      page = Math.min(Math.max(0, page), total - 1);
      number.textContent =
        page + 1 + " / " + total + " 页 · " + matches.length + " 条";
      pager.hidden = total === 1;
      prev.disabled = !page;
      next.disabled = page + 1 >= total;
      list.replaceChildren(
        ...matches.slice(page * pageSize, (page + 1) * pageSize).map((item) => {
          const tick = choice(range(item), item.selected, (event) => {
            item.selected = event.target.checked;
            refresh();
          });
          const title = input(item.title, {
            maxlength: 200,
            "aria-label": "标题 · 第 " + item.first + " 行",
            oninput: (e) => {
              item.title = e.target.value;
            },
          });
          const day = input(item.meeting_date || "", {
            type: "date",
            "aria-label": "日期 · 第 " + item.first + " 行",
            oninput: (e) => {
              item.meeting_date = e.target.value || null;
            },
          });
          const details = h(
            "details",
            "details",
            h("summary", {}, "查看这段原文"),
          );
          details.ontoggle = () => {
            if (details.open && !details.querySelector("pre"))
              details.append(
                h(
                  "pre",
                  "preview",
                  lines.slice(item.first - 1, item.last).join("\n"),
                ),
              );
          };
          return h(
            "article",
            "collection-item",
            div("row wrap", tick.view, flags(item)),
            div("collection-meta", title, day),
            details,
          );
        }),
      );
      if (!matches.length) list.append(sub("没有符合筛选条件的段落。"));
      list.scrollTop = 0;
      refresh();
    }
    search.oninput = () => {
      filter = search.value;
      page = 0;
      draw();
    };

    async function openPreview() {
      const sent = payload();
      const blank = sent.picks.find((r) => !r.title);
      if (blank) return fieldError("请补充第 " + blank.first + " 行的标题。");
      const plan = await api("/collections/preview", sent);
      if (!active(list)) return;
      if (JSON.stringify(sent) !== JSON.stringify(payload()))
        return fieldError("选择已变化，请重新预览。");
      verify(sent, plan);
    }
    draw();
    modal(
      "按会议拆分",
      sub(
        "每段单独建会，沿用项目和时区。请核对标题和日期。疑似重复或取消的记录默认不选。",
      ),
      limited
        ? hint("边界太多，暂未自动拆分。可手动指定至多 120 场。", "alert")
        : data.length === 1 &&
            hint(
              "未发现多场会议标题。可手动添加分隔，或返回按单场导入。",
              "alert",
            ),
      div("collection-toolbar", search, attentionOnly.view),
      div(
        "row wrap",
        btn("全选筛选结果", () => pickAll(true), "plain sm link"),
        btn("清空筛选结果", () => pickAll(false), "plain sm link"),
        spacer(),
        btn("调整边界", editCuts, "btn sm", "align"),
      ),
      list,
      pager,
      buttons(count, spacer(), btn("返回", back), review),
    );
    dialog.className = "wide collection-modal";
  }
  function editCuts() {
    const cuts = new Set(data.slice(1).map((m) => m.first));
    const list = div("collection-items collection-lines");
    const count = h("div", { role: "status", class: "muted" });
    const go = input("1", {
      type: "number",
      min: 1,
      max: lines.length,
      "aria-label": "跳到原文件行号",
    });
    const jump = btn("定位", () => draw(Number(go.value)), "btn sm");
    const prev = btn("上页", () => draw(Number(go.value) - 16), "btn sm");
    const next = btn("下页", () => draw(Number(go.value) + 16), "btn sm");
    const field = h("textarea", {
      value: Array.from(cuts).join(", "),
      rows: 2,
      "aria-label": "每段起始行号",
    });
    const values = () =>
      field.value.trim()
        ? field.value
            .trim()
            .split(/[，,、\s]+/)
            .map(Number)
        : [];
    function sync() {
      const current = values();
      cuts.clear();
      for (const n of current) cuts.add(n);
      count.textContent =
        "预计 " + (cuts.size + 1) + " 段 · 原文 " + lines.length + " 行";
    }
    function draw(number) {
      const start = Math.min(
        Math.max(1, Math.floor(number) || 1),
        lines.length,
      );
      go.value = start;
      prev.disabled = start === 1;
      next.disabled = start + 15 >= lines.length;
      list.replaceChildren(
        ...lines.slice(start - 1, start - 1 + 16).map((line, i) => {
          const n = start + i;
          const selected = cuts.has(n) || n === 1;
          const button = btn(
            selected ? "合并到上段" : "从此分场",
            () => {
              if (cuts.has(n)) cuts.delete(n);
              else cuts.add(n);
              field.value = Array.from(cuts)
                .sort((a, b) => a - b)
                .join(", ");
              sync();
              const pos = list.scrollTop;
              draw(start);
              list.scrollTop = pos;
              list
                .querySelector('[data-line="' + n + '"] button')
                ?.focus({ preventScroll: true });
            },
            "plain sm link",
            null,
            {
              "aria-label":
                (selected ? "合并第 " : "从第 ") +
                n +
                " 行" +
                (selected ? "到上段" : "分场"),
            },
          );
          return h(
            "div",
            {
              class: "collection-line" + (selected ? " line-cut" : ""),
              "data-line": n,
            },
            row(
              badge(String(n)),
              spacer(),
              n === 1 ? span("muted", "第一段起点") : button,
            ),
            h("p", "flow-text", line || "（空行）"),
          );
        }),
      );
      list.scrollTop = 0;
    }
    field.oninput = () => {
      sync();
      draw(Number(go.value));
    };
    go.onkeydown = (e) => {
      if (e.key === "Enter") jump.click();
    };
    draw(1);
    sync();
    async function apply(reset) {
      const numbers = values().sort((a, b) => a - b);
      if (
        !reset &&
        (numbers.length >= 120 ||
          new Set(numbers).size !== numbers.length ||
          numbers.some(
            (n) => !Number.isInteger(n) || n <= 1 || n > lines.length,
          ))
      )
        return fieldError("从第 2 行起填入不重复的行号，最多 119 处。");
      const cuts = reset ? null : numbers;
      const result = await api("/collections/inspect", { ...base, cuts });
      if (active(list)) update(result, cuts);
    }
    modal(
      "手动调整边界",
      label(
        "除第一段外，每段从哪一行开始",
        field,
        "填写行号并用逗号分隔，或直接点原文中的分场位置。范围改变的段落会重新生成标题和日期。",
      ),
      div("row wrap", go, jump, spacer(), prev, next),
      list,
      count,
      buttons(
        btn("恢复自动识别", () => apply(true), "plain sm link"),
        spacer(),
        btn("返回", () => choose()),
        primary("应用边界", () => apply(false)),
      ),
    );
    dialog.className = "wide collection-modal";
  }
  function verify(sent, plan) {
    const id = uid();
    const target = sent.project_id
      ? projectName(sent.project_id)
      : "不归入项目";
    const known = plan.meetings.filter((m) => m.duplicate_id).length;
    const list = div(
      "collection-items",
      plan.meetings.map((m) =>
        div(
          "collection-result",
          h("strong", "flow-text", m.title),
          div(
            "row wrap",
            span(
              "muted",
              (m.meeting_date || "日期未定") +
                " · " +
                range(m) +
                " · " +
                m.char_count +
                " 字",
            ),
            m.duplicate_id && badge("已存在"),
            flags(m),
          ),
        ),
      ),
    );
    let busy = false;
    async function submit() {
      if (busy) return;
      busy = true;
      try {
        const result = await api("/collections", {
          ...sent,
          preview_hash: plan.preview_hash,
          idempotency_key: id,
        });
        const count = result.meetings.filter((r) => r.created).length;
        if (!active(list)) {
          toast("已完成分场提交，请刷新会议库核对。");
          return;
        }
        S.intakeDraft = null;
        navigate(sent.project_id ? "projects/" + sent.project_id : "library");
        toast(
          result.replayed
            ? "已确认之前的导入，没有重复创建"
            : "已新建 " +
                count +
                " 场，复用已有 " +
                (result.meetings.length - count) +
                " 场",
        );
      } finally {
        busy = false;
      }
    }
    modal(
      "确认分场导入",
      h("strong", {}, plan.meetings.length + " 段 · " + target),
      sub(
        "只保存下列会议，不创建任务。已存在 " +
          known +
          " 段。相同内容会复用已有会议。",
      ),
      list,
      hint(
        "同一批一起保存。中途失败不会只写入一部分。如遇连接中断，保留本页再次确认即可核对结果。",
      ),
      buttons(
        btn("返回调整", () => {
          if (!busy) choose();
        }),
        primary("确认分场导入", submit, "check"),
      ),
    );
    dialog.className = "wide collection-modal";
  }
}
