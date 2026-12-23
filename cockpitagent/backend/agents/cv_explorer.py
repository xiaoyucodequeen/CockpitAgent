"""UOG-led autonomous exploration controller.

The controller owns exploration progress.  Doubao is used only once when a
new page is confirmed; the distilled UI-TARS model is used only to locate the
single element selected by UOG.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Optional

from agents.uog_context_models import classify_fixed_bar_region

logger = logging.getLogger(__name__)


@dataclass
class ExplorationAtomicAction:
    action_type: str
    action_description: str
    args: dict
    source_page_id: Optional[str] = None
    expected_page_id: Optional[str] = None
    goal_index: int = 0
    path_step: int = 0
    requires_worker: bool = False
    final_same_page_action: bool = False
    control_reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PendingExplorationAction:
    decision: ExplorationAtomicAction
    backend_succeeded: bool = False


@dataclass
class ExplorationSession:
    session_id: str
    device_id: str
    max_steps: int
    name: str
    started_at: str = field(default_factory=lambda: datetime.now().isoformat())
    status: str = "running"
    root_page_id: Optional[str] = None
    current_page_id: Optional[str] = None
    pending_action: Optional[PendingExplorationAction] = None
    elements_by_page: dict[str, list[dict]] = field(default_factory=dict)
    attempted_elements: dict[str, set[str]] = field(default_factory=dict)
    attempted_global_fixed_elements: set[str] = field(default_factory=set)
    action_failures: dict[tuple[str, str], int] = field(default_factory=dict)
    visited_pages: list[str] = field(default_factory=list)
    confirmed_transitions: list[dict] = field(default_factory=list)
    new_pages: list[str] = field(default_factory=list)
    no_progress_count: int = 0
    observation_count: int = 0
    unknown_hash: Optional[int] = None
    unknown_frame: Optional[bytes] = None
    unknown_stable_count: int = 0
    post_action_candidate: Optional[str] = None
    post_action_frame: Optional[bytes] = None
    post_action_hash: Optional[int] = None
    post_action_stable_count: int = 0
    last_decision: Optional[ExplorationAtomicAction] = None


class CVExplorer:
    """Session-scoped frontier explorer controlled by UOG."""

    _UNSAFE_TERMS = (
        "恢复出厂",
        "恢复设置",
        "重置",
        "删除",
        "卸载",
        "购买",
        "支付",
        "付款",
        "拨号",
        "呼叫",
        "紧急",
        "升级",
        "安装",
        "格式化",
        "清除",
        "注销",
        "退出登录",
        "账户退出",
    )
    _RECOVERY_TERMS = (
        "返回",
        "后退",
        "主页",
        "首页",
        "主界面",
        "home",
        "back",
    )
    _STATEFUL_TYPES = {"switch", "slider", "checkbox", "toggle"}
    _STATUS_TERMS = ("信号", "时间", "电量", "wifi", "蓝牙状态", "通知栏")

    def __init__(
        self,
        uitars_test_manager,
        page_state_estimator,
        uog_recorder,
        topology_prompt_builder,
        db_session_factory,
        *,
        stable_observations: int = 2,
        stable_dhash_distance: int = 24,
        max_element_retries: int = 2,
    ):
        self.uitars_test_manager = uitars_test_manager
        self.page_state_estimator = page_state_estimator
        self.uog_recorder = uog_recorder
        self.topology_prompt_builder = topology_prompt_builder
        self.db_session_factory = db_session_factory
        self.stable_observations = max(1, stable_observations)
        self.stable_dhash_distance = stable_dhash_distance
        self.max_element_retries = max(1, max_element_retries)
        self._running_sessions: dict[str, ExplorationSession] = {}

    async def start(
        self,
        device_id: str = "default",
        max_steps: int = 50,
        name: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> str:
        session_id = session_id or f"cvex_{uuid.uuid4().hex[:16]}"
        existing = self._running_sessions.get(session_id)
        if existing and existing.status == "running":
            return session_id

        self.uog_recorder.device_id = device_id
        await self.uog_recorder.init()
        if self.page_state_estimator is not None:
            self.page_state_estimator.reset()
        self._running_sessions[session_id] = ExplorationSession(
            session_id=session_id,
            device_id=device_id,
            max_steps=max_steps,
            name=name or "UOG 自主探索",
        )
        logger.info(
            "[CVExplorer] start session=%s device=%s max_steps=%s",
            session_id,
            device_id,
            max_steps,
        )
        return session_id

    async def stop(self, session_id: str, *, cancel_manager: bool = True) -> bool:
        state = self._running_sessions.get(session_id)
        if state is None:
            return False
        if state.status == "running":
            state.status = "stopped"
        if cancel_manager and self.uitars_test_manager is not None:
            self.uitars_test_manager.cancel_session(session_id)
        logger.info("[CVExplorer] stop session=%s", session_id)
        return True

    async def get_status(self, session_id: str) -> Optional[dict]:
        state = self._running_sessions.get(session_id)
        return self.state_summary(session_id) if state else None

    def state_summary(self, session_id: str) -> dict:
        state = self._require_state(session_id)
        return {
            "status": state.status,
            "device_id": state.device_id,
            "current_page_id": state.current_page_id,
            "visited_pages": list(state.visited_pages),
            "new_pages": list(state.new_pages),
            "confirmed_transitions": list(state.confirmed_transitions),
            "attempted_element_count": sum(
                len(items) for items in state.attempted_elements.values()
            ),
            "pending_trigger_element_id": (
                state.pending_action.decision.args.get("element_id")
                if state.pending_action
                else None
            ),
            "observation_count": state.observation_count,
            "no_progress_count": state.no_progress_count,
        }

    async def observe(
        self,
        session_id: str,
        frame: bytes,
        observed_page_id: Optional[str],
        last_action: Optional[dict] = None,
    ) -> ExplorationAtomicAction:
        """Consume one PSE result, confirm state, then select one atomic action."""
        del last_action  # PSE already consumed it; retained for API clarity.
        state = self._require_state(session_id)
        state.observation_count += 1
        known_page = (
            observed_page_id
            if observed_page_id and observed_page_id != "UNKNOWN"
            else None
        )

        if state.pending_action is not None:
            confirmed_page = await self._confirm_post_action_page(
                state,
                frame,
                known_page,
            )
            if confirmed_page is None:
                return self._wait(
                    state,
                    "等待动作后页面连续稳定，暂不写入跳转关系",
                    "confirming_post_action_page",
                )
            await self._finalize_pending_transition(state, confirmed_page)
            await self._activate_page(state, confirmed_page)
        elif known_page:
            self._clear_unknown_candidate(state)
            await self._activate_page(state, known_page)
        else:
            new_page_id = await self._confirm_unknown_page(state, frame)
            if new_page_id is None:
                return self._wait(
                    state,
                    "PSE 未识别当前页面，等待第二帧确认新页面",
                    "confirming_new_page",
                )
            created = await self.uog_recorder.save_discovered_page(
                new_page_id,
                state.unknown_frame or frame,
            )
            if created:
                state.new_pages.append(new_page_id)
                await self._refresh_pse_graph(state.device_id)
            await self._activate_page(state, new_page_id)
            self._clear_unknown_candidate(state)

        return self.next_action(session_id)

    def next_action(self, session_id: str) -> ExplorationAtomicAction:
        state = self._require_state(session_id)
        if state.pending_action is not None:
            return self._wait(
                state,
                "等待确认上一动作后的页面",
                "pending_page_confirmation",
            )
        if not state.current_page_id:
            return self._wait(state, "等待识别当前页面", "waiting_for_page")

        page_id = state.current_page_id
        elements = state.elements_by_page.get(page_id, [])
        attempted = state.attempted_elements.setdefault(page_id, set())
        safe_candidates = [
            element
            for element in elements
            if element["element_id"] not in attempted
            and self._is_explorable_element(element)
        ]
        content_candidates = [
            element
            for element in safe_candidates
            if classify_fixed_bar_region(element) is None
        ]
        if content_candidates:
            content_candidates.sort(key=self._element_priority)
            element = content_candidates[0]
            name = element["name"]
            zone = element.get("zone")
            position_hint = f"屏幕{zone}区域的" if zone else ""
            decision = ExplorationAtomicAction(
                action_type="click",
                action_description=f"点击{position_hint}{name}",
                args={
                    "element_id": element["element_id"],
                    "element_name": name,
                    "bbox": element.get("bbox"),
                    "zone": zone,
                },
                source_page_id=page_id,
                path_step=len(attempted),
                requires_worker=True,
                control_reason="explore_untried_element",
            )
            state.last_decision = decision
            logger.info(
                "[CVExplorer] select content page=%s element=%s name=%s",
                page_id,
                element["element_id"],
                name,
            )
            return decision

        recovery_id = f"{page_id}__uog_fallback_home"
        if page_id != state.root_page_id and recovery_id not in attempted:
            decision = ExplorationAtomicAction(
                action_type="click",
                action_description="点击屏幕底部 Dock 栏最左侧的主页图标",
                args={
                    "element_id": recovery_id,
                    "element_name": "主页图标",
                    "zone": "左下",
                    "synthetic_recovery": True,
                },
                source_page_id=page_id,
                path_step=len(attempted),
                requires_worker=True,
                control_reason="recover_to_home_for_remaining_frontier",
            )
            state.last_decision = decision
            logger.info("[CVExplorer] fallback home recovery page=%s", page_id)
            return decision

        fixed_candidates = []
        if page_id == state.root_page_id:
            for element in safe_candidates:
                region = classify_fixed_bar_region(element)
                if region is None or self._is_recovery_element(element):
                    continue
                fixed_key = self._global_fixed_element_key(element, region)
                if fixed_key in state.attempted_global_fixed_elements:
                    continue
                fixed_candidates.append((element, region, fixed_key))

        if fixed_candidates:
            fixed_candidates.sort(key=lambda item: self._element_priority(item[0]))
            element, region, fixed_key = fixed_candidates[0]
            name = element["name"]
            zone = element.get("zone")
            position_hint = f"屏幕{zone}区域的" if zone else ""
            decision = ExplorationAtomicAction(
                action_type="click",
                action_description=f"点击{position_hint}{name}",
                args={
                    "element_id": element["element_id"],
                    "element_name": name,
                    "bbox": element.get("bbox"),
                    "zone": zone,
                    "fixed_bar_region": region,
                    "global_fixed_key": fixed_key,
                },
                source_page_id=page_id,
                path_step=len(attempted),
                requires_worker=True,
                control_reason="explore_global_fixed_element",
            )
            state.last_decision = decision
            logger.info(
                "[CVExplorer] select global fixed page=%s region=%s "
                "key=%s element=%s name=%s",
                page_id,
                region,
                fixed_key,
                element["element_id"],
                name,
            )
            return decision

        state.status = "completed"
        decision = ExplorationAtomicAction(
            action_type="terminate",
            action_description="当前可达页面已无安全且未尝试的元素，结束本轮探索",
            args={"status": "success"},
            source_page_id=page_id,
            control_reason="frontier_exhausted",
        )
        state.last_decision = decision
        return decision

    async def report_action_result(
        self,
        session_id: str,
        success: bool,
        action: Optional[ExplorationAtomicAction] = None,
    ) -> None:
        state = self._require_state(session_id)
        decision = action or state.last_decision
        if decision is None or decision.action_type in {"wait", "terminate"}:
            return
        element_id = str(decision.args.get("element_id") or "")
        global_fixed_key = str(
            decision.args.get("global_fixed_key") or ""
        )
        source_page = decision.source_page_id or state.current_page_id
        if not element_id or not source_page:
            logger.warning("[CVExplorer] action result lacks exact trigger identity")
            return

        failure_key = (source_page, element_id)
        if not success:
            failures = state.action_failures.get(failure_key, 0) + 1
            state.action_failures[failure_key] = failures
            if failures >= self.max_element_retries:
                state.attempted_elements.setdefault(source_page, set()).add(
                    element_id
                )
                if global_fixed_key:
                    state.attempted_global_fixed_elements.add(global_fixed_key)
            logger.warning(
                "[CVExplorer] trigger failed page=%s element=%s retry=%s/%s",
                source_page,
                element_id,
                failures,
                self.max_element_retries,
            )
            return

        state.attempted_elements.setdefault(source_page, set()).add(element_id)
        if global_fixed_key:
            state.attempted_global_fixed_elements.add(global_fixed_key)
        state.pending_action = PendingExplorationAction(
            decision=decision,
            backend_succeeded=True,
        )
        self._clear_post_action_candidate(state)

    async def build_exploration_observation(
        self,
        frame: bytes,
        current_page_id: str,
        instruction: str = "",
        history: Optional[list[dict]] = None,
    ) -> dict:
        """Compatibility helper retained for older scripts and tests."""
        topology_prompt = await self.topology_prompt_builder.build(
            current_page_id=current_page_id,
            device_id=self.uog_recorder.device_id,
        )
        return {
            "screenshot": frame,
            "context_text": topology_prompt,
            "local_context": None,
            "history": history or [],
            "system_prompt": None,
        }

    async def record_step(
        self,
        frame: bytes,
        action: dict,
        source_page_id: str,
        page_id: str,
    ) -> str:
        return await self.uog_recorder.record_step(
            frame,
            action,
            source_page_id,
            page_id,
        )

    async def record_initial(self, frame: bytes, page_id: str) -> str:
        return await self.uog_recorder.record_initial(frame, page_id)

    async def flush_pending(self) -> None:
        await self.uog_recorder.flush_pending()

    async def _activate_page(
        self,
        state: ExplorationSession,
        page_id: str,
    ) -> None:
        if state.root_page_id is None:
            state.root_page_id = page_id
        state.current_page_id = page_id
        if page_id not in state.visited_pages:
            state.visited_pages.append(page_id)
        if page_id not in state.elements_by_page:
            state.elements_by_page[page_id] = (
                await self.uog_recorder.load_elements(page_id)
            )
            elements = state.elements_by_page[page_id]
            fixed_count = sum(
                classify_fixed_bar_region(element) is not None
                for element in elements
            )
            logger.info(
                "[CVExplorer] classify page=%s content=%s fixed=%s total=%s",
                page_id,
                len(elements) - fixed_count,
                fixed_count,
                len(elements),
            )
        state.attempted_elements.setdefault(page_id, set())

    async def _confirm_post_action_page(
        self,
        state: ExplorationSession,
        frame: bytes,
        known_page_id: Optional[str],
    ) -> Optional[str]:
        if known_page_id:
            candidate = f"known:{known_page_id}"
            frame_hash = None
        else:
            frame_hash = self._frame_dhash(frame)
            candidate = "unknown"

        same_candidate = candidate == state.post_action_candidate
        if candidate == "unknown" and same_candidate:
            same_candidate = self._hashes_similar(
                state.post_action_hash,
                frame_hash,
            )
        if same_candidate:
            state.post_action_stable_count += 1
        else:
            state.post_action_candidate = candidate
            state.post_action_stable_count = 1
        state.post_action_frame = frame
        state.post_action_hash = frame_hash

        if state.post_action_stable_count < self.stable_observations:
            return None
        if known_page_id:
            return known_page_id

        new_page_id = self._page_id_from_hash(frame_hash)
        created = await self.uog_recorder.save_discovered_page(
            new_page_id,
            state.post_action_frame,
        )
        if created:
            state.new_pages.append(new_page_id)
            await self._refresh_pse_graph(state.device_id)
        return new_page_id

    async def _finalize_pending_transition(
        self,
        state: ExplorationSession,
        target_page_id: str,
    ) -> None:
        pending = state.pending_action
        if pending is None:
            return
        decision = pending.decision
        source_page_id = decision.source_page_id or state.current_page_id
        element_id = str(decision.args.get("element_id") or "")
        if source_page_id and target_page_id != source_page_id:
            created = await self.uog_recorder.record_transition(
                source_page_id=source_page_id,
                target_page_id=target_page_id,
                trigger_element_id=element_id,
                action=decision.action_type,
                session_id=state.session_id,
            )
            state.confirmed_transitions.append(
                {
                    "source_page_id": source_page_id,
                    "trigger_element_id": element_id,
                    "target_page_id": target_page_id,
                    "new": created,
                }
            )
            state.no_progress_count = 0
            await self._refresh_pse_transitions()
        else:
            state.no_progress_count += 1
            logger.info(
                "[CVExplorer] same-page result page=%s trigger=%s; no edge stored",
                source_page_id,
                element_id,
            )
        state.pending_action = None
        self._clear_post_action_candidate(state)

    async def _confirm_unknown_page(
        self,
        state: ExplorationSession,
        frame: bytes,
    ) -> Optional[str]:
        frame_hash = self._frame_dhash(frame)
        if self._hashes_similar(state.unknown_hash, frame_hash):
            state.unknown_stable_count += 1
        else:
            state.unknown_stable_count = 1
        state.unknown_hash = frame_hash
        state.unknown_frame = frame
        if state.unknown_stable_count < self.stable_observations:
            return None
        return self._page_id_from_hash(frame_hash)

    async def _refresh_pse_graph(self, device_id: str) -> None:
        if self.page_state_estimator is None:
            return
        self.page_state_estimator.update_all_pages(
            set(self.uog_recorder.known_pages)
        )
        self.page_state_estimator.update_page_names(
            await self.uog_recorder.load_page_names()
        )
        evaluator_owner = getattr(
            self.page_state_estimator.observation_evaluator,
            "__self__",
            None,
        )
        matcher = getattr(evaluator_owner, "cv_matcher", None)
        if matcher is not None and hasattr(matcher, "invalidate_cache"):
            matcher.invalidate_cache(device_id)

    async def _refresh_pse_transitions(self) -> None:
        if self.page_state_estimator is None:
            return
        self.page_state_estimator.update_transitions(
            await self.uog_recorder.load_transition_map()
        )

    def _is_explorable_element(self, element: dict) -> bool:
        name = str(element.get("name") or "").strip()
        lowered = name.lower()
        if not name or any(term in lowered for term in self._UNSAFE_TERMS):
            return False
        if str(element.get("type") or "").lower() in self._STATEFUL_TYPES:
            return False
        if (
            any(term in lowered for term in self._STATUS_TERMS)
            and self._is_top_bar(element.get("bbox"))
        ):
            return False
        return True

    @classmethod
    def _is_recovery_element(cls, element: dict) -> bool:
        name = str(element.get("name") or "").strip().casefold()
        return any(term.casefold() in name for term in cls._RECOVERY_TERMS)

    @staticmethod
    def _global_fixed_element_key(element: dict, region: str) -> str:
        name = str(element.get("name") or "").strip().casefold()
        normalized_name = "".join(
            character for character in name if character.isalnum()
        )
        for suffix in (
            "按钮",
            "图标",
            "入口",
            "button",
            "icon",
            "entry",
        ):
            if (
                normalized_name.endswith(suffix)
                and len(normalized_name) > len(suffix)
            ):
                normalized_name = normalized_name[: -len(suffix)]
                break
        return f"{region}:{normalized_name}"

    def _element_priority(self, element: dict) -> tuple:
        name = str(element.get("name") or "").casefold()
        recovery = any(
            term.casefold() in name for term in self._RECOVERY_TERMS
        )
        confidence = {"high": 0, "medium": 1, "low": 2}.get(
            str(element.get("confidence") or "medium").lower(),
            1,
        )
        return recovery, confidence, element.get("element_id", "")

    @staticmethod
    def _is_top_bar(bbox) -> bool:
        return classify_fixed_bar_region(bbox) == "top"

    def _wait(
        self,
        state: ExplorationSession,
        description: str,
        reason: str,
    ) -> ExplorationAtomicAction:
        decision = ExplorationAtomicAction(
            action_type="wait",
            action_description=description,
            args={"time": 0.5},
            source_page_id=state.current_page_id,
            requires_worker=False,
            control_reason=reason,
        )
        state.last_decision = decision
        return decision

    def _frame_dhash(self, frame: bytes) -> int:
        from agents.cv_page_matcher import CVPageMatcher

        gray = self.uog_recorder._decode_frame_to_gray(frame)
        return CVPageMatcher._dhash_from_gray(gray)

    def _hashes_similar(
        self,
        first: Optional[int],
        second: Optional[int],
    ) -> bool:
        if first is None or second is None:
            return False
        return (int(first) ^ int(second)).bit_count() <= self.stable_dhash_distance

    @staticmethod
    def _page_id_from_hash(frame_hash: Optional[int]) -> str:
        if frame_hash is None:
            raise ValueError("cannot create page id without a frame hash")
        return f"uog_auto_{int(frame_hash):064x}"[:41]

    @staticmethod
    def _clear_unknown_candidate(state: ExplorationSession) -> None:
        state.unknown_hash = None
        state.unknown_frame = None
        state.unknown_stable_count = 0

    @staticmethod
    def _clear_post_action_candidate(state: ExplorationSession) -> None:
        state.post_action_candidate = None
        state.post_action_frame = None
        state.post_action_hash = None
        state.post_action_stable_count = 0

    def _require_state(self, session_id: str) -> ExplorationSession:
        state = self._running_sessions.get(session_id)
        if state is None:
            raise KeyError(f"unknown exploration session: {session_id}")
        return state
