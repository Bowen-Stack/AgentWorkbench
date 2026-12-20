"""跨层错误标记：不引入上层依赖的可重试语义."""

from __future__ import annotations


class RetryableTaskError(Exception):
    """临时性失败（模型不可用/网络/限流等），允许任务经 resume 重试."""
