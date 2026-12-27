import {
  S,
  h,
  dialog,
  select,
  $,
  div,
  span,
  icon,
  sub,
  ib,
  btn,
  input,
  time,
  stamp,
  avatar,
  toast,
  hue,
  paint,
  scrollToTurn,
} from "./ui.js";

import { sourceWord } from "./word.js";

// The default track visualizes speaking turns, not audio intensity.
// Recording playback is page-local. Explicit transcription is a separate operation.
const media = new Map();
let replay = null;
let current = null,
  timer = null,
  tracking = false;
export function disposeMedia() {
  stopReview();
  for (const item of media.values()) {
    item.player.pause();
    item.player.removeAttribute("src");
    item.player.load();
    URL.revokeObjectURL(item.url);
  }
  media.clear();
  current = null;
  S.seek = null;
}
export function stopReview() {
  replay?.pause();
  replay = null;
  clearInterval(timer);
  timer = null;
  if (current) current.pause();
  $(".play-button")?.replaceChildren(icon("play", 15, true));
}
let queued = null;
export function stageMedia(id, files) {
  queued = files.some(Boolean) ? { id, files } : null;
}
export function connectMedia(doc) {
  const pending = queued;
  queued = null;
  if (!doc || pending?.id !== doc.meeting_id) return;
  pending.files.forEach((file, index) => {
    if (file && doc.parts[index]?.recording) attach(file, index, true);
  });
  current = media.get(doc.turns[0]?.part)?.player || null;
}
function attach(file, part, silent = false) {
  if (!file) return;
  const prev = media.get(part);
  if (prev) {
    prev.player.pause();
    URL.revokeObjectURL(prev.url);
  }
  stopReview();
  const url = URL.createObjectURL(file);
  const video =
    file.type.startsWith("video/") || /\.(mp4|mov|webm|m4v)$/i.test(file.name);
  const player = h(video ? "video" : "audio", {
    controls: true,
    preload: "metadata",
    src: url,
    playsinline: true,
  });
  const bound = S.doc.meeting_id;
  player.onloadedmetadata = () => {
    const expected = S.doc?.parts[part]?.recording?.duration;
    const initial = S.doc?.parts[part]?.recording?.selection?.start;
    if (
      S.doc?.meeting_id === bound &&
      initial &&
      player.currentTime === 0 &&
      initial < player.duration
    )
      player.currentTime = initial;
    if (
      S.doc?.meeting_id === bound &&
      expected &&
      Number.isFinite(player.duration) &&
      Math.abs(player.duration - expected) > 1.5
    )
      toast("录音时长与转写不符，请确认关联的是同一份文件。", true);
  };
  player.onerror = () => {
    if (S.doc?.meeting_id === bound && player.hasAttribute("src"))
      toast("无法播放此格式，请使用浏览器支持的媒体文件。", true);
  };
  player.ontimeupdate = () => {
    if (
      S.doc?.meeting_id !== bound ||
      tracking ||
      current !== player ||
      player.paused
    )
      return;
    const turns = S.doc.turns;
    let target;
    for (const t of turns) {
      if (t.part === part && t.start != null && t.start <= player.currentTime)
        target = t;
    }
    const caption = $(".current-caption");
    if (
      S.doc.parts[part]?.recording &&
      (!target || player.currentTime >= target.end)
    ) {
      if (caption) {
        caption.dataset.gap = "1";
        caption.hidden = false;
        caption.replaceChildren(
          span("muted", "此处没有转写 · " + time(player.currentTime)),
        );
      }
      return;
    }
    if (target && (target.id !== S.focus || caption?.dataset.gap)) {
      S.focus = target.id;
      indicate(target);
    }
  };
  player.onended = stopReview;
  player.onpause = () => {
    $(".play-button")?.replaceChildren(icon("play", 15, true));
  };
  player.onplay = () => {
    replay?.pause();
    replay = null;
    $(".play-button")?.replaceChildren(icon("pause", 16));
  };
  media.set(part, { url, player, name: file.name, video });
  current = player;
  if (!silent) {
    paint();
    toast("已在本页关联媒体，仅用于回听");
  }
}
function indicate(t) {
  if (!t) return;
  const track = $(".turn-track");
  const percent = track?.positions?.get(t.id) ?? 0;
  if (track) {
    track.style.setProperty("--position", percent + "%");
    track.setAttribute("aria-valuenow", t.id.slice(1));
    track.setAttribute("aria-valuetext", stamp(t));
  }
  const stampEl = $(".track-start");
  if (stampEl)
    stampEl.textContent = t.start != null ? time(t.start) : t.id.slice(1);
  const label = $(".current-caption");
  if (label) {
    delete label.dataset.gap;
    label.hidden = false;
    label.replaceChildren(
      avatar(t.speaker, "small"),
      h("strong", {}, t.speaker || "发言人"),
      span("caption-text", t.text),
    );
  }
  $(".transcript-item.selected")?.classList.remove("selected");
  $("#turn-" + t.id)?.classList.add("selected");
  if (S.tab === "transcript" && timer) scrollToTurn(t.id);
}
function seek(id) {
  const t = S.byId.get(id);
  if (!t) return;
  const swapped = $(".timeline")?.dataset.part !== String(t.part);
  S.focus = id;
  if (swapped && $(".timeline")) $(".timeline").replaceWith(timeline(S.doc));
  indicate(t);
  const local = media.get(t.part);
  if (current && current !== local?.player) {
    current.pause();
    current = null;
  }
  if (!local || t.start == null) return;
  current = local.player;
  if (
    current.readyState &&
    Number.isFinite(current.duration) &&
    t.start > current.duration
  ) {
    toast("该时间超过媒体长度，请核对分段文件。", true);
    return;
  }
  tracking = true;
  current.currentTime = t.start;
  tracking = false;
}
function toggle() {
  if (timer || (current && !current.paused)) {
    stopReview();
    return;
  }
  let i = Math.max(
    0,
    S.doc.turns.findIndex((t) => t.id === S.focus),
  );
  if (i >= S.doc.turns.length - 1 && !current) i = 0;
  seek(S.doc.turns[i].id);
  if (current)
    return current
      .play()
      .catch(() => toast("无法自动播放，请使用播放器控件。", true));
  $(".play-button")?.replaceChildren(icon("pause", 16));
  const doc = S.doc;
  timer = setInterval(() => {
    if (S.doc !== doc || i >= doc.turns.length - 1) {
      stopReview();
      return;
    }
    seek(doc.turns[++i].id);
    if (current) stopReview();
  }, 4500);
}
function trackData(turns, part) {
  const timed = turns.every(
    (t, i) =>
      t.part === part &&
      t.start != null &&
      (!i || t.start >= turns[i - 1].start),
  );
  const last = turns.at(-1);
  const duration = timed
    ? (S.doc.parts[part]?.recording?.duration ?? last.end ?? last.start)
    : 0;
  const coords =
    timed && duration > 0
      ? turns.map((t) => t.start / duration)
      : turns.map((_, i) => i / turns.length);
  return { coords, duration };
}
function drawTrack(turns, coords, duration) {
  // One narrow stroke per interval. Height encodes character density and
  // sentence boundaries. Colors are assigned by speaker in transcript order.
  const n = 220;
  const node = h("div", {
    class: "turn-track",
    role: "slider",
    tabindex: "0",
    "aria-label": "发言时间轴",
    "aria-valuemin": 1,
    "aria-valuemax": turns.length,
  });
  const fragment = document.createDocumentFragment();
  let j = 0;
  for (let x = 0; x < n; x++) {
    while (j < turns.length - 1 && coords[j + 1] <= x / n) j++;
    const t = turns[j];
    const start = Math.floor(coords[j] * n),
      length = Math.max(1, Math.ceil((coords[j + 1] ?? 1) * n) - start);
    const index = Math.max(
      0,
      Math.floor(((x - start) * t.text.length) / length),
    );
    const punct = /[，。？！、,.!?\s]/.test(t.text[index] || "");
    const fade = Math.min(
      1,
      0.55 + Math.min(x - start, start + length - x) * 0.12,
    );
    const magnitude = punct
      ? 0.18
      : 0.27 + 0.58 * Math.abs(Math.sin((index + 1) * 7 + t.text.length));
    const blank =
      duration &&
      S.doc.parts[t.part]?.recording &&
      ((x / n) * duration < t.start || (x / n) * duration > t.end);
    const height = blank ? 4 : Math.max(10, Math.round(magnitude * fade * 100));
    const bar = h("i", {
      class: hue(t.speaker),
      "aria-hidden": "true",
      style: "height:" + height + "%",
    });
    fragment.append(bar);
  }
  node.positions = new Map(
    turns.map((t, i) => [t.id, Math.min(100, coords[i] * 100)]),
  );
  const at = (x) => {
    const box = node.getBoundingClientRect();
    const ratio = (x - box.left) / box.width;
    return turns[
      Math.max(
        0,
        coords.findLastIndex((v) => v <= ratio),
      )
    ];
  };
  node.onpointermove = (e) => {
    const t = at(e.clientX);
    node.title =
      stamp(t) + " · " + (t.speaker || "发言") + "　" + t.text.slice(0, 55);
  };
  node.onclick = (e) => {
    const t = at(e.clientX);
    seek(t.id);
    node.setAttribute("aria-valuenow", t.id.slice(1));
    if (S.tab === "transcript") scrollToTurn(t.id);
  };
  node.onkeydown = (e) => {
    if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const index = turns.findIndex((t) => t.id === S.focus);
    const next =
      e.key === "Home"
        ? 0
        : e.key === "End"
          ? turns.length - 1
          : Math.max(
              0,
              Math.min(
                turns.length - 1,
                index + (e.key === "ArrowRight" ? 1 : -1),
              ),
            );
    node.setAttribute("aria-valuenow", next + 1);
    seek(turns[next].id);
  };
  node.setAttribute("aria-valuenow", S.focus?.slice(1) || "1");
  node.style.setProperty(
    "--position",
    (node.positions.get(S.focus) || 0) + "%",
  );
  node.append(fragment);
  return node;
}
export function canListen(turn) {
  return (
    media.has(turn.part) &&
    turn.start != null &&
    turn.end != null &&
    turn.end > turn.start
  );
}

