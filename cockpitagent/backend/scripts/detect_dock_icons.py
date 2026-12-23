"""对单张车机截图调用 ui_element_detector，重点识别底部 Dock 栏图标。"""
import asyncio
import io
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# 将 backend 根目录加入模块搜索路径
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BACKEND_ROOT))

from agents.ui_element_detector import detect_ui_elements


async def main():
    import argparse
    parser = argparse.ArgumentParser(description="Detect dock icons from your own screenshot")
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    image_path = args.image
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    frame = image_path.read_bytes()
    print(f"[INFO] 正在检测图片: {image_path}")
    elements = await detect_ui_elements(frame)
    print(f"[INFO] 共检测到 {len(elements)} 个元素")

    # 重点：底部 Dock 栏图标
    # 严格策略：zone 包含 "下" 且 bbox 下边界 y2 接近屏幕底部（> 900/1000）
    dock_icons = [
        e for e in elements
        if "下" in e.get("zone", "") and e["bbox"][3] > 900
    ]

    # 可选：也包含明确 type=icon 且位于底部的元素
    dock_icons.extend([
        e for e in elements
        if e.get("type") == "icon" and "下" in e.get("zone", "") and e["bbox"][3] > 900
        and e["name"] not in {x["name"] for x in dock_icons}
    ])
    print(f"[INFO] 其中底部 Dock 栏图标 {len(dock_icons)} 个")

    # 保存完整 JSON 结果
    (output_dir / "detect_result.json").write_text(
        json.dumps({
            "image": str(image_path),
            "total": len(elements),
            "page_name": "HomeDay",
            "elements": elements,
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 保存 Dock 栏重点结果
    (output_dir / "dock_icons.json").write_text(
        json.dumps({
            "image": str(image_path),
            "count": len(dock_icons),
            "dock_icons": dock_icons,
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 可视化：在原图上绘制 bbox 和名称
    img = Image.open(io.BytesIO(frame))
    draw = ImageDraw.Draw(img)
    img_w, img_h = img.size

    # 尝试加载中文字体，否则使用默认字体
    font_paths = [
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simsun.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    ]
    font = None
    for fp in font_paths:
        try:
            font = ImageFont.truetype(fp, 24)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()

    # 为每个 Dock 图标分配颜色与编号
    palette = [
        "#00FF00", "#00FFFF", "#FF00FF", "#FFFF00",
        "#FF8000", "#80FF00", "#0080FF", "#FF0080", "#80FFFF",
    ]

    legend_lines = []
    for idx, e in enumerate(dock_icons, start=1):
        color = palette[(idx - 1) % len(palette)]
        bbox = e["bbox"]  # 0-1000 归一化坐标
        x1 = int(bbox[0] / 1000 * img_w)
        y1 = int(bbox[1] / 1000 * img_h)
        x2 = int(bbox[2] / 1000 * img_w)
        y2 = int(bbox[3] / 1000 * img_h)

        # 绘制矩形框
        draw.rectangle([x1, y1, x2, y2], outline=color, width=4)

        # 在框上方绘制编号标签
        label = f"[{idx}]"
        tb = draw.textbbox((0, 0), label, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        label_y = max(0, y1 - th - 4)
        draw.rectangle([x1, label_y, x1 + tw + 4, label_y + th + 4], fill=color)
        draw.text((x1 + 2, label_y), label, fill="black", font=font)

        legend_lines.append(
            f"[{idx}] {e['name']} ({e.get('type', 'unknown')}) "
            f"bbox={e['bbox']}"
        )

    # 在图片底部扩展黑色区域画图例，避免遮挡原图
    line_h = 30
    legend_margin = 10
    legend_height = max(60, len(legend_lines) * line_h + legend_margin * 2)
    new_img = Image.new("RGB", (img_w, img_h + legend_height), "black")
    new_img.paste(img, (0, 0))
    legend_draw = ImageDraw.Draw(new_img)
    legend_font = font
    for i, line in enumerate(legend_lines):
        y = img_h + legend_margin + i * line_h
        legend_draw.text((legend_margin, y), line, fill=palette[i % len(palette)], font=legend_font)

    vis_path = output_dir / "HomeDay_detect_visualization.jpg"
    new_img.save(vis_path, quality=95)
    print(f"[INFO] 可视化结果已保存: {vis_path}")
    print("[INFO] Dock 图标结果:")
    print(json.dumps(dock_icons, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
