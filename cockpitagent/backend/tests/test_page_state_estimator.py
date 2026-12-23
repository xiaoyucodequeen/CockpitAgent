"""PageStateEstimator 单元测试

测试覆盖：
1. CandidateGenerator - 从 BeliefState 生成候选
2. ScoreCalibrator - softmax/minmax/sigmoid 校准
3. BeliefUpdater - 贝叶斯更新（含转移先验）
4. StateMemory - 两阶段 UNKNOWN 策略
5. PageStateEstimator - 完整流程（mock LLM）
"""
import math
import pytest

from agents.page_state_estimator import (
    BeliefState,
    CandidateGenerator,
    BeliefUpdater,
    StateMemory,
    PageStateEstimator,
)
from agents.score_calibrator import ScoreCalibrator


# ===== CandidateGenerator 测试 =====


class TestCandidateGenerator:
    """候选页面生成器测试"""

    @pytest.fixture
    def transitions(self):
        return {
            ("home", "click"): ["settings", "app_list"],
            ("settings", "click"): ["display", "sound"],
            ("app_list", "click"): ["music", "nav"],
            ("home", "swipe"): ["main_night"],
        }

    @pytest.fixture
    def all_pages(self):
        return {"home", "settings", "app_list", "display", "sound", "music", "nav", "main_night"}

    @pytest.mark.asyncio
    async def test_generate_with_prev_state(self, transitions, all_pages):
        """有 prev_state 时，候选 = prev_state + 可达页面"""
        gen = CandidateGenerator(transitions, all_pages)

        # prev_state=home, action=click
        candidates = await gen.generate("home", {"action_type": "click"})
        candidate_ids = [c["page_id"] for c in candidates]

        # home 自身 + home 的 click 邻居: settings, app_list
        assert candidate_ids == ["app_list", "home", "settings"]

    @pytest.mark.asyncio
    async def test_generate_with_swipe_action(self, transitions, all_pages):
        """swipe 动作支持模糊匹配 swipe_left/swipe_right 等"""
        gen = CandidateGenerator(transitions, all_pages)

        # prev_state=home, action=swipe
        # transitions 中有 ("home", "swipe") -> ["main_night"]
        candidates = await gen.generate("home", {"action_type": "swipe"})
        candidate_ids = [c["page_id"] for c in candidates]

        assert "home" in candidate_ids
        assert "main_night" in candidate_ids

    @pytest.mark.asyncio
    async def test_generate_cold_start(self, transitions, all_pages):
        """冷启动：prev_state=None，回退到全量"""
        gen = CandidateGenerator(transitions, all_pages)
        candidates = await gen.generate(None, {"action_type": "click"})
        candidate_ids = [c["page_id"] for c in candidates]

        assert len(candidate_ids) == len(all_pages)
        assert set(candidate_ids) == all_pages

    @pytest.mark.asyncio
    async def test_generate_click_failed(self, transitions, all_pages):
        """点击失败：只有 prev_state（无转移目标）"""
        gen = CandidateGenerator(transitions, all_pages)

        # prev_state=settings, action=click
        # 但 settings 没有 click 转移（只有 display, sound）
        candidates = await gen.generate("settings", {"action_type": "click"})
        candidate_ids = [c["page_id"] for c in candidates]

        # prev_state + 可达目标
        assert "settings" in candidate_ids
        assert "display" in candidate_ids
        assert "sound" in candidate_ids


# ===== ScoreCalibrator 测试 =====


class TestScoreCalibrator:
    """分数校准器测试"""

    def test_softmax_basic(self):
        """Softmax 基本功能"""
        cal = ScoreCalibrator()
        scores = {"A": 100, "B": 50, "C": 0}
        probs = cal.calibrate(scores)

        assert len(probs) == 3
        assert abs(sum(probs.values()) - 1.0) < 1e-6
        assert probs["A"] > probs["B"] > probs["C"]
        assert 0 <= probs["A"] <= 1

    def test_softmax_temperature(self):
        """温度参数影响分布锐度"""
        scores = {"A": 100, "B": 50}

        # 低温 = 更尖锐
        cold = ScoreCalibrator(temperature=0.5).calibrate(scores)
        # 高温 = 更平坦
        hot = ScoreCalibrator(temperature=2.0).calibrate(scores)

        # 低温时 A 的概率更高
        assert cold["A"] > hot["A"]

    def test_softmax_uniform_fallback(self):
        """全零时回退到均匀分布"""
        cal = ScoreCalibrator()
        scores = {"A": 0, "B": 0, "C": 0}
        probs = cal.calibrate(scores)

        assert abs(probs["A"] - 1 / 3) < 1e-6
        assert abs(probs["B"] - 1 / 3) < 1e-6
        assert abs(probs["C"] - 1 / 3) < 1e-6

    def test_minmax(self):
        """Min-Max 归一化"""
        cal = ScoreCalibrator(method="minmax")
        scores = {"A": 100, "B": 50, "C": 0}
        probs = cal.calibrate(scores)

        assert abs(sum(probs.values()) - 1.0) < 1e-6
        assert probs["C"] == 0.0  # 最低分归一化为 0

    def test_sigmoid(self):
        """Sigmoid 校准"""
        cal = ScoreCalibrator(method="sigmoid")
        scores = {"A": 100, "B": 50, "C": 0}
        probs = cal.calibrate(scores)

        assert abs(sum(probs.values()) - 1.0) < 1e-6


