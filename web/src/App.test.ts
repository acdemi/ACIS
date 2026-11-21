import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App.vue";

const demoQueries = [
  "玉米下部叶片出现长梭形灰绿色至灰褐色病斑，湿度高时病斑快速扩大，请诊断。",
  "小麦叶片出现黄色粉状小疱，沿叶脉排列成条带；请与叶锈病鉴别。",
  "玉米长势不好，叶片有点发黄，具体原因不清楚。",
];
const apiKey = "test-api-key-0123456789abcdef0123456789";
const diagnosisPayload = {
  decision: "玉米大斑病",
  confidence: 0.84,
  risk_level: "medium",
  judge_mode: "rules",
  need_human_review: false,
  action_plan: ["记录病斑变化并咨询当地植保人员。"],
  traces: [{ agent: "RAG", claim: "检索到相关知识", execution: { status: "success", mode: "memory", duration_ms: 12 } }],
  debate: {
    consensus: ["多专家一致指向玉米大斑病", "环境湿度支持真菌扩展"],
    conflicts: ["气象Agent建议灌溉，与病害控湿冲突"],
    missing_evidence: ["缺少病斑近照"],
    critic: {
      triggered: true,
      mode: "rules",
      rounds: 1,
      winner: "病理Agent",
      loser: "气象Agent",
      resolution: "降权气象建议",
      down_weighted: [{ agent: "气象Agent", from: 0.72, to: 0.5 }],
    },
  },
  reasoning_trace: "KG 锚定：玉米 → 大斑病",
  report: {
    crop: { code: "maize", label: "玉米" },
    confidence: { score: 0.84, band: "high", meaning: "依据本次证据聚合" },
    evidence: ["玉米大斑病 命中症状：长梭形病斑"],
    candidates: [{ name: "玉米大斑病", match_score: 3, matched_symptoms: ["长梭形病斑"] }],
    reasoning_trace: "KG 锚定：玉米 → 大斑病",
    knowledge_sources: {
      rag_status: "success",
      rag: [{ title: "玉米大斑病识别", backend: "memory", score: 0.92, text: "长梭形灰褐色病斑。" }],
      kg: {
        backend: "memory",
        diseases: ["玉米大斑病"],
        triples: [{ subject: "玉米", relation: "易感", object: "大斑病" }],
      },
    },
    risk: "medium",
    request_id: "trace-demo-001",
    duration_ms: 123.4,
  },
  trace_id: "trace-demo-001",
  trace: {
    trace_id: "trace-demo-001",
    events: [
      { stage: "request", timestamp: "2026-01-01T00:00:00Z", payload: { status: "success" } },
      { stage: "perception", timestamp: "2026-01-01T00:00:00Z", payload: { status: "success" } },
      { stage: "memory", timestamp: "2026-01-01T00:00:01Z", payload: { status: "success" } },
      { stage: "experts", timestamp: "2026-01-01T00:00:02Z", payload: { status: "success" } },
      { stage: "debate", timestamp: "2026-01-01T00:00:02Z", payload: { status: "success" } },
      { stage: "critic", timestamp: "2026-01-01T00:00:03Z", payload: { status: "success" } },
      { stage: "judge", timestamp: "2026-01-01T00:00:03Z", payload: { status: "success" } },
    ],
  },
};

function response(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  };
}

