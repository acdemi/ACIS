<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import DiagnosisForm from "./components/DiagnosisForm.vue";
import HistoryPanel from "./components/HistoryPanel.vue";
import ResultPanel from "./components/ResultPanel.vue";
import {
  ApiError,
  createSession,
  getDecision,
  getDecisions,
  getHealth,
  runDiagnosis as requestDiagnosis,
  sendFeedback,
  sendOutcome,
  uploadImage,
  type ApiHealth,
  type DecisionDetail,
  type DecisionSummary,
  type DiagnosisResult,
} from "./api";
import { demoCases, type DemoCase } from "./demoCases";

type ViewName = "diagnose" | "history";

const currentView = ref<ViewName>("diagnose");
const sidebarOpen = ref(false);
const sessionState = ref<"checking" | "ready" | "error">("checking");
const sessionError = ref("");
const apiHealth = ref<ApiHealth | null>(null);
const healthState = ref<"checking" | "ready" | "error">("checking");
const healthMessage = ref("正在检查 API 状态");
const healthError = ref("");
const diagnosisError = ref("");
const imageUploadError = ref("");
const historyError = ref("");
const isRunning = ref(false);
const isUploadingImage = ref(false);
const isLoadingHistory = ref(false);
const isCopying = ref(false);
const copyMessage = ref("");
const feedbackMessage = ref("");
const history = ref<DecisionSummary[]>([]);
const detail = ref<DecisionDetail | null>(null);
const diagnosis = ref<DiagnosisResult | null>(null);
const uploadedImage = ref<{ name: string; path: string } | null>(null);
const activeDemoId = ref("");

const selectedDemo = computed<DemoCase | null>(
  () => demoCases.find((item) => item.id === activeDemoId.value) ?? null,
);

function errorMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "发生意外错误，请稍后重试或检查服务日志。";
}

async function ensureSession(): Promise<void> {
  sessionState.value = "checking";
  sessionError.value = "";
  try {
    await createSession();
    sessionState.value = "ready";
  } catch (error) {
    sessionState.value = "error";
    sessionError.value = errorMessage(error);
  }
}

async function recoverConnection(): Promise<void> {
  await Promise.allSettled([ensureSession(), refreshHealth()]);
  if (sessionState.value === "ready") void loadHistory();
}

async function refreshHealth(): Promise<void> {
  healthState.value = "checking";
  healthMessage.value = "正在检查 API 状态";
  try {
    apiHealth.value = await getHealth();
    healthState.value = "ready";
    healthMessage.value = "API 已连接";
    healthError.value = "";
  } catch (error) {
    apiHealth.value = null;
    healthState.value = "error";
    healthMessage.value = "API 暂不可用";
    healthError.value = errorMessage(error);
  }
}

async function loadHistory(): Promise<void> {
  if (sessionState.value !== "ready") return;
  isLoadingHistory.value = true;
  historyError.value = "";
  try {
    history.value = await getDecisions();
  } catch (error) {
    historyError.value = errorMessage(error);
    if (error instanceof ApiError && error.status === 401) {
      sessionState.value = "error";
      sessionError.value = error.message;
    }
  } finally {
    isLoadingHistory.value = false;
  }
}

async function submitDiagnosis(payload: {
  query: string;
  demoId: string;
  useLlmJudge: boolean;
  useLlmCritic: boolean;
}): Promise<void> {
  diagnosisError.value = "";
  copyMessage.value = "";
  if (sessionState.value !== "ready") {
    diagnosisError.value = "本地会话尚未建立，请稍候或刷新页面重试。";
    return;
  }
  if (!payload.query.trim()) {
    diagnosisError.value = "请描述作物、症状或现场问题后再提交。";
    return;
  }
  if (payload.query.length > 4000) {
    diagnosisError.value = "输入内容超过 API 的 4000 字符限制，请精简后重试。";
    return;
  }

  activeDemoId.value = payload.demoId;
  isRunning.value = true;
  diagnosis.value = null;
  detail.value = null;
  try {
    diagnosis.value = await requestDiagnosis(payload.query, {
      useLlmJudge: payload.useLlmJudge,
      useLlmCritic: payload.useLlmCritic,
      imagePath: uploadedImage.value?.path,
    });
    await loadHistory();
  } catch (error) {
    diagnosisError.value = errorMessage(error);
  } finally {
    isRunning.value = false;
  }
}

