"""页面状态估计器 (Page State Estimator)

三层架构：
    Candidate Generation → Visual Likelihood Estimation → Belief Update

模块设计（可插拔）：
    PageStateEstimator
    ├── CandidateGenerator        # 召回层（输入 BeliefState，非单一 prev_state）
    ├── ObservationEvaluatorAgent # LLM 视觉重排序（外部 Agent）
    ├── ScoreCalibrator           # 分数 → 概率校准（外部）
    ├── BeliefUpdater             # 贝叶斯更新核心
    └── StateMemory               # 信念状态内存存储

Candidate Generation 当前使用图邻居或全量扫描，未来可替换为 Embedding/Rule/Hybrid。
Belief State 与 Candidate Generation 解耦，未来替换召回层无需修改本模块。
"""
import logging
from dataclasses import dataclass, field
from typing import Callable, Optional

logger = logging.getLogger(__name__)

RAW_VISUAL_CONFIDENCE_THRESHOLD = 0.60


# ===== 数据结构 =====


@dataclass
class BeliefState:
    """页面状态信念分布

    probabilities: {page_id: probability}
    """

    probabilities: dict[str, float] = field(default_factory=dict)

    def get_most_likely(self, threshold: float = 0.5) -> Optional[str]:
        """获取最可能的页面，如果置信度低于阈值则返回 None"""
        if not self.probabilities:
            return None
        best_page, best_prob = max(
            self.probabilities.items(), key=lambda x: x[1]
        )
        return best_page if best_prob >= threshold else None

    def get_top_k(self, k: int = 3) -> list[tuple[str, float]]:
        """获取 Top-K 候选页面"""
        return sorted(
            self.probabilities.items(), key=lambda x: x[1], reverse=True
        )[:k]

    def entropy(self) -> float:
        """计算信念分布的熵（越高表示越不确定）"""
        import math

        entropy = 0.0
        for prob in self.probabilities.values():
            if prob > 0:
                entropy -= prob * math.log2(prob)
        return entropy

    def is_uncertain(self, threshold: float = 0.5) -> bool:
        """判断信念是否不确定（最高概率低于阈值或熵过高）"""
        if not self.probabilities:
            return True
        best_prob = max(self.probabilities.values())
        return best_prob < threshold


# ===== Candidate Generation（可插拔召回层） =====