export function groupPlayer(part) {
  const clip = media.get(part);
  if (!clip) return null;
  stopReview();
  const node = h("audio", {
    preload: "metadata",
    controls: true,
    src: clip.url,
    "aria-label": "逐段核对录音",
  });
  let until = Infinity;
  function close(force) {
    if (force !== true && dialog.open && node.isConnected) return;
    dialog.removeEventListener("close", close);
    node.pause();
    node.removeAttribute("src");
    node.load();
  }
  dialog.addEventListener("close", close);
  node.ontimeupdate = () => {
    if (node.currentTime >= until && !node.paused) {
      node.pause();
      until = Infinity;
    }
  };
  return {
    node,
    close: () => close(true),
    async play(t) {
      if (t.part !== part || !node.isConnected) return;
      node.currentTime = Math.max(0, t.start - 0.2);
      until = t.end + 0.25;
      await node.play().catch(() => toast("请核对所关联的音频文件。", true));
    },
  };
}

export function listening(turn, inline = false) {
  if (turn.start == null || turn.end == null || turn.end <= turn.start)
    return null;
  const clip = media.get(turn.part);
  if (!clip && inline) {
    const picker = input("", {
      type: "file",
      hidden: true,
      accept: "audio/*,video/*",
    });
    picker.onchange = () => {
      if (picker.files[0]) {
        attach(picker.files[0], turn.part);
        seek(turn.id);
      }
    };
    return div(
      "row wrap",
      picker,
      btn("关联原录音复听", () => picker.click(), "btn sm", "paperclip"),
      span("muted tiny", "只在本页播放"),
    );
  }
  if (!clip)
    return (
      S.doc.parts[turn.part]?.recording &&
      sub("回到发言时间轴关联对应录音，即可在此处复听。")
    );
  stopReview();
  const player = h("audio", {
    preload: "metadata",
    src: clip.url,
    "aria-label": inline ? "回听引用" : "校正时复听录音",
  });
  const state = span("muted", "");
  let stopAt = 0,
    disposed = false;
  let observer, stopTimer;
  function release() {
    if (!inline && dialog.open && player.isConnected) return;
    observer?.disconnect();
    dialog.removeEventListener("close", release);
    clearTimeout(stopTimer);
    if (replay === player) replay = null;
    disposed = true;
    player.pause();
    player.removeAttribute("src");
    player.load();
  }
  if (inline) {
    // An answer panel can disappear via routing, a fresh answer or a full repaint.
    observer = new MutationObserver(() => {
      if (!player.isConnected) release();
    });
    observer.observe(document.body, { subtree: true, childList: true });
  } else dialog.addEventListener("close", release);
  player.ontimeupdate = () => {
    if (disposed || player.paused) return;
    state.textContent = time(player.currentTime);
    if (player.currentTime >= stopAt) player.pause();
  };
  function scheduleStop() {
    clearTimeout(stopTimer);
    if (disposed || player.paused) return;
    const remaining = (stopAt - player.currentTime) * 1000;
    if (remaining < 12) player.pause();
    else stopTimer = setTimeout(scheduleStop, Math.min(remaining, 350));
  }
  player.onplaying = scheduleStop;
  player.onpause = () => {
    clearTimeout(stopTimer);
    state.textContent = "";
  };
  const play = async (extra) => {
    if (disposed || !player.isConnected) return;
    stopReview();
    replay = player;
    player.pause();
    player.currentTime = Math.max(0, turn.start - extra);
    stopAt = turn.end + extra;
    try {
      await player.play();
    } catch {
      if (!disposed) toast("未能播放本段，请核对录音格式。", true);
    }
  };
  return div(
    "row wrap listen-clip",
    player,
    btn(inline ? "回听这一句" : "复听本段", () => play(0), "btn sm", "play"),
    btn("前后各听 3 秒", () => play(3), "btn sm", "history"),
    ib("pause", "暂停复听", () => player.pause()),
    state,
  );
}

