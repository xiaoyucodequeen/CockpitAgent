"""为 simulate 初始化 PageStateEstimator + UOGContextInjector，复用 backend 组件。"""
import logging
from typing import Optional

from sqlalchemy import select

from agents.page_state_estimator import (
    PageStateEstimator, CandidateGenerator, BeliefUpdater, StateMemory,
    RAW_VISUAL_CONFIDENCE_THRESHOLD,
)
from agents.hybrid_observation_evaluator import HybridObservationEvaluator
from agents.cv_page_matcher import CVPageMatcher
from agents.page_feature_store import PageFeatureStore
from agents.score_calibrator import ScoreCalibrator
from agents.uog_context_injector import UOGContextInjector
from database.models.knowledge import KnowledgeTransition, KnowledgePage

logger = logging.getLogger(__name__)


class PSEUOGInitializer:
    def __init__(self, db_session_factory, device_id: str = "default"):
        self.db_session_factory = db_session_factory
        self.device_id = device_id

    async def initialize(self) -> tuple[Optional[PageStateEstimator], UOGContextInjector]:
        injector = UOGContextInjector(self.db_session_factory)
        transitions_map, all_pages, page_names = await self._load_uog()

        # 复用真实系统的 CV-only evaluator。保留 Hybrid 类名只是为了兼容
        # PageStateEstimator 的旧接口，正常路径不会初始化或调用豆包。
        feature_store = PageFeatureStore(self.db_session_factory)
        cv_matcher = CVPageMatcher(feature_store)
        observation_evaluator = HybridObservationEvaluator(
            cv_matcher=cv_matcher,
            llm_evaluator=None,
            confidence_threshold=RAW_VISUAL_CONFIDENCE_THRESHOLD,
        )
        score_calibrator = ScoreCalibrator(method="softmax", temperature=0.1)
        candidate_generator = CandidateGenerator(
            transitions_map,
            all_pages,
            page_names=page_names,
        )
        belief_updater = BeliefUpdater(transitions_map)
        state_memory = StateMemory(confidence_threshold=0.5, pending_threshold=2)

        pse = PageStateEstimator(
            candidate_generator=candidate_generator,
            observation_evaluator=observation_evaluator.evaluate,
            score_calibrator=score_calibrator.calibrate,
            belief_updater=belief_updater,
            state_memory=state_memory,
        )
        logger.info(
            f"[PSEUOGInitializer] device={self.device_id} "
            f"pages={len(all_pages)} transitions={len(transitions_map)}"
        )
        return pse, injector

    async def _load_uog(self) -> tuple[dict, set, dict]:
        async with self.db_session_factory() as db:
            transitions = (await db.execute(
                select(KnowledgeTransition).where(
                    KnowledgeTransition.device_id == self.device_id
                )
            )).scalars().all()
            pages = (await db.execute(
                select(KnowledgePage.page_id, KnowledgePage.page_name).where(
                    KnowledgePage.device_id == self.device_id
                )
            )).all()

        transitions_map: dict[tuple[str, str], list[str]] = {}
        for t in transitions:
            key = (t.source_page_id, t.action)
            transitions_map.setdefault(key, []).append(t.target_page_id)

        page_names = {
            page_id: page_name or page_id for page_id, page_name in pages
        }
        return transitions_map, set(page_names), page_names
