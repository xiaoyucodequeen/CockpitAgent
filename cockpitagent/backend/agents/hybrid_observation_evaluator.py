"""Hybrid observation evaluator.

This evaluator is intentionally CV-only for PageStateEstimator. Low visual
confidence is returned as-is so PSE can decide whether to full-scan or report
unknown using raw CV scores.
"""

import logging
from pathlib import Path
from typing import Dict, Optional

# Avoid importing agents/__init__.py when optional dependencies are unavailable.
try:
    from agents.cv_page_matcher import CVPageMatcher
    from agents.observation_evaluator_agent import ObservationEvaluatorAgent
except ImportError:
    import importlib.util

    _agents_dir = Path(__file__).resolve().parent

    spec = importlib.util.spec_from_file_location(
        "cv_page_matcher", str(_agents_dir / "cv_page_matcher.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    CVPageMatcher = mod.CVPageMatcher

    spec2 = importlib.util.spec_from_file_location(
        "observation_evaluator_agent",
        str(_agents_dir / "observation_evaluator_agent.py"),
    )
    mod2 = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(mod2)
    ObservationEvaluatorAgent = mod2.ObservationEvaluatorAgent


logger = logging.getLogger(__name__)


class HybridObservationEvaluator:
    """CV-only evaluator with the old hybrid evaluate() interface."""

    def __init__(
        self,
        cv_matcher: CVPageMatcher,
        llm_evaluator: Optional[ObservationEvaluatorAgent] = None,
        confidence_threshold: float = 0.60,
    ):
        self.cv_matcher = cv_matcher
        # Kept for constructor compatibility. PSE no longer uses LLM fallback.
        self.llm_evaluator = llm_evaluator
        self.confidence_threshold = confidence_threshold
        self._fallback_count = 0
        self._total_count = 0
        self.last_cv_scores: Dict[str, float] = {}
        self.last_cv_max_score: float = 0.0

    async def evaluate(
        self, frame: bytes, candidates: list[dict]
    ) -> Dict[str, float]:
        """Evaluate screenshot-page visual match and return raw CV scores."""
        self._total_count += 1

        candidate_page_ids = [c["page_id"] for c in candidates]

        cv_scores: Dict[str, float] = {}
        if candidate_page_ids:
            try:
                cv_scores = await self.cv_matcher.match(
                    frame,
                    candidate_page_ids=candidate_page_ids,
                )
            except Exception as e:
                logger.warning(f"[HybridEvaluator] CV matcher failed: {e}")

        max_score = max(cv_scores.values()) if cv_scores else 0.0
        self.last_cv_scores = cv_scores
        self.last_cv_max_score = max_score

        if max_score >= self.confidence_threshold:
            logger.debug(
                f"[HybridEvaluator] CV high confidence: max_score={max_score:.3f}"
            )
        else:
            logger.debug(
                f"[HybridEvaluator] CV low confidence: max_score={max_score:.3f} "
                f"< {self.confidence_threshold}; returning CV scores without "
                "LLM fallback"
            )

        return cv_scores

    def get_fallback_stats(self) -> dict:
        """Return legacy fallback stats.

        The fallback counter is kept for compatibility and should stay at zero
        because PSE no longer calls an LLM fallback.
        """
        return {
            "total_calls": self._total_count,
            "fallback_calls": self._fallback_count,
            "fallback_rate": 0.0,
        }