# ===== BeliefUpdater 测试 =====


class TestBeliefUpdater:
    """贝叶斯更新器测试"""

    @pytest.fixture
    def transitions(self):
        return {
            ("home", "click"): ["settings"],
            ("settings", "click"): ["display"],
        }

    def test_update_with_direct_transition(self, transitions):
        """有直接转移时，目标页面概率最高"""
        updater = BeliefUpdater(transitions)

        # 从 home click，观测显示 settings 分数高
        observation = {"settings": 0.6, "home": 0.4}
        belief = updater.update(observation, "home", {"action_type": "click"})

        # settings 有直接转移 (home, click) -> settings，先验=1.0
        # home 是自环，先验=0.5
        # 所以 settings 的最终概率应该 > home
        assert belief.probabilities["settings"] > belief.probabilities["home"]

    def test_update_self_loop(self, transitions):
        """自环（页面未变化）时保留中等概率"""
        updater = BeliefUpdater(transitions)

        # 从 home click，但观测显示仍是 home（如开关操作）
        observation = {"home": 0.6, "settings": 0.4}
        belief = updater.update(observation, "home", {"action_type": "click"})

        # home 是自环，先验=0.5；settings 是直接转移，先验=1.0
        # 但观测 home=0.6 > settings=0.4，所以 home 仍可能最高
        # 关键是 home 的概率不应该被完全压制
        assert belief.probabilities["home"] > 0

    def test_update_cold_start(self, transitions):
        """冷启动（无 prev_state）时均匀先验"""
        updater = BeliefUpdater(transitions)

        observation = {"settings": 0.7, "home": 0.3}
        belief = updater.update(observation, None, {"action_type": "click"})

        # 冷启动时先验均匀，belief 应该近似 observation
        assert abs(belief.probabilities["settings"] - 0.7) < 1e-6
        assert abs(belief.probabilities["home"] - 0.3) < 1e-6

    def test_update_unknown_transition(self, transitions):
        """未知转移时低先验但不排除"""
        updater = BeliefUpdater(transitions, unknown_prior=0.1)

        # 从 home click，但观测显示 display（不是直接邻居）
        observation = {"display": 0.8, "home": 0.2}
        belief = updater.update(observation, "home", {"action_type": "click"})

        # display 是未知转移（home->click 不直接到 display），先验=0.1
        # 但观测 display=0.8 很高，最终概率取决于观测和先验的乘积
        # 关键是 display 的概率不应该为 0
        assert belief.probabilities["display"] > 0

    def test_normalize_when_all_zero(self, transitions):
        """全零时回退到均匀分布"""
        updater = BeliefUpdater(transitions)

        observation = {"A": 0.0, "B": 0.0}
        belief = updater.update(observation, "home", {"action_type": "click"})

        assert abs(belief.probabilities["A"] - 0.5) < 1e-6


# ===== StateMemory 测试 =====


