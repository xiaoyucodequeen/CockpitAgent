"""命令行入口

用法：
    # 启动 Web 服务
    python -m simulate.cli web

    # 单步模拟（命令行）
    python -m simulate.cli single --image screenshots/home.jpg --instruction "打开设置"

    # 带设备 ID 的单步模拟
    python -m simulate.cli single --image screenshots/home.jpg --instruction "打开设置" --device-id hu_m9_001
"""
import argparse
import asyncio
import logging
import os
import time

import cv2
import numpy as np

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)


def _recompute_total_step_ms(timing: dict) -> None:
    """合并 CLI 层耗时后，重新计算端到端 total_step_ms"""
    total = (
        timing.get("frame_roi_ms", 0.0)
        + timing.get("frame_resize_ms", 0.0)
        + timing.get("context_load_ms", 0.0)
        + timing.get("pse_estimate_ms", 0.0)
        + timing.get("navigator_plan_ms", 0.0)
        + timing.get("uog_build_ms", 0.0)
        + timing.get("uog_controller_ms", 0.0)
        + timing.get("manager_predict_ms", 0.0)
        + timing.get("safety_gate_check_ms", 0.0)
        + timing.get("oracle_execute_ms", 0.0)
        + timing.get("report_result_ms", 0.0)
        + timing.get("visualization_ms", 0.0)
        + timing.get("output_save_ms", 0.0)
    )
    timing["total_step_ms"] = round(total, 2)


def run_web(port: int = None):
    """启动 Web 服务（同步入口，uvicorn.run 内部已管理事件循环）"""
    import uvicorn
    host = os.getenv("SIMULATE_WEB_HOST", "0.0.0.0")
    port = port if port is not None else int(os.getenv("SIMULATE_WEB_PORT", "8082"))
    print(f"启动模拟 Web 服务: http://{host}:{port}")
    uvicorn.run(
        "simulate.web_server:app",
        host=host,
        port=port,
        reload=False,
    )


