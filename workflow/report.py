"""Build a read-only Word report from exactly one public workflow snapshot."""

from io import BytesIO
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED


TEMPLATE = Path(__file__).with_name("report-template.docx")
WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
ET.register_namespace("w", WORD)
ET.register_namespace("r", "http://schemas.openxmlformats.org/officeDocument/2006/relationships")
INVALID_XML = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
ROLES = {"product": "产品席", "technology": "技术席", "evidence": "证据席", "challenger": "质疑席"}
STANCES = {"support": "赞同", "oppose": "反对", "conditional": "有条件赞同"}
VERDICTS = {"ready": "可进入试做", "conditional": "有条件可试做", "unverified": "可行性待验证", "revise": "需要修订"}


def _tag(name):
    return f"{{{WORD}}}{name}"


def _paragraph(style, value):
    p = ET.Element(_tag("p"))
    props = ET.SubElement(p, _tag("pPr"))
    ET.SubElement(props, _tag("pStyle"), {_tag("val"): style})
    run = ET.SubElement(p, _tag("r"))
    for index, line in enumerate(INVALID_XML.sub("", str(value)).splitlines() or [""]):
        if index:
            ET.SubElement(run, _tag("br"))
        ET.SubElement(run, _tag("t"), {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = line
    return p


def _sections(run):
    yield "Title", run["title"]
    yield "Subtitle", f"多智能体工作流报告　　快照 v{run['version']}"
    yield "Heading1", "原始需求"
    yield "Normal", run["idea"]
    yield "Normal", f"运行编号 {run['id']}　　当前节点 {run['node']}　{run['node_label']}"
    models = list(dict.fromkeys(a["model"] for a in run.get("attempts", []) if a.get("model")))
    if models:
        label = "本地演示模型" if all(m.startswith("demo-") for m in models) else "已记录的模型"
        yield "Caption", label + "　" + "、".join(models)
    artifacts = run["artifacts"]

    if run.get("proposals"):
        yield "Heading1", "群体讨论"
        for p in run["proposals"]:
            yield "Heading2", f"{ROLES.get(p['role'], p['role'])}　{p['title']}"
            yield "Normal", p["summary"]
        start = max((i for i, a in enumerate(artifacts) if a["kind"] == "proposals"), default=-1)
        for a in artifacts[start + 1:]:
            if a["kind"] == "review_round":
                yield "Heading2", a["title"]
                for s in a["content"].get("stances", []):
                    yield "Normal", f"{ROLES.get(s['role'], s['role'])}（{STANCES.get(s['stance'], s['stance'])}）　{s['rationale']}"
        for o in run.get("objections", []):
            yield "Normal", f"异议 {o['id']}　{o['summary']}　{o.get('resolution') or '保留待处理'}"

    if run.get("candidates"):
        yield "Heading1", "建设方向与取舍"
        for c in run["candidates"]:
            selected = "（已选定）" if c["id"] == run.get("selected_candidate_id") else ""
            yield "Heading2", c["title"] + selected
            yield "Normal", c["summary"]
            if c.get("tradeoff"):
                yield "Normal", "取舍　" + c["tradeoff"]
        recommended = next((c for c in run["candidates"] if c["id"] == run.get("recommended_candidate_id")), None)
        if recommended and run.get("recommendation_reason"):
            yield "Normal", f"AI 推荐《{recommended['title']}》。{run['recommendation_reason']}"

    current = next((a for a in reversed(artifacts) if a["kind"] in ("baseline", "specification")), None)
    if current:
        content = current["content"]
        signed = current["kind"] == "baseline"
        yield "Heading1", "已签收需求" if signed else "待确认的需求草案"
        for row in content.get("requirements", []):
            yield "Heading2", f"{row['id']}　{row['title']}"
            yield "Normal", "验收条件　" + row["acceptance"]
            yield "Caption", f"来源 {row['source_id']}　　方案版本 {content.get('plan_id', '未记录')}"
        changes = {a["id"]: a for a in artifacts if a["kind"] == "specification"}
        draft = changes.get(content.get("source_id")) if signed else current
        edits = []
        while draft and draft["content"].get("previous_spec_id"):
            previous = changes.get(draft["content"]["previous_spec_id"])
            if not previous or previous["version"] >= draft["version"]:
                break
            row_id = draft["content"]["edited_requirement_id"]
            before = next(r for r in previous["content"]["requirements"] if r["id"] == row_id)
            after = next(r for r in draft["content"]["requirements"] if r["id"] == row_id)
            fields = [f"{label}从“{before[key]}”改为“{after[key]}”。"
                      for key, label in (("title", "描述"), ("acceptance", "验收条件")) if before[key] != after[key]]
            edits.append(f"{row_id}（{previous['id']} → {draft['id']}）　" + " ".join(fields))
            draft = previous
        if edits:
            yield "Heading2", "签收前修订"
            for change in reversed(edits):
                yield "Normal", change
        if signed:
            confirm = content.get("confirmation", {})
            yield "Normal", f"确认人　{confirm.get('actor', '未记录')}。{confirm.get('note', '')}"
    else:
        yield "Normal", "此快照尚未形成需求草案。"

    report = run.get("feasibility")
    if report:
        yield "Heading1", "交付可行性"
        yield "Normal", f"{VERDICTS.get(report['verdict'], '待验证')}。本次核验覆盖设计和模拟验收，实际运行效果仍需试做验证。"
        for c in report["checks"]:
            yield "Normal", f"{'通过' if c['passed'] else '需修订'}　{c['label']}（依据 {'、'.join(c['evidence']) or '暂缺'}）"
        pending = list(dict.fromkeys(report.get("pending", []) + report.get("validation", [])))
        if pending:
            yield "Heading2", "试做时需要验证"
            for item in pending:
                yield "Normal", item


def word_report(snapshot):
    # Use the packaged Word styles and page layout. Export needs only the Python standard library.
    target = BytesIO()
    with ZipFile(TEMPLATE) as source, ZipFile(target, "w", ZIP_DEFLATED) as output:
        document = ET.Element(_tag("document"))
        body = ET.SubElement(document, _tag("body"))
        body.extend(_paragraph(style, value) for style, value in _sections(snapshot))
        original = ET.fromstring(source.read("word/document.xml"))
        body.append(original.find(f"{_tag('body')}/{_tag('sectPr')}"))
        for member in source.namelist():
            data = (ET.tostring(document, encoding="utf-8", xml_declaration=True)
                    if member == "word/document.xml" else source.read(member))
            output.writestr(member, data)
    return target.getvalue()