class CandidateGenerator:
    """候选页面生成器

    核心逻辑（简化版）：
    - 冷启动（无 prev_state）：全量页面
    - 有 prev_state：prev_state（动作失败，页面未变化）
      + 通过 (prev_state, action_type) 可达的页面（动作成功）

    注意：action_type 做模糊匹配（如 "swipe" 匹配 "swipe_left" / "swipe_right"）
    """

    def __init__(
        self,
        transitions_map: dict,
        all_pages: set[str],
        page_names: Optional[dict[str, str]] = None,
    ):
        """
        Args:
            transitions_map: {(source_page_id, action_type): [target_page_id, ...]}
            all_pages: 所有已知页面的 page_id 集合
        """
        self.transitions = transitions_map
        self.all_pages = all_pages
        self.page_names = dict(page_names or {})

    def format_page(self, page_id: str | None) -> str:
        """Format a stable ID with its human-readable page name for logs."""
        if not page_id:
            return "UNKNOWN"
        page_name = self.page_names.get(page_id)
        if not page_name or page_name == page_id:
            return page_id
        return f"{page_name} ({page_id})"

    def _find_transitions(self, page_id: str, action_type: str) -> list[str]:
        """查找从 page_id 通过 action_type 可达的所有页面

        支持模糊匹配：如 action_type="swipe" 会匹配 "swipe_left", "swipe_right" 等
        """
        results: list[str] = []

        # 精确匹配
        key = (page_id, action_type)
        if key in self.transitions:
            results.extend(self.transitions[key])

        # 模糊匹配：swipe -> swipe_left, swipe_right, swipe_up, swipe_down
        if action_type == "swipe":
            for direction in ("swipe_left", "swipe_right", "swipe_up", "swipe_down"):
                key = (page_id, direction)
                if key in self.transitions:
                    results.extend(self.transitions[key])

        return results

    async def generate(
        self, prev_state: str | None, action: dict
    ) -> list[dict]:
        """生成候选页面列表

        Args:
            prev_state: 上一状态的 page_id（None 表示冷启动）
            action: 上一步执行的动作 {"action_type": "click", ...}

        Returns:
            [{"page_id": str, "page_name": str}, ...]
        """
        candidates: set[str] = set()
        action_type = action.get("action_type", "click")

        if not prev_state:
            # 冷启动：全量页面
            candidates = self.all_pages.copy()
            logger.debug(
                f"[CandidateGen] 冷启动，全量扫描 ({len(candidates)}个)"
            )
        else:
            # 有 prev_state：两种可能
            # 1. 动作失败，页面未变化 → prev_state
            # 2. 动作成功，页面变化 → (prev_state, action_type) 可达的页面
            candidates.add(prev_state)

            reachable = self._find_transitions(prev_state, action_type)
            candidates.update(reachable)

            logger.debug(
                f"[CandidateGen] prev_state={self.format_page(prev_state)}, "
                f"action={action_type}, "
                f"candidates={[self.format_page(pid) for pid in sorted(candidates)]}"
            )

        return [
            {"page_id": pid, "page_name": self.page_names.get(pid, pid)}
            for pid in sorted(candidates)
        ]

    def update_transitions(self, transitions_map: dict):
        """动态更新转移图（探索时 UOG 在变化）"""
        self.transitions = transitions_map

    def update_all_pages(self, all_pages: set[str]):
        """动态更新页面集合"""
        self.all_pages = all_pages

    def update_page_names(self, page_names: dict[str, str]):
        """Merge newly discovered human-readable page names."""
        self.page_names.update(page_names)


# ===== BeliefUpdater（贝叶斯更新核心） =====


class BeliefUpdater:
    """贝叶斯更新核心

    P(S_t | O_t, A_t, S_{t-1}) ∝ P(O_t | S_t) × P(S_t | A_t, S_{t-1})

    其中：
    - P(O_t | S_t): 观测似然，来自 ScoreCalibrator 校准后的概率
    - P(S_t | A_t, S_{t-1}): 转移先验，来自 UOG 图结构
    """

    def __init__(
        self,
        transitions_map: dict,
        unknown_prior: float = 0.1,
        self_loop_prior: float = 0.5,
        direct_transition_prior: float = 1.0,
    ):
        """
        Args:
            transitions_map: {(src_page_id, action_type): [dst_page_id, ...]}
            unknown_prior: 未知转移时的先验概率
            self_loop_prior: 页面未变化时的先验概率（如开关/滑动）
            direct_transition_prior: UOG 中有直接转移时的先验概率
        """
        self.transitions = transitions_map
        self.unknown_prior = unknown_prior
        self.self_loop_prior = self_loop_prior
        self.direct_transition_prior = direct_transition_prior

    def update(
        self,
        observation: dict[str, float],
        prev_state: str | None,
        action: dict,
    ) -> BeliefState:
        """贝叶斯更新

        Args:
            observation: P(O_t | S_t) from calibrator，{page_id: probability}
            prev_state: 上一状态的 page_id（None 表示冷启动）
            action: 上一步执行的动作

        Returns:
            更新后的 BeliefState
        """
        action_type = action.get("action_type", "click")
        candidate_ids = list(observation.keys())
        new_probs: dict[str, float] = {}

        for page_id in candidate_ids:
            # 1. 观测似然
            obs_prob = observation.get(page_id, 0.0)

            # 2. 转移先验
            trans_prob = self._get_transition_prior(
                prev_state, action_type, page_id
            )

            # 3. 贝叶斯更新（乘法融合）
            new_probs[page_id] = obs_prob * trans_prob

        # 归一化
        total = sum(new_probs.values())
        if total > 0:
            new_probs = {k: v / total for k, v in new_probs.items()}
        else:
            # 全零时回退到均匀分布
            n = len(candidate_ids)
            new_probs = {pid: 1.0 / n for pid in candidate_ids}

        return BeliefState(new_probs)

    def _get_transition_prior(
        self, prev_state: Optional[str], action_type: str, target_page: str
    ) -> float:
        """获取转移先验 P(S_t = target | A_t = action, S_{t-1} = prev)"""
        if not prev_state:
            # 冷启动：无先验信息，均匀
            return 1.0

        # 检查 UOG 中是否有直接转移（支持模糊匹配）
        action_types_to_check = [action_type]
        if action_type == "swipe":
            action_types_to_check.extend(
                ["swipe_left", "swipe_right", "swipe_up", "swipe_down"]
            )

        for at in action_types_to_check:
            key = (prev_state, at)
            if key in self.transitions:
                reachable = self.transitions[key]
                if target_page in reachable:
                    # UOG 中有直接转移：高概率
                    return self.direct_transition_prior

        # 页面未变化（如开关操作）
        if target_page == prev_state:
            return self.self_loop_prior

        # 未知转移：低概率但不排除
        return self.unknown_prior

    def update_transitions(self, transitions_map: dict):
        """动态更新转移图"""
        self.transitions = transitions_map


