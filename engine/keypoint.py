"""关键点对读：动态出现的标志串是否覆盖期望集合，且与本次正文对齐。"""

from __future__ import annotations

from engine.catalog import get_sample, load_expected
from engine.dynamic_trace import run_dynamic
from engine.present import lines_of, table, view
from engine.segment_merge import current_arm, merge_into_dynamic


def compare_keypoints(sample_id: str, dynamic: dict | None = None) -> dict:
    meta = get_sample(sample_id)
    expected = load_expected(sample_id)
    want = list(expected.get("keypoints") or [])
    dyn = dynamic if dynamic is not None else run_dynamic(sample_id)

    # 与荷载还原同源：同一份动态迹、同一总序、同一份合并
    arm = current_arm()
    if arm:
        dyn = merge_into_dynamic(dyn, arm)
    body = str(dyn.get("payload") or "")
    raw_got = list(dyn.get("raw_keypoints") or dyn.get("keypoints") or [])
    # 关键点必须落在本次合并出的正文里；排到正文之外的不算数
    got = [k for k in raw_got if k and k in body]
    missing = [k for k in want if k not in got]
    extra = [k for k in got if k not in want]
    # 对齐：每个关键点在正文里的位置必须随正文一起正确
    unplaced = [k for k in got if body.find(k) < 0]
    ok = bool(body) and not missing and not unplaced and not extra

    label = (dyn.get("merge") or {}).get("label") or ("已选定裁决" if arm else "未选定裁决")
    rows = []
    for k in want:
        pos = body.find(k)
        rows.append([k, "命中" if k in got else "缺失", str(pos) if pos >= 0 else "-"])
    for k in extra:
        rows.append([k, "多余", str(body.find(k))])

    summary = (
        f"{meta['name']} 关键点对读：期望 {len(want)}，命中 {len(want) - len(missing)}，"
        f"缺失 {len(missing)}，多余 {len(extra)}；总序：{label if arm else '未选定'}"
    )
    out = view(
        "关键点对读",
        summary,
        lines=lines_of(
            f"对齐正文：{body or '（空）'}",
            f"缺失：{'、'.join(missing) if missing else '无'}",
            f"多余：{'、'.join(extra) if extra else '无'}",
            f"总序：{label}（{arm}）" if arm else "总序：未选定（原样对读）",
        ),
        table_data=table(["关键点", "结果", "正文位置"], rows or [["（无）", "-", "-"]]),
    )
    out.update(
        {
            "ok": ok,
            "sample_id": sample_id,
            "missing": missing,
            "got": got,
            "body": body,
            "active_arm": arm,
            "merge": dyn.get("merge"),
        }
    )
    return out
