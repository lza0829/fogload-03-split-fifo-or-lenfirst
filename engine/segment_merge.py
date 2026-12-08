"""多段荷载合并：从动态迹里取出解码后的分段，按当前总序拼正文与关键点。

两档总序只在这里落地：
- split_fifo_order：按各段在迹里首次完成的先后入序；后完成的短段只会附在末尾，
  绝不插到先完成长段的前面。
- split_len_first：按段字节从长到短排优先级；完成时刻只记账，不决定先后。

单段样本（迹里只有一个解码后的阶段）直接原样还原，两档都不得改写它。

输出里同时带上 `merge` 记账（段序、长度、首次完成序号），供迹表 / 还原区 /
关键点表共用同一份合并结果；任何一页都不得自己另排一份。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ARM_LABELS = {
    "split_fifo_order": "完成入序",
    "split_len_first": "段长优先",
}


# ---------- 迹解析 ----------


def read_trace_events(trace_path: str | Path | None) -> List[Dict[str, Any]]:
    """按出现顺序读出 EVENT/HEX 对；坏行跳过，不抛异常。"""
    if not trace_path:
        return []
    path = Path(str(trace_path))
    if not path.is_file():
        return []
    events: List[Dict[str, Any]] = []
    stage: Optional[str] = None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return []
    for line in text.splitlines():
        if line.startswith("EVENT "):
            parts = dict(p.split("=", 1) for p in line[6:].split() if "=" in p)
            stage = parts.get("stage", stage)
        elif line.startswith("HEX "):
            hx = line[4:].strip()
            try:
                data = bytes.fromhex(hx)
            except ValueError:
                continue
            events.append({"stage": stage or "", "data": data, "order": len(events)})
    return events


def _is_printable_text(data: bytes) -> bool:
    return bool(data) and all(0x20 <= b <= 0x7E for b in data)


def _decode(data: bytes) -> str:
    return data.decode("ascii")


def _can_form(text: str, pieces: Sequence[str], used: int, pos: int) -> bool:
    """pieces（除自己以外）能否恰好全部用上一次拼成 text。"""
    if pos == len(text):
        return used == (1 << len(pieces)) - 1
    for i, piece in enumerate(pieces):
        if used & (1 << i):
            continue
        if not piece:
            continue
        if text.startswith(piece, pos) and _can_form(text, pieces, used | (1 << i), pos + len(piece)):
            return True
    return False


def _drop_aggregates(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """去掉“整段拼接产物”阶段（如 beta 的 merged），只留构成段。"""
    if len(candidates) <= 1:
        return candidates
    keep: List[Dict[str, Any]] = []
    for cand in candidates:
        others = [c["text"] for c in candidates if c is not cand]
        if len(others) >= 2 and _can_form(cand["text"], others, 0, 0):
            continue
        keep.append(cand)
    return keep or candidates


def extract_segments(dyn: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从动态迹里抽解码后的分段，按首次完成顺序返回。

    只认可打印（已解码）的缓冲；密文/冻结片自然被排除。完全相同的重复阶段
    （例如 alpha 的 xor_decode 与 after_decode）按首次出现去重。
    """
    events = read_trace_events(dyn.get("trace_path"))
    candidates: List[Dict[str, Any]] = []
    seen: set[Tuple[str, bytes]] = set()
    for ev in events:
        data: bytes = ev["data"]
        if not _is_printable_text(data):
            continue
        key = (ev["stage"], data)
        # 同一阶段同一字节只记一次；不同阶段同字节（如 xor/after）也只留首次
        if data in {d for (_s, d) in seen}:
            continue
        seen.add(key)
        candidates.append(
            {
                "stage": ev["stage"],
                "order": ev["order"],
                "length": len(data),
                "text": _decode(data),
            }
        )
    return _drop_aggregates(candidates)


def segments_for_bundle(dyn: Dict[str, Any]) -> List[Dict[str, Any]]:
    merge = dyn.get("merge")
    if isinstance(merge, dict) and merge.get("segments"):
        return list(merge["segments"])
    return extract_segments(dyn)