async function stageDiagnosisImage(file: File): Promise<void> {
  uploadedImage.value = null;
  imageUploadError.value = "";
  if (sessionState.value !== "ready") {
    imageUploadError.value = "本地会话尚未建立，请稍候或刷新页面重试。";
    return;
  }

  isUploadingImage.value = true;
  try {
    const stagedImage = await uploadImage(file);
    uploadedImage.value = { name: file.name, path: stagedImage.image_path };
  } catch (error) {
    imageUploadError.value = errorMessage(error);
    if (error instanceof ApiError && error.status === 401) {
      sessionState.value = "error";
      sessionError.value = error.message;
    }
  } finally {
    isUploadingImage.value = false;
  }
}

function clearDiagnosisImage(): void {
  uploadedImage.value = null;
  imageUploadError.value = "";
}

function reportMarkdown(result: DiagnosisResult): string {
  const confidence = result.report.confidence?.score ?? result.confidence;
  const sources = result.report.knowledge_sources?.rag ?? [];
  return [
    `# ${result.report.crop?.label ?? "农业问题"}诊断报告`,
    "",
    `- 诊断结论：${result.decision}`,
    `- 置信度：${Math.round(confidence * 100)}%`,
    `- 风险等级：${result.report.risk ?? result.risk_level}`,
    `- Judge 模式：${result.judge_mode}`,
    `- Trace ID：${result.trace_id ?? result.report.request_id ?? "未提供"}`,
    "",
    "## 建议措施",
    ...(result.action_plan ?? []).map((item) => `- ${item}`),
    "",
    "## 知识来源",
    ...(sources.length
      ? sources.map((item) => `- ${item.title ?? item.source ?? item.id ?? "未命名来源"}`)
      : ["- 本次报告未提供 RAG 来源"]),
    "",
    ...(result.report.follow_up_questions?.length
      ? ["## 建议补充", ...result.report.follow_up_questions.map((item) => `- ${item}`)]
      : []),
  ].join("\n");
}

async function copyDiagnosis(): Promise<void> {
  if (!diagnosis.value) return;
  isCopying.value = true;
  copyMessage.value = "";
  try {
    await navigator.clipboard.writeText(reportMarkdown(diagnosis.value));
    copyMessage.value = "报告已复制到剪贴板。";
  } catch {
    copyMessage.value = "浏览器未授权剪贴板，请展开报告并手动复制。";
  } finally {
    isCopying.value = false;
  }
}

async function openDecision(item: DecisionSummary): Promise<void> {
  if (sessionState.value !== "ready") return;
  historyError.value = "";
  try {
    detail.value = await getDecision(item.id);
    diagnosis.value = null;
  } catch (error) {
    historyError.value = errorMessage(error);
  }
}

async function markFeedback(
  feedback: "correct" | "incorrect" | "partial",
  note = "",
): Promise<void> {
  if (sessionState.value !== "ready" || !detail.value) return;
  feedbackMessage.value = "";
  try {
    detail.value = await sendFeedback(detail.value.id, feedback, note);
    await loadHistory();
    feedbackMessage.value = "人工复核已保存。";
  } catch (error) {
    historyError.value = errorMessage(error);
  }
}

async function markOutcome(
  outcome: "有效" | "部分有效" | "无效",
  note = "",
): Promise<void> {
  if (sessionState.value !== "ready" || !detail.value) return;
  feedbackMessage.value = "";
  try {
    detail.value = await sendOutcome(detail.value.id, outcome, note);
    await loadHistory();
    feedbackMessage.value = "处置效果已保存，将用于经验回放。";
  } catch (error) {
    historyError.value = errorMessage(error);
  }
}

function startNewDiagnosis(): void {
  currentView.value = "diagnose";
  sidebarOpen.value = false;
  activeDemoId.value = "";
  diagnosis.value = null;
  detail.value = null;
  diagnosisError.value = "";
}

