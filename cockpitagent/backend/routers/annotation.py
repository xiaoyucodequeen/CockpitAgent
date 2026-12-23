"""标注相关路由"""
import base64
import json
import logging
from typing import List

from agno.media import Image
from database import get_db, model_to_dict
from database.models.annotation import AnnotationBbox
from fastapi import APIRouter, HTTPException
from models.schemas import (AnnotationResponse, AutoAnnotateRequest, BboxItem,
                            SaveAnnotationRequest, UpdateAnnotationRequest)
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from utils.context_loader import get_context_text

router = APIRouter(prefix="/api", tags=["annotation"])
logger = logging.getLogger(__name__)

# 全局变量，用于存储agent实例（避免重复创建）
_all_bbox_agent = None


def get_all_bbox_agent():
    """获取或创建识别所有bbox的agent"""
    global _all_bbox_agent
    if _all_bbox_agent is None:
        from agno.agent import Agent
        from agno.models.vllm import VLLM
        from config.settings import (MODEL_BASE_URL, MODEL_ID, MODEL_API_KEY)

        # 初始化模型
        model = VLLM(
            id=MODEL_ID,
            base_url=MODEL_BASE_URL,
            api_key=MODEL_API_KEY,
            temperature=0.6,
            request_params={
                "extra_body": {
                    "thinking": {"type": "disabled"},
                    "caching": {"type": "disabled"},
                }
            },
        )
        # 定义数据结构
        class BBox(BaseModel):
            """边界框数据结构"""
            x1: int
            y1: int
            x2: int
            y2: int
            component_name: str

        class AllBBoxes(BaseModel):
            """所有可交互元素的边界框列表"""
            page_name: str = Field(..., description="当前页面名称（简短描述，如：主页面、设置页面、应用列表等）")
            page_description: str = Field(..., description="页面特征描述，不超过100个字，如：深色背景、底部导航栏、卡片式布局等")
            bboxes: List[BBox]

        # 创建AI agent
        _all_bbox_agent = Agent(
            model=model,
            description="你是一个汽车中控屏幕分析专家，能够识别图片中所有可交互元素的边界框(bbox)坐标",
            instructions=[
                "1. 首先识别当前页面是什么页面，给页面起一个简短的名称（如：主页面、设置页面、应用列表、控制中心等）",
                "2. 分析页面的视觉特征，生成不超过100个字的页面特征描述，包括：背景颜色、布局方式、导航栏位置、元素排列方式、整体风格等（如：深色背景、底部导航栏、卡片式布局、左侧菜单栏、圆形图标按钮等）",
                "3. 分析图片，找出所有可交互的元素（如按钮、图标、开关、列表项等）",
                "4. 对于开关组件(左右滑块形状，开状态是蓝色，关状态是灰色），如果开关右边有文字描述，则bbox坐标内只包含开关滑块部分，不包含文字描述部分",
                "5. 返回格式：{page_name: '页面名称', page_description: '页面特征描述（不超过100字）', bboxes: [{x1: 左上角x坐标, y1: 左上角y坐标, x2: 右下角x坐标, y2: 右下角y坐标, component_name: '组件名称'}, ...]}",
                "6. 确保所有bbox坐标在图片范围内，x1和y1必须大于等于0，x2必须小于等于图片宽度，y2必须小于等于图片高度，且x2 > x1, y2 > y1",
                "7. 请严格参照以下上下文信息进行分析:"
                + "<context>"
                + get_context_text()
                + "</context>"
                + ", 不要生成超出这些上下文信息的组件名称和页面名称",
                "8. 如果图片中没有可交互元素，返回空的bboxes列表，但page_name和page_description仍然需要返回",
            ],
            telemetry=False,
            output_schema=AllBBoxes,
        )

    return _all_bbox_agent


