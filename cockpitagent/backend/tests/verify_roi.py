"""验证 ROI 提取是否工作正常"""
import cv2
import numpy as np
import sys
import os

# 添加项目根目录
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from hardware.screen_roi_extractor import ScreenROIDetector

# 查找测试图片
test_images = [
    'cockpitagent/backend/tests/parking_images/test1.jpg',
    'cockpitagent/backend/tests/images/test.jpg',
]

img = None
for path in test_images:
    if os.path.exists(path):
        img = cv2.imread(path)
        print(f"使用测试图片: {path}")
        break

if img is None:
    print("错误: 找不到测试图片")
    print(f"当前目录: {os.getcwd()}")
    sys.exit(1)

print(f"原始图像尺寸: {img.shape}")

# 创建检测器
detector = ScreenROIDetector()

# 检测屏幕
bbox = detector.detect_screen(img)
print(f"检测到屏幕 bbox: {bbox}")

if bbox:
    # 裁剪 ROI
    roi = detector.crop_screen(img, bbox, margin=5)
    print(f"ROI 尺寸: {roi.shape}")
    
    # 保存结果
    output_dir = 'cockpitagent/backend/tests/roi_output'
    os.makedirs(output_dir, exist_ok=True)
    
    cv2.imwrite(f'{output_dir}/original.jpg', img)
    cv2.imwrite(f'{output_dir}/cropped.jpg', roi)
    
    # 可视化
    vis = detector.visualize_detection(img, bbox)
    cv2.imwrite(f'{output_dir}/visualized.jpg', vis)
    
    print(f"\n已保存到 {output_dir}/:")
    print("  - original.jpg: 原始图像")
    print("  - cropped.jpg: ROI 裁剪结果")
    print("  - visualized.jpg: 检测框可视化")
else:
    print("\n未检测到屏幕区域！尝试调整参数...")
    
    # 保存原始图像供检查
    output_dir = 'cockpitagent/backend/tests/roi_output'
    os.makedirs(output_dir, exist_ok=True)
    cv2.imwrite(f'{output_dir}/original.jpg', img)
    print(f"已保存原始图像到 {output_dir}/original.jpg")