function showHistory(): void {
  currentView.value = "history";
  sidebarOpen.value = false;
  if (sessionState.value === "ready" && !history.value.length) void loadHistory();
}

function toggleSidebar(): void {
  sidebarOpen.value = !sidebarOpen.value;
}

function closeSidebar(): void {
  sidebarOpen.value = false;
}

function changeDemo(id: string): void {
  activeDemoId.value = id;
  diagnosis.value = null;
  diagnosisError.value = "";
}

onMounted(async () => {
  await Promise.allSettled([ensureSession(), refreshHealth()]);
  if (sessionState.value === "ready") void loadHistory();
});
</script>

<template>
  <div class="app-shell">
    <button class="sidebar-scrim" type="button" tabindex="-1" aria-hidden="true" :class="{ visible: sidebarOpen }" @click="closeSidebar"></button>
    <aside class="sidebar" :class="{ open: sidebarOpen }">
      <div class="brand-lockup">
        <span class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none"><path d="M12 20V9" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/><path d="M12 13C7.6 13 5.6 10.7 6.1 6.2 10.5 6.2 13.1 8.5 12.7 13.4Z" fill="currentColor" opacity=".86"/><path d="M12.3 16c.2-4.6 2.7-7.1 7.2-7-.1 4.6-2.7 7.1-7.2 7Z" fill="currentColor" opacity=".58"/></svg>
        </span>
        <div class="brand-copy"><strong>ACIS</strong><small>AGRICULTURAL INTELLIGENCE</small></div>
        <button class="sidebar-close" type="button" aria-label="关闭导航" @click="closeSidebar">×</button>
      </div>

      <p class="sidebar-label">工作空间</p>
      <nav class="primary-nav" aria-label="主导航">
        <button type="button" :class="{ active: currentView === 'diagnose' }" @click="startNewDiagnosis">
          <span class="nav-icon" aria-hidden="true"><svg viewBox="0 0 20 20" fill="none"><rect x="3" y="3" width="5.6" height="5.6" rx="1.2" stroke="currentColor" stroke-width="1.4"/><rect x="11.4" y="3" width="5.6" height="5.6" rx="1.2" stroke="currentColor" stroke-width="1.4"/><rect x="3" y="11.4" width="5.6" height="5.6" rx="1.2" stroke="currentColor" stroke-width="1.4"/><rect x="11.4" y="11.4" width="5.6" height="5.6" rx="1.2" stroke="currentColor" stroke-width="1.4"/></svg></span>
          <span class="nav-text">诊断工作台</span>
        </button>
        <button type="button" :class="{ active: currentView === 'history' }" @click="showHistory">
          <span class="nav-icon" aria-hidden="true"><svg viewBox="0 0 20 20" fill="none"><circle cx="10" cy="10" r="6.8" stroke="currentColor" stroke-width="1.4"/><path d="M10 6.2V10l2.7 1.8" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg></span>
          <span class="nav-text">历史记录</span>
          <small>{{ sessionState === 'ready' ? history.length : '—' }}</small>
        </button>
      </nav>

      <section class="sidebar-card system-card" aria-label="系统连接状态">
        <div class="sidebar-card-heading"><i :class="`state-${healthState}`"></i><strong>系统连接</strong><button type="button" aria-label="刷新系统状态" @click="refreshHealth">↻</button></div>
        <div class="system-row"><span>ACIS API</span><b :class="`text-${healthState}`">{{ healthMessage }}</b></div>
        <div class="system-row"><span>本地会话</span><b :class="`text-${sessionState}`">{{ sessionState === 'ready' ? '已建立' : sessionState === 'error' ? '失败' : '建立中' }}</b></div>
        <div class="system-row"><span>LLM Judge</span><b>{{ apiHealth ? (apiHealth.judge_configured ? '已配置' : '未配置') : '待检查' }}</b></div>
        <p>知识库状态按每次诊断的真实检索结果展示。</p>
      </section>

      <div class="sidebar-footer"><span>FIELD NOTES · TRACEABLE DECISIONS</span><b>ACIS v1.0</b></div>
    </aside>

    <main class="main-panel">
      <header class="topbar">
        <div class="topbar-left">
          <button class="nav-toggle" type="button" aria-label="打开导航" @click="toggleSidebar">
            <svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M3 5h14M3 10h14M3 15h14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
          </button>
          <div class="breadcrumb"><span>ACIS</span><i>/</i>{{ currentView === 'diagnose' ? '工作台' : '历史记录' }}</div>
        </div>
        <span class="local-status"><i></i>本地数据 · 私有连接</span>
      </header>
      <div v-if="healthError || sessionError" class="service-warning" role="status"><strong>服务暂不可用</strong><span>{{ sessionError || healthError }}</span><button type="button" @click="recoverConnection">重新检查</button></div>

      <template v-if="currentView === 'diagnose'">
        <section class="hero-card">
          <div class="hero-copy">
            <p class="eyebrow">AGRICULTURAL DECISION SUPPORT</p>
            <h1>让田间症状，<em>有据可循。</em></h1>
            <p class="hero-lede">汇集农业知识检索与多智能体分析，输出可核对的诊断依据和执行记录。</p>
            <div class="hero-tags"><span>知识证据</span><span>鉴别分析</span><span>全过程 Trace</span></div>
          </div>
          <div class="hero-illustration" aria-hidden="true">
            <span class="hero-orbit"></span>
            <svg viewBox="0 0 180 210" fill="none"><path d="M90 184V75" stroke="#D8E7A3" stroke-width="2"/><path d="M90 129C40 128 25 98 30 43c49 0 75 27 60 84Z" fill="#C5D980"/><path d="M91 153c2-50 29-78 79-76-1 51-30 79-79 76Z" fill="#8FAF68"/><path d="M45 62c16 14 28 28 42 45m67-17c-17 14-35 29-58 48" stroke="#527550" stroke-width="2" stroke-linecap="round"/></svg>
            <small>01 — 05<br/>Evidence to decision</small>
          </div>
          <span class="hero-year">ACIS · 2026</span>
        </section>

        <section class="workbench-heading">
          <div>
            <p class="section-kicker">DIAGNOSTIC WORKSPACE</p>
            <h2>农业智能诊断工作台</h2>
            <p class="workbench-sub">先描述现场症状，再补充环境信息；结果由当前 API 实际执行生成。</p>
          </div>
          <ol class="workflow-steps" aria-label="诊断流程">
            <li>输入</li><li>检索</li><li>分析</li><li>报告</li>
          </ol>
        </section>
        <div v-if="diagnosisError" class="error-banner" role="alert">{{ diagnosisError }}</div>
        <DiagnosisForm :judge-configured="Boolean(apiHealth?.judge_configured)" :is-running="isRunning" :session-ready="sessionState === 'ready'" :is-uploading-image="isUploadingImage" :uploaded-image-name="uploadedImage?.name ?? ''" :image-upload-error="imageUploadError" @run="submitDiagnosis" @demo-change="changeDemo" @image-select="stageDiagnosisImage" @image-remove="clearDiagnosisImage" />
        <div v-if="isRunning" class="run-progress" role="status"><i></i><div><strong>任务已接收，诊断流程运行中</strong><p>后端当前只返回完成后的 Trace；不会伪造实时阶段进度。</p></div></div>
        <ResultPanel v-if="diagnosis" :result="diagnosis" :demo="selectedDemo" :is-copying="isCopying" :copy-message="copyMessage" @copy="copyDiagnosis" @history="showHistory" />
        <div v-else-if="!isRunning" class="welcome-strip"><span>↗</span><div><strong>从一条症状描述开始</strong><p>输入作物和观察到的症状，或选择固定案例体验真实诊断流程。</p></div><small>READY WHEN YOU ARE</small></div>
      </template>

      <template v-else>
        <HistoryPanel :session-ready="sessionState === 'ready'" :items="history" :detail="detail" :loading="isLoadingHistory" :error="historyError" :feedback-message="feedbackMessage" @select="openDecision" @feedback="markFeedback" @outcome="markOutcome" @new-diagnosis="startNewDiagnosis" />
      </template>

      <footer class="main-footer"><span>ACIS · 农业认知智能系统</span><span>AI 决策辅助 · 证据可追溯 · 结果需人工审慎复核</span></footer>
    </main>
  </div>
</template>
