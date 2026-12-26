// Decode only explicitly chosen files. The server never receives container metadata.
const rate = 16000;
const maxFrames = rate * 10800;

async function waveStream(file) {
  // A common recorder format can be read by range without decoding hours into RAM.
  const bytes = await file.slice(0, 65536).arrayBuffer(),
    view = new DataView(bytes);
  const tag = (i) => view.getUint32(i);
  if (bytes.byteLength < 44 || tag(0) !== 0x52494646 || tag(8) !== 0x57415645)
    return;
  let pcm = false;
  for (let i = 12; i + 8 <= bytes.byteLength; ) {
    const length = view.getUint32(i + 4, true);
    if (tag(i) === 0x666d7420 && length >= 16 && i + 24 <= bytes.byteLength)
      pcm =
        view.getUint16(i + 8, true) === 1 &&
        view.getUint16(i + 10, true) === 1 &&
        view.getUint32(i + 12, true) === rate &&
        view.getUint16(i + 20, true) === 2 &&
        view.getUint16(i + 22, true) === 16;
    if (tag(i) === 0x64617461 && pcm) {
      const begin = i + 8;
      if (
        length % 2 ||
        !length ||
        begin + length > file.size ||
        length > 2 * maxFrames
      )
        throw Error("请核对 WAV 完整性。单声道 16 kHz PCM16 录音最长 3 小时。");
      return {
        frames: length / 2,
        slice: (a, b) => file.slice(begin + 2 * a, begin + 2 * b),
      };
    }
    i += 8 + length + (length % 2);
  }
}

export async function localAudio(file, duration, signal) {
  if (!file.size) throw Error("这份录音是空文件。");
  const direct = await waveStream(file);
  signal.throwIfAborted();
  if (direct) return direct;
  if (
    !Number.isFinite(duration) ||
    duration <= 0 ||
    duration > 3600 ||
    file.size > 128 * 1024 ** 2
  )
    throw Error(
      "浏览器需能读取时长，最多 60 分钟、128 MiB。长录音可用本机命令 studio-transcribe，或转为 16 kHz 单声道 PCM16 WAV。",
    );
  let decoded;
  try {
    const ctx = new OfflineAudioContext(1, 1, rate);
    const bytes = await file.arrayBuffer();
    signal.throwIfAborted();
    decoded = await ctx.decodeAudioData(bytes);
  } catch {
    signal.throwIfAborted();
    throw Error(
      "浏览器无法解码这份录音。请导出 WAV、MP3，或用 studio-transcribe 转写后导入 JSON。",
    );
  }
  signal.throwIfAborted();
  if (
    decoded.sampleRate !== rate ||
    !decoded.length ||
    decoded.duration > 3600 ||
    decoded.numberOfChannels > 8 ||
    Math.abs(decoded.duration - duration) > 2
  )
    throw Error("解码后的轨道数或时长异常。请在本机将文件转为 WAV 后重试。");
  const channels = Array.from({ length: decoded.numberOfChannels }, (_, i) =>
    decoded.getChannelData(i),
  );
  return {
    frames: decoded.length,
    slice(a, b) {
      const view = new DataView(new ArrayBuffer((b - a) * 2));
      for (let i = a; i < b; i++) {
        let value = 0;
        for (const channel of channels) value += channel[i];
        if (!Number.isFinite(value)) throw Error("音频中有无效采样，已停止。");
        const n = Math.round((value / channels.length) * 32768);
        view.setInt16(2 * (i - a), Math.max(-32768, Math.min(32767, n)), true);
      }
      return new Blob([view.buffer]);
    },
  };
}

export async function convertAudio(
  source,
  mode,
  seconds,
  send,
  report,
  state,
  signal,
) {
  const size = seconds * rate;
  if (!Number.isInteger(size) || seconds !== 96 || source.frames > maxFrames)
    throw Error("录音时长或服务版本不匹配。");
  while (state.pos < source.frames) {
    signal.throwIfAborted();
    const start = state.pos,
      end = Math.min(source.frames, start + size),
      more = end < source.frames;
    report(start, source.frames);
    const part = await send(mode, more, source.slice(start, end), signal);
    signal.throwIfAborted();
    const count = Math.round(part.duration * rate);
    const invalid = () => {
      throw Error("录音片段的时间不连续，请重试。");
    };
    if (
      part.studio_audio !== "v1" ||
      part.mode !== mode ||
      !Number.isSafeInteger(count) ||
      count <= 0 ||
      (more
        ? count <= 70 * rate || count > 92 * rate || count % 160 !== 0
        : count !== end - start) ||
      !Array.isArray(part.cues)
    )
      invalid();
    let cursor = 0;
    const batch = part.cues.map((c) => {
      if (
        !Number.isFinite(c.start) ||
        !Number.isFinite(c.end) ||
        c.start < cursor ||
        c.end <= c.start ||
        c.end > part.duration ||
        typeof c.text !== "string" ||
        !c.text.trim()
      )
        invalid();
      cursor = c.end;
      return {
        start: Math.round((start / rate + c.start) * 1000) / 1000,
        end: Math.round((start / rate + c.end) * 1000) / 1000,
        text: c.text,
      };
    });
    state.cues.push(...batch);
    state.pos += count;
    if (
      state.cues.length > 10000 ||
      new Blob([JSON.stringify(state.cues)]).size > 850000
    )
      throw Error("转写较长，请按议题拆分后分别导入。");
  }
  report(source.frames, source.frames);
  if (!state.cues.length)
    throw Error("未识别到发言。请试听音量，切换转写语言或检查选中的音轨。");
  return JSON.stringify({
    studio_audio: "v1",
    mode,
    duration: state.pos / rate,
    cues: state.cues,
  });
}