class TestStateMemory:
    """状态内存测试"""

    def test_store_normal(self):
        """正常状态存储"""
        mem = StateMemory(confidence_threshold=0.5)
        belief = BeliefState({"home": 0.8, "settings": 0.2})
        summary = mem.store(belief)

        assert summary["page_id"] == "home"
        assert summary["confidence"] == 0.8
        assert summary["is_unknown"] is False

    def test_store_uncertain(self):
        """置信度低时标记为待确认（pending），但 is_unknown 取决于阈值"""
        mem = StateMemory(confidence_threshold=0.5, pending_threshold=1)
        belief = BeliefState({"home": 0.3, "settings": 0.3})
        summary = mem.store(belief)

        assert summary["page_id"] is None
        assert summary["is_unknown"] is True  # threshold=1，一次即触发
        assert summary["pending_count"] == 1
        assert mem.pending_unknown is not None

    def test_pending_unknown_two_stage(self):
        """两阶段 UNKNOWN 策略"""
        mem = StateMemory(confidence_threshold=0.5, pending_threshold=2)

        # 第1次：置信度低，pending_count=1，未达到阈值
        belief1 = BeliefState({"A": 0.3})
        s1 = mem.store(belief1)
        assert s1["is_unknown"] is False  # 未达阈值
        assert s1["pending_count"] == 1
        assert mem.pending_unknown is not None  # 已生成 pending ID

        # 第2次：仍然置信度低，pending_count=2，达到阈值
        belief2 = BeliefState({"B": 0.3})
        s2 = mem.store(belief2)
        assert s2["is_unknown"] is True  # 已达阈值
        assert s2["pending_count"] == 2

    def test_pending_resolved(self):
        """待确认页面后续匹配到已知页面"""
        mem = StateMemory(confidence_threshold=0.5, pending_threshold=2)

        # 第1次：置信度低，生成 pending
        belief1 = BeliefState({"A": 0.3})
        mem.store(belief1)
        pending_id = mem.pending_unknown
        assert pending_id is not None

        # 第2次：匹配到已知页面，pending 被清除
        belief2 = BeliefState({"home": 0.8})
        s2 = mem.store(belief2)
        assert s2["page_id"] == "home"
        assert s2["is_unknown"] is False
        assert mem.pending_unknown is None  # pending 被清除
        assert mem.pending_count == 0

    def test_history_tracking(self):
        """历史快照追踪"""
        mem = StateMemory()
        mem.store(BeliefState({"home": 0.7}))
        mem.store(BeliefState({"settings": 0.6}))

        assert len(mem.history) == 2
        summary = mem.get_state_summary()
        assert summary["history_length"] == 2


# ===== BeliefState 测试 =====


class TestBeliefState:
    """信念状态数据结构测试"""

    def test_get_most_likely(self):
        """获取最可能页面"""
        belief = BeliefState({"A": 0.7, "B": 0.3})
        assert belief.get_most_likely(threshold=0.5) == "A"
        assert belief.get_most_likely(threshold=0.8) is None  # 低于阈值

    def test_get_top_k(self):
        """Top-K 排序"""
        belief = BeliefState({"C": 0.1, "A": 0.7, "B": 0.2})
        top2 = belief.get_top_k(2)
        assert top2[0] == ("A", 0.7)
        assert top2[1] == ("B", 0.2)

    def test_entropy(self):
        """熵计算"""
        # 均匀分布熵最高
        uniform = BeliefState({"A": 0.5, "B": 0.5})
        peaked = BeliefState({"A": 0.9, "B": 0.1})

        assert uniform.entropy() > peaked.entropy()
        assert uniform.entropy() == 1.0  # 2个等概率元素

    def test_is_uncertain(self):
        """不确定性判断"""
        certain = BeliefState({"A": 0.8})
        uncertain = BeliefState({"A": 0.3, "B": 0.3})

        assert certain.is_uncertain(threshold=0.5) is False
        assert uncertain.is_uncertain(threshold=0.5) is True


# ===== PageStateEstimator 集成测试 =====


