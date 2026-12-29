import {
  S,
  h,
  div,
  span,
  icon,
  sub,
  btn,
  primary,
  badge,
  date,
  navigate,
  statuses,
  modal,
  closeModal,
  buttons,
} from "./ui.js";
import { termPicker } from "./terms.js";
import { correct } from "./review.js";
import { editTask } from "./tasks.js";
import { evidence } from "./assistant.js";
import { practiceReview } from "./review-answer.js";

function prepare(data) {
  S.restoreBrief = {
    packet: {
      project_id: data.project_id,
      meeting_ids: [],
      topics: [data.topic, data.issue],
      include_history: true,
    },
  };
  navigate("brief/" + data.project_id);
}

function exercise(num, glyph, name, body, action, open, done) {
  return h(
    "article",
    "tour-case",
    div(
      "row",
      span("tour-icon", icon(glyph, 19)),
      span("code tour-index", num),
      done && badge(done, "sea"),
    ),
    h("h3", {}, name),
    h("p", {}, body),
    btn([action, icon("next", 16)], open, "plain link tour-go"),
  );
}

export function tourPage() {
  const data = S.tour;
  const check = S.tasks.find((t) => t.task_id === data.check_task);
  const blocked = S.tasks.find((t) => t.task_id === data.blocked_task);
  const review = S.localChecks.get(data.latest);
  const fixed = data.corrected === 2 && data.preserved === 2;
  const current = review?.content_revision === data.latest_revision;
  const meeting = (tab = "minutes") =>
    navigate("meetings/" + data.latest + "/" + tab);
  const verify = () => {
    if (!S.drafts.has(data.latest)) S.drafts.set(data.latest, data.draft);
    meeting("verify");
  };
  const words = () => {
    S.tourAction = "terms";
    meeting("transcript");
  };
  const follow = () => {
    if (check && check.status !== "open") return editTask(check);
    S.tourAction = "follow";
    meeting();
  };
  return div(
    "directory tour-home",
    div(
      "tour-note",
      icon("shield", 17),
      "本机临时演练 · 全部为合成资料。正常停止服务后清除，请勿导入真实会议。",
    ),
    h(
      "section",
      "tour-hero",
      div(
        "tour-main",
        div(
          "tour-label",
          icon("calendar", 15),
          data.weeks + " 场周会",
          span("tour-dot", "·"),
          date(data.started) + " – " + date(data.date),
        ),
        h("h1", {}, "星程 · 门店自助取件"),
        h(
          "p",
          {},
          "两家门店已经试行了十五周。下一次评审前，核对数据，查清进度，再看试点能否扩大。",
        ),
        div(
          "row wrap",
          primary("打开阶段复盘", () => meeting(), "file"),
          btn(
            "试试逐条复核",
            () => {
              S.tourAction = "review";
              meeting("transcript");
            },
            "btn",
            "search",
          ),
          S.rewrite_limit &&
            data.rewrite_ref &&
            btn(
              "试试本机压缩",
              () => {
                S.tourAction = "rewrite";
                navigate(
                  "meetings/" + data.latest + "/transcript/" + data.rewrite_ref,
                );
              },
              "btn",
              "spark",
            ),
          btn(
            "查看项目",
            () => navigate("projects/" + data.project_id),
            "btn",
            "folder",
          ),
        ),
      ),
      h("img", {
        class: "tour-art",
        src: "/web/studio/storefront.svg",
        alt: "",
        width: 330,
        height: 218,
      }),
    ),
    div(
      "tour-title",
      h("h2", {}, "从原话到下一场会议"),
      span("muted", "随时点「演练首页」返回"),
    ),
    div(
      "tour-grid",
      exercise(
        "01",
        "shield",
        "核对两家店的数字",
        "草稿把两家店的取件成功率对调了。点“本地核对”，对照数字出处再决定是否采纳修订。",
        "打开核对稿",
        verify,
        current ? (review.accepted.size ? "已采纳" : "已核对") : null,
      ),
      exercise(
        "02",
        "edit",
        "分清店名和项目名",
        "“新城店”是地点，“星程”是项目名。查找“新城”，只勾选误写为“新城项目”的两处。",
        "逐处校词",
        words,
        fixed ? "两处已改" : data.corrected ? "请复查" : null,
      ),
      exercise(
        "03",
        "checked",
        "核实跨周承诺",
        "罗宁说通道宽度已复核。回到这句话，核实原任务和最新进展，再决定是否更新状态。",
        check?.status === "open" ? "核对进度" : "查看任务",
        follow,
        check?.status === "completed" ? "已完成" : null,
      ),
      exercise(
        "04",
        "history",
        "准备下一次评审",
        "带着试点议题和工单编号补查历史。留意第一周的验收条件，查看最近和最早的讨论。",
        "生成试点简报",
        () => prepare(data),
        null,
      ),
    ),
    h(
      "section",
      "tour-recent",
      h("h2", {}, "还有哪些事要跟进"),
      blocked &&
        btn(
          [
            icon("flag", 17),
            div(
              "tour-task",
              h("strong", {}, blocked.title),
              sub(blocked.owner + " · " + blocked.meeting_title),
            ),
            badge(
              statuses[blocked.status],
              blocked.status === "blocked" ? "gold" : "sea",
            ),
            icon("right", 16),
          ],
          () => editTask(blocked),
          "search-hit",
        ),
      btn(
        [
          icon("calendar", 17),
          span("ellipsis", "回看第一周的立项决定"),
          icon("right", 16),
        ],
        () => navigate("meetings/" + data.first),
        "search-hit",
      ),
    ),
    sub("重新启动演练服务可从头练习。练习数据与日常工作台分开。"),
  );
}

export function tourAction(doc) {
  const run = S.tourAction;
  S.tourAction = null;
  if (!run || !doc || doc.meeting_id !== S.tour?.latest) return;
  requestAnimationFrame(() => {
    if (doc !== S.doc) return;
    if (run === "review") {
      const panel = practiceReview();
      const body = modal(
        "检查三条模拟纪要",
        panel ||
          sub(
            "练习原话已有修改，无法匹配。可在逐字稿里选一段，点击「对照多轮发言」。",
          ),
        buttons(btn("关闭练习", closeModal, "plain")),
      );
      body
        .querySelector(".answer-checks button")
        ?.focus({ preventScroll: true });
    }
    if (run === "terms") termPicker("新城", correct, "星程");
    if (
      run === "rewrite" &&
      S.rewrite_limit &&
      S.byId.has(S.tour.rewrite_ref)
    ) {
      evidence(S.tour.rewrite_ref);
      document.querySelector(".quote-rewrite button")?.focus();
    }
    if (run === "follow")
      document
        .getElementById("review-lead-" + S.tour.check_task)
        ?.scrollIntoView({ block: "center" });
  });
}
