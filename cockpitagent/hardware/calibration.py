import cv2
import numpy as np
import json
import os
import sys
import re
import time
import datetime

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

try:
    from robot.api import DobotApiDashboard
    ROBOT_AVAILABLE = True
except ImportError:
    ROBOT_AVAILABLE = False
    print("警告: 未找到 robot.api, 将使用模拟模式")

# 机器人
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[2] / ".env")
ROBOT_IP = os.getenv("ROBOT_IP", "127.0.0.1")
ROBOT_PORT = 29999

# Charuco 板参数
CHARUCO_SQUARES_X = 16
CHARUCO_SQUARES_Y = 9
CHARUCO_SQUARE_LENGTH = 0.02158
CHARUCO_MARKER_LENGTH = 0.0161

8
CHARUCO_DICT = cv2.aruco.DICT_5X5_250

# 自动标定旋转参数
REFINE_POSE_ANGLE = 30
REFINE_POSE_NUM = 10

# 9 点点击测试
TARGET_IDS = [0, 7, 14, 74, 67, 60, 105, 112, 119]
TARGET_IDS = [0, 14, 119, 105]
HOVER_HEIGHT_MM = 5     # 横向移动时离屏幕的安全距离 (= robot_controller 中的 click_height_mm)
PRESS_DEPTH_MM  = 5     # 按下深度

# adjust_end 迭代收敛
ADJUST_END_MAX_ITERS = 3
ADJUST_END_TOL_DEG = 0.3

# ============================== 文件路径 ==============================
# 内部使用
CALIB_JSON = "eye_in_hand_calibration.json"
TOOL_JSON  = "tool_calibration.json"

# 给 robot_controller 用的(文件名必须与 robot_controller.py 中的常量一致)
CAMERA_INTRINSICS_JSON = "camera_intrinsics.json"
IMAGE2TOOL_JSON        = "image2tool.json"
POI_JSON               = "POI.json"
CALIB_SETTING_CONFIG   = "calibration_setting.config"

def calc_charuco_size(y,w,h):
    global CHARUCO_SQUARE_LENGTH, CHARUCO_MARKER_LENGTH
    # y屏幕对角线英寸，w屏幕分辨率宽度，h屏幕分辨率高度
    x=np.sqrt(w*w+h*h)
    y*=0.0254 # 英寸转化为米
    W=y*w/x
    H=y*h/x
    if W/H<16/9:
        CHARUCO_SQUARE_LENGTH=W/16
    else:
        CHARUCO_SQUARE_LENGTH=H/9
    CHARUCO_MARKER_LENGTH=CHARUCO_SQUARE_LENGTH*161/215.8 # 方块大小，码大小

