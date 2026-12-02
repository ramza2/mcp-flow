import { beforeEach, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import WorkflowVisualEditor, {
  addConditionStepToPlan,
  addGuidedForEachLoop,
  guidedLoopCapacity,
  addGuidedToolStepToPlan,
  addStepToPlan,
  causesDependencyCycle,
  getResponseStepIds,
  getVisualSteps,
  setResponseStepInPlan,
  setStepBranchWhenInPlan,
  updateStepInPlan,
} from "@/screens/build/WorkflowVisualEditor"
import {
  branchConditionSources,
  connectionProblem,
  disconnectionProblem,
  simpleBranchWhen,
} from "@/screens/build/workflowGraphModel"
import { getToolVersion, listMCPTools } from "@/api/mcp"
import { getApprovalPolicy, listApprovalPolicies } from "@/api/approvalPolicies"
import type { JsonValue, MCPToolDto } from "@/api/types"

vi.mock("@/api/mcp", () => ({ listMCPTools: vi.fn(), getToolVersion: vi.fn() }))
vi.mock("@/api/approvalPolicies", () => ({
  listApprovalPolicies: vi.fn(),
  getApprovalPolicy: vi.fn(),
}))

const approvalPolicyId = "44444444-4444-4444-8444-444444444444"
const activeApprovalPolicy = {
  id: approvalPolicyId,
  code: "external-transfer",
  name: "외부 전송 승인",
  description: null,
  status: "ACTIVE" as const,
  decision_mode: "ANY" as const,
  required_approvals: 1,
  approver_scope: null,
  default_expiry_seconds: 3600,
  allow_self_approval: false,
  reject_comment_required: false,
  created_at: "2026-11-16T00:00:00Z",
  updated_at: "2026-11-16T00:00:00Z",
  lock_version: 1,
}

// React Flow measures nodes in the browser; jsdom needs a no-op observer.
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
)

type Plan = Record<string, JsonValue>

const toolVersionId = "33333333-3333-4333-8333-333333333333"
const activeTool: MCPToolDto = {
  id: "22222222-2222-4222-8222-222222222222",
  mcp_server_id: "11111111-1111-4111-8111-111111111111",
  remote_name: "get_weather",
  display_name: "날씨 확인",
  description_override: null,
  tags: [],
  status: "ACTIVE",
  current_version_id: toolVersionId,
  first_seen_at: "2026-11-09",
  last_seen_at: "2026-11-09",
  created_at: "2026-11-09",
  updated_at: "2026-11-09",
  lock_version: 1,
}

function basePlan(): Plan {
  return {
    schema_version: "1.0",
    goal: "테스트 워크플로",
    source: {
      type: "WORKFLOW",
      workflow_id: "11111111-1111-4111-8111-111111111111",
    },
    inputs: {},
    limits: {
      max_steps: 20,
      max_duration_seconds: 300,
      max_parallelism: 4,
      max_loop_iterations: 50,
    },
    steps: [],
    completion: { success_policy: "ALL_REQUIRED", response_step_ids: [] },
  }
}

