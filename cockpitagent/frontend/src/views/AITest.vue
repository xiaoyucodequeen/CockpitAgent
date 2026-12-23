<template>
  <div class="aitest-container">
    <PageHeader title="AI测试" :icon="ListIcon">
      <!-- 禁用frame接收，因为AITest页面使用CameraView组件来显示摄像头画面 -->
      <ConnectionStatus :emitFrame="false" />
    </PageHeader>

    <div class="content-layout" ref="contentLayout">
      <!-- 左侧：摄像头画面 -->
      <div class="left-panel" :style="{ width: leftPanelWidth + 'px' }" ref="leftPanel">
        <CameraView />
      </div>

      <!-- 可拖动分隔条 -->
      <div 
        class="resizer" 
        @mousedown="handleResizeStart"
        @touchstart="handleResizeStart"
      ></div>

      <!-- 右侧：AI 对话 -->
      <div class="right-panel" :style="{ width: rightPanelWidth + 'px' }" ref="rightPanel">
        <div class="chat-header">
          <ChatSessionSelector
            :sessions="chatSessions"
            :current-session-id="currentChatSessionId"
            @select="handleSwitchSession"
            @create="handleCreateSession"
            @delete="handleDeleteSession"
            @rename="handleRenameSession"
          />
        </div>

        <!-- 实验配置面板 -->
        <div class="experiment-config">
          <div class="config-header" @click="toggleExperimentConfig">
            <span class="config-title">实验配置</span>
            <span class="config-toggle">{{ showExperimentConfig ? '▼' : '▶' }}</span>
          </div>
          <div v-if="showExperimentConfig" class="config-body">
            <div class="config-row">
              <label class="config-label">运行模式:</label>
              <el-radio-group v-model="experimentConfig.runMode" size="small">
                <el-radio-button label="normal">普通 AI 任务</el-radio-button>
                <el-radio-button label="uog-capture">UOG 单步采集</el-radio-button>
              </el-radio-group>
            </div>
            <div class="config-row" v-if="!isUogCaptureMode">
              <label class="config-label">基线:</label>
              <select v-model="experimentConfig.baseline" class="config-select">
                <option value="B4">Our System / Full</option>
                <option value="B1">LLM-only</option>
                <option value="B-AppAgent">B-AppAgent (外部基线)</option>
                <option value="B-Robo">B-Robo (RoboTest CV+PoP, 仅探索)</option>
              </select>
            </div>
            <div class="config-row" v-if="isUogCaptureMode || (!isRoboTestSelected && !isAppAgentSelected)">
              <label class="config-label">驱动模型:</label>
              <select
                v-model="experimentConfig.modelSize"
                class="config-select"
                :disabled="loading || isFormalFixedModel"
              >
                <template v-if="isUogCaptureMode">
                  <option value="quantized">UI-TARS-7B-AWQ</option>
                  <option value="doubao">在线豆包模型</option>
                  <option value="distilled-c">蒸馏2B模型</option>
                  <option value="uitars-2b-click-done">UITARS-2B-click-done</option>
                </template>
                <option v-else-if="experimentConfig.baseline === 'B1'" value="doubao">在线豆包模型</option>
                <template v-else-if="experimentConfig.baseline === 'B4'">
                  <option value="doubao-distilled-2b">蒸馏2B + 豆包</option>
                  <option value="quantized-distilled-2b">蒸馏2B + 7B-AWQ</option>
                </template>
              </select>
            </div>
            <div class="config-row" v-if="!isUogCaptureMode && isRoboTestSelected">
              <div class="config-hint">
                B-Robo 是 RoboTest 复现的探索基线（无 LLM/UOG/Safety）。
                输入的 prompt 仅作 trial 标签，不影响探索行为。
              </div>
            </div>
            <div class="config-row" v-if="!isUogCaptureMode && isAppAgentSelected">
              <label class="config-label">AppAgent 模式:</label>
              <select v-model="experimentConfig.appAgentMode" class="config-select">
                <option value="atomic">任务执行（只读冻结文档）</option>
                <option value="exploration">探索建档（写入 auto_docs）</option>
              </select>
              <div class="config-hint">
                仅使用外部相机观察和机械臂点击；不接入 UOG、PSE、文本输入或滑动。
              </div>
            </div>
            <div
              class="config-row"
              v-if="!isUogCaptureMode && isAppAgentSelected && experimentConfig.appAgentMode === 'atomic'"
            >
              <label class="config-label">AppAgent 文档:</label>
              <select v-model="experimentConfig.appAgentDocSource" class="config-select">
                <option value="auto_docs">原生探索文档（auto_docs）</option>
                <option value="uog_replay_docs">UOG 静态回放文档</option>
              </select>
            </div>
            <div class="config-row" v-if="!isUogCaptureMode && isFormalProfile">
              <label class="config-label">固定配置:</label>
              <div class="config-hint">{{ formalProfileText }}</div>
            </div>
            <div class="config-row" v-if="!isUogCaptureMode">
              <label class="config-label">实验编号:</label>
              <input
                v-model.trim="experimentConfig.taskId"
                class="config-select"
                placeholder="可选，如 T01；留空时按任务文本匹配"
              />
            </div>
            <div class="config-row" v-if="!isUogCaptureMode">
              <label class="config-label">重复序号:</label>
              <input v-model.number="experimentConfig.repeatIndex" type="number" min="1" class="config-select" />
              <label class="config-label">超时(秒):</label>
              <input v-model.number="experimentConfig.timeoutSeconds" type="number" min="0" class="config-select" />
            </div>
            <div class="config-row" v-if="isUogCaptureMode">
              <label class="config-label">安全校验:</label>
              <el-switch v-model="experimentConfig.enableSafety" />
            </div>
            <div class="config-row" v-if="isUogCaptureMode">
              <label class="config-label">执行模式:</label>
              <el-radio-group v-model="experimentConfig.executionMode" size="small">
                <el-radio-button label="physical">物理</el-radio-button>
                <el-radio-button label="oracle">Oracle（调试）</el-radio-button>
              </el-radio-group>
            </div>
            <div class="config-row" v-if="experimentConfig.executionMode === 'physical'">
              <label class="config-label">噪声等级:</label>
              <el-slider v-model="experimentConfig.noiseLevelMm" :max="3" :step="1" show-stops />
              <span class="config-value">{{ experimentConfig.noiseLevelMm }}mm</span>
            </div>
            <div class="config-row" v-if="isUogCaptureMode">
              <div class="config-hint">
                系统只调用一次点击模型、执行一次点击。点击前后由 CV-PSE
                识别，只有你确认后才写入 UOG。
              </div>
            </div>
          </div>
        </div>

        <div class="chat-body">
          <div class="chat-messages" ref="chatMessages">
            <div
              v-for="msg in messages"
              :key="msg.id"
              class="chat-message"
              :class="msg.role"
            >
              <div class="chat-bubble">
                <div class="chat-role">
                  {{ msg.role === 'user' ? '我' : 'AI' }}
                </div>
                <div class="chat-content">
                  <template v-if="msg.isAudio">
                    <span class="audio-duration">{{ msg.audioDuration }}"</span>
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                      <path d="M2 10v4a2 2 0 0 0 2 2h3l4 4V4L7 8H4a2 2 0 0 0-2 2z"/>
                      <path d="M15.54 8.46a5 5 0 0 1 0 7.07"/>
                      <path d="M19.07 4.93a10 10 0 0 1 0 14.14"/>
                    </svg>
                  </template>
                  <template v-else>{{ msg.content }}</template>
                </div>
                <!-- 执行计划展示区域（小字体） -->
                <div v-if="msg.todoSession" class="todo-status">
                  <div class="todo-header">
                    <span class="todo-title">执行计划</span>
                    <span class="todo-progress">{{ getTodoProgress(msg.todoSession) }}</span>
                  </div>
                  <div class="todo-steps-mini">
                    <div
                      v-for="step in msg.todoSession.steps"
                      :key="step.step_id"
                      :class="['todo-step-mini', `status-${step.status}`]"
                      :title="step.description"
                    >
                      <span class="step-number">{{ step.step_order }}</span>
                      <span class="step-desc">{{ truncateText(step.description, 30) }}</span>
                      <span class="step-status">{{ getStepStatusIcon(step.status) }}</span>
                      <!-- 显示子步骤进度 -->
                      <div v-if="step.sub_steps && step.sub_steps.length > 0" class="sub-steps-progress">
                        <div
                          v-for="(subStep, idx) in step.sub_steps"
                          :key="idx"
                          :class="['sub-step-item', `status-${subStep.status || 'pending'}`]"
                          :title="subStep.description"
                        >
                          <span class="sub-step-dot"></span>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- LLM 测试进度时间线 -->
                <div v-if="msg.llmTestProgress && msg.llmTestProgress.length > 0" class="llm-test-progress">
                  <div class="llm-test-header">
                    <span class="llm-test-title">执行进度</span>
                    <span class="llm-test-status" :class="`status-${msg.llmTestStatus}`">
                      {{ getLLMTestStatusText(msg.llmTestStatus) }}
                    </span>
                  </div>
                  <div class="llm-test-timeline">
                    <div
                      v-for="progress in msg.llmTestProgress"
                      :key="progress.stageKey"
                      :class="['timeline-item', `stage-${progress.stage}`]"
                    >
                      <div class="timeline-marker"></div>
                      <div class="timeline-content">
                        <div class="timeline-step">步骤 {{ progress.stepNumber }} - {{ getStageLabel(progress.stage) }}</div>
                        <div v-if="progress.stage === 'thinking'" class="timeline-text">
                          🤔 正在分析屏幕并决策...
                        </div>
                        <!-- 键盘输入：正在思考 -->
                        <div v-else-if="progress.stage.startsWith('keyboard_thinking_')" class="timeline-text">
                          🤔 {{ progress.content || '正在分析屏幕并决策键盘操作...' }}
                        </div>
                        <div v-else-if="progress.stage === 'parsed'" class="timeline-text">
                          <div v-if="progress.thought" class="timeline-thought">💭 {{ progress.thought }}</div>
                          <div v-else class="timeline-thought">💭 {{ progress.content || '思考中...' }}</div>
                          <div v-if="progress.action" class="timeline-action">🎯 {{ progress.action }}</div>
                          <div v-if="progress.actionType" class="timeline-action-type">
                            动作类型: {{ progress.actionType }}
                          </div>
                        </div>
                        <!-- 键盘输入：已解析 -->
                        <div v-else-if="progress.stage.startsWith('keyboard_parsed_')" class="timeline-text">
                          <div v-if="progress.thought" class="timeline-thought">💭 {{ progress.thought }}</div>
                          <div v-else class="timeline-thought">💭 {{ progress.content || '思考中...' }}</div>
                          <div v-if="progress.action" class="timeline-action">🎯 {{ progress.action }}</div>
                          <div v-if="progress.actionType" class="timeline-action-type">
                            动作类型: {{ progress.actionType }}
                          </div>
                        </div>
                        <div v-else-if="progress.stage === 'executing'" class="timeline-text">
                          ⏳ 正在执行...
                        </div>
                        <!-- 键盘输入：正在执行 -->
                        <div v-else-if="progress.stage.startsWith('keyboard_executing_')" class="timeline-text">
                          ⏳ {{ progress.content || '正在执行键盘操作...' }}
                        </div>
                        <div v-else-if="progress.stage === 'executed'" class="timeline-text">
                          {{ progress.content }}
                        </div>
                        <!-- 键盘输入：执行完成 -->
                        <div v-else-if="progress.stage.startsWith('keyboard_executed_')" class="timeline-text">
                          {{ progress.content }}
                        </div>
                        <div v-else-if="progress.stage === 'completed'" class="timeline-text completed">
                          ✅ {{ progress.content }}
                          <div
                            v-if="progress.distillationCandidateId"
                            class="trajectory-collector"
                          >
                            <div class="trajectory-title">Click+Wait+Done 真实轨迹候选</div>
                            <template v-if="getRealTrajectoryCandidate(progress.distillationCandidateId)?.loading">
                              <div class="trajectory-status">正在加载轨迹预览...</div>
                            </template>
                            <template v-else-if="getRealTrajectoryCandidate(progress.distillationCandidateId)?.error">
                              <div class="trajectory-status error">
                                {{ getRealTrajectoryCandidate(progress.distillationCandidateId).error }}
                              </div>
                            </template>
                            <template v-else-if="getRealTrajectoryCandidate(progress.distillationCandidateId)">
                              <div class="trajectory-task">
                                任务：{{ getRealTrajectoryCandidate(progress.distillationCandidateId).task }}
                              </div>
                              <div class="trajectory-status">
                                点击 {{ getRealTrajectoryCandidate(progress.distillationCandidateId).click_count }} 次，
                                等待 {{ getRealTrajectoryCandidate(progress.distillationCandidateId).wait_count }} 次，
                                完成 {{ getRealTrajectoryCandidate(progress.distillationCandidateId).done_count }} 次
                              </div>
                              <div class="trajectory-status">
                                最终验证：{{ progress.actionVerifierValid ? '通过' : '未通过' }}
                                <span v-if="progress.actionVerifierProvider">
                                  （{{ progress.actionVerifierProvider }}）
                                </span>
                                <span v-if="progress.actionVerifierReason">
                                  — {{ progress.actionVerifierReason }}
                                </span>
                              </div>
                              <div class="trajectory-steps">
                                <div
                                  v-for="step in getRealTrajectoryCandidate(progress.distillationCandidateId).steps"
                                  :key="`${progress.distillationCandidateId}-${step.step_index}`"
                                  class="trajectory-step"
                                >
                                  <img :src="step.image" :alt="`步骤${step.step_index}`" />
                                  <div>
                                    步骤 {{ step.step_index }}：{{ step.action }}
                                    <span v-if="step.coordinate">({{ step.coordinate.join(', ') }})</span>
                                  </div>
                                  <div v-if="step.action === 'click'" class="trajectory-execution">
                                    机械臂执行：{{ step.execution_success ? '成功' : '失败' }}
                                  </div>
                                </div>
                              </div>
                              <div
                                v-if="!getRealTrajectoryCandidate(progress.distillationCandidateId).status"
                                class="trajectory-actions"
                              >
                                <button
                                  class="trajectory-save"
                                  :disabled="getRealTrajectoryCandidate(progress.distillationCandidateId).submitting"
                                  @click.stop="saveRealTrajectory(progress.distillationCandidateId)"
                                >
                                  保存为Click+Wait+Done数据
                                </button>
                                <button
                                  class="trajectory-discard"
                                  :disabled="getRealTrajectoryCandidate(progress.distillationCandidateId).submitting"
                                  @click.stop="discardRealTrajectory(progress.distillationCandidateId)"
                                >
                                  放弃本次数据
                                </button>
                              </div>
                              <div
                                v-else
                                class="trajectory-status"
                                :class="getRealTrajectoryCandidate(progress.distillationCandidateId).status"
                              >
                                {{ getRealTrajectoryCandidate(progress.distillationCandidateId).statusMessage }}
                              </div>
                            </template>
                          </div>
                        </div>
                        <!-- 键盘输入：完成 -->
                        <div v-else-if="progress.stage.startsWith('keyboard_completed_')" class="timeline-text completed">
                          ✅ {{ progress.content }}
                        </div>
                        <div v-else-if="progress.stage === 'error'" class="timeline-text error">
                          ❌ {{ progress.content }}
                        </div>
                        <!-- 键盘输入：错误 -->
                        <div v-else-if="progress.stage.startsWith('keyboard_error_')" class="timeline-text error">
                          ❌ {{ progress.content }}
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <div v-if="activeUogCapture" class="uog-capture-card">
              <div class="uog-capture-header">
                <div>
                  <strong>UOG 单步采集</strong>
                  <span class="uog-capture-id">{{ activeUogCapture.capture_id }}</span>
                </div>
                <span class="uog-status" :class="activeUogCapture.status">
                  {{ uogCaptureStatusText(activeUogCapture.status) }}
                </span>
              </div>

              <div class="uog-stage">{{ activeUogCapture.stage_message }}</div>

              <template v-if="activeUogCapture.status === 'review_required'">
                <div class="uog-images">
                  <figure>
                    <img :src="uogCaptureImageUrl('before')" alt="点击前截图" />
                    <figcaption>点击前</figcaption>
                  </figure>
                  <figure>
                    <img :src="uogCaptureImageUrl('after')" alt="点击后截图" />
                    <figcaption>点击后</figcaption>
                  </figure>
                </div>

                <div class="uog-summary-grid">
                  <div>
                    <span>来源识别</span>
                    <b>{{ uogPageDisplay(activeUogCapture.source) }}</b>
                    <small>{{ uogCandidateText(activeUogCapture.source) }}</small>
                  </div>
                  <div>
                    <span>目标识别</span>
                    <b>{{ uogPageDisplay(activeUogCapture.target) }}</b>
                    <small>{{ uogCandidateText(activeUogCapture.target) }}</small>
                  </div>
                  <div>
                    <span>模型坐标</span>
                    <b>{{ uogCoordinateText }}</b>
                  </div>
                  <div>
                    <span>跳转状态</span>
                    <b>{{ uogTransitionPreviewText }}</b>
                  </div>
                </div>

                <div v-if="activeUogCapture.target_conflict" class="uog-warning">
                  当前来源元素还指向
                  {{ activeUogCapture.conflict_targets.join('、') }}。
                  这可能是状态相关跳转；你仍可确认保存另一条边。
                </div>
                <div
                  v-if="activeUogCapture.source?.page_id === activeUogCapture.target?.page_id"
                  class="uog-warning"
                >
                  CV-PSE 判断点击前后是同一页面。确认后只保存参考截图，不写跳转边；
                  这通常意味着未点中或该元素不会跳页。
                </div>

                <div
                  v-if="activeUogCapture.target?.page_id || activeUogCapture.target?.force_analyzed"
                  class="uog-target-analysis"
                >
                  <button
                    type="button"
                    :disabled="uogCaptureSubmitting || uogCaptureTargetAnalyzing || activeUogCapture.target?.force_analyzed"
                    @click="analyzeUogCaptureTarget"
                  >
                    {{
                      uogCaptureTargetAnalyzing
                        ? '豆包正在分析目标页面和页面元素...'
                        : activeUogCapture.target?.force_analyzed
                          ? '已按新页面完成豆包分析'
                          : '目标识别错误，使用豆包分析为新页面'
                    }}
                  </button>
                  <span v-if="activeUogCapture.target?.force_analyzed">
                    建议名称：{{ activeUogCapture.target.suggested_name || '未识别' }}；
                    页面元素：{{ uogDetectedElementsText(activeUogCapture.target) }}
                  </span>
                </div>

                <div class="uog-confirm-form">
                  <div class="uog-form-row">
                    <label>来源页面</label>
                    <select v-model="uogCaptureForm.sourcePageId" class="config-select">
                      <option value="__new__">创建新页面</option>
                      <option
                        v-for="page in uogPages"
                        :key="`src-${page.page_id}`"
                        :value="page.page_id"
                      >
                        {{ page.page_name }}（{{ page.page_id }}）
                      </option>
                    </select>
                    <input
                      v-if="uogCaptureForm.sourcePageId === '__new__'"
                      v-model.trim="uogCaptureForm.sourceNewName"
                      class="uog-text-input"
                      placeholder="来源页名称（可修改豆包建议）"
                    />
                  </div>
                  <div class="uog-form-row">
                    <label>目标页面</label>
                    <select v-model="uogCaptureForm.targetPageId" class="config-select">
                      <option value="__new__">创建新页面</option>
                      <option
                        v-for="page in uogPages"
                        :key="`tgt-${page.page_id}`"
                        :value="page.page_id"
                      >
                        {{ page.page_name }}（{{ page.page_id }}）
                      </option>
                    </select>
                    <input
                      v-if="uogCaptureForm.targetPageId === '__new__'"
                      v-model.trim="uogCaptureForm.targetNewName"
                      class="uog-text-input"
                      placeholder="目标页名称（可修改豆包建议）"
                    />
                  </div>
                  <div class="uog-form-row">
                    <label>触发元素</label>
                    <input
                      v-model.trim="uogCaptureForm.triggerName"
                      class="uog-text-input"
                      placeholder="例如：能源管理"
                    />
                  </div>
                </div>

                <div class="uog-actions">
                  <button
                    class="uog-primary"
                    :disabled="uogCaptureSubmitting || uogCaptureTargetAnalyzing"
                    @click="confirmUogCapture"
                  >
                    确认并保存
                  </button>
                  <button
                    :disabled="uogCaptureSubmitting || uogCaptureTargetAnalyzing"
                    @click="retryUogCapture"
                  >
                    放弃并重试
                  </button>
                  <button
                    :disabled="uogCaptureSubmitting || uogCaptureTargetAnalyzing"
                    @click="discardUogCapture"
                  >
                    放弃
                  </button>
                </div>
              </template>

              <div v-else-if="activeUogCapture.status === 'failed'" class="uog-error">
                {{ activeUogCapture.error || activeUogCapture.stage_message }}
                <button @click="retryUogCapture">重新采集</button>
              </div>

              <div v-else-if="activeUogCapture.status === 'confirmed'" class="uog-success">
                {{ activeUogCapture.stage_message }}
              </div>

              <div v-else-if="['discarded', 'expired'].includes(activeUogCapture.status)" class="uog-muted">
                {{ activeUogCapture.stage_message }}
              </div>
            </div>

            <div v-if="loading" class="chat-message assistant">
              <div class="chat-bubble loading">
                <div class="chat-role">AI</div>
                <div class="chat-content">{{ loadingMessage }}</div>
              </div>
            </div>
          </div>

          <div class="chat-input-area">
            <div class="input-wrapper">
              <textarea
                ref="chatInput"
                v-model="userInput"
                class="chat-input"
                :placeholder="inputPlaceholder"
                @keyup.enter.exact.prevent="sendMessage"
                @keyup.enter.shift.stop
                @focus="handleInputFocus"
                @click="handleInputFocus"
              ></textarea>
              <button
                type="button"
                class="btn-stop"
                :class="{ visible: loading && !isUogCaptureMode }"
                @click="handleStopWorkflow"
                :disabled="!loading || isUogCaptureMode"
                title="停止执行"
              >
                <el-icon :size="18">
                  <VideoPause />
                </el-icon>
              </button>
              <button
                type="button"
                class="btn-mic"
                :class="{ recording: isRecording }"
                @mousedown.prevent="handleStartRecording"
                @touchstart.prevent="handleStartRecording"
                :disabled="loading"
                title="按住语音识别"
              >
                <el-icon :size="18">
                  <Microphone v-if="!isRecording" />
                  <CircleClose v-else />
                </el-icon>
              </button>
            </div>
            <div class="chat-actions">
              <button
                class="btn-send"
                :disabled="(!isRoboTestSelected && !userInput.trim()) || loading || hasPendingUogCapture"
                @click="sendMessage"
              >
                发送
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { markRaw } from 'vue'
import CameraView from './CameraView.vue'
import ConnectionStatus from '@/components/ConnectionStatus.vue'
import PageHeader from '@/components/PageHeader.vue'
import ChatSessionSelector from '@/components/ChatSessionSelector.vue'
import { API_BASE_URL, ASR_WS_URL, API_ENDPOINTS, getApiUrl, getWsUrl } from '@/config/api'
import { List, VideoPause, Microphone, CircleClose } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'