async def run_single(
    image_path: str,
    instruction: str,
    device_id: str = "default",
    enable_safety: bool = True,
    task_type: str = "atomic",
    enable_roi: bool = False,
    model_size: str = "7B",
    enable_context: bool = False,
    enable_pse: bool = True,
    enable_local_context: bool = True,
    enable_uog_controller: bool = False,
    resize_ratio: float = 0.5,
):
    """单步模式（命令行）"""
    from simulate.config import SimulateConfig
    from simulate.engine.simulator import SimulatorEngine
    from simulate.engine.frame_processor import FrameProcessor
    from simulate.engine.action_visualizer import ActionVisualizer
    from simulate.engine.output_saver import OutputSaver

    # 读取图像
    if not os.path.exists(image_path):
        print(f"错误: 文件不存在: {image_path}")
        return

    with open(image_path, "rb") as f:
        image_bytes = f.read()

    print(f"加载图像: {image_path} ({len(image_bytes)} bytes)")
    print(f"任务指令: {instruction}")
    print(f"UI-TARS 模型: {model_size}")
    print(f"Context 注入: {'开启' if enable_context else '关闭'}")
    print(f"PSE 页面估计: {'开启' if enable_pse else '关闭'}")
    print(f"UOG 局部上下文: {'开启' if enable_local_context else '关闭'}")
    print(f"完整UOG控制: {'开启' if enable_uog_controller else '关闭'}")
    print(f"帧压缩比例: {resize_ratio}x" if resize_ratio < 1.0 else "帧压缩: 关闭(原图)")
    print(f"Safety Gate: {'开启' if enable_safety else '关闭'}")
    print(f"任务类型: {task_type}")
    print(f"ROI 裁剪: {'开启' if enable_roi else '关闭'}")
    print("-" * 60)

    # 初始化组件
    engine = SimulatorEngine()
    processor = FrameProcessor()
    visualizer = ActionVisualizer()
    saver = OutputSaver(SimulateConfig.OUTPUT_DIR)

    # ROI 裁剪
    t_roi0 = time.perf_counter()
    roi_bytes, roi_info = await processor.process(image_bytes, enable_roi=enable_roi)
    roi_ms = (time.perf_counter() - t_roi0) * 1000
    if roi_bytes is None:
        print("错误: ROI 裁剪失败")
        return

    print(f"ROI 裁剪完成: {roi_info.get('roi_size') if roi_info else 'unknown'} ({roi_ms:.1f}ms)")

    # 执行模拟
    print("执行模拟...")
    result = await engine.run_single_step(
        roi_bytes, instruction,
        device_id=device_id,
        enable_safety=enable_safety,
        task_type=task_type,
        model_size=model_size,
        enable_context=enable_context,
        enable_pse=enable_pse,
        enable_local_context=enable_local_context,
        enable_uog_controller=enable_uog_controller,
        resize_ratio=resize_ratio,
    )

    # 可视化
    t_viz0 = time.perf_counter()
    roi_nparr = np.frombuffer(roi_bytes, np.uint8)
    roi_frame = cv2.imdecode(roi_nparr, cv2.IMREAD_COLOR)
    action = result["action"]
    annotated = visualizer.draw(roi_frame, action, roi_info or {"roi_size": roi_frame.shape[:2][::-1]})
    viz_ms = (time.perf_counter() - t_viz0) * 1000

    # 保存输出（合并 CLI 层计时后再保存，避免重复 I/O）
    session_dir = saver.create_session_dir("cli_single")
    original_frame = cv2.imread(image_path)

    timing = result.get("timing", {})
    timing["frame_roi_ms"] = round(roi_ms, 2)
    timing["visualization_ms"] = round(viz_ms, 2)
    timing["output_save_ms"] = 0.0

    t_save0 = time.perf_counter()
    paths = saver.save_step(session_dir, 1, original_frame, roi_frame, annotated, result)
    save_ms = (time.perf_counter() - t_save0) * 1000

    # 回填保存耗时并重新计算端到端总时间
    timing["output_save_ms"] = round(save_ms, 2)
    _recompute_total_step_ms(timing)

    # 打印结果
    print("\n" + "=" * 60)
    print("模拟结果")
    print("=" * 60)
    print(f"模型 ID: {result.get('model_id', 'unknown')}")
    print(f"动作类型: {action['action_type']}")
    print(f"动作参数: {action['args']}")
    print(f"动作描述: {action.get('action_desc', '')}")
    print(f"思考过程: {action.get('thought', '')[:100]}...")

    # Manager 信息
    manager_info = result.get("manager_info", {})
    if manager_info:
        print(f"\nManager 决策:")
        print(f"  plan: {manager_info.get('plan', '')}")

    # Safety Gate 信息
    sg = result.get("safety_gate")
    if sg:
        if sg.get("blocked"):
            print(f"\n⚠️ Safety Gate 拦截: layer={sg['layer']}, reason={sg['reason']}")
        else:
            print(f"\n✅ Safety Gate 通过")

    # 原始响应（用于诊断 2B 截断/重复问题）
    raw_response = result.get("raw_response", "")
    if raw_response:
        print(f"\n模型原始响应:")
        print(f"  {raw_response[:300]}{'...' if len(raw_response) > 300 else ''}")

    # 性能计时
    print(f"\n{'='*60}")
    print("性能计时")
    print(f"{'='*60}")
    print(f"  总步时间:     {timing.get('total_step_ms', 0):>8.1f} ms")
    print(f"  帧处理:       {timing.get('frame_roi_ms', 0):>8.1f} ms")
    print(f"  帧缩放:       {timing.get('frame_resize_ms', 0):>8.1f} ms")
    print(f"  Context加载:  {timing.get('context_load_ms', 0):>8.1f} ms")
    print(f"  CV PSE:       {timing.get('pse_estimate_ms', 0):>8.1f} ms")
    print(f"  UOG控制器:    {timing.get('uog_controller_ms', 0):>8.1f} ms")
    print(f"  Manager决策:  {timing.get('manager_predict_ms', 0):>8.1f} ms")
    print(f"    - 消息构建: {timing.get('worker_build_messages_ms', 0):>8.1f} ms")
    print(f"    - 远程API往返: {timing.get('worker_api_call_ms', 0):>8.1f} ms")
    print(f"    - 响应解析: {timing.get('worker_parse_response_ms', 0):>8.1f} ms")
    print(f"  Safety Gate:  {timing.get('safety_gate_check_ms', 0):>8.1f} ms")
    print(f"  Oracle执行:   {timing.get('oracle_execute_ms', 0):>8.1f} ms")
    print(f"  可视化:       {timing.get('visualization_ms', 0):>8.1f} ms")
    print(f"  输出保存:     {timing.get('output_save_ms', 0):>8.1f} ms")
    print(f"{'='*60}")

    print(f"\n输出目录: {session_dir}")
    print("=" * 60)

    # 打印保存的文件路径
    print("\n已保存文件:")
    for key, path in paths.items():
        print(f"  [{key}] {path}")


