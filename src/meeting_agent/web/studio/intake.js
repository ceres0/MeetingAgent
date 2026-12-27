import {
  S,
  $,
  h,
  div,
  row,
  span,
  group,
  icon,
  label,
  input,
  select,
  sub,
  btn,
  ib,
  primary,
  closeModal,
  buttons,
  modal,
  dialog,
  api,
  product,
  toast,
  navigate,
  uid,
  path,
  reload,
  showError,
  link,
  key,
  hint,
  choice,
  date,
  badge,
  fieldError,
  time,
  spacer,
} from "./ui.js";

import { collectionImport } from "./collections.js";
import { editPages, pageBadge } from "./pages.js";
import { reviewWord, wordBadge } from "./word.js";
import { headingChoice } from "./source-lines.js";
import { wordReviewLabel } from "./word-groups.js";
import {
  audioPanel,
  recordingFile,
  draftDownload,
  rangeAction,
  modes,
} from "./recording.js";
import { stageMedia } from "./timeline.js";

const defaultZone = () =>
  Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai";

export function projectInput(value = "", empty = "暂不归入项目", attrs = {}) {
  return select(
    [["", empty], ...S.projects.map((p) => [p.project_id, p.name])],
    value,
    attrs,
  );
}

export function newProject(done) {
  const name = input("", {
    autofocus: true,
    required: true,
    maxlength: 200,
    placeholder: "例如  产品体验优化",
  });
  const description = h("textarea", {
    rows: 3,
    maxlength: 10000,
    placeholder: "这个项目关注什么？",
  });
  const submit = async () => {
    if (!name.value.trim()) return fieldError("请填写项目名称。");
    const p = await product("/projects", {
      name: name.value.trim(),
      description: description.value,
    });
    S.projects.unshift(p);
    closeModal();
    toast("已创建项目");
    if (done) done(p);
    else navigate("projects/" + p.project_id);
  };
  const ok = primary("创建项目", submit);
  name.onkeydown = (e) => {
    if (e.key === "Enter" && !e.isComposing) ok.click();
  };
  modal(
    "新建项目",
    label("项目名称", name),
    label("项目说明", description),
    buttons(btn("取消", closeModal), ok),
  );
}

export function attachMeeting(doc) {
  if (doc.project_id) return navigate("projects/" + doc.project_id);
  if (!S.projects.length) return newProject(() => attachMeeting(doc));
  let box = projectInput(S.projects[0].project_id);
  modal(
    "归入项目",
    sub(doc.title),
    label("目标项目", box),
    hint(
      "归入后将参与该项目的会前简报。若已有共享链接，链接持有人也可查看本场标题和已确认任务。",
      "alert",
    ),
    buttons(
      btn("新建项目", () => newProject(() => attachMeeting(doc)), "btn"),
      primary("确认归入", async () => {
        if (!box.value) return fieldError("请选择项目。");
        await product(
          "/projects/" + encodeURIComponent(box.value) + path("", doc),
          {},
          "PUT",
        );
        closeModal();
        reload();
        toast("已归入项目");
      }),
    ),
  );
}

export async function storeSample() {
  const packet = await api("/sample");
  const preview = await api("/imports/preview", packet);
  const saved = await api("/imports", {
    ...packet,
    preview_hash: preview.preview_hash,
    idempotency_key: "sample-" + preview.preview_hash,
  });
  toast(
    saved.created
      ? "示例已加入会议库，可以开始修订和跟进"
      : "已打开会议库中的示例",
  );
  navigate("meetings/" + saved.meeting_id);
}

export function samplePrompt() {
  modal(
    "保存示例会议",
    sub(
      "这是一场只读合成会议。保存到本地会议库后，可以修改发言、添加笔记和确认任务。",
    ),
    buttons(
      btn("取消", closeModal),
      primary("保存到会议库", storeSample, "plus"),
    ),
  );
}

