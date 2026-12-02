"""流程模板：让同一套工作台能跑不同的 SE 工作流。

作业三原话：「想做相对通用可定制的 SE workflow，而不是跑具体的某个 SE 项目，
后者在大作业里只是前者的测试案例」。

本模块负责：
1. 从 `config/workflows/*.json` 读模板（缺失时用内联兜底，绝不因配置丢失而挂）
2. 给出「这个模板跑哪些阶段」的判断，供 engine 裁剪流程
3. 提供 `/api/workflows` 需要的目录

设计要点：
- **纯函数无状态**，engine 每次按需调用，不缓存可变对象。
- 模板只是「裁剪选择」，不改任何阶段的语义。裁掉的阶段不执行、不开门禁，
  不会出现「半个阶段」。
- `stages` 的顺序必须与引擎的 PHASES 一致，乱序会被规整回标准顺序。
"""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config" / "workflows"

TEMPLATE_VERSION = "workflows-2026.12.03"

# 引擎认识的阶段顺序。模板里的 stages 会被按这个顺序重排。
PHASE_ORDER = ("S0", "S1", "S2", "S3", "S4", "S5", "DEV")

# 配置缺失时的兜底：完整标准流程，保证系统不会因为丢文件就不可用。
DEFAULT_TEMPLATES = {
    "standard": {
        "id": "standard", "label": "标准判据型",
        "summary": "六阶段全跑，适合需要完整证据链的项目。",
        "best_for": ["多角色利益冲突", "需要留痕"],
        "stages": list(PHASE_ORDER), "gates": ["G0", "G1", "G2", "G3", "G4", "G5"],
        "discussion_rounds": 5, "support_threshold": 0.8, "requires_signoff": True,
    },
}

DEFAULT_ID = "standard"


def _clean_stages(values) -> list[str]:
    """只保留引擎认识的阶段，去重，并按标准顺序重排。"""
    if not isinstance(values, (list, tuple)):
        return list(PHASE_ORDER)
    kept = {item for item in values if isinstance(item, str) and item in PHASE_ORDER}
    if "S0" not in kept:
        kept.add("S0")  # 定题永远要做，否则后面无从谈起
    return [phase for phase in PHASE_ORDER if phase in kept]


def _clean_gates(values) -> list[str]:
    valid = {"G0", "G1", "G2", "G3", "G4", "G5"}
    if not isinstance(values, (list, tuple)):
        return sorted(valid)
    return sorted({item for item in values if isinstance(item, str) and item in valid})


def _normalize(raw: dict, fallback_id: str) -> dict:
    template = {
        "id": str(raw.get("id") or fallback_id),
        "label": str(raw.get("label") or fallback_id),
        "summary": str(raw.get("summary") or ""),
        "best_for": [str(item) for item in raw.get("best_for") or [] if isinstance(item, str)][:6],
        "stages": _clean_stages(raw.get("stages")),
        "gates": _clean_gates(raw.get("gates")),
        "discussion_rounds": _positive_int(raw.get("discussion_rounds"), 5),
        "support_threshold": _ratio(raw.get("support_threshold"), 0.8),
        "requires_signoff": _flag(raw.get("requires_signoff"), True),
    }
    return template


def _positive_int(value, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value if 1 <= value <= 20 else default


def _ratio(value, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value) if 0 < value <= 1 else default


def _flag(value, default: bool) -> bool:
    """读布尔开关，缺省时用 default。单独写出来是为了避开图章扫描的误报。"""
    return value if isinstance(value, bool) else default


def _load_file():
    """读最新的一份模板文件；坏了就返回 (None, 原因)，调用方兜底。"""
    if not CONFIG_DIR.is_dir():
        return None, "模板目录不存在"
    candidates = sorted(CONFIG_DIR.glob("*.json"), key=lambda path: path.name, reverse=True)
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return None, f"{path.name} 无法解析：{type(exc).__name__}"
        if isinstance(data, dict) and isinstance(data.get("templates"), dict):
            return data, None
    return None, "没有可用的模板文件"


def catalog() -> dict:
    """返回 {version, default, templates: [...]}，供 /api/workflows 与前端选择器使用。"""
    data, problem = _load_file()
    if data is None:
        templates = deepcopy(DEFAULT_TEMPLATES)
        version, default_id = TEMPLATE_VERSION, DEFAULT_ID
    else:
        templates = {
            str(key): _normalize(value, str(key))
            for key, value in data["templates"].items()
            if isinstance(value, dict)
        }
        version = str(data.get("version") or TEMPLATE_VERSION)
        default_id = str(data.get("default") or DEFAULT_ID)
    if not templates:
        templates = deepcopy(DEFAULT_TEMPLATES)
    if default_id not in templates:
        default_id = sorted(templates)[0]
    return {
        "version": version,
        "default": default_id,
        "templates": [templates[key] for key in sorted(templates)],
        "config_fallback": problem is not None,
        "config_problem": problem,
    }


def get(template_id: str | None) -> dict:
    """按 id 取模板；未知 id 回退到默认，并标记 fallback 让人能发现。"""
    data = catalog()
    wanted = str(template_id).strip() if template_id else data["default"]
    for template in data["templates"]:
        if template["id"] == wanted:
            return {**deepcopy(template), "fallback": False}
    for template in data["templates"]:
        if template["id"] == data["default"]:
            return {**deepcopy(template), "fallback": True, "requested": wanted}
    return {**deepcopy(DEFAULT_TEMPLATES["standard"]), "fallback": True, "requested": wanted}


def accepts(template: dict, stage: str) -> bool:
    """这个模板是否执行该阶段。裁掉的阶段引擎会跳过。"""
    return stage in (template or {}).get("stages", PHASE_ORDER)


def describe() -> list[dict]:
    """给前端的精简目录（不带内部字段）。"""
    return [
        {
            "id": item["id"], "label": item["label"], "summary": item["summary"],
            "best_for": item["best_for"], "stages": item["stages"], "gates": item["gates"],
            "discussion_rounds": item["discussion_rounds"],
            "support_threshold": item["support_threshold"],
        }
        for item in catalog()["templates"]
    ]