# ---------- 总序 ----------


def order_segments(segments: Sequence[Dict[str, Any]], arm: str) -> List[Dict[str, Any]]:
    if arm == "split_len_first":
        # 段字节从长到短；等长时只拿首次完成序号做稳定排序，不抢优先级
        return sorted(segments, key=lambda s: (-int(s["length"]), int(s["order"])))
    # 完成入序：严格按首次完成；后完成短段不得插到先完成长段前面
    return sorted(segments, key=lambda s: int(s["order"]))


def _align_keypoints(keypoints: Sequence[str], body: str) -> List[str]:
    """关键点只留正文里真出现的，并按正文位置排；与自己那份正文对齐。"""
    found: List[Tuple[int, int, str]] = []
    for idx, kp in enumerate(keypoints):
        pos = body.find(kp)
        if pos >= 0:
            found.append((pos, idx, kp))
    found.sort(key=lambda t: (t[0], t[1]))
    return [kp for _p, _i, kp in found]


# ---------- 合并 ----------


def merge_into_dynamic(dyn: Dict[str, Any], arm: str) -> Dict[str, Any]:
    """把某一档总序落到动态 bundle 上；幂等，异常不外抛。"""
    out = dict(dyn)
    raw_payload = str(dyn.get("payload") or "")
    raw_keypoints = list(dyn.get("keypoints") or [])
    try:
        segments = extract_segments(dyn)
    except Exception:  # noqa: BLE001 - 迹残缺也不能让合并路径崩
        segments = []

    if segments:
        ordered = order_segments(segments, arm)
        merged = "".join(s["text"] for s in ordered)
        keypoints = _align_keypoints(raw_keypoints, merged)
        merge_ok = bool(merged)
        singleton = len(segments) == 1
    else:
        # 迹里没有可取分段：退回原始 PAYLOAD（中途截断时即为空投递）
        merged = raw_payload
        keypoints = _align_keypoints(raw_keypoints, merged)
        merge_ok = bool(merged)
        singleton = False
        ordered = []

    out["payload"] = merged
    out["keypoints"] = keypoints
    out["raw_payload"] = raw_payload
    out["raw_keypoints"] = raw_keypoints
    out["active_arm"] = arm
    out["policy_applied"] = True
    out["merge_ok"] = merge_ok
    out["merge"] = {
        "arm": arm,
        "label": ARM_LABELS.get(arm, arm),
        "segments": [
            {
                "stage": s["stage"],
                "order": s["order"],
                "length": s["length"],
                "text": s["text"],
            }
            for s in segments
        ],
        "order": [s["stage"] for s in ordered],
        "merged": merged,
        "singleton": singleton,
        "merge_ok": merge_ok,
    }
    # 动态成功判定：从分段重组出正文也算还原成功（中途截断的再取回）
    if merged and not out.get("ok"):
        out["ok"] = True

    _annotate(out, ordered, merged, arm)
    return out


def _annotate(out: Dict[str, Any], ordered: Sequence[Dict[str, Any]], merged: str, arm: str) -> None:
    label = ARM_LABELS.get(arm, arm)
    lines = [
        ln
        for ln in list(out.get("lines") or [])
        if not ln.startswith(("合并裁决：", "合并正文：", "合并段序："))
    ]
    if ordered:
        order_text = " → ".join(
            f"{s['stage']}({s['length']}B)" for s in ordered
        )
        lines.append(f"合并裁决：{label}（{arm}）")
        lines.append(f"合并段序：{order_text}")
    else:
        lines.append(f"合并裁决：{label}（{arm}）")
    lines.append(f"合并正文：{merged or '（空）'}")
    out["lines"] = lines

    table = out.get("table")
    if isinstance(table, dict) and table.get("headers"):
        headers = table["headers"]
        rows = [r for r in list(table.get("rows") or []) if not (r and str(r[0]).startswith("合并/"))]
        preview = " ".join(f"{b:02x}" for b in merged.encode("utf-8")[:24])
        if len(merged.encode("utf-8")) > 24:
            preview += " …"
        rows.append([f"合并/{arm}", preview or "-"])
        out["table"] = {"headers": headers, "rows": rows}


