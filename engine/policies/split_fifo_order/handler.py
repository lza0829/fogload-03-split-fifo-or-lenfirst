"""完成入序档：按各段在迹里首次完成的先后入序拼接。"""

from __future__ import annotations

from typing import Any, Dict

from engine.segment_merge import apply_to_dynamic

ARM = "split_fifo_order"


def apply(bundle: Dict[str, Any]) -> Dict[str, Any]:
    return apply_to_dynamic(bundle, ARM)