@router.post("/auto_annotate")
async def api_auto_annotate(request: AutoAnnotateRequest):
    """自动标注API - 识别图片中所有可交互元素的bbox"""
    try:
        # 解码图片
        image_bytes = base64.b64decode(request.image_base64)

        # 获取agent
        agent = get_all_bbox_agent()

         # 调用AI识别
        from agno.run.agent import RunOutput

        response: RunOutput = agent.run(
            "请识别图片中所有可交互元素的边界框(bbox)坐标，包括按钮、图标、开关等所有可以点击或交互的元素。",
            images=[Image(content=image_bytes)],
            stream=False,
            detail="high",
        )

        # 解析响应
        if isinstance(response.content, BaseModel):
            result = response.content.model_dump(mode="json")
        elif isinstance(response.content, str):
            try:
                result = json.loads(response.content)
            except json.JSONDecodeError:
                logger.error(f"无法解析模型返回的JSON格式: {response.content[:200]}...")
                return {
                    "success": False,
                    "error": "模型返回格式不正确，请检查模型输出",
                }
        else:
            result = response.content

        # 检查result类型和内容
        if result is None:
            return {"success": False, "error": "模型返回结果为空"}

        if not isinstance(result, dict):
            return {
                "success": False,
                "error": f"模型返回格式不正确，期望字典类型，实际类型: {type(result)}",
            }

        if "page_name" not in result:
            return {"success": False, "error": "模型返回结果中缺少'page_name'字段"}

        if "page_description" not in result:
            return {"success": False, "error": "模型返回结果中缺少'page_description'字段"}

        if "bboxes" not in result:
            return {"success": False, "error": "模型返回结果中缺少'bboxes'字段"}

        page_name = result["page_name"]
        page_description = result["page_description"]
        bboxes = result["bboxes"]
        if not bboxes:
            return {
                "success": True,
                "page_name": page_name,
                "page_description": page_description,
                "bboxes": [],
                "message": "未识别到可交互元素",
            }

        # 转换为响应格式
        bbox_items = [
            BboxItem(
                x1=bbox["x1"],
                y1=bbox["y1"],
                x2=bbox["x2"],
                y2=bbox["y2"],
                component_name=bbox["component_name"],
            )
            for bbox in bboxes
        ]

        return {
            "success": True,
            "page_name": page_name,
            "page_description": page_description,
            "bboxes": [item.model_dump() for item in bbox_items],
            "message": f"成功识别到 {len(bbox_items)} 个可交互元素",
        }

    except Exception as e:
        logger.error(f"自动标注API错误: {e}", exc_info=True)
        return {"success": False, "error": str(e)}


@router.post("/save_annotation")
async def api_save_annotation(request: SaveAnnotationRequest):
    """保存标注API"""
    try:
        from config.settings import ENV

        async with get_db() as db:
            # 创建新的标注记录
            new_annotation = AnnotationBbox(
                image_data=request.image_base64,
                page_name=request.page_name,
                page_description=request.page_description or "",
                bboxes=[bbox.model_dump() for bbox in request.bboxes],
                image_width=request.image_width,
                image_height=request.image_height,
                notes=request.notes,
                environment=request.environment or ENV,  # 使用请求中的环境或当前环境
            )
            db.add(new_annotation)
            await db.flush()  # 获取ID
            await db.refresh(new_annotation)

            return {
                "success": True,
                "message": "标注保存成功",
                "id": new_annotation.id,
            }

    except Exception as e:
        logger.error(f"保存标注API错误: {e}", exc_info=True)
        return {"success": False, "error": str(e)}