describe("Canonical visual workflow editor", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(getToolVersion).mockRejectedValue(new Error("fixture schema unavailable"))
    vi.mocked(listMCPTools).mockResolvedValue({
      items: [activeTool],
      page: 1,
      page_size: 100,
      total: 1,
      has_next: false,
    })
    vi.mocked(listApprovalPolicies).mockResolvedValue({
      items: [activeApprovalPolicy],
      page: 1,
      page_size: 100,
      total: 1,
      has_next: false,
    })
    vi.mocked(getApprovalPolicy).mockResolvedValue(activeApprovalPolicy)
  })




  it("constructs a flat FOR_EACH and fresh body with explicit input and bounded limits", () => {
    const plan = basePlan()
    const options = { toolVersionId, toolName: "날씨", inputName: "items", itemArgument: "item", maxIterations: 3, createInput: true }
    const next = addGuidedForEachLoop(plan, options)
    expect(next.inputs).toEqual({ items: { type: "array", required: true, secret: false } })
    expect(getVisualSteps(next)).toEqual([
      expect.objectContaining({ id: "loop_1", type: "LOOP", depends_on: [], config: { mode: "FOR_EACH", max_iterations: 3, collection: { kind: "PLAN_INPUT", path: "/items" }, body_step_ids: ["loop_1_body"] } }),
      expect.objectContaining({ id: "loop_1_body", type: "TOOL", depends_on: ["loop_1"], config: { tool_version_id: toolVersionId, bindings: { item: { kind: "LOOP_CONTEXT", path: "/item" } } } }),
    ])
    expect(next.completion).toEqual(plan.completion)
    expect(plan.steps).toEqual([])
    expect(plan.inputs).toEqual({})
    expect(guidedLoopCapacity(plan)).toBe(19)
    expect(addGuidedForEachLoop(plan, { ...options, maxIterations: 20 })).toBe(plan)
    expect(addGuidedForEachLoop(plan, { ...options, maxIterations: 0 })).toBe(plan)
    expect(addGuidedForEachLoop(plan, { ...options, maxIterations: 1.5 })).toBe(plan)
    expect(addGuidedForEachLoop(next, options)).toBe(next)
  })

  it("uses only existing required non-secret array inputs without rewriting definitions", () => {
    const plan: Plan = { ...basePlan(), inputs: { items: { type: "array", required: true, secret: false }, secret: { type: "array", required: true, secret: true }, optional: { type: "array", required: false } } }
    const options = { toolVersionId, toolName: "도구", inputName: "items", itemArgument: "item", maxIterations: 2, createInput: false }
    expect(addGuidedForEachLoop(plan, options).inputs).toBe(plan.inputs)
    expect(addGuidedForEachLoop(plan, { ...options, createInput: true })).toBe(plan)
    expect(addGuidedForEachLoop(plan, { ...options, inputName: "secret" })).toBe(plan)
    expect(addGuidedForEachLoop(plan, { ...options, inputName: "optional" })).toBe(plan)
    expect(addGuidedForEachLoop(plan, { ...options, inputName: "missing" })).toBe(plan)
  })

  it("adds a repeat draft only on explicit click and selects the loop parent", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={basePlan()} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: /^반복$/ }))
    await screen.findByRole("option", { name: /날씨 확인/ })
    await user.selectOptions(screen.getByLabelText("사용할 MCP 도구"), activeTool.id)
    await user.click(screen.getByRole("checkbox", { name: "새 필수 배열 입력 정의" }))
    await user.type(screen.getByLabelText("반복할 배열 입력 이름"), "items")
    await user.type(screen.getByLabelText("각 항목을 전달할 도구 입력 이름"), "item")
    const max = screen.getByLabelText(/최대 반복 횟수 \(1~/)
    fireEvent.change(max, { target: { value: "20" } })
    const add = screen.getByRole("button", { name: "목록 반복 단계 추가" })
    expect(add).toBeDisabled()
    fireEvent.change(max, { target: { value: "3" } })
    expect(add).toBeEnabled()
    expect(onChange).not.toHaveBeenCalled()
    await user.click(add)
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(getVisualSteps(onChange.mock.calls[0][0])?.[0].type).toBe("LOOP")
  })

  it("shows a saved loop and edits only the explicit bounded iteration limit", async () => {
    const user = userEvent.setup()
    const plan = addGuidedForEachLoop(basePlan(), { toolVersionId, toolName: "날씨", inputName: "items", itemArgument: "item", maxIterations: 3, createInput: true })
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "목록 반복 1 단계 선택" }))
    const panel = screen.getByRole("region", { name: "반복 실행 설정" })
    expect(panel).toHaveTextContent("본문 단계: 날씨 반복 실행")
    const max = screen.getByLabelText("최대 반복 횟수 변경")
    fireEvent.change(max, { target: { value: "20" } })
    expect(screen.getByRole("button", { name: "반복 횟수 적용" })).toBeDisabled()
    fireEvent.change(max, { target: { value: "4" } })
    const apply = screen.getByRole("button", { name: "반복 횟수 적용" })
    expect(apply).toBeEnabled()
    expect(onChange).not.toHaveBeenCalled()
    await user.click(apply)
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange.mock.calls[0][0]).toEqual(updateStepInPlan(plan, "loop_1", step => ({ ...step, config: { ...(step.config as Record<string, JsonValue>), max_iterations: 4 } })))
  })


  it("keeps existing multiple loop structures outside guided editing", async () => {
    const user = userEvent.setup()
    const one = addGuidedForEachLoop(basePlan(), { toolVersionId, toolName: "날씨", inputName: "items", itemArgument: "item", maxIterations: 3, createInput: true })
    const steps = getVisualSteps(one)!
    const second = { ...steps[0], id: "other_loop", name: "다른 반복", config: { ...(steps[0].config as Record<string, JsonValue>), body_step_ids: ["other_body"] } }
    const body = { ...steps[1], id: "other_body", depends_on: ["other_loop"] }
    const plan = { ...one, steps: [...steps, second, body] }
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "목록 반복 1 단계 선택" }))
    expect(screen.queryByRole("button", { name: "반복 횟수 적용" })).not.toBeInTheDocument()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("shows immutable loop information without an iteration edit control", async () => {
    const user = userEvent.setup()
    const plan = addGuidedForEachLoop(basePlan(), { toolVersionId, toolName: "날씨", inputName: "items", itemArgument: "item", maxIterations: 3, createInput: true })
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={plan} readOnly={true} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "목록 반복 1 단계 선택" }))
    expect(screen.getByRole("region", { name: "반복 실행 설정" })).toHaveTextContent("최대 반복 횟수: 3")
    expect(screen.queryByRole("button", { name: "반복 횟수 적용" })).not.toBeInTheDocument()
    expect(onChange).not.toHaveBeenCalled()
  })


  it("applies typed comparisons explicitly and rejects unsafe numeric literals", async () => {
    const user = userEvent.setup()
    const base: Plan = { ...basePlan(), inputs: { count: { type: "number", required: true, secret: false } } }
    const plan = addConditionStepToPlan(base, "input:count")
    const onChange = vi.fn()
    const { rerender } = render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "조건 분기 1 단계 선택" }))
    await user.selectOptions(screen.getByLabelText("판단 방법"), "gte")
    await user.selectOptions(screen.getByLabelText("비교값 타입"), "number")
    const value = screen.getByLabelText("비교할 숫자")
    for (const invalid of ["", "1e999", "9007199254740992", "true"]) {
      fireEvent.change(value, { target: { value: invalid } })
      expect(screen.getByRole("button", { name: "조건 적용" })).toBeDisabled()
    }
    fireEvent.change(value, { target: { value: "3.5" } })
    const path = screen.getByLabelText("데이터 경로 (JSON Pointer)")
    for (const invalid of ["/other", "/count/", "/count//x", "/count/#", "/count/~2"]) {
      fireEvent.change(path, { target: { value: invalid } })
      expect(screen.getByRole("button", { name: "조건 적용" })).toBeDisabled()
    }
    fireEvent.change(path, { target: { value: "/count" } })
    expect(screen.getByRole("button", { name: "조건 적용" })).toBeEnabled()
    expect(onChange).not.toHaveBeenCalled()
    await user.click(screen.getByRole("button", { name: "조건 적용" }))
    const current = onChange.mock.lastCall?.[0] as Plan
    expect(getVisualSteps(current)?.[0].config).toEqual({ predicate: { op: "gte", left: { kind: "PLAN_INPUT", path: "/count" }, right: { kind: "LITERAL", value: 3.5 } } })
    rerender(<WorkflowVisualEditor plan={current} readOnly={false} onChange={onChange} />)
    await user.selectOptions(screen.getByLabelText("판단 방법"), "eq")
    await user.selectOptions(screen.getByLabelText("비교값 타입"), "boolean")
    await user.selectOptions(screen.getByLabelText("비교할 참/거짓"), "false")
    expect(onChange).toHaveBeenCalledTimes(1)
    await user.click(screen.getByRole("button", { name: "조건 적용" }))
    expect(getVisualSteps(onChange.mock.lastCall?.[0] as Plan)?.[0].config).toMatchObject({ predicate: { op: "eq", right: { kind: "LITERAL", value: false } } })
  })

  it("adds JOIN with explicit parents and policy in one local mutation", async () => {
    const user = userEvent.setup()
    const plan = addStepToPlan(addStepToPlan(basePlan(), "TOOL", toolVersionId), "TOOL", toolVersionId)
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "합류" }))
    const add = screen.getByRole("button", { name: "합류 단계 추가" })
    expect(add).toBeDisabled()
    await user.click(screen.getByRole("checkbox", { name: "합류 선행: 도구 실행 1 (tool_1)" }))
    await user.click(screen.getByRole("checkbox", { name: "합류 선행: 도구 실행 2 (tool_2)" }))
    await user.selectOptions(screen.getByLabelText("새 합류 정책"), "ALL_COMPLETE")
    expect(onChange).not.toHaveBeenCalled()
    await user.click(add)
    const next = onChange.mock.lastCall?.[0] as Plan
    expect(getVisualSteps(next)?.at(-1)).toMatchObject({ type: "JOIN", depends_on: ["tool_1", "tool_2"], config: { policy: "ALL_COMPLETE" } })
    expect(getVisualSteps(next)?.slice(0, 2)).toEqual(getVisualSteps(plan))
    expect(next.completion).toEqual(plan.completion)
  })

  it("allows only the flat LOOP parent's outgoing connection and protects body links", async () => {
    const user = userEvent.setup()
    const loop = addGuidedForEachLoop(basePlan(), { toolVersionId, toolName: "날씨", inputName: "items", itemArgument: "item", maxIterations: 3, createInput: true })
    const plan = addGuidedToolStepToPlan(loop, toolVersionId, "loop_1")
    const steps = getVisualSteps(plan)!
    expect(steps).toHaveLength(3)
    expect(steps[2].depends_on).toEqual(["loop_1"])
    expect(connectionProblem(steps, "loop_1_body", steps[2].id)).toMatch(/LOOP/)
    expect(connectionProblem(steps, steps[2].id, "loop_1")).toMatch(/LOOP/)
    expect(disconnectionProblem(steps, "loop_1", "loop_1_body")).toMatch(/LOOP/)
    expect(disconnectionProblem(steps, "loop_1", steps[2].id)).toBeNull()
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "날씨 반복 실행 단계 선택" }))
    const group = within(screen.getByRole("group", { name: "선행 단계 선택" }))
    expect(group.getByRole("checkbox", { name: "목록 반복 1 (loop_1)" })).toBeDisabled()
    expect(group.getByRole("checkbox", { name: "목록 반복 1 (loop_1)" })).toBeChecked()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("protects the last JOIN link and inherited LOOP body upstream references", () => {
    const steps = [
      { id: "a", name: "A", type: "TOOL", depends_on: [] },
      { id: "b", name: "B", type: "TOOL", depends_on: ["a"] },
      { id: "join", name: "Join", type: "JOIN", depends_on: ["b"] },
      { id: "loop", name: "Loop", type: "LOOP", depends_on: ["b"], config: { mode: "FOR_EACH", body_step_ids: ["inside"] } },
      { id: "inside", name: "Body", type: "TOOL", depends_on: [], config: { bindings: { item: { kind: "STEP_OUTPUT", step_id: "a", path: "/x" } } } },
    ]
    expect(disconnectionProblem(steps, "a", "b")).toMatch(/STEP_OUTPUT/)
    expect(disconnectionProblem(steps, "b", "join")).toMatch(/한 개 이상/)
  })

  it("shows exact pinned schema fields without adding defaults or modifying the plan", async () => {
    const user = userEvent.setup()
    vi.mocked(getToolVersion).mockResolvedValueOnce({
      id: toolVersionId, mcp_tool_id: activeTool.id, version_no: 1,
      input_schema: { type: "object", required: ["count"], properties: { count: { type: "integer", default: 5 }, topic: { type: "string" } } },
      output_schema: null, remote_description: null, annotations: null, schema_dialect: null,
      content_hash: "hash", validation_status: "VALID", validation_errors: null, discovered_at: "", created_at: "",
    })
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={addStepToPlan(basePlan(), "TOOL", toolVersionId)} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "도구 실행 1 단계 선택" }))
    expect(await screen.findByText("count · 필수 · integer")).toBeInTheDocument()
    expect(screen.getByText("topic · 선택 · string")).toBeInTheDocument()
    expect(getToolVersion).toHaveBeenCalledWith(activeTool.id, toolVersionId, expect.any(AbortSignal))
    await user.click(screen.getByRole("button", { name: "입력 이름 선택: count" }))
    expect(screen.getByLabelText("새 바인딩 이름")).toHaveValue("count")
    expect(onChange).not.toHaveBeenCalled()
  })

  it("does not substitute the current schema for an unknown historical version", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={addStepToPlan(basePlan(), "TOOL", "older-version")} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "도구 실행 1 단계 선택" }))
    expect(screen.getByText(/고정 버전의 소유 도구를 확인할 수 없습니다/)).toBeInTheDocument()
    expect(getToolVersion).not.toHaveBeenCalled()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("applies a typed literal only explicitly and preserves it on invalid JSON", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan = updateStepInPlan(addStepToPlan(basePlan(), "TOOL", toolVersionId), "tool_1", step => ({
      ...step, config: { tool_version_id: toolVersionId, bindings: { count: { kind: "LITERAL", value: 3 }, untouched: { kind: "LITERAL", value: true } } },
    }))
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "도구 실행 1 단계 선택" }))
    const field = screen.getByLabelText("count JSON 값")
    const detail = field.closest("details")!
    fireEvent.click(detail.querySelector("summary")!)
    fireEvent.change(field, { target: { value: "1e999" } })
    fireEvent.click(within(detail).getByRole("button", { name: "JSON 값 적용" }))
    expect(onChange).not.toHaveBeenCalled()
    expect(within(detail).getByRole("alert")).toHaveTextContent("기존 값은 유지")
    fireEvent.change(field, { target: { value: "7" } })
    expect(onChange).not.toHaveBeenCalled()
    fireEvent.click(within(detail).getByRole("button", { name: "JSON 값 적용" }))
    expect(getVisualSteps(onChange.mock.calls[0][0])?.[0].config).toEqual({
      tool_version_id: toolVersionId, bindings: { count: { kind: "LITERAL", value: 7 }, untouched: { kind: "LITERAL", value: true } },
    })
  })


  it("rejects a schema response with a different version ID", async () => {
    const user = userEvent.setup()
    vi.mocked(getToolVersion).mockResolvedValueOnce({
      id: "different", mcp_tool_id: activeTool.id, version_no: 2,
      input_schema: { type: "object", properties: { wrong: { type: "string" } } },
      output_schema: null, remote_description: null, annotations: null, schema_dialect: null,
      content_hash: "hash", validation_status: "VALID", validation_errors: null, discovered_at: "", created_at: "",
    })
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={addStepToPlan(basePlan(), "TOOL", toolVersionId)} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "도구 실행 1 단계 선택" }))
    expect(await screen.findByText(/입력 스키마를 조회할 수 없거나 복합 구조입니다/)).toBeInTheDocument()
    expect(screen.queryByText("wrong · 선택 · string")).not.toBeInTheDocument()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("falls back safely when schema fetch fails", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={addStepToPlan(basePlan(), "TOOL", toolVersionId)} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "도구 실행 1 단계 선택" }))
    expect(await screen.findByText(/입력 스키마를 조회할 수 없거나 복합 구조입니다/)).toBeInTheDocument()
    expect(screen.getByLabelText("새 바인딩 이름")).toBeEnabled()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("prepares the next tool from a selected step without mutating the plan until add", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan = addStepToPlan(basePlan(), "TOOL", toolVersionId)
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "도구 실행 1 단계 선택" }))
    await user.click(screen.getByRole("button", { name: "이 단계 다음에 도구 추가" }))
    expect(screen.getByLabelText("이전에 실행할 단계 (선택)")).toHaveValue("tool_1")
    expect(onChange).not.toHaveBeenCalled()
    await screen.findByRole("option", { name: /날씨 확인/ })
    await user.selectOptions(screen.getByLabelText("사용할 MCP 도구"), activeTool.id)
    await user.click(screen.getByRole("button", { name: "도구 단계 추가" }))
    expect(getVisualSteps(onChange.mock.calls[0][0])?.at(-1)?.depends_on).toEqual(["tool_1"])
  })

  it("does not offer next-tool editing on an immutable version", async () => {
    const user = userEvent.setup()
    const plan = addStepToPlan(basePlan(), "TOOL", toolVersionId)
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={plan} readOnly={true} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "도구 실행 1 단계 선택" }))
    expect(screen.queryByRole("button", { name: "이 단계 다음에 도구 추가" })).not.toBeInTheDocument()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("shows one step-creation section at a time and preserves unfinished selections", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan = {
      ...basePlan(),
      inputs: { topic: { type: "string", required: true, secret: false } },
    } as Plan
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)

    expect(screen.getByRole("button", { name: "도구" })).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByLabelText("사용할 MCP 도구")).toBeInTheDocument()
    expect(screen.queryByLabelText("새 조건의 판단 대상")).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "합류 단계 추가" })).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: /완료 응답 설정/ })).toHaveAttribute("aria-expanded", "false")

    await screen.findByRole("option", { name: /날씨 확인/ })
    await user.selectOptions(screen.getByLabelText("사용할 MCP 도구"), activeTool.id)
    await user.click(screen.getByRole("button", { name: "조건" }))
    expect(screen.getByRole("button", { name: "조건" })).toHaveAttribute("aria-pressed", "true")
    await user.selectOptions(screen.getByLabelText("새 조건의 판단 대상"), "input:topic")
    await user.click(screen.getByRole("button", { name: "합류" }))
    expect(screen.getByRole("button", { name: "합류 단계 추가" })).toBeDisabled()
    expect(screen.queryByLabelText("도구 검색어")).not.toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "조건" }))
    expect(screen.getByLabelText("새 조건의 판단 대상")).toHaveValue("input:topic")
    await user.click(screen.getByRole("button", { name: "도구" }))
    expect(screen.getByLabelText("사용할 MCP 도구")).toHaveValue(activeTool.id)
    expect(onChange).not.toHaveBeenCalled()
  })

  it("collapses completion settings independently of step creation", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan = addStepToPlan(basePlan(), "TOOL", toolVersionId)
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    expect(screen.getByText(/응답 단계가 없습니다/)).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: /완료 응답 설정/ }))
    expect(screen.getByRole("button", { name: /완료 응답 설정/ })).toHaveAttribute("aria-expanded", "true")
    expect(screen.getByRole("checkbox", { name: "응답 단계: 도구 실행 1 (tool_1)" })).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: /완료 응답 설정/ }))
    expect(screen.queryByRole("checkbox", { name: "응답 단계: 도구 실행 1 (tool_1)" })).not.toBeInTheDocument()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("adds canonical TOOL/JOIN/APPROVAL without introducing persisted PARALLEL or END", () => {
    const base = basePlan()
    const one = addStepToPlan(base, "TOOL", toolVersionId)
    const two = addStepToPlan(one, "JOIN")
    expect(addStepToPlan(two, "APPROVAL")).toBe(two)
    const three = addStepToPlan(two, "APPROVAL", approvalPolicyId)
    expect(getVisualSteps(three)?.map((step) => step.type)).toEqual([
      "TOOL",
      "JOIN",
      "APPROVAL",
    ])
    expect(getVisualSteps(three)?.[0].config).toEqual({
      tool_version_id: toolVersionId,
      bindings: {},
    })
    expect(getVisualSteps(three)?.[1].config).toEqual({ policy: "ALL_SUCCESS" })
    expect(getVisualSteps(three)?.[2].config).toEqual({
      approval_policy_id: approvalPolicyId,
    })
    expect(three.source).toEqual(base.source)
    expect(three.completion).toEqual(base.completion)
    expect(base.steps).toEqual([])
  })

  it("adds APPROVAL from the visual editor using only approval_policy_id", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan = {
      ...basePlan(),
      marker: { keep: true },
    } as Plan
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)

    await user.click(screen.getByRole("button", { name: "승인" }))
    expect(screen.getByRole("button", { name: "승인 단계 추가" })).toBeDisabled()
    const select = await screen.findByRole("combobox", { name: "승인 정책" })
    await waitFor(() => expect(select).not.toBeDisabled())
    await user.selectOptions(select, approvalPolicyId)
    await user.click(screen.getByRole("button", { name: "승인 단계 추가" }))

    const next = onChange.mock.lastCall?.[0] as Plan
    expect(next.marker).toEqual({ keep: true })
    expect(next.source).toEqual(plan.source)
    expect(getVisualSteps(next)?.[0]).toMatchObject({
      type: "APPROVAL",
      config: { approval_policy_id: approvalPolicyId },
    })
    expect(vi.mocked(listApprovalPolicies)).toHaveBeenCalled()
    expect(
      vi.mocked(listApprovalPolicies).mock.calls.some((call) =>
        call[0]?.status === "ACTIVE",
      ),
    ).toBe(true)
  })

  it("adds a CONDITION only from an explicit non-secret source and preserves the Plan", () => {
    const base: Plan = {
      ...basePlan(),
      inputs: {
        "user/topic": { type: "string", required: true, secret: false },
        token: { type: "string", required: true, secret: true },
      },
      custom: { keep: true },
    }
    expect(addConditionStepToPlan(base, "")).toBe(base)
    expect(addConditionStepToPlan(base, "input:token")).toBe(base)
    const withInput = addConditionStepToPlan(base, "input:user/topic")
    expect(getVisualSteps(withInput)?.[0]).toMatchObject({
      id: "condition_1",
      type: "CONDITION",
      depends_on: [],
      config: { predicate: { op: "exists", operand: { kind: "PLAN_INPUT", path: "/user~1topic" } } },
    })
    expect(withInput.custom).toEqual(base.custom)
    expect(base.steps).toEqual([])

    const withTool = addStepToPlan(base, "TOOL", toolVersionId)
    const withOutput = addConditionStepToPlan(withTool, "step:tool_1")
    expect(getVisualSteps(withOutput)?.at(-1)).toMatchObject({
      type: "CONDITION",
      depends_on: ["tool_1"],
      config: { predicate: { op: "exists", operand: { kind: "STEP_OUTPUT", step_id: "tool_1", path: "/" } } },
    })
    const scoped: Plan = {
      ...withTool,
      steps: [
        { id: "loop", name: "반복", type: "LOOP", depends_on: [], config: { body_step_ids: ["tool_1"] } },
        ...getVisualSteps(withTool)!,
      ],
    }
    expect(addConditionStepToPlan(scoped, "step:tool_1")).toBe(scoped)
  })

  it("edits only a simple CONDITION predicate and leaves when/extra Plan fields unchanged", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan: Plan = {
      ...basePlan(),
      inputs: { topic: { type: "string", required: true, secret: false } },
      marker: { preserved: true },
    }
    const { rerender } = render(
      <WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />,
    )
    await user.click(screen.getByRole("button", { name: "조건" }))
    expect(screen.getByRole("button", { name: "조건 단계 추가" })).toBeDisabled()
    await user.selectOptions(screen.getByLabelText("새 조건의 판단 대상"), "input:topic")
    await user.click(screen.getByRole("button", { name: "조건 단계 추가" }))
    let current = onChange.mock.lastCall?.[0] as Plan
    const conditionId = getVisualSteps(current)?.[0].id
    expect(conditionId).toBe("condition_1")
    rerender(<WorkflowVisualEditor plan={current} readOnly={false} onChange={onChange} />)
    await user.selectOptions(screen.getByLabelText("판단 방법"), "eq")
    fireEvent.change(screen.getByLabelText("비교할 문자열"), { target: { value: "ready" } })
    await user.click(screen.getByRole("button", { name: "조건 적용" }))
    current = onChange.mock.lastCall?.[0] as Plan
    rerender(<WorkflowVisualEditor plan={current} readOnly={false} onChange={onChange} />)
    expect(getVisualSteps(current)?.[0].config).toEqual({
      predicate: { op: "eq", left: { kind: "PLAN_INPUT", path: "/topic" }, right: { kind: "LITERAL", value: "ready" } },
    })
    fireEvent.change(screen.getByLabelText("데이터 경로 (JSON Pointer)"), { target: { value: "/topic/status" } })
    await user.click(screen.getByRole("button", { name: "조건 적용" }))
    current = onChange.mock.lastCall?.[0] as Plan
    expect(current.marker).toEqual(plan.marker)
    expect(getVisualSteps(current)?.[0].when).toBeNull()
    expect(getVisualSteps(current)?.[0].config).toMatchObject({
      predicate: { op: "eq", left: { kind: "PLAN_INPUT", path: "/topic/status" }, right: { kind: "LITERAL", value: "ready" } },
    })
  })

  it("preserves complex predicates and displays scalar numeric predicates without implicit edits", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan: Plan = {
      ...basePlan(),
      steps: [
        { id: "complex", name: "복합", type: "CONDITION", depends_on: [], config: { predicate: { op: "and", children: [{ op: "exists", operand: { kind: "PLAN_INPUT", path: "/a" } }] } } },
        { id: "typed", name: "숫자", type: "CONDITION", depends_on: [], config: { predicate: { op: "eq", left: { kind: "PLAN_INPUT", path: "/a" }, right: { kind: "LITERAL", value: 2 } } } },
      ],
    }
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "복합 단계 선택" }))
    expect(screen.getByText(/복합 조건식·특수 바인딩/)).toBeInTheDocument()
    expect(screen.queryByLabelText("판단 방법")).not.toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "숫자 단계 선택" }))
    expect(screen.getByLabelText("비교값 타입")).toHaveValue("number")
    expect(screen.getByLabelText("비교할 숫자")).toHaveValue("2")
    expect(onChange).not.toHaveBeenCalled()
  })

  it("shows simple CONDITION settings read-only on a published version", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan: Plan = {
      ...basePlan(),
      inputs: { topic: { type: "string", required: true, secret: false } },
    }
    const added = addConditionStepToPlan(plan, "input:topic")
    render(<WorkflowVisualEditor plan={added} readOnly onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "조건" }))
    expect(screen.getByRole("button", { name: "조건 단계 추가" })).toBeDisabled()
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "조건 분기 1 단계 선택" }))
    expect(screen.getByLabelText("판단 방법")).toBeDisabled()
    expect(screen.getByLabelText("판단 대상")).toBeDisabled()
    expect(screen.getByLabelText("데이터 경로 (JSON Pointer)")).toBeDisabled()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("patches response_step_ids only and preserves completion and Plan metadata", () => {
    const base = addStepToPlan(addStepToPlan(basePlan(), "TOOL", toolVersionId), "TOOL", toolVersionId)
    const plan: Plan = {
      ...base,
      completion: {
        success_policy: "ALL_REQUIRED",
        response_step_ids: ["tool_1"],
        custom_metadata: { retain: true },
      },
      extensions: { also_retain: true },
    }
    const selected = setResponseStepInPlan(plan, "tool_2", true)
    expect(getResponseStepIds(selected)).toEqual(["tool_1", "tool_2"])
    expect(selected.extensions).toEqual(plan.extensions)
    expect((selected.completion as Record<string, JsonValue>).custom_metadata).toEqual({ retain: true })
    expect(selected.steps).toEqual(plan.steps)
    expect(setResponseStepInPlan(selected, "tool_1", false)).toMatchObject({
      completion: { response_step_ids: ["tool_2"] },
    })
    expect(setResponseStepInPlan(plan, "missing", true)).toBe(plan)
    expect(setResponseStepInPlan(plan, "tool_1", true)).toBe(plan)
  })

  it("fails closed for malformed completion and protects LOOP body templates", () => {
    const plan: Plan = {
      ...basePlan(),
      steps: [
        { id: "loop", name: "반복", type: "LOOP", depends_on: [], config: { body_step_ids: ["inside"] } },
        { id: "inside", name: "본문", type: "TOOL", depends_on: [], config: { bindings: {} } },
        { id: "after", name: "완료", type: "TOOL", depends_on: ["loop"], config: { bindings: {} } },
      ],
    }
    expect(setResponseStepInPlan(plan, "inside", true)).toBe(plan)
    expect(getResponseStepIds(setResponseStepInPlan(plan, "after", true))).toEqual(["after"])

    const unsupported = { ...plan, completion: { response_step_ids: "after", future: true } }
    expect(getResponseStepIds(unsupported)).toBeNull()
    expect(setResponseStepInPlan(unsupported, "after", true)).toBe(unsupported)
  })

  it("lets users choose the final response step without editing JSON", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan = addStepToPlan(addStepToPlan(basePlan(), "TOOL", toolVersionId), "TOOL", toolVersionId)
    const { rerender } = render(
      <WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />,
    )
    expect(screen.queryByRole("checkbox", { name: "응답 단계: 도구 실행 2 (tool_2)" })).not.toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: /완료 응답 설정/ }))
    expect(screen.getByText(/응답 단계가 지정되지 않았습니다/)).toBeInTheDocument()
    await user.click(screen.getByRole("checkbox", { name: "응답 단계: 도구 실행 2 (tool_2)" }))
    const selected = onChange.mock.lastCall?.[0] as Plan
    expect(getResponseStepIds(selected)).toEqual(["tool_2"])

    rerender(<WorkflowVisualEditor plan={selected} readOnly={false} onChange={onChange} />)
    expect(screen.getByRole("checkbox", { name: "응답 단계: 도구 실행 2 (tool_2)" })).toBeChecked()
    expect(screen.queryByText(/응답 단계가 지정되지 않았습니다/)).not.toBeInTheDocument()
    expect(screen.getByRole("status")).toHaveTextContent(/초안 저장 후 서버 검증/)
  })

  it("shows response selection read-only and blocks unsupported JSON structure", async () => {
    const user = userEvent.setup()
    const plan = addStepToPlan(basePlan(), "TOOL", toolVersionId)
    const onChange = vi.fn()
    const { rerender } = render(
      <WorkflowVisualEditor plan={plan} readOnly onChange={onChange} />,
    )
    await user.click(screen.getByRole("button", { name: /완료 응답 설정/ }))
    expect(screen.getByRole("checkbox", { name: "응답 단계: 도구 실행 1 (tool_1)" })).toBeDisabled()
    rerender(
      <WorkflowVisualEditor
        plan={{ ...plan, completion: { response_step_ids: false } }}
        readOnly={false}
        onChange={onChange}
      />,
    )
    expect(screen.getByText(/완료 응답 구조를 읽을 수 없습니다/)).toBeInTheDocument()
    expect(screen.queryByRole("checkbox", { name: "응답 단계: 도구 실행 1 (tool_1)" })).not.toBeInTheDocument()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("preserves unknown complex predicates, loop config and plan metadata on visual edits", () => {
    const plan: Plan = {
      ...basePlan(),
      steps: [
        {
          id: "condition_1",
          name: "조건",
          type: "CONDITION",
          depends_on: [],
          required: true,
          timeout_seconds: 30,
          on_error: "FAIL_EXECUTION",
          when: {
            op: "exists",
            operand: { kind: "PLAN_INPUT", path: "/topic" },
          },
          config: {
            predicate: {
              op: "and",
              children: [
                {
                  op: "exists",
                  operand: { kind: "PLAN_INPUT", path: "/topic" },
                },
                {
                  op: "eq",
                  left: { kind: "LITERAL", value: 1 },
                  right: { kind: "LITERAL", value: 1 },
                },
              ],
            },
          },
        },
      ],
      extensions: { should_be_preserved: true },
    }
    const updated = updateStepInPlan(plan, "condition_1", (step) => ({
      ...step,
      name: "새 이름",
    }))
    expect(getVisualSteps(updated)?.[0].name).toBe("새 이름")
    expect(getVisualSteps(updated)?.[0].config).toEqual(
      getVisualSteps(plan)?.[0].config,
    )
    expect(getVisualSteps(updated)?.[0].when).toEqual(
      getVisualSteps(plan)?.[0].when,
    )
    expect(updated.extensions).toEqual(plan.extensions)
  })

  it("rejects cycles and keeps original step IDs and executable semantics", () => {
    const a = addStepToPlan(basePlan(), "TOOL", toolVersionId)
    const b = addStepToPlan(a, "TOOL", toolVersionId)
    const steps = getVisualSteps(b)!
    const bWithParent = { ...steps[1], depends_on: [steps[0].id] }
    expect(
      causesDependencyCycle(
        [steps[0], bWithParent],
        steps[0].id,
        bWithParent.id,
      ),
    ).toBe(true)
    expect(
      causesDependencyCycle(
        [steps[0], bWithParent],
        bWithParent.id,
        steps[0].id,
      ),
    ).toBe(false)
  })

  it("requires an active tool version; adding and binding are local only until parent saves", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const { rerender } = render(
      <WorkflowVisualEditor
        plan={basePlan()}
        readOnly={false}
        onChange={onChange}
      />,
    )
    await waitFor(() =>
      expect(listMCPTools).toHaveBeenCalledWith(
        expect.objectContaining({ status: "ACTIVE" }),
      ),
    )
    expect(
      screen.getByRole("button", { name: "도구 단계 추가" }),
    ).toBeDisabled()
    await user.selectOptions(
      screen.getByLabelText("사용할 MCP 도구"),
      activeTool.id,
    )
    await user.click(screen.getByRole("button", { name: "도구 단계 추가" }))
    expect(onChange).toHaveBeenCalledTimes(1)
    const newPlan = onChange.mock.calls[0][0] as Plan
    expect(getVisualSteps(newPlan)?.[0].config).toEqual({
      tool_version_id: toolVersionId,
      bindings: {},
    })

    rerender(
      <WorkflowVisualEditor
        plan={newPlan}
        readOnly={false}
        onChange={onChange}
      />,
    )
    await user.type(
      screen.getByRole("textbox", { name: "새 바인딩 이름" }),
      "topic",
    )
    await user.click(screen.getByRole("button", { name: "추가" }))
    const withBinding = onChange.mock.lastCall?.[0] as Plan
    expect(getVisualSteps(withBinding)?.[0].config).toEqual({
      tool_version_id: toolVersionId,
      bindings: { topic: { kind: "LITERAL", value: "" } },
    })
  })

  it("adds guided TOOL steps with canonical predecessors and true/false branches", () => {
    const base = addStepToPlan(basePlan(), "TOOL", toolVersionId)
    const condition = addConditionStepToPlan(base, "step:tool_1")
    const conditionId = getVisualSteps(condition)?.[1].id
    expect(conditionId).toBe("condition_2")

    const linked = addGuidedToolStepToPlan(base, toolVersionId, "tool_1", null, "날씨 확인")
    expect(getVisualSteps(linked)?.[1]).toMatchObject({
      name: "날씨 확인 실행", depends_on: ["tool_1"], when: null,
      config: { tool_version_id: toolVersionId, bindings: {} },
    })

    const truePlan = addGuidedToolStepToPlan(condition, toolVersionId, conditionId, true, "조회")
    const trueStep = getVisualSteps(truePlan)?.at(-1)
    expect(trueStep?.depends_on).toEqual([conditionId])
    expect(simpleBranchWhen(trueStep?.when)).toEqual({ conditionId, expected: true })

    const falsePlan = addGuidedToolStepToPlan(condition, toolVersionId, conditionId, false)
    expect(simpleBranchWhen(getVisualSteps(falsePlan)?.at(-1)?.when)).toEqual({
      conditionId, expected: false,
    })
    expect(falsePlan.inputs).toEqual(base.inputs)
    expect(falsePlan.completion).toEqual(base.completion)
    expect(condition.steps).toHaveLength(2)
    expect(addGuidedToolStepToPlan(condition, toolVersionId, conditionId, null)).toBe(condition)
    expect(addGuidedToolStepToPlan(condition, toolVersionId, "missing", true)).toBe(condition)
    expect(addGuidedToolStepToPlan(condition, "", "tool_1")).toBe(condition)
    expect(addGuidedToolStepToPlan(base, toolVersionId, "tool_1", true)).toBe(base)

    const scoped: Plan = { ...basePlan(), steps: [
      { id: "loop", name: "반복", type: "LOOP", depends_on: [], config: { body_step_ids: ["inside"] } },
      { id: "inside", name: "내부", type: "TOOL", depends_on: [], config: {} },
    ] }
    expect(addGuidedToolStepToPlan(scoped, toolVersionId, "loop")).toBe(scoped)
    expect(addGuidedToolStepToPlan(scoped, toolVersionId, "inside")).toBe(scoped)
  })

  it("guides a non-expert through adding a true-branch tool without editing JSON", async () => {
    const user = userEvent.setup()
    const plan = addConditionStepToPlan(
      addStepToPlan(basePlan(), "TOOL", toolVersionId), "step:tool_1",
    )
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await screen.findByRole("option", { name: /날씨 확인/ })
    await user.selectOptions(screen.getByLabelText("사용할 MCP 도구"), activeTool.id)
    await user.selectOptions(screen.getByLabelText("이전에 실행할 단계 (선택)"), "condition_2")
    expect(screen.getByRole("button", { name: "도구 단계 추가" })).toBeDisabled()
    await user.selectOptions(screen.getByLabelText("어떤 조건 결과에서 실행할까요?"), "true")
    await user.click(screen.getByRole("button", { name: "도구 단계 추가" }))
    const updated = onChange.mock.lastCall?.[0] as Plan
    const step = getVisualSteps(updated)?.at(-1)
    expect(step?.depends_on).toEqual(["condition_2"])
    expect(simpleBranchWhen(step?.when)).toEqual({ conditionId: "condition_2", expected: true })
    expect(step?.name).toBe("날씨 확인 실행")
    expect(screen.getByLabelText("이전에 실행할 단계 (선택)")).toHaveValue("")
    expect(screen.queryByLabelText("어떤 조건 결과에서 실행할까요?")).not.toBeInTheDocument()
  })

  it("searches active tools server-side and pages through results", async () => {
    const user = userEvent.setup()
    const secondTool = {
      ...activeTool,
      id: "55555555-5555-4555-8555-555555555555",
      remote_name: "list_tasks",
      display_name: "업무 목록",
      current_version_id: "66666666-6666-4666-8666-666666666666",
    }
    vi.mocked(listMCPTools).mockImplementation(async (params) => ({
      items: params?.page === 2 ? [secondTool] : [activeTool],
      page: params?.page ?? 1,
      page_size: 100,
      total: 101,
      has_next: params?.page === 1,
    }))
    const onChange = vi.fn()
    render(<WorkflowVisualEditor plan={basePlan()} readOnly={false} onChange={onChange} />)
    await waitFor(() => expect(screen.getByRole("button", { name: "다음 도구 페이지" })).toBeEnabled())
    await user.click(screen.getByRole("button", { name: "다음 도구 페이지" }))
    await waitFor(() => expect(listMCPTools).toHaveBeenCalledWith(
      expect.objectContaining({ page: 2, status: "ACTIVE" }),
    ))
    await screen.findByRole("option", { name: /업무 목록/ })
    await user.selectOptions(screen.getByLabelText("사용할 MCP 도구"), secondTool.id)
    await user.click(screen.getByRole("button", { name: "도구 단계 추가" }))
    expect(getVisualSteps(onChange.mock.lastCall?.[0] as Plan)?.[0].config).toEqual({
      tool_version_id: secondTool.current_version_id, bindings: {},
    })
    await user.type(screen.getByLabelText("도구 검색어"), "날씨")
    await user.click(screen.getByRole("button", { name: "검색" }))
    await waitFor(() => expect(listMCPTools).toHaveBeenCalledWith(
      expect.objectContaining({ page: 1, q: "날씨", status: "ACTIVE" }),
    ))
  })

  it("shows plain Korean binding options without changing canonical binding data", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan = addStepToPlan(basePlan(), "TOOL", toolVersionId)
    const { rerender } = render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "도구 실행 1 단계 선택" }))
    const details = screen.getByText("도구 버전 정보 (고급)").closest("details")
    expect(details).not.toBeNull()
    expect(details).not.toHaveAttribute("open")
    expect(screen.getByText("도구 입력값")).toBeInTheDocument()
    await user.type(screen.getByRole("textbox", { name: "새 바인딩 이름" }), "topic")
    await user.click(screen.getByRole("button", { name: "추가" }))
    const withBinding = onChange.mock.lastCall?.[0] as Plan
    rerender(<WorkflowVisualEditor plan={withBinding} readOnly={false} onChange={onChange} />)
    expect(screen.getByRole("option", { name: "직접 입력" })).toHaveValue("LITERAL")
    expect(screen.getByRole("option", { name: "실행 시 입력값" })).toHaveValue("PLAN_INPUT")
    expect(screen.getByRole("option", { name: "이전 단계 결과" })).toHaveValue("STEP_OUTPUT")
    await user.selectOptions(screen.getByRole("combobox", { name: "topic 바인딩 종류" }), "PLAN_INPUT")
    const updated = onChange.mock.lastCall?.[0] as Plan
    expect(getVisualSteps(updated)?.[0].config).toEqual({
      tool_version_id: toolVersionId,
      bindings: { topic: { kind: "PLAN_INPUT", path: "/" } },
    })
  })

  it("never permits writes from the visual editor for a published version", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(
      <WorkflowVisualEditor
        plan={addStepToPlan(basePlan(), "TOOL", toolVersionId)}
        readOnly
        onChange={onChange}
      />,
    )
    expect(
      screen.getByRole("button", { name: "도구 단계 추가" }),
    ).toBeDisabled()
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: /도구 실행/ }))
    expect(screen.getByRole("textbox", { name: "단계 이름" })).toBeDisabled()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("applies the graph connection guards to right-hand dependency checkboxes", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan: Plan = {
      ...basePlan(),
      steps: [
        { id: "a", name: "첫 단계", type: "TOOL", depends_on: [], config: { bindings: {} } },
        { id: "b", name: "둘째 단계", type: "TOOL", depends_on: ["a"], config: { bindings: { input: { kind: "STEP_OUTPUT", step_id: "a", path: "/value" } } } },
        { id: "c", name: "셋째 단계", type: "TOOL", depends_on: [], config: { bindings: {} } },
      ],
    }
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "둘째 단계 단계 선택" }))

    const dependencies = within(screen.getByRole("group", { name: "선행 단계 선택" }))
    expect(dependencies.getByRole("checkbox", { name: "셋째 단계 (c)" })).toBeDisabled()
    expect(dependencies.getByText(/다중 선행/)).toBeInTheDocument()
    expect(dependencies.getByRole("checkbox", { name: "첫 단계 (a)" })).toBeDisabled()
    expect(dependencies.getByText(/STEP_OUTPUT/)).toBeInTheDocument()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("shows canonical branch nodes in graph mode without modifying the Plan", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan: Plan = {
      ...basePlan(),
      steps: [
        { id: "probe", name: "도구 조회", type: "TOOL", depends_on: [], config: {} },
        { id: "condition", name: "조건 판단", type: "CONDITION", depends_on: ["probe"], config: { predicate: { op: "exists", operand: { kind: "PLAN_INPUT", path: "/topic" } } } },
        { id: "true", name: "참 분기", type: "TOOL", depends_on: ["condition"], config: {} },
        { id: "false", name: "거짓 분기", type: "TOOL", depends_on: ["condition"], config: {} },
        { id: "join", name: "합류", type: "JOIN", depends_on: ["true", "false"], config: { policy: "ALL_COMPLETE" } },
      ],
    }
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    const graph = await screen.findByLabelText("워크플로 그래프")
    expect(within(graph).getByText("조건 판단")).toBeInTheDocument()
    expect(within(graph).getByText("참 분기")).toBeInTheDocument()
    expect(within(graph).getByText("거짓 분기")).toBeInTheDocument()
    expect(within(graph).getByText("합류")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "그래프" }))
    expect(await screen.findByLabelText("워크플로 그래프")).toBeInTheDocument()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("edits only canonical Boolean CONDITION gates while preserving Plan and config", () => {
    const plan: Plan = {
      ...basePlan(),
      marker: { keep: "yes" },
      steps: [
        { id: "probe", name: "조회", type: "TOOL", depends_on: [], config: { bindings: {} } },
        { id: "cond", name: "조건", type: "CONDITION", depends_on: ["probe"], config: { predicate: { op: "exists", operand: { kind: "STEP_OUTPUT", step_id: "probe", path: "/" } } } },
        { id: "branch", name: "후속", type: "TOOL", depends_on: ["cond"], when: null, config: { bindings: { topic: { kind: "LITERAL", value: "x" } }, custom: 15 } },
      ],
    }
    expect(branchConditionSources(getVisualSteps(plan)!, "branch").map((item) => item.id)).toEqual(["cond"])
    const whenTrue = setStepBranchWhenInPlan(plan, "branch", "cond")
    const expected = {
      op: "eq",
      left: { kind: "STEP_OUTPUT", step_id: "cond", path: "/condition_result" },
      right: { kind: "LITERAL", value: true },
    }
    expect(getVisualSteps(whenTrue)?.[2].when).toEqual(expected)
    expect(simpleBranchWhen(getVisualSteps(whenTrue)?.[2].when)).toEqual({ conditionId: "cond", expected: true })
    expect(whenTrue.marker).toEqual(plan.marker)
    expect(getVisualSteps(whenTrue)?.[2].config).toEqual(getVisualSteps(plan)?.[2].config)
    expect(plan.steps).not.toEqual(whenTrue.steps)
    expect(setStepBranchWhenInPlan(whenTrue, "branch", "cond")).toBe(whenTrue)

    const whenFalse = setStepBranchWhenInPlan(whenTrue, "branch", "cond", false)
    expect(getVisualSteps(whenFalse)?.[2].when).toEqual({
      ...expected, right: { kind: "LITERAL", value: false },
    })
    expect(getVisualSteps(setStepBranchWhenInPlan(whenFalse, "branch", null))?.[2].when).toBeNull()
    expect(setStepBranchWhenInPlan(plan, "branch", "probe")).toBe(plan)
    expect(setStepBranchWhenInPlan(plan, "probe", "cond")).toBe(plan)
  })

  it("does not rewrite advanced/malformed/foreign when or LOOP body gates", () => {
    const plan: Plan = {
      ...basePlan(),
      steps: [
        { id: "cond", name: "조건", type: "CONDITION", depends_on: [], config: { predicate: { op: "exists", operand: { kind: "LITERAL", value: "x" } } } },
        { id: "advanced", name: "복합", type: "TOOL", depends_on: ["cond"], when: { op: "and", children: [{ op: "exists", operand: { kind: "PLAN_INPUT", path: "/x" } }] }, config: {} },
        { id: "extra", name: "확장", type: "TOOL", depends_on: ["cond"], when: { op: "eq", left: { kind: "STEP_OUTPUT", step_id: "cond", path: "/condition_result" }, right: { kind: "LITERAL", value: true }, future: 1 }, config: {} },
        { id: "foreign", name: "외부", type: "TOOL", depends_on: [], when: { op: "eq", left: { kind: "STEP_OUTPUT", step_id: "cond", path: "/condition_result" }, right: { kind: "LITERAL", value: true } }, config: {} },
        { id: "loop", name: "반복", type: "LOOP", depends_on: [], config: { body_step_ids: ["inside"] } },
        { id: "inside", name: "반복 본문", type: "TOOL", depends_on: ["cond"], when: null, config: {} },
      ],
    }
    for (const id of ["advanced", "extra", "foreign", "inside", "loop"]) {
      expect(setStepBranchWhenInPlan(plan, id, "cond")).toBe(plan)
      expect(setStepBranchWhenInPlan(plan, id, null)).toBe(plan)
    }
    expect(simpleBranchWhen(getVisualSteps(plan)?.[2].when)).toBeNull()
    expect(branchConditionSources(getVisualSteps(plan)!, "inside")).toEqual([])
  })

  it("sets true/false branch in the visual editor and shows it on the graph", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan: Plan = {
      ...basePlan(),
      steps: [
        { id: "cond", name: "조건 판단", type: "CONDITION", depends_on: [], config: { predicate: { op: "exists", operand: { kind: "LITERAL", value: "x" } } } },
        { id: "branch", name: "후속 도구", type: "TOOL", depends_on: ["cond"], when: null, config: { bindings: {} } },
      ],
    }
    const { rerender } = render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "후속 도구 단계 선택" }))
    expect(screen.getByLabelText("조건 기준 단계")).toHaveValue("")
    await user.selectOptions(screen.getByLabelText("조건 기준 단계"), "cond")
    let current = onChange.mock.lastCall?.[0] as Plan
    expect(simpleBranchWhen(getVisualSteps(current)?.[1].when)?.expected).toBe(true)
    rerender(<WorkflowVisualEditor plan={current} readOnly={false} onChange={onChange} />)
    await user.selectOptions(screen.getByLabelText("조건 결과"), "false")
    current = onChange.mock.lastCall?.[0] as Plan
    expect(simpleBranchWhen(getVisualSteps(current)?.[1].when)?.expected).toBe(false)
    rerender(<WorkflowVisualEditor plan={current} readOnly={false} onChange={onChange} />)
    expect(screen.getByLabelText("조건 결과")).toHaveValue("false")
    await user.click(screen.getByRole("button", { name: "그래프" }))
    expect(await screen.findByText("조건 판단: 거짓일 때 실행")).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText("조건 기준 단계"), "")
    current = onChange.mock.lastCall?.[0] as Plan
    expect(getVisualSteps(current)?.[1].when).toBeNull()
  })

  it("keeps advanced when read-only and protects branch ancestry on disconnect", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const plan: Plan = {
      ...basePlan(),
      steps: [
        { id: "cond", name: "조건", type: "CONDITION", depends_on: [], config: { predicate: { op: "exists", operand: { kind: "LITERAL", value: true } } } },
        { id: "advanced", name: "복합", type: "TOOL", depends_on: ["cond"], when: { op: "not", child: { op: "exists", operand: { kind: "PLAN_INPUT", path: "/topic" } } }, config: {} },
        { id: "simple", name: "기본", type: "TOOL", depends_on: ["cond"], when: { op: "eq", left: { kind: "STEP_OUTPUT", step_id: "cond", path: "/condition_result" }, right: { kind: "LITERAL", value: false } }, config: {} },
      ],
    }
    render(<WorkflowVisualEditor plan={plan} readOnly={false} onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "복합 단계 선택" }))
    expect(screen.getByText(/기존 복합·특수 when/)).toBeInTheDocument()
    expect(screen.queryByLabelText("조건 기준 단계")).not.toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "기본 단계 선택" }))
    expect(screen.getByLabelText("조건 결과")).toHaveValue("false")
    const dependencies = within(screen.getByRole("group", { name: "선행 단계 선택" }))
    expect(dependencies.getByRole("checkbox", { name: "조건 (cond)" })).toBeDisabled()
    expect(dependencies.getByText(/STEP_OUTPUT/)).toBeInTheDocument()
    expect(onChange).not.toHaveBeenCalled()
  })

  it("shows existing branch details without allowing published-version edits", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const base: Plan = {
      ...basePlan(),
      steps: [
        { id: "cond", name: "조건", type: "CONDITION", depends_on: [], config: {} },
        { id: "branch", name: "후속", type: "TOOL", depends_on: ["cond"], when: { op: "eq", left: { kind: "STEP_OUTPUT", step_id: "cond", path: "/condition_result" }, right: { kind: "LITERAL", value: false } }, config: {} },
      ],
    }
    render(<WorkflowVisualEditor plan={base} readOnly onChange={onChange} />)
    await user.click(screen.getByRole("button", { name: "목록" }))
    await user.click(screen.getByRole("button", { name: "후속 단계 선택" }))
    expect(screen.getByLabelText("조건 기준 단계")).toBeDisabled()
    expect(screen.getByLabelText("조건 결과")).toBeDisabled()
    expect(onChange).not.toHaveBeenCalled()
  })
})
