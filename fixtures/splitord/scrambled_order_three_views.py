"""乱序段完成：把 beta 的 part_b 抢在 part_a 之前完成，三处必须读同一份合并。

造法：只复制动态迹文件并把 part_a / part_b 的 EVENT 块顺序对调，交给合并器，
不动样本二进制。验证点：
- 同一多段样本（规范迹）两档正文互斥且字面不同，各自只对自己的期望；
- 打乱完成次序后，每档的迹表 / 还原区 / 关键点表都读同一份合并（同源、同一正文）；
- 关键点随正文一起换边，且都落在自己那份正文里；
- 单段样本 alpha 两档都原样还原。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)


def _split_blocks(text: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    cur: list[str] | None = None
    for line in text.splitlines():
        if line.startswith("EVENT "):
            if cur:
                blocks.append(cur)
            cur = [line]
        elif line.startswith(("HEX ", "PAYLOAD ", "KEYPOINT ")):
            if cur is not None:
                cur.append(line)
            else:
                blocks.append([line])
    if cur:
        blocks.append(cur)
    return blocks


def _stage_of(block: list[str]) -> str:
    for line in block:
        if line.startswith("EVENT "):
            for tok in line[6:].split():
                if tok.startswith("stage="):
                    return tok.split("=", 1)[1]
    return ""


def _swap_stage_blocks(trace_path: Path) -> Path:
    blocks = _split_blocks(trace_path.read_text(encoding="utf-8"))
    idx_a = idx_b = None
    for i, b in enumerate(blocks):
        if _stage_of(b) == "part_a" and any(x.startswith("HEX ") for x in b):
            idx_a = i
        if _stage_of(b) == "part_b" and any(x.startswith("HEX ") for x in b):
            idx_b = i
    if idx_a is None or idx_b is None:
        raise SystemExit("trace missing part_a/part_b blocks")
    blocks[idx_a], blocks[idx_b] = blocks[idx_b], blocks[idx_a]
    # merged 是拼接产物，乱序演练里丢弃，只留构成段
    blocks = [b for b in blocks if _stage_of(b) != "merged"]
    text = "\n".join("\n".join(b) for b in blocks) + "\n"
    dst = trace_path.with_name(trace_path.stem + "-swapped.trace")
    dst.write_text(text, encoding="utf-8")
    return dst


def _views_agree(sid: str, dyn: dict, arm: str) -> tuple[bool, str]:
    from engine.keypoint import compare_keypoints
    from engine.payload_recover import recover

    rec = recover(sid, dynamic=dyn)
    keys = compare_keypoints(sid, dynamic=dyn)
    body = rec.get("got") or ""
    if rec.get("active_arm") != arm or keys.get("active_arm") != arm:
        return False, "arm mismatch"
    if (rec.get("merge") or {}) != (keys.get("merge") or {}):
        return False, "merge ledger differs between views"
    if keys.get("body") != body:
        return False, "keypoint view body differs from recovery body"
    if not rec.get("ok") or not keys.get("ok"):
        return False, "not ok"
    if any(k not in body for k in keys.get("got") or []):
        return False, "keypoint outside own body"
    return True, body


def main() -> int:
    from engine.dial_store import topic, write_dial
    from engine.dynamic_trace import run_dynamic
    from engine.payload_recover import recover
    from engine.segment_merge import extract_segments

    t = topic()
    labels = t.get("labels") or {}

    # 1) 规范迹：同一多段样本 alpha/beta，两档必须字面不同且各自正确
    canon = {}
    for arm in ("split_fifo_order", "split_len_first"):
        write_dial(arm, labels.get(arm))
        dyn = run_dynamic("beta")
        rec = recover("beta", dynamic=dyn)
        canon[arm] = rec.get("got")
        if not rec.get("ok"):
            print("canon_not_ok", arm, rec.get("got"), rec.get("want"))
            return 3
    if canon["split_fifo_order"] == canon["split_len_first"]:
        print("arms_not_distinct", canon)
        return 4
    # alpha 单段：两档都原样还原，不动
    alpha_bodies = {}
    for arm in ("split_fifo_order", "split_len_first"):
        write_dial(arm, labels.get(arm))
        rec = recover("alpha")
        alpha_bodies[arm] = rec.get("got")
        if not rec.get("ok"):
            return 5
    if alpha_bodies["split_fifo_order"] != alpha_bodies["split_len_first"]:
        print("singleton_changed", alpha_bodies)
        return 6

    # 2) 打乱完成次序：part_b 先于 part_a
    base = run_dynamic("beta")
    swapped = _swap_stage_blocks(Path(base["trace_path"]))
    dyn = dict(base)
    dyn["trace_path"] = str(swapped)
    dyn["payload"] = base.get("raw_payload") or ""
    dyn["keypoints"] = list(base.get("raw_keypoints") or [])

    segs = extract_segments(dyn)
    if not segs or segs[0]["stage"] != "part_b":
        print("swap_not_effective", [s["stage"] for s in segs])
        return 7

    for arm in ("split_fifo_order", "split_len_first"):
        write_dial(arm, labels.get(arm))
        ok, body = _views_agree("beta", dyn, arm)
        print(arm, "three_view_ok", ok, "body", repr(body))
        if not ok:
            return 8
    print("scrambled_ok", canon)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
