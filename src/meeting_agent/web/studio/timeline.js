import {
  S,
  h,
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

// The default track visualizes speaking turns, not audio intensity. A real
// recording can be bound per part using local object URLs, never uploaded.
const media = new Map();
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
  clearInterval(timer);
  timer = null;
  if (current) current.pause();
  $(".play-button")?.replaceChildren(icon("play", 15, true));
}
function attach(file, part) {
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
    if (target && target.id !== S.focus) {
      S.focus = target.id;
      indicate(target);
    }
  };
  player.onended = stopReview;
  player.onpause = () => {
    $(".play-button")?.replaceChildren(icon("play", 15, true));
  };
  player.onplay = () => {
    $(".play-button")?.replaceChildren(icon("pause", 16));
  };
  media.set(part, { url, player, name: file.name, video });
  current = player;
  paint();
  toast("已在本页关联媒体，未上传文件");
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
  const duration = timed ? (last.end ?? last.start) : 0;
  const coords =
    timed && duration > 0
      ? turns.map((t) => t.start / duration)
      : turns.map((_, i) => i / turns.length);
  return { coords, duration };
}
function drawTrack(turns, coords) {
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
    const height = Math.max(10, Math.round(magnitude * fade * 100));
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
export function timeline(doc) {
  const turns = doc.turns;
  if (!turns.length) return;
  const t = S.byId.get(S.focus) || turns[0];
  const { duration, coords } = trackData(turns, t.part);
  const track = drawTrack(turns, coords);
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
