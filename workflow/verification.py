"""Audit the artifacts of one delivery against the currently confirmed version."""


def review_targets(idea, brief):
    return [
        {"id": "IDEA", "text": idea},
        *({"id": f"G{i}", "text": text} for i, text in enumerate(brief.get("goals", []), 1)),
        *({"id": f"K{i}", "text": text} for i, text in enumerate(brief.get("constraints", []), 1)),
    ]


def assess_delivery(state):
    artifacts = {a["kind"]: a for a in state["artifacts"]}

    def content(kind):
        return artifacts.get(kind, {}).get("content", {})

    def ref(kind):
        return artifacts.get(kind, {}).get("id")

    checks = []

    def check(label, passed, kinds, repair):
        checks.append({"label": label, "passed": bool(passed), "evidence": [ref(k) for k in kinds if ref(k)],
                       "repair_node": repair})

    plan, rating = content("plan"), content("evaluation")
    reviews = rating.get("reviews", [])
    matching_reviews = {r.get("role") for r in reviews if (
        r.get("inputs", {}).get("plan_id") == ref("plan")
        and r.get("inputs", {}).get("plan_version") == artifacts.get("plan", {}).get("version")
        and r.get("inputs", {}).get("brief_id") == ref("brief_baseline")
        and r.get("inputs", {}).get("brief_version") == artifacts.get("brief_baseline", {}).get("version")
    )}
    check("当前方案经过产品、用户和技术三席评价，且满足放行规则",
          ref("plan") and ref("brief_baseline") and rating.get("plan_id") == ref("plan")
          and rating.get("passed") is True and len(reviews) == 3
          and matching_reviews == {"product", "user", "technology"}
          and sum(r.get("passed") is True for r in reviews) >= 2
          and not rating.get("constraint_violations") and not any(r.get("constraint_violations") for r in reviews),
          ["brief_baseline", "plan", "evaluation"], "N12")

    baseline, spec = content("baseline"), content("specification")
    rows = baseline.get("requirements", [])
    ids = {row.get("id") for row in rows}
    decision = baseline.get("confirmation", {})
    check("签收记录、需求清单和范围来自同一版建设方案",
          ref("specification") and baseline.get("source_id") == ref("specification")
          and ref("plan") and spec.get("plan_id") == baseline.get("plan_id") == ref("plan")
          and rows and len(ids) == len(rows) and all(ids) and rows == spec.get("requirements")
          and baseline.get("conditions") == spec.get("conditions")
          and decision.get("artifact_id") == ref("specification") and decision in state["decisions"],
          ["plan", "specification", "baseline"], "N14")

    fit = content("alignment")
    targets = review_targets(state["idea"], content("brief_baseline"))
    findings = fit.get("findings", []) if fit.get("baseline_id") == ref("baseline") and ref("baseline") else []
    aligned = (len(findings) == len(targets) and all(f.get("target_id") == t["id"] and f.get("text") == t["text"]
               for f, t in zip(findings, targets)))
    check("已对照原话、冻结目标和硬约束逐项检查需求",
          aligned and not any(f["status"] == "gap" for f in findings),
          ["brief_baseline", "baseline", "alignment"], "N14" if aligned else "DEV-R")

    tasks = content("implementation").get("tasks", [])
    tests = content("implementation_test").get("checks", [])
    task_by_id = {item["requirement_id"]: item for item in tasks}
    test_by_id = {item["requirement_id"]: item for item in tests}
    coverage = [{"id": r["id"], "title": r["title"], "acceptance": r["acceptance"],
                 "passed": bool(r["acceptance"].strip()) and r["title"] == task_by_id.get(r["id"], {}).get("title")
                 and r["acceptance"] == task_by_id.get(r["id"], {}).get("acceptance")
                 and test_by_id.get(r["id"], {}).get("passed") is True} for r in rows]
    check("每条已确认需求均有对应交接项与通过的模拟验收记录",
          rows and len(tasks) == len(tests) == len(ids) and set(task_by_id) == set(test_by_id) == ids
          and all(row["passed"] for row in coverage)
          and ref("implementation") and content("implementation").get("baseline_id") == ref("baseline")
          and content("implementation_test").get("implementation_id") == ref("implementation")
          and ref("implementation_test") and content("implementation_review").get("test_id") == ref("implementation_test")
          and content("implementation_review").get("baseline_id") == ref("baseline"),
          ["baseline", "implementation", "implementation_test", "implementation_review"], "DEV-C")

    issues = [c for c in checks if not c["passed"]]
    pending = list(dict.fromkeys([
        *baseline.get("conditions", []), *content("brief_baseline").get("assumptions", []),
        *plan.get("risks", []), *(f["reason"] for f in findings if f["status"] == "uncertain"),
        *(f"{s['dimension']}平均得分 {s['score']}/5，需在试做中验证。"
          for s in rating.get("scores", []) if s["score"] < 3),
    ]))
    verdict = "ready"
    if issues:
        verdict = "revise"
    elif not any(f["status"] == "covered" for f in findings) or any(
        f["target_id"].startswith("K") and f["status"] == "uncertain" for f in findings
    ):
        verdict = "unverified"
    elif pending:
        verdict = "conditional"
    repair = issues[0]["repair_node"] if issues else None
    feedback = [c["label"] for c in issues] + [f["reason"] for f in findings if f["status"] == "gap"]
    return {"verdict": verdict, "checks": checks, "coverage": coverage, "findings": findings,
            "pending": pending, "validation": plan.get("validation", []),
            "repair_node": repair, "feedback": feedback, "baseline_id": ref("baseline"),
            "assessment_model": fit.get("model"), "simulated_execution": True}