class FullCalibration:
    def __init__(self, touch_refine=False, lazy_connect=False):
        self.poses = []
        self.images = []
        self.camera_intrinsincs = None
        self.T_camera_to_end = None
        self.T_board_to_base = None     # 标定时的板基坐标(仅用于诊断/兼容,不再用于调平)
        self.T_end_to_tool = None

        # 当前(实时) PnP 结果
        self.T_board_to_tool = None
        self.id_to_board_xy  = {}

        # 给 robot_controller 用的
        self.homography_image_to_tool_mm = None   # undistorted pixel -> tool xy (mm)
        self.tool_screen_distance_mm     = None   # 板平面在工具系下的 z 距离 (mm)

        self.home_angles = None
        self.current_pose = [0.0] * 6  # 模拟模式

        self.dashboard = None
        self._connected = False
        self.camera = None
        self.touch_refine = touch_refine

        if not lazy_connect:
            self.connect()
            self._init_camera()

        # ChArUco 检测
        dictionary = cv2.aruco.getPredefinedDictionary(CHARUCO_DICT)
        board = cv2.aruco.CharucoBoard(
            size=(CHARUCO_SQUARES_X, CHARUCO_SQUARES_Y),
            squareLength=CHARUCO_SQUARE_LENGTH,
            markerLength=CHARUCO_MARKER_LENGTH,
            dictionary=dictionary,
        )
        self.detector_full = cv2.aruco.CharucoDetector(board)
        self.detector_single = None

        # 加载已有手眼标定,否则现场标(非延迟连接模式下)
        if os.path.exists(CALIB_JSON):
            with open(CALIB_JSON, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.camera_intrinsincs = {
                "K":          np.array(data["camera_matrix"]),
                "dist":       np.array(data["distortion_coefficients"]),
                "image_size": tuple(data["image_size"]),
                "rms":        float(data["reprojection_error"]),
            }
            self.T_camera_to_end = np.array(data["T_camera_to_end"])
            if "T_board_to_base" in data:
                self.T_board_to_base = np.array(data["T_board_to_base"])
            print(f"[init] 已加载 {CALIB_JSON}, 误差 {data.get('hand_eye_error_mm', '?')} mm")
        elif not lazy_connect:
            self.vision_calibration()

        # 加载工具标定
        if os.path.exists(TOOL_JSON):
            with open(TOOL_JSON, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.T_end_to_tool = np.array(data["T_end_to_tool"])
            print(f"[init] 已加载 {TOOL_JSON}")
        else:
            self.T_end_to_tool = np.eye(4)
            print(f"[init] 未找到 {TOOL_JSON}, T_end_to_tool 默认单位阵")

        # 加载 image2tool.json（homography + tool_screen_distance）
        self._load_image2tool()

    def _load_image2tool(self):
        """从 image2tool.json 恢复 homography 和 tool_screen_distance_mm。"""
        if os.path.exists(IMAGE2TOOL_JSON):
            try:
                with open(IMAGE2TOOL_JSON, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if "homography" in data:
                    self.homography_image_to_tool_mm = np.array(data["homography"])
                    print(f"[init] 已加载 {IMAGE2TOOL_JSON} homography")
                if "tool_screen_distance_mm" in data:
                    self.tool_screen_distance_mm = float(data["tool_screen_distance_mm"])
                    print(f"[init] 已加载 tool_screen_distance_mm = {self.tool_screen_distance_mm:.2f} mm")
            except Exception as e:
                print(f"[init] 加载 {IMAGE2TOOL_JSON} 失败: {e}")

    # ---------------- 连接管理 (Web 场景下延迟连接) ----------------
    def is_connected(self):
        return self._connected

    def connect(self):
        """连接机器人 dashboard。已连接时直接返回 True。"""
        if self._connected:
            return True
        if ROBOT_AVAILABLE:
            self.dashboard = DobotApiDashboard(ROBOT_IP, ROBOT_PORT)
            result = self.dashboard.EnableRobot()
            if "0" not in str(result):
                raise Exception(f"使能失败: {result}")
            self.dashboard.ClearError()
        else:
            self.dashboard = None
            print("警告: 未找到 robot.api, 将使用模拟模式")
        if self.dashboard is not None:
            self.dashboard.SpeedFactor(100)
        self._connected = True
        return True

    def disconnect(self):
        """断开机器人连接并释放相机。"""
        self._close_dashboard()
        if self.camera is not None:
            try:
                self.camera.release()
            except Exception:
                pass
            self.camera = None
        self._connected = False

    def _init_camera(self):
        """初始化并打开相机。"""
        if self.camera is not None:
            return
        self.camera = None
        for camera_id in [0, 1]:
            cam = cv2.VideoCapture(camera_id)
            if cam.isOpened():
                self.camera = cam
                break
        if self.camera is None:
            raise RuntimeError("没有可用相机")
        self.camera.set(cv2.CAP_PROP_FRAME_WIDTH, 4000)
        self.camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 3000)
        self.camera.set(cv2.CAP_PROP_BRIGHTNESS, 128)
        self.camera.set(cv2.CAP_PROP_CONTRAST, 128)
        self.camera.set(cv2.CAP_PROP_SATURATION, 128)

    # ---------------- 资源清理 ----------------
    def _close_dashboard(self):
        """关闭本类持有的机械臂连接,释放 29999 端口给其他客户端(如 RobotController)."""
        if self.dashboard is not None:
            try:
                self.dashboard.close()
            except Exception as e:
                print(f"[_close_dashboard] 关闭异常: {e}")
            self.dashboard = None

    def cleanup(self):
        """释放所有资源 (相机 + 机械臂 + cv2 窗口)."""
        self._close_dashboard()
        if self.camera is not None:
            try:
                self.camera.release()
            except Exception:
                pass
            self.camera = None
        try:
            cv2.destroyAllWindows()
        except Exception:
            pass

    def __del__(self):
        try:
            self.cleanup()
        except Exception:
            pass

    # ---------------- 机械臂封装 ----------------
    def _get_pose(self, user=0):
        if not ROBOT_AVAILABLE or self.dashboard is None:
            return self.current_pose.copy()
        pose_str = str(self.dashboard.GetPose(user=user, tool=0))
        m = re.search(r'\{([^}]+)\}', pose_str)
        if not m:
            raise RuntimeError(f"解析位姿失败: {pose_str}")
        return [float(v.strip()) for v in m.group(1).split(',')][:6]

    def _get_angle(self):
        if not ROBOT_AVAILABLE or self.dashboard is None:
            return [0] * 6
        angle_str = str(self.dashboard.GetAngle())
        m = re.search(r'\{([^}]+)\}', angle_str)
        if not m:
            raise RuntimeError(f"解析关节角度失败: {angle_str}")
        return [float(v.strip()) for v in m.group(1).split(',')]

    def _get_data(self, seconds=1, target_frames=5, max_tries=200):
        time.sleep(seconds)

        # 清空缓冲区里的旧帧
        for _ in range(5):
            self.camera.read()

        image_mean = None
        cnt = 0
        fail = 0
        for _ in range(max_tries):
            ret, image = self.camera.read()
            if not ret or image is None:
                fail += 1
                time.sleep(0.05)
                continue
            if image_mean is None:
                image_mean = image.astype(np.float32)
            else:
                image_mean += image.astype(np.float32)
            cnt += 1
            if cnt >= target_frames:
                break

        if cnt == 0:
            print(f"[相机] {max_tries} 次读取全部失败,尝试重新打开相机")
            self.camera.release()
            time.sleep(0.5)
            self.camera = cv2.VideoCapture(0)
            self.camera.set(cv2.CAP_PROP_FRAME_WIDTH, 4000)
            self.camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 3000)
            for _ in range(10):
                self.camera.read()
            ret, image = self.camera.read()
            if not ret or image is None:
                raise RuntimeError("相机持续读取失败,请检查 USB 连接和相机占用情况")
            image_mean = image.astype(np.float32)
            cnt = 1

        if fail > 0:
            print(f"[相机] 本次采集失败 {fail} 次, 成功 {cnt} 次")

        image_mean = (image_mean / cnt).astype(np.uint8)
        cv2.imshow("", cv2.resize(image_mean, (640, 480)))
        cv2.waitKey(1)
        self.images.append(image_mean)
        self.poses.append(self._get_pose())

    def _grab_frame(self, settle_seconds=0.5, target_frames=3):
        """单纯抓一帧用于实时检测,不入 self.images / self.poses."""
        time.sleep(settle_seconds)
        for _ in range(5):
            self.camera.read()
        image_mean = None
        cnt = 0
        for _ in range(50):
            ret, image = self.camera.read()
            if not ret or image is None:
                time.sleep(0.05)
                continue
            if image_mean is None:
                image_mean = image.astype(np.float32)
            else:
                image_mean += image.astype(np.float32)
            cnt += 1
            if cnt >= target_frames:
                break
        if cnt == 0:
            raise RuntimeError("相机读取失败")
        return (image_mean / cnt).astype(np.uint8)

    # ---------------- 内参 / 手眼 ----------------
    def _camera_calibration(self):
        """ChArUco 内参标定 + 亚像素精细化, 同时保存板→相机外参供手眼标定使用"""
        if len(self.images) < 3:
            raise RuntimeError(f"标定图像不足: {len(self.images)} < 3")

        board = self.detector_full.getBoard()
        subpix_win  = (18, 18)
        subpix_zero = (-1, -1)
        subpix_crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 50, 1e-3)

        all_obj_points, all_img_points = [], []
        image_size = None
        valid_indices = []

        for idx, image in enumerate(self.images):
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
            if image_size is None:
                image_size = (gray.shape[1], gray.shape[0])

            ch_corners, ch_ids, _, _ = self.detector_full.detectBoard(gray)
            if ch_ids is None or len(ch_ids) < 4:
                print(f"[内参] 图 {idx} 角点不足, 跳过")
                continue

            ch_corners = cv2.cornerSubPix(
                gray, ch_corners.astype(np.float32),
                subpix_win, subpix_zero, subpix_crit,
            )
            obj_pts, img_pts = board.matchImagePoints(ch_corners, ch_ids)
            if obj_pts is None or len(obj_pts) < 4:
                print(f"[内参] 图 {idx} matchImagePoints 失败, 跳过")
                continue

            all_obj_points.append(obj_pts)
            all_img_points.append(img_pts)
            valid_indices.append(idx)

        if len(all_obj_points) < 3:
            raise RuntimeError(f"有效图像不足: {len(all_obj_points)}")

        rms, K, dist, rvecs, tvecs = cv2.calibrateCamera(
            all_obj_points, all_img_points, image_size, None, None,
            criteria=(cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 100, 1e-6),
        )
        print(f"[内参] RMS={rms:.4f}px, 使用 {len(all_obj_points)} 张图")

        self.camera_intrinsincs = {
            "K": K, "dist": dist, "image_size": image_size, "rms": float(rms),
        }
        self.calib_rvecs = rvecs
        self.calib_tvecs = tvecs
        self.calib_valid_indices = valid_indices

    def _pose_to_transform(self, pose):
        """Dobot 位姿 [x,y,z,rx,ry,rz](mm, 度) → 4x4 齐次矩阵(米)"""
        x, y, z, rx, ry, rz = pose
        x, y, z = x / 1000.0, y / 1000.0, z / 1000.0
        rx, ry, rz = np.deg2rad([rx, ry, rz])

        cx, sx = np.cos(rx), np.sin(rx)
        cy, sy = np.cos(ry), np.sin(ry)
        cz, sz = np.cos(rz), np.sin(rz)

        Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
        Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
        Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
        R  = Rz @ Ry @ Rx

        T = np.eye(4)
        T[:3, :3] = R
        T[:3,  3] = [x, y, z]
        return T

    def _transform_to_pose(self, transform):
        """4x4 齐次矩阵(米) → Dobot 位姿 [x,y,z,rx,ry,rz](mm, 度)"""
        R = transform[:3, :3]
        t = transform[:3,  3]
        x, y, z = (t * 1000.0).tolist()

        sy = np.clip(-R[2, 0], -1.0, 1.0)
        ry = np.arcsin(sy)
        cy = np.cos(ry)

        if abs(cy) > 1e-6:
            rx = np.arctan2(R[2, 1], R[2, 2])
            rz = np.arctan2(R[1, 0], R[0, 0])
        else:
            rz = 0.0
            rx = np.arctan2(-R[1, 2], R[1, 1])

        rx, ry, rz = np.rad2deg([rx, ry, rz])
        return [x, y, z, rx, ry, rz]

    def _hand_eye_calibration(self):
        """eye-in-hand 手眼标定。需先调用 _camera_calibration 拿到 rvecs/tvecs。"""
        self._camera_calibration()

        valid_poses = [self.poses[i] for i in self.calib_valid_indices]
        if len(valid_poses) < 3:
            raise RuntimeError(f"手眼标定样本不足: {len(valid_poses)} < 3")

        R_gripper2base, t_gripper2base = [], []
        for pose in valid_poses:
            T = self._pose_to_transform(pose)
            R_gripper2base.append(T[:3, :3])
            t_gripper2base.append(T[:3, 3])

        R_target2cam, t_target2cam = [], []
        for rvec, tvec in zip(self.calib_rvecs, self.calib_tvecs):
            R, _ = cv2.Rodrigues(rvec)
            R_target2cam.append(R)
            t_target2cam.append(tvec.reshape(3))

        R_cam2gripper, t_cam2gripper = cv2.calibrateHandEye(
            R_gripper2base, t_gripper2base,
            R_target2cam,   t_target2cam,
            method=cv2.CALIB_HAND_EYE_TSAI,
        )
        self.T_camera_to_end = np.eye(4)
        self.T_camera_to_end[:3, :3] = R_cam2gripper
        self.T_camera_to_end[:3,  3] = t_cam2gripper.reshape(3)

        T_list = []
        for i, pose in enumerate(valid_poses):
            T_end2base = self._pose_to_transform(pose)
            T_board2cam = np.eye(4)
            T_board2cam[:3, :3] = R_target2cam[i]
            T_board2cam[:3,  3] = t_target2cam[i]
            T_list.append(T_end2base @ self.T_camera_to_end @ T_board2cam)

        t_mean = np.mean([T[:3, 3] for T in T_list], axis=0)
        R_sum  = np.sum( [T[:3, :3] for T in T_list], axis=0)
        U, _, Vt = np.linalg.svd(R_sum)
        if np.linalg.det(U @ Vt) < 0:
            Vt[-1, :] *= -1
        R_mean = U @ Vt

        self.T_board_to_base = np.eye(4)
        self.T_board_to_base[:3, :3] = R_mean
        self.T_board_to_base[:3,  3] = t_mean

        out_dir = "debug_handeye"
        os.makedirs(out_dir, exist_ok=True)
        pos_err = []
        for k, (T, idx) in enumerate(zip(T_list, self.calib_valid_indices)):
            err_mm = np.linalg.norm(T[:3, 3] - t_mean) * 1000
            pos_err.append(err_mm)
            fname = f"{idx:03d}_{err_mm:.2f}mm.png"
            cv2.imwrite(os.path.join(out_dir, fname), self.images[idx])
            print(f"  样本 {idx:03d}: 偏差 {err_mm:.2f} mm")

        print(f"[手眼] T_camera_to_end =\n{self.T_camera_to_end}")
        print(f"[手眼] T_board_to_base 平移 = {t_mean*1000} mm")
        print(f"[手眼] 偏差 (mm): max={max(pos_err):.2f}, mean={np.mean(pos_err):.2f}")

        # —— 保存原始图像和位姿,供离线复用 ——
        data_dir = "calibration_data"
        os.makedirs(data_dir, exist_ok=True)
        for i, img in enumerate(self.images):
            cv2.imwrite(os.path.join(data_dir, f"{i:03d}.png"), img)
        with open(os.path.join(data_dir, "poses.json"), "w", encoding="utf-8") as f:
            json.dump(self.poses, f, indent=2, ensure_ascii=False)
        print(f"[保存] 原始数据 → {data_dir}/ ({len(self.images)} 张图 + poses.json)")

    def save_calibration(self, path=CALIB_JSON):
        """保存相机内参 + 手眼标定结果到 JSON; 同时另存一份 camera_intrinsics.json 给 robot_controller."""
        if self.T_camera_to_end is None:
            raise RuntimeError("T_camera_to_end 未标定")
        if self.camera_intrinsincs is None:
            raise RuntimeError("相机内参未标定")

        valid_poses = [self.poses[i] for i in self.calib_valid_indices]
        T_list, T_end2base_list = [], []
        for i, pose in enumerate(valid_poses):
            T_end2base = self._pose_to_transform(pose)
            T_end2base_list.append(T_end2base)
            R, _ = cv2.Rodrigues(self.calib_rvecs[i])
            T_board2cam = np.eye(4)
            T_board2cam[:3, :3] = R
            T_board2cam[:3,  3] = self.calib_tvecs[i].reshape(3)
            T_list.append(T_end2base @ self.T_camera_to_end @ T_board2cam)

        t_mean_board = np.mean([T[:3, 3] for T in T_list], axis=0)
        pos_err = [np.linalg.norm(T[:3, 3] - t_mean_board) * 1000 for T in T_list]
        mean_err = float(np.mean(pos_err))

        t_mean_end = np.mean([T[:3, 3] for T in T_end2base_list], axis=0)
        R_sum = np.sum([T[:3, :3] for T in T_end2base_list], axis=0)
        U, _, Vt = np.linalg.svd(R_sum)
        if np.linalg.det(U @ Vt) < 0:
            Vt[-1, :] *= -1
        R_mean_end = U @ Vt
        T_end_to_base_mean = np.eye(4)
        T_end_to_base_mean[:3, :3] = R_mean_end
        T_end_to_base_mean[:3,  3] = t_mean_end

        K        = self.camera_intrinsincs["K"]
        dist     = self.camera_intrinsincs["dist"]
        img_size = self.camera_intrinsincs["image_size"]
        rms      = self.camera_intrinsincs["rms"]

        result = {
            "camera_matrix": K.tolist(),
            "distortion_coefficients": dist.tolist(),
            "image_size": list(img_size),
            "reprojection_error": float(rms),
            "T_camera_to_end":   self.T_camera_to_end.tolist(),
            "T_end_to_base":     T_end_to_base_mean.tolist(),
            "T_board_to_base":   self.T_board_to_base.tolist(),
            "hand_eye_error_mm": mean_err,
            "num_samples": len(valid_poses),
            "timestamp": datetime.datetime.now().isoformat(),
            "board_type": "charuco",
            "board_params": {
                "squares_x": CHARUCO_SQUARES_X,
                "squares_y": CHARUCO_SQUARES_Y,
                "square_length": CHARUCO_SQUARE_LENGTH,
                "marker_length": CHARUCO_MARKER_LENGTH,
            },
        }

        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        print(f"[保存] {path}, RMS={rms:.4f}px, 误差={mean_err:.4f}mm, n={len(valid_poses)}")

        # 同步给 robot_controller 的 camera_intrinsics.json
        self._save_camera_intrinsics_json()
        return path

    def _save_camera_intrinsics_json(self, path=CAMERA_INTRINSICS_JSON):
        """单独写一份纯内参,供 robot_controller 加载."""
        if self.camera_intrinsincs is None:
            return
        K        = self.camera_intrinsincs["K"]
        dist     = self.camera_intrinsincs["dist"]
        img_size = self.camera_intrinsincs["image_size"]
        rms      = self.camera_intrinsincs.get("rms", 0.0)
        intrinsics = {
            "camera_matrix": K.tolist(),
            "distortion_coefficients": dist.tolist(),
            "image_size": list(img_size),
            "reprojection_error": float(rms),
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(intrinsics, f, indent=2, ensure_ascii=False)
        print(f"[保存] {path}")

    # ---------------- 共用: 实时 PnP ----------------
    def _solve_board_to_camera(self, image=None):
        """从图像求 ChArUco 板在相机坐标系下的位姿 T_board_to_camera (米单位).
        返回 (T_b2c, ch_corners, ch_ids, image)."""
        if self.camera_intrinsincs is None:
            raise RuntimeError("相机内参未标定, 无法解 PnP")

        if image is None:
            image = self._grab_frame()

        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        ch_corners, ch_ids, _, _ = self.detector_full.detectBoard(gray)
        if ch_ids is None or len(ch_ids) < 4:
            raise RuntimeError(f"角点不足: {0 if ch_ids is None else len(ch_ids)}")

        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 50, 1e-3)
        ch_corners = cv2.cornerSubPix(
            gray, ch_corners.astype(np.float32),
            (18, 18), (-1, -1), criteria,
        )

        # 显示提取到的角点 (带 id)
        disp = image.copy() if image.ndim == 3 else cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
        cv2.aruco.drawDetectedCornersCharuco(disp, ch_corners, ch_ids, (0, 0, 255))
        h, w = disp.shape[:2]
        scale = min(1.0, 800 / w)
        cv2.imshow("solvePnP corners",
                   cv2.resize(disp, (int(w * scale), int(h * scale))))
        cv2.waitKey(1)

        board = self.detector_full.getBoard()
        obj_pts, img_pts = board.matchImagePoints(ch_corners, ch_ids)
        if obj_pts is None or len(obj_pts) < 4:
            raise RuntimeError("matchImagePoints 失败")

        K    = self.camera_intrinsincs["K"]
        dist = self.camera_intrinsincs["dist"]
        img_pts_undist = cv2.undistortPoints(img_pts, K, dist, P=K)

        ok, rvec, tvec = cv2.solvePnP(
            obj_pts, img_pts_undist, K, np.zeros(5),
            flags=cv2.SOLVEPNP_ITERATIVE,
        )
        if not ok:
            raise RuntimeError("solvePnP 失败")
        R, _ = cv2.Rodrigues(rvec)

        T_b2c = np.eye(4)
        T_b2c[:3, :3] = R
        T_b2c[:3,  3] = tvec.ravel()
        return T_b2c, ch_corners, ch_ids, image

    # ---------------- 调平 ----------------
    def vision_adjust_end(self, max_iters=ADJUST_END_MAX_ITERS, tol_deg=ADJUST_END_TOL_DEG):
        """从当前拍摄图像求解 PnP 调平末端,使其姿态与 ChArUco 板姿态对齐.
        每次迭代:拍图 → PnP → T_board_to_base(实时) → 让末端旋转对齐板姿态.
        最后把对齐后的关节角写入 CALIB_JSON 和 POI.json 的 'original' 条目."""
        if self.T_camera_to_end is None:
            raise RuntimeError("T_camera_to_end 未标定")

        for it in range(max_iters):
            time.sleep(2)
            # 1) 拍当前帧并求 PnP -> T_board_to_camera
            T_b2c, _, _, _ = self._solve_board_to_camera()
            cur_pose = self._get_pose()
            T_e2b = self._pose_to_transform(cur_pose)
            # 2) 实时 T_board_to_base (不依赖标定时存的)
            T_b2b = T_e2b @ self.T_camera_to_end @ T_b2c

            R_cur    = T_e2b[:3, :3]
            R_target = T_b2b[:3, :3]   # 目标:末端 R 与板 R 一致(板 z 朝屏幕内,末端 z 也朝内)

            # 3) 评估末端 z 与板 z 的夹角
            z_end   = R_cur[:, 2]
            z_board = R_target[:, 2]
            cos_a = float(np.clip(np.dot(z_end, z_board), -1.0, 1.0))
            angle_deg = float(np.rad2deg(np.arccos(cos_a)))
            print(f"[adjust_end] iter {it}: 末端z 与 板z 夹角 = {angle_deg:.3f}°")

            if angle_deg < tol_deg:
                print(f"[adjust_end] 已收敛 (< {tol_deg}°)")
                break

            # 4) 移动:末端旋转设为 R_target, 平移保持
            T_target = np.eye(4)
            T_target[:3, :3] = R_target
            T_target[:3,  3] = T_e2b[:3, 3]
            target_pose = self._transform_to_pose(T_target)
            print(f"[adjust_end] iter {it}: 当前 pose={cur_pose}")
            print(f"[adjust_end] iter {it}: 目标 pose={target_pose}")

            if ROBOT_AVAILABLE and self.dashboard is not None:
                self.dashboard.MovJ(*target_pose, coordinateMode=0, user=0, tool=0,
                                    a=50, v=50, cp=0)
                time.sleep(3)
            else:
                self.current_pose = target_pose

        # 保存对齐后的关节角到 CALIB_JSON 和 POI.json
        angles = self._get_angle()
        self.home_angles = angles
        self._save_original_angles(angles)

        final_pose = self._get_pose()
        print(f"[adjust_end] 最终 pose: {final_pose}")
        return final_pose

    def _save_original_angles(self, angles):
        """把 'original' 关节角同步写入 CALIB_JSON 和 POI.json."""
        record = {
            "name": "original",
            "angles": {f"j{i+1}": round(angles[i], 4) for i in range(6)},
        }

        # 1) eye_in_hand_calibration.json (内部使用,放在 saved_poses 里)
        if os.path.exists(CALIB_JSON):
            with open(CALIB_JSON, "r", encoding="utf-8") as f:
                data = json.load(f)
        else:
            data = {}
        data.setdefault("saved_poses", [])
        data["saved_poses"] = [r for r in data["saved_poses"]
                               if r.get("name") != "original"]
        data["saved_poses"].append(record)
        with open(CALIB_JSON, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

        # 2) POI.json (robot_controller 直接读列表)
        if os.path.exists(POI_JSON):
            try:
                with open(POI_JSON, "r", encoding="utf-8") as f:
                    poi_data = json.load(f)
                if not isinstance(poi_data, list):
                    poi_data = []
            except Exception:
                poi_data = []
        else:
            poi_data = []
        poi_data = [e for e in poi_data if e.get("name") != "original"]
        poi_data.append(record)
        with open(POI_JSON, "w", encoding="utf-8") as f:
            json.dump(poi_data, f, indent=2, ensure_ascii=False)

        print(f"[保存] 'original' 关节角 → {CALIB_JSON} 和 {POI_JSON}")

    # ---------------- 标定主流程 ----------------
    def vision_calibration(self):
        if self.camera is None:
            self._init_camera()

        if os.path.exists(CAMERA_INTRINSICS_JSON) and os.path.exists(CALIB_JSON):
            print("相机标定文件已存在，跳过视觉标定")
            return

        print("=" * 60)
        print("步骤 1: 拖拽机械臂到相机能完整看见 ChArUco 板的位置")
        print("        Enter = 开始标定    ESC = 取消")
        print("=" * 60)

        WIN = "drag_to_position"
        cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
        # 替换800为800
        cv2.resizeWindow(WIN, 800, 600)
        confirmed = False
        while True:
            frame = self._grab_frame(settle_seconds=0.0, target_frames=1)
            h, w = frame.shape[:2]
            scale = min(1.0, 800 / w)
            cv2.imshow(WIN, cv2.resize(frame, (int(w * scale), int(h * scale))))
            key = cv2.waitKey(30) & 0xFF
            if key in (13, 10):
                confirmed = True
                break
            if key == 27:
                break
        cv2.destroyWindow(WIN)
        if not confirmed:
            print("[标定] 用户取消")
            return

        print("标定相机内参和手眼")
        def _movj_joint_lerp(q_start, q_end, n_samples, a=100, v=100):
            q_start = np.array(q_start)
            q_end   = np.array(q_end)
            for i in range(1, n_samples + 1):
                alpha = i / (n_samples + 1)
                q = (1 - alpha) * q_start + alpha * q_end
                print(f"[插值 {i+1}/{n_samples}] alpha={alpha:.2f} q={q.tolist()}")
                self.dashboard.MovJ(*q.tolist(), coordinateMode=1, a=a, v=v, cp=100)
                self._get_data()

        angle = self._get_angle()
        st, ed = 9, 25
        end_delay = 3

        rx = 45
        self.dashboard.RelMovJTool(0, 0, 0, rx, 0, 90, a=100, v=100, cp=100)
        self._get_data(end_delay)
        q_start = self._get_angle()
        self.dashboard.MovJ(*angle, coordinateMode=1, a=100, v=100, cp=100)
        self.dashboard.RelMovJTool(0, 0, 10, rx, 0, -90, a=100, v=100, cp=100)
        self._get_data(end_delay)
        q_end = self._get_angle()
        _movj_joint_lerp(q_end, q_start, n_samples=30)
        self.images = self.images[st:ed]
        self.poses  = self.poses[st:ed]

        self._hand_eye_calibration()
        self.save_calibration()

        self.dashboard.MovJ(*angle, coordinateMode=1, a=100, v=100, cp=100)
        self.save_calibration()

    def move_to_original(self, json_path=CALIB_JSON):
        """从 JSON 读 'original' 关节角, 关节运动过去.
        优先读 CALIB_JSON, 没有就读 POI.json."""
        record = None
        if os.path.exists(json_path):
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            record = next(
                (r for r in data.get("saved_poses", []) if r.get("name") == "original"),
                None,
            )
        if record is None and os.path.exists(POI_JSON):
            with open(POI_JSON, "r", encoding="utf-8") as f:
                poi = json.load(f)
            if isinstance(poi, list):
                record = next((r for r in poi if r.get("name") == "original"), None)

        if record is None:
            raise RuntimeError(f"找不到 'original' 关节角(查过 {json_path} 和 {POI_JSON})")

        a = record["angles"]
        angles = [a["j1"], a["j2"], a["j3"], a["j4"], a["j5"], a["j6"]]
        print(f"[move_to_original] 目标关节角: {angles}")
        if ROBOT_AVAILABLE and self.dashboard is not None:
            self.dashboard.MovJ(*angles, coordinateMode=1, a=50, v=50, cp=0)
            time.sleep(3)
        return angles

    # ---------------- 像素 → 工具 ----------------
    def get_pixel_to_move(self):
        """机械臂调平后拍一帧,提取 ChArUco → PnP → 计算:
            - self.T_board_to_tool             4x4 (米)
            - self.id_to_board_xy              { id: [Xb, Yb, 0] }
            - self.homography_image_to_tool_mm 3x3, undistorted像素 → 工具 xy(mm)
            - self.tool_screen_distance_mm     工具到屏幕距离 (mm)
        返回 (image, ch_corners, ch_ids).
        """
        T_b2c, ch_corners, ch_ids, image = self._solve_board_to_camera()

        # 板系 → 相机系 → 末端 → 工具
        self.T_board_to_tool = self.T_end_to_tool @ self.T_camera_to_end @ T_b2c

        # 所有角点的板坐标 (3D, z=0)
        board = self.detector_full.getBoard()
        obj_pts_all = board.getChessboardCorners()   # (N, 3), 米
        self.id_to_board_xy = {}
        detected_ids = ch_ids.ravel().tolist()
        for tid in detected_ids:
            self.id_to_board_xy[int(tid)] = obj_pts_all[int(tid)]

        # ----- 算 image → tool 的单应 (mm), 给 robot_controller 用 -----
        # 已用 K 去畸变,所以这里的 H 直接作用于 undistorted 像素
        K = self.camera_intrinsincs["K"]
        R_b2c = T_b2c[:3, :3]
        t_b2c = T_b2c[:3,  3]
        # H_board_to_image (米单位的板平面 → 像素): K @ [r1 | r2 | t]
        H_b2i = K @ np.column_stack([R_b2c[:, 0], R_b2c[:, 1], t_b2c])
        H_i2b = np.linalg.inv(H_b2i)   # undistorted 像素 → 板 xy(米, 因为 z=0)

        # 板 xy → 工具 xy 的 2D 仿射(在工具系下,板的 xy 通过 R_b2t 投影 + 平移)
        R_b2t = self.T_board_to_tool[:3, :3]
        t_b2t = self.T_board_to_tool[:3,  3]
        A_b2t = np.array([
            [R_b2t[0, 0], R_b2t[0, 1], t_b2t[0]],
            [R_b2t[1, 0], R_b2t[1, 1], t_b2t[1]],
            [0.0,         0.0,         1.0     ],
        ])
        H_i2t_m  = A_b2t @ H_i2b                                  # → 工具 xy (米)
        H_i2t_mm = np.diag([1000.0, 1000.0, 1.0]) @ H_i2t_m        # → 工具 xy (mm)
        self.homography_image_to_tool_mm = H_i2t_mm
        self.tool_screen_distance_mm = float(abs(t_b2t[2]) * 1000.0)

        # ----- 保存 image2tool.json (保留已有 boundary_points) -----
        data = {}
        if os.path.exists(IMAGE2TOOL_JSON):
            try:
                with open(IMAGE2TOOL_JSON, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        data["homography"] = self.homography_image_to_tool_mm.tolist()
        data["description"] = "undistorted pixel (u,v) -> tool frame xy offset in mm"
        data["tool_screen_distance_mm"] = self.tool_screen_distance_mm
        data["timestamp"] = datetime.datetime.now().isoformat()
        with open(IMAGE2TOOL_JSON, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        print(f"[保存] {IMAGE2TOOL_JSON}")

        # 调试输出
        p0_tool = self.T_board_to_tool @ np.array([0, 0, 0, 1.0])
        print(f"[像素→工具] 板原点在工具系 = ({p0_tool[0]*1000:.2f}, "
              f"{p0_tool[1]*1000:.2f}, {p0_tool[2]*1000:.2f}) mm")
        print(f"[像素→工具] 工具到屏幕距离 = {self.tool_screen_distance_mm:.2f} mm")
        print(f"[像素→工具] 检测到 {len(detected_ids)} 个角点")
        return image, ch_corners, ch_ids

    def _pixel_to_tool_xy_mm(self, u, v):
        """单点像素 → 工具系 xy 偏移(mm)。先去畸变,再过单应。"""
        if self.homography_image_to_tool_mm is None:
            raise RuntimeError("homography_image_to_tool_mm 未计算, 请先调用 get_pixel_to_move")
        K    = self.camera_intrinsincs["K"]
        dist = self.camera_intrinsincs["dist"]
        pt = np.array([[[u, v]]], dtype=np.float32)
        pt_u = cv2.undistortPoints(pt, K, dist, P=K).ravel()
        p = self.homography_image_to_tool_mm @ np.array([pt_u[0], pt_u[1], 1.0])
        p = p / p[2]
        return float(p[0]), float(p[1])   # 已是 mm

    # ---------------- 给 robot_controller 出文件 ----------------
    def save_robot_controller_files(self):
        """生成 robot_controller 启动需要的 4 个文件:
            - camera_intrinsics.json
            - image2tool.json
            - POI.json
            - calibration_setting.config
        前提:已调用过 get_pixel_to_move 计算好 homography 和 tool_screen_distance,
        以及 adjust_end 写入过 'original' 关节角.
        """
        # 1) camera_intrinsics.json
        self._save_camera_intrinsics_json()

        # 2) image2tool.json
        if self.homography_image_to_tool_mm is None:
            raise RuntimeError(
                "homography_image_to_tool_mm 未计算, 请先调用 get_pixel_to_move"
            )
        h2t = {
            "homography": self.homography_image_to_tool_mm.tolist(),
            "description": "undistorted pixel (u,v) -> tool frame xy offset in mm",
            "tool_screen_distance_mm": self.tool_screen_distance_mm,
            "timestamp": datetime.datetime.now().isoformat(),
        }
        with open(IMAGE2TOOL_JSON, "w", encoding="utf-8") as f:
            json.dump(h2t, f, indent=2, ensure_ascii=False)
        print(f"[保存] {IMAGE2TOOL_JSON}")

        # 3) POI.json (确保 original 已写入)
        if self.home_angles is not None:
            self._save_original_angles(self.home_angles)
        elif not os.path.exists(POI_JSON):
            print(f"[警告] {POI_JSON} 不存在且 home_angles 未设置, "
                  f"robot_controller 启动时会失败")

        # 4) calibration_setting.config (合并/覆盖)
        config = {
            "camera_id": 0,
            "tool_screen_distance_mm": float(self.tool_screen_distance_mm or 0.0),
            "click_height_mm": float(HOVER_HEIGHT_MM),
            "fine_tune_step_mm": 1.0,
            "z_offset_locked": True,
        }
        if os.path.exists(CALIB_SETTING_CONFIG):
            try:
                with open(CALIB_SETTING_CONFIG, "r", encoding="utf-8") as f:
                    existing = json.load(f)
                for k, v in existing.items():
                    # 这两个是本次新算出的, 强制覆盖, 其它保留用户设定
                    if k in ("tool_screen_distance_mm", "click_height_mm"):
                        continue
                    config[k] = v
            except Exception as e:
                print(f"[警告] 读取已有 {CALIB_SETTING_CONFIG} 失败: {e}")
        with open(CALIB_SETTING_CONFIG, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        print(f"[保存] {CALIB_SETTING_CONFIG}, "
              f"tool_screen_distance_mm={config['tool_screen_distance_mm']:.2f}, "
              f"click_height_mm={config['click_height_mm']:.2f}")

    # ---------------- 边界点采集 ----------------
    def collect_boundary_points(self):
        """采集可操作区域的边界点。
        用户在画面上点击位置，机械臂移动到对应位置验证可达后，
        将图像坐标保存到 image2tool.json 的 boundary_points 字段。
        """
        if self.homography_image_to_tool_mm is None:
            self._load_image2tool()
        if self.homography_image_to_tool_mm is None:
            print("[boundary] homography 未计算且 image2tool.json 不存在，请先执行 tool 标定")
            return

        points = []          # [[u, v], ...] 已确认的图像坐标
        DISP_SCALE = 0.4
        WIN = 'Collect Boundary Points'

        def _confirm_point(px, py):
            """移动机械臂到 (px,py) 对应位置，成功则保存。"""
            try:
                dx, dy = self._pixel_to_tool_xy_mm(px, py)
                z_approach = self.tool_screen_distance_mm - HOVER_HEIGHT_MM
                if ROBOT_AVAILABLE and self.dashboard is not None:
                    self.dashboard.RelMovJTool(
                        dx, dy, z_approach, 0, 0, 0, a=50, v=50, cp=0)
                    time.sleep(3)
                    self.dashboard.RelMovJTool(
                        -dx, -dy, -z_approach, 0, 0, 0, a=50, v=50, cp=0)
                    time.sleep(3)
                else:
                    print(f"  [模拟] RelMovJTool({dx:.2f}, {dy:.2f}, {z_approach:.2f})")
                points.append([int(px), int(py)])
                print(f"[boundary] 已保存点 #{len(points)}: ({px}, {py})")
                return True
            except Exception as e:
                print(f"[boundary] 移动到 ({px}, {py}) 失败: {e}")
                return False

        def _retry_last():
            """重试最后一个已保存的点。"""
            if not points:
                return
            px, py = points[-1]
            try:
                dx, dy = self._pixel_to_tool_xy_mm(px, py)
                z_approach = self.tool_screen_distance_mm - HOVER_HEIGHT_MM
                if ROBOT_AVAILABLE and self.dashboard is not None:
                    self.dashboard.RelMovJTool(
                        dx, dy, z_approach, 0, 0, 0, a=50, v=50, cp=0)
                    time.sleep(3)
                    self.dashboard.RelMovJTool(
                        -dx, -dy, -z_approach, 0, 0, 0, a=50, v=50, cp=0)
                    time.sleep(3)
                else:
                    print(f"  [模拟] 重试 RelMovJTool({dx:.2f}, {dy:.2f}, {z_approach:.2f})")
                print(f"[boundary] 重试成功: ({px}, {py})")
            except Exception as e:
                print(f"[boundary] 重试失败: {e}")

        def on_mouse(event, x, y, flags, param):
            if event == cv2.EVENT_LBUTTONDOWN:
                ox, oy = int(x / DISP_SCALE), int(y / DISP_SCALE)
                _confirm_point(ox, oy)
            elif event == cv2.EVENT_RBUTTONDOWN:
                if points:
                    removed = points.pop()
                    print(f"[boundary] 删除已保存点: {removed}")
            elif event == cv2.EVENT_MBUTTONDOWN:
                _retry_last()

        cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
        cv2.setMouseCallback(WIN, on_mouse)

        print("\n" + "=" * 60)
        print("边界点采集")
        print("  左键 = 点击位置并保存")
        print("  中键 = 重试最后一个点")
        print("  右键 = 删除最后一个已保存的点")
        print("  Enter = 保存所有点到 image2tool.json")
        print("  ESC = 取消")
        print("=" * 60)

        try:
            while True:
                try:
                    frame = self._grab_frame(settle_seconds=0.0, target_frames=1)
                except Exception:
                    time.sleep(0.05)
                    continue

                disp = cv2.resize(frame, None, fx=DISP_SCALE, fy=DISP_SCALE)

                # 绘制已保存的点
                for i, (px, py) in enumerate(points):
                    cv2.circle(disp, (int(px * DISP_SCALE), int(py * DISP_SCALE)),
                               6, (0, 255, 0), -1)
                    cv2.putText(disp, str(i + 1),
                                (int(px * DISP_SCALE) + 8, int(py * DISP_SCALE) - 8),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)

                # 绘制多边形轮廓
                if len(points) >= 3:
                    poly = np.array(
                        [[int(p[0] * DISP_SCALE), int(p[1] * DISP_SCALE)]
                         for p in points])
                    cv2.polylines(disp, [poly], True, (255, 0, 0), 2)

                cv2.putText(disp,
                            f"Saved: {len(points)}  Enter=Save  ESC=Cancel",
                            (10, 30), cv2.FONT_HERSHEY_SIMPLEX,
                            0.7, (255, 255, 255), 2)
                cv2.imshow(WIN, disp)
                key = cv2.waitKey(30) & 0xFF
                if key in (13, 10):
                    break
                if key == 27:
                    print("[boundary] 用户取消")
                    points = []
                    break
        finally:
            cv2.destroyWindow(WIN)

        if len(points) < 3:
            print("[boundary] 至少需要 3 个点才能构成多边形，未保存")
            return

        # 保存到 image2tool.json（追加/覆盖 boundary_points 字段）
        data = {}
        if os.path.exists(IMAGE2TOOL_JSON):
            with open(IMAGE2TOOL_JSON, "r", encoding="utf-8") as f:
                data = json.load(f)
        data["boundary_points"] = points
        with open(IMAGE2TOOL_JSON, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        print(f"[boundary] 已保存 {len(points)} 个边界点到 {IMAGE2TOOL_JSON}")

    # ---------------- 9 点点击测试 (本类自己驱动机械臂) ----------------
    def click_test(self):
        """走到 original, 检测 ChArUco, 在 TARGET_IDS 9 个点上依次点击.
        每个点用自己的 z 距离决定下压量, 自动适配屏幕和工具 z 的小角度倾斜.
        """
        self.move_to_original()
        self.get_pixel_to_move()

        if self.T_board_to_tool is None:
            raise RuntimeError("T_board_to_tool 未计算")

        targets = []
        for tid in TARGET_IDS:
            if tid not in self.id_to_board_xy:
                print(f"[click_test] 角点 {tid} 未检测到, 跳过")
                continue
            X, Y, Z = self.id_to_board_xy[tid]
            p_board = np.array([X, Y, Z, 1.0])
            p_tool = self.T_board_to_tool @ p_board     # 米
            tx = float(p_tool[0]) * 1000.0
            ty = float(p_tool[1]) * 1000.0
            tz = float(p_tool[2]) * 1000.0               # 该点到工具原点的 z 距离 (mm)
            targets.append((tid, tx, ty, tz))
            print(f"  角点 {tid}: 工具系=({tx:7.2f}, {ty:7.2f}, {tz:7.2f}) mm")

        if not targets:
            print("[click_test] 没有可点击目标")
            return

        z_list = [t[3] for t in targets]
        print(f"\n[click_test] 目标 z 范围: {min(z_list):.2f} ~ {max(z_list):.2f} mm "
              f"(跨度 {max(z_list)-min(z_list):.2f} mm)")

        z_sign = 1.0 if np.mean(z_list) > 0 else -1.0
        if z_sign < 0:
            print("[click_test] 检测到 z 为负, 自动翻转方向")

        for tid, tx, ty, tz in targets:
            print(f"\n[click_test] 角点 {tid}")
            dist_to_screen = abs(tz) + HOVER_HEIGHT_MM
            hover_z = z_sign * (dist_to_screen - HOVER_HEIGHT_MM)
            press_z = z_sign * (HOVER_HEIGHT_MM + PRESS_DEPTH_MM)

            self.dashboard.RelMovJTool(tx, ty, dist_to_screen, 0, 0, 0, a=50, v=50, cp=0)
            time.sleep(3)
            self.dashboard.RelMovJTool(-tx, -ty, -dist_to_screen, 0, 0, 0, a=50, v=50, cp=0)
            time.sleep(3)

        print("\n[click_test] 完成")

    def test(self):
        """点击测试: 实时画面 + 鼠标点击, 支持单击/双击/滑动 (A 键切换).
        点击交给 RobotController 执行.
        """
        # 释放机械臂和相机, 让 RobotController 接管
        self._close_dashboard()
        if self.camera is not None:
            self.camera.release()
            self.camera = None
        time.sleep(1.0)

        from robot_controller import RobotController
        rc = RobotController(robot_ip=ROBOT_IP, robot_port=ROBOT_PORT)
        rc.press_depth_mm = float(PRESS_DEPTH_MM)
        if not rc.connect_robot():
            print("[test] RobotController 连接失败")
            return

        cam = cv2.VideoCapture(1)
        if not cam.isOpened():
            cam = cv2.VideoCapture(1)
        cam.set(cv2.CAP_PROP_FRAME_WIDTH, 4000)
        cam.set(cv2.CAP_PROP_FRAME_HEIGHT, 3000)
        for _ in range(5):
            cam.read()

        MODES = ['单击', '双击', '滑动']
        state = {'mode_idx': 0, 'swipe_start': None}
        DISP_SCALE = 0.4
        WIN = 'Robot Controller Test'

        def on_mouse(event, x, y, flags, param):
            if event != cv2.EVENT_LBUTTONDOWN:
                return
            ox, oy = int(x / DISP_SCALE), int(y / DISP_SCALE)
            mode = MODES[state['mode_idx']]
            print(f"\n[{mode}] 像素 ({ox}, {oy})")
            try:
                if mode == '单击':
                    rc.move_to_bbox_center_single_click(ox, oy)
                elif mode == '双击':
                    rc.move_to_bbox_center_double_click(ox, oy)
                else:  # 滑动
                    if state['swipe_start'] is None:
                        state['swipe_start'] = (ox, oy)
                        print(f"  起点已记录, 再次点击终点")
                    else:
                        x1, y1 = state['swipe_start']
                        rc.move_to_bbox_center_swipe(x1, y1, ox, oy)
                        state['swipe_start'] = None
                print("  ✓ 完成")
            except Exception as e:
                print(f"  ✗ 失败: {e}")

        cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
        cv2.setMouseCallback(WIN, on_mouse)

        print("\nA=切换模式  左键=执行  ESC=退出\n")

        try:
            while True:
                ret, frame = cam.read()
                if not ret:
                    continue
                disp = cv2.resize(frame, None, fx=DISP_SCALE, fy=DISP_SCALE)
                mode = MODES[state['mode_idx']]
                cv2.putText(disp, f"Mode: {mode}", (10, 40),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)
                if mode == '滑动' and state['swipe_start'] is not None:
                    sx, sy = state['swipe_start']
                    cv2.circle(disp, (int(sx * DISP_SCALE), int(sy * DISP_SCALE)),
                            8, (0, 255, 0), -1)
                    cv2.putText(disp, "Click end point", (10, 80),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
                cv2.imshow(WIN, disp)

                key = cv2.waitKey(30) & 0xFF
                if key in (ord('a'), ord('A')):
                    state['mode_idx'] = (state['mode_idx'] + 1) % len(MODES)
                    state['swipe_start'] = None
                    print(f"切换: {MODES[state['mode_idx']]}")
                elif key == 27:
                    break
        finally:
            cv2.destroyWindow(WIN)
            cam.release()
            try:
                rc.disconnect_robot()
                rc.cleanup_connections()
            except Exception:
                pass

    def tool_calibration(self):
        """工具标定: 用键盘控制末端依次戳 ChArUco 4 个边界角点 (TL→TR→BR→BL),
        从 4 个法兰位姿的 xyz 构造屏幕坐标系, 替换调平位姿的旋转, 重新保存 'original'.
        然后视野调整 + 计算 tool_screen_distance_mm 和 image→tool 单应.

        若 tool_calibration_pose.json 已存在, 直接读取 4 个位姿, 跳过示教.

        键盘:
        WASD/QE   粗调: 按住=连续移动, 松开=停 (10mm)
        方向键/TG 微调: 点动, 每按一次走 0.5mm
        Enter     记录 / 确认
        ESC       取消

        依赖: pip install pynput
        """
        TOOL_POSE_JSON = "tool_calibration_pose.json"

        nx = CHARUCO_SQUARES_X - 1
        ny = CHARUCO_SQUARES_Y - 1
        TARGET_IDS_4 = [0, nx - 1, (ny - 1) * nx + (nx - 1), (ny - 1) * nx]
        #替换最远范围
        TARGET_IDS_4 = [0, nx - 3, (ny - 1) * nx + (nx - 3), (ny - 1) * nx]
        LABELS = ["TL (left-top)", "TR (right-top)", "BR (right-bottom)", "BL (left-bottom)"]

        # ============================================================
        # 键盘控制状态 (示教 + 视野调整共用)
        # ============================================================
        try:
            from pynput import keyboard as kb
        except ImportError:
            print("[tool_calib] 缺少 pynput, 请安装: pip install pynput")
            return None
        import threading

        MV, FT = 10.0, 0.5
        SEND_INTERVAL = 0.10
        COARSE = {'w', 'a', 's', 'd', 'q', 'e'}
        FINE   = {'up', 'down', 'left', 'right', 't', 'g'}

        pressed = set()
        fine_queue = []
        state = {'enter': False, 'esc': False,
                'enter_held': False, 'esc_held': False}
        fine_held = {}
        lock = threading.Lock()

        def _key_to_str(key):
            try:
                if hasattr(key, 'char') and key.char:
                    return key.char.lower()
            except Exception:
                pass
            return {kb.Key.up: 'up', kb.Key.down: 'down',
                    kb.Key.left: 'left', kb.Key.right: 'right',
                    kb.Key.enter: 'enter', kb.Key.esc: 'esc'}.get(key)

        def on_press(key):
            s = _key_to_str(key)
            if s is None: return
            if s == 'enter':
                if not state['enter_held']:
                    state['enter'] = True; state['enter_held'] = True
            elif s == 'esc':
                if not state['esc_held']:
                    state['esc'] = True; state['esc_held'] = True
            elif s in COARSE:
                with lock: pressed.add(s)
            elif s in FINE:
                if not fine_held.get(s, False):
                    fine_held[s] = True
                    with lock: fine_queue.append(s)

        def on_release(key):
            s = _key_to_str(key)
            if s is None: return
            if s == 'enter': state['enter_held'] = False
            elif s == 'esc': state['esc_held'] = False
            elif s in COARSE:
                with lock: pressed.discard(s)
            elif s in FINE:
                fine_held[s] = False

        def _reset_kb_state():
            with lock:
                pressed.clear(); fine_queue.clear()
            state['enter'] = state['esc'] = False
            state['enter_held'] = state['esc_held'] = False
            fine_held.clear()

        listener = None

        def _start_listener():
            nonlocal listener
            if listener is None or not listener.running:
                listener = kb.Listener(on_press=on_press, on_release=on_release)
                listener.start()

        def _stop_listener():
            nonlocal listener
            if listener is not None and listener.running:
                listener.stop()
            listener = None

        def _do_jog():
            """处理微调队列, 每按一次走一步"""
            with lock:
                fine_now = fine_queue[:]; fine_queue.clear()
            for s in fine_now:
                dx = dy = dz = 0.0
                if   s == 'left':  dx -= FT
                elif s == 'right': dx += FT
                elif s == 'up':    dy -= FT
                elif s == 'down':  dy += FT
                elif s == 't':     dz += FT
                elif s == 'g':     dz -= FT
                if ROBOT_AVAILABLE and self.dashboard is not None:
                    try:
                        self.dashboard.RelMovLTool(dx, dy, dz, 0, 0, 0, a=100, v=100)
                    except Exception as ex:
                        print(f"[jog] 失败: {ex}")

        def _do_continuous(last_send):
            """处理粗调连续, 限速发指令; 返回新 last_send"""
            now = time.time()
            if now - last_send < SEND_INTERVAL:
                return last_send
            with lock: cur = pressed.copy()
            dx = dy = dz = 0.0
            if 'a' in cur: dx -= MV
            if 'd' in cur: dx += MV
            if 'w' in cur: dy -= MV
            if 's' in cur: dy += MV
            if 'q' in cur: dz += MV
            if 'e' in cur: dz -= MV
            if (dx or dy or dz) and ROBOT_AVAILABLE and self.dashboard is not None:
                try:
                    self.dashboard.RelMovLTool(dx, dy, dz, 0, 0, 0, a=100, v=100)
                except Exception as ex:
                    print(f"[move] 失败: {ex}")
                return now
            return last_send

        # ============================================================
        # 1) 读已有 4 个位姿 / 键盘示教
        # ============================================================
        recorded_poses = None
        if os.path.exists(TOOL_POSE_JSON):
            try:
                with open(TOOL_POSE_JSON, "r", encoding="utf-8") as f:
                    data = json.load(f)
                recorded_poses = data["poses"]
                if len(recorded_poses) != 4:
                    print(f"[tool_calib] {TOOL_POSE_JSON} 中位姿数 {len(recorded_poses)} != 4, 重新标定")
                    recorded_poses = None
                else:
                    print(f"[tool_calib] 已加载 {TOOL_POSE_JSON}, 跳过示教")
                    for lbl, p in zip(LABELS, recorded_poses):
                        print(f"  {lbl}: {p}")
            except Exception as e:
                print(f"[tool_calib] 读取 {TOOL_POSE_JSON} 失败: {e}, 重新标定")
                recorded_poses = None

        if recorded_poses is None:
            print("\n" + "=" * 60)
            print(f"工具标定: 依次戳 4 个边界角点 {TARGET_IDS_4}")
            print("  WASD/QE 粗调(按住连动 10mm), 方向键/TG 微调(点动 0.5mm)")
            print("  Enter 记录, ESC 取消")
            print("=" * 60)

            _reset_kb_state()
            _start_listener()

            WIN = "tool_calibration"
            cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(WIN, 800, 600)

            last_send = 0.0
            recorded_poses = []

            try:
                for i, (tid, label) in enumerate(zip(TARGET_IDS_4, LABELS)):
                    print(f"\n[{i+1}/4] 请戳 {label}, id={tid}")
                    while True:
                        try:
                            frame = self._grab_frame(settle_seconds=0.0, target_frames=1)
                        except Exception:
                            time.sleep(0.05); continue

                        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
                        ch_corners, ch_ids, _, _ = self.detector_full.detectBoard(gray)
                        target_uv = None
                        if ch_ids is not None:
                            for j in range(len(ch_ids)):
                                if int(ch_ids[j][0]) == tid:
                                    target_uv = ch_corners[j].ravel(); break

                        disp = frame.copy()
                        if target_uv is not None:
                            u, v = target_uv
                            cv2.drawMarker(disp, (int(u), int(v)), (0,0,255),
                                        cv2.MARKER_CROSS, 80, 4)
                            cv2.circle(disp, (int(u), int(v)), 40, (0,255,255), 3)
                        cv2.putText(disp, f"[{i+1}/4] {label}  id={tid}", (20, 60),
                                    cv2.FONT_HERSHEY_SIMPLEX, 1.4, (0,255,255), 3)
                        cv2.putText(disp, "WASD/QE hold=move  arrows/TG=jog  Enter=record  ESC=cancel",
                                    (20, 110), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255,255,255), 2)

                        h, w = disp.shape[:2]
                        scale = min(1.0, 800 / w)
                        cv2.imshow(WIN, cv2.resize(disp, (int(w*scale), int(h*scale))))
                        cv2.waitKey(1)

                        if state['esc']:
                            state['esc'] = False
                            _stop_listener(); cv2.destroyWindow(WIN)
                            print("[tool_calib] 用户取消")
                            return None
                        if state['enter']:
                            state['enter'] = False
                            pose = self._get_pose()
                            recorded_poses.append(pose)
                            print(f"  ✓ 记录: {pose}")
                            break

                        _do_jog()
                        last_send = _do_continuous(last_send)
            finally:
                _stop_listener()
                cv2.destroyWindow(WIN)

            if len(recorded_poses) != 4:
                print(f"[tool_calib] 记录点数不足: {len(recorded_poses)}")
                return None

            with open(TOOL_POSE_JSON, "w", encoding="utf-8") as f:
                json.dump({
                    "target_ids": TARGET_IDS_4,
                    "labels": LABELS,
                    "poses": recorded_poses,
                    "timestamp": datetime.datetime.now().isoformat(),
                }, f, indent=2, ensure_ascii=False)
            print(f"[tool_calib] 已保存 {TOOL_POSE_JSON}")

        # ============================================================
        # 2) 4 点 xyz → 旋转矩阵 (用全部 4 点, 取两条边平均)
        # ============================================================
        P = np.array([p[:3] for p in recorded_poses])
        P0, P14, P119, P105 = P     # TL, TR, BR, BL

        x1 = P14  - P0;    x1 = x1 / np.linalg.norm(x1)
        x2 = P119 - P105;  x2 = x2 / np.linalg.norm(x2)
        x_axis = x1 + x2;  x_axis = x_axis / np.linalg.norm(x_axis)

        y1 = P105 - P0;    y1 = y1 / np.linalg.norm(y1)
        y2 = P119 - P14;   y2 = y2 / np.linalg.norm(y2)
        y_init = y1 + y2;  y_init = y_init / np.linalg.norm(y_init)

        z_axis = np.cross(x_axis, y_init); z_axis = z_axis / np.linalg.norm(z_axis)
        y_axis = np.cross(z_axis, x_axis)

        R_screen = np.column_stack([x_axis, y_axis, z_axis])
        print(f"\n[tool_calib] R_screen =\n{R_screen}")
        print(f"[tool_calib] 边方向一致性 dot(x1,x2)={float(x1 @ x2):.5f}  "
            f"dot(y1,y2)={float(y1 @ y2):.5f}  (理想=1)")
        center = P.mean(axis=0)
        print(f"[tool_calib] 四点平面残差 (mm): {(P - center) @ z_axis}")

        # ============================================================
        # 3) 回调平位姿, 替换旋转
        # ============================================================
        print("\n[tool_calib] 回到调平后位姿")
        self.move_to_original()
        time.sleep(1)
        cur_pose = self._get_pose()
        T_cur = self._pose_to_transform(cur_pose)
        T_new = np.eye(4)
        T_new[:3, :3] = R_screen
        T_new[:3,  3] = T_cur[:3, 3]
        new_pose = self._transform_to_pose(T_new)

        print(f"[tool_calib] 旧 pose: {cur_pose}")
        print(f"[tool_calib] 新 pose: {new_pose}")

        if ROBOT_AVAILABLE and self.dashboard is not None:
            self.dashboard.MovJ(*new_pose, coordinateMode=0, user=0, tool=0,
                                a=50, v=50, cp=0)
            time.sleep(3)

        angles = self._get_angle()
        self.home_angles = angles
        self._save_original_angles(angles)
        print(f"[tool_calib] 替换旋转完成, 新 original 关节角: {angles}")

        # ============================================================
        # 4) 视野调整 + 点击标定
        # ============================================================
        print("\n" + "=" * 60)
        print("视野调整: 用键盘平移到合适位置 (4 个边界角点都在画面内)")
        print("  WASD/QE 粗调, 方向键/TG 微调, Enter 确认, ESC 取消")
        print("=" * 60)

        _reset_kb_state()
        _start_listener()

        WIN2 = "view_calibration"
        cv2.namedWindow(WIN2, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(WIN2, 800, 600)

        last_send = 0.0
        try:
            while True:
                try:
                    frame = self._grab_frame(settle_seconds=0.0, target_frames=1)
                except Exception:
                    time.sleep(0.05); continue

                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
                ch_corners, ch_ids, _, _ = self.detector_full.detectBoard(gray)
                id2uv = {}
                if ch_ids is not None:
                    for j in range(len(ch_ids)):
                        id2uv[int(ch_ids[j][0])] = ch_corners[j].ravel()

                disp = frame.copy()
                n_ok = 0
                for tid, label in zip(TARGET_IDS_4, LABELS):
                    if tid in id2uv:
                        n_ok += 1
                        u, v = id2uv[tid]
                        cv2.circle(disp, (int(u), int(v)), 30, (0,255,0), 3)
                        cv2.putText(disp, label.split()[0], (int(u)+20, int(v)-20),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0,255,0), 2)
                color = (0,255,0) if n_ok == 4 else (0,0,255)
                cv2.putText(disp, f"Boundary corners: {n_ok}/4", (20, 60),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.4, color, 3)
                cv2.putText(disp, "WASD/QE move  arrows/TG jog  Enter=confirm  ESC=cancel",
                            (20, 110), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255,255,255), 2)
                h, w = disp.shape[:2]
                scale = min(1.0, 800 / w)
                cv2.imshow(WIN2, cv2.resize(disp, (int(w*scale), int(h*scale))))
                cv2.waitKey(1)

                if state['esc']:
                    print("[view_calib] 用户取消")
                    return None
                if state['enter']:
                    state['enter'] = False
                    if n_ok < 4:
                        print(f"[view_calib] 仅检测到 {n_ok}/4 个边界角点, 请继续调整")
                        continue
                    break

                _do_jog()
                last_send = _do_continuous(last_send)
        finally:
            _stop_listener()
            cv2.destroyWindow(WIN2)

        print("[view_calib] 等待 2s 稳定...")
        time.sleep(2)

        # 更新 POI 'original'
        angles = self._get_angle()
        self.home_angles = angles
        self._save_original_angles(angles)

        # 当前位姿
        view_pose = self._get_pose()
        T_view = self._pose_to_transform(view_pose)
        T_view_inv = np.linalg.inv(T_view)

        # 4 个标定点 (基座系 mm) → 当前位姿坐标系 (mm)
        P_base_mm = np.array([p[:3] for p in recorded_poses])
        P_view = np.array([
            (T_view_inv @ np.array([px/1000, py/1000, pz/1000, 1.0]))[:3] * 1000
            for px, py, pz in P_base_mm
        ])
        print(f"[view_calib] 4 点在当前位姿系下:\n{P_view}")

        z_vals = P_view[:, 2]
        self.tool_screen_distance_mm = float(np.mean(np.abs(z_vals)))
        print(f"[view_calib] tool_screen_distance_mm = {self.tool_screen_distance_mm:.3f}  "
            f"(z={z_vals})")

        # 拍一帧检测 4 个边界角点
        frame = self._grab_frame()
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        ch_corners, ch_ids, _, _ = self.detector_full.detectBoard(gray)
        if ch_ids is None:
            raise RuntimeError("[view_calib] 拍照后检测不到角点")
        id2uv = {int(ch_ids[j][0]): ch_corners[j].ravel() for j in range(len(ch_ids))}
        missing = [t for t in TARGET_IDS_4 if t not in id2uv]
        if missing:
            raise RuntimeError(f"[view_calib] 缺角点: {missing}")

        pix_raw = np.array([id2uv[t] for t in TARGET_IDS_4], dtype=np.float32)
        K    = self.camera_intrinsincs["K"]
        dist = self.camera_intrinsincs["dist"]
        pix_undist = cv2.undistortPoints(
            pix_raw.reshape(-1, 1, 2), K, dist, P=K
        ).reshape(-1, 2)
        print("corners in calibration (dist): ", pix_raw)

        tool_xy = P_view[:, :2].astype(np.float32)
        H, _ = cv2.findHomography(pix_undist.astype(np.float32), tool_xy)
        if H is None:
            raise RuntimeError("[view_calib] findHomography 失败")
        self.homography_image_to_tool_mm = H
        print(f"[view_calib] homography =\n{H}")

        # ============================================================
        # 5) 点击中央角点校验 + 微调修正 (独立方法, 支持 z 前进/后退)
        # ============================================================
        if self.tool_offset_calibration() is None:
            return None

        return view_pose

    def tool_offset_calibration(self):
        """点击中央角点校验 + 微调修正 (含 z 前进/后退, 可独立运行).
        - 拍一帧检测 ChArUco 中央角点, 用 homography 算出工具 xy 偏移;
        - 点击前把下压距离 tool_screen_distance_mm 减少 5mm 再接近, 留安全余量;
        - 键盘微调: 方向键 x/y (0.5mm), T/G z 前进/后退 (0.5mm);
        - x/y 偏移修正 homography; z 偏移修正 tool_screen_distance_mm
          (实际下压 = 原距离 - 5 + delta_z), 写回 image2tool.json.
        依赖 self.homography_image_to_tool_mm 和 self.tool_screen_distance_mm。
        返回 True 成功 / None 取消或前置条件不满足。
        """
        Z_APPROACH_BACKOFF_MM = 5.0

        if self.homography_image_to_tool_mm is None:
            self._load_image2tool()
        if self.homography_image_to_tool_mm is None or self.tool_screen_distance_mm is None:
            print("[offset] homography / tool_screen_distance_mm 未就绪, 请先执行标定")
            return None

        try:
            from pynput import keyboard as kb
        except ImportError:
            print("[offset] 缺少 pynput, 请安装: pip install pynput")
            return None
        import threading

        H    = np.array(self.homography_image_to_tool_mm)
        K    = self.camera_intrinsincs["K"]
        dist = self.camera_intrinsincs["dist"]
        nx = CHARUCO_SQUARES_X - 1
        ny = CHARUCO_SQUARES_Y - 1
        CENTER_ID = (ny // 2) * nx + (nx // 2)

        # 拍一帧检测中央角点
        frame = self._grab_frame()
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        ch_corners, ch_ids, _, _ = self.detector_full.detectBoard(gray)
        if ch_ids is None:
            raise RuntimeError("[offset] 检测不到角点")
        id2uv = {int(ch_ids[j][0]): ch_corners[j].ravel() for j in range(len(ch_ids))}
        if CENTER_ID not in id2uv:
            raise RuntimeError(f"[offset] 中央角点 id={CENTER_ID} 未检测到")

        u_c, v_c = id2uv[CENTER_ID]
        pt = np.array([[[float(u_c), float(v_c)]]], dtype=np.float32)
        pt_u = cv2.undistortPoints(pt, K, dist, P=K).ravel()
        p_tool = H @ np.array([pt_u[0], pt_u[1], 1.0])
        p_tool = p_tool / p_tool[2]
        dx_click, dy_click = float(p_tool[0]), float(p_tool[1])
        # 点击前把下压距离减少 5mm, 留安全余量, 后续用 z 微调补足
        dz_click = self.tool_screen_distance_mm - Z_APPROACH_BACKOFF_MM
        print(f"\n[offset] 中央角点 id={CENTER_ID}, 像素=({u_c:.1f},{v_c:.1f}), "
              f"工具偏移=({dx_click:.2f}, {dy_click:.2f}) mm, "
              f"下压={dz_click:.2f} mm (已减 {Z_APPROACH_BACKOFF_MM:.0f}mm)")

        if ROBOT_AVAILABLE and self.dashboard is not None:
            self.dashboard.RelMovLTool(dx_click, dy_click, dz_click, 0, 0, 0,
                                       a=50, v=50, cp=0)
            time.sleep(3)

        # ---- 键盘微调 (x/y + z) ----
        FT = 0.5
        FINE = {'up', 'down', 'left', 'right', 't', 'g'}
        fine_queue = []
        fine_held = {}
        state = {'enter': False, 'esc': False, 'enter_held': False, 'esc_held': False}
        lock = threading.Lock()

        def _key_to_str(key):
            try:
                if hasattr(key, 'char') and key.char:
                    return key.char.lower()
            except Exception:
                pass
            return {kb.Key.up: 'up', kb.Key.down: 'down',
                    kb.Key.left: 'left', kb.Key.right: 'right',
                    kb.Key.enter: 'enter', kb.Key.esc: 'esc'}.get(key)

        def on_press(key):
            s = _key_to_str(key)
            if s is None: return
            if s == 'enter':
                if not state['enter_held']:
                    state['enter'] = True; state['enter_held'] = True
            elif s == 'esc':
                if not state['esc_held']:
                    state['esc'] = True; state['esc_held'] = True
            elif s in FINE:
                if not fine_held.get(s, False):
                    fine_held[s] = True
                    with lock: fine_queue.append(s)

        def on_release(key):
            s = _key_to_str(key)
            if s is None: return
            if s == 'enter': state['enter_held'] = False
            elif s == 'esc': state['esc_held'] = False
            elif s in FINE: fine_held[s] = False

        listener = kb.Listener(on_press=on_press, on_release=on_release)
        listener.start()

        print("\n" + "=" * 60)
        print("微调对齐: 方向键 x/y 0.5mm, T/G z 前进/后退 0.5mm")
        print("  Enter 确认, ESC 取消")
        print("=" * 60)

        WIN = "tool_offset_calibration"
        cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(WIN, 800, 200)
        blank = np.zeros((200, 800, 3), dtype=np.uint8)

        delta_x = delta_y = delta_z = 0.0
        try:
            while True:
                disp = blank.copy()
                cv2.putText(disp,
                            f"Align tip  dx={delta_x:.2f} dy={delta_y:.2f} dz={delta_z:.2f}",
                            (20, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0,255,255), 2)
                cv2.putText(disp, "Arrows=xy  T/G=z fwd/back  Enter=OK  ESC=cancel",
                            (20, 120), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255,255,255), 2)
                cv2.imshow(WIN, disp)
                cv2.waitKey(1)

                if state['esc']:
                    print("[offset] 用户取消")
                    return None
                if state['enter']:
                    state['enter'] = False
                    break

                with lock:
                    fine_now = fine_queue[:]; fine_queue.clear()
                for s in fine_now:
                    ddx = ddy = ddz = 0.0
                    if   s == 'left':  ddx -= FT
                    elif s == 'right': ddx += FT
                    elif s == 'up':    ddy -= FT
                    elif s == 'down':  ddy += FT
                    elif s == 't':     ddz += FT
                    elif s == 'g':     ddz -= FT
                    if ROBOT_AVAILABLE and self.dashboard is not None:
                        try:
                            self.dashboard.RelMovLTool(ddx, ddy, ddz, 0, 0, 0, a=100, v=100)
                        except Exception as ex:
                            print(f"[jog] 失败: {ex}")
                    delta_x += ddx
                    delta_y += ddy
                    delta_z += ddz
        finally:
            listener.stop()
            cv2.destroyWindow(WIN)

        print(f"[offset] 微调累加量 (工具系): "
              f"dx={delta_x:.3f}, dy={delta_y:.3f}, dz={delta_z:.3f} mm")

        # x/y 偏移修正 homography: H_corrected = T_offset @ H
        T_offset = np.array([
            [1.0, 0.0, delta_x],
            [0.0, 1.0, delta_y],
            [0.0, 0.0, 1.0],
        ])
        H = T_offset @ H
        self.homography_image_to_tool_mm = H
        print(f"[offset] 修正后 homography =\n{H}")

        # z 偏移修正下压距离: 实际下压 = (原距离 - 5) + delta_z
        self.tool_screen_distance_mm = (
            self.tool_screen_distance_mm - Z_APPROACH_BACKOFF_MM + delta_z)
        print(f"[offset] 修正后 tool_screen_distance_mm = "
              f"{self.tool_screen_distance_mm:.3f} mm")

        # 保存 (image2tool.json 写入修正后的 homography 和 tool_screen_distance_mm)
        self.save_robot_controller_files()

        # 回 home
        self.move_to_original()
        return True

    # ---------------- 自动标定 ----------------
    def auto_calibration(self):
        """自动标定流程 (无工具标定):
        1. 相机内外参标定
        2. 视觉调平
        3. 计算坐标系转换 (像素→工具, 保存 image2tool.json)
        4. 点击中央角点校验 + 微调 (含 z 前进/后退, 写回 image2tool.json)
        """
        # 1. 相机内外参标定
        self.vision_calibration()
        # 2. 视觉调平
        self.vision_adjust_end()
        # 3. 计算坐标系转换
        self.get_pixel_to_move()
        # 4. 点击中央角点校验 + 微调
        self.tool_offset_calibration()

    # ---------------- 主入口 ----------------
    def run(self):
        # 1. 相机内外参标定
        # self.vision_calibration()
        # 2. 视觉调平
        # self.vision_adjust_end()
        # 3. 工具标定
        angles = self._get_angle()
        self.home_angles = angles
        self._save_original_angles(angles)
        self.tool_calibration()

if __name__ == "__main__":

    fc = FullCalibration()
    # fc.run()
    # exit()

    print("\n" + "=" * 60)
    print("标定工具命令:")
    print("  c      - vision_calibration          相机内外参标定")
    print("  a      - vision_adjust_end            视觉调平末端")
    print("  to     - tool_calibration             工具标定")
    print("  of     - tool_offset_calibration      中央角点校验 + 微调 (含 z)")
    print("  b      - collect_boundary_points      采集边界点")
    print("  cl     - click_test                   ChArUco 角点点击测试")
    print("  te     - test                         实时画面 + 鼠标点击测试")
    print("  r      - run                          完整标定流程 (calib + tool)")
    print("  ac     - auto_calibration             自动标定 (calib + 调平 + 坐标转换)")
    print("  h      - move_to_original             回到 original 位姿")
    print("  q      - quit                         退出")
    print("=" * 60)

    while True:
        try:
            cmd = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            break

        if cmd in ("quit", "exit", "q"):
            break
        elif cmd in ("c", "calib"):
            fc.vision_calibration()
        elif cmd in ("a", "adjust"):
            fc.vision_adjust_end()
        elif cmd in ("to", "tool"):
            fc.tool_calibration()
        elif cmd in ("of", "offset"):
            fc.tool_offset_calibration()
        elif cmd in ("b", "boundary"):
            fc.collect_boundary_points()
        elif cmd in ("cl", "click_test"):
            fc.click_test()
        elif cmd in ("te", "test"):
            fc.test()
        elif cmd in ("r", "run"):
            fc.run()
        elif cmd in ("ac", "auto"):
            fc.auto_calibration()
        elif cmd in ("h", "home"):
            fc.move_to_original()
        elif cmd == "":
            continue
        else:
            print(f"未知命令: {cmd}")

    fc.cleanup()
    print("已退出")