class TestPageStateEstimator:
    """完整流程测试（mock LLM）"""

    @pytest.fixture
    def transitions(self):
        return {
            ("home", "click"): ["settings"],
            ("settings", "click"): ["display"],
        }

    @pytest.fixture
    def all_pages(self):
        return {"home", "settings", "display"}

    @pytest.fixture
    def mock_observation_evaluator(self):
        """Mock LLM：返回固定分数"""
        async def evaluate(frame, candidates):
            return {"home": 80, "settings": 20}
        return evaluate

    @pytest.fixture
    def mock_observation_evaluator_uncertain(self):
        """Use the current CV likelihood scale (0..1), below the raw threshold."""
        async def evaluate(frame, candidates):
            return {"home": 0.3, "settings": 0.3, "display": 0.3}
        return evaluate

    @pytest.mark.asyncio
    async def test_full_pipeline(self, transitions, all_pages, mock_observation_evaluator):
        """完整流程：从候选生成到信念更新"""
        calibrator = ScoreCalibrator()
        estimator = PageStateEstimator(
            candidate_generator=CandidateGenerator(transitions, all_pages),
            observation_evaluator=mock_observation_evaluator,
            score_calibrator=calibrator.calibrate,
            belief_updater=BeliefUpdater(transitions),
            state_memory=StateMemory(),
        )

        # 初始步
        belief = await estimator.estimate(b"fake_frame", {"action_type": "init"})
        assert belief.get_most_likely(0.5) == "home"

        # 第2步：从 home click
        belief2 = await estimator.estimate(b"fake_frame", {"action_type": "click"})
        assert estimator.get_most_likely_page() == "home"  # Mock 返回 home 分数高

    @pytest.mark.asyncio
    async def test_uncertain_state(self, transitions, all_pages, mock_observation_evaluator_uncertain):
        """置信度低时标记为不确定"""
        calibrator = ScoreCalibrator()
        estimator = PageStateEstimator(
            candidate_generator=CandidateGenerator(transitions, all_pages),
            observation_evaluator=mock_observation_evaluator_uncertain,
            score_calibrator=calibrator.calibrate,
            belief_updater=BeliefUpdater(transitions),
            state_memory=StateMemory(confidence_threshold=0.5, pending_threshold=2),
        )

        # 多次不确定后返回 None
        await estimator.estimate(b"fake_frame", {"action_type": "click"})
        await estimator.estimate(b"fake_frame", {"action_type": "click"})

        assert estimator.is_uncertain() is True
        assert estimator.get_most_likely_page() is None

    @pytest.mark.asyncio
    async def test_reset(self, transitions, all_pages, mock_observation_evaluator):
        """重置功能"""
        calibrator = ScoreCalibrator()
        estimator = PageStateEstimator(
            candidate_generator=CandidateGenerator(transitions, all_pages),
            observation_evaluator=mock_observation_evaluator,
            score_calibrator=calibrator.calibrate,
            belief_updater=BeliefUpdater(transitions),
            state_memory=StateMemory(),
        )

        await estimator.estimate(b"fake_frame", {"action_type": "init"})
        assert estimator.get_state_summary()["step_count"] == 1

        estimator.reset()
        assert estimator.get_state_summary()["step_count"] == 0
        assert estimator.get_most_likely_page() is None

    @pytest.mark.asyncio
    async def test_update_transitions(self, transitions, all_pages, mock_observation_evaluator):
        """动态更新转移图"""
        calibrator = ScoreCalibrator()
        estimator = PageStateEstimator(
            candidate_generator=CandidateGenerator(transitions, all_pages),
            observation_evaluator=mock_observation_evaluator,
            score_calibrator=calibrator.calibrate,
            belief_updater=BeliefUpdater(transitions),
            state_memory=StateMemory(),
        )

        # 更新转移图
        new_transitions = {
            **transitions,
            ("home", "click"): ["settings", "app_list"],
        }
        new_pages = all_pages | {"app_list"}
        estimator.update_transitions(new_transitions)
        estimator.update_all_pages(new_pages)

        assert "app_list" in estimator.candidate_generator.all_pages
        assert ("home", "click") in estimator.belief_updater.transitions
        assert "app_list" in estimator.belief_updater.transitions[("home", "click")]

    @pytest.mark.asyncio
    async def test_low_local_score_triggers_full_scan_success(self):
        """局部候选低置信时触发全库重定位，并接受高置信全库 top 页面"""
        calls = []

        async def evaluate(frame, candidates):
            candidate_ids = [c["page_id"] for c in candidates]
            calls.append(candidate_ids)
            if candidate_ids == ["uog_ems_cdm"]:
                return {"uog_ems_cdm": 0.49}
            return {"uog_ems_cdm": 0.49, "uog_app_list2": 0.80}

        memory = StateMemory()
        memory.store(BeliefState({"uog_ems_cdm": 1.0}))
        calibrator = ScoreCalibrator()
        estimator = PageStateEstimator(
            candidate_generator=CandidateGenerator(
                transitions_map={},
                all_pages={"uog_ems_cdm", "uog_app_list2"},
            ),
            observation_evaluator=evaluate,
            score_calibrator=calibrator.calibrate,
            belief_updater=BeliefUpdater({}),
            state_memory=memory,
        )

        await estimator.estimate(b"fake_frame", {"action_type": "click"})

        assert calls == [
            ["uog_ems_cdm"],
            ["uog_app_list2", "uog_ems_cdm"],
        ]
        assert estimator.get_most_likely_page() == "uog_app_list2"

    @pytest.mark.asyncio
    async def test_low_full_scan_score_returns_unknown(self):
        """全库重定位仍低置信时不硬输出旧页面"""
        calls = []

        async def evaluate(frame, candidates):
            candidate_ids = [c["page_id"] for c in candidates]
            calls.append(candidate_ids)
            if candidate_ids == ["uog_ems_cdm"]:
                return {"uog_ems_cdm": 0.49}
            return {"uog_ems_cdm": 0.49, "uog_app_list2": 0.55}

        memory = StateMemory()
        memory.store(BeliefState({"uog_ems_cdm": 1.0}))
        calibrator = ScoreCalibrator()
        estimator = PageStateEstimator(
            candidate_generator=CandidateGenerator(
                transitions_map={},
                all_pages={"uog_ems_cdm", "uog_app_list2"},
            ),
            observation_evaluator=evaluate,
            score_calibrator=calibrator.calibrate,
            belief_updater=BeliefUpdater({}),
            state_memory=memory,
        )

        belief = await estimator.estimate(b"fake_frame", {"action_type": "click"})

        assert calls == [
            ["uog_ems_cdm"],
            ["uog_app_list2", "uog_ems_cdm"],
        ]
        assert belief.probabilities == {}
        assert estimator.get_most_likely_page() is None
        assert estimator.is_uncertain() is True

    @pytest.mark.asyncio
    async def test_high_local_score_keeps_fast_path(self):
        """局部候选高置信时不触发全库重扫"""
        calls = []

        async def evaluate(frame, candidates):
            candidate_ids = [c["page_id"] for c in candidates]
            calls.append(candidate_ids)
            return {"home": 0.82, "settings": 0.20}

        memory = StateMemory()
        memory.store(BeliefState({"home": 1.0}))
        calibrator = ScoreCalibrator()
        estimator = PageStateEstimator(
            candidate_generator=CandidateGenerator(
                transitions_map={("home", "click"): ["settings"]},
                all_pages={"home", "settings", "display"},
            ),
            observation_evaluator=evaluate,
            score_calibrator=calibrator.calibrate,
            belief_updater=BeliefUpdater({("home", "click"): ["settings"]}),
            state_memory=memory,
        )

        await estimator.estimate(b"fake_frame", {"action_type": "click"})

        assert calls == [["home", "settings"]]
        assert estimator.get_most_likely_page() is not None

    @pytest.mark.asyncio
    async def test_single_low_candidate_does_not_become_confident(self):
        """单候选低分不能被归一化成可信的 1.0"""
        async def evaluate(frame, candidates):
            return {"uog_ems_cdm": 0.49}

        memory = StateMemory()
        memory.store(BeliefState({"uog_ems_cdm": 1.0}))
        calibrator = ScoreCalibrator()
        estimator = PageStateEstimator(
            candidate_generator=CandidateGenerator(
                transitions_map={},
                all_pages={"uog_ems_cdm"},
            ),
            observation_evaluator=evaluate,
            score_calibrator=calibrator.calibrate,
            belief_updater=BeliefUpdater({}),
            state_memory=memory,
        )

        belief = await estimator.estimate(b"fake_frame", {"action_type": "click"})

        assert belief.probabilities == {}
        assert estimator.get_most_likely_page() is None

    @pytest.mark.asyncio
    async def test_evaluator_failure_returns_unknown_without_reusing_stale_scores(self):
        """当前帧评估失败时，不得复用上一帧的高分或均匀猜测页面。"""

        class StatefulEvaluator:
            def __init__(self):
                self.calls = 0
                self.last_cv_scores = {}

            async def evaluate(self, frame, candidates):
                self.calls += 1
                if self.calls == 1:
                    scores = {"home": 0.95, "settings": 0.10}
                    self.last_cv_scores = scores
                    return scores
                raise RuntimeError("temporary CV failure")

        evaluator = StatefulEvaluator()
        calibrator = ScoreCalibrator()
        estimator = PageStateEstimator(
            candidate_generator=CandidateGenerator(
                transitions_map={("home", "click"): ["settings"]},
                all_pages={"home", "settings", "display"},
            ),
            observation_evaluator=evaluator.evaluate,
            score_calibrator=calibrator.calibrate,
            belief_updater=BeliefUpdater({("home", "click"): ["settings"]}),
            state_memory=StateMemory(),
        )

        await estimator.estimate(b"first_frame", {"action_type": "init"})
        assert estimator.get_most_likely_page() == "home"

        belief = await estimator.estimate(
            b"failed_frame",
            {"action_type": "click"},
        )

        # The failed local evaluation triggers one full scan, which also fails.
        assert evaluator.calls == 3
        assert belief.probabilities == {}
        assert estimator.get_most_likely_page() is None
        assert estimator.is_uncertain() is True