@router.get("/list_annotations")
async def api_list_annotations(
    environment: str = None,
    page: int = 1,
    page_size: int = 20
):
    """获取标注记录列表（带分页）

    Args:
        environment: 可选的环境过滤参数 (dev/prod)，不传则返回所有环境的数据
        page: 页码，从1开始
        page_size: 每页数量
    """
    try:
        async with get_db() as db:
            # 构建基础查询
            from sqlalchemy import func

            # 查询总数
            count_query = select(func.count(AnnotationBbox.id))
            if environment:
                count_query = count_query.where(AnnotationBbox.environment == environment)
            count_result = await db.execute(count_query)
            total_count = count_result.scalar()

            # 查询数据
            query = select(AnnotationBbox)

            # 如果指定了环境，添加过滤条件
            if environment:
                query = query.where(AnnotationBbox.environment == environment)

            query = query.order_by(AnnotationBbox.created_at.desc())

            # 计算偏移量
            offset = (page - 1) * page_size
            query = query.offset(offset).limit(page_size)

            result = await db.execute(query)
            annotations = result.scalars().all()

            annotations_list = []
            for ann in annotations:
                # 确保bboxes是列表格式来计算数量
                bboxes_count = 0
                if ann.bboxes:
                    if isinstance(ann.bboxes, list):
                        bboxes_count = len(ann.bboxes)
                    elif isinstance(ann.bboxes, str):
                        try:
                            bboxes_list = json.loads(ann.bboxes)
                            bboxes_count = len(bboxes_list) if isinstance(bboxes_list, list) else 0
                        except json.JSONDecodeError:
                            bboxes_count = 0

                annotations_list.append({
                    "id": ann.id,
                    "page_name": ann.page_name,
                    "page_description": getattr(ann, 'page_description', None),
                    "bboxes_count": bboxes_count,
                    "environment": ann.environment,
                    "created_at": ann.created_at.isoformat() if ann.created_at else None,
                    "updated_at": ann.updated_at.isoformat() if ann.updated_at else None,
                })

            # 计算总页数
            total_pages = (total_count + page_size - 1) // page_size

            return {
                "success": True,
                "annotations": annotations_list,
                "pagination": {
                    "page": page,
                    "page_size": page_size,
                    "total_count": total_count,
                    "total_pages": total_pages,
                    "has_next": page < total_pages,
                    "has_prev": page > 1
                }
            }

    except Exception as e:
        logger.error(f"获取标注列表API错误: {e}", exc_info=True)
        return {"success": False, "error": str(e)}


@router.get("/get_annotation/{annotation_id}")
async def api_get_annotation(annotation_id: int):
    """获取指定ID的标注记录详情"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(AnnotationBbox).where(AnnotationBbox.id == annotation_id)
            )
            annotation = result.scalar_one_or_none()

            if not annotation:
                raise HTTPException(status_code=404, detail="标注记录不存在")

            # 确保bboxes是列表格式
            bboxes_data = annotation.bboxes
            logger.debug(f"从数据库读取的bboxes类型: {type(bboxes_data)}, 值: {bboxes_data}")
            
            if isinstance(bboxes_data, str):
                # 如果是字符串，尝试解析为JSON
                try:
                    bboxes_data = json.loads(bboxes_data)
                    logger.debug(f"成功解析JSON字符串，结果类型: {type(bboxes_data)}")
                except json.JSONDecodeError as e:
                    logger.warning(f"无法解析bboxes JSON: {bboxes_data}, 错误: {e}")
                    bboxes_data = []
            elif bboxes_data is None:
                logger.warning("bboxes为None，设置为空列表")
                bboxes_data = []
            elif not isinstance(bboxes_data, list):
                # 如果不是列表，尝试转换
                logger.warning(f"bboxes不是列表格式: {type(bboxes_data)}, 值: {bboxes_data}")
                # 尝试转换为列表
                try:
                    if hasattr(bboxes_data, '__iter__') and not isinstance(bboxes_data, (str, bytes)):
                        bboxes_data = list(bboxes_data)
                    else:
                        bboxes_data = []
                except Exception as e:
                    logger.error(f"无法转换bboxes为列表: {e}")
                    bboxes_data = []
            
            # 最终确保是列表
            if not isinstance(bboxes_data, list):
                logger.error(f"bboxes最终仍不是列表格式: {type(bboxes_data)}")
                bboxes_data = []
            
            logger.debug(f"返回的bboxes数量: {len(bboxes_data)}")

            return {
                "success": True,
                "annotation": {
                    "id": annotation.id,
                    "page_name": annotation.page_name,
                    "page_description": getattr(annotation, 'page_description', None),
                    "bboxes": bboxes_data,
                    "image_data": annotation.image_data,
                    "image_width": annotation.image_width,
                    "image_height": annotation.image_height,
                    "notes": annotation.notes,
                    "created_at": annotation.created_at.isoformat()
                    if annotation.created_at
                    else None,
                    "updated_at": annotation.updated_at.isoformat()
                    if annotation.updated_at
                    else None,
                },
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取标注详情API错误: {e}", exc_info=True)
        return {"success": False, "error": str(e)}


@router.put("/update_annotation/{annotation_id}")
async def api_update_annotation(annotation_id: int, request: UpdateAnnotationRequest):
    """更新指定ID的标注记录"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(AnnotationBbox).where(AnnotationBbox.id == annotation_id)
            )
            annotation = result.scalar_one_or_none()

            if not annotation:
                raise HTTPException(status_code=404, detail="标注记录不存在")

            # 更新字段
            if request.page_name is not None:
                annotation.page_name = request.page_name
            if request.page_description is not None:
                annotation.page_description = request.page_description
            if request.bboxes is not None:
                # 直接传递列表，让SQLAlchemy的JSON类型自动序列化
                bboxes_list = [bbox.model_dump() for bbox in request.bboxes]
                logger.debug(f"更新bboxes，数量: {len(bboxes_list)}, 类型: {type(bboxes_list)}")
                annotation.bboxes = bboxes_list
            if request.notes is not None:
                annotation.notes = request.notes

            await db.commit()
            await db.refresh(annotation)
            
            # 验证保存后的数据格式
            logger.debug(f"更新后bboxes类型: {type(annotation.bboxes)}, 值: {annotation.bboxes}")
            if isinstance(annotation.bboxes, str):
                logger.warning("警告：更新后bboxes仍然是字符串格式，可能存在序列化问题")

            return {
                "success": True,
                "message": "标注更新成功",
                "id": annotation.id,
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"更新标注API错误: {e}", exc_info=True)
        return {"success": False, "error": str(e)}


