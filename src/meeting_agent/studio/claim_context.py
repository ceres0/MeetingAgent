"""Audit the scope of a statement, including constraints elsewhere in the same turn."""

import re

from meeting_agent.studio.relation_evidence import Frame, overlap, unique_values
from meeting_agent.studio.route_checks import CLAUSE, Finding

LABELS = {
    "route_completion_limit": "原话在完成程度上保留了限制，改写可能说成全部完成。",
    "route_duration": "请检查原话是在描述当前水平，还是说明一直保持这一水平。",
    "route_superlative": "请区分属于领先者之一和独占领先位置。",
    "route_observer": "请核对这项判断是个人或团队的感受，还是已经核实的结论。",
    "route_stat_owner": "请核对数字来自行业统计还是本企业。",
    "route_factor": "请核对同一数字对应的是收入、销量还是订单等其他指标。",
    "route_possibility": "请核对原话保留的可能性，改写可能把它当成实际变化。",
}
EXCEPTION = re.compile(
    r"基本|大体|大致|接近|初步|部分|尚未|大部分|将|预计|可能|有望|或将|逐步|差不多|接近尾声"
)
PRESENT = re.compile(r"目前|当前|眼下|现阶段|截至|当期")
DURATION = re.compile(r"持续保持|一直保持|持续维持|长期维持|始终保持|始终维持|历来保持")
OBSERVATION = re.compile(r"个人(?:的)?(?:感觉|感受|看法)|直观感受|依我看|个人认为|个人觉得")
VIEW = re.compile(
    r"感受|认[为為]|观点|判断|估计|预计|据称|觉得|视角|个人|看来|看法|似乎|可能|感觉|指出|表示|提到"
)
RANK = re.compile(r"最(?:为)?[一-鿿]{1,2}|第一|唯一|首位")
MARK = re.compile(r"之一|之列|首批|一批|多家|若干|领先者中|其中")
PROBABLE = re.compile(
    r"可能(?:会)?(?:有)?(?:一定(?:的)?)?(上升|增加|减少|降低|提升|下降|提高|增长|延后|延期|下滑|推迟|延迟|减少)"
)
RESERVE = re.compile(r"可能|或|有望|存在|预计|也许|有待|将|预期|风险|不确定|恐|面临|潜在|不排除")
BASE = re.compile(r"收入|营收|订单|销量|产量|市值|利润|成本|毛利")
SECTOR = re.compile(r"行业(?:产销|销量|产量|统计|数据|需求)|全行业|全国产销|全国销量|全市场")
FIRM = re.compile(r"本公司|公司|集团|本企业")
DATA = re.compile(r"产销|销量|产量|销售量|销售额|营收|营业收入")
TOTAL = re.compile(r"累计|历年|陆续|合计")


def preserved(finding, src, dst):
    """Do not treat an inflected verb, or a repeated plan title, as a transition."""
    if finding.issue == "route_event_year":
        stem = finding.marker[-2:]
        if stem in dst:
            return True
    if finding.family == "planned_event" and finding.marker.startswith("拟"):
        if re.search(r"(?<![模虚起草比摹])拟(?!态|合|人)", dst):
            return True
    if finding.family == "planned_event" and re.search(
        "规划中|谋划|意向|考虑|拟议|拟定|准备中|力争|努力|尝试|愿景|计划中", dst
    ):
        return True
    return False


def closest(text):
    found = list(BASE.finditer(text))
    return found[-1][0].replace("营收", "收入") if found else ""


def statistics(src, dst):
    before, after = unique_values(src), unique_values(dst)
    for value, i in before.items():
        if value not in after:
            continue
        old = Frame.at(src, i, value)
        new = Frame.at(dst, after[value], value)
        if (
            re.search("预[计测估]|有望|或将", old.local)
            and not re.search(
                "预[计测估]|有望|将|计划|拟|未来|目标|或|力争|可能|估计|争取|可达|测算|展望|指引|希望|有待",
                new.local + new.after,
            )
            and overlap(old.local, new.local, 4)
            and not re.search("上限|不超过|以内|区间|范围|初步|约|预计|左右", new.local + new.after)
        ):
            yield Finding("projected_amount", "qualifier_forecast", value, "binding")
        if (
            PRESENT.search(old.local)
            and DURATION.search(new.local)
            and not DURATION.search(old.local)
            and overlap(old.local, new.local, 2)
        ):
            yield Finding("state", "route_duration", value, "binding")
        if (
            SECTOR.search(old.previous)
            and not SECTOR.search(new.previous)
            and FIRM.search(new.local)
            and not FIRM.search(old.local)
        ):
            if (
                DATA.search(new.local)
                and overlap(new.local, old.local, 2)
                and not re.search("公司(?:披露|报告|预计|表示|公告|判断)", new.local)
            ):
                yield Finding("owner_shift", "route_stat_owner", value, "binding")
        if value.endswith("%") and "占" in old.local and "占" in new.local:
            owner = closest(old.local.rsplit("占", 1)[-1])
            alternative = closest(new.previous[-30:])
            if (
                owner
                and alternative
                and owner != alternative
                and owner not in new.previous
                and not re.search("总计|分别为|分别占|其中", new.local)
            ):
                yield Finding("owner_shift", "route_factor", value, "binding")
        if (
            TOTAL.search(old.local)
            and re.search("目前|当前|现(?:有|运营|经营|存)", new.local)
            and not TOTAL.search(new.local)
            and re.search("成立|设立|开设|新建|投产", old.local)
        ):
            yield Finding("state", "route_duration", value, "binding")


def status(src, dst):
    if "完成" in src and not EXCEPTION.search(dst):
        for m in re.finditer(r"(?:基本(?:已)?|接近)完成([^,。;]{2,20})", src):
            if any(
                overlap(m[1], v, 2) for v in re.findall(r"(?:已|全部|全面)完成([^,。;]{2,20})", dst)
            ):
                yield Finding("state", "route_completion_limit", m[0][:4], "attachment")
    if "之一" in src and not MARK.search(dst):
        for m in RANK.finditer(src):
            if m[0] in dst and "之一" in src[m.end() : m.end() + 18]:
                yield Finding("ranking", "route_superlative", "之一", "attachment")
                break
    if (m := OBSERVATION.search(src)) and not VIEW.search(dst):
        if overlap(CLAUSE.split(src[m.end() :], maxsplit=1)[0], dst, 5):
            yield Finding("opinion", "route_observer", m[0], "attachment")
    if not RESERVE.search(dst):
        for m in PROBABLE.finditer(src):
            before = CLAUSE.split(src[: m.start()])[-1][-9:]
            if len(before) >= 2 and any(
                overlap(before, x, 2) for x in CLAUSE.split(dst) if m[1] in x
            ):
                yield Finding("possibility", "route_possibility", "可能", "attachment")