// 生产环境性能优化：禁用console.log以减少性能开销
if (import.meta.env.PROD) {
  const noop = () => {}
  console.log = noop
  console.debug = noop
  console.info = noop
  // 保留 console.warn 和 console.error 以便排查问题
}

export default {
  name: 'AITest',
  components: {
    CameraView,
    ConnectionStatus,
    PageHeader,
    ChatSessionSelector,
    List,
    VideoPause,
    Microphone,
    CircleClose
  },
  computed: {
    isUogCaptureMode() {
      return this.experimentConfig.runMode === 'uog-capture'
    },
    isRoboTestSelected() {
      return !this.isUogCaptureMode && this.experimentConfig.baseline === 'B-Robo'
    },
    isAppAgentSelected() {
      return !this.isUogCaptureMode && this.experimentConfig.baseline === 'B-AppAgent'
    },
    isFormalFixedModel() {
      return !this.isUogCaptureMode &&
        this.experimentConfig.baseline === 'B1'
    },
    isFormalProfile() {
      return !this.isUogCaptureMode &&
        ['B1', 'B4'].includes(this.experimentConfig.baseline)
    },
    formalProfileText() {
      if (this.experimentConfig.baseline === 'B1') {
        return '在线豆包全程自主执行；不使用 UOG、PSE、页面上下文或终止验证。'
      }
      if (this.experimentConfig.baseline === 'B4') {
        const inPageModel = this.experimentConfig.modelSize === 'quantized-distilled-2b'
          ? '7B-AWQ'
          : '豆包'
        return `UOG + CV-PSE 主导；蒸馏2B负责导航点击，${inPageModel}负责明确页内任务和无路径兜底。`
      }
      return ''
    },
    hasPendingUogCapture() {
      return this.activeUogCapture &&
        ['running', 'review_required', 'confirming'].includes(this.activeUogCapture.status)
    },
    uogCoordinateText() {
      const coordinate = this.activeUogCapture?.model_action?.coordinate
      if (!coordinate || coordinate.length < 2) return '—'
      return `(${Math.round(coordinate[0])}, ${Math.round(coordinate[1])})`
    },
    uogTransitionPreviewText() {
      const capture = this.activeUogCapture
      if (!capture) return '—'
      if (capture.source?.page_id && capture.source.page_id === capture.target?.page_id) {
        return '未检测到页面跳转'
      }
      if (capture.existing_transition) return '已有相同跳转'
      if (capture.target_conflict) return '存在目标冲突'
      if (!capture.source?.page_id || !capture.target?.page_id) return '包含未知页面'
      return '可新增跳转'
    },
    inputPlaceholder() {
      if (this.isUogCaptureMode) {
        return '输入一次明确点击，例如：点击能源管理'
      }
      if (this.isAppAgentSelected) {
        return this.experimentConfig.appAgentMode === 'exploration'
          ? '输入一个用于 AppAgent 探索建档的任务，例如：打开车辆设置'
          : '输入要由 AppAgent 在车机上完成的任务'
      }
      if (this.isRoboTestSelected) {
        return 'B-Robo 探索基线不需要 prompt——直接点发送即可开始自由探索（仍可输入备注作为 trial 标签）'
      }
      return '请输入要对AI说的话，回车发送（Shift+Enter 换行）'
    },
    messages() {
      if (!this.currentChatSessionId) {
        return [{
          id: 'welcome',
          role: 'assistant',
          content: '你好，我是AI测试助手，可以根据屏幕和你的描述来帮助你测试操作。'
        }]
      }
      return this.sessionMessages[this.currentChatSessionId] || []
    }
  },
  watch: {
    'experimentConfig.baseline'(val) {
      this.applyExperimentBaseline(val)
    },
    'experimentConfig.runMode'(val) {
      if (val === 'uog-capture' && [
        'doubao-distilled-2b',
        'quantized-distilled-2b',
      ].includes(this.experimentConfig.modelSize)) {
        this.experimentConfig.modelSize = 'distilled-c'
      } else if (val === 'normal') {
        this.applyExperimentBaseline(this.experimentConfig.baseline)
      }
    }
  },
  // 监听路由变化，确保在离开页面时清理资源
  beforeRouteLeave(to, from, next) {
    this.stopRecording()
    this.stopUogCapturePolling()
    window.removeEventListener('resize', this.handleWindowResize)
    this.removeResizeListeners()

    // 清理全局事件监听器
    if (this.globalEventListeners && this.globalEventListeners.length > 0) {
      this.globalEventListeners.forEach(handler => {
        document.removeEventListener('mouseup', handler)
        document.removeEventListener('touchend', handler)
        document.removeEventListener('touchcancel', handler)
      })
      this.globalEventListeners = []
    }

    // 清理滚动动画帧
    if (this._scrollRAF) {
      cancelAnimationFrame(this._scrollRAF)
      this._scrollRAF = null
    }

    // 关闭语音识别 WebSocket
    if (this.websocket) {
      console.log('[AITest] Closing voice recognition WebSocket, readyState:', this.websocket.readyState)
      try {
        if (this.websocket.readyState !== WebSocket.CLOSED) {
          this.websocket.close()
        }
      } catch (e) {
        console.error('关闭语音识别 WebSocket 失败:', e)
      } finally {
        this.websocket = null
      }
    }

    // 关闭TODO LIST WebSocket
    if (this.todoWebSocket) {
      // ⚠️ 关键修复：先移除onclose处理器，防止重连！
      this.todoWebSocket.onclose = null
      this.todoWebSocket.onerror = null

      try {
        if (this.todoWebSocket.readyState !== WebSocket.CLOSED) {
          this.todoWebSocket.close()
        }
      } catch (e) {
        console.error('关闭TODO LIST WebSocket 失败:', e)
      } finally {
        this.todoWebSocket = null
      }
    }

    // 清理TODO LIST WebSocket重连定时器
    if (this.todoReconnectTimer) {
      clearTimeout(this.todoReconnectTimer)
      this.todoReconnectTimer = null
    }

    // 关闭提示音 AudioContext
    if (this.beepContext) {
      try {
        if (this.beepContext.state !== 'closed') {
          this.beepContext.close()
        }
      } catch (e) {
        console.error('关闭提示音 AudioContext 失败:', e)
      } finally {
        this.beepContext = null
      }
    }
    next() // 继续路由导航
  },
  data() {
    return {
      ListIcon: markRaw(List),
      messageIdCounter: 1, // 用于生成唯一消息ID
      // 多会话聊天状态
      chatSessions: [],        // 会话列表
      currentChatSessionId: null,  // 当前活跃会话ID
      sessionMessages: {},     // 按session_id索引的消息 { [session_id]: [messages] }
      userInput: '',
      loading: false,
      loadingMessage: '正在思考中...',  // 加载提示消息
      loadingStage: 'thinking',  // 加载阶段: thinking, analyzing, planning, completed
      isRecording: false,
      isPressingMicButton: false,  // 是否正在按住麦克风按钮
      audioContext: null,
      beepContext: null,  // 提示音 AudioContext
      mediaStream: null,
      websocket: null,
      todoWebSocket: null,
      audioProcessor: null,
      recognitionText: '',
      lastRecognitionResult: '', // 保存最后一次完整的识别结果
      currentSegmentText: '', // 当前正在识别的片段
      apiBaseUrl: API_BASE_URL,
      // 面板宽度设置
      leftPanelWidth: 0,
      rightPanelWidth: 0,
      isResizing: false,
      resizeStartX: 0,
      resizeStartLeftWidth: 0,
      resizeStartRightWidth: 0,
      // TODO LIST相关（保留用于WebSocket进度路由兼容）
      currentTodoSessionId: null,
      rq2TimingPromptSessions: new Set(),
      rq2TimingPollingSessions: new Set(),
      // 任务成功后待人工确认的真实Click+Wait+Done轨迹
      trajectoryCandidates: {},
      // AI 测试中的 UOG 单步人工采集
      activeUogCapture: null,
      uogCapturePollTimer: null,
      uogCaptureSubmitting: false,
      uogCaptureTargetAnalyzing: false,
      uogPages: [],
      uogCaptureFormCaptureId: null,
      uogCaptureForm: {
        sourcePageId: '',
        sourceNewName: '',
        targetPageId: '',
        targetNewName: '',
        triggerName: '',
      },
      // 保存重连定时器，以便在组件销毁时清理
      todoReconnectTimer: null,
      // 保存全局事件监听器，以便在组件销毁时清理
      globalEventListeners: [],
      // 实验配置
      showExperimentConfig: false,
      experimentConfig: {
        runMode: 'normal',
        baseline: 'B4',
        modelSize: 'doubao-distilled-2b',
        enableKnowledge: true,
        enableSafety: true,
        executionMode: 'physical',
        noiseLevelMm: 0,
        terminateVerifier: 'qwen',
        appAgentMode: 'atomic',
        appAgentDocSource: 'auto_docs',
        taskId: '',
        repeatIndex: 1,
        timeoutSeconds: 0,
      }
    }
  },
  mounted() {
    // 初始化面板宽度，使用$nextTick确保DOM已渲染
    this.$nextTick(() => {
      this.initPanelWidths()
    })
    // 添加窗口大小变化监听
    window.addEventListener('resize', this.handleWindowResize)

    // 初始化提示音 AudioContext
    this.initBeepAudio()

    // 页面加载时预先建立语音识别 WebSocket 连接，后续复用
    // 静默处理连接失败的情况，避免影响页面其他功能
    this.connectWebSocket().catch((error) => {
      console.warn('预连接语音识别 WebSocket 失败，将在开始录音时重试:', error)
    })

    // 建立TODO LIST WebSocket连接
    this.connectTodoWebSocket()

    // 初始化聊天会话
    this.initChatSessions()
  },
  methods: {
    applyExperimentBaseline(baseline) {
      const cfg = this.experimentConfig
      cfg.executionMode = 'physical'
      if (baseline === 'B1') {
        cfg.modelSize = 'doubao'
        cfg.enableKnowledge = false
        cfg.enableSafety = true
      } else if (baseline === 'B4') {
        cfg.modelSize = 'doubao-distilled-2b'
        cfg.enableKnowledge = true
        cfg.enableSafety = true
      } else if (baseline === 'B-AppAgent' || baseline === 'B-Robo') {
        cfg.enableKnowledge = false
        cfg.enableSafety = false
      }
    },

    getRealTrajectoryCandidate(candidateId) {
      return this.trajectoryCandidates[candidateId] || null
    },

    async loadRealTrajectoryCandidate(candidateId) {
      if (!candidateId || this.trajectoryCandidates[candidateId]) return
      this.trajectoryCandidates[candidateId] = { loading: true }
      try {
        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.AI_TEST_REAL_TRAJECTORY}/${candidateId}`)
        )
        const data = await response.json()
        if (!response.ok) {
          throw new Error(data.detail || '轨迹预览加载失败')
        }
        this.trajectoryCandidates[candidateId] = {
          ...data,
          loading: false,
          submitting: false,
          status: null,
          statusMessage: ''
        }
      } catch (error) {
        this.trajectoryCandidates[candidateId] = {
          loading: false,
          error: error.message || '轨迹预览加载失败'
        }
      }
    },

    async saveRealTrajectory(candidateId) {
      const candidate = this.trajectoryCandidates[candidateId]
      if (!candidate || candidate.submitting || candidate.status) return
      candidate.submitting = true
      try {
        const response = await fetch(getApiUrl(API_ENDPOINTS.AI_TEST_SAVE_REAL_TRAJECTORY), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ candidate_id: candidateId })
        })
        const data = await response.json()
        if (!response.ok) {
          throw new Error(data.detail || '轨迹保存失败')
        }
        candidate.status = 'saved'
        candidate.statusMessage = `已保存 ${data.record_count} 条数据：${data.data_path}`
      } catch (error) {
        candidate.status = 'error'
        candidate.statusMessage = error.message || '轨迹保存失败'
      } finally {
        candidate.submitting = false
      }
    },

    async discardRealTrajectory(candidateId) {
      const candidate = this.trajectoryCandidates[candidateId]
      if (!candidate || candidate.submitting || candidate.status) return
      candidate.submitting = true
      try {
        const response = await fetch(getApiUrl(API_ENDPOINTS.AI_TEST_DISCARD_REAL_TRAJECTORY), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ candidate_id: candidateId })
        })
        const data = await response.json()
        if (!response.ok) {
          throw new Error(data.detail || '放弃轨迹失败')
        }
        candidate.status = 'discarded'
        candidate.statusMessage = '本次轨迹已放弃，未写入数据集'
      } catch (error) {
        candidate.status = 'error'
        candidate.statusMessage = error.message || '放弃轨迹失败'
      } finally {
        candidate.submitting = false
      }
    },
    // 滚动到聊天底部（优化：使用requestAnimationFrame减少移动端性能开销）
    scrollToBottom() {
      // 取消之前的滚动请求，避免频繁滚动
      if (this._scrollRAF) {
        cancelAnimationFrame(this._scrollRAF)
      }

      this._scrollRAF = requestAnimationFrame(() => {
        const el = this.$refs.chatMessages
        if (el) {
          // 使用scrollIntoView优化移动端滚动性能
          el.scrollTo({
            top: el.scrollHeight,
            behavior: 'auto' // 使用即时滚动，避免smooth动画在移动端的性能问题
          })
        }
        this._scrollRAF = null
      })
    },

    // ===== 多会话管理方法 =====

    async initChatSessions() {
      try {
        const response = await fetch(getApiUrl(API_ENDPOINTS.AI_TEST_CHAT_SESSIONS))
        if (response.ok) {
          const data = await response.json()
          this.chatSessions = data.sessions || []
          if (this.chatSessions.length > 0) {
            await this.switchSession(this.chatSessions[0].session_id)
          } else {
            await this.createNewSession()
          }
        } else {
          // 后端不支持时降级：创建本地会话
          await this.createNewSession()
        }
      } catch (error) {
        console.warn('加载聊天会话失败:', error)
        await this.createNewSession()
      }
    },

    async createNewSession(title = null) {
      try {
        const response = await fetch(getApiUrl(API_ENDPOINTS.AI_TEST_CHAT_SESSIONS), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title })
        })
        if (response.ok) {
          const session = await response.json()
          this.chatSessions.unshift(session)
          this.currentChatSessionId = session.session_id
          this.sessionMessages[session.session_id] = []
          return session.session_id
        }
      } catch (error) {
        console.warn('创建会话失败:', error)
      }
      // 降级：本地创建临时会话
      const tempId = 'temp_' + Date.now()
      const tempSession = {
        session_id: tempId,
        title: title || '新会话',
        status: 'active'
      }
      this.chatSessions.unshift(tempSession)
      this.currentChatSessionId = tempId
      this.sessionMessages[tempId] = []
      return tempId
    },

    async switchSession(sessionId) {
      this.currentChatSessionId = sessionId
      if (!this.sessionMessages[sessionId]) {
        await this.loadSessionMessages(sessionId)
      }
      this.scrollToBottom()
    },

    async loadSessionMessages(sessionId) {
      try {
        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.AI_TEST_CHAT_SESSION}/${sessionId}`)
        )
        if (response.ok) {
          const data = await response.json()
          const messages = (data.messages || []).map(m => ({
            id: m.message_id,
            role: m.role,
            content: m.content,
            messageType: m.message_type,
            metadata: m.msg_metadata,
            testSessionId: m.test_session_id,
            createdAt: m.created_at,
            ...(m.msg_metadata?.llmTestSession ? {
              llmTestSession: m.msg_metadata.llmTestSession,
              llmTestProgress: m.msg_metadata.llmTestProgress || [],
              llmTestStatus: m.msg_metadata.llmTestStatus || 'running'
            } : {}),
            ...(m.msg_metadata?.todoSession ? { todoSession: m.msg_metadata.todoSession } : {})
          }))
          this.sessionMessages[sessionId] = messages
        } else {
          this.sessionMessages[sessionId] = []
        }
      } catch (error) {
        console.error('加载会话消息失败:', error)
        this.sessionMessages[sessionId] = []
      }
    },

    handleSwitchSession(sessionId) {
      this.switchSession(sessionId)
    },

    handleCreateSession() {
      this.createNewSession()
    },

    async handleDeleteSession(sessionId) {
      try {
        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.AI_TEST_CHAT_SESSION}/${sessionId}`),
          { method: 'DELETE' }
        )
        if (response.ok) {
          const index = this.chatSessions.findIndex(s => s.session_id === sessionId)
          if (index > -1) {
            this.chatSessions.splice(index, 1)
          }
          delete this.sessionMessages[sessionId]

          if (this.currentChatSessionId === sessionId) {
            if (this.chatSessions.length > 0) {
              await this.switchSession(this.chatSessions[0].session_id)
            } else {
              this.currentChatSessionId = null
              await this.createNewSession()
            }
          }
        }
      } catch (error) {
        console.error('删除会话失败:', error)
      }
    },

    async handleRenameSession(sessionId, newTitle) {
      try {
        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.AI_TEST_CHAT_SESSION}/${sessionId}`),
          {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ title: newTitle })
          }
        )
        if (response.ok) {
          const session = this.chatSessions.find(s => s.session_id === sessionId)
          if (session) {
            session.title = newTitle
          }
        } else {
          console.error('重命名会话失败:', response.status)
        }
      } catch (error) {
        console.error('重命名会话失败:', error)
      }
    },

    // 添加或更新LLM测试进度消息（支持多会话）
    addOrUpdateProgressMessage(sessionId, stepNumber, stage, data, chatSessionId) {
      // 如果没有提供 chatSessionId，尝试从 chatSessions 查找
      if (!chatSessionId) {
        const chatSession = this.chatSessions.find(s => s.test_session_id === sessionId)
        if (!chatSession) {
          console.warn('未找到对应的聊天会话:', sessionId)
          return
        }
        chatSessionId = chatSession.session_id
      }

      const sessionMessages = this.sessionMessages[chatSessionId]
      if (!sessionMessages) {
        console.warn('未找到会话消息数组:', chatSessionId)
        return
      }

      // 查找对应的 LLM 测试会话消息
      const sessionMsgIndex = sessionMessages.findIndex(m =>
        m.llmTestSession === sessionId
      )

      if (sessionMsgIndex === -1) {
        console.warn('未找到对应的 LLM 测试会话消息:', sessionId)
        return
      }

      const sessionMsg = sessionMessages[sessionMsgIndex]

      // 确保 llmTestProgress 数组存在
      if (!sessionMsg.llmTestProgress) {
        sessionMsg.llmTestProgress = []
      }

      // 使用 stepNumber-stage 作为唯一标识，每个阶段独立显示
      const stageKey = `${stepNumber}-${stage}`
      const existingStageIndex = sessionMsg.llmTestProgress.findIndex(p => p.stageKey === stageKey)

      const stageProgress = {
        stepNumber: stepNumber,
        stage: stage,
        stageKey: stageKey,  // 唯一标识
        timestamp: new Date().toISOString(),
        ...data
      }

      if (existingStageIndex !== -1) {
        // 更新现有阶段
        sessionMsg.llmTestProgress[existingStageIndex] = stageProgress
      } else {
        // 添加新阶段
        sessionMsg.llmTestProgress.push(stageProgress)
      }

      // 如果是完成或错误状态，更新会话状态
      if (stage === 'completed') {
        sessionMsg.llmTestStatus = 'completed'
        sessionMsg.content = data.message || '任务完成'
      } else if (stage === 'error') {
        sessionMsg.llmTestStatus = 'failed'
        sessionMsg.content = data.error_message || '任务失败'
      }

      // 如果当前正在查看这个会话，自动滚动到底部
      if (this.currentChatSessionId === chatSessionId) {
        this.$nextTick(() => {
          this.scrollToBottom()
        })
      }
    },
    toggleExperimentConfig() {
      this.showExperimentConfig = !this.showExperimentConfig
    },
    // 处理输入框聚焦，确保在移动端键盘弹出时输入区域可见
    handleInputFocus() {
      // 延迟执行，等待键盘弹出
      setTimeout(() => {
        const chatActions = this.$el?.querySelector('.chat-actions')
        if (chatActions) {
          // 滚动到发送按钮区域，并额外留出一些空间
          chatActions.scrollIntoView({ behavior: 'smooth', block: 'center' })
        }
      }, 400)
    },
    // 初始化提示音 AudioContext
    initBeepAudio() {
      try {
        /* eslint-disable */
        // 尝试使用标准的 AudioContext，如果不存在则使用 webkit 前缀版本
        const AudioContextConstructor = window.AudioContext || window.webkitAudioContext
        /* eslint-enable */
        if (AudioContextConstructor) {
          this.beepContext = new AudioContextConstructor()
          console.log('提示音 AudioContext 初始化成功')
        }
      } catch (error) {
        console.warn('初始化提示音 AudioContext 失败:', error)
      }
    },
    // 播放提示音（简短的"叮"声）
    playBeepSound() {
      return new Promise((resolve) => {
        if (!this.beepContext) {
          console.warn('提示音 AudioContext 未初始化，跳过播放')
          resolve()
          return
        }

        try {
          // 确保 AudioContext 处于运行状态
          if (this.beepContext.state === 'suspended') {
            this.beepContext.resume()
          }

          // 创建振荡器生成提示音
          const oscillator = this.beepContext.createOscillator()
          const gainNode = this.beepContext.createGain()

          // 连接节点
          oscillator.connect(gainNode)
          gainNode.connect(this.beepContext.destination)

          // 设置音调：从高到低的"叮"声效果
          oscillator.type = 'sine'  // 正弦波，声音更柔和
          oscillator.frequency.setValueAtTime(880, this.beepContext.currentTime)  // 开始频率：A5
          oscillator.frequency.exponentialRampToValueAtTime(
            440,
            this.beepContext.currentTime + 0.1  // 在 0.1 秒内降到 A4
          )

          // 设置音量包络（淡入淡出）
          gainNode.gain.setValueAtTime(0, this.beepContext.currentTime)
          gainNode.gain.linearRampToValueAtTime(0.3, this.beepContext.currentTime + 0.01)  // 快速淡入
          gainNode.gain.exponentialRampToValueAtTime(
            0.01,
            this.beepContext.currentTime + 0.3  // 在 0.3 秒内淡出
          )

          // 播放提示音
          oscillator.start(this.beepContext.currentTime)
          oscillator.stop(this.beepContext.currentTime + 0.3)

          // 等待播放完成
          oscillator.onended = () => {
            oscillator.disconnect()
            gainNode.disconnect()
            resolve()
          }

          // 处理播放失败的情况
          oscillator.onerror = () => {
            console.warn('提示音播放失败')
            oscillator.disconnect()
            gainNode.disconnect()
            resolve()
          }
        } catch (error) {
          console.warn('播放提示音时出错:', error)
          resolve()
        }
      })
    },
    async sendUogCapture(instructionOverride = null) {
      if (this.loading || this.hasPendingUogCapture) return
      const content = (instructionOverride || this.userInput || '').trim()
      if (!content) return

      if (!this.currentChatSessionId) {
        await this.createNewSession(content)
      }
      const sessionId = this.currentChatSessionId
      if (!this.sessionMessages[sessionId]) {
        this.sessionMessages[sessionId] = []
      }
      this.messageIdCounter++
      this.sessionMessages[sessionId].push({
        id: this.messageIdCounter,
        role: 'user',
        content,
      })

      this.userInput = ''
      this.loading = true
      this.loadingStage = 'analyzing'
      this.loadingMessage = '正在识别点击前页面...'
      this.activeUogCapture = null
      this.uogCaptureFormCaptureId = null
      this.scrollToBottom()

      try {
        const cfg = this.experimentConfig
        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.AI_TEST_UOG_CAPTURE}/start`),
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              instruction: content,
              chat_session_id: sessionId,
              model_size: cfg.modelSize,
              enable_safety: cfg.enableSafety,
              execution_mode: cfg.executionMode,
              noise_level_mm: cfg.noiseLevelMm,
              device_id: 'default',
            }),
          }
        )
        const data = await this.readUogResponse(response)
        this.activeUogCapture = data

        const session = this.chatSessions.find(
          item => item.session_id === sessionId
        )
        if (session) session.test_session_id = data.capture_id
        this.currentTodoSessionId = data.capture_id

        this.messageIdCounter++
        this.sessionMessages[sessionId].push({
          id: this.messageIdCounter,
          role: 'assistant',
          content: '已启动 UOG 单步采集：只定位一次并点击一次。',
          llmTestSession: data.capture_id,
          llmTestProgress: [],
          llmTestStatus: 'running',
        })
        this.startUogCapturePolling(data.capture_id)
        this.scrollToBottom()
      } catch (error) {
        console.error('UOG 单步采集启动失败:', error)
        this.loading = false
        this.loadingStage = 'thinking'
        this.loadingMessage = '正在思考中...'
        this.messageIdCounter++
        this.sessionMessages[sessionId].push({
          id: this.messageIdCounter,
          role: 'assistant',
          content: `UOG 单步采集启动失败：${error.message || '未知错误'}`,
        })
        this.scrollToBottom()
      }
    },
    async readUogResponse(response) {
      let data = {}
      try {
        data = await response.json()
      } catch (error) {
        throw new Error(`后端返回了无法解析的响应（HTTP ${response.status}）`)
      }
      if (!response.ok || data.success === false) {
        throw new Error(
          data.detail || data.message || `请求失败（HTTP ${response.status}）`
        )
      }
      return data
    },
    startUogCapturePolling(captureId) {
      this.stopUogCapturePolling()
      const poll = async () => {
        try {
          const response = await fetch(
            getApiUrl(`${API_ENDPOINTS.AI_TEST_UOG_CAPTURE}/${captureId}`)
          )
          const data = await this.readUogResponse(response)
          if (
            !this.activeUogCapture ||
            this.activeUogCapture.capture_id === captureId
          ) {
            this.activeUogCapture = data
            this.loadingMessage = data.stage_message || '正在执行单步采集...'
            if (data.status === 'review_required') {
              this.loading = false
              this.loadingStage = 'completed'
              await this.initializeUogCaptureForm(data)
            } else if (
              ['failed', 'confirmed', 'discarded', 'expired'].includes(data.status)
            ) {
              this.loading = false
              this.loadingStage = data.status === 'failed' ? 'thinking' : 'completed'
              this.stopUogCapturePolling()
            }
          }
        } catch (error) {
          console.warn('UOG 单步采集状态轮询失败:', error)
        }
      }
      this.uogCapturePollTimer = window.setInterval(poll, 1000)
      poll()
    },
    stopUogCapturePolling() {
      if (this.uogCapturePollTimer) {
        window.clearInterval(this.uogCapturePollTimer)
        this.uogCapturePollTimer = null
      }
    },
    async initializeUogCaptureForm(capture) {
      if (this.uogCaptureFormCaptureId === capture.capture_id) return
      await this.loadUogPages()
      const source = capture.source || {}
      const target = capture.target || {}
      this.uogCaptureForm = {
        sourcePageId: source.page_id || '__new__',
        sourceNewName: source.suggested_name || '',
        targetPageId: target.page_id || '__new__',
        targetNewName: target.suggested_name || '',
        triggerName: capture.trigger_name || '',
      }
      this.uogCaptureFormCaptureId = capture.capture_id
    },
    async loadUogPages() {
      try {
        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.KNOWLEDGE_PAGES}?device_id=default`)
        )
        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`)
        }
        this.uogPages = await response.json()
      } catch (error) {
        console.error('加载 UOG 页面列表失败:', error)
        this.uogPages = []
      }
    },
    buildUogPageSelection(side) {
      const pageId = this.uogCaptureForm[`${side}PageId`]
      if (pageId && pageId !== '__new__') {
        return { page_id: pageId }
      }
      const newName = this.uogCaptureForm[`${side}NewName`]?.trim()
      if (!newName) {
        throw new Error(
          side === 'source' ? '请填写来源页面名称' : '请填写目标页面名称'
        )
      }
      return { new_page_name: newName }
    },
    async analyzeUogCaptureTarget() {
      const capture = this.activeUogCapture
      if (!capture || capture.status !== 'review_required') return
      this.uogCaptureTargetAnalyzing = true
      try {
        const response = await fetch(
          getApiUrl(
            `${API_ENDPOINTS.AI_TEST_UOG_CAPTURE}/${capture.capture_id}/analyze-target`
          ),
          { method: 'POST' }
        )
        const data = await this.readUogResponse(response)
        this.activeUogCapture = data
        this.uogCaptureForm.targetPageId = '__new__'
        this.uogCaptureForm.targetNewName = data.target?.suggested_name || ''
      } catch (error) {
        console.error('豆包分析目标页面失败:', error)
        window.alert(`豆包分析目标页面失败：${error.message || '未知错误'}`)
      } finally {
        this.uogCaptureTargetAnalyzing = false
      }
    },
    async confirmUogCapture() {
      const capture = this.activeUogCapture
      if (!capture || capture.status !== 'review_required') return
      this.uogCaptureSubmitting = true
      try {
        const response = await fetch(
          getApiUrl(
            `${API_ENDPOINTS.AI_TEST_UOG_CAPTURE}/${capture.capture_id}/confirm`
          ),
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              source: this.buildUogPageSelection('source'),
              target: this.buildUogPageSelection('target'),
              trigger_name: this.uogCaptureForm.triggerName,
            }),
          }
        )
        const data = await this.readUogResponse(response)
        this.activeUogCapture = data
        this.loading = false
        this.stopUogCapturePolling()
        await this.loadUogPages()
      } catch (error) {
        console.error('确认 UOG 采集失败:', error)
        window.alert(`确认保存失败：${error.message || '未知错误'}`)
      } finally {
        this.uogCaptureSubmitting = false
      }
    },
    async discardUogCapture() {
      const capture = this.activeUogCapture
      if (!capture) return
      this.uogCaptureSubmitting = true
      try {
        const response = await fetch(
          getApiUrl(
            `${API_ENDPOINTS.AI_TEST_UOG_CAPTURE}/${capture.capture_id}/discard`
          ),
          { method: 'POST' }
        )
        this.activeUogCapture = await this.readUogResponse(response)
        this.loading = false
        this.stopUogCapturePolling()
      } catch (error) {
        window.alert(`放弃失败：${error.message || '未知错误'}`)
      } finally {
        this.uogCaptureSubmitting = false
      }
    },
    async retryUogCapture() {
      const instruction = this.activeUogCapture?.instruction
      if (!instruction) return
      if (
        this.activeUogCapture.status === 'review_required' ||
        this.activeUogCapture.status === 'failed'
      ) {
        await this.discardUogCapture()
      }
      if (this.activeUogCapture?.status === 'discarded') {
        await this.sendUogCapture(instruction)
      }
    },
    uogCaptureImageUrl(kind) {
      const captureId = this.activeUogCapture?.capture_id
      if (!captureId) return ''
      return getApiUrl(
        `${API_ENDPOINTS.AI_TEST_UOG_CAPTURE}/${captureId}/image/${kind}` +
        `?v=${encodeURIComponent(this.activeUogCapture.updated_at || '')}`
      )
    },
    uogCaptureStatusText(status) {
      return {
        running: '采集中',
        review_required: '待人工确认',
        confirming: '保存中',
        confirmed: '已确认',
        failed: '失败',
        discarded: '已放弃',
        expired: '已过期',
      }[status] || status
    },
    uogPageDisplay(page) {
      if (!page) return '等待识别'
      const name = page.page_name || '未知页面'
      const confidence = Number(page.confidence || 0)
      return `${name}（${(confidence * 100).toFixed(1)}%）`
    },
    uogCandidateText(page) {
      const candidates = page?.candidates || []
      if (!candidates.length) return '无 PSE 候选'
      return `Top 3：${candidates.map(item =>
        `${item.page_name} ${(Number(item.confidence || 0) * 100).toFixed(1)}%`
      ).join('；')}`
    },
    uogDetectedElementsText(page) {
      const elements = page?.doubao?.elements || []
      const names = elements.map(item => item?.name).filter(Boolean)
      if (!names.length) return '未识别到可保存元素'
      return `${names.slice(0, 8).join('、')}${names.length > 8 ? ` 等 ${names.length} 个` : ''}`
    },
    async submitRq2TimingDecision(sessionId, decision) {
      const response = await fetch(
        getApiUrl(`${API_ENDPOINTS.AI_TEST_TIMING}/${sessionId}/${decision}`),
        { method: 'POST' }
      )
      const data = await response.json().catch(() => ({}))
      if (!response.ok || !data.success) {
        throw new Error(data.detail || data.message || '计时数据处理失败')
      }
      return data
    },
    async handleRq2TimingPending(timing) {
      const sessionId = timing?.session_id
      if (!sessionId || this.rq2TimingPromptSessions.has(sessionId)) return
      this.rq2TimingPromptSessions.add(sessionId)

      const taskLabel = timing.task_id || '未映射任务'
      const totalSeconds = Number(timing.task_total_ms || 0) / 1000
      let decision = 'discard'
      try {
        await ElMessageBox.confirm(
          `${taskLabel} 已结束，耗时 ${totalSeconds.toFixed(2)} 秒。是否写入正式实验计时数据？`,
          '确认保存计时数据',
          {
            confirmButtonText: '写入数据',
            cancelButtonText: '不写入',
            type: 'warning',
            closeOnClickModal: false,
            closeOnPressEscape: false,
          }
        )
        decision = 'save'
      } catch (_) {
        decision = 'discard'
      }

      try {
        await this.submitRq2TimingDecision(sessionId, decision)
        if (decision === 'save') {
          ElMessage.success(`${taskLabel} 计时数据已写入`)
        } else {
          ElMessage.info(`${taskLabel} 计时数据未写入`)
        }
      } catch (error) {
        ElMessage.error(error.message || '计时数据处理失败')
      } finally {
        this.rq2TimingPromptSessions.delete(sessionId)
      }
    },
    async checkRq2TimingPending(sessionId) {
      if (!sessionId) return false
      const response = await fetch(
        getApiUrl(`${API_ENDPOINTS.AI_TEST_TIMING}/${sessionId}/pending`)
      )
      const data = await response.json().catch(() => ({}))
      if (!response.ok || !data.success) return false
      if (data.pending && data.data) {
        this.handleRq2TimingPending(data.data)
        return true
      }
      return Boolean(data.decision)
    },
    async pollRq2TimingPending(sessionId) {
      if (!sessionId || this.rq2TimingPollingSessions.has(sessionId)) return
      this.rq2TimingPollingSessions.add(sessionId)
      try {
        for (let attempt = 0; attempt < 300; attempt += 1) {
          try {
            if (await this.checkRq2TimingPending(sessionId)) return
          } catch (error) {
            console.debug('查询待确认计时失败，稍后重试:', error)
          }
          await new Promise(resolve => setTimeout(resolve, 2000))
        }
      } finally {
        this.rq2TimingPollingSessions.delete(sessionId)
      }
    },
    async sendMessage() {
      if (this.isUogCaptureMode) {
        await this.sendUogCapture()
        return
      }
      // B-Robo 是 RoboTest 探索基线，prompt 仅用作 trial 标签，可为空。
      if (this.loading) return
      if (!this.isRoboTestSelected && !this.userInput.trim()) return
      const content = this.userInput.trim() || (
        this.isRoboTestSelected ? `[B-Robo exploration ${new Date().toISOString()}]` : ''
      )

      // 确保有当前聊天会话
      if (!this.currentChatSessionId) {
        await this.createNewSession(content)
      }
      const sessionId = this.currentChatSessionId

      // 确保消息数组存在
      if (!this.sessionMessages[sessionId]) {
        this.sessionMessages[sessionId] = []
      }

      // 添加用户消息
      this.messageIdCounter++
      const userMsg = {
        id: this.messageIdCounter,
        role: 'user',
        content
      }
      this.sessionMessages[sessionId].push(userMsg)

      // 限制消息数量
      const msgs = this.sessionMessages[sessionId]
      const MAX_MESSAGES = 100
      if (msgs.length > MAX_MESSAGES) {
        this.sessionMessages[sessionId] = [msgs[0], ...msgs.slice(-MAX_MESSAGES + 1)]
      }

      this.scrollToBottom()
      this.userInput = ''
      this.loading = true
      this.loadingStage = 'analyzing'
      this.loadingMessage = '正在分析测试用例...'

      try {
        const cfg = this.experimentConfig
        const response = await fetch(getApiUrl(API_ENDPOINTS.AI_TEST_CHAT), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            message: content,
            chat_session_id: sessionId,
            baseline: cfg.baseline,
            model_size: this.isAppAgentSelected ? null : cfg.modelSize,
            enable_knowledge: cfg.enableKnowledge,
            enable_safety: cfg.enableSafety,
            execution_mode: cfg.executionMode,
            noise_level_mm: cfg.noiseLevelMm,
            terminate_verifier: cfg.terminateVerifier,
            task_type: this.isAppAgentSelected ? cfg.appAgentMode : undefined,
            appagent_doc_source: this.isAppAgentSelected
              ? cfg.appAgentDocSource
              : undefined,
            task_id: cfg.taskId || undefined,
            repeat_index: Math.max(1, Number(cfg.repeatIndex) || 1),
            timeout_ms: Number(cfg.timeoutSeconds) > 0
              ? Math.round(Number(cfg.timeoutSeconds) * 1000)
              : undefined,
            enable_rq2_timing: true,
          })
        })

        if (!response.ok) {
          throw new Error(`HTTP error! status: ${response.status}`)
        }

        const data = await response.json()

        if (!data.success) {
          throw new Error(data.message || '请求失败')
        }

        // 解析响应内容
        let responseContent = data.message || '操作完成'
        let todoSession = null
        let currentSessionId = null
        let chatSessionId = sessionId
        let isOldAdvancedMode = false

        if (data.content) {
          try {
            const contentData = JSON.parse(data.content)
            if (contentData.mode === 'advanced' && contentData.session_id) {
              currentSessionId = contentData.session_id
              if (contentData.chat_session_id) {
                chatSessionId = contentData.chat_session_id
              }
              if (contentData.matched_case) {
                isOldAdvancedMode = true
                responseContent = `${responseContent}\n\n规划的测试用例：${contentData.matched_case?.name || '未知'} (置信度: ${(contentData.matched_case?.confidence * 100).toFixed(1)}%)`
                this.loadingStage = 'planning'
                this.loadingMessage = '正在规划测试用例...'
              } else {
                this.loadingStage = 'executing'
                this.loadingMessage = 'LLM 正在分析和执行测试...'
              }
            }
          } catch (e) {
            console.log('content 不是 JSON 格式', e)
          }
        }

        // 更新当前聊天会话关联的测试会话
        const session = this.chatSessions.find(s => s.session_id === chatSessionId)
        if (session && currentSessionId) {
          session.test_session_id = currentSessionId
        }

        // 如果有 session_id，获取 TODO session 详情
        if (currentSessionId && isOldAdvancedMode) {
          try {
            const sessionResponse = await fetch(getApiUrl(`${API_ENDPOINTS.TODO_LIST_SESSION}/${currentSessionId}`))
            if (sessionResponse.ok) {
              const sessionData = await sessionResponse.json()
              todoSession = sessionData
              const stepCount = sessionData.steps?.length || 0
              this.loadingStage = 'completed'
              this.loadingMessage = `完成测试用例规划，共${stepCount}个步骤`
            }
          } catch (e) {
            console.warn('获取 TODO session 详情失败:', e)
          }
        }

        if (currentSessionId) {
          this.currentTodoSessionId = currentSessionId
        }

        // 添加AI响应消息到当前会话
        this.messageIdCounter++
        const aiMessage = {
          id: this.messageIdCounter,
          role: 'assistant',
          content: responseContent,
          todoSession: todoSession
        }

        if (currentSessionId && !isOldAdvancedMode) {
          aiMessage.llmTestSession = currentSessionId
          aiMessage.llmTestProgress = []
          aiMessage.llmTestStatus = 'running'
        }

        if (!this.sessionMessages[chatSessionId]) {
          this.sessionMessages[chatSessionId] = []
        }
        this.sessionMessages[chatSessionId].push(aiMessage)

        this.scrollToBottom()

        if (!currentSessionId) {
          this.loading = false
          this.loadingMessage = '正在思考中...'
          this.loadingStage = 'thinking'
        }
      } catch (error) {
        console.error('AI测试请求失败:', error)
        this.messageIdCounter++
        if (!this.sessionMessages[sessionId]) {
          this.sessionMessages[sessionId] = []
        }
        this.sessionMessages[sessionId].push({
          id: this.messageIdCounter,
          role: 'assistant',
          content: `请求失败: ${error.message || '未知错误'}，请稍后重试。`
        })
        this.scrollToBottom()
        this.loading = false
        this.loadingMessage = '正在思考中...'
        this.loadingStage = 'thinking'
      }
    },
    async handleStopWorkflow() {
      if (!this.loading) return

      const sessionId = this.currentChatSessionId

      try {
        // 如果有TODO LIST session，取消它
        if (this.currentTodoSessionId) {
          const stoppedSessionId = this.currentTodoSessionId
          const response = await fetch(getApiUrl(`${API_ENDPOINTS.AI_TEST_CANCEL}/${stoppedSessionId}`), {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
            }
          })
          const data = await response.json().catch(() => ({}))
          if (!response.ok || !data.success) {
            throw new Error(data.detail || data.message || '停止任务失败')
          }
          this.pollRq2TimingPending(stoppedSessionId)

          this.messageIdCounter++
          if (sessionId && this.sessionMessages[sessionId]) {
            this.sessionMessages[sessionId].push({
              id: this.messageIdCounter,
              role: 'assistant',
              content: '已停止执行'
            })
          }
        } else {
          // 使用原来的取消接口
          const response = await fetch(getApiUrl(API_ENDPOINTS.AI_TEST_CANCEL), {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
            }
          })

          if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`)
          }

          const data = await response.json()

          if (data.success) {
            this.messageIdCounter++
            if (sessionId && this.sessionMessages[sessionId]) {
              this.sessionMessages[sessionId].push({
                id: this.messageIdCounter,
                role: 'assistant',
                content: '已停止执行'
              })
            }
          }
        }

        this.loading = false
        this.loadingMessage = '正在思考中...'
        this.loadingStage = 'thinking'
        this.scrollToBottom()
      } catch (error) {
        console.error('停止workflow失败:', error)
        this.messageIdCounter++
        if (sessionId && this.sessionMessages[sessionId]) {
          this.sessionMessages[sessionId].push({
            id: this.messageIdCounter,
            role: 'assistant',
            content: `停止执行失败: ${error.message || '未知错误'}`
          })
        }
        this.scrollToBottom()
      }
    },
    // 临时的本地示例回复函数，后续可以替换为真实后端调用
    async fakeAiReply(content) {
      return `（示例回复）你刚才说："${content}"。接入真实 AI 接口后，将在这里返回模型的回复。`
    },
    // 处理开始录音事件（移动端优化）
    async handleStartRecording(event) {
      // 阻止默认行为和事件冒泡，防止键盘弹出
      if (event) {
        event.preventDefault()
        event.stopPropagation()
        event.stopImmediatePropagation()
      }
      
      // 如果已经在录制或正在按下，忽略
      if (this.isRecording || this.isPressingMicButton || this.loading) return
      
      this.isPressingMicButton = true
      
      // 添加全局事件监听器，确保即使鼠标移出按钮也能正确处理
      const handleGlobalMouseUp = (e) => {
        if (this.isPressingMicButton) {
          this.handleStopRecording(e)
        }
        // 移除监听器
        document.removeEventListener('mouseup', handleGlobalMouseUp)
        document.removeEventListener('touchend', handleGlobalMouseUp)
        document.removeEventListener('touchcancel', handleGlobalMouseUp)
        // 从全局监听器列表中移除
        const index = this.globalEventListeners.indexOf(handleGlobalMouseUp)
        if (index > -1) {
          this.globalEventListeners.splice(index, 1)
        }
      }
      // 添加监听器并保存引用
      document.addEventListener('mouseup', handleGlobalMouseUp)
      document.addEventListener('touchend', handleGlobalMouseUp)
      document.addEventListener('touchcancel', handleGlobalMouseUp)
      this.globalEventListeners.push(handleGlobalMouseUp)
      
      // 确保输入框失去焦点（如果获得焦点的话），防止键盘弹出
      this.$nextTick(() => {
        const textarea = this.$el?.querySelector('.chat-input') || document.querySelector('.chat-input')
        if (textarea) {
          // 如果输入框当前有焦点，让它失去焦点
          if (document.activeElement === textarea) {
            textarea.blur()
          }
          // 临时禁用输入框，防止触摸时获得焦点
          textarea.setAttribute('readonly', 'readonly')
          setTimeout(() => {
            textarea.removeAttribute('readonly')
          }, 100)
        }
      })
      
      // 延迟一小段时间，如果是快速点击则不开始录制
      await new Promise(resolve => setTimeout(resolve, 100))
      
      // 如果已经松开，不开始录制
      if (!this.isPressingMicButton) return
      
      // 调用实际的开始录音函数
      this.startRecording()
    },
    // 处理停止录音事件（移动端优化）
    handleStopRecording(event) {
      // 阻止默认行为和事件冒泡
      if (event) {
        event.preventDefault()
        event.stopPropagation()
        event.stopImmediatePropagation()
      }
      
      // 如果不在按住状态，直接返回
      if (!this.isPressingMicButton) return
      
      this.isPressingMicButton = false
      
      // 调用实际的停止录音函数
      this.stopRecording()
    },
    // 开始录音
    async startRecording() {
      if (this.isRecording || this.loading) return

      // 再次检查是否还在按住
      if (!this.isPressingMicButton) return

      try {
        // --- 步骤 1: 播放提示音 ---
        await this.playBeepSound()

        // --- 步骤 2: 请求麦克风权限（与提示音并行执行）---
        // 请求麦克风权限
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            // 开启回声消除 (过滤喇叭里的声音)
            echoCancellation: true,
            // 开启降噪 (过滤风扇、空调等稳态噪音)
            noiseSuppression: true,
            // 开启自动增益 (自动调整音量，人声更突出)
            autoGainControl: true,
            // 采样率对齐 Qwen 模型 (通常 16000)
            sampleRate: 16000,
            sampleSize: 16,
            channelCount: 1,
          }
        })

        // 再次检查是否还在按住
        if (!this.isPressingMicButton) {
          stream.getTracks().forEach(track => track.stop())
          return
        }

        this.mediaStream = stream
        this.isRecording = true
        this.recognitionText = ''
        this.lastRecognitionResult = ''
        this.currentSegmentText = ''

        // 连接WebSocket
        await this.connectWebSocket()

        // 开始处理音频流
        this.startAudioProcessing(stream)
      } catch (error) {
        console.error('无法访问麦克风:', error)
        alert('无法访问麦克风，请检查权限设置')
        this.isRecording = false
        this.isPressingMicButton = false
        this.cleanupResources()
      }
    },
    // 停止录音
    stopRecording() {
      if (!this.isRecording) return
      
      this.isRecording = false
      
      // 发送结束消息
      if (this.websocket && this.websocket.readyState === WebSocket.OPEN) {
        try {
          const endMessage = JSON.stringify({ is_speaking: false })
          this.websocket.send(endMessage)
        } catch (error) {
          console.error('发送结束消息失败:', error)
        }
      }
      
      // 清理资源
      this.cleanupResources()
      
      // 将识别结果更新到输入框（仅用于文字识别，不自动发送）
      if (this.recognitionText) {
        this.userInput = this.recognitionText
        this.recognitionText = ''
      }
    },
    // 清理资源
    cleanupResources() {
      // 停止音频流
      if (this.mediaStream) {
        this.mediaStream.getTracks().forEach(track => track.stop())
        this.mediaStream = null
      }
      
      // 停止音频处理
      if (this.audioProcessor) {
        try {
          // 如果是AudioWorkletNode，发送停止消息
          if (this.audioProcessor instanceof AudioWorkletNode) {
            this.audioProcessor.port.postMessage('stop')
          }
          this.audioProcessor.disconnect()
        } catch (error) {
          console.error('断开音频处理器失败:', error)
        }
        this.audioProcessor = null
      }
      
      // 关闭AudioContext
      if (this.audioContext && this.audioContext.state !== 'closed') {
        this.audioContext.close().catch(error => {
          console.error('关闭AudioContext失败:', error)
        })
        this.audioContext = null
      }
    },
    // 连接WebSocket
    async connectWebSocket() {
      // 如果已经有连接中的或已打开的 WebSocket，则直接复用
      if (
        this.websocket &&
        (this.websocket.readyState === WebSocket.OPEN ||
          this.websocket.readyState === WebSocket.CONNECTING)
      ) {
        return
      }

      return new Promise((resolve, reject) => {
        try {
          const wsUrl = ASR_WS_URL
          const ws = new WebSocket(wsUrl)
          
          ws.binaryType = 'arraybuffer'
          
          ws.onopen = () => {
            console.log('WebSocket连接已建立')
            this.websocket = ws
            
            // 发送初始配置消息
            const configMessage = JSON.stringify({
              mode: '2pass',
              chunk_size: [8, 8, 4],
              chunk_interval: 10,
              encoder_chunk_look_back: 4,
              decoder_chunk_look_back: 1,
              wav_name: 'microphone',
              is_speaking: true,
              hotwords: "泊出 开始泊出",
              itn: true
            })
            ws.send(configMessage)
            
            resolve()
          }
          
          ws.onmessage = (event) => {
            const data = event.data

            // 跳过非JSON消息（FRAME:、ROBOT_STAT、PING、PONG等）
            if (!data || data.startsWith('FRAME:') || data.startsWith('ROBOT_STAT') ||
                data === 'PING' || data === 'PONG') {
              return
            }

            try {
              // 接收JSON格式的识别结果
              const message = JSON.parse(data)
              if (message.text) {
                const text = message.text.trim()

                // 根据模式处理识别结果
                if (message.mode === 'online') {
                  // 在线模式：直接替换为最新结果
                  this.recognitionText = text
                  this.currentSegmentText = text
                } else if (message.mode === 'offline') {
                  // 离线模式：最终结果
                  this.recognitionText = text
                  this.lastRecognitionResult = text
                } else if (message.mode === '2pass-online') {
                  // 2pass在线模式：累积显示
                  // 去重：如果新文本已经在当前片段中，跳过
                  if (!this.currentSegmentText.includes(text)) {
                    this.currentSegmentText = this.currentSegmentText + text
                  }
                  // 组合完整结果
                  this.recognitionText = (this.lastRecognitionResult || '') + this.currentSegmentText
                } else if (message.mode === '2pass-offline') {
                  // 2pass离线模式：最终结果，这是当前语句的修正版本
                  // 如果 offline 结果比当前片段更长，说明是修正结果，应该更新
                  if (text.length > 0) {
                    // 判断是否是新的一段（通过比较文本内容）
                    // 如果 offline 文本与当前片段开头相同，说明是修正
                    if (this.currentSegmentText.length > 0 &&
                        (text.includes(this.currentSegmentText.substring(0, 10)) ||
                         this.currentSegmentText.includes(text.substring(0, 10)))) {
                      // 这是当前片段的修正，更新 lastRecognitionResult
                      this.lastRecognitionResult = (this.lastRecognitionResult || '') + text
                      this.currentSegmentText = ''
                    } else if (this.currentSegmentText.length === 0) {
                      // 没有当前片段，直接追加
                      this.lastRecognitionResult = (this.lastRecognitionResult || '') + text
                    } else {
                      // 可能是完全不同的内容，也可能是修正
                      // 追加到 lastResult
                      this.lastRecognitionResult = (this.lastRecognitionResult || '') + text
                      this.currentSegmentText = ''
                    }
                    this.recognitionText = this.lastRecognitionResult
                  }
                } else {
                  // 默认处理：直接替换
                  this.recognitionText = text
                  this.lastRecognitionResult = text
                }

                // 实时更新输入框
                this.userInput = this.recognitionText
              }
            } catch (error) {
              console.error('解析WebSocket消息失败:', error)
            }
          }
          
          ws.onerror = (error) => {
            console.error('WebSocket错误:', error)
            reject(error)
          }
          
          ws.onclose = () => {
            console.log('WebSocket连接已关闭')
            this.websocket = null
          }
        } catch (error) {
          console.error('创建WebSocket连接失败:', error)
          reject(error)
        }
      })
    },
    // 加载AudioWorklet到指定的AudioContext
    async loadAudioWorklet(audioContext) {
      try {
        // 使用内联方式加载worklet（更可靠，不依赖文件路径）
        const workletCode = `
          class AudioProcessor extends AudioWorkletProcessor {
            constructor() {
              super()
              this.port.onmessage = (event) => {
                if (event.data === 'stop') {
                  this.stopProcessing = true
                }
              }
              this.stopProcessing = false
            }
            process(inputs, outputs) {
              if (this.stopProcessing) {
                return false
              }
              const input = inputs[0]
              if (input && input.length > 0) {
                const inputData = input[0]
                const pcmData = new Int16Array(inputData.length)
                for (let i = 0; i < inputData.length; i++) {
                  const s = Math.max(-1, Math.min(1, inputData[i]))
                  pcmData[i] = s < 0 ? s * 0x8000 : s * 0x7FFF
                }
                this.port.postMessage({
                  type: 'audioData',
                  data: pcmData.buffer
                }, [pcmData.buffer])
              }
              return true
            }
          }
          registerProcessor('audio-processor', AudioProcessor)
        `
        const blob = new Blob([workletCode], { type: 'application/javascript' })
        const url = URL.createObjectURL(blob)
        await audioContext.audioWorklet.addModule(url)
        URL.revokeObjectURL(url)
        return true
      } catch (error) {
        console.error('AudioWorklet加载失败:', error)
        return false
      }
    },
    // 开始处理音频流
    async startAudioProcessing(stream) {
      try {
        // 创建AudioContext
        const AudioContext = window.AudioContext || window.webkitAudioContext
        this.audioContext = new AudioContext({ sampleRate: 16000 })
        
        // 创建音频源
        const source = this.audioContext.createMediaStreamSource(stream)
        
        // 尝试加载AudioWorklet并创建AudioWorkletNode
        const workletLoaded = await this.loadAudioWorklet(this.audioContext)
        
        if (workletLoaded) {
          try {
            // 创建AudioWorkletNode用于处理音频数据
            this.audioProcessor = new AudioWorkletNode(this.audioContext, 'audio-processor')
            
            // 监听来自worklet的音频数据
            this.audioProcessor.port.onmessage = (event) => {
              if (event.data.type === 'audioData') {
                if (this.isRecording && this.websocket && this.websocket.readyState === WebSocket.OPEN) {
                  // 发送音频数据到WebSocket（语音识别）
                  this.websocket.send(event.data.data)
                }
              }
            }
            
            // 连接音频处理节点
            source.connect(this.audioProcessor)
            // AudioWorkletNode不需要连接到destination，只需要处理数据
            console.log('AudioWorkletNode创建成功')
          } catch (workletError) {
            console.error('创建AudioWorkletNode失败，使用备用方案:', workletError)
            // 如果AudioWorkletNode创建失败，回退到ScriptProcessorNode
            this.createScriptProcessorFallback(source)
          }
        } else {
          // 如果worklet加载失败，使用备用方案
          console.warn('AudioWorklet加载失败，使用备用方案')
          this.createScriptProcessorFallback(source)
        }
      } catch (error) {
        console.error('音频处理初始化失败:', error)
        this.stopRecording()
      }
    },
    // 创建ScriptProcessorNode作为备用方案
    createScriptProcessorFallback(source) {
      const bufferSize = 4096
      this.audioProcessor = this.audioContext.createScriptProcessor(bufferSize, 1, 1)
      
      this.audioProcessor.onaudioprocess = (event) => {
        if (!this.isRecording || !this.websocket || this.websocket.readyState !== WebSocket.OPEN) {
          return
        }
        
        const inputData = event.inputBuffer.getChannelData(0)
        const pcmData = new Int16Array(inputData.length)
        for (let i = 0; i < inputData.length; i++) {
          const s = Math.max(-1, Math.min(1, inputData[i]))
          pcmData[i] = s < 0 ? s * 0x8000 : s * 0x7FFF
        }
        
        this.websocket.send(pcmData.buffer)
      }
      
      source.connect(this.audioProcessor)
      this.audioProcessor.connect(this.audioContext.destination)
    },
    // 初始化面板宽度
    initPanelWidths() {
      const savedLeftWidth = localStorage.getItem('aitest_left_panel_width')
      const savedRightWidth = localStorage.getItem('aitest_right_panel_width')
      
      if (savedLeftWidth && savedRightWidth) {
        this.leftPanelWidth = parseInt(savedLeftWidth, 10)
        this.rightPanelWidth = parseInt(savedRightWidth, 10)
      } else {
        // 默认左侧60%，右侧40%，减去分隔条宽度和间距
        const containerWidth = this.$refs.contentLayout?.offsetWidth || window.innerWidth - 32
        const resizerWidth = 8
        const gap = 16
        const totalWidth = containerWidth - resizerWidth - gap * 2
        this.leftPanelWidth = Math.floor(totalWidth * 0.6)
        this.rightPanelWidth = Math.floor(totalWidth * 0.4)
        this.savePanelWidths()
      }
    },
    // 保存面板宽度到localStorage
    savePanelWidths() {
      localStorage.setItem('aitest_left_panel_width', this.leftPanelWidth.toString())
      localStorage.setItem('aitest_right_panel_width', this.rightPanelWidth.toString())
    },
    // 处理窗口大小变化
    handleWindowResize() {
      if (!this.isResizing) {
        // 按比例调整宽度
        const containerWidth = this.$refs.contentLayout?.offsetWidth || window.innerWidth - 32
        const resizerWidth = 8
        const gap = 16
        const totalWidth = containerWidth - resizerWidth - gap * 2
        const leftRatio = this.leftPanelWidth / (this.leftPanelWidth + this.rightPanelWidth)
        const rightRatio = this.rightPanelWidth / (this.leftPanelWidth + this.rightPanelWidth)
        this.leftPanelWidth = Math.floor(totalWidth * leftRatio)
        this.rightPanelWidth = Math.floor(totalWidth * rightRatio)
        this.savePanelWidths()
      }
    },
    // 开始拖动
    handleResizeStart(event) {
      event.preventDefault()
      this.isResizing = true
      this.resizeStartX = event.touches ? event.touches[0].clientX : event.clientX
      this.resizeStartLeftWidth = this.leftPanelWidth
      this.resizeStartRightWidth = this.rightPanelWidth
      
      document.addEventListener('mousemove', this.handleResizeMove)
      document.addEventListener('mouseup', this.handleResizeEnd)
      document.addEventListener('touchmove', this.handleResizeMove)
      document.addEventListener('touchend', this.handleResizeEnd)
      document.body.style.cursor = 'col-resize'
      document.body.style.userSelect = 'none'
    },
    // 拖动中
    handleResizeMove(event) {
      if (!this.isResizing) return
      
      const currentX = event.touches ? event.touches[0].clientX : event.clientX
      const deltaX = currentX - this.resizeStartX
      
      const containerWidth = this.$refs.contentLayout?.offsetWidth || window.innerWidth - 32
      const resizerWidth = 8
      const gap = 16
      const minPanelWidth = 300 // 最小面板宽度
      const maxPanelWidth = containerWidth - resizerWidth - gap * 2 - minPanelWidth
      
      let newLeftWidth = this.resizeStartLeftWidth + deltaX
      let newRightWidth = this.resizeStartRightWidth - deltaX
      
      // 限制最小和最大宽度
      if (newLeftWidth < minPanelWidth) {
        newLeftWidth = minPanelWidth
        newRightWidth = containerWidth - resizerWidth - gap * 2 - minPanelWidth
      } else if (newRightWidth < minPanelWidth) {
        newRightWidth = minPanelWidth
        newLeftWidth = containerWidth - resizerWidth - gap * 2 - minPanelWidth
      } else if (newLeftWidth > maxPanelWidth) {
        newLeftWidth = maxPanelWidth
        newRightWidth = minPanelWidth
      } else if (newRightWidth > maxPanelWidth) {
        newRightWidth = maxPanelWidth
        newLeftWidth = minPanelWidth
      }
      
      this.leftPanelWidth = newLeftWidth
      this.rightPanelWidth = newRightWidth
    },
    // 结束拖动
    handleResizeEnd() {
      if (this.isResizing) {
        this.isResizing = false
        this.savePanelWidths()
        this.removeResizeListeners()
      }
    },
    // 连接TODO LIST WebSocket
    connectTodoWebSocket() {
      try {
        const wsUrl = getWsUrl()
        const ws = new WebSocket(wsUrl)

        ws.onopen = () => {
          console.log('TODO LIST WebSocket连接已建立')
          this.todoWebSocket = ws
          if (this.currentTodoSessionId) {
            this.checkRq2TimingPending(this.currentTodoSessionId).catch(() => {})
          }
        }

        ws.onmessage = (event) => {
          const data = event.data

          // 跳过非JSON消息（FRAME:、ROBOT_STAT、PING、PONG等）
          if (!data || data.startsWith('FRAME:') || data.startsWith('ROBOT_STAT') ||
              data === 'PING' || data === 'PONG') {
            return
          }

          try {
            const message = JSON.parse(data)

            if (message.type === 'rq2_timing_pending' && message.data) {
              this.handleRq2TimingPending(message.data)
              return
            }

            // 处理LLM测试进度消息
            if (message.type === 'llm_test_progress' && message.data) {
              const { session_id, step_number, stage, timestamp, keyboard_step, ...restData } = message.data

              // 查找关联的聊天会话（通过 test_session_id 匹配）
              const chatSession = this.chatSessions.find(s => s.test_session_id === session_id)
              if (!chatSession) return
              const chatSessionId = chatSession.session_id

              // 更新当前测试会话ID（用于停止操作）
              this.currentTodoSessionId = session_id

              console.log('[LLM Test Progress]', stage, restData, 'chatSession:', chatSessionId)
                console.log('[LLM Test Progress]', stage, restData)

                // 处理键盘输入子步骤
                if (stage.startsWith('keyboard_')) {
                  const baseStage = stage.replace('keyboard_', '')
                  const stepLabel = keyboard_step ? `步骤 ${step_number}.${keyboard_step}` : `步骤 ${step_number}`

                  if (baseStage === 'thinking') {
                    // 键盘输入：正在思考
                    this.addOrUpdateProgressMessage(session_id, step_number, `keyboard_thinking_${keyboard_step}`, {
                      content: `⌨️ ${stepLabel}：${restData.message || '正在分析屏幕并决策键盘操作...'}`,
                      type: 'progress_keyboard_thinking'
                    })
                  } else if (baseStage === 'parsed') {
                    // 键盘输入：已解析
                    const thought = restData.thought || ''
                    const action = restData.action || ''
                    const actionType = restData.action_type || ''

                    this.addOrUpdateProgressMessage(session_id, step_number, `keyboard_parsed_${keyboard_step}`, {
                      thought: thought,
                      action: action,
                      actionType: actionType,
                      content: `⌨️ ${stepLabel}\n💭 ${thought}\n🎯 ${action}`,
                      type: 'progress_keyboard_parsed'
                    })
                  } else if (baseStage === 'executing') {
                    // 键盘输入：正在执行
                    this.addOrUpdateProgressMessage(session_id, step_number, `keyboard_executing_${keyboard_step}`, {
                      content: `⌨️ ${stepLabel}：⏳ ${restData.message || '正在执行...'}`,
                      type: 'progress_keyboard_executing'
                    })
                  } else if (baseStage === 'executed') {
                    // 键盘输入：执行完成
                    const resultMsg = restData.message || (restData.success ? '执行成功' : '执行失败')
                    this.addOrUpdateProgressMessage(session_id, step_number, `keyboard_executed_${keyboard_step}`, {
                      content: `⌨️ ${stepLabel}：${resultMsg}`,
                      type: 'progress_keyboard_executed',
                      success: restData.success
                    })
                  } else if (baseStage === 'completed') {
                    // 键盘输入：完成
                    this.addOrUpdateProgressMessage(session_id, step_number, `keyboard_completed_${keyboard_step}`, {
                      content: `⌨️ 键盘输入完成：${restData.message || '成功'}`,
                      type: 'progress_keyboard_completed'
                    })
                  } else if (baseStage === 'error') {
                    // 键盘输入：错误
                    this.addOrUpdateProgressMessage(session_id, step_number, `keyboard_error_${keyboard_step}`, {
                      content: `⌨️ 键盘输入错误：${restData.message || '未知错误'}`,
                      type: 'progress_keyboard_error'
                    })
                  }
                }
                // 处理普通步骤
                else if (stage === 'thinking') {
                  // 正在思考：添加或更新思考消息
                  this.addOrUpdateProgressMessage(session_id, step_number, 'thinking', {
                    content: restData.message || '🤔 LLM 正在分析屏幕并决策下一步操作...',
                    type: 'progress_thinking'
                  })
                } else if (stage === 'parsed') {
                  // 显示 Thought 和 Action
                  const thought = restData.thought || ''
                  const action = restData.action || ''
                  const actionType = restData.action_type || ''

                  this.addOrUpdateProgressMessage(session_id, step_number, 'parsed', {
                    thought: thought,
                    action: action,
                    actionType: actionType,
                    content: `💭 思考：${thought}\n🎯 动作：${action}`,
                    type: 'progress_parsed'
                  })
                } else if (stage === 'executing') {
                  // 正在执行
                  this.addOrUpdateProgressMessage(session_id, step_number, 'executing', {
                    content: `⏳ ${restData.message || '正在执行...'}`,
                    type: 'progress_executing'
                  })
                } else if (stage === 'executed') {
                  // 执行完成（后端已经在 message 中包含了对勾）
                  const resultMsg = restData.message || (restData.success ? '执行成功' : '执行失败')
                  this.addOrUpdateProgressMessage(session_id, step_number, 'executed', {
                    content: resultMsg,
                    type: 'progress_executed',
                    success: restData.success
                  })
                } else if (stage === 'completed') {
                  // 任务完成
                  const candidateId = restData.distillation_candidate_id || null
                  this.addOrUpdateProgressMessage(session_id, step_number, 'completed', {
                    content: restData.message || '任务完成',
                    type: 'progress_completed',
                    distillationEligible: Boolean(restData.distillation_eligible),
                    distillationCandidateId: candidateId,
                    distillationClickCount: restData.distillation_click_count || 0,
                    distillationWaitCount: restData.distillation_wait_count || 0,
                    actionVerifierValid: Boolean(restData.action_verifier_valid),
                    actionVerifierReason: restData.action_verifier_reason || '',
                    actionVerifierProvider: restData.action_verifier_provider || ''
                  })
                  if (candidateId) {
                    this.loadRealTrajectoryCandidate(candidateId)
                  }
                  // 清除 loading 状态，允许发送新命令
                  this.loading = false
                  this.loadingMessage = '正在思考中...'
                  this.loadingStage = 'thinking'
                } else if (stage === 'error') {
                  // 发生错误
                  this.addOrUpdateProgressMessage(session_id, step_number, 'error', {
                    content: restData.error_message || '未知错误',
                    type: 'progress_error'
                  })
                  // 清除 loading 状态，允许发送新命令
                  this.loading = false
                  this.loadingMessage = '正在思考中...'
                  this.loadingStage = 'thinking'
                }
              }

            // 处理TODO LIST更新消息
            if (message.type === 'todo_list_update' && message.data) {
              const { session_id, level, message: msg, steps, status } = message.data

              // 查找关联的聊天会话
              const chatSession = this.chatSessions.find(s => s.test_session_id === session_id)
              if (!chatSession) return
              const chatSessionId = chatSession.session_id
              const sessionMessages = this.sessionMessages[chatSessionId]
              if (!sessionMessages) return

              // 找到最后一条包含todoSession的消息并更新
              const lastTodoMessage = [...sessionMessages].reverse().find(m => m.todoSession)

              if (lastTodoMessage) {
                lastTodoMessage.todoSession = {
                  ...lastTodoMessage.todoSession,
                  steps: steps,
                  status: status
                }

                // 根据状态更新消息内容
                if (status === 'completed') {
                  const completedSteps = steps.filter(s => s.status === 'completed').length
                  lastTodoMessage.content = `✅ 任务执行完成！（共 ${completedSteps}/${steps.length} 个步骤）`
                } else if (status === 'failed') {
                  lastTodoMessage.content = `❌ 任务执行失败`
                } else if (status === 'cancelled') {
                  lastTodoMessage.content = `⏹️ 任务已取消`
                }

                // 如果当前正在查看这个会话，停止loading
                if (this.currentChatSessionId === chatSessionId) {
                  if (status === 'completed' || status === 'failed' || status === 'cancelled') {
                    this.loading = false
                    this.loadingMessage = '正在思考中...'
                    this.loadingStage = 'thinking'
                  }
                }
              }
            }
          } catch (error) {
            console.error('解析TODO LIST WebSocket消息失败:', error)
          }
        }

        ws.onerror = (error) => {
          console.error('TODO LIST WebSocket错误:', error)
        }

        ws.onclose = () => {
          console.log('TODO LIST WebSocket连接已关闭')
          this.todoWebSocket = null

          // 5秒后重连（保存定时器以便清理）
          this.todoReconnectTimer = setTimeout(() => {
            if (!this.todoWebSocket) {
              this.connectTodoWebSocket()
            }
            this.todoReconnectTimer = null
          }, 5000)
        }
      } catch (error) {
        console.error('创建TODO LIST WebSocket连接失败:', error)
      }
    },
    // 获取TODO进度
    getTodoProgress(todoSession) {
      if (!todoSession || !todoSession.steps) return '0/0'

      const completed = todoSession.steps.filter(s => s.status === 'completed').length
      const total = todoSession.steps.length
      return `${completed}/${total}`
    },
    // 获取步骤状态图标
    getStepStatusIcon(status) {
      const icons = {
        'pending': '⏳',
        'in_progress': '⚙️',
        'completed': '✅',
        'failed': '❌',
        'cancelled': '⏹️'
      }
      return icons[status] || '⏳'
    },
    // 获取 LLM 测试状态文本
    getLLMTestStatusText(status) {
      const statusText = {
        'running': '执行中',
        'completed': '已完成',
        'failed': '已失败'
      }
      return statusText[status] || '执行中'
    },
    // 获取阶段标签
    getStageLabel(stage) {
      // 处理键盘输入子步骤
      if (stage.startsWith('keyboard_thinking_')) {
        return `键盘输入（第 ${stage.split('_').pop()} 步）- 思考中`
      } else if (stage.startsWith('keyboard_parsed_')) {
        return `键盘输入（第 ${stage.split('_').pop()} 步）- 已解析`
      } else if (stage.startsWith('keyboard_executing_')) {
        return `键盘输入（第 ${stage.split('_').pop()} 步）- 执行中`
      } else if (stage.startsWith('keyboard_executed_')) {
        return `键盘输入（第 ${stage.split('_').pop()} 步）- 执行完成`
      } else if (stage.startsWith('keyboard_completed_')) {
        return `键盘输入（第 ${stage.split('_').pop()} 步）- 完成`
      } else if (stage.startsWith('keyboard_error_')) {
        return `键盘输入（第 ${stage.split('_').pop()} 步）- 错误`
      }

      // 普通步骤
      const stageLabels = {
        'thinking': '思考中',
        'parsed': '已解析',
        'executing': '执行中',
        'executed': '执行完成',
        'completed': '任务完成',
        'error': '错误'
      }
      return stageLabels[stage] || stage
    },
    // 截断文本
    truncateText(text, maxLength) {
      if (!text) return ''
      if (text.length <= maxLength) return text
      return text.substring(0, maxLength) + '...'
    },
    // 移除拖动监听器
    removeResizeListeners() {
      document.removeEventListener('mousemove', this.handleResizeMove)
      document.removeEventListener('mouseup', this.handleResizeEnd)
      document.removeEventListener('touchmove', this.handleResizeMove)
      document.removeEventListener('touchend', this.handleResizeEnd)
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
    }
  },
  // 组件销毁时清理资源
  beforeUnmount() {
    this.stopRecording()
    this.stopUogCapturePolling()
    window.removeEventListener('resize', this.handleWindowResize)
    this.removeResizeListeners()

    // 清理全局事件监听器（关键修复！防止内存泄漏）
    if (this.globalEventListeners && this.globalEventListeners.length > 0) {
      console.log('[AITest] Cleaning up', this.globalEventListeners.length, 'global event listeners')
      this.globalEventListeners.forEach(handler => {
        document.removeEventListener('mouseup', handler)
        document.removeEventListener('touchend', handler)
        document.removeEventListener('touchcancel', handler)
      })
      this.globalEventListeners = []
    }

    // 清理滚动动画帧
    if (this._scrollRAF) {
      cancelAnimationFrame(this._scrollRAF)
      this._scrollRAF = null
    }

    // 页面卸载时再真正关闭语音识别 WebSocket
    if (this.websocket) {
      try {
        if (this.websocket.readyState !== WebSocket.CLOSED) {
          this.websocket.close()
        }
      } catch (e) {
        console.error('关闭语音识别 WebSocket 失败:', e)
      } finally {
        this.websocket = null
      }
    }

    // 关闭TODO LIST WebSocket
    if (this.todoWebSocket) {
      console.log('[AITest] Closing TODO LIST WebSocket, readyState:', this.todoWebSocket.readyState)

      // ⚠️ 关键修复：先移除onclose处理器，防止重连！
      this.todoWebSocket.onclose = null
      this.todoWebSocket.onerror = null

      try {
        if (this.todoWebSocket.readyState !== WebSocket.CLOSED) {
          this.todoWebSocket.close()
        }
      } catch (e) {
        console.error('关闭TODO LIST WebSocket 失败:', e)
      } finally {
        this.todoWebSocket = null
      }
      console.log('[AITest] TODO LIST WebSocket closed and nulled')
    }

    // 清理TODO LIST WebSocket重连定时器（关键修复！）
    if (this.todoReconnectTimer) {
      console.log('[AITest] Clearing TODO reconnect timer')
      clearTimeout(this.todoReconnectTimer)
      this.todoReconnectTimer = null
    }

    // 关闭提示音 AudioContext
    if (this.beepContext) {
      try {
        if (this.beepContext.state !== 'closed') {
          this.beepContext.close()
        }
      } catch (e) {
        console.error('关闭提示音 AudioContext 失败:', e)
      } finally {
        this.beepContext = null
      }
    }
    console.log('[AITest] beforeUnmount completed')
  }
}
</script>