# ===== StateMemory（信念状态内存存储） =====


class StateMemory:
    """Belief State 内存存储

    职责：
    - 存储当前 Belief State
    - 维护历史快照（用于调试/分析）
    - 管理待确认的 UNKNOWN 页面（两阶段策略）
    """

    def __init__(
        self,
        confidence_threshold: float = 0.5,
        pending_threshold: int = 2,
    ):
        """
        Args:
            confidence_threshold: 置信度阈值，低于此值视为不确定
            pending_threshold: 连续 UNKNOWN 次数阈值，达到后创建新页面
        """
        self.belief = BeliefState()
        self.history: list[BeliefState] = []
        self.pending_unknown: str | None = None
        self.pending_count: int = 0
        self.confidence_threshold = confidence_threshold
        self.pending_threshold = pending_threshold

    def store(self, belief: BeliefState) -> dict:
        """存储当前 Belief State，返回状态摘要

        Returns:
            {"page_id": str|None, "confidence": float, "is_unknown": bool}
        """
        self.belief = belief
        self.history.append(belief)

        most_likely = belief.get_most_likely(self.confidence_threshold)
        confidence = (
            max(belief.probabilities.values()) if belief.probabilities else 0.0
        )

        # 两阶段 UNKNOWN 处理
        if most_likely is None:
            # 置信度不足，标记为待确认
            self.pending_count += 1
            # 第一次不确定就生成 pending ID
            if not self.pending_unknown:
                import time
                self.pending_unknown = f"pending_{int(time.time() * 1000)}"
            # is_unknown 表示是否达到创建新页面的阈值
            is_unknown = self.pending_count >= self.pending_threshold
            return {
                "page_id": None,
                "confidence": confidence,
                "is_unknown": is_unknown,
                "pending_unknown_id": self.pending_unknown,
                "pending_count": self.pending_count,
            }
        else:
            # 匹配到已知页面
            if self.pending_unknown:
                # 之前是 UNKNOWN，现在匹配到了 → 合并，不新建
                logger.debug(
                    f"[StateMemory] 待确认页面匹配到已知页面 {most_likely}，"
                    f"不创建新页面"
                )
                self.pending_unknown = None
                self.pending_count = 0
            return {
                "page_id": most_likely,
                "confidence": confidence,
                "is_unknown": False,
                "pending_unknown_id": None,
                "pending_count": 0,
            }

    def get_most_likely(self, threshold: float | None = None) -> str | None:
        """获取最可能的页面"""
        th = threshold or self.confidence_threshold
        return self.belief.get_most_likely(th)

    def get_top_k(self, k: int = 3) -> list[tuple[str, float]]:
        """获取 Top-K 候选"""
        return self.belief.get_top_k(k)

    def is_uncertain(self) -> bool:
        """当前状态是否不确定"""
        return self.belief.is_uncertain(self.confidence_threshold)

    def reset(self):
        """重置状态"""
        self.belief = BeliefState()
        self.history.clear()
        self.pending_unknown = None
        self.pending_count = 0
        logger.debug("[StateMemory] 已重置")

    def get_state_summary(self) -> dict:
        """获取状态摘要（用于日志/调试）"""
        top3 = self.belief.get_top_k(3)
        return {
            "top_k": [(pid, round(p, 3)) for pid, p in top3],
            "entropy": round(self.belief.entropy(), 3),
            "uncertain": self.is_uncertain(),
            "pending_unknown": self.pending_unknown,
            "pending_count": self.pending_count,
            "history_length": len(self.history),
        }


