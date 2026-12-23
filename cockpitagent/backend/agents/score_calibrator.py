"""分数校准器 (Score Calibrator)

将 LLM 原始分数（0-100）转换为概率分布，解决 LLM 分数与概率混用的问题。

支持：
- Softmax 归一化（带温度参数控制分布锐度）
- Min-Max 归一化
- Sigmoid 校准（将分数映射到概率）
"""
import logging
import math

logger = logging.getLogger(__name__)


class ScoreCalibrator:
    """LLM 原始分数 → 概率分布校准器"""

    def __init__(self, method: str = "softmax", temperature: float = 1.0):
        """
        Args:
            method: 校准方法 ("softmax" | "minmax" | "sigmoid")
            temperature: 温度参数，控制分布锐度
                - temperature < 1: 更尖锐（高置信度更集中）
                - temperature = 1: 标准 softmax
                - temperature > 1: 更平坦（分布更均匀）
        """
        self.method = method
        self.temperature = temperature

    def calibrate(self, scores: dict[str, float]) -> dict[str, float]:
        """将原始分数校准为概率分布

        Args:
            scores: {page_id: raw_score(0.0~100.0), ...}

        Returns:
            {page_id: probability, ...}  总和为 1.0
        """
        if not scores:
            return {}

        if self.method == "softmax":
            return self.softmax(scores, self.temperature)
        elif self.method == "minmax":
            return self.minmax(scores)
        elif self.method == "sigmoid":
            return self.sigmoid(scores)
        else:
            logger.warning(f"未知校准方法: {self.method}，回退到 softmax")
            return self.softmax(scores, self.temperature)

    @staticmethod
    def softmax(
        scores: dict[str, float], temperature: float = 1.0
    ) -> dict[str, float]:
        """Softmax 归一化

        P(page_i) = exp(score_i / T) / Σ exp(score_j / T)

        Args:
            scores: {page_id: raw_score}
            temperature: 温度参数

        Returns:
            {page_id: probability, ...}  总和为 1.0
        """
        if not scores:
            return {}

        # 确保非负
        scores = {k: max(0.0, v) for k, v in scores.items()}

        # 减去最大值防止数值溢出
        max_score = max(scores.values())

        exp_scores = {}
        total = 0.0
        for pid, score in scores.items():
            exp_val = math.exp((score - max_score) / temperature)
            exp_scores[pid] = exp_val
            total += exp_val

        if total > 0:
            return {pid: val / total for pid, val in exp_scores.items()}
        else:
            # 全零回退到均匀分布
            n = len(scores)
            return {pid: 1.0 / n for pid in scores}

    @staticmethod
    def minmax(scores: dict[str, float]) -> dict[str, float]:
        """Min-Max 归一化

        将分数线性映射到 [0, 1]，然后归一化到概率分布。
        """
        if not scores:
            return {}

        min_score = min(scores.values())
        max_score = max(scores.values())

        if max_score == min_score:
            # 所有分数相同，均匀分布
            n = len(scores)
            return {pid: 1.0 / n for pid in scores}

        normalized = {}
        for pid, score in scores.items():
            normalized[pid] = (score - min_score) / (max_score - min_score)

        total = sum(normalized.values())
        return {pid: val / total for pid, val in normalized.items()}

    @staticmethod
    def sigmoid(scores: dict[str, float]) -> dict[str, float]:
        """Sigmoid 校准

        将分数通过 sigmoid 映射到概率，然后归一化。
        适合分数差异大时压缩极端值。
        """
        if not scores:
            return {}

        # 先 min-max 到 [0, 1]
        min_score = min(scores.values())
        max_score = max(scores.values())

        if max_score == min_score:
            n = len(scores)
            return {pid: 1.0 / n for pid in scores}

        sigmoid_probs = {}
        for pid, score in scores.items():
            # min-max 归一化到 [0, 1]
            x = (score - min_score) / (max_score - min_score)
            # sigmoid 映射
            sigmoid_probs[pid] = 1.0 / (1.0 + math.exp(-10 * (x - 0.5)))

        total = sum(sigmoid_probs.values())
        return {pid: val / total for pid, val in sigmoid_probs.items()}
