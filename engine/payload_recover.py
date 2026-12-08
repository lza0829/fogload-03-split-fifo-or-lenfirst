"""荷载还原：从动态迹拼出正文，并与期望对读。"""

from __future__ import annotations

from engine.catalog import get_sample, load_expected
from engine.dynamic_trace import run_dynamic
from engine.present import lines_of, table, view
from engine.segment_merge import expected_payload_for_arm, merge_into_dynamic, current_arm


def recover(sample_id: str, dynamic: dict | None = None) -> dict:
    meta = get_sample(sample_id)
    expected = load_expected(sample_id)
    dyn = dynamic if dynamic is not None else run_dynamic(sample_id)

    # 同一份动态迹只落一次合并，还原区与关键点表都读这份
    arm = current_arm()
    if arm:
        dyn = merge_into_dynamic(dyn, arm)
    canonical = (expected.get("payload_text") or "").strip()
    want = (expected_payload_for_arm(dyn, arm, canonical) or "").strip()
    got = (dyn.get("payload") or "").strip()
    match = bool(got) and got == want

    singleton = False
    merge = dyn.get("merge") if isinstance(dyn.get("merge"), dict) else None
    if merge:
        singleton = bool(merge.get("singleton"))
    else:
        segs = dyn.get("merge_segments") or []
        if isinstance(segs, list) and len(segs) == 1:
            singleton = True

    label = (merge or {}).get("label") or ("已选定裁决" if arm else "未选定裁决")
    summary = (
        f"{meta['name']} 荷载还原{'一致' if match else '不一致'}；"
        f"得到长度 {len(got)}，期望长度 {len(want)}；"
        f"总序：{label if arm else '未选定（原样还原）'}"
    )
    rows = [
        ["样本", meta["name"]],
        ["是否一致", "是" if match else "否"],
        ["生效总序", f"{label}（{arm}）" if arm else "未选定"],
        ["分段数", str(len((merge or {}).get("segments") or []) or "（单段/无）")],
        ["动态阶段数", str(len(dyn.get("events") or []))],
    ]
    if singleton:
        rows.append(["单段样本", "原样还原（两档不改写）"])
    if merge and merge.get("order"):
        label_txt = merge.get("label") or arm
        rows.append(["合并段序", f"（{label_txt}）" + " → ".join(merge.get("order") or [])])
    out = view(
        "荷载还原",
        summary,
        lines=lines_of(
            f"还原正文：{got or '（空）'}",
            f"期望正文：{want or '（空）'}",
            *(
                [f"合并段序：{' → '.join((merge or {}).get('order') or [])}"]
                if merge and merge.get("order")
                else []
            ),
            "来源：动态调试迹里的分段与 PAYLOAD 行，共用同一份合并结果",
        ),
        table_data=table(["项", "内容"], rows),
    )
    out.update(
        {
            "ok": match,
            "sample_id": sample_id,
            "got": got,
            "want": want,
            "dynamic": dyn,
            "merge": merge,
            "active_arm": arm,
            "policy_applied": bool(arm),
            "singleton": singleton,
        }
    )
    return out