@router.delete("/delete_annotation/{annotation_id}")
async def api_delete_annotation(annotation_id: int):
    """删除指定ID的标注记录"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(AnnotationBbox).where(AnnotationBbox.id == annotation_id)
            )
            annotation = result.scalar_one_or_none()

            if not annotation:
                raise HTTPException(status_code=404, detail="标注记录不存在")

            await db.execute(delete(AnnotationBbox).where(AnnotationBbox.id == annotation_id))
            await db.commit()

            return {
                "success": True,
                "message": "标注记录删除成功",
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除标注API错误: {e}", exc_info=True)
        return {"success": False, "error": str(e)}


@router.get("/get_latest_annotation")
async def api_get_latest_annotation():
    """获取最新的标注记录"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(AnnotationBbox).order_by(AnnotationBbox.created_at.desc()).limit(1)
            )
            annotation = result.scalar_one_or_none()

            if annotation:
                # 确保bboxes是列表格式
                bboxes_data = annotation.bboxes
                if isinstance(bboxes_data, str):
                    try:
                        bboxes_data = json.loads(bboxes_data)
                    except json.JSONDecodeError:
                        logger.warning(f"无法解析bboxes JSON: {bboxes_data}")
                        bboxes_data = []
                elif bboxes_data is None:
                    bboxes_data = []
                elif not isinstance(bboxes_data, list):
                    logger.warning(f"bboxes不是列表格式: {type(bboxes_data)}")
                    bboxes_data = []
                
                return {
                    "success": True,
                    "annotation": {
                        "id": annotation.id,
                        "page_name": annotation.page_name,
                        "page_description": getattr(annotation, 'page_description', None),
                        "bboxes": bboxes_data,
                        "image_width": annotation.image_width,
                        "image_height": annotation.image_height,
                        "notes": annotation.notes,
                        "created_at": annotation.created_at.isoformat()
                        if annotation.created_at
                        else None,
                        "updated_at": annotation.updated_at.isoformat()
                        if annotation.updated_at
                        else None,
                    },
                }
            else:
                return {"success": True, "annotation": None}

    except Exception as e:
        logger.error(f"获取最新标注API错误: {e}", exc_info=True)
        return {"success": False, "error": str(e)}
