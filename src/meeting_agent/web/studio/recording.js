import {
  S,
  api,
  h,
  btn,
  primary,
  group,
  sub,
  select,
  label,
  time,
  hint,
  div,
  input,
  fieldError,
  dialog,
  $,
  icon,
  showError,
  span,
  badge,
  saveFile,
} from "./ui.js";
import { readAudioDraft, chooseRange } from "./selection.js";
import { localAudio, convertAudio } from "./audio.js";

// No File or object URL is included in an import payload or persisted in storage.
const links = new WeakMap();
export const recordingFile = (part) => links.get(part);
export function rangeAction(part, done) {
  const draft = readAudioDraft(part);
  if (!draft) return null;
  return btn(
    draft.first ||
      draft.last < draft.data.cues.length - 1 ||
      draft.data.selection
      ? "调整选段"
      : "选择范围",
    () => {
      const file = links.get(part);
      chooseRange(part, file, (next) => {
        if (next && file) links.set(next, file);
        done(next);
      });
    },
    "plain sm link",
    "clock",
    { "aria-label": "选择录音范围 · " + part.name },
  );
}
export function draftDownload(part) {
  return (
    readAudioDraft(part) &&
    btn(
      "下载草稿",
      () => saveFile(part.name + ".json", part.content, "application/json"),
      "plain sm link",
      "download",
      { "aria-label": "下载带时间的转写 · " + part.name },
    )
  );
}

export const modes = {
  auto: "自动识别 · 中英文等",
  zh: "普通话 · 标点和数字",
  zh_raw: "普通话 · 保留口述数字，不加标点",
  en: "英语 · 通用模型",
  en_plus: "英语 · Parakeet",
};

