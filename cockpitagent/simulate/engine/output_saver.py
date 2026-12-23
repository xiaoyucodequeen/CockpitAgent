"""输出保存器：每次测试保存完整输出"""
import json
import os
from datetime import datetime
from typing import Any
from pathlib import Path
import cv2
import numpy as np


class OutputSaver:
    """保存每次测试的完整输出"""

    def __init__(self, output_dir: str = str(Path(__file__).resolve().parents[3] / "outputs" / "simulate")):
        self.output_dir = output_dir
        os.makedirs(output_dir, exist_ok=True)

    def create_session_dir(self, session_id: str) -> str:
        """创建会话输出目录

        Returns:
            输出目录的绝对路径
        """
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        session_dir = os.path.join(self.output_dir, f"{timestamp}_{session_id}")
        os.makedirs(session_dir, exist_ok=True)
        return session_dir

    def save_step(
        self,
        session_dir: str,
        step_number: int,
        original_frame: np.ndarray,
        roi_frame: np.ndarray,
        annotated_frame: np.ndarray,
        step_data: dict,
    ) -> dict:
        """保存单步输出

        Returns:
            保存的文件路径字典
        """
        prefix = f"step_{step_number:03d}"
        paths = {}

        # 保存图像
        paths["original"] = os.path.join(session_dir, f"{prefix}_original.jpg")
        cv2.imwrite(paths["original"], original_frame)

        paths["roi"] = os.path.join(session_dir, f"{prefix}_roi.jpg")
        cv2.imwrite(paths["roi"], roi_frame)

        paths["annotated"] = os.path.join(session_dir, f"{prefix}_annotated.jpg")
        cv2.imwrite(paths["annotated"], annotated_frame)

        # 保存日志（JSON）
        paths["log"] = os.path.join(session_dir, f"{prefix}_log.json")
        with open(paths["log"], "w", encoding="utf-8") as f:
            json.dump(step_data, f, ensure_ascii=False, indent=2)

        return paths

    def save_session_summary(self, session_dir: str, summary: dict):
        """保存会话汇总"""
        path = os.path.join(session_dir, "session_summary.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
        return path

    def save_worker_prompt(self, session_dir: str, step_number: int, prompt_text: str):
        """保存 Worker 的完整 prompt（用于调试）"""
        path = os.path.join(session_dir, f"step_{step_number:03d}_prompt.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(prompt_text)
        return path
