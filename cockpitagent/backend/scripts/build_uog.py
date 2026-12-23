#!/usr/bin/env python3
"""UOG 手动录入 CLI。

用法（在 backend/ 下，ENV=prod 才能跑元素检测）：
    python scripts/build_uog.py --manifest scripts/UOG_manual/uog_manifest.json --clear
    python scripts/build_uog.py --manifest scripts/UOG_manual/uog_manifest.json --clear-only --yes
    python scripts/build_uog.py --manifest scripts/UOG_manual/uog_manifest.json --pages-only --no-detect
    python scripts/build_uog.py --manifest scripts/UOG_manual/uog_manifest.json --pages-only --reset-checkpoint
"""
import argparse, asyncio, json, logging, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from database.base import async_session
from agents.uog_manual_builder import UOGManualBuilder

logger = logging.getLogger("build_uog")


def _parse_args(argv=None):
    p = argparse.ArgumentParser(description="UOG Manual Builder CLI")
    p.add_argument("--manifest", required=True)
    p.add_argument("--device-id", default=None,
                   help="设备 ID；不传则用 manifest 的 device_id，再兜底 'default'")
    p.add_argument("--clear", action="store_true", help="录入前清空本设备 UOG")
    p.add_argument("--clear-only", action="store_true", help="只清空不录入")
    p.add_argument("--pages-only", action="store_true")
    p.add_argument("--transitions-only", action="store_true")
    p.add_argument("--replace-transitions", action="store_true",
                   help="录入转移边前先清空本设备已有转移边（避免旧 trigger 占位残留）")
    p.add_argument("--no-detect", action="store_true", help="跳过视觉检测")
    p.add_argument("--concurrency", type=int, default=5, help="页面检测并发数（默认5）")
    p.add_argument("--yes", action="store_true", help="跳过确认")
    p.add_argument("--reset-checkpoint", action="store_true",
                   help="重置断点文件，从头开始处理页面")
    return p.parse_args(argv)


def _confirm_destructive(counts: dict, yes: bool = False) -> bool:
    if yes:
        return True
    print("\n[警告] 即将删除以下数据：")
    for k in ("pages", "elements", "transitions", "screenshots"):
        print(f"  - {k}: {counts.get(k, '?')}")
    print(f"  device_id: {counts.get('device_id', 'default')}")
    return input("输入 'yes' 确认: ").strip().lower() == "yes"


def _resolve_image_paths(manifest: dict, manifest_dir: Path) -> dict:
    """把 pages[].image 的相对路径解析为相对于 manifest 文件目录的绝对路径。
    CLI 在 backend/ 下运行，而 image 写的是相对 manifest（scripts/UOG_manual/）的路径，
    若不解析会被当成相对 CWD(backend/) 而 FileNotFoundError。绝对路径原样保留。"""
    for p in manifest.get("pages", []):
        img = Path(p["image"])
        if not img.is_absolute():
            p["image"] = str((manifest_dir / img).resolve())
    return manifest


def _checkpoint_path(manifest_path: Path) -> Path:
    return manifest_path.with_suffix(manifest_path.suffix + ".checkpoint.json")


def _load_checkpoint(path: Path) -> set:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data.get("completed", []))
    except Exception as e:
        logger.warning(f"[checkpoint] 读取失败 {path}: {e}")
        return set()


def _save_checkpoint(path: Path, completed: set, failed: list = None):
    try:
        path.write_text(json.dumps({
            "completed": sorted(completed),
            "failed": failed or [],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning(f"[checkpoint] 写入失败 {path}: {e}")


async def main():
    args = _parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")

    mpath = Path(args.manifest).resolve()
    if not mpath.exists():
        logger.error(f"manifest 不存在: {mpath}"); sys.exit(1)
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    if "pages" not in manifest:
        logger.error("manifest 缺少 'pages'"); sys.exit(1)

    # 设备 ID 优先级：CLI 显式 > manifest > "default"
    device_id = args.device_id or manifest.get("device_id") or "default"
    # 解析图片路径（相对 manifest 目录 → 绝对）
    _resolve_image_paths(manifest, mpath.parent)

    builder = UOGManualBuilder(db_session_factory=async_session, device_id=device_id)

    # 清空（带非破坏性预览）
    if args.clear or args.clear_only:
        counts = await builder.count()
        if not _confirm_destructive({**counts, "device_id": device_id}, yes=args.yes):
            print("已取消。"); return
        deleted = await builder.clear()
        print(f"清空完成: {deleted}")
        if args.clear_only:
            return

    if args.pages_only:
        manifest["transitions"] = []
    if args.transitions_only:
        manifest["pages"] = []

    if args.replace_transitions:
        n = await builder.clear_transitions()
        logger.info(f"[CLI] 已清空 {n} 条旧转移边")

    # 断点恢复（仅对页面有效）
    checkpoint_file = _checkpoint_path(mpath)
    if args.reset_checkpoint and checkpoint_file.exists():
        checkpoint_file.unlink()
        logger.info(f"[checkpoint] 已重置 {checkpoint_file}")

    completed = _load_checkpoint(checkpoint_file)
    if completed:
        logger.info(f"[checkpoint] 发现 {len(completed)} 个已完成页面，将跳过: {sorted(completed)}")

    pages = manifest.get("pages", [])
    pages_to_process = [p for p in pages if p.get("page_id") not in completed]
    skipped = len(pages) - len(pages_to_process)
    if skipped:
        logger.info(f"[checkpoint] 跳过 {skipped} 页，待处理 {len(pages_to_process)} 页")

    if not pages_to_process and not args.transitions_only:
        print("所有页面已处理完毕，无需再跑。加 --reset-checkpoint 可重置。")
        return

    checkpoint_lock = asyncio.Lock()
    failed_pages = []

    async def on_page_result(page_id: str, error: str | None):
        async with checkpoint_lock:
            if error is None:
                completed.add(page_id)
                if page_id in completed:  # 幂等
                    pass
            else:
                failed_pages.append({"page_id": page_id, "error": error})
            _save_checkpoint(checkpoint_file, completed, failed_pages)

    # 替换 pages 为待处理列表（保留原 manifest 结构用于 builder）
    manifest["pages"] = pages_to_process

    report = await builder.build_from_manifest(manifest, clear_first=False,
                                               detect=not args.no_detect,
                                               page_concurrency=args.concurrency,
                                               on_page_result=on_page_result)
    print("\n录入完成:")
    print(f"  pages_processed={report['pages_processed']}")
    print(f"  transitions_processed={report['transitions_processed']}")
    print(f"  errors={len(report['errors'])}")
    for err in report["errors"]:
        print(f"    ERROR: {err}")

    if not report["pages_failed"] and checkpoint_file.exists():
        logger.info(f"[checkpoint] 全部成功，删除断点文件 {checkpoint_file}")
        checkpoint_file.unlink()


if __name__ == "__main__":
    asyncio.run(main())