export function audioPanel(onBusy, done) {
  if (
    !S.speech ||
    !["127.0.0.1", "localhost", "[::1]"].includes(location.hostname)
  ) {
    return {
      node: group(
        h("strong", {}, "未启用本机转写"),
        sub(
          "已有转写可以直接导入。要从录音生成文字，请在本机安装 speech 可选依赖，核验模型后重新启动工作台。",
        ),
        h(
          "pre",
          "preview",
          "uv sync --extra speech\n.venv/bin/meeting-agent studio-speech-setup runtime/speech --fetch\n.venv/bin/meeting-agent studio --offline --speech-dir runtime/speech",
        ),
        sub(
          "准备模型时会下载约 229 MiB。日常转写在本机完成。重启时请保留原有数据目录和端口。",
        ),
      ),
    };
  }
  let file, url, controller, decoded, state;
  const panel = div("audio-panel stack");
  const mode = select(
    S.speech.modes.map((id) => [id, modes[id]]),
    S.speech.modes[0],
  );
  const picker = input("", {
    type: "file",
    accept: "audio/*,.mp3,.wav,.m4a,.flac,.ogg",
    hidden: true,
    "aria-label": "选择录音文件",
  });
  const preview = h("audio", {
    controls: true,
    preload: "metadata",
    hidden: true,
    "aria-label": "试听本地录音",
  });
  const filename = h("strong", {}, "选择本地录音");
  const detail = span("muted", "WAV、MP3、M4A、FLAC 等，视浏览器支持情况而定");
  const choose = btn(
    [icon("sound", 24), filename, detail],
    () => picker.click(),
    "dropzone",
  );
  const status = h("div", {
    role: "status",
    "aria-live": "polite",
    class: "audio-status",
  });
  const progress = h("progress", {
    max: "1",
    value: "0",
    hidden: true,
    "aria-label": "录音转写进度",
  });
  const pause = btn("暂停", () => controller?.abort(), "btn", "pause", {
    hidden: true,
  });
  const start = primary("开始本机转写", run, "sound");
  start.disabled = true;
  const release = () => {
    preview.pause();
    preview.removeAttribute("src");
    preview.load();
    if (url) URL.revokeObjectURL(url);
    url = null;
    decoded = null;
  };
  function reset() {
    state = { pos: 0, cues: [] };
    start.textContent = "开始本机转写";
    status.textContent = "";
    progress.hidden = true;
    progress.value = 0;
    const error = $(".form-error", dialog);
    if (error) error.hidden = true;
  }
  function selectFile(next) {
    if (!next || controller) return;
    release();
    reset();
    file = next;
    url = URL.createObjectURL(file);
    preview.src = url;
    preview.hidden = false;
    filename.textContent = file.name;
    detail.textContent =
      (file.size / 1048576).toFixed(1) + " MiB · 点击更换文件";
    start.disabled = false;
  }
  picker.onchange = () => {
    selectFile(picker.files[0]);
    picker.value = "";
  };
  choose.ondragover = (e) => e.preventDefault();
  choose.ondrop = (e) => {
    e.preventDefault();
    selectFile(e.dataTransfer.files[0]);
  };
  mode.onchange = reset;
  function dispose() {
    dialog.removeEventListener("close", close);
    controller?.abort();
    release();
  }
  function close() {
    if (!dialog.open || !panel.isConnected) dispose();
  }
  dialog.addEventListener("close", close);
  function report(at, total) {
    progress.hidden = false;
    progress.value = at / total;
    status.textContent =
      "已处理 " +
      time(at / 16000) +
      " / " +
      time(total / 16000) +
      " · " +
      state.cues.length +
      " 段";
  }
  async function run() {
    if (!file || controller) return;
    if (preview.readyState < 1 && !preview.error && !/\.wav$/i.test(file.name))
      return fieldError("正在读取录音时长，请稍候再试。");
    preview.pause();
    const error = $(".form-error", dialog);
    if (error) error.hidden = true;
    if (state.pos === decoded?.frames) reset();
    const ctrl = new AbortController();
    controller = ctrl;
    const { signal } = ctrl;
    onBusy(true);
    mode.disabled = choose.disabled = true;
    pause.hidden = false;
    start.hidden = true;
    status.textContent = "正在本机读取并转换音轨…";
    let complete;
    try {
      decoded ??= await localAudio(file, preview.duration, signal);
      const content = await convertAudio(
        decoded,
        mode.value,
        S.speech.seconds,
        (language, more, blob, sig) =>
          api(
            "/imports/audio?mode=" +
              encodeURIComponent(language) +
              "&more=" +
              more,
            blob,
            "POST",
            sig,
          ),
        report,
        state,
        signal,
      );
      if (!panel.isConnected || !dialog.open || signal.aborted) return;
      complete = { name: file.name.slice(0, 200), format: "json", content };
      links.set(complete, file);
    } catch (err) {
      if (!dialog.open || !panel.isConnected) return;
      if (signal.aborted)
        status.textContent =
          "已暂停。留在本页可继续，当前片段可能仍在本机处理。";
      else {
        status.textContent =
          state.pos && state.pos < decoded?.frames
            ? "已保留完成的片段，可继续。"
            : "本次没有导入内容。";
        showError(err);
      }
    } finally {
      controller = null;
      onBusy(false);
      mode.disabled = choose.disabled = false;
      pause.hidden = true;
      start.hidden = false;
      start.textContent =
        state.pos && state.pos < decoded?.frames ? "继续转写" : "开始本机转写";
    }
    if (complete) done(complete);
  }
  panel.append(
    div(
      "row wrap",
      badge("本机识别", "sea"),
      span("muted", "先试听，再决定是否转写"),
    ),
    progress,
    status,
    choose,
    picker,
    preview,
    label("转写语言", mode),
    sub("普通录音最多 60 分钟、128 MiB。16 kHz 单声道 PCM16 WAV 最长 3 小时。"),
    hint(
      "请确认已获录音及处理授权。点击开始后，浏览器分段发送声音到本机工作台。服务不存录音，不发送给云端。确认导入后保存文字和时间。",
    ),
    sub(S.speech.credits.join(" / ")),
  );
  return { node: panel, dispose, controls: [pause, start] };
}