function recordingStatus(doc, t, clip) {
  const recording = doc.parts[t.part]?.recording;
  if (!recording) return;
  const gaps = [];
  let end = recording.selection?.start ?? 0;
  const last = recording.selection?.end ?? recording.duration;
  for (const turn of doc.turns) {
    if (turn.part !== t.part) continue;
    if (turn.start - end >= 5) gaps.push([end, turn.start]);
    end = turn.end;
  }
  if (last - end >= 5) gaps.push([end, last]);
  const pick = select(
    gaps.map(([a, b], i) => [String(i), time(a) + " – " + time(b)]),
    "0",
    { "aria-label": "未转写的时间段" },
  );
  const listen = async () => {
    if (!clip) return;
    stopReview();
    const [begin] = gaps[Number(pick.value)];
    current = clip.player;
    current.currentTime = Math.max(0, begin - 0.35);
    await current.play().catch(() => toast("请用播放器控制回听。", true));
  };
  return h(
    "details",
    "recording-status",
    h(
      "summary",
      {},
      recording.selection
        ? "录音选段 " + time(recording.selection.start) + " – " + time(last)
        : "录音转写 · 请核对数字与发言人",
      gaps.length > 0 && " · " + gaps.length + " 处空档",
    ),
    recording.selection &&
      sub("只有选定范围的文字参加纪要和检索。播放器仍可播放完整的本地录音。"),
    sub(
      "时间为近似定位。多人声音可能混在同一句。请核实承诺和会后内容，点击逐字稿的校正按钮可复听前后文。",
    ),
    gaps.length > 0 &&
      sub("空档是没有转写的连续 5 秒以上，可能为停顿，也可能有漏句。"),
    !clip && sub("请关联这一段的原录音，文件仅用于本页回听。"),
    !!clip &&
      gaps.length > 0 &&
      div("row wrap", pick, btn("回听空档", listen, "btn sm", "play")),
  );
}

