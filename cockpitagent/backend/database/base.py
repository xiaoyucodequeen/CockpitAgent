"""数据库基础配置

提供 SQLAlchemy 异步引擎、会话管理和基类
"""
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from config.settings import DATABASE_URL

# 将 postgresql:// 转换为 postgresql+asyncpg:// 供 SQLAlchemy 使用
if not DATABASE_URL:
    # 未配置数据库时（常见于测试/新环境），使用 sqlite 内存数据库保证模块可导入
    async_database_url = "sqlite+aiosqlite:///:memory:"
    engine_kwargs = {"echo": False}
elif DATABASE_URL.startswith("postgresql://"):
    async_database_url = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine_kwargs = {
        "echo": False,
        "pool_size": 10,
        "max_overflow": 20,
        "pool_pre_ping": True,
        "pool_recycle": 3600,
    }
elif DATABASE_URL.startswith("sqlite"):
    async_database_url = DATABASE_URL
    engine_kwargs = {"echo": False}
else:
    async_database_url = DATABASE_URL
    engine_kwargs = {
        "echo": False,
        "pool_size": 10,
        "max_overflow": 20,
        "pool_pre_ping": True,
        "pool_recycle": 3600,
    }

# 创建异步引擎
engine = create_async_engine(async_database_url, **engine_kwargs)

