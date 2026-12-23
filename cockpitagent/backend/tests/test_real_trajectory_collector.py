import io
import json

import pytest
from PIL import Image

from managers.real_trajectory_collector import RealTrajectoryCollector


def _jpeg(color: tuple[int, int, int]) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (16, 12), color=color).save(output, format="JPEG")
    return output.getvalue()


def _start(collector: RealTrajectoryCollector, session_id: str = "session-1") -> None:
    collector.start_session(
        session_id=session_id,
        task="进入声音设置并打开提示音",
        execution_mode="physical",
        model_size="quantized",
        use_distilled=False,
    )


def test_single_click_done_saves_original_model_coordinate(tmp_path):
    collector = RealTrajectoryCollector(tmp_path / "real_click_done")
    before = _jpeg((255, 0, 0))
    after = _jpeg((0, 255, 0))
    _start(collector)

    collector.record_executed_action(
        session_id="session-1",
        step_index=1,
        action_type="click",
        frame=before,
        coordinate=[156, 321],
        success=True,
    )
    candidate = collector.finalize_success(
        session_id="session-1",
        step_index=2,
        frame=after,
        final_status="success",
        terminate_verified=True,
        done_action_desc="agent.done()",
    )

    assert candidate is not None
    result = collector.save_candidate(candidate["candidate_id"])
    rows = [json.loads(line) for line in collector.data_path.read_text("utf-8").splitlines()]
    assert result["record_count"] == 2
    assert [row["action"] for row in rows] == ["click", "done"]
    assert rows[0]["coordinate"] == [156, 321]
    assert rows[1]["coordinate"] is None
    assert rows[0]["bbox"] is None
    assert rows[0]["trajectory_id"] == rows[1]["trajectory_id"]


def test_multiple_clicks_and_done_are_saved_as_one_trajectory(tmp_path):
    collector = RealTrajectoryCollector(tmp_path / "real_click_done")
    _start(collector)
    collector.record_executed_action(
        session_id="session-1",
        step_index=1,
        action_type="click",
        frame=_jpeg((1, 2, 3)),
        coordinate=[100, 200],
        success=True,
    )
    collector.record_executed_action(
        session_id="session-1",
        step_index=2,
        action_type="click",
        frame=_jpeg((4, 5, 6)),
        coordinate=[300, 400],
        success=True,
    )
    candidate = collector.finalize_success(
        session_id="session-1",
        step_index=3,
        frame=_jpeg((7, 8, 9)),
        final_status="success",
        terminate_verified=True,
        done_action_desc="agent.done()",
    )

    result = collector.save_candidate(candidate["candidate_id"])
    assert result["record_count"] == 3
    assert [row["step_index"] for row in result["records"]] == [1, 2, 3]
    assert [row["action"] for row in result["records"]] == ["click", "click", "done"]


def test_click_wait_click_done_preserves_wait_input_frame(tmp_path):
    collector = RealTrajectoryCollector(tmp_path / "real_click_done")
    _start(collector)
    collector.record_executed_action(
        session_id="session-1",
        step_index=1,
        action_type="click",
        frame=_jpeg((1, 2, 3)),
        coordinate=[100, 200],
        success=True,
    )
    wait_frame = _jpeg((4, 5, 6))
    collector.record_executed_action(
        session_id="session-1",
        step_index=2,
        action_type="wait",
        frame=wait_frame,
        coordinate=None,
        success=True,
    )
    collector.record_executed_action(
        session_id="session-1",
        step_index=3,
        action_type="click",
        frame=_jpeg((7, 8, 9)),
        coordinate=[300, 400],
        success=True,
    )
    candidate = collector.finalize_success(
        session_id="session-1",
        step_index=4,
        frame=_jpeg((10, 11, 12)),
        final_status="success",
        terminate_verified=True,
        done_action_desc="agent.done()",
    )

    assert candidate is not None
    assert candidate["click_count"] == 2
    assert candidate["wait_count"] == 1
    result = collector.save_candidate(candidate["candidate_id"])
    assert [row["action"] for row in result["records"]] == [
        "click",
        "wait",
        "click",
        "done",
    ]
    wait_row = result["records"][1]
    assert wait_row["bbox"] is None
    assert wait_row["coordinate"] is None
    assert wait_row["step_index"] == 2


def test_wait_before_click_is_allowed_but_wait_done_without_click_is_rejected(tmp_path):
    collector = RealTrajectoryCollector(tmp_path / "real_click_done")
    _start(collector)
    collector.record_executed_action(
        session_id="session-1",
        step_index=1,
        action_type="wait",
        frame=_jpeg((1, 1, 1)),
        coordinate=None,
        success=True,
    )
    collector.record_executed_action(
        session_id="session-1",
        step_index=2,
        action_type="click",
        frame=_jpeg((2, 2, 2)),
        coordinate=[500, 500],
        success=True,
    )
    assert collector.finalize_success(
        session_id="session-1",
        step_index=3,
        frame=_jpeg((3, 3, 3)),
        final_status="success",
        terminate_verified=True,
        done_action_desc="agent.done()",
    ) is not None

    _start(collector, session_id="wait-only")
    collector.record_executed_action(
        session_id="wait-only",
        step_index=1,
        action_type="wait",
        frame=_jpeg((4, 4, 4)),
        coordinate=None,
        success=True,
    )
    assert collector.finalize_success(
        session_id="wait-only",
        step_index=2,
        frame=_jpeg((5, 5, 5)),
        final_status="success",
        terminate_verified=True,
        done_action_desc="agent.done()",
    ) is None


