#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
机器人控制器 - 单应矩阵方案
通过单应矩阵将像素坐标直接映射到工具坐标系水平偏移
并控制机械臂执行点击、双击、滑动等操作
"""

import asyncio
import json
import logging
import os
import re
import sys
import threading
import time
from datetime import datetime
from functools import wraps
from typing import Callable, List, Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

def _get_hardware_dir():
    """获取 tools 目录：优先从 APP_CONFIG_DIR（EXE 同级）读取，找不到再用 APP_BASE_DIR（打包内部）"""
    config_dir = os.environ.get("APP_CONFIG_DIR")
    if config_dir:
        external = os.path.join(config_dir, "hardware")
        if os.path.isdir(external):
            return external
    app_base = os.environ.get("APP_BASE_DIR")
    if app_base:
        return os.path.join(app_base, "hardware")
    return os.path.dirname(os.path.abspath(__file__))


# 处理导入路径
current_dir = _get_hardware_dir()
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

try:
    from hardware.robot.api import DobotApiDashboard, DobotApiFeedBack
    ROBOT_AVAILABLE = True
except ImportError:
    ROBOT_AVAILABLE = False
    print("警告: 未找到 robot.api，将使用模拟模式")

# 配置文件路径（基于 tools 目录）
CALIBRATION_FILE = os.path.join(current_dir, 'camera_intrinsics.json')
HOMOGRAPHY_FILE = os.path.join(current_dir, 'image2tool.json')
POI_FILE = os.path.join(current_dir, 'POI.json')


def robot_operation_lock(func):
    """机器人操作互斥锁装饰器（同步版本）"""
    @wraps(func)
    def wrapper(self, *args, **kwargs):
        operation_name = func.__name__
        with self._operation_lock_sync:
            self._current_operation = operation_name
            self._operation_start_time = time.time()
            try:
                result = func(self, *args, **kwargs)
                return result
            except Exception as e:
                print(f"[操作锁] 操作失败: {operation_name}, 错误: {e}")
                raise
            finally:
                self._current_operation = None
                self._operation_start_time = None
    return wrapper


def async_robot_operation_lock(func):
    """机器人操作互斥锁装饰器（异步版本）"""
    @wraps(func)
    async def wrapper(self, *args, **kwargs):
        operation_name = func.__name__
        async with self._operation_lock:
            self._current_operation = operation_name
            self._operation_start_time = time.time()
            try:
                if asyncio.iscoroutinefunction(func):
                    result = await func(self, *args, **kwargs)
                else:
                    result = func(self, *args, **kwargs)
                return result
            except Exception as e:
                print(f"[异步操作锁] 操作失败: {operation_name}, 错误: {e}")
                raise
            finally:
                self._current_operation = None
                self._operation_start_time = None
    return wrapper

def parse_result_id(recv: str):
    """从运动指令返回值中解析 ErrorID 和 ResultID(算法队列ID)"""
    nums = re.findall(r'-?\d+', recv)
    if len(nums) < 2:
        raise Exception(f"返回值异常，无法解析 ResultID: {recv}")
    return int(nums[0]), int(nums[1])   # error_id, result_id

class RobotController:
    """机器人控制器 - 单例模式，基于单应矩阵方案"""

    _instance = None
    _lock = threading.Lock()
    _operation_lock = asyncio.Lock()
    _operation_lock_sync = threading.Lock()

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super(RobotController, cls).__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(
        self,
        robot_ip: str = os.getenv("ROBOT_IP", "127.0.0.1"),
        robot_port: int = 29999,
        feedPortFour: int = 30004
    ):
        """
        初始化机器人控制器（单例模式，只初始化一次）
        """
        if self._initialized:
            return

        self.robot_ip = robot_ip
        self.robot_port = robot_port
        self.feedPortFour = feedPortFour
        self.dashboard = None

        # Real calibration must be produced for the local hardware.
        missing = [p for p in (CALIBRATION_FILE, HOMOGRAPHY_FILE, POI_FILE) if not os.path.isfile(p)]
        if missing:
            raise FileNotFoundError("Hardware calibration missing: " + ", ".join(missing) + ". See docs/hardware.md; examples are not valid calibration.")
        for calibration_path in (CALIBRATION_FILE, HOMOGRAPHY_FILE, POI_FILE):
            with open(calibration_path, encoding="utf-8") as calibration_stream:
                calibration_data = json.load(calibration_stream)
            example = calibration_data.get("_example_only", False) if isinstance(calibration_data, dict) else any(entry.get("_example_only", False) for entry in calibration_data if isinstance(entry, dict))
            if example:
                raise ValueError("Artificial calibration cannot control hardware. Perform local calibration; see docs/hardware.md.")
        # 加载标定数据
        self.camera_matrix, self.dist_coeffs = self._load_calibration()
        self.homography, self.tool_screen_distance_mm = self._load_homography()
        self._boundary_points = self._load_boundary_points()
        self.home_angles = self._load_home_angles_from_poi()
        self.click_height_mm = 5

        # 压入深度（mm），笔尖额外压入屏幕的距离
        self.press_depth_mm = 3.0

        self.__globalLockValue = threading.Lock()
        self.feed_thread_running = False

        self._current_operation = None
        self._operation_start_time = None

        self._persistent_feed_thread = None
        self._feed_thread_should_run = False

        self._status_callback = None
        self._status_callback_loop = None
        self._last_sent_mode = None
        self._last_sent_time = 0
        self._status_send_interval = 0.2

        class item:
            def __init__(self):
                self.robotMode = -1
                self.MessageSize = -1
                self.DigitalInputs = -1
                self.DigitalOutputs = -1
                self.robotCurrentCommandID = -1
        self.feedData = item()
        self._initialized = True

    @classmethod
    def get_instance(cls):
        """获取单例实例"""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def is_operation_running(self) -> bool:
        """检查是否有操作正在运行"""
        return self._current_operation is not None

    def get_current_operation(self) -> Optional[str]:
        """获取当前正在执行的操作名称"""
        return self._current_operation

    def get_operation_duration(self) -> Optional[float]:
        """获取当前操作已执行的时间（秒）"""
        if self._operation_start_time is not None:
            return time.time() - self._operation_start_time
        return None

    # ------------------------------------------------------------------
    # 配置加载
    # ------------------------------------------------------------------
    def _load_calibration(self) -> Tuple[np.ndarray, np.ndarray]:
        """加载摄像头标定参数"""
        with open(CALIBRATION_FILE, 'r', encoding='utf-8') as f:
            calib = json.load(f)
        camera_matrix = np.array(calib['camera_matrix'], dtype=np.float64)
        dist_coeffs = np.array(calib['distortion_coefficients'], dtype=np.float64)
        return camera_matrix, dist_coeffs

    def _load_homography(self) -> Tuple[np.ndarray, float]:
        """加载单应矩阵和 tool_screen_distance_mm"""
        with open(HOMOGRAPHY_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        homography = np.array(data['homography'], dtype=np.float64)
        z_dist = float(data.get('tool_screen_distance_mm', 55.0))
        return homography, z_dist

    def _load_boundary_points(self) -> Optional[np.ndarray]:
        """从 image2tool.json 加载 boundary_points，返回 Nx2 的 float32 数组"""
        try:
            with open(HOMOGRAPHY_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            pts = data.get('boundary_points')
            if pts is None or len(pts) < 3:
                return None
            return np.array(pts, dtype=np.float32)
        except Exception:
            return None

    def _is_inside_boundary(self, pixel_x: float, pixel_y: float) -> bool:
        """判断图像坐标是否在 boundary_points 构成的多边形内。
        未定义边界或边界点不足 3 个时默认返回 True（允许执行）。
        """
        if self._boundary_points is None:
            return True
        result = cv2.pointPolygonTest(self._boundary_points, (float(pixel_x), float(pixel_y)), False)
        return result >= 0

    def _load_home_angles_from_poi(self) -> dict:
        """从 POI.json 加载 original 条目的关节角度 {j1..j6}"""
        with open(POI_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        for entry in data:
            if entry.get('name') == 'original':
                return entry['angles']
        raise ValueError("POI.json 中未找到 name='original' 的条目")

    # ------------------------------------------------------------------
    # 坐标转换
    # ------------------------------------------------------------------
    def pixel_to_tool_offset(self, pixel_x: float, pixel_y: float) -> Tuple[float, float]:
        """
        将像素坐标通过单应矩阵映射为工具坐标系水平偏移

        Args:
            pixel_x, pixel_y: 像素坐标

        Returns:
            (dx, dy): 工具坐标系水平偏移（mm）
        """
        # 1. 去畸变
        pt = np.array([[[pixel_x, pixel_y]]], dtype=np.float32)
        undistorted = cv2.undistortPoints(
            pt, self.camera_matrix, self.dist_coeffs, P=self.camera_matrix
        )
        ux, uy = undistorted[0][0]

        # 2. 单应矩阵映射到工具坐标系
        mapped = cv2.perspectiveTransform(
            np.array([[[ux, uy]]], dtype=np.float32), self.homography
        )
        return mapped[0][0][0], mapped[0][0][1]

    # ------------------------------------------------------------------
    # 机械臂连接与反馈
    # ------------------------------------------------------------------
    def _ensure_feed_connection(self):
        """确保反馈连接存在"""
        if not hasattr(self, 'feedFour') or self.feedFour is None:
            try:
                from hardware.robot.api import DobotApiFeedBack
                self.feedFour = DobotApiFeedBack(self.robot_ip, self.feedPortFour)
            except Exception as e:
                print(f"建立反馈连接失败: {e}")
                return False
        return True

    def set_status_callback(self, callback: Optional[Callable], loop: Optional[asyncio.AbstractEventLoop] = None):
        """设置状态回调函数，用于将机器人状态发送到 websocket"""
        self._status_callback = callback
        if loop is None and callback is not None:
            try:
                loop = asyncio.get_event_loop()
            except RuntimeError:
                loop = None
        self._status_callback_loop = loop

    def _start_persistent_feed_thread(self):
        """启动持久化反馈线程"""
        if self._persistent_feed_thread is None or not self._persistent_feed_thread.is_alive():
            if not self._ensure_feed_connection():
                return False
            self._feed_thread_should_run = True
            self._persistent_feed_thread = threading.Thread(target=self._persistent_feed_loop)
            self._persistent_feed_thread.daemon = True
            self._persistent_feed_thread.start()
        return True

    def _persistent_feed_loop(self):
        """持久化反馈循环"""
        ROBOT_MODE_NAMES = {
            1: "初始化", 2: "抱闸松开", 3: "下电", 4: "未使能",
            5: "使能且空闲", 6: "拖拽模式", 7: "运行中", 8: "单次运动",
            9: "错误", 10: "暂停", 11: "碰撞检测"
        }
        while self._feed_thread_should_run:
            try:
                if hasattr(self, 'feedFour') and self.feedFour is not None:
                    feedInfo = self.feedFour.feedBackData()
                    with self.__globalLockValue:
                        if feedInfo is not None:
                            if hex((feedInfo['TestValue'][0])) == '0x123456789abcdef':
                                self.feedData.MessageSize = feedInfo['len'][0]
                                self.feedData.robotMode = feedInfo['RobotMode'][0]
                                self.feedData.DigitalInputs = feedInfo['DigitalInputs'][0]
                                self.feedData.DigitalOutputs = feedInfo['DigitalOutputs'][0]
                                self.feedData.robotCurrentCommandID = feedInfo['CurrentCommandId'][0]

                                current_mode = self.feedData.robotMode
                                current_time = time.time()
                                should_send = False
                                if self._status_callback is not None:
                                    if current_mode != self._last_sent_mode:
                                        should_send = True
                                    elif current_time - self._last_sent_time >= self._status_send_interval:
                                        should_send = True

                                if should_send:
                                    mode = int(current_mode) if current_mode is not None else None
                                    status = {
                                        'mode': mode,
                                        'mode_name': ROBOT_MODE_NAMES.get(mode, f"未知({mode})") if mode is not None else "未知",
                                        'timestamp': datetime.now().isoformat()
                                    }
                                    try:
                                        loop = self._status_callback_loop
                                        if loop is None:
                                            try:
                                                loop = asyncio.get_event_loop()
                                            except RuntimeError:
                                                time.sleep(0.01)
                                                continue
                                        if loop.is_running():
                                            asyncio.run_coroutine_threadsafe(
                                                self._status_callback(status), loop
                                            )
                                        else:
                                            loop.run_until_complete(self._status_callback(status))
                                        self._last_sent_mode = mode
                                        self._last_sent_time = current_time
                                    except Exception as e:
                                        print(f"发送机器人状态到 websocket 失败: {e}")
                time.sleep(0.01)
            except (OSError, ConnectionError, AttributeError) as e:
                if not self._feed_thread_should_run:
                    break
                print(f"持久化反馈线程连接错误: {e}")
                time.sleep(1)
            except Exception as e:
                if not self._feed_thread_should_run:
                    break
                print(f"持久化反馈线程异常: {e}")
                time.sleep(0.1)

    def _wait_for_command_completion(self, command_id: int, timeout: float = 10.0) -> bool:
        """等待指定算法队列ID的指令执行完成（基于反馈线程）"""
        if not self._start_persistent_feed_thread():
            return False
        start_time = time.time()
        while time.time() - start_time < timeout:
            with self.__globalLockValue:
                if self.feedData.robotMode == 9:
                    raise Exception("机械臂处于报警状态，运动中止")
                if (self.feedData.robotMode == 5 and
                        self.feedData.robotCurrentCommandID == command_id):
                    return True
            time.sleep(0.01)
        return False

    def _stop_persistent_feed_thread(self):
        """停止持久化反馈线程"""
        self._feed_thread_should_run = False
        if self._persistent_feed_thread and self._persistent_feed_thread.is_alive():
            self._persistent_feed_thread.join(timeout=1.0)
            if self._persistent_feed_thread.is_alive():
                print("警告: 反馈线程未能及时停止")

    def cleanup_connections(self):
        """清理连接资源"""
        self._feed_thread_should_run = False
        if self._persistent_feed_thread and self._persistent_feed_thread.is_alive():
            self._persistent_feed_thread.join(timeout=1.0)
        if hasattr(self, 'feedFour') and self.feedFour is not None:
            try:
                self.feedFour.close()
            except:
                pass
            self.feedFour = None

    def parseResultId(self, valueRecv):
        """解析返回值"""
        if "Not Tcp" in valueRecv:
            print("Control Mode Is Not Tcp")
            return [1]
        return [int(num) for num in re.findall(r'-?\d+', valueRecv)] or [2]

    def connect_robot(self):
        """连接机械臂"""
        try:
            from hardware.robot.api import DobotApiDashboard, DobotApiFeedBack
            self.dashboard = DobotApiDashboard(self.robot_ip, self.robot_port)
            self.feedFour = DobotApiFeedBack(self.robot_ip, self.feedPortFour)
            result = self.dashboard.EnableRobot()
            if "0" not in str(result):
                raise Exception(f"使能机器人失败: {result}")
            self.dashboard.ClearError()
            return True
        except ImportError:
            print("警告: 未安装hardware/robot/api.py，无法连接机械臂")
            return False
        except Exception as e:
            print(f"连接机械臂失败: {e}")
            return False

    def disconnect_robot(self):
        """断开机械臂连接"""
        try:
            self._stop_persistent_feed_thread()
            if self.dashboard is not None:
                self.dashboard.close()
                self.dashboard = None
            if hasattr(self, 'feedFour') and self.feedFour is not None:
                try:
                    self.feedFour.close()
                except Exception as e:
                    print(f"关闭反馈连接时出错: {e}")
                self.feedFour = None
        except Exception as e:
            print(f"断开机械臂连接失败: {e}")

    def _ensure_robot_connected(self):
        """确保机械臂已连接，如果未连接则连接"""
        if self.dashboard is None:
            if not self.connect_robot():
                raise Exception("无法连接到机械臂")
        assert self.dashboard is not None, "Dashboard should be initialized after connect_robot()"
        return True

    # ------------------------------------------------------------------
    # 运动辅助
    # ------------------------------------------------------------------
    def _rel_mov_j_tool(self, dx, dy, dz, drx=0, dry=0, drz=0, delay=0.5, cp=100):
        """沿工具坐标系关节相对运动"""
        if ROBOT_AVAILABLE and self.dashboard:
            return self.dashboard.RelMovJTool(dx, dy, dz, drx, dry, drz, a=100,v=100,cp=cp)
        else:
            return None

    @robot_operation_lock
    def move_to_original_position(self, delay=2.0):
        """关节运动到 home 位姿"""
        a = self.home_angles
        recv = None
        if ROBOT_AVAILABLE and self.dashboard:
            recv = self.dashboard.MovJ(
                a['j1'], a['j2'], a['j3'], a['j4'], a['j5'], a['j6'],
                coordinateMode=1, a=100, v=100
            )
        else:
            print(f"  [模拟] MovJ(home) -> joints ({a['j1']:.1f}, {a['j2']:.1f}, ...)")
        if recv is None:
            if delay > 0:
                time.sleep(delay)
            return True
        err, rid = parse_result_id(recv)
        if err != 0:
            raise Exception(f"回原指令下发失败，ErrorID={err}")
        if not self._wait_for_command_completion(rid, timeout=15.0):
            raise TimeoutError("等待回原完成超时")
        return True

    # ------------------------------------------------------------------
    # 公共操作
    # ------------------------------------------------------------------
    def _get_approach_and_press_z(self) -> Tuple[float, float]:
        """获取前进和压入的Z轴移动量"""
        z_dist = self.tool_screen_distance_mm
        click_h = self.click_height_mm
        z_approach = z_dist - click_h
        z_press = click_h + self.press_depth_mm
        return z_approach, z_press

    def _rel_mov_l_tool(self, dx, dy, dz, a=30,v=100,cp=100):
        """沿工具坐标系直线相对运动，支持 cp 连续路径"""
        if ROBOT_AVAILABLE and self.dashboard:
            return self.dashboard.RelMovLTool(dx, dy, dz, 0, 0, 0, a=a, v=v, cp=cp)
        else:
            return None

    @robot_operation_lock
    def move_to_bbox_center_single_click(self, center_x: float, center_y: float) -> bool:
        # print(f"input click pixel (dist): {center_x, center_y}")

        self._ensure_robot_connected()
        if not self._is_inside_boundary(center_x, center_y):
            print(f"[boundary] 坐标 ({center_x}, {center_y}) 在可操作区域外，拒绝执行")
            return False
        dx, dy = self.pixel_to_tool_offset(center_x, center_y)
        z_approach, z_press = self._get_approach_and_press_z()

        # self._rel_mov_l_tool(dx, dy, z_approach, a=30,v=100,cp=100)
        self._rel_mov_j_tool(dx, dy, z_approach)
        self._rel_mov_l_tool(0, 0, z_press, a=100,v=100,cp=100)
        self._rel_mov_l_tool(0, 0, -z_press, a=100,v=100,cp=100)
        recv = self._rel_mov_j_tool(-dx, -dy, -z_approach)

        if recv is None:        
            return True

        err, rid = parse_result_id(recv)
        if err != 0:
            raise Exception(f"指令下发失败，ErrorID={err}")

        if not self._wait_for_command_completion(rid, timeout=15.0):
            raise TimeoutError("等待运动完成超时")

        return True             

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------
    # @robot_operation_lock
    # def click(self, center_x: float, center_y: float) -> bool:
    #     """
    #     单击指定像素坐标位置

    #     Args:
    #         center_x, center_y: 像素坐标
    #     """
    #     self._ensure_robot_connected()
    #     dx, dy = self.pixel_to_tool_offset(center_x, center_y)
    #     z_approach, z_press = self._get_approach_and_press_z()
    #     import time

    #     self._rel_mov_j_tool(dx, dy, z_approach, delay=0) 
    #     self._rel_mov_j_tool(0, 0, z_press, delay=0) 
    #     self._rel_mov_j_tool(0, 0, -z_press, delay=0) 
    #     self._rel_mov_j_tool(-dx, -dy, -z_approach, delay=0) 
    #     # self._mov_j_origin()
    #     return True

    @robot_operation_lock
    def move_to_bbox_center_double_click(self, center_x: float, center_y: float) -> bool:
        """双击指定像素坐标位置"""
        self._ensure_robot_connected()
        if not self._is_inside_boundary(center_x, center_y):
            print(f"[boundary] 坐标 ({center_x}, {center_y}) 在可操作区域外，拒绝执行")
            return False
        dx, dy = self.pixel_to_tool_offset(center_x, center_y)
        z_approach, z_press = self._get_approach_and_press_z()

        # 第一次点击
        self._rel_mov_j_tool(dx, dy, z_approach)
        self._rel_mov_l_tool(0, 0, z_press, a=100, v=100, cp=100)
        self._rel_mov_l_tool(0, 0, -z_press, a=100, v=100, cp=100)

        # 第二次点击（从当前位置直接下降）
        self._rel_mov_l_tool(0, 0, z_press, a=100, v=100, cp=100)
        self._rel_mov_l_tool(0, 0, -z_press, a=100, v=100, cp=100)

        recv = self._rel_mov_j_tool(-dx, -dy, -z_approach)
        if recv is None:
            return True
        err, rid = parse_result_id(recv)
        if err != 0:
            raise Exception(f"指令下发失败，ErrorID={err}")
        if not self._wait_for_command_completion(rid, timeout=15.0):
            raise TimeoutError("等待运动完成超时")
        return True

    @robot_operation_lock
    def move_to_bbox_center_repeat_click(
        self,
        center_x: float,
        center_y: float,
        repeat_count: int
    ) -> bool:
        """在同一像素坐标位置连续点击 repeat_count 次，完成后回原。

        Args:
            center_x, center_y: 像素坐标
            repeat_count: 重复点击次数（总按压次数），非法值按 1 处理，最大 120
        """
        self._ensure_robot_connected()
        if not self._is_inside_boundary(center_x, center_y):
            print(f"[boundary] 坐标 ({center_x}, {center_y}) 在可操作区域外，拒绝执行")
            return False

        if repeat_count < 1:
            repeat_count = 1
        if repeat_count > 120:
            repeat_count = 120

        dx, dy = self.pixel_to_tool_offset(center_x, center_y)
        z_approach, z_press = self._get_approach_and_press_z()

        # 到目标点上方
        self._rel_mov_j_tool(dx, dy, z_approach)

        # 原地连续点击 repeat_count 次（抬起不回原）
        for _ in range(repeat_count):
            self._rel_mov_l_tool(0, 0, z_press, a=100, v=100, cp=100)
            self._rel_mov_l_tool(0, 0, -z_press, a=100, v=100, cp=100)

        # 回原：使用 cp=0 作为屏障，确保前面所有连续点击物理执行完毕后再开始回原。
        # cp=0 不与前序点击融合，_wait_for_command_completion 命中该指令 id 且 mode==5(空闲)
        # 即代表所有点击 + 回原均已物理完成。
        recv = self._rel_mov_j_tool(-dx, -dy, -z_approach, cp=0)
        if recv is None:
            return True
        err, rid = parse_result_id(recv)
        if err != 0:
            raise Exception(f"指令下发失败，ErrorID={err}")
        # 超时按次数放大并留足余量（含逐次按压 + 回原），避免物理未跑完就误判超时
        if not self._wait_for_command_completion(rid, timeout=max(30.0, repeat_count * 5.0)):
            raise TimeoutError("等待运动完成超时")
        return True

    @robot_operation_lock
    def move_to_bbox_center_swipe(
        self,
        from_center_x: float,
        from_center_y: float,
        to_center_x: float,
        to_center_y: float
    ) -> bool:
        """
        从起点滑动到终点

        Args:
            from_center_x, from_center_y: 起点像素坐标
            to_center_x, to_center_y: 终点像素坐标
        """
        print(f"[SWIPE_DEBUG_RC] move_to_bbox_center_swipe 被调用: ({from_center_x}, {from_center_y}) -> ({to_center_x}, {to_center_y})")
        self._ensure_robot_connected()
        if not self._is_inside_boundary(from_center_x, from_center_y):
            print(f"[boundary] 起点 ({from_center_x}, {from_center_y}) 在可操作区域外，拒绝执行")
            return False
        if not self._is_inside_boundary(to_center_x, to_center_y):
            print(f"[boundary] 终点 ({to_center_x}, {to_center_y}) 在可操作区域外，拒绝执行")
            return False
        dx1, dy1 = self.pixel_to_tool_offset(from_center_x, from_center_y)
        dx2, dy2 = self.pixel_to_tool_offset(to_center_x, to_center_y)
        z_approach, z_press = self._get_approach_and_press_z()
        print(f"[SWIPE_DEBUG_RC] 转换后坐标: dx1={dx1}, dy1={dy1}, dx2={dx2}, dy2={dy2}, z_approach={z_approach}, z_press={z_press}")

        # 1) 到起点上方
        print(f"[SWIPE_DEBUG_RC] 步骤1: 关节运动到起点上方")
        recv1 = self._rel_mov_j_tool(dx1, dy1, z_approach)
        print(f"[SWIPE_DEBUG_RC] 步骤1 返回值: {recv1}")

        # 2) 下降接触屏幕：cp=0 必须完全接触，不能跟后面混
        print(f"[SWIPE_DEBUG_RC] 步骤2: 下降接触屏幕")
        z_press_depth = z_press
        recv2 = self._rel_mov_l_tool(0, 0, z_press_depth, a=50, v=30, cp=0)
        print(f"[SWIPE_DEBUG_RC] 步骤2 返回值: {recv2}")

        # 3) 水平滑动（Z=0 保持贴屏），cp=100 和抬起段平滑衔接、不减速
        print(f"[SWIPE_DEBUG_RC] 步骤3: 水平滑动 dx={dx2 - dx1}, dy={dy2 - dy1}")
        recv3 = self._rel_mov_l_tool(dx2 - dx1, dy2 - dy1, 0, a=100, v=100, cp=100)
        print(f"[SWIPE_DEBUG_RC] 步骤3 返回值: {recv3}")

        # 4) 快速抬起：a=100 保证 Z 向加速最快，cp=0 收尾
        print(f"[SWIPE_DEBUG_RC] 步骤4: 快速抬起")
        recv4 = self._rel_mov_l_tool(0, 0, -z_press_depth, a=100, v=100, cp=100)
        print(f"[SWIPE_DEBUG_RC] 步骤4 返回值: {recv4}")

        # 5) 回退到 origin
        print(f"[SWIPE_DEBUG_RC] 步骤5: 回退到 origin")
        recv = self._rel_mov_j_tool(-dx2, -dy2, -z_approach)
        print(f"[SWIPE_DEBUG_RC] 步骤5 返回值: {recv}")
        if recv is None:
            print(f"[SWIPE_DEBUG_RC] recv 为 None，直接返回 True")
            return True
        err, rid = parse_result_id(recv)
        print(f"[SWIPE_DEBUG_RC] 解析结果: err={err}, rid={rid}")
        if err != 0:
            raise Exception(f"指令下发失败，ErrorID={err}")
        if not self._wait_for_command_completion(rid, timeout=15.0):
            raise TimeoutError("等待运动完成超时")
        print(f"[SWIPE_DEBUG_RC] move_to_bbox_center_swipe 成功完成")
        return True

    @robot_operation_lock
    def move_to_bbox_center_batch_click(
        self,
        coordinates: List[List[float]],
        delays: Optional[List[float]] = None
    ) -> bool:
        """
        依次点击多个像素坐标位置

        Args:
            coordinates: 像素坐标数组，每个元素为 [x, y]
            delays: 每个坐标点击后等待的秒数，长度应与 coordinates 相同；可为 None
        """
        import time

        self._ensure_robot_connected()
        if not coordinates:
            print("坐标数组为空")
            return False

        for i, center in enumerate(coordinates):
            if not self._is_inside_boundary(center[0], center[1]):
                print(f"[boundary] 第 {i+1} 个点 ({center[0]}, {center[1]}) 在可操作区域外，拒绝执行")
                return False

        z_approach, z_press = self._get_approach_and_press_z()

        # 第一个点：从原点抬升靠近屏幕，压下并抬起
        first = coordinates[0]
        dx, dy = self.pixel_to_tool_offset(first[0], first[1])
        self._rel_mov_j_tool(dx, dy, z_approach)
        self._rel_mov_l_tool(0, 0, z_press, a=100, v=100, cp=100)
        self._rel_mov_l_tool(0, 0, -z_press, a=100, v=100, cp=100)

        # 后续点：在 approach 高度平移到目标点，再垂直压下并抬起（离散点击，不拖拽屏幕）
        prev_dx, prev_dy = dx, dy
        for idx, center in enumerate(coordinates[1:], start=1):
            # 等待配置的时间（仅在 batch_click 且提供了 delays 时生效）
            if delays and idx - 1 < len(delays):
                delay_seconds = delays[idx - 1]
                if delay_seconds and delay_seconds > 0:
                    logger.info(f"[batch_click] 第 {idx} 次点击后等待 {delay_seconds}s")
                    time.sleep(delay_seconds)

            dx, dy = self.pixel_to_tool_offset(center[0], center[1])
            self._rel_mov_l_tool(dx - prev_dx, dy - prev_dy, 0, a=100, v=100, cp=100)
            self._rel_mov_l_tool(0, 0, z_press, a=100, v=100, cp=100)
            self._rel_mov_l_tool(0, 0, -z_press, a=100, v=100, cp=100)
            prev_dx, prev_dy = dx, dy

        # 回退到 origin
        recv = self._rel_mov_j_tool(-prev_dx, -prev_dy, -z_approach)
        if recv is None:
            return True
        err, rid = parse_result_id(recv)
        if err != 0:
            raise Exception(f"指令下发失败，ErrorID={err}")
        if not self._wait_for_command_completion(rid, timeout=15.0):
            raise TimeoutError("等待运动完成超时")
        return True