# 创建异步会话工厂
async_session = async_sessionmaker(
    engine,
    expire_on_commit=False,  # 提交后不使对象过期，便于后续访问
    autocommit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    """所有 ORM 模型的基类"""
    pass


@asynccontextmanager
async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """获取数据库会话的上下文管理器

    用法:
        async with get_db() as db:
            result = await db.execute(select(User))
            users = result.scalars().all()

    Yields:
        AsyncSession: SQLAlchemy 异步会话
    """
    async with async_session() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_database():
    """初始化数据库（创建所有表）

    注意：生产环境建议使用 Alembic 进行迁移管理
    """
    async with engine.begin() as conn:
        # 导入所有模型以确保它们被注册到 Base.metadata
        from database.models import (
            knowledge,
            screen_bbox,
            annotation,
            settings,
            can_config,
            bus_protocol,
            todo_list,
            llm_test,
            teaching_task,
            pressure_test,
            random_test,
            robot_lock,
            prompt_template,
        )

        # 创建所有表
        await conn.run_sync(Base.metadata.create_all)

        # 迁移：添加 page_name 列到 annotation_bbox 表（如果不存在）
        from sqlalchemy import text
        check_query = text("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'annotation_bbox'
            AND column_name = 'page_name'
        """)
        result = await conn.execute(check_query)
        column_exists = result.fetchone() is not None

        if not column_exists:
            alter_query = text("""
                ALTER TABLE annotation_bbox
                ADD COLUMN page_name VARCHAR(200) NOT NULL DEFAULT '未命名页面'
            """)
            await conn.execute(alter_query)
            print("[OK] 成功添加 page_name 列到 annotation_bbox 表")

        # 迁移：添加 environment 列到 annotation_bbox 表（如果不存在）
        check_env_query = text("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'annotation_bbox'
            AND column_name = 'environment'
        """)
        result = await conn.execute(check_env_query)
        env_column_exists = result.fetchone() is not None

        if not env_column_exists:
            alter_env_query = text("""
                ALTER TABLE annotation_bbox
                ADD COLUMN environment VARCHAR(20) NOT NULL DEFAULT 'prod'
            """)
            await conn.execute(alter_env_query)
            print("[OK] 成功添加 environment 列到 annotation_bbox 表")

        # 迁移：添加或更新 page_description 列到 annotation_bbox 表
        check_desc_query = text("""
            SELECT column_name, character_maximum_length
            FROM information_schema.columns
            WHERE table_name = 'annotation_bbox'
            AND column_name = 'page_description'
        """)
        result = await conn.execute(check_desc_query)
        desc_info = result.fetchone()

        if desc_info is None:
            # 列不存在，添加新列
            alter_desc_query = text("""
                ALTER TABLE annotation_bbox
                ADD COLUMN page_description VARCHAR(200)
            """)
            await conn.execute(alter_desc_query)
            print("[OK] 成功添加 page_description 列到 annotation_bbox 表")
        elif desc_info[1] < 200:
            # 列存在但长度不足，修改长度
            alter_desc_query = text("""
                ALTER TABLE annotation_bbox
                ALTER COLUMN page_description TYPE VARCHAR(200)
            """)
            await conn.execute(alter_desc_query)
            print(f"[OK] 成功将 page_description 列长度从 {desc_info[1]} 更新为 200")

        # 迁移：添加 sub_steps 列到 todo_list_steps 表（如果不存在）
        check_sub_steps_query = text("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'todo_list_steps'
            AND column_name = 'sub_steps'
        """)
        result = await conn.execute(check_sub_steps_query)
        sub_steps_column_exists = result.fetchone() is not None

        if not sub_steps_column_exists:
            alter_sub_steps_query = text("""
                ALTER TABLE todo_list_steps
                ADD COLUMN sub_steps JSON
            """)
            await conn.execute(alter_sub_steps_query)
            print("[OK] 成功添加 sub_steps 列到 todo_list_steps 表")

        # 迁移：添加 check_black_screen_each_step 列到 test_settings 表（如果不存在）
        check_black_screen_query = text("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'test_settings'
            AND column_name = 'check_black_screen_each_step'
        """)
        result = await conn.execute(check_black_screen_query)
        black_screen_column_exists = result.fetchone() is not None

        if not black_screen_column_exists:
            alter_black_screen_query = text("""
                ALTER TABLE test_settings
                ADD COLUMN check_black_screen_each_step BOOLEAN NOT NULL DEFAULT FALSE
            """)
            await conn.execute(alter_black_screen_query)
            print("[OK] Successfully added check_black_screen_each_step column to test_settings table")

        # 迁移：添加新列到 random_test_tasks 表（支持随机压力测试任务管理）
        # 需要添加的列：name, description, last_execution_steps, last_execution_at, total_executions
        random_test_columns = [
            ('name', 'VARCHAR(255) NOT NULL DEFAULT \'未命名任务\''),
            ('description', 'TEXT'),
            ('last_execution_steps', 'TEXT'),
            ('last_execution_at', 'TIMESTAMP WITHOUT TIME ZONE'),
            ('total_executions', 'INTEGER NOT NULL DEFAULT 0')
        ]

        for column_name, column_definition in random_test_columns:
            check_column_query = text("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_name = 'random_test_tasks'
                AND column_name = :column_name
            """)
            result = await conn.execute(check_column_query, {"column_name": column_name})
            column_exists = result.fetchone() is not None

            if not column_exists:
                alter_column_query = text(f"""
                    ALTER TABLE random_test_tasks
                    ADD COLUMN {column_name} {column_definition}
                """)
                await conn.execute(alter_column_query)
                print(f"[OK] 成功添加 {column_name} 列到 random_test_tasks 表")

        # 更新 status 列的默认值从 'pending' 改为 'saved'
        # 并确保已有记录的 name 列不为空
        check_random_default_query = text("""
            SELECT column_default
            FROM information_schema.columns
            WHERE table_name = 'random_test_tasks'
            AND column_name = 'status'
        """)
        result = await conn.execute(check_random_default_query)
        status_default = result.fetchone()

        # 如果 status 列默认值是 'pending'::varchar 或 'pending'，需要更新为 'saved'
        if status_default and ('pending' in str(status_default[0]).lower()):
            alter_status_default_query = text("""
                ALTER TABLE random_test_tasks
                ALTER COLUMN status SET DEFAULT 'saved'
            """)
            await conn.execute(alter_status_default_query)
            print("[OK] 成功将 random_test_tasks.status 列默认值更新为 'saved'")

            # 为已有记录生成名称（使用子查询方式）
            # 先为每条记录分配一个临时序号
            update_names_query = text("""
                WITH numbered_records AS (
                    SELECT
                        task_id,
                        CASE
                            WHEN mode = 'duration' THEN '随机测试-时长模式-' || duration || '分钟-'
                            ELSE '随机测试-步数模式-' || steps || '步-'
                        END as name_prefix,
                        ROW_NUMBER() OVER (ORDER BY created_at) as row_num
                    FROM random_test_tasks
                    WHERE name = '未命名任务' OR name IS NULL OR name = ''
                )
                UPDATE random_test_tasks r
                SET name = nr.name_prefix || LPAD(nr.row_num::TEXT, 3, '0')
                FROM numbered_records nr
                WHERE r.task_id = nr.task_id
            """)
            result = await conn.execute(update_names_query)
            print(f"[OK] 成功更新 {result.rowcount} 条 random_test_tasks 记录的名称")

        # 迁移：添加复现状态相关列到 random_test_tasks 表
        replay_columns = [
            ('replay_status', 'VARCHAR(50)'),
            ('replay_current_step', 'INTEGER'),
            ('replay_total_steps', 'INTEGER')
        ]

        for column_name, column_definition in replay_columns:
            check_column_query = text("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_name = 'random_test_tasks'
                AND column_name = :column_name
            """)
            result = await conn.execute(check_column_query, {"column_name": column_name})
            column_exists = result.fetchone() is not None

            if not column_exists:
                alter_column_query = text(f"""
                    ALTER TABLE random_test_tasks
                    ADD COLUMN {column_name} {column_definition}
                """)
                await conn.execute(alter_column_query)
                print(f"[OK] 成功添加 {column_name} 列到 random_test_tasks 表")

        # 迁移：创建 chat_sessions 表（如果不存在）
        check_chat_sessions = text("""
            SELECT table_name FROM information_schema.tables
            WHERE table_name = 'chat_sessions'
        """)
        result = await conn.execute(check_chat_sessions)
        if result.fetchone() is None:
            await conn.execute(text("""
                CREATE TABLE chat_sessions (
                    id SERIAL PRIMARY KEY,
                    session_id VARCHAR(255) UNIQUE NOT NULL,
                    title VARCHAR(255) NOT NULL DEFAULT '新会话',
                    status VARCHAR(50) NOT NULL DEFAULT 'active',
                    test_session_id VARCHAR(255),
                    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
                    updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW()
                )
            """))
            print("[OK] 成功创建 chat_sessions 表")

        # 迁移：为 knowledge 相关表添加 device_id 列（设备隔离）
        knowledge_tables = ['knowledge_pages', 'knowledge_elements', 'knowledge_transitions']
        for table_name in knowledge_tables:
            check_device_id = text(f"""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_name = '{table_name}'
                AND column_name = 'device_id'
            """)
            result = await conn.execute(check_device_id)
            if result.fetchone() is None:
                alter_query = text(f"""
                    ALTER TABLE {table_name}
                    ADD COLUMN device_id VARCHAR(255) NOT NULL DEFAULT 'default'
                """)
                await conn.execute(alter_query)
                # 添加索引
                index_name = f"idx_{table_name}_device_id"
                create_index = text(f"""
                    CREATE INDEX IF NOT EXISTS {index_name}
                    ON {table_name}(device_id)
                """)
                await conn.execute(create_index)
                print(f"[OK] 成功添加 device_id 列到 {table_name} 表")

        # 迁移：创建 knowledge_devices 表（如果不存在）
        check_knowledge_devices = text("""
            SELECT table_name FROM information_schema.tables
            WHERE table_name = 'knowledge_devices'
        """)
        result = await conn.execute(check_knowledge_devices)
        if result.fetchone() is None:
            await conn.execute(text("""
                CREATE TABLE knowledge_devices (
                    id SERIAL PRIMARY KEY,
                    device_id VARCHAR(255) UNIQUE NOT NULL,
                    device_name VARCHAR(255) NOT NULL,
                    description TEXT,
                    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
                    updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW()
                )
            """))
            await conn.execute(text("""
                CREATE INDEX idx_knowledge_devices_device_id ON knowledge_devices(device_id)
            """))
            print("[OK] 成功创建 knowledge_devices 表")
            # 插入默认设备
            await conn.execute(text("""
                INSERT INTO knowledge_devices (device_id, device_name, description)
                VALUES ('default', '默认设备', '系统升级前的默认设备')
                ON CONFLICT (device_id) DO NOTHING
            """))
        else:
            await conn.execute(text("""
                INSERT INTO knowledge_devices (device_id, device_name, description)
                VALUES ('default', '默认设备', '系统升级前的默认设备')
                ON CONFLICT (device_id) DO NOTHING
            """))

        # 迁移：修复 knowledge_pages 唯一约束（page_id → page_id + device_id 联合唯一）
        # 先检查联合唯一约束是否已存在
        check_uq = text("""
            SELECT constraint_name
            FROM information_schema.table_constraints
            WHERE table_name = 'knowledge_pages'
            AND constraint_type = 'UNIQUE'
            AND constraint_name = 'uq_knowledge_pages_page_device'
        """)
        result = await conn.execute(check_uq)
        if result.fetchone() is None:
            # 删除旧的 page_id 单独 unique 约束（名称可能不同）
            old_uq = text("""
                SELECT constraint_name
                FROM information_schema.table_constraints
                WHERE table_name = 'knowledge_pages'
                AND constraint_type = 'UNIQUE'
                AND constraint_name != 'uq_knowledge_pages_page_device'
            """)
            result = await conn.execute(old_uq)
            for row in result.fetchall():
                try:
                    await conn.execute(text(f"ALTER TABLE knowledge_pages DROP CONSTRAINT IF EXISTS {row[0]}"))
                    print(f"[OK] 删除旧约束 {row[0]}")
                except Exception:
                    pass
            # 创建联合唯一约束
            try:
                await conn.execute(text("""
                    ALTER TABLE knowledge_pages
                    ADD CONSTRAINT uq_knowledge_pages_page_device
                    UNIQUE (page_id, device_id)
                """))
                print("[OK] 创建 knowledge_pages (page_id, device_id) 联合唯一约束")
            except Exception:
                pass  # 可能已存在同名约束

        # 迁移：创建 chat_messages 表（如果不存在）
        check_chat_messages = text("""
            SELECT table_name FROM information_schema.tables
            WHERE table_name = 'chat_messages'
        """)
        result = await conn.execute(check_chat_messages)
        if result.fetchone() is None:
            await conn.execute(text("""
                CREATE TABLE chat_messages (
                    id SERIAL PRIMARY KEY,
                    message_id VARCHAR(255) UNIQUE NOT NULL,
                    session_id VARCHAR(255) NOT NULL,
                    role VARCHAR(50) NOT NULL,
                    content TEXT NOT NULL,
                    message_type VARCHAR(50) NOT NULL DEFAULT 'text',
                    msg_metadata JSON,
                    test_session_id VARCHAR(255),
                    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW()
                )
            """))
            # 添加外键约束
            await conn.execute(text("""
                ALTER TABLE chat_messages
                ADD CONSTRAINT fk_chat_messages_session
                FOREIGN KEY (session_id) REFERENCES chat_sessions(session_id) ON DELETE CASCADE
            """))
            # 添加索引
            await conn.execute(text("""
                CREATE INDEX idx_chat_messages_session_id ON chat_messages(session_id)
            """))
            await conn.execute(text("""
                CREATE INDEX idx_chat_messages_created_at ON chat_messages(created_at)
            """))
            print("[OK] 成功创建 chat_messages 表")

        # 迁移：为 knowledge_pages 添加 screenshot_path 列
        check_screenshot = text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'knowledge_pages' AND column_name = 'screenshot_path'
        """)
        result = await conn.execute(check_screenshot)
        if result.fetchone() is None:
            await conn.execute(text("""
                ALTER TABLE knowledge_pages ADD COLUMN screenshot_path VARCHAR(500)
            """))
            print("[OK] 成功添加 screenshot_path 列到 knowledge_pages 表")

        # 迁移：为 knowledge_transitions 添加 source_page_id 列
        check_source = text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'knowledge_transitions' AND column_name = 'source_page_id'
        """)
        result = await conn.execute(check_source)
        if result.fetchone() is None:
            await conn.execute(text("""
                ALTER TABLE knowledge_transitions ADD COLUMN source_page_id VARCHAR(255) NOT NULL DEFAULT ''
            """))
            print("[OK] 成功添加 source_page_id 列到 knowledge_transitions 表")

        # 迁移：为 knowledge_transitions 添加设备隔离的联合唯一约束
        check_uq_trans = text("""
            SELECT constraint_name FROM information_schema.table_constraints
            WHERE table_name = 'knowledge_transitions'
            AND constraint_type = 'UNIQUE'
            AND constraint_name = 'uq_knowledge_transitions_device_src_tgt_elem'
        """)
        result = await conn.execute(check_uq_trans)
        if result.fetchone() is None:
            try:
                await conn.execute(text("""
                    ALTER TABLE knowledge_transitions
                    ADD CONSTRAINT uq_knowledge_transitions_device_src_tgt_elem
                    UNIQUE (device_id, source_page_id, target_page_id, trigger_element_id)
                """))
                print("[OK] 成功创建 knowledge_transitions 联合唯一约束")
            except Exception:
                pass  # 可能因旧数据冲突而失败，忽略

        # 迁移：创建 knowledge_page_screenshots 表（如果不存在）
        check_kps = text("""
            SELECT table_name FROM information_schema.tables
            WHERE table_name = 'knowledge_page_screenshots'
        """)
        result = await conn.execute(check_kps)
        if result.fetchone() is None:
            await conn.execute(text("""
                CREATE TABLE knowledge_page_screenshots (
                    id SERIAL PRIMARY KEY,
                    device_id VARCHAR(100) NOT NULL DEFAULT 'default',
                    page_id VARCHAR(100) NOT NULL,
                    image_hash VARCHAR(64) NOT NULL,
                    screenshot_bytes BYTEA NOT NULL,
                    phash BIGINT NOT NULL,
                    dhash TEXT NOT NULL,
                    orb_descriptor BYTEA,
                    tags TEXT,
                    is_reference BOOLEAN NOT NULL DEFAULT FALSE,
                    source VARCHAR(50),
                    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
                    CONSTRAINT uq_kps_page_image UNIQUE (device_id, page_id, image_hash)
                )
            """))
            await conn.execute(text("""
                CREATE INDEX idx_knowledge_page_screenshots_device_id ON knowledge_page_screenshots(device_id)
            """))
            await conn.execute(text("""
                CREATE INDEX idx_knowledge_page_screenshots_page_id ON knowledge_page_screenshots(page_id)
            """))
            await conn.execute(text("""
                CREATE INDEX idx_knowledge_page_screenshots_phash ON knowledge_page_screenshots(phash)
            """))
            await conn.execute(text("""
                CREATE INDEX idx_knowledge_page_screenshots_dhash ON knowledge_page_screenshots(dhash)
            """))
            print("[OK] 成功创建 knowledge_page_screenshots 表")

        # 迁移：dhash 列从 BIGINT 扩为 TEXT（原 256-bit dhash 超出 int64 范围）
        check_dhash_type = text("""
            SELECT data_type
            FROM information_schema.columns
            WHERE table_name = 'knowledge_page_screenshots' AND column_name = 'dhash'
        """)
        result = await conn.execute(check_dhash_type)
        dhash_type_row = result.fetchone()
        if dhash_type_row and dhash_type_row[0].lower() in ('bigint', 'integer'):
            await conn.execute(text("""
                ALTER TABLE knowledge_page_screenshots
                ALTER COLUMN dhash TYPE TEXT USING dhash::TEXT
            """))
            print("[OK] 已将 knowledge_page_screenshots.dhash 列类型从 BIGINT 改为 TEXT")

        # 迁移：为 knowledge_page_screenshots 添加 is_reference 列（如果不存在）
        check_is_ref = text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'knowledge_page_screenshots' AND column_name = 'is_reference'
        """)
        result = await conn.execute(check_is_ref)
        if result.fetchone() is None:
            await conn.execute(text("""
                ALTER TABLE knowledge_page_screenshots ADD COLUMN is_reference BOOLEAN NOT NULL DEFAULT FALSE
            """))
            print("[OK] 成功添加 is_reference 列到 knowledge_page_screenshots 表")

        # 迁移：为 knowledge_page_screenshots 添加 source 列（如果不存在）
        check_source = text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'knowledge_page_screenshots' AND column_name = 'source'
        """)
        result = await conn.execute(check_source)
        if result.fetchone() is None:
            await conn.execute(text("""
                ALTER TABLE knowledge_page_screenshots ADD COLUMN source VARCHAR(50)
            """))
            print("[OK] 成功添加 source 列到 knowledge_page_screenshots 表")

        # 迁移：为 knowledge_page_screenshots 添加 tags 列（如果不存在）
        check_tags = text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'knowledge_page_screenshots' AND column_name = 'tags'
        """)
        result = await conn.execute(check_tags)
        if result.fetchone() is None:
            await conn.execute(text("""
                ALTER TABLE knowledge_page_screenshots ADD COLUMN tags TEXT
            """))
            print("[OK] 成功添加 tags 列到 knowledge_page_screenshots 表")

        # 迁移：为 knowledge_page_screenshots 添加 orb_descriptor 列（如果不存在）
        check_orb = text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'knowledge_page_screenshots' AND column_name = 'orb_descriptor'
        """)
        result = await conn.execute(check_orb)
        if result.fetchone() is None:
            await conn.execute(text("""
                ALTER TABLE knowledge_page_screenshots ADD COLUMN orb_descriptor BYTEA
            """))
            print("[OK] 成功添加 orb_descriptor 列到 knowledge_page_screenshots 表")

        # 迁移：为 knowledge_page_screenshots 添加 image_hash 列（如果不存在）
        check_image_hash = text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'knowledge_page_screenshots' AND column_name = 'image_hash'
        """)
        result = await conn.execute(check_image_hash)
        if result.fetchone() is None:
            await conn.execute(text("""
                ALTER TABLE knowledge_page_screenshots ADD COLUMN image_hash VARCHAR(64) NOT NULL DEFAULT ''
            """))
            print("[OK] 成功添加 image_hash 列到 knowledge_page_screenshots 表")

        # 迁移：确保 knowledge_page_screenshots 联合唯一约束存在
        check_uq_kps = text("""
            SELECT constraint_name FROM information_schema.table_constraints
            WHERE table_name = 'knowledge_page_screenshots'
            AND constraint_type = 'UNIQUE'
            AND constraint_name = 'uq_kps_page_image'
        """)
        result = await conn.execute(check_uq_kps)
        if result.fetchone() is None:
            try:
                await conn.execute(text("""
                    ALTER TABLE knowledge_page_screenshots
                    ADD CONSTRAINT uq_kps_page_image
                    UNIQUE (device_id, page_id, image_hash)
                """))
                print("[OK] 成功创建 knowledge_page_screenshots 联合唯一约束")
            except Exception:
                pass  # 可能已存在或数据冲突

        # 迁移：为 knowledge_page_screenshots 添加 phash/dhash 索引（如果不存在）
        for col in ('phash', 'dhash'):
            check_idx = text(f"""
                SELECT indexname FROM pg_indexes
                WHERE tablename = 'knowledge_page_screenshots' AND indexname = 'idx_knowledge_page_screenshots_{col}'
            """)
            result = await conn.execute(check_idx)
            if result.fetchone() is None:
                await conn.execute(text(f"""
                    CREATE INDEX idx_knowledge_page_screenshots_{col}
                    ON knowledge_page_screenshots({col})
                """))
                print(f"[OK] 成功创建 knowledge_page_screenshots {col} 索引")




async def close_database():
    """关闭数据库连接"""
    await engine.dispose()
