import {
  S,
  $,
  app,
  dialog,
  h,
  div,
  row,
  span,
  icon,
  btn,
  ib,
  primary,
  api,
  navigate,
  active,
  isSample,
  spacer,
  paint,
  empty,
  closeModal,
  scrollToTurn,
  colors,
} from "./ui.js";
import { openImport, newProject, settings } from "./intake.js";
import { meetingPage, meetingTools } from "./meeting.js";
import { library, projectsPage } from "./workspace.js";
import { tourPage, tourAction } from "./tour.js";
import { inquiryPage, fromInquiry } from "./inquiry.js";
import { briefPage, fromBrief } from "./brief.js";
import { reviewRoute } from "./backlog.js";
import { searchBox, fromSearch } from "./archive.js";
import { taskPage } from "./tasks.js";
import { assistant, restoreJobs } from "./assistant.js";
import { connectMedia, disposeMedia, stopReview } from "./timeline.js";

const pages = {
  tour: ["演练首页", "spark", tourPage],
  library: ["会议库", "library", library],
  tasks: ["行动跟进", "checked", taskPage],
  inquiry: ["跨会调查", "target", inquiryPage],
  brief: ["会前简报", "calendar", briefPage],
  projects: ["项目空间", "folder", projectsPage],
};
function nav() {
  const selected = S.page === "meetings" ? "library" : S.page;
  const count = S.tasks.filter(active).length;
  const rows = S.meetings.filter((m) => !m.archived).slice(0, 6);
  return h(
    "aside",
    {
      class: "sidebar " + (S.mobile ? "mobile-open" : ""),
      "aria-label": "工作区导航",
    },
    div(
      "brand-row",
      btn(
        [
          h("img", {
            src: "/web/studio/mark.svg",
            width: 33,
            height: 33,
            alt: "",
          }),
          h("strong", {}, "会迹"),
        ],
        () => navigate("library"),
        "brand",
        null,
        { "aria-label": "会迹 · 打开会议库" },
      ),
      spacer(),
      ib("side", "收起侧栏", toggleSidebar, "collapse-nav", 17),
    ),
    btn(
      "导入会议",
      () => openImport((S.page === "projects" && S.id) || ""),
      "btn primary new-meeting",
      "plus",
    ),
    btn(
      [
        icon("search", 16),
        "搜索",
        spacer(),
        h("kbd", {}, navigator.platform.includes("Mac") ? "⌘ K" : "Ctrl K"),
      ],
      searchBox,
      "find-btn",
      null,
      { "aria-label": "搜索工作区" },
    ),
    h(
      "nav",
      "nav-list",
      Object.entries(pages)
        .filter(([id]) => id !== "tour" || S.tour)
        .map(([id, [label, symbol]]) =>
          btn(
            [
              icon(symbol, 18),
              label,
              spacer(),
              id === "tasks" && count > 0 && span("nav-number", count),
            ],
            () => navigate(id),
            "nav-btn " + (selected === id ? "active" : ""),
            null,
            {
              "aria-label": label,
              "aria-current": selected === id ? "page" : null,
            },
          ),
        ),
    ),
    div(
      "sidebar-scroll",
      S.projects.length > 0 && [
        div(
          "side-label",
          "我的项目",
          spacer(),
          ib("plus", "新建项目", () => newProject(), "", 15),
        ),
        ...S.projects
          .slice(0, 5)
          .map((p, i) =>
            btn(
              [
                span("project-dot " + colors[i % colors.length]),
                span("ellipsis", p.name),
              ],
              () => navigate("projects/" + p.project_id),
              "recent " + (p.project_id === S.id ? "active" : ""),
            ),
          ),
      ],
      div("side-label", "最近会议"),
      rows.length
        ? rows.map((m) =>
            btn(
              [icon("file", 15), span("ellipsis", m.title)],
              () => navigate("meetings/" + m.meeting_id),
              "recent " + (S.id === m.meeting_id ? "active" : ""),
              null,
              { title: m.title },
            ),
          )
        : btn(
            [icon("sound", 16), span("ellipsis", "拾光 App 2.4 发布评审")],
            () => navigate("meetings/sample"),
            "recent " + (isSample() ? "active" : ""),
          ),
      rows.length > 0 &&
        btn(
          "查看全部会议",
          () => navigate("library"),
          "plain subtle sm",
          "right",
        ),
    ),
    div(
      "nav-footer",
      btn(
        [
          span("profile", icon("screen", 17)),
          div(
            "profile-text",
            h("strong", {}, "本地工作区"),
            span("muted", span("online"), "已连接 · v" + S.version),
          ),
          spacer(),
          icon("settings", 17),
        ],
        settings,
        "workspace-btn",
        null,
        { "aria-label": "工作区设置" },
      ),
    ),
  );
}
function toggleSidebar() {
  if (innerWidth <= 800) {
    S.mobile = !S.mobile;
  } else S.collapsed = !S.collapsed;
  paint();
}
function topbar() {
  const meeting = S.page === "meetings";
  const breadcrumb = meeting ? "会议库" : pages[S.page][0];
  return h(
    "header",
    "topbar",
    ib("menu", "打开菜单", toggleSidebar, "mobile-only"),
    S.collapsed && ib("side", "展开侧栏", toggleSidebar, "desktop-only"),
    S.tour
      ? btn(
          [icon("spark", 16), S.page === "tour" ? "离线演练" : "演练首页"],
          () => navigate("tour"),
          "tour-link",
          "",
          { "aria-label": "返回演练首页" },
        )
      : div(
          "crumbs",
          meeting
            ? btn(
                "会议库",
                () => navigate("library"),
                "plain breadcrumb",
                "library",
              )
            : span("breadcrumb", icon(pages[S.page][1], 16), breadcrumb),
          meeting && [icon("right", 13), span("here", "会议详情")],
        ),
    spacer(),
    meeting ? meetingTools() : ib("search", "搜索", searchBox),
  );
}
function render() {
  if (restoreRail && (S.doc !== restoreRail || S.assistant)) restoreRail = null;
  const meeting = S.page === "meetings";
  const detail = meeting && S.doc;
  app.replaceChildren(
    div(
      "shell " +
        (S.collapsed ? "collapsed " : "") +
        (S.mobile ? "menu-open " : "") +
        (meeting && S.assistant ? "rail-open" : ""),
      nav(),
      S.mobile &&
        btn("", toggleSidebar, "overlay left-overlay", null, {
          "aria-label": "关闭菜单",
        }),
      div(
        "workspace",
        topbar(),
        h(
          "main",
          { id: "main", tabindex: "-1" },
          detail ? meetingPage() : pages[S.page][2](),
        ),
      ),
      detail &&
        S.assistant && [
          btn(
            "",
            () => {
              S.assistant = false;
              paint();
            },
            "overlay rail-overlay",
            null,
            { "aria-label": "关闭侧栏" },
          ),
          assistant(),
        ],
    ),
  );
  document.title = (detail ? S.doc.title : pages[S.page][0]) + " · 会迹";
}
S.render = render;
async function load() {
  const ticket = ++S.loading;
  closeModal();
  const previous = S.doc;
  const url = location.hash ? location.hash.slice(1) : location.pathname;
  const [page, id, tab, focus] = url.split("/").filter(Boolean);
  try {
    const state = await api("/library");
    if (ticket !== S.loading) return;
    const landing = !page || page === "index.html";
    const openFirst =
      landing && !state.tour
        ? state.meetings.find((m) => !m.archived)?.meeting_id || "sample"
        : null;
    const target =
      page === "meetings" && /^m_[\da-f]{32}$|^sample$/.test(id)
        ? id
        : openFirst;
    const doc = target
      ? await api("/meetings/" + encodeURIComponent(target))
      : null;
    if (ticket !== S.loading) return;
    const same = target && target === previous?.meeting_id;
    if (!same || doc?.content_revision !== previous?.content_revision) {
      S.chapterStart = null;
      S.chaptersOpen = false;
      S.answerRefs = S.answerReturn = S.literalFocus = null;
    }
    if (!same) {
      disposeMedia();
      S.unsent = "";
      S.rail = "ask";
      S.transcriptPage = 0;
      S.pages = {};
      S.transcriptFilter = "";
      S.bookmarks = false;
      S.speaker = "";
      S.focus = null;
      S.tab = "minutes";
      S.mode = doc?.ai_minutes ? "ai" : "local";
      S.assistant = innerWidth >= 1090;
    } else stopReview();
    if (S.carryQuestion) {
      if (target && S.carryQuestion.id === target) {
        S.unsent = S.carryQuestion.question;
        S.assistant = true;
        S.askMode = "local";
        S.rail = "ask";
        S.chapterStart = null;
      }
      S.carryQuestion = null;
    }
    if (S.id !== id || page !== S.page) {
      S.libraryProject = "";
      S.libraryQuery = "";
      S.libraryFilter = "all";
    }
    Object.assign(S, {
      tour: null,
      ...state,
      doc,
      page: target
        ? "meetings"
        : state.tour && (landing || page === "tour")
          ? "tour"
          : Object.hasOwn(pages, page) && page !== "tour"
            ? page
            : "library",
      id: target || id || "",
      mobile: false,
    });
    connectMedia(doc);
    fromSearch(doc, focus);
    fromBrief(doc, focus);
    fromInquiry(doc, focus);
    if (!S.gateway.models.includes(S.model))
      S.model = S.gateway.models[0] || "";
    if (doc) {
      if (["minutes", "transcript", "verify", "notes"].includes(tab))
        S.tab = tab;
      S.byId = new Map(doc.turns.map((t) => [t.id, t]));
      if (focus && S.byId.has(focus)) {
        if (tab === "transcript" && innerWidth < 1090) S.assistant = false;
        S.focus = focus;
        S.transcriptFilter = "";
        S.bookmarks = false;
        S.speaker = "";
      }
      restoreJobs(doc);
    }
    reviewRoute(doc);
    const pos = same ? $("#main")?.scrollTop : 0;
    render();
    tourAction(doc);
    if (pos) $("#main").scrollTop = pos;
    if (focus && S.byId?.has(focus)) scrollToTurn(focus);
  } catch (error) {
    if (ticket !== S.loading) return;
    if (error.status === 401) {
      app.replaceChildren(
        empty(
          "连接工作区",
          "输入服务端配置的工作区密钥，开始访问会议。",
          primary("工作区设置", settings, "settings"),
          "shield",
        ),
      );
      settings();
    } else {
      console.error("Meeting Studio", error.name, error.message);
      app.replaceChildren(
        empty(
          "无法打开工作区",
          error.message,
          row(
            btn("会议库", () => navigate("library")),
            primary("重试", load),
          ),
          "alert",
        ),
      );
    }
  }
}
// A desktop rail becomes a blocking drawer when the window narrows. Keep
// active conversations, drafts and evidence open, never cover work with an idle rail.
let restoreRail = null;
const narrow = window.matchMedia("(max-width:1089px)");
narrow.addEventListener("change", ({ matches }) => {
  if (matches) {
    restoreRail = null;
    if (
      S.doc &&
      S.assistant &&
      S.rail === "ask" &&
      !S.messages.length &&
      !S.unsent &&
      !document.activeElement?.closest(".assistant")
    ) {
      restoreRail = S.doc;
      S.assistant = false;
      paint();
    }
  } else {
    const restore = !!restoreRail && restoreRail === S.doc && !S.assistant;
    restoreRail = null;
    if (restore) {
      S.assistant = true;
      paint();
    }
  }
});
window.addEventListener("studio-load", load);
window.addEventListener("hashchange", load);
window.addEventListener("pagehide", () => {
  S.loading++;
  disposeMedia();
});
window.addEventListener("pageshow", (e) => {
  if (e.persisted) load();
});
window.addEventListener("keydown", (event) => {
  if (dialog.open || !S.version) return;
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    searchBox();
  }
  if (event.key === "Escape" && S.mobile) toggleSidebar();
  else if (event.key === "Escape" && S.assistant && innerWidth < 1090) {
    S.assistant = false;
    paint();
  }
});
dialog.addEventListener("click", (event) => {
  if (event.target !== dialog) return;
  const r = dialog.getBoundingClientRect();
  if (
    event.clientX < r.left ||
    event.clientX > r.right ||
    event.clientY < r.top ||
    event.clientY > r.bottom
  )
    dialog.close();
});
$("#skip").onclick = (e) => {
  e.preventDefault();
  $("#main")?.focus();
};
load();