describe("ACIS Vue workbench", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/health") {
          return response({ status: "ok", judge_configured: false });
        }
        if (url === "/images") return response({ image_path: "/tmp/acis-upload/leaf.png" });
        if (url === "/decisions?limit=50") return response([]);
        if (url === "/diagnose") return response(diagnosisPayload);
        return response({ detail: "not found" }, 404);
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows a clear welcome and does not claim unmeasured metrics", async () => {
    const wrapper = mount(App);
    await flushPromises();

    expect(wrapper.text()).toContain("农业智能诊断工作台");
    expect(wrapper.text()).toContain("配置 API Key");
    expect(wrapper.text()).not.toMatch(/准确率\s*\d|诊断成功率/);
  });

  it.each(demoQueries)("loads fixed demo input %s", async (query) => {
    const wrapper = mount(App);
    await flushPromises();
    const target = wrapper.findAll("button").find((button) =>
      button.element.getAttribute("data-query") === query,
    );

    expect(target, `demo case input missing: ${query}`).toBeTruthy();
    await target!.trigger("click");
    await flushPromises();

    expect((wrapper.get("textarea").element as HTMLTextAreaElement).value).toBe(query);
    expect(wrapper.text()).toContain("DEMO / FIXTURE MODE");
  });

  it("sends a selected case to the protected API and renders its returned report and trace", async () => {
    const wrapper = mount(App);
    await flushPromises();
    await wrapper.get("#api-key").setValue(apiKey);
    await wrapper.get(".credential-card form").trigger("submit");
    await flushPromises();
    expect(wrapper.text()).toContain("连接成功");
    await wrapper.findAll("button").find((button) => button.element.getAttribute("data-query") === demoQueries[0])!.trigger("click");
    await flushPromises();
    await wrapper.get(".diagnosis-form").trigger("submit");
    await flushPromises();

    expect(wrapper.text()).toContain("玉米大斑病");
    expect(wrapper.text()).toContain("玉米大斑病识别");
    expect(wrapper.text()).toContain("DEMO / FIXTURE MODE");
    expect(wrapper.text()).toContain("trace-demo-001");
    expect(wrapper.text()).toContain("已记录 · 1");
    expect(wrapper.text()).toContain("玉米大斑病 命中症状：长梭形病斑");
    expect(wrapper.text()).toContain("匹配分 3.0");
    expect(wrapper.text()).toContain("多专家一致指向玉米大斑病");
    expect(wrapper.text()).toContain("降权气象建议");
    expect(wrapper.text()).toContain("KG 参照病害");
    expect(wrapper.text()).toContain("交叉辩论");
    expect(wrapper.text()).toContain("感知采集");

    const diagnoseCall = vi.mocked(fetch).mock.calls.find(([input]) => String(input) === "/diagnose");
    expect(diagnoseCall).toBeTruthy();
    expect(JSON.parse(String(diagnoseCall?.[1]?.body)).query).toBe(demoQueries[0]);
    expect(new Headers(diagnoseCall?.[1]?.headers).get("X-API-Key")).toBe(apiKey);
  });

  it("uploads an image with API authentication and sends its staged path to diagnosis", async () => {
    const wrapper = mount(App);
    await flushPromises();
    await wrapper.get("#api-key").setValue(apiKey);
    await wrapper.get(".credential-card form").trigger("submit");
    await flushPromises();

    const image = new File(["image bytes"], "leaf.png", { type: "application/octet-stream" });
    const imageInput = wrapper.get("#diagnosis-image").element as HTMLInputElement;
    Object.defineProperty(imageInput, "files", { configurable: true, value: [image] });
    await wrapper.get("#diagnosis-image").trigger("change");
    await flushPromises();

    expect(wrapper.text()).toContain("leaf.png");
    const uploadCall = vi.mocked(fetch).mock.calls.find(([input]) => String(input) === "/images");
    expect(uploadCall).toBeTruthy();
    expect(uploadCall?.[1]?.body).toBe(image);
    expect(new Headers(uploadCall?.[1]?.headers).get("X-API-Key")).toBe(apiKey);
    expect(new Headers(uploadCall?.[1]?.headers).get("Content-Type")).toBe("image/png");

    await wrapper.findAll("button").find((button) => button.element.getAttribute("data-query") === demoQueries[0])!.trigger("click");
    await flushPromises();
    await wrapper.get(".diagnosis-form").trigger("submit");
    await flushPromises();

    const diagnoseCall = vi.mocked(fetch).mock.calls.find(([input]) => String(input) === "/diagnose");
    expect(JSON.parse(String(diagnoseCall?.[1]?.body)).image_path).toBe("/tmp/acis-upload/leaf.png");
  });

  it("does not diagnose when image staging fails", async () => {
    const originalFetch = vi.mocked(fetch).getMockImplementation();
    vi.mocked(fetch).mockImplementation(async (input) => {
      if (String(input) === "/images") {
        return response({ detail: "upload unavailable" }, 503) as Response;
      }
      return originalFetch!(input);
    });

    const wrapper = mount(App);
    await flushPromises();
    await wrapper.get("#api-key").setValue(apiKey);
    await wrapper.get(".credential-card form").trigger("submit");
    await flushPromises();

    const imageInput = wrapper.get("#diagnosis-image").element as HTMLInputElement;
    Object.defineProperty(imageInput, "files", {
      configurable: true,
      value: [new File(["image bytes"], "leaf.png", { type: "image/png" })],
    });
    await wrapper.get("#diagnosis-image").trigger("change");
    await flushPromises();

    expect(wrapper.text()).toContain("ACIS API 尚未就绪");
    await wrapper.findAll("button").find((button) => button.element.getAttribute("data-query") === demoQueries[0])!.trigger("click");
    await flushPromises();
    await wrapper.get(".diagnosis-form").trigger("submit");
    await flushPromises();

    expect(wrapper.text()).toContain("图片上传失败");
    expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input) === "/diagnose")).toBe(false);
  });

  it("renders an abstention response with follow-up questions", async () => {
    const originalFetch = vi.mocked(fetch).getMockImplementation();
    const abstention = {
      ...diagnosisPayload,
      decision: "证据不足，暂不能判断",
      confidence: 0.25,
      need_human_review: true,
      report: {
        ...diagnosisPayload.report,
        confidence: { score: 0.25, band: "low", meaning: "现有症状不足以区分病因" },
        follow_up_questions: ["请补充受害部位、发病时间及病斑照片。"],
      },
    };
    vi.mocked(fetch).mockImplementation(async (input) => {
      if (String(input) === "/diagnose") return response(abstention) as Response;
      return originalFetch!(input);
    });

    const wrapper = mount(App);
    await flushPromises();
    await wrapper.get("#api-key").setValue(apiKey);
    await wrapper.get(".credential-card form").trigger("submit");
    await flushPromises();
    await wrapper.findAll("button").find((button) => button.element.getAttribute("data-query") === demoQueries[2])!.trigger("click");
    await flushPromises();
    await wrapper.get(".diagnosis-form").trigger("submit");
    await flushPromises();

    expect(wrapper.text()).toContain("证据不足，暂不能判断");
    expect(wrapper.text()).toContain("需要人工复核");
    expect(wrapper.text()).toContain("建议补充信息");
    expect(wrapper.text()).toContain("请补充受害部位、发病时间及病斑照片。");
  });

  it("loads a stored decision and its trace from history", async () => {
    const originalFetch = vi.mocked(fetch).getMockImplementation();
    const item = {
      id: 7,
      created_at: "2026-01-01T00:00:00Z",
      crop: "maize",
      intent: "diagnosis",
      query: "玉米叶片出现长梭形病斑",
      decision: "玉米大斑病",
      confidence: 0.84,
      risk_level: "medium",
      judge_mode: "rules",
    };
    const storedDecision = {
      ...item,
      action_plan: ["记录病斑变化并咨询当地植保人员。"],
      report_json: diagnosisPayload.report,
      trace_json: diagnosisPayload.trace,
      trace_id: "trace-history-007",
    };
    vi.mocked(fetch).mockImplementation(async (input) => {
      if (String(input) === "/decisions?limit=50") return response([item]) as Response;
      if (String(input) === "/decisions/7") return response(storedDecision) as Response;
      return originalFetch!(input);
    });

    const wrapper = mount(App);
    await flushPromises();
    await wrapper.get("#api-key").setValue(apiKey);
    await wrapper.get(".credential-card form").trigger("submit");
    await flushPromises();
    await wrapper.findAll(".primary-nav button")[1].trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("玉米叶片出现长梭形病斑");

    await wrapper.get(".history-item").trigger("click");
    await flushPromises();

    expect(wrapper.text()).toContain("玉米大斑病");
    expect(wrapper.get(".history-item-top strong").text()).toBe("玉米");
    expect(wrapper.get(".crop-filter select").text()).toContain("玉米");
    expect(wrapper.text()).toContain("执行 Trace · trace-history-007");
    const detailCall = vi.mocked(fetch).mock.calls.find(([input]) => String(input) === "/decisions/7");
    expect(new Headers(detailCall?.[1]?.headers).get("X-API-Key")).toBe(apiKey);
  });

  it("highlights saved review state and submits feedback notes plus field outcomes", async () => {
    const originalFetch = vi.mocked(fetch).getMockImplementation();
    const item = {
      id: 9,
      created_at: "2026-01-02T00:00:00Z",
      crop: "tomato",
      intent: "diagnose",
      query: "番茄叶背灰色霉层",
      decision: "番茄叶霉病",
      confidence: 0.81,
      risk_level: "medium",
      judge_mode: "rules",
      feedback: "partial",
      feedback_note: "已复核",
      outcome: "有效",
    };
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/decisions?limit=50") return response([item]) as Response;
      if (url === "/decisions/9") return response({ ...item, report_json: {}, trace_json: {} }) as Response;
      if (url === "/decisions/9/feedback") {
        const body = JSON.parse(String(init?.body));
        return response({ ...item, feedback: body.feedback, feedback_note: body.note }) as Response;
      }
      if (url === "/decisions/9/outcome") {
        const body = JSON.parse(String(init?.body));
        return response({ ...item, outcome: body.outcome, feedback_note: body.note }) as Response;
      }
      return originalFetch!(input);
    });

    const wrapper = mount(App);
    await flushPromises();
    await wrapper.get("#api-key").setValue(apiKey);
    await wrapper.get(".credential-card form").trigger("submit");
    await flushPromises();
    await wrapper.findAll(".primary-nav button")[1].trigger("click");
    await flushPromises();
    await wrapper.get(".history-item").trigger("click");
    await flushPromises();

    const feedbackButtons = wrapper.findAll(".feedback-buttons button");
    expect(feedbackButtons[1].classes()).toContain("active");
    expect(wrapper.get(".feedback-note textarea").element).toHaveProperty("value", "已复核");
    expect(wrapper.get(".outcome-badge").text()).toContain("有效");

    await wrapper.get(".feedback-note textarea").setValue("复核后备注");
    await feedbackButtons[2].trigger("click");
    await flushPromises();
    const feedbackCall = vi.mocked(fetch).mock.calls.find(([input]) => String(input) === "/decisions/9/feedback");
    expect(JSON.parse(String(feedbackCall?.[1]?.body))).toEqual({ feedback: "incorrect", note: "复核后备注" });
    expect(wrapper.text()).toContain("人工复核已保存");

    await wrapper.get(".outcome-buttons button:nth-child(3)").trigger("click");
    await flushPromises();
    const outcomeCall = vi.mocked(fetch).mock.calls.find(([input]) => String(input) === "/decisions/9/outcome");
    expect(JSON.parse(String(outcomeCall?.[1]?.body))).toEqual({ outcome: "无效", note: "复核后备注" });
    expect(wrapper.text()).toContain("处置效果已保存");
  });

  it("restores an API key from sessionStorage when the user opted in", async () => {
    window.sessionStorage.setItem("acis.rememberKey", "1");
    window.sessionStorage.setItem("acis.apiKey", apiKey);

    const wrapper = mount(App);
    await flushPromises();

    const decisionsCall = vi.mocked(fetch).mock.calls.find(([input]) => String(input) === "/decisions?limit=50");
    expect(decisionsCall).toBeTruthy();
    expect(new Headers(decisionsCall?.[1]?.headers).get("X-API-Key")).toBe(apiKey);
    expect((wrapper.get(".credential-remember input").element as HTMLInputElement).checked).toBe(true);
  });
});
