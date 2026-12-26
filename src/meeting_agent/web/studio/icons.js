// Compact, single-stroke interface glyphs. All paths are static application data.
const paths = {
  plus: "M12 5v14M5 12h14",
  close: "m6 6 12 12M6 18 18 6",
  back: "M20 12H4m7-7-7 7 7 7",
  right: "m9 6 6 6-6 6",
  down: "m6 9 6 6 6-6",
  next: "M4 12h16m-7-7 7 7-7 7",
  leave: "M6 18 18 6M6 6h12v12",
  up: "M12 20V4m-7 7 7-7 7 7",
  search: "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0ZM16 16l5 5",
  check: "m4 12 5 5L20 6",
  checked:
    "M21 11v6a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V6a3 3 0 0 1 3-3h9M8 10l4 4 9-10",
  library:
    "M5 8a1 1 0 0 0-1 1l1 10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2l1-10a1 1 0 0 0-1-1H5ZM7 5h10M9 2h6m-5 10h4",
  inbox:
    "M4 5h16l2 10v4a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-4L4 5Zm-2 9h6l1 3h6l1-3h6",
  grid: "M4 3h5a1 1 0 0 1 1 1v6H3V4a1 1 0 0 1 1-1Zm10 0h6a1 1 0 0 1 1 1v6h-7ZM3 14h7v7H4a1 1 0 0 1-1-1Zm11 0h7v6a1 1 0 0 1-1 1h-6Z",
  folder:
    "M3 7V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Zm0 3h18",
  spark:
    "M11 3c-.5 6-2.5 8-9 9 6.5 1 8.5 3 9 9 1-6 3-8 9-9-6-1-8-3-9-9ZM19 2v5m-2.5-2.5h5",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 6v6l4 2",
  history: "M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v5l3 2",
  calendar:
    "M7 3v4m10-4v4M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM3 10h18M7 14h2m4 0h2m-8 3h2",
  people:
    "M14 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM3 20v-1a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v1m0-16a4 4 0 0 1 0 8m2 3a5 5 0 0 1 2 4v1",
  user: "M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM5 20v-1a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v1",
  upload: "M12 16V3m-5 5 5-5 5 5M4 14v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5",
  download: "M12 3v12M7 10l5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4",
  copy: "M10 8h9a2 2 0 0 1 2 2v10a1 1 0 0 1-1 1H10a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2ZM4 16a2 2 0 0 1-1-2V5a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2",
  file: "M5 4a2 2 0 0 1 2-2h7l5 5v13a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4Zm9-2v6h5M9 12h6m-6 4h5",
  edit: "M13 5 19 11M4 20l5-1 12-12a2 2 0 0 0 0-3l-1-1a2 2 0 0 0-3 0L5 15l-1 5Zm8 0h9",
  side: "M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Zm4 0v16",
  star: "m12 3 2.9 5.7 6.3.9-4.6 4.5 1.1 6.4-5.7-3-5.7 3 1.1-6.4-4.6-4.5 6.3-.9Z",
  bookmark: "M6 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16l-6-4Z",
  menu: "M4 6h16M4 12h16M4 18h16",
  more: "M5 12h.1M12 12h.1M19 12h.1",
  sound: "M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4",
  play: "M7 4v16l13-8Z",
  pause: "M7 5v14m10-14v14",
  paperclip:
    "m20 12-8.4 8.5a6 6 0 0 1-8.5-8.5L13 2.5a4 4 0 0 1 5.7 5.7L9.4 17.5a2 2 0 0 1-2.8-2.8L15 6",
  bell: "M4 17h16l-2-3V9a6 6 0 0 0-12 0v5l-2 3Zm6 3a2 2 0 0 0 4 0",
  settings:
    "M9 4 10 2h4l1 2 2 1h3l2 4-2 2v2l2 2-2 4h-3l-2 1-1 2h-4l-1-2-2-1H4l-2-4 2-2v-2L2 9l2-4h3Zm6.5 8a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0Z",
  shield: "M12 2 4 5v6c0 6 3 8 8 11 5-3 8-5 8-11V5Zm-4 9 3 3 5-5",
  flag: "M5 22V4c4-4 10 3 15 0v11c-5 3-11-4-15 0",
  alert:
    "M10.5 4 2 19a1 1 0 0 0 1 1h18a1 1 0 0 0 1-1L13.5 4a1.8 1.8 0 0 0-3 0ZM12 10v4m0 3h.1",
  align: "M4 5h16M4 10h11M4 15h16M4 20h9",
  chat: "M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-9l-6 3v-3a2 2 0 0 1-1-2V6a2 2 0 0 1 2-2Zm2 5h10M7 13h6",
  circle: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z",
  done: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM8 12l3 3 5-6",
  idea: "M9 17v-1a7 7 0 1 1 6 0v1Zm1 4h4",
  archive: "M3 4h18v4H3Zm2 4v12h14V8m-10 4h6",
  link: "M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2",
  arrowTurn: "M20 5v8H5m5-5-5 5 5 5",
  screen: "M4 4h16a1 1 0 0 1 1 1v11H3V5a1 1 0 0 1 1-1Zm8 12v4m-5 0h10",
  target:
    "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0Z",
};
export function icon(name, size = 18, fill = false) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const path = document.createElementNS(svg.namespaceURI, "path");
  for (const [key, value] of Object.entries({
    viewBox: "0 0 24 24",
    width: size,
    height: size,
    stroke: "currentColor",
    "stroke-width": name === "more" || name === "pause" ? 3.3 : 1.75,
    fill: fill ? "currentColor" : "none",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": true,
  }))
    svg.setAttribute(key, value);
  path.setAttribute("d", paths[name] || paths.circle);
  svg.append(path);
  return svg;
}