function datePrompts(plan, restore) {
  const hints = plan.date_hints || [];
  const dates = new Set(
    hints.flatMap((d) => [d.heading_date, d.file_date]).filter(Boolean),
  );
  const mismatch =
    dates.size > 1 ||
    hints.some((d) => d.multiple || d.conflict) ||
    (plan.meeting_date && dates.size && !dates.has(plan.meeting_date));
  if (!hints.length || (!mismatch && plan.meeting_date)) return null;
  return div(
    "date-review stack",
    row(
      icon("calendar", 16),
      h("strong", {}, mismatch ? "请核对不同的日期来源" : "可以补充会议日期"),
    ),
    sub("未自动改动日期。点选来源后，请在编辑页核对，再重新预览。"),
    hints.map((d) =>
      div(
        "row wrap",
        plan.parts.length > 1 && span("muted", "文件 " + d.part),
        d.heading_date &&
          btn(
            "正文第 " + d.heading_line + " 行 · " + d.heading_date,
            () => restore(d.heading_date),
            "btn sm",
          ),
        d.file_date &&
          btn("文件名 · " + d.file_date, () => restore(d.file_date), "btn sm"),
        d.multiple && span("muted", "发现多处日期，请检查是否需要按会议拆分。"),
      ),
    ),
  );
}

