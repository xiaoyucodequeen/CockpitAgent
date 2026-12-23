import json
import tempfile
import unittest
from pathlib import Path

from simulate.engine.distillation_saver import DistillationDataSaver


class DistillationDataSaverTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        images_dir = root / "images_20260703"
        images_dir.mkdir()
        (images_dir / "AppList1.jpg").write_bytes(b"fake")
        manifest = {
            "pages": [
                {
                    "page_id": "uog_app_list1",
                    "image": "images_20260703/AppList1.jpg",
                }
            ]
        }
        manifest_path = root / "uog_manifest_20260703.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        self.saver = DistillationDataSaver(
            manifest_path=manifest_path,
            data_path=root / "distillation" / "data.jsonl",
            done_data_path=root / "distillation" / "done_data.jsonl",
            project_root=root,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_save_appends_minimal_record(self):
        record = self.saver.save(
            "AppList1.jpg",
            " 点击能源管理 ",
            [625, 420],
            [550, 350, 700, 500],
        )

        self.assertEqual(
            record,
            {
                "image_path": "images_20260703/AppList1.jpg",
                "image_id": "AppList1",
                "task": "点击能源管理",
                "bbox": [550, 350, 700, 500],
                "coordinate": [625, 420],
            },
        )
        rows = [
            json.loads(line)
            for line in self.saver.data_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(rows, [record])

    def test_save_rejects_unknown_image(self):
        with self.assertRaisesRegex(ValueError, "不在蒸馏图库 manifest 中"):
            self.saver.save("Unknown.jpg", "点击设置", [500, 500], [400, 400, 600, 600])

    def test_save_rejects_invalid_coordinates(self):
        for coordinate in ([-1, 500], [1001, 500], [500], ["500", 500]):
            with self.subTest(coordinate=coordinate):
                with self.assertRaises(ValueError):
                    self.saver.save(
                        "AppList1.jpg",
                        "点击能源管理",
                        coordinate,
                        [400, 400, 600, 600],
                    )

    def test_save_rejects_invalid_bbox(self):
        for bbox in (
            [-1, 400, 600, 600],
            [400, 400, 1001, 600],
            [600, 400, 400, 600],
            [400, 600, 600, 400],
            [400, 400, 600],
        ):
            with self.subTest(bbox=bbox):
                with self.assertRaises(ValueError):
                    self.saver.save("AppList1.jpg", "点击能源管理", [500, 500], bbox)

    def test_save_rejects_coordinate_outside_bbox(self):
        with self.assertRaisesRegex(ValueError, "不在 bbox 内"):
            self.saver.save(
                "AppList1.jpg",
                "点击能源管理",
                [700, 700],
                [400, 400, 600, 600],
            )

    def test_save_done_appends_verified_teacher_record(self):
        record = self.saver.save_done("AppList1.jpg", " 进入应用列表 ")

        self.assertEqual(
            record,
            {
                "image_path": "images_20260703/AppList1.jpg",
                "image_id": "AppList1",
                "task": "进入应用列表",
                "action": "done",
                "bbox": None,
                "coordinate": None,
            },
        )
        rows = [
            json.loads(line)
            for line in self.saver.done_data_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(rows, [record])

    def test_save_done_rejects_duplicate(self):
        self.saver.save_done("AppList1.jpg", "进入应用列表")
        with self.assertRaisesRegex(ValueError, "done 数据已存在"):
            self.saver.save_done("AppList1.jpg", "进入应用列表")

    def test_save_done_rejects_unknown_image_and_empty_task(self):
        with self.assertRaisesRegex(ValueError, "不在蒸馏图库 manifest 中"):
            self.saver.save_done("Unknown.jpg", "进入应用列表")
        with self.assertRaisesRegex(ValueError, "task 不能为空"):
            self.saver.save_done("AppList1.jpg", "   ")


if __name__ == "__main__":
    unittest.main()