<style scoped>
.aitest-container {
  padding: var(--spacing-sm);
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  position: relative;
  height: 100%;
  overflow: hidden;
  background: linear-gradient(135deg, #f5f7fa 0%, #c3cfe2 100%);
  z-index: 1;
  width: 100%;
}

.page-header {
  margin-bottom: var(--spacing-sm);
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: var(--header-padding);
  background: var(--header-bg);
  border-radius: var(--radius-lg);
  box-shadow: 0 6px 20px rgba(102, 126, 234, 0.2);
  flex-shrink: 0;
}

.header-left {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
}

.page-header h2 {
  font-size: var(--font-size-2xl);
  font-weight: var(--font-weight-bold);
  color: #ffffff;
  margin: 0;
  text-shadow: 0 2px 4px rgba(0, 0, 0, 0.2);
}

.content-layout {
  flex: 1;
  display: flex;
  gap: var(--spacing-lg);
  min-height: 0;
  align-items: stretch;
  position: relative;
}

.left-panel {
  flex-shrink: 0;
  min-width: 300px;
  display: flex;
  flex-direction: column;
  background: var(--bg-primary);
  border-radius: var(--radius-lg);
  box-shadow: var(--card-shadow);
  padding: var(--spacing-lg);
  overflow: hidden;
}

.right-panel {
  flex-shrink: 0;
  min-width: 300px;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: var(--bg-primary);
  border-radius: var(--radius-lg);
  box-shadow: var(--card-shadow);
  padding: var(--spacing-lg);
  box-sizing: border-box;
  overflow: hidden;
}

.resizer {
  width: 8px;
  flex-shrink: 0;
  cursor: col-resize;
  background: linear-gradient(135deg, #e2e8f0 0%, #cbd5e1 100%);
  border-radius: var(--radius-sm);
  position: relative;
  transition: background var(--transition-base);
  user-select: none;
  touch-action: none;
}

.resizer:hover {
  background: linear-gradient(135deg, var(--primary-color-start) 0%, var(--primary-color-end) 100%);
}

.resizer::before {
  content: '';
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  width: 2px;
  height: 40px;
  background: rgba(255, 255, 255, 0.6);
  border-radius: 1px;
}

.resizer:hover::before {
  background: rgba(255, 255, 255, 0.9);
}

.chat-header {
  padding-bottom: var(--spacing-md);
  border-bottom: 2px solid var(--border-color);
  margin-bottom: var(--spacing-md);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--spacing-sm);
}

.chat-header h3 {
  margin: 0;
  font-size: var(--font-size-xl);
  font-weight: var(--font-weight-semibold);
  background: linear-gradient(135deg, var(--primary-color-start) 0%, var(--primary-color-end) 100%);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  background-clip: text;
}

.chat-body {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.chat-messages {
  flex: 1;
  overflow-y: auto;
  padding: var(--spacing-md) 0;
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
  min-height: 0;
  /* 移动端性能优化 */
  -webkit-overflow-scrolling: touch; /* iOS平滑滚动 */
  will-change: scroll-position; /* 提示浏览器滚动会变化 */
}

/* 自定义滚动条样式 */
.chat-messages::-webkit-scrollbar {
  width: 6px;
}

.chat-messages::-webkit-scrollbar-track {
  background: #f1f5f9;
  border-radius: 3px;
}

.chat-messages::-webkit-scrollbar-thumb {
  background: #cbd5e1;
  border-radius: 3px;
}

.chat-messages::-webkit-scrollbar-thumb:hover {
  background: #94a3b8;
}

.chat-message {
  display: flex;
  max-width: 100%;
  /* 移动端渲染优化：跳过不可见内容的渲染 */
  content-visibility: auto;
  contain-intrinsic-size: auto 100px; /* 预估消息高度 */
}

.chat-message.user {
  justify-content: flex-end;
}

.chat-message.assistant {
  justify-content: flex-start;
}

.chat-bubble {
  max-width: 90%;
  padding: 12px 16px;
  border-radius: 12px;
  font-size: 14px;
  line-height: 1.6;
  box-sizing: border-box;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
  transition: all 0.2s ease;
}

.chat-bubble:hover {
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
}

.chat-bubble.loading {
  opacity: 0.8;
  font-style: italic;
}

.chat-message.user .chat-bubble {
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  color: #ffffff;
  border-bottom-right-radius: 4px;
}

.chat-message.assistant .chat-bubble {
  background: linear-gradient(135deg, #f8fafc 0%, #f1f5f9 100%);
  color: #1e293b;
  border: 1px solid #e2e8f0;
  border-bottom-left-radius: 4px;
}

.chat-role {
  font-size: 11px;
  margin-bottom: 4px;
  opacity: 0.9;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.chat-content {
  white-space: pre-wrap;
  word-break: break-word;
  display: flex;
  align-items: center;
  gap: 4px;
}

.audio-duration {
  font-weight: 500;
}

.chat-input-area {
  border-top: 2px solid #e2e8f0;
  padding-top: 12px;
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.voice-control-input {
  width: 100%;
}

.btn-voice-record {
  width: 100%;
  padding: 16px;
  border: none;
  border-radius: 12px;
  background: linear-gradient(135deg, #10b981 0%, #059669 100%);
  color: white;
  font-size: 16px;
  font-weight: 600;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  transition: all 0.3s ease;
  box-shadow: 0 4px 12px rgba(16, 185, 129, 0.3);
}

.btn-voice-record:hover:not(:disabled) {
  background: linear-gradient(135deg, #059669 0%, #047857 100%);
  transform: translateY(-2px);
  box-shadow: 0 6px 16px rgba(16, 185, 129, 0.4);
}

.btn-voice-record:active:not(:disabled) {
  transform: translateY(0);
}

.btn-voice-record.recording {
  background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%);
  box-shadow: 0 4px 12px rgba(239, 68, 68, 0.4);
  animation: pulse 1s infinite;
}

.btn-voice-record:disabled {
  background: #ccc;
  cursor: not-allowed;
}

@keyframes pulse {
  0%, 100% { transform: scale(1); }
  50% { transform: scale(1.02); }
}

.input-wrapper {
  position: relative;
  display: flex;
  align-items: flex-end;
}

.chat-input {
  width: 100%;
  min-height: 80px;
  max-height: 160px;
  resize: vertical;
  padding: 12px 14px;
  padding-right: 48px;
  font-size: 14px;
  border-radius: 12px;
  border: 1px solid #e2e8f0;
  outline: none;
  box-sizing: border-box;
  background: #ffffff;
  transition: all 0.3s ease;
  font-family: inherit;
}

.chat-input:hover {
  border-color: #cbd5e1;
}

.chat-input:focus {
  border-color: #667eea;
  box-shadow: 0 0 0 3px rgba(102, 126, 234, 0.1);
}

.btn-stop {
  position: absolute;
  right: 56px;
  bottom: 10px;
  width: 36px;
  height: 36px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background-color: var(--danger-light);
  color: var(--danger-color);
  cursor: pointer;
  border-radius: var(--radius-md);
  transition: all var(--transition-slow);
  z-index: 1;
  box-shadow: var(--shadow-sm);
  opacity: 0;
  pointer-events: none;
  touch-action: none;
  -webkit-touch-callout: none;
  -webkit-user-select: none;
  user-select: none;
  -webkit-tap-highlight-color: transparent;
}

.btn-stop.visible {
  opacity: 1;
  pointer-events: auto;
}

.btn-stop:hover:not(:disabled) {
  background: linear-gradient(135deg, var(--danger-light) 0%, #fecaca 100%);
  color: var(--danger-hover);
  transform: translateY(-2px);
  box-shadow: var(--shadow-danger);
}

.btn-stop:active:not(:disabled) {
  transform: translateY(0);
}

.btn-stop:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.btn-mic {
  position: absolute;
  right: 10px;
  bottom: 10px;
  width: 36px;
  height: 36px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background-color: var(--bg-secondary);
  color: var(--text-tertiary);
  cursor: pointer;
  border-radius: var(--radius-md);
  transition: all var(--transition-slow);
  z-index: 1;
  box-shadow: var(--shadow-sm);
  touch-action: none;
  -webkit-touch-callout: none;
  -webkit-user-select: none;
  user-select: none;
  -webkit-tap-highlight-color: transparent;
}

.btn-mic:hover:not(:disabled) {
  background: linear-gradient(135deg, var(--primary-color-start) 0%, var(--primary-color-end) 100%);
  color: #ffffff;
  transform: translateY(-2px);
  box-shadow: var(--shadow-primary);
}

.btn-mic:active:not(:disabled) {
  transform: translateY(0);
}

.btn-mic:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.btn-mic.recording {
  background: linear-gradient(135deg, var(--danger-light) 0%, #fecaca 100%);
  color: var(--danger-color);
  box-shadow: var(--shadow-danger);
  animation: pulse 1.5s ease-in-out infinite;
}

.btn-mic.recording:hover {
  background: linear-gradient(135deg, #fecaca 0%, #fca5a5 100%);
}

@keyframes pulse {
  0%, 100% {
    opacity: 1;
  }
  50% {
    opacity: 0.6;
  }
}


.chat-actions {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 12px;
}

.voice-control-checkbox {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: #475569;
  cursor: pointer;
  padding: 6px 12px;
  border-radius: 8px;
  transition: all 0.2s ease;
}

.voice-control-checkbox:hover {
  background: #f8fafc;
  color: #1e293b;
}

.voice-control-checkbox input {
  cursor: pointer;
  width: 16px;
  height: 16px;
}

.btn-send {
  padding: 10px var(--spacing-2xl);
  border-radius: var(--radius-md);
  border: none;
  background: linear-gradient(135deg, var(--primary-color-start) 0%, var(--primary-color-end) 100%);
  color: #ffffff;
  font-size: var(--font-size-base);
  font-weight: var(--font-weight-medium);
  cursor: pointer;
  transition: all var(--transition-slow);
  box-shadow: var(--shadow-primary);
}

.btn-send:hover:not(:disabled) {
  transform: translateY(-2px);
  box-shadow: var(--shadow-primary-hover);
}

.btn-send:active:not(:disabled) {
  transform: translateY(0);
}

.btn-send:disabled {
  background: linear-gradient(135deg, var(--border-color) 0%, var(--text-disabled) 100%);
  cursor: not-allowed;
  box-shadow: none;
}

/* 执行计划展示样式 */
.todo-status {
  margin-top: 8px;
  padding: 10px 14px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  font-size: 13px;
}

.todo-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid #e2e8f0;
}

.todo-title {
  font-weight: 600;
  color: #475569;
  font-size: 13px;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.todo-progress {
  font-size: 12px;
  color: #64748b;
  background: #e2e8f0;
  padding: 3px 8px;
  border-radius: 4px;
}

.todo-steps-mini {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 250px;
  overflow-y: auto;
}

.todo-step-mini {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  background: #ffffff;
  border-radius: 6px;
  border: 1px solid #e2e8f0;
  transition: all 0.2s ease;
  font-size: 12px;
}

.todo-step-mini:hover {
  background: #f1f5f9;
}

.todo-step-mini.status-pending {
  border-left: 3px solid #94a3b8;
}

.todo-step-mini.status-in_progress {
  border-left: 3px solid #3b82f6;
  background: #eff6ff;
}

.todo-step-mini.status-completed {
  border-left: 3px solid #22c55e;
  background: #f0fdf4;
  opacity: 0.7;
}

.todo-step-mini.status-failed {
  border-left: 3px solid #ef4444;
  background: #fef2f2;
}

.todo-step-mini.status-cancelled {
  border-left: 3px solid #f59e0b;
  background: #fffbeb;
  opacity: 0.6;
}

.step-number {
  font-weight: 600;
  color: #64748b;
  min-width: 20px;
  text-align: center;
  font-size: 11px;
}

.step-desc {
  flex: 1;
  color: #334155;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.step-status {
  font-size: 12px;
  min-width: 18px;
  text-align: center;
}

/* 子步骤进度显示 */
.sub-steps-progress {
  display: flex;
  gap: 4px;
  margin-left: 8px;
  align-items: center;
}

.sub-step-item {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  transition: all 0.2s ease;
}

.sub-step-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background-color: #94a3b8;
}

.sub-step-item.status-pending .sub-step-dot {
  background-color: #94a3b8;
}

.sub-step-item.status-in_progress .sub-step-dot {
  background-color: #3b82f6;
  animation: pulse 1.5s ease-in-out infinite;
}

.sub-step-item.status-completed .sub-step-dot {
  background-color: #22c55e;
}

.sub-step-item.status-failed .sub-step-dot {
  background-color: #ef4444;
}

/* LLM 测试进度时间线样式 */
.llm-test-progress {
  margin-top: 8px;
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  font-size: 13px;
}

.llm-test-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
  padding-bottom: 8px;
  border-bottom: 1px solid #e2e8f0;
}

.llm-test-title {
  font-weight: 600;
  color: #475569;
  font-size: 13px;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.llm-test-status {
  font-size: 11px;
  color: #fff;
  padding: 3px 8px;
  border-radius: 4px;
  font-weight: 500;
}

.llm-test-status.status-running {
  background: #3b82f6;
}

.llm-test-status.status-completed {
  background: #22c55e;
}

.llm-test-status.status-failed {
  background: #ef4444;
}

.llm-test-timeline {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 500px;
  overflow-y: auto;
  padding-right: 8px;
  /* 自定义滚动条样式 */
  scrollbar-width: thin;
  scrollbar-color: #cbd5e1 #f1f5f9;
}

.llm-test-timeline::-webkit-scrollbar {
  width: 6px;
}

.llm-test-timeline::-webkit-scrollbar-track {
  background: #f1f5f9;
  border-radius: 3px;
}

.llm-test-timeline::-webkit-scrollbar-thumb {
  background: #cbd5e1;
  border-radius: 3px;
}

.llm-test-timeline::-webkit-scrollbar-thumb:hover {
  background: #94a3b8;
}

.timeline-item {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  position: relative;
}

.timeline-marker {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #cbd5e1;
  border: 2px solid #fff;
  box-shadow: 0 0 0 2px #cbd5e1;
  flex-shrink: 0;
  margin-top: 4px;
}

.timeline-item.stage-thinking .timeline-marker,
.timeline-item.stage-parsed .timeline-marker,
.timeline-item.stage-executing .timeline-marker {
  background: #3b82f6;
  box-shadow: 0 0 0 2px #3b82f6;
  animation: pulse 1.5s ease-in-out infinite;
}

.timeline-item.stage-executed .timeline-marker {
  background: #22c55e;
  box-shadow: 0 0 0 2px #22c55e;
}

.timeline-item.stage-completed .timeline-marker {
  background: #22c55e;
  box-shadow: 0 0 0 2px #22c55e;
}

.timeline-item.stage-error .timeline-marker {
  background: #ef4444;
  box-shadow: 0 0 0 2px #ef4444;
}

.timeline-content {
  flex: 1;
  min-width: 0;
  width: 100%;
}

.timeline-step {
  font-size: 11px;
  font-weight: 600;
  color: #94a3b8;
  margin-bottom: 4px;
}

.timeline-text {
  font-size: 12px;
  color: #334155;
  line-height: 1.6;
  word-wrap: break-word;
  white-space: pre-wrap;
  overflow-wrap: break-word;
}

.timeline-thought {
  color: #475569;
  margin-bottom: 4px;
  font-style: italic;
}

.timeline-action {
  color: #3b82f6;
  font-weight: 500;
  margin-top: 4px;
}

.timeline-action-type {
  font-size: 11px;
  color: #64748b;
  margin-top: 2px;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.timeline-text.completed {
  color: #22c55e;
  font-weight: 500;
}

.timeline-text.error {
  color: #ef4444;
}

.trajectory-collector {
  margin-top: 12px;
  padding: 10px;
  color: #334155;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
}

.trajectory-title {
  margin-bottom: 6px;
  font-weight: 700;
}

.trajectory-task,
.trajectory-status,
.trajectory-execution {
  margin-top: 4px;
  font-size: 12px;
}

.trajectory-steps {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
  margin-top: 8px;
}

.trajectory-step {
  padding: 6px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  font-size: 12px;
}

.trajectory-step img {
  display: block;
  width: 100%;
  max-height: 140px;
  margin-bottom: 5px;
  object-fit: contain;
  background: #0f172a;
  border-radius: 4px;
}

.trajectory-actions {
  display: flex;
  gap: 8px;
  margin-top: 10px;
}

.trajectory-actions button {
  padding: 6px 10px;
  border-radius: 5px;
  cursor: pointer;
}

.trajectory-actions button:disabled {
  cursor: wait;
  opacity: 0.6;
}

.trajectory-save {
  color: #fff;
  background: #16a34a;
  border: 1px solid #15803d;
}

.trajectory-discard {
  color: #475569;
  background: #fff;
  border: 1px solid #94a3b8;
}

.trajectory-status.saved {
  color: #15803d;
}

.trajectory-status.discarded {
  color: #64748b;
}

.trajectory-status.error {
  color: #dc2626;
}

.uog-capture-card {
  margin: 10px 4px 16px;
  padding: 14px;
  border: 1px solid #93c5fd;
  border-radius: 10px;
  background: #f8fbff;
  color: #1e293b;
}

.uog-capture-header,
.uog-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.uog-capture-id {
  display: block;
  margin-top: 3px;
  color: #94a3b8;
  font-size: 10px;
  word-break: break-all;
}

.uog-status {
  flex: 0 0 auto;
  padding: 3px 8px;
  border-radius: 999px;
  background: #dbeafe;
  color: #1d4ed8;
  font-size: 12px;
}

.uog-status.review_required {
  background: #fef3c7;
  color: #92400e;
}

.uog-status.confirmed {
  background: #dcfce7;
  color: #166534;
}

.uog-status.failed,
.uog-status.expired {
  background: #fee2e2;
  color: #b91c1c;
}

.uog-stage {
  margin: 10px 0;
  color: #475569;
  font-size: 13px;
}

.uog-images {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.uog-images figure {
  margin: 0;
}

.uog-images img {
  display: block;
  width: 100%;
  min-height: 100px;
  object-fit: contain;
  border: 1px solid #cbd5e1;
  border-radius: 6px;
  background: #0f172a;
}

.uog-images figcaption {
  margin-top: 4px;
  color: #64748b;
  text-align: center;
  font-size: 12px;
}

.uog-summary-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin: 12px 0;
}

.uog-summary-grid > div {
  padding: 8px;
  border-radius: 6px;
  background: #fff;
}

.uog-summary-grid span,
.uog-summary-grid small {
  display: block;
  color: #64748b;
  font-size: 11px;
}

.uog-summary-grid b {
  display: block;
  margin: 3px 0;
  font-size: 13px;
}

.uog-warning,
.uog-error,
.uog-success,
.uog-muted {
  margin: 10px 0;
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.5;
}

.uog-warning {
  background: #fff7ed;
  color: #9a3412;
}

.uog-target-analysis {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 10px 0;
  font-size: 12px;
  color: #475569;
}

.uog-target-analysis button {
  padding: 7px 10px;
  border: 1px solid #f59e0b;
  border-radius: 5px;
  background: #fffbeb;
  color: #92400e;
  cursor: pointer;
}

.uog-target-analysis button:disabled {
  cursor: not-allowed;
  opacity: 0.65;
}

.uog-error {
  background: #fef2f2;
  color: #b91c1c;
}

.uog-success {
  background: #f0fdf4;
  color: #166534;
}

.uog-muted {
  background: #f1f5f9;
  color: #64748b;
}

.uog-confirm-form {
  display: flex;
  flex-direction: column;
  gap: 9px;
  margin-top: 12px;
}

.uog-form-row {
  display: grid;
  grid-template-columns: 68px minmax(0, 1fr);
  gap: 7px;
  align-items: center;
}

.uog-form-row label {
  color: #475569;
  font-size: 12px;
}

.uog-form-row .uog-text-input {
  grid-column: 2;
}

.uog-text-input {
  width: 100%;
  box-sizing: border-box;
  padding: 6px 8px;
  border: 1px solid #cbd5e1;
  border-radius: 4px;
  background: #fff;
  color: #334155;
}

.uog-actions {
  justify-content: flex-start;
  margin-top: 12px;
}

.uog-actions button,
.uog-error button {
  padding: 6px 10px;
  border: 1px solid #94a3b8;
  border-radius: 5px;
  background: #fff;
  color: #334155;
  cursor: pointer;
}

.uog-actions button:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.uog-actions .uog-primary {
  border-color: #2563eb;
  background: #2563eb;
  color: #fff;
}

/* 实验配置面板样式 */
.experiment-config {
  margin-bottom: 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  overflow: hidden;
}

.config-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 12px;
  background: #f1f5f9;
  cursor: pointer;
  font-size: 13px;
  font-weight: 600;
  color: #475569;
  user-select: none;
}

.config-header:hover {
  background: #e2e8f0;
}

.config-title {
  letter-spacing: 0.5px;
}

.config-toggle {
  font-size: 12px;
  color: #64748b;
}

.config-body {
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.config-row {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13px;
}

.config-hint {
  flex: 1;
  background: #fff7ed;
  border-left: 3px solid #f59e0b;
  border-radius: 3px;
  padding: 6px 8px;
  font-size: 12px;
  color: #92400e;
  line-height: 1.4;
}

.config-label {
  min-width: 70px;
  color: #475569;
  font-weight: 500;
}

.config-select {
  flex: 1;
  padding: 4px 8px;
  border: 1px solid #cbd5e1;
  border-radius: 4px;
  font-size: 13px;
  background: #fff;
  color: #334155;
}

.config-value {
  min-width: 30px;
  text-align: right;
  color: #64748b;
  font-size: 12px;
}

@keyframes pulse {
  0%, 100% {
    opacity: 1;
    transform: scale(1);
  }
  50% {
    opacity: 0.7;
    transform: scale(1.1);
  }
}
</style>