export function openImport(project = "", preset = null, previewNow = false) {
  const previous = !preset && S.intakeDraft;
  let mode = preset?.mode || "paste",
    files = [...(preset?.files || [])],
    reading = false,
    order = 0,
    sound = null;
  const keyId = uid();
  const title = input(preset?.title || "", {
    placeholder: "留空则使用文件名或自动命名",
    maxlength: 200,
  });
  const when = input(preset?.when || "", { type: "date" });
  const zone = input(preset?.zone || defaultZone(), {
    placeholder: "Asia/Shanghai",
  });
  const projectBox = projectInput(project);
  const paste = h("textarea", {
    rows: 8,
    autofocus: true,
    maxlength: 850000,
    value: preset?.text || "",
    placeholder:
      "粘贴会议逐字稿，每位发言人单独一行。\n\n林悦：最终决定先向内部团队开放试用。\n周航：我来整理试用名单，明天交付。",
  });
  const format = select(
    [
      ["auto", "自动识别"],
      ["text", "普通文本"],
      ["speaker_md", "标题式发言 Markdown"],
      ["srt", "SRT 字幕"],
      ["vtt", "WebVTT 字幕"],
      ["json", "JSON 数据"],
    ],
    preset?.format || "auto",
    { "aria-label": "粘贴内容格式" },
  );
  const pick = input("", {
    type: "file",
    accept: ".txt,.md,.srt,.vtt,.json,.pdf,.docx,.html,.htm",
    multiple: true,
    hidden: true,
  });
  const source = div("stack"),
    tabs = div("switch"),
    list = div("file-list");
  const fileTypes = {
    txt: "text",
    md: "text",
    srt: "srt",
    vtt: "vtt",
    json: "json",
    pdf: "pdf_text",
    docx: "word_text",
    html: "html",
    htm: "html",
  };
  const snapshot = () => ({
    mode,
    files: [...files],
    project: projectBox.value,
    title: title.value,
    when: when.value,
    zone: zone.value,
    text: paste.value,
    format: format.value,
  });
  function preserve() {
    if (!source.isConnected) return;
    const draft = snapshot();
    S.intakeDraft = draft.files.length || draft.text.trim() ? draft : null;
    const old = $(".recover-draft", dialog);
    if (old) old.hidden = true;
  }
  for (const ctrl of [title, when, zone, paste, format, projectBox])
    ctrl.addEventListener("input", preserve);
  async function split(part) {
    if (reading) return fieldError("请等待当前文件读取完成。");
    if (part.format !== "text")
      return fieldError("请使用纯文本或 Markdown 格式的汇编。");
    const stamp = ++order;
    const draft = snapshot();
    preserve();
    await collectionImport(
      part,
      draft,
      () => openImport(draft.project, draft),
      () => {
        if (stamp !== order || !dialog.open || !source.isConnected)
          return false;
        if (JSON.stringify(draft) !== JSON.stringify(snapshot())) {
          fieldError("输入已变化，请重新拆分。");
          return false;
        }
        return true;
      },
    );
  }
  function drawFiles() {
    preserve();
    list.replaceChildren(
      ...files.map((f, i) =>
        row(
          icon("file", 16),
          span("ellipsis", f.name),
          f.format === "speaker_md" && badge("按标题分段", "violet"),
          f.format === "text" &&
            files.length === 1 &&
            btn("按会议拆分", () => split(f), "plain sm link", "calendar"),
          rangeAction(f, (next) => {
            const state = snapshot();
            if (next) state.files[i] = next;
            S.intakeDraft = state;
            openImport(state.project, state);
          }),
          draftDownload(f),
          f.format === "word_text" &&
            btn(
              wordReviewLabel(f),
              () => {
                if (reading) return fieldError("请等待文件读取完成。");
                const state = snapshot();
                reviewWord(f, (revised) => {
                  if (revised) state.files[i] = revised;
                  S.intakeDraft = state;
                  openImport(state.project, state);
                });
              },
              "plain sm link",
              "file",
              { "aria-label": wordReviewLabel(f) + " · " + f.name },
            ),
          f.format === "pdf_text" &&
            btn(
              "核对文字",
              () => {
                if (reading) return fieldError("请等待文件读取完成。");
                const state = snapshot();
                editPages(f, (revised) => {
                  if (revised) state.files[i] = revised;
                  S.intakeDraft = state;
                  openImport(state.project, state);
                });
              },
              "plain sm link",
              "edit",
              { "aria-label": "核对文字 · " + f.name },
            ),
          spacer(),
          i > 0 &&
            ib(
              "up",
              "上移 " + f.name,
              () => {
                [files[i - 1], files[i]] = [files[i], files[i - 1]];
                drawFiles();
              },
              "",
              15,
            ),
          ib(
            "close",
            "移除 " + f.name,
            () => {
              files.splice(i, 1);
              drawFiles();
            },
            "",
            16,
          ),
        ),
      ),
    );
  }
  const readingStatus = h("div", {
    class: "reading-pdf",
    role: "status",
    hidden: true,
  });
  const byteSize = (items) =>
    items.reduce((n, f) => n + new Blob([f.content]).size, 0);
  async function addFiles(inputFiles) {
    if (reading) return;
    const filesToRead = Array.from(inputFiles);
    if (!filesToRead.length) return;
    const controller = new AbortController();
    const stop = () => controller.abort();
    const current = ++order;
    const active = () =>
      dialog.open &&
      source.isConnected &&
      current === order &&
      !controller.signal.aborted;
    reading = true;
    area.disabled = true;
    dialog.addEventListener("close", stop, { once: true });
    try {
      if (filesToRead.length + files.length > 12)
        throw Error("每场最多合并 12 个文件。");
      const selected = [];
      for (const f of filesToRead) {
        if (!active()) return;
        const ext = f.name.toLowerCase().split(".").pop();
        if (["doc", "docm"].includes(ext))
          throw Error("请先将旧版或含宏的 Word 文件另存为不含宏的 .docx。");
        if (!Object.hasOwn(fileTypes, ext))
          throw Error(
            "请选择 DOCX、PDF、TXT、MD、SRT、VTT、JSON 或 Scribe HTML 文件。",
          );
        let content;
        if (ext === "pdf" || ext === "docx") {
          const word = ext === "docx";
          if (f.size > 8000000)
            throw Error(
              word
                ? "单个 Word 文档请控制在 8 MB 内。"
                : "单个 PDF 请控制在 8 MB 内。",
            );
          readingStatus.hidden = false;
          readingStatus.textContent =
            (word ? "正在读取段落和表格 " : "正在逐页读取 ") + f.name + "…";
          try {
            const data = await api(
              word ? "/imports/word" : "/imports/pdf",
              f,
              "POST",
              controller.signal,
            );
            content = JSON.stringify(word ? data : { pages: data.pages });
          } catch (e) {
            if (e.name === "AbortError") return;
            throw Error(f.name + " · " + e.message);
          }
        } else {
          if (f.size > 850000) throw Error("文本文件合计请控制在 850 KB 内。");
          try {
            content = new TextDecoder("utf-8", { fatal: true }).decode(
              await f.arrayBuffer(),
            );
          } catch {
            throw Error("文件编码无法读取，请另存为 UTF-8。");
          }
        }
        if (!active()) return;
        selected.push({ content, name: f.name, format: fileTypes[ext] });
        if (byteSize([...files, ...selected]) > 850000)
          throw Error("提取文字合计超过 850 KB，请分批导入。");
      }
      files.push(...selected);
      drawFiles();
      $(".form-error", dialog).hidden = true;
    } catch (err) {
      if (active()) showError(err);
    } finally {
      reading = false;
      readingStatus.hidden = true;
      dialog.removeEventListener("close", stop);
      area.disabled = false;
      pick.value = "";
    }
  }
  pick.onchange = () => addFiles(pick.files);
  const area = btn(
    [
      icon("upload", 24),
      h("strong", {}, "选择文件或拖到这里"),
      span("muted", "DOCX、PDF、TXT、Markdown、SRT、VTT、JSON、Scribe HTML"),
    ],
    () => pick.click(),
    "dropzone",
  );
  area.ondragover = (e) => {
    e.preventDefault();
    area.classList.add("over");
  };
  area.ondragleave = () => area.classList.remove("over");
  area.ondrop = (e) => {
    e.preventDefault();
    area.classList.remove("over");
    addFiles(e.dataTransfer.files);
  };
  function switchSource(next) {
    if (reading) return fieldError("请等待读取完成或关闭导入。");
    sound?.dispose?.();
    sound = null;
    mode = next;
    footer.replaceChildren(cancel, previewButton);
    previewButton.hidden = mode === "audio";
    preserve();
    tabs.replaceChildren(
      ...[
        ["paste", "粘贴转写", "align"],
        ["file", "导入文件", "upload"],
        ["audio", "录音转写", "sound"],
      ].map(([id, name, sym]) =>
        btn(
          name,
          () => switchSource(id),
          "plain switch-item " + (mode === id ? "active" : ""),
          sym,
        ),
      ),
    );
    if (mode === "audio") {
      sound = audioPanel(
        (busy) => {
          reading = busy;
        },
        (part) => {
          if (files.length >= 12 || byteSize([...files, part]) > 850000) {
            return fieldError(
              "当前最多合并 12 份、850 KB 文字。请先处理已有文件或缩短录音。",
            );
          }
          files.push(part);
          switchSource("file");
          toast("已生成带时间的转写草稿，请预览后确认导入");
          previewButton.focus();
        },
      );
      source.replaceChildren(sound.node);
      footer.append(...(sound.controls || []));
    } else if (mode === "paste") {
      source.replaceChildren(
        paste,
        div(
          "row paste-tools",
          format,
          spacer(),
          btn(
            "按会议拆分",
            () =>
              split({
                name: "粘贴汇编",
                format:
                  format.value === "auto"
                    ? guess(paste.value.trim())
                    : format.value,
                content: paste.value,
              }),
            "plain link sm",
            "calendar",
          ),
          btn(
            "填入示例",
            async () => {
              const packet = await api("/sample");
              if (!paste.value.trim()) {
                const data = JSON.parse(packet.parts[0].content);
                paste.value = data.turns
                  .map((t) => t.speaker + "：" + t.text)
                  .join("\n");
                title.value = packet.title;
                when.value = packet.meeting_date;
                zone.value = packet.meeting_timezone;
                format.value = "text";
                preserve();
              } else fieldError("当前已有转写，请先清空再填入示例。");
            },
            "plain link",
            "spark",
          ),
        ),
      );
    } else {
      source.replaceChildren(
        area,
        pick,
        readingStatus,
        list,
        sub(
          "DOCX 和 PDF 由当前工作台提取文字，不上传到模型，不保存原文件。单份最多 8 MB，PDF 最多 120 页。所有文字合计 850 KB。",
        ),
        sub(
          "多个文件按顺序合并到同一场。单份 TXT 或 Markdown 汇编可选“按会议拆分”，预览后分场保存。",
        ),
      );
      drawFiles();
    }
  }
  function guess(text) {
    if (/^WEBVTT/i.test(text)) return "vtt";
    if (/^\s*(?:\d+\s*)?(?:\d+:)?\d{2}:\d\d[.,]\d{3}\s+-->/.test(text))
      return "srt";
    if (/^\s*\{/.test(text)) return "json";
    return "text";
  }
  async function review() {
    if (reading) return fieldError("文件仍在读取，请稍候。");
    const current = ++order;
    preserve();
    const snapshotNow = snapshot();
    const sourceFormat =
      format.value === "auto" ? guess(paste.value.trim()) : format.value;
    const parts =
      mode === "file"
        ? [...files]
        : [{ content: paste.value, format: sourceFormat, name: "粘贴文本" }];
    if (!parts.length || parts.some((p) => !p.content.trim()))
      return fieldError(
        mode === "file" ? "请先选择转写文件。" : "请粘贴会议转写。",
      );
    if (byteSize(parts) > 850000)
      return fieldError("所有文字合计请控制在 850 KB 内。");
    const keepJsonZone =
      parts.some((p) => p.format === "json") &&
      zone.value === defaultZone() &&
      !when.value;
    const packet = {
      title: title.value.trim() || null,
      meeting_date: when.value || null,
      meeting_timezone: keepJsonZone ? null : zone.value.trim() || null,
      project_id: projectBox.value || null,
      parts,
    };
    const preview = await api("/imports/preview", packet);
    if (!dialog.open || current !== order || !source.isConnected) return;
    if (JSON.stringify(snapshotNow) !== JSON.stringify(snapshot()))
      return fieldError("输入已变化，请重新预览。");
    const names = Object.keys(preview.speakers);
    function reformat(i, format) {
      const next = { ...snapshotNow, files: [...snapshotNow.files] };
      if (snapshotNow.mode === "file")
        next.files[i] = { ...next.files[i], format };
      else next.format = format;
      S.intakeDraft = next;
      return openImport(next.project, next, true);
    }
    const contextRows = preview.parts.reduce((n, p) => {
      const m = p.speaker_md;
      return m ? n + m.labels + m.sections + m.asides + m.code : n;
    }, 0);
    const short = preview.parts.some((p) =>
      p.word?.warnings.includes("short_link"),
    )
      ? choice("已核对短文档，仅导入可见正文")
      : null;
    const save = async () => {
      if (short && !short.node.checked) {
        short.node.focus();
        return fieldError("请核对含链接的短文档，确认只保存文档中的文字。");
      }
      const result = await api("/imports", {
        ...packet,
        preview_hash: preview.preview_hash,
        idempotency_key: keyId,
      });
      S.intakeDraft = null;
      stageMedia(result.meeting_id, parts.map(recordingFile));
      toast(
        result.created
          ? "会议已导入，已生成本地摘录"
          : "这份转写已存在，已打开原会议",
      );
      navigate("meetings/" + result.meeting_id);
    };
    modal(
      "确认导入",
      group(
        h("h3", {}, preview.title),
        div(
          "row wrap",
          badge(date(preview.meeting_date)),
          badge(preview.meeting_timezone || "时区未提供"),
          badge(parts.length + " 个来源"),
        ),
        sub(
          preview.char_count.toLocaleString() +
            " 字 · " +
            (preview.segment_count - contextRows) +
            (preview.parts.some((p) => p.word || p.speaker_md)
              ? " 个正文位置 · "
              : " 段转写 · ") +
            preview.timed +
            " 个时间标记",
        ),
        datePrompts(preview, (selected) => {
          const changed = { ...snapshotNow, when: selected };
          S.intakeDraft = changed;
          openImport(changed.project, changed);
        }),
        preview.parts.map((part, i) => [
          pageBadge(part),
          wordBadge(part, parts[i]),
          headingChoice(
            part,
            preview.speaker_hints?.find((h) => h.part === i + 1),
            (format) => reformat(i, format),
          ),
          part.recording?.selection &&
            hint(
              "文件 " +
                (i + 1) +
                " 仅导入 " +
                time(part.recording.selection.start) +
                " – " +
                time(part.recording.selection.end) +
                " 范围的文字，时间仍按原文件计算。",
              "clock",
            ),
          part.skipped_blank > 0 &&
            hint(
              "文件 " +
                (i + 1) +
                " 已跳过 " +
                part.skipped_blank +
                " 条空白发言。原始行号 " +
                part.blank_rows.slice(0, 12).join("、") +
                (part.skipped_blank > 12 ? "…" : ""),
              "alert",
            ),
          part.source_format &&
            hint(
              part.recording
                ? "文件 " +
                    (i + 1) +
                    " 为语音转写草稿 · " +
                    modes[part.recording.mode] +
                    "。时间为近似值，请复听数字、承诺和姓名。未判定说话人。"
                : part.source_format === "scribe"
                  ? "已读取会议正文和议程。不会加载网页资源，文末重复摘要已略过。登记回执仅供核对。"
                  : part.source_format === "timed_segments"
                    ? "已识别带时间的分段转写，并核对正文一致。"
                    : part.source_format === "speaker_vector"
                      ? "已逐项对齐发言人和转写。附带的摘要、议程标题、分段及高亮标注不会导入。"
                      : "仅提取原始转写。文件中附带的参考摘要、问题与其他注释不会导入。",
              "shield",
            ),
        ]),
        short?.view,
        names.length > 0 &&
          div(
            "row wrap",
            names
              .slice(0, 10)
              .map((n) => badge(n + " · " + preview.speakers[n], "violet")),
            names.length > 10 && "…",
          ),
        h(
          "pre",
          "preview",
          preview.sample + (preview.char_count > 1200 ? "\n…" : ""),
        ),
        !preview.meeting_date &&
          hint("未提供会议日期，明天、下周等表述会保留原样。", "calendar"),
        preview.duplicate_id &&
          hint("会议库中已有相同内容，继续将打开已有会议。", "link"),
        hint(
          "仅保存到当前工作区，并生成本地摘录。导入不会调用模型或创建任务。",
        ),
      ),
      buttons(
        btn("返回编辑", () => openImport(projectBox.value, snapshotNow)),
        primary(
          preview.duplicate_id ? "打开已有会议" : "确认导入",
          save,
          "check",
        ),
      ),
    );
  }
  const previewButton = primary("预览导入", review, "right");
  const cancel = btn("取消", closeModal),
    footer = buttons(cancel, previewButton);
  switchSource(mode);
  modal(
    "导入会议",
    previous &&
      div(
        "recover-draft",
        span("muted", "本页有未导入的内容。"),
        spacer(),
        btn(
          "恢复上次输入",
          () => openImport(previous.project, previous),
          "plain link sm",
          "history",
        ),
        ib("close", "丢弃草稿", (b) => {
          S.intakeDraft = null;
          b.parentElement.remove();
        }),
      ),
    tabs,
    source,
    label("会议标题", title),
    div("form-grid", label("会议日期（可选）", when), label("时区", zone)),
    row(
      label("所属项目", projectBox),
      btn(
        "新建",
        () => newProject((p) => openImport(p.project_id, snapshot())),
        "btn field-add",
        "plus",
      ),
    ),
    footer,
  );
  dialog.className = "wide";
  if (previewNow) return review();
}

export function settings() {
  const token = input(S.key, {
    type: "password",
    placeholder: "本地未启用鉴权时留空",
    autocomplete: "off",
  });
  const gateway = S.gateway;
  modal(
    "工作区设置",
    div(
      "setting-box",
      row(
        icon("shield"),
        h("strong", {}, "本地优先"),
        spacer(),
        badge("v" + (S.version || "—")),
      ),
      sub(
        "转写、校正、任务和个人笔记存放在工作台。关联录音仅在本页播放。主动开始录音转写时，声音会分段交给本机服务处理，不存录音。",
      ),
    ),
    S.speech &&
      group(
        row(h("h3", {}, "录音转写"), badge("本机可用", "sea")),
        sub(S.speech.credits.join(" / ")),
      ),
    group(
      row(
        h("h3", {}, "模型连接"),
        badge(
          gateway.available ? gateway.provider + " 已配置" : "本地模式",
          gateway.available ? "sea" : "",
        ),
      ),
      sub(
        gateway.available
          ? "每次使用模型前都可预览发送范围。可选模型：" +
              gateway.models.join("、")
          : "本地摘录、问答和核对无需密钥。如需模型归纳，请设置 BOHRIUM_API_KEY 后重启，或配置 MIMO_API_KEY 后以 --mimo 启动。请勿把模型密钥填到下面的工作区密钥栏。",
      ),
    ),
    label("工作区密钥", token, "仅用于访问当前服务，在此标签页会话中保存。"),
    div(
      "setting-links",
      link("高级工作台与飞书交付", "/classic#/integrations"),
      link("接口文档", "/docs"),
    ),
    buttons(
      btn("取消", closeModal),
      primary("保存连接", () => {
        key(token.value.trim());
        closeModal();
        location.reload();
      }),
    ),
  );
}
