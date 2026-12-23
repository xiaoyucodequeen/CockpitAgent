"""添加 page_name 列到 annotation_bbox 表

运行方式：
    python -m database.migrations.add_page_name_to_annotation
"""
import asyncio
from sqlalchemy import text
from database.base import engine


async def add_page_name_column():
    """添加 page_name 列到 annotation_bbox 表"""
    async with engine.begin() as conn:
        # 检查列是否已存在
        check_query = text("""
            SELECT column_name 
            FROM information_schema.columns 
            WHERE table_name = 'annotation_bbox' 
            AND column_name = 'page_name'
        """)
        result = await conn.execute(check_query)
        column_exists = result.fetchone() is not None

        if not column_exists:
            # 添加 page_name 列
            alter_query = text("""
                ALTER TABLE annotation_bbox 
                ADD COLUMN page_name VARCHAR(200) NOT NULL DEFAULT '未命名页面'
            """)
            await conn.execute(alter_query)
            print("✓ 成功添加 page_name 列到 annotation_bbox 表")
            
            # 如果表中有数据，可以更新默认值（可选）
            # update_query = text("""
            #     UPDATE annotation_bbox 
            #     SET page_name = '未命名页面' 
            #     WHERE page_name IS NULL
            # """)
            # await conn.execute(update_query)
        else:
            print("ℹ page_name 列已存在，跳过迁移")


if __name__ == "__main__":
    asyncio.run(add_page_name_column())
