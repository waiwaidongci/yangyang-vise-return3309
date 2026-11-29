"""CSV contract and controls for the shared metalworking shop's maintenance queue."""

TITLE = "共享金工坊台钳回位巡检"
DIRECTION = "局部无监督异常检测"
METHOD = "LocalOutlierFactor (novelty mode)"
SAMPLE_NAME = "桥西共享金工坊_台钳空载回位巡检.csv"
SCENARIO = {
    "organization": "桥西共享金工坊有 12 个开放工位，维护组按台钳系列管理回位读数。",
    "workflow": "值班员上传巡检台账，维护协调员查看同系列的异常读数，维修员复测并填写工单。",
    "pains": [
        "不同系列的正常操作阻力和回位用时有差别，合用一张阈值表会误报。",
        "按单项读数挑工单时，难以识别回位慢且扭矩同时偏高的记录。",
        "同一场连测的读数接近，混入拟合场与校准场后容易低估异常程度。",
    ],
    "shift": [
        "08:00 整理历史基线场次和另行采集的校准场次。",
        f"08:15 导出 {SAMPLE_NAME}，把今日空载回位读数标为 candidate。",
        "08:25 按系列用 10 个近邻评分，对照独立校准场次。",
        "08:30 将 V-100-03 的慢回位和偏高扭矩列为卡滞复测。",
        "08:35 复核 V-150-02 偏离回位基准的读数，单独登记工单。",
        "09:10 维修员回填复测读数和工单备注。",
    ],
}

FEATURES = ("return_time_ms", "peak_torque_nm", "residual_offset_mm")
COLUMNS = ("reading_id", "vise_id", "family", "session_id", "session_date", "split", *FEATURES)
SPLITS = frozenset({"baseline", "calibration", "candidate"})
# 两套回位模型：lof 为既有局部离群因子，iforest 为隔离森林对照模型。
MODELS = frozenset({"lof", "iforest"})
DEFAULT_MODEL = "lof"
MIN_BASELINE_SESSIONS = 2
MIN_CALIBRATION_SESSIONS = 5
# Input sanity bounds and resolution floors for scaling, in the CSV units.
READING_LIMITS = {
    "return_time_ms": (0.1, 60_000.0, 0.1),
    "peak_torque_nm": (0.0, 1_000.0, 0.001),
    "residual_offset_mm": (-100.0, 100.0, 0.001),
}
PARAMETERS = {
    "model": {
        "label": "回位模型", "type": "enum", "default": DEFAULT_MODEL, "choices": sorted(MODELS),
    },
    "n_neighbors": {
        "label": "同系列近邻数", "type": "int", "default": 10, "min": 2, "max": 50,
    },
    "calibration_quantile": {
        "label": "校准场次分位数", "type": "number", "default": 0.9, "min": 0.5, "max": 1.0,
    },
}
EXAMPLE_OPTIONS = {key: rule["default"] for key, rule in PARAMETERS.items()}


def resolve_options(options: dict) -> dict:
    if not isinstance(options, dict):
        raise ValueError("运行参数须为对象。")
    unknown = options.keys() - PARAMETERS.keys()
    if unknown:
        raise ValueError(f"未知运行参数：{', '.join(sorted(map(str, unknown)))}。")

    resolved = {}
    for key, rule in PARAMETERS.items():
        value = options.get(key, rule["default"])
        if rule["type"] == "enum":
            if not isinstance(value, str) or value not in MODELS:
                raise ValueError(f"{key} 须为以下模型之一：{', '.join(rule['choices'])}。")
            resolved[key] = value
            continue
        expected = (int,) if rule["type"] == "int" else (int, float)
        if type(value) not in expected or not rule["min"] <= value <= rule["max"]:
            raise ValueError(f"{key} 须为 {rule['min']} 至 {rule['max']} 之间的{rule['label']}参数值。")
        resolved[key] = value
    return resolved