# ===== PageStateEstimator（组装器） =====


class PageStateEstimator:
    """UOG 页面状态估计器

    组装 CandidateGenerator → ObservationEvaluatorAgent → ScoreCalibrator
    → BeliefUpdater → StateMemory

    使用方式：
        estimator = PageStateEstimator(...)
        belief = await estimator.estimate(frame, action)
        page_id = estimator.get_most_likely_page()
    """

    def __init__(
        self,
        candidate_generator: CandidateGenerator,
        observation_evaluator: Callable,  # ObservationEvaluatorAgent.evaluate
        score_calibrator: Callable,  # ScoreCalibrator.calibrate
        belief_updater: BeliefUpdater,
        state_memory: StateMemory,
    ):
        """
        Args:
            candidate_generator: 候选页面生成器
            observation_evaluator: LLM 评估函数 (frame, candidates) -> {page_id: score}
            score_calibrator: 分数校准函数 (scores) -> {page_id: probability}
            belief_updater: 贝叶斯更新器
            state_memory: 状态内存
        """
        self.candidate_generator = candidate_generator
        self.observation_evaluator = observation_evaluator
        self.score_calibrator = score_calibrator
        self.belief_updater = belief_updater
        self.state_memory = state_memory
        self._step_count = 0

    @staticmethod
    def _promote_raw_accepted_page(
        belief: BeliefState,
        page_id: str | None,
        threshold: float,
    ) -> BeliefState:
        """Make a raw-accepted CV page decisive for the current PSE frame."""
        if not page_id or not belief.probabilities:
            return belief
        if belief.get_most_likely(threshold) is not None:
            return belief
        if page_id not in belief.probabilities:
            return belief
        best_page = max(belief.probabilities.items(), key=lambda item: item[1])[0]
        if best_page != page_id:
            return belief

        target_prob = min(1.0, threshold + 1e-6)
        remaining_target = max(0.0, 1.0 - target_prob)
        remaining_total = sum(
            prob for pid, prob in belief.probabilities.items() if pid != page_id
        )

        promoted: dict[str, float] = {}
        for pid, prob in belief.probabilities.items():
            if pid == page_id:
                promoted[pid] = target_prob
            elif remaining_total > 0:
                promoted[pid] = prob * remaining_target / remaining_total
            else:
                promoted[pid] = 0.0
        return BeliefState(promoted)

    @staticmethod
    def _top_raw_score(raw_scores: dict[str, float]) -> tuple[str | None, float]:
        """Return the top raw page score before probability calibration."""
        if not raw_scores:
            return None, 0.0
        page_id, score = max(raw_scores.items(), key=lambda item: item[1])
        try:
            return page_id, float(score)
        except (TypeError, ValueError):
            return page_id, 0.0

    def _all_page_candidates(self) -> list[dict]:
        return [
            {
                "page_id": pid,
                "page_name": self.candidate_generator.page_names.get(pid, pid),
            }
            for pid in sorted(self.candidate_generator.all_pages)
        ]

    def _format_page(self, page_id: str | None) -> str:
        return self.candidate_generator.format_page(page_id)

    def _format_scores(self, scores: dict[str, float]) -> dict[str, float]:
        return {
            self._format_page(page_id): round(float(score), 4)
            for page_id, score in scores.items()
        }

    def _format_ranked(
        self, ranked: list[tuple[str, float]]
    ) -> list[tuple[str, float]]:
        return [
            (self._format_page(page_id), round(float(score), 4))
            for page_id, score in ranked
        ]

    def _raw_scores_for_threshold(self, fallback_scores: dict[str, float]) -> dict[str, float]:
        """Prefer raw CV scores from HybridObservationEvaluator when available."""
        # An empty evaluation result means the current observation failed or
        # produced no match.  Never reuse ``last_cv_scores`` from an earlier
        # frame in that case, otherwise a transient CV failure can silently
        # confirm a stale page.
        if not fallback_scores:
            return {}
        evaluator_owner = getattr(self.observation_evaluator, "__self__", None)
        cv_scores = getattr(evaluator_owner, "last_cv_scores", None)
        if cv_scores:
            return cv_scores
        return fallback_scores

    async def estimate(self, frame: bytes, action: dict) -> BeliefState:
        """执行完整的状态估计流程

        Args:
            frame: 当前屏幕截图
            action: 上一步执行的动作 {"action_type": "click", ...}

        Returns:
            更新后的 BeliefState
        """
        self._step_count += 1
        logger.debug("[PageStateEstimator] step=%s", self._step_count)

        # 1. 从 StateMemory 获取 prev_state（belief top-1）
        prev_state = self.state_memory.get_most_likely()
        action_type = action.get("action_type", "click")
        logger.debug(
            f"  prev_state={self._format_page(prev_state)}, action={action_type}"
        )

        # 2. Candidate Generation（输入 prev_state，非 belief）
        candidates = await self.candidate_generator.generate(
            prev_state, action
        )
        candidate_ids = [c["page_id"] for c in candidates]
        logger.debug(
            f"  local candidates ({len(candidate_ids)}): "
            f"{[self._format_page(pid) for pid in candidate_ids]}"
        )

        # 3. Observation Evaluation (CV-only; low confidence escapes below)
        try:
            raw_scores = await self.observation_evaluator(frame, candidates)
            logger.debug(f"  local raw_scores: {self._format_scores(raw_scores)}")
        except Exception as e:
            logger.warning(
                f"[PageStateEstimator] Observation evaluation failed: {e}，"
                f"returning UNKNOWN unless full-scan succeeds"
            )
            raw_scores = {}

        threshold_scores = self._raw_scores_for_threshold(raw_scores)
        top_page, top_raw_score = self._top_raw_score(threshold_scores)
        logger.debug(
            f"  local top_raw: page={self._format_page(top_page)}, "
            f"score={top_raw_score:.3f}, "
            f"threshold={RAW_VISUAL_CONFIDENCE_THRESHOLD:.3f}"
        )

        all_page_ids = set(self.candidate_generator.all_pages)
        local_page_ids = set(candidate_ids)
        used_full_scan = False
        needs_full_scan = (
            not candidates
            or top_raw_score < RAW_VISUAL_CONFIDENCE_THRESHOLD
        )

        if needs_full_scan and local_page_ids != all_page_ids:
            used_full_scan = True
            logger.debug(
                f"  local candidates low confidence，触发 full-scan fallback "
                f"({len(all_page_ids)} pages)"
            )
            candidates = self._all_page_candidates()
            candidate_ids = [c["page_id"] for c in candidates]
            logger.debug(
                f"  full-scan candidates ({len(candidate_ids)}): "
                f"{[self._format_page(pid) for pid in candidate_ids]}"
            )
            try:
                raw_scores = await self.observation_evaluator(frame, candidates)
                logger.debug(
                    f"  full-scan raw_scores: {self._format_scores(raw_scores)}"
                )
            except Exception as e:
                logger.warning(
                    f"[PageStateEstimator] Full-scan observation evaluation failed: {e}，"
                    f"returning UNKNOWN"
                )
                raw_scores = {}

            threshold_scores = self._raw_scores_for_threshold(raw_scores)
            top_page, top_raw_score = self._top_raw_score(threshold_scores)
            logger.debug(
                f"  full-scan top_raw: page={self._format_page(top_page)}, "
                f"score={top_raw_score:.3f}, "
                f"threshold={RAW_VISUAL_CONFIDENCE_THRESHOLD:.3f}"
            )

        if top_raw_score < RAW_VISUAL_CONFIDENCE_THRESHOLD:
            belief = BeliefState()
            self.state_memory.store(belief)
            logger.info(
                "[PSE] step=%s page=UNKNOWN top=%s score=%.3f "
                "threshold=%.3f scan=%s",
                self._step_count,
                self._format_page(top_page),
                top_raw_score,
                RAW_VISUAL_CONFIDENCE_THRESHOLD,
                "full" if used_full_scan else "local",
            )
            return belief

        logger.debug(
            f"  accepted raw candidate: page={self._format_page(top_page)}, "
            f"score={top_raw_score:.3f}"
        )

        # 4. Score Calibration（原始分数 → 概率）
        observation = self.score_calibrator(raw_scores)
        logger.debug(f"  observation: {self._format_scores(observation)}")

        # 5. Belief Update（贝叶斯更新）
        effective_prev_state = None if used_full_scan else prev_state
        if used_full_scan:
            logger.debug("  full-scan accepted，忽略旧 prev_state 转移先验")
        belief = self.belief_updater.update(
            observation, effective_prev_state, action
        )
        belief = self._promote_raw_accepted_page(
            belief,
            top_page,
            self.state_memory.confidence_threshold,
        )
        logger.debug(f"  belief top3: {self._format_ranked(belief.get_top_k(3))}")

        # 6. Store in StateMemory
        summary = self.state_memory.store(belief)
        logger.info(
            "[PSE] step=%s page=%s confidence=%.3f raw=%.3f scan=%s",
            self._step_count,
            self._format_page(summary["page_id"]),
            summary["confidence"],
            top_raw_score,
            "full" if used_full_scan else "local",
        )

        return belief

    def get_most_likely_page(self, threshold: float | None = None) -> str | None:
        """获取最可能的页面 ID（None 表示不确定）"""
        return self.state_memory.get_most_likely(threshold)

    def get_top_k(self, k: int = 3) -> list[tuple[str, float]]:
        """获取 Top-K 候选页面"""
        return self.state_memory.get_top_k(k)

    def is_uncertain(self) -> bool:
        """当前状态是否不确定"""
        return self.state_memory.is_uncertain()

    def get_state_summary(self) -> dict:
        """获取完整状态摘要"""
        return {
            "step_count": self._step_count,
            **self.state_memory.get_state_summary(),
        }

    def reset(self):
        """重置状态估计器"""
        self._step_count = 0
        self.state_memory.reset()
        logger.debug("[PageStateEstimator] 已重置")

    def update_transitions(self, transitions_map: dict):
        """动态更新转移图（探索时 UOG 在变化）"""
        self.candidate_generator.update_transitions(transitions_map)
        self.belief_updater.update_transitions(transitions_map)
        logger.debug("[PageStateEstimator] 转移图已更新")

    def update_all_pages(self, all_pages: set[str]):
        """动态更新页面集合"""
        self.candidate_generator.update_all_pages(all_pages)
        logger.debug(f"[PageStateEstimator] 页面集合已更新 ({len(all_pages)}个)")

    def update_page_names(self, page_names: dict[str, str]):
        """Update human-readable names after UOG pages are added at runtime."""
        self.candidate_generator.update_page_names(page_names)