export function timeline(doc) {
  const turns = doc.turns;
  if (!turns.length) return;
  const t = S.byId.get(S.focus) || turns[0];
  if (doc.parts.every((p) => p.word && !p.word.headings)) {
    S.seek = seek;
    return h(
      "section",
      { "aria-label": "Word 来源", class: "word-strip" },
      icon("file", 17),
      span(
        "ellipsis",
        doc.parts.length === 1
          ? doc.parts[0].name
          : doc.parts.length + " 份 Word 文档",
      ),
      btn("浏览导入原文", () => sourceWord(turns[0]), "plain link sm", "right"),
    );
  }
  const { duration, coords } = trackData(turns, t.part);
  const track = drawTrack(turns, coords, duration);
  const clip = media.get(t.part);
  const picker = input("", {
    type: "file",
    accept: "audio/*,video/*",
    hidden: true,
    onchange: (e) => attach(e.target.files[0], t.part),
  });
  const playLabel = clip ? "播放或暂停媒体" : "逐段回顾文字，每段停留约 4 秒";
  const play = btn(
    icon(timer || (current && !current.paused) ? "pause" : "play", 15, true),
    toggle,
    "play-button",
    null,
    { "aria-label": playLabel, title: playLabel },
  );
  const bind = btn(
    [
      icon("paperclip", 15),
      span(
        "attach-text",
        doc.parts.length > 1 ? "关联第 " + (t.part + 1) + " 段" : "关联录音",
      ),
    ],
    () => picker.click(),
    "bind-media",
    null,
    {
      title: "选择本地音视频，仅在浏览器中播放",
      "aria-label": "关联本地音视频",
    },
  );
  S.seek = seek;
  return h(
    "section",
    { class: "timeline", "data-part": t.part, "aria-label": "发言回顾" },
    div(
      "track-row",
      play,
      !clip && span("review-label", "逐段回顾"),
      span("track-start", duration ? time(t.start || 0) : t.id.slice(1)),
      track,
      span("track-end", duration ? time(duration) : turns.length + " 段"),
      picker,
      !clip && bind,
      clip &&
        ib("close", "解除关联", () => {
          stopReview();
          URL.revokeObjectURL(clip.url);
          media.delete(t.part);
          current = null;
          paint();
        }),
    ),
    clip && div("media-box", clip.player, sub("仅本页可见 · " + clip.name)),
    recordingStatus(doc, t, clip),
    h(
      "div",
      { class: "current-caption", hidden: !S.focus },
      S.focus && [
        avatar(t.speaker, "small"),
        h("strong", {}, t.speaker || "发言人"),
        span("caption-text", t.text),
      ],
    ),
  );
}