def build_parser():
    """构建 argparse 解析器（便于测试）"""
    parser = argparse.ArgumentParser(
        description="UITARS Simulator — 全流程模拟脚本",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 启动 Web 界面
  python -m simulate.cli web --port 8082

  # 命令行单步模拟
  python -m simulate.cli single --image ./screenshots/home.jpg --instruction "打开设置"

  # 指定设备 ID
  python -m simulate.cli single --image ./home.jpg --instruction "打开蓝牙" --device-id hu_m9_001

  # 选择 UI-TARS-2B-SFT 模型
  python -m simulate.cli single --image ./home.jpg --instruction "打开设置" --model-size 2B

  # 选择 C_seed42 蒸馏 LoRA（默认原图、无 PSE/UOG/额外上下文）
  python -m simulate.cli single --image ./home.jpg --instruction "点击设置" --model-size distilled-c

  # 完整UOG控制 + CV PSE + C_seed42点击模型
  python -m simulate.cli single --image ./home.jpg --instruction "点击设置" --model-size distilled-c --uog-control

  # 选择量化 UI-TARS-7B-AWQ 并使用官方 prompt 格式
  python -m simulate.cli single --image ./home.jpg --instruction "打开设置" --model-size quantized-official

  # 启用 context.md 注入（默认关闭）
  python -m simulate.cli single --image ./home.jpg --instruction "打开设置" --enable-context

  # 启用 PSE + UOG 局部上下文（默认关闭）
  python -m simulate.cli single --image ./home.jpg --instruction "打开设置" --enable-pse --enable-local-context

  # 关闭 Safety Gate（模拟 B6 配置）
  python -m simulate.cli single --image ./home.jpg --instruction "打开设置" --no-safety
        """,
    )
    subparsers = parser.add_subparsers(dest="command", help="子命令")

    # web 子命令
    web_parser = subparsers.add_parser("web", help="启动 Web 服务")
    web_parser.add_argument("--port", type=int, default=8082, help="服务端口 (默认: 8082)")

    # single 子命令
    single_parser = subparsers.add_parser("single", help="单步模拟")
    single_parser.add_argument("--image", required=True, help="截图文件路径")
    single_parser.add_argument("--instruction", required=True, help="任务指令")
    single_parser.add_argument("--device-id", default="default", help="设备 ID (默认: default)")
    single_parser.add_argument("--no-safety", action="store_true", help="关闭 Safety Gate")
    single_parser.add_argument("--task-type", default="atomic", help="任务类型 (默认: atomic)")
    single_parser.add_argument("--enable-roi", action="store_true", help="启用 ROI 裁剪 (默认: 关闭)")
    single_parser.add_argument(
        "--model-size",
        choices=[
            "7B", "2B", "distilled-c", "Qwen", "quantized", "quantized-box", "quantized-official",
            "uitars-2b-click-done",
            "doubao-distilled-2b",
            "quantized-distilled-2b",
            "quantized-no-history", "quantized-minimal", "quantized-no-context",
            "quantized-official-minimal", "Doubao",
        ],
        default="7B",
        help="选择模型: 7B=UI-TARS-1.5-7B, 2B=UI-TARS-2B-SFT, "
             "distilled-c=UI-TARS-2B+C_seed42 LoRA, Qwen=Qwen3.6-27B, "
             "uitars-2b-click-done=UITARS-2B-click-done, "
             "doubao-distilled-2b=蒸馏2B导航+豆包页内, "
             "quantized-distilled-2b=蒸馏2B导航+7B-AWQ页内, "
             "quantized=当前默认量化提示词, "
             "quantized-box=量化+box坐标, "
             "quantized-official=量化+官方格式, "
             "quantized-no-history=去历史, "
             "quantized-minimal=极简user, "
             "quantized-no-context=无页面地图, "
             "quantized-official-minimal=官方格式+极简user, "
             "Doubao=Doubao Online (默认: 7B)",
    )
    single_parser.add_argument(
        "--enable-context",
        action="store_true",
        help="注入 context.md 作为语义参考 (默认: 关闭)",
    )
    single_parser.add_argument(
        "--no-pse",
        action="store_true",
        dest="disable_pse",
        help="关闭 PageStateEstimator 页面估计 (默认: 开启)",
    )
    single_parser.add_argument(
        "--no-local-context",
        action="store_true",
        dest="disable_local_context",
        help="关闭 UOG 局部上下文注入 (默认: 开启)",
    )
    single_parser.add_argument(
        "--uog-control",
        action="store_true",
        help="启用完整UOG任务控制（自动开启CV PSE，不向点击模型注入UOG上下文）",
    )
    single_parser.add_argument(
        "--resize-ratio",
        type=float,
        choices=[1.0, 0.75, 0.5],
        default=0.5,
        help="帧压缩比例: 1.0=原图, 0.75=中等, 0.5=激进 (默认: 0.5)",
    )

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "web":
        run_web(port=args.port)
    elif args.command == "single":
        if args.model_size == "distilled-c":
            # 与 C_seed42 训练输入保持一致；Prompt 本身也不会读取这些上下文。
            args.enable_context = False
            args.disable_local_context = True
            args.enable_roi = False
            args.resize_ratio = 1.0
            if not args.uog_control:
                args.disable_pse = True

        asyncio.run(run_single(
            args.image,
            args.instruction,
            device_id=args.device_id,
            enable_safety=not args.no_safety,
            task_type=args.task_type,
            enable_roi=args.enable_roi,
            model_size=args.model_size,
            enable_context=args.enable_context,
            enable_pse=not getattr(args, 'disable_pse', False),
            enable_local_context=not getattr(args, 'disable_local_context', False),
            enable_uog_controller=args.uog_control,
            resize_ratio=args.resize_ratio,
        ))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
