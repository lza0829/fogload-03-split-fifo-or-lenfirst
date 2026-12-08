"""段长优先档：按段字节从长到短排优先级；完成时刻只记账。"""

from __future__ import annotations

from typing import Any, Dict

from engine.segment_merge import apply_to_dynamic

ARM = "split_len_first"


def apply(bundle: Dict[str, Any]) -> Dict[str, Any]:
    return apply_to_dynamic(bundle, ARM)