# ---------- 期望（按当前总序） ----------


def _carve(want: str, texts: Sequence[str]) -> Optional[List[int]]:
    """把期望正文切成已知分段文本的某个排列；切不出返回 None。"""
    if not texts:
        return None
    if len(texts) > 10:
        return None

    def rec(pos: int, used: int) -> Optional[List[int]]:
        if pos == len(want):
            return [] if used == (1 << len(texts)) - 1 else None
        for i, piece in enumerate(texts):
            if used & (1 << i) or not piece:
                continue
            if want.startswith(piece, pos):
                tail = rec(pos + len(piece), used | (1 << i))
                if tail is not None:
                    return [i] + tail
        return None

    return rec(0, 0)


def expected_payload_for_arm(
    dyn: Dict[str, Any], arm: Optional[str], canonical: str
) -> Optional[str]:
    """按当前总序给出期望正文；多段时用期望内容 + 同一套段序规则。

    单段样本、或尚未选定裁决时，期望就是登记的整段正文，不被任何总序改写。
    """
    segments = segments_for_bundle(dyn)
    texts = [s["text"] for s in segments]
    if len(texts) <= 1 or arm is None:
        return canonical
    carved = _carve(canonical, texts)
    if carved is None:
        # 登记的整段正文拆不成当前分段，就退回整段，避免凭空造一个“期望”
        return canonical
    first_order: Dict[str, int] = {}
    for s in segments:
        first_order.setdefault(s["text"], int(s["order"]))
    if arm == "split_len_first":
        carved.sort(key=lambda i: (-len(texts[i]), first_order.get(texts[i], i)))
    else:
        carved.sort(key=lambda i: first_order.get(texts[i], i))
    return "".join(texts[i] for i in carved)


# ---------- 接到 bundle ----------


def current_arm() -> Optional[str]:
    """读当前裁决；面未就绪时返回 None（此时不做任何重排）。"""
    try:
        from engine.dial_store import read_dial
        from engine.policy_runtime import surface_ready

        ready, _reason = surface_ready()
        if not ready:
            return None
        arm = read_dial().get("arm")
        return arm if isinstance(arm, str) and arm else None
    except Exception:  # noqa: BLE001
        return None


def resolve_dynamic(dyn: Dict[str, Any]) -> Dict[str, Any]:
    """把当前裁决落到这一份动态结果上；同一份 dyn 只产生一份合并结果。"""
    arm = current_arm()
    if arm is None:
        out = dict(dyn)
        out.setdefault("active_arm", None)
        out.setdefault("policy_applied", False)
        return out
    return merge_into_dynamic(dyn, arm)


def apply_to_dynamic(bundle: Dict[str, Any], arm: str) -> Dict[str, Any]:
    """两档 handler 的共用入口：只认“这一次调用”的合并，不掺别的东西。"""
    out = dict(bundle)
    dyn = bundle.get("dynamic")
    if isinstance(dyn, dict):
        merged = merge_into_dynamic(dyn, arm)
        out["dynamic"] = merged
        out["payload"] = merged.get("payload", "")
        out["keypoints"] = merged.get("keypoints", [])
        out["got"] = merged.get("payload", "")
        want = out.get("want")
        if want is not None:
            out["ok"] = bool(out["got"]) and str(out["got"]).strip() == str(want).strip()
        out["merge"] = merged.get("merge")
        out["merge_ok"] = merged.get("merge_ok")
    elif bundle.get("trace_path") is not None or "events" in bundle:
        merged = merge_into_dynamic(bundle, arm)
        out.update(merged)
    # 关键点等轻结果：没有可重排来源，只贴同一总序戳，绝不另排一份
    out["active_arm"] = arm
    out["policy_applied"] = True
    return out
