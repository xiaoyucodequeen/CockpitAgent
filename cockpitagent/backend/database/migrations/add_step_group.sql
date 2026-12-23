-- 添加 step_group 列到 test_case_steps 表
ALTER TABLE test_case_steps ADD COLUMN IF NOT EXISTS step_group INTEGER;

-- 添加索引
CREATE INDEX IF NOT EXISTS idx_test_case_steps_case_group ON test_case_steps(case_id, step_group);

-- 添加 sub_steps 列到 todo_list_steps 表
ALTER TABLE todo_list_steps ADD COLUMN IF NOT EXISTS sub_steps JSON;

-- 对于现有的历史数据，为每个步骤设置 step_group 为 step_order 的值
-- 这样可以保持兼容性，每个旧的步骤成为独立的组
UPDATE test_case_steps SET step_group = step_order WHERE step_group IS NULL;