@pytest.mark.parametrize(
    "action_type,success",
    [
        ("swipe", True),
        ("double_click", True),
        ("click", False),
        ("wait", False),
    ],
)
def test_unsupported_or_failed_action_disqualifies_trajectory(
    tmp_path, action_type, success
):
    collector = RealTrajectoryCollector(tmp_path / "real_click_done")
    _start(collector)
    collector.record_executed_action(
        session_id="session-1",
        step_index=1,
        action_type=action_type,
        frame=_jpeg((1, 1, 1)),
        coordinate=[100, 100],
        success=success,
    )
    candidate = collector.finalize_success(
        session_id="session-1",
        step_index=2,
        frame=_jpeg((2, 2, 2)),
        final_status="success",
        terminate_verified=True,
        done_action_desc="agent.done()",
    )
    assert candidate is None


def test_unverified_done_is_not_candidate_and_supported_models_are_candidates(tmp_path):
    collector = RealTrajectoryCollector(tmp_path / "real_click_done")
    _start(collector)
    collector.record_executed_action(
        session_id="session-1",
        step_index=1,
        action_type="click",
        frame=_jpeg((1, 1, 1)),
        coordinate=[100, 100],
        success=True,
    )
    assert collector.finalize_success(
        session_id="session-1",
        step_index=2,
        frame=_jpeg((2, 2, 2)),
        final_status="success",
        terminate_verified=False,
        done_action_desc="agent.done()",
    ) is None

    collector.start_session(
        session_id="student-session",
        task="打开蓝牙",
        execution_mode="physical",
        model_size="distilled-c",
        use_distilled=True,
    )
    collector.record_executed_action(
        session_id="student-session",
        step_index=1,
        action_type="click",
        frame=_jpeg((3, 3, 3)),
        coordinate=[100, 100],
        success=True,
    )
    student_candidate = collector.finalize_success(
        session_id="student-session",
        step_index=2,
        frame=_jpeg((4, 4, 4)),
        final_status="success",
        terminate_verified=True,
        done_action_desc="agent.done()",
    )
    assert student_candidate is not None

    collector.start_session(
        session_id="doubao-session",
        task="打开蓝牙",
        execution_mode="physical",
        model_size="doubao",
        use_distilled=False,
    )
    collector.record_executed_action(
        session_id="doubao-session",
        step_index=1,
        action_type="click",
        frame=_jpeg((5, 5, 5)),
        coordinate=[200, 300],
        success=True,
    )
    doubao_candidate = collector.finalize_success(
        session_id="doubao-session",
        step_index=2,
        frame=_jpeg((6, 6, 6)),
        final_status="success",
        terminate_verified=True,
        done_action_desc="done()",
    )
    assert doubao_candidate is not None


def test_candidate_is_one_use_and_identical_images_are_deduplicated(tmp_path):
    collector = RealTrajectoryCollector(tmp_path / "real_click_done")
    image = _jpeg((10, 20, 30))
    _start(collector)
    collector.record_executed_action(
        session_id="session-1",
        step_index=1,
        action_type="click",
        frame=image,
        coordinate=[500, 500],
        success=True,
    )
    candidate = collector.finalize_success(
        session_id="session-1",
        step_index=2,
        frame=image,
        final_status="success",
        terminate_verified=True,
        done_action_desc="agent.done()",
    )
    result = collector.save_candidate(candidate["candidate_id"])

    assert result["record_count"] == 2
    assert len(list(collector.images_dir.glob("*.jpg"))) == 1
    with pytest.raises(ValueError, match="不存在|已保存|已过期"):
        collector.save_candidate(candidate["candidate_id"])


def test_discard_removes_candidate_without_writing_files(tmp_path):
    collector = RealTrajectoryCollector(tmp_path / "real_click_done")
    _start(collector)
    collector.record_executed_action(
        session_id="session-1",
        step_index=1,
        action_type="click",
        frame=_jpeg((1, 2, 3)),
        coordinate=[100, 200],
        success=True,
    )
    candidate = collector.finalize_success(
        session_id="session-1",
        step_index=2,
        frame=_jpeg((3, 2, 1)),
        final_status="success",
        terminate_verified=True,
        done_action_desc="agent.done()",
    )

    assert collector.discard_candidate(candidate["candidate_id"]) is True
    assert collector.data_path.exists() is False
    with pytest.raises(ValueError):
        collector.get_candidate_preview(candidate["candidate_id"])
