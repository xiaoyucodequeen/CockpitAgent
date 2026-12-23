"""运行时性能计时收集器（论文用数据收集）

用法：
    1. 装饰需要测量的函数
    2. 测试运行后导出数据

示例：
    from utils.timing_collector import timed, TimingCollector

    @timed
    async def my_function(...):
        ...

    # 测试结束后导出
    TimingCollector.export_csv("experiment_1.csv")
    TimingCollector.print_summary()
"""
from __future__ import annotations

import asyncio
import csv
import functools
import json
import logging
import statistics
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("timing")


@dataclass
class TimingRecord:
    """单次计时记录"""
    function: str           # 函数全名 (module.Class.method)
    call_id: int            # 该函数第几次调用
    timestamp: float        # 调用时间戳
    duration_ms: float      # 耗时（毫秒）
    success: bool           # 是否成功
    error_type: str = ""    # 错误类型（失败时）
    metadata: dict = field(default_factory=dict)  # 额外信息（如候选数等）


class TimingCollector:
    """全局计时数据收集器

    单例模式，所有 @timed 装饰的函数自动将记录推送到此收集器。
    测试结束后调用 export_csv() 或 get_summary() 获取结构化数据。
    """

    _instance: TimingCollector | None = None

    def __new__(cls) -> TimingCollector:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._records: list[TimingRecord] = []
            cls._instance._call_counters: dict[str, int] = {}
            cls._instance._enabled = True
        return cls._instance

    @classmethod
    def get(cls) -> TimingCollector:
        return cls()

    def record(self, r: TimingRecord) -> None:
        if self._enabled:
            self._records.append(r)

    def enable(self) -> None:
        self._enabled = True

    def disable(self) -> None:
        self._enabled = False

    def clear(self) -> None:
        self._records.clear()
        self._call_counters.clear()

    def get_records(self, function_name: str | None = None) -> list[TimingRecord]:
        """获取记录（可按函数名过滤）"""
        if function_name is None:
            return list(self._records)
        return [r for r in self._records if r.function == function_name]

    def get_summary(self, function_name: str | None = None) -> dict[str, Any]:
        """获取统计摘要（用于论文图表数据）

        Returns:
            {
                "function": str,
                "count": int,
                "mean_ms": float,
                "min_ms": float,
                "max_ms": float,
                "median_ms": float,
                "p90_ms": float,
                "p95_ms": float,
                "p99_ms": float,
                "std_ms": float,
                "success_rate": float,
            }
        """
        records = self.get_records(function_name)
        if not records:
            return {}

        durations = [r.duration_ms for r in records]
        durations_sorted = sorted(durations)
        n = len(durations_sorted)

        def _p(pct: float) -> float:
            idx = int(n * pct / 100)
            return durations_sorted[min(idx, n - 1)]

        success_count = sum(1 for r in records if r.success)

        result = {
            "function": function_name or "ALL",
            "count": n,
            "mean_ms": round(statistics.mean(durations), 2),
            "min_ms": round(min(durations), 2),
            "max_ms": round(max(durations), 2),
            "median_ms": round(statistics.median(durations), 2),
            "p90_ms": round(_p(90), 2),
            "p95_ms": round(_p(95), 2),
            "p99_ms": round(_p(99), 2),
            "std_ms": round(statistics.stdev(durations) if n > 1 else 0, 2),
            "success_rate": round(success_count / n, 4),
        }
        return result

    def get_all_summaries(self) -> list[dict[str, Any]]:
        """获取所有函数的分组统计摘要"""
        functions = sorted({r.function for r in self._records})
        return [self.get_summary(fn) for fn in functions]

    def export_csv(self, path: str | Path) -> Path:
        """导出原始记录到 CSV"""
        path = Path(path)
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=[
                "function", "call_id", "timestamp", "duration_ms",
                "success", "error_type", "metadata",
            ])
            writer.writeheader()
            for r in self._records:
                d = asdict(r)
                d["metadata"] = json.dumps(d["metadata"], ensure_ascii=False)
                d["timestamp"] = datetime.fromtimestamp(d["timestamp"]).isoformat()
                writer.writerow(d)
        logger.info(f"[TimingCollector] 已导出 {len(self._records)} 条记录到 {path}")
        return path

    def export_summary_json(self, path: str | Path) -> Path:
        """导出统计摘要到 JSON（适合论文数据）"""
        path = Path(path)
        data = {
            "export_time": datetime.now().isoformat(),
            "total_records": len(self._records),
            "overall": self.get_summary(),
            "by_function": self.get_all_summaries(),
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info(f"[TimingCollector] 已导出统计摘要到 {path}")
        return path

    def print_summary(self) -> None:
        """打印统计摘要到控制台"""
        summaries = self.get_all_summaries()
        if not summaries:
            print("[TimingCollector] 暂无记录")
            return

        print(f"\n{'='*70}")
        print(f"[TimingCollector] 性能统计摘要 ({len(self._records)} 条记录)")
        print(f"{'='*70}")
        print(f"{'Function':<50} {'Count':>6} {'Mean':>10} {'Median':>10} {'P95':>10}")
        print("-" * 70)
        for s in summaries:
            fn = s["function"]
            if len(fn) > 48:
                fn = fn[:45] + "..."
            print(f"{fn:<50} {s['count']:>6} {s['mean_ms']:>10.1f} "
                  f"{s['median_ms']:>10.1f} {s['p95_ms']:>10.1f}")
        print("=" * 70)


def timed(func=None, *, metadata_fn: Callable | None = None):
    """计时装饰器（支持同步和异步函数）

    支持三种用法：
        @timed
        def foo(): ...

        @timed()
        def foo(): ...

        @timed(metadata_fn=lambda args, kwargs, result, exc: {"n": len(args)})
        def foo(): ...

    Args:
        func: 被装饰的函数（@timed 无括号时自动传入，无需手动指定）
        metadata_fn: 可选的回调函数，接收 (args, kwargs, result, exception)
                     返回 dict 作为额外元数据存入记录。
    """
    def decorator(func: Callable) -> Callable:
        func_name = f"{func.__module__}.{func.__qualname__}"

        if asyncio.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                collector = TimingCollector.get()
                counter = collector._call_counters
                call_id = counter.get(func_name, 0) + 1
                counter[func_name] = call_id

                t0 = time.perf_counter()
                result = None
                exc = None
                try:
                    result = await func(*args, **kwargs)
                    success = True
                    error_type = ""
                except Exception as e:
                    exc = e
                    success = False
                    error_type = type(e).__name__
                    raise
                finally:
                    duration = (time.perf_counter() - t0) * 1000
                    meta = {}
                    if metadata_fn is not None:
                        try:
                            meta = metadata_fn(args, kwargs, result, exc) or {}
                        except Exception:
                            pass

                    collector.record(TimingRecord(
                        function=func_name,
                        call_id=call_id,
                        timestamp=time.time(),
                        duration_ms=round(duration, 2),
                        success=success,
                        error_type=error_type,
                        metadata=meta,
                    ))
                    # 同时输出一行 info 日志，运行时可见
                    logger.info(
                        f"[TIMED] {func_name} #{call_id} "
                        f"duration={duration:.1f}ms "
                        f"success={success}"
                    )

                return result

            return async_wrapper
        else:
            @functools.wraps(func)
            def sync_wrapper(*args, **kwargs):
                collector = TimingCollector.get()
                counter = collector._call_counters
                call_id = counter.get(func_name, 0) + 1
                counter[func_name] = call_id

                t0 = time.perf_counter()
                result = None
                exc = None
                try:
                    result = func(*args, **kwargs)
                    success = True
                    error_type = ""
                except Exception as e:
                    exc = e
                    success = False
                    error_type = type(e).__name__
                    raise
                finally:
                    duration = (time.perf_counter() - t0) * 1000
                    meta = {}
                    if metadata_fn is not None:
                        try:
                            meta = metadata_fn(args, kwargs, result, exc) or {}
                        except Exception:
                            pass

                    collector.record(TimingRecord(
                        function=func_name,
                        call_id=call_id,
                        timestamp=time.time(),
                        duration_ms=round(duration, 2),
                        success=success,
                        error_type=error_type,
                        metadata=meta,
                    ))
                    logger.info(
                        f"[TIMED] {func_name} #{call_id} "
                        f"duration={duration:.1f}ms "
                        f"success={success}"
                    )

                return result

            return sync_wrapper

    # 支持 @timed 和 @timed(...) 两种写法
    if func is None:
        # @timed() 或 @timed(metadata_fn=...) 的情况
        return decorator
    else:
        # @timed 的情况（无括号，func 直接传入被装饰的函数）
        return decorator(func)


# ===== 便捷函数：批量应用到关键路径 =====

def patch_observation_evaluator():
    """为 ObservationEvaluatorAgent.evaluate() 添加计时装饰器

    用法：在 main.py 的 lifespan 中调用，或在 import 后调用。
    """
    from agents.observation_evaluator_agent import ObservationEvaluatorAgent

    def _meta(args, kwargs, result, exc):
        # args[1] = candidates 列表
        candidates = args[1] if len(args) > 1 else kwargs.get("candidates", [])
        return {"num_candidates": len(candidates)}

    # 用装饰器包装原始方法
    original = ObservationEvaluatorAgent.evaluate
    ObservationEvaluatorAgent.evaluate = timed(metadata_fn=_meta)(original)
    logger.info("[TimingCollector] 已 patch ObservationEvaluatorAgent.evaluate")


def patch_page_state_estimator():
    """为 PageStateEstimator.estimate() 添加计时装饰器"""
    from agents.page_state_estimator import PageStateEstimator

    def _meta(args, kwargs, result, exc):
        action = args[1] if len(args) > 1 else kwargs.get("action", {})
        return {"action_type": action.get("action_type", "unknown")}

    original = PageStateEstimator.estimate
    PageStateEstimator.estimate = timed(metadata_fn=_meta)(original)
    logger.info("[TimingCollector] 已 patch PageStateEstimator.estimate")


def patch_target_resolver():
    """为 TargetResolver.resolve() 添加计时装饰器"""
    from agents.target_resolver import TargetResolver

    original = TargetResolver.resolve
    TargetResolver.resolve = timed()(original)
    logger.info("[TimingCollector] 已 patch TargetResolver.resolve")


def patch_action_verifier():
    """为 ActionVerifier.verify() 添加计时装饰器"""
    from agents.action_verifier import ActionVerifier

    original = ActionVerifier.verify
    ActionVerifier.verify = timed()(original)
    logger.info("[TimingCollector] 已 patch ActionVerifier.verify")


def patch_all():
    """一键 patch 所有关键路径"""
    patch_observation_evaluator()
    patch_page_state_estimator()
    patch_target_resolver()
    patch_action_verifier()
