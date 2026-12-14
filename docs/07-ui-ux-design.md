# MCPFlow UI/UX 설계서

> **MCPFlow - MCP-based AI Agent Automation Platform**

| 항목 | 내용 |
|---|---|
| 문서 ID | `MCPF-UIUX-001` |
| 문서 버전 | `v0.2` |
| 상태 | Draft - 정합성 통합본 / Figma Make 기준 |
| 기준 문서 | `01` v0.3, `02` v0.3, `04` v0.2, `05` v0.2, `06` v0.2 |
| 공식 과제명 | MCP 연계 업무 자동화 AI 에이전트 개발 |
| 개발 프로젝트명 | MCPFlow |
| 최종 수정일 | 2026-09-02 |

---

## 1. 문서 목적

본 문서는 MCPFlow의 정보구조(IA), 화면 ID, Route, 역할별 접근범위, 공통 Component, 화면 상태, 주요 사용자 흐름 및 Figma Make 구현기준을 정의한다.

UI는 Backend 상태를 표현하는 계층이다. `05-data-model.md`에 없는 상태를 화면 편의를 위해 새 Domain 상태로 만들지 않는다.

---

## 2. UX 원칙

1. 일반 사용자는 자연어 요청과 결과에 집중한다.
2. 계획과 실제 실행을 시각적으로 구분한다.
3. 내부 chain-of-thought 대신 공개 가능한 분석·선택·계획 요약만 표시한다.
4. 위험 Tool은 side effect, 대상, 입력, 승인 여부를 명확히 보여준다.
5. 상태는 Backend snapshot/event가 원본이다.
6. 색상만으로 상태를 표현하지 않는다.
7. Loading/Empty/Error/Permission/Conflict를 정상 화면과 동등하게 설계한다.
8. Figma Make 생성코드는 API/상태/권한 계약을 변경하지 않는다.

---

## 3. Information Architecture

```text
MCPFlow
├─ Dashboard
│
├─ Work
│  ├─ Agent Run
│  ├─ Executions
│  ├─ Schedules
│  └─ Approvals
│
├─ Build
│  ├─ Agents
│  └─ Workflows
│
├─ MCP
│  ├─ MCP Servers
│  ├─ MCP Tools
│  ├─ External Discovery
│  └─ Tool Factory
│
└─ Administration
   ├─ Users & Roles
   ├─ Approval Policies
   ├─ Model Profiles
   ├─ Audit Logs
   ├─ Jobs
   └─ System Settings
```

Permission이 없는 메뉴는 숨기되 직접 URL/API 접근은 Backend가 최종 차단한다.

MCP-UX-07A: Agent 편집에서 저장·검증·게시·삭제 동작은 화면 단위로 중복 실행을 막는다. 변경 없는 저장된 초안은 재사용하고, 신규 버전 생성에는 조회한 최신 version_no를 `expected_latest_version_no`로 전달한다. 충돌 시 서버가 409로 거절하므로 최신 목록 확인 후 명시적으로 재시도한다. 버전 생성 성공 뒤 Tool Grant 저장 실패 시 알려진 같은 초안 ID로 재시도한다. 게시된 버전은 수정하지 않고 기존 명시적 새 버전 흐름을 유지한다.

---

## 4. Screen ID 및 Route

### 사용자 업무

| Screen ID | 화면 | Route | 사용자 |
|---|---|---|---|
| `SCR-AUTH-001` | 로그인 | `/login` | 전체 |
| `SCR-DASH-001` | Dashboard | `/` | 인증 사용자 |
| `SCR-RUN-001` | Agent 실행 시작 | `/run` | User |
| `SCR-RUN-002` | Agent 대화/실행 상세 | `/run/:conversationId` | User |
| `SCR-EXE-001` | 실행이력 | `/executions` | User, Operator |
| `SCR-EXE-002` | 실행 상세 | `/executions/:executionId` | User, Operator, Approver, Auditor |
| `SCR-SCH-001` | 예약 목록 | `/schedules` | User, Operator |
| `SCR-SCH-002` | 예약 등록/수정 | `/schedules/new`, `/schedules/:id/edit` | User, Operator |
| `SCR-APR-001` | 승인 목록 | `/approvals` | Approver |
| `SCR-APR-002` | 승인 상세 | `/approvals/:approvalId` | Approver |

### Agent/Workflow

| ID | 화면 | Route |
|---|---|---|
| `SCR-AGT-001` | Agent 목록 | `/agents` |
| `SCR-AGT-002` | Agent 상세/Version | `/agents/:agentId` |
| `SCR-AGT-003` | Agent Draft 편집 | `/agents/:agentId/versions/:versionId/edit` |
| `SCR-WF-001` | Workflow 목록 | `/workflows` |
| `SCR-WF-002` | Workflow 상세/Version | `/workflows/:workflowId` |
| `SCR-WF-003` | Workflow Designer | `/workflows/:workflowId/versions/:versionId/edit` |

### MCP/확장

| ID | 화면 | Route |
|---|---|---|
| `SCR-MCP-001` | MCP Server 목록 | `/mcp/servers` |
| `SCR-MCP-002` | MCP Server 등록 | `/mcp/servers/new` |
| `SCR-MCP-003` | MCP Server 상세 | `/mcp/servers/:serverId` |
| `SCR-TOOL-001` | MCP Tool 목록 | `/mcp/tools` |
| `SCR-TOOL-002` | MCP Tool 상세 | `/mcp/tools/:toolId` |
| `SCR-DISC-001` | External Discovery | `/mcp/discovery` |
| `SCR-FAC-001` | Tool Factory 목록 | `/tool-factory` |
| `SCR-FAC-002` | Tool Factory 생성 | `/tool-factory/new` |
| `SCR-FAC-003` | Factory Build 상세 | `/tool-factory/:buildId` |

### Administration

| ID | 화면 | Route |
|---|---|---|
| `SCR-USR-001` | 사용자 목록 | `/admin/users` |
| `SCR-USR-002` | 사용자 상세 | `/admin/users/:userId` |

OPS-USER-01 사용자 삭제 UX:

- 사이드바 사용자/역할 메뉴와 삭제 버튼은 live `ADMIN` Role(`GET /auth/permissions.role_codes`) 기준으로 표시한다. Backend ADMIN membership이 최종 권한이다.
- 목록·상세에 삭제 버튼과 한글 확인창을 제공한다. 확인 후에만 `DELETE /users/{id}` + `If-Match`를 호출한다.
- 자기 자신은 버튼을 비활성화하고 안내한다. 마지막 ACTIVE 관리자·운영 의존성·버전 충돌·권한 부족은 서버 error code 기준 한글 안내로 표시한다.
- 버전 충돌 시 최신 사용자를 다시 조회한다. `PermissionGate`는 UX 보조일 뿐이며 Backend가 최종 권한이다.
- 삭제 확인 문구는 soft-deleted `username` 재사용 불가만 안내한다. 이메일 재사용 금지처럼 잘못된 문구를 쓰지 않는다.

OPS-USER-03 시스템 관리 접근 UX:

- 사용자/역할/모델 설정/백그라운드 작업/시스템 설정 메뉴와 직접 URL은 live ADMIN Role 기준으로 제한한다. 승인 정책·감사 기록은 기존 정식 Permission 기준을 유지한다. 허용 하위 메뉴가 없으면 시스템 관리 그룹을 숨긴다.
- Model Profile 변경 및 연결 테스트 API의 서버 권한은 docs/06을 따른다. Agent 편집의 모델 조회는 유지한다. Jobs/설정 등 기존 시연 화면을 실제 관리 API로 전환하지 않는다.

OPS-USER-02 사용자 등록·수정 UX:

- 목록에 `사용자 등록` 버튼과 한글 등록 폼(아이디/이름/이메일/초기 비밀번호/비밀번호 확인/역할/상태)을 제공한다.
- 상세 기본 정보에서 이름·이메일·상태를 수정하고, 비밀번호 재설정 대화상자를 제공한다. 아이디(username)는 수정하지 않는다.
- 역할/ResourceGrant/삭제 UI는 유지한다. 중복 아이디·입력 오류·권한 부족·version conflict는 한글 안내로 표시한다.
| `SCR-RBAC-001` | Role/Permission | `/admin/roles` |
| `SCR-APR-POL-001` | Approval Policy | `/admin/approval-policies` |
| `SCR-MDL-001` | Model Profile 목록 | `/admin/model-profiles` |
| `SCR-MDL-002` | Model Profile 상세 | `/admin/model-profiles/:profileId` |
| `SCR-AUD-001` | Audit Logs | `/admin/audit-logs` |
| `SCR-JOB-001` | Job 목록 | `/admin/jobs` |
| `SCR-JOB-002` | Job 상세 | `/admin/jobs/:jobId` |
| `SCR-SET-001` | System Settings | `/admin/settings` |

역할·사용자 도구·Workflow 접근 권한 화면에서는 기존 exact `MCP_TOOL` 및
`WORKFLOW` ResourceGrant를 개별 추가/해제할 수 있다. Workflow 목록은
`listWorkflows` 전체 페이지를 조회하며 이름·상태·공개 범위·UUID를 표시한다.
PRIVATE 등 공개 범위도 서버가 반환한 범위만 표시하고, 목록 조회 실패 시
권한을 우회해 표시하거나 부여하지 않는다. Workflow 실행에는
`workflow.execute` Permission과 해당 WORKFLOW ResourceGrant가 모두 필요하며,
직접 grant와 역할 상속 grant는 별개로 안내한다. 편의 기능으로 기존 ToolPolicy의
`READ_ONLY` + `allow_auto_select=true` + 확인·승인 불필요 조건을 모두 만족하는
ACTIVE Tool을 조회해 명시적으로 선택·확인한 뒤, 동일한 개별 ResourceGrant API로
부여할 수 있다. 미설정/조회 실패 정책은 추천에서 제외하고, AgentVersion Tool Grant와
실행자의 `mcp.tool.execute` Permission·실행 직전 재검증은 별도로 유지한다.
WorkflowDetail 실행 준비는 `GET /workflows/{id}/execution-authorization`로
현재 사용자 유효 권한을 확인한다(기능 권한 목록만으로 실행 가능으로 추정하지 않음).

---

## 5. Global Layout

Desktop 기본:

```text
┌──────────────────────────────────────────────────────────────┐
│ Top Bar                                      User / Profile  │
├──────────────┬───────────────────────────────────────────────┤
│ Sidebar      │ Breadcrumb / Page Header                     │
│              ├───────────────────────────────────────────────┤
│              │ Page Content                                  │
└──────────────┴───────────────────────────────────────────────┘
```

- Dashboard/List/Designer/Execution은 넓은 content width 사용
- 일반 설정 Form은 readable max width 사용
- JSON/Plan/Log viewer는 넓은 영역 우선
- Desktop 우선, Tablet에서는 Sidebar collapse, Mobile은 핵심 조회/승인 위주

---

## 6. 공통 Component

```text
AppShell
PageHeader
Breadcrumb
DataTable
FilterBar
StatusBadge
EmptyState
ErrorState
LoadingSkeleton
ConfirmDialog
DangerDialog
SidePanel
JsonViewer
CodeEditor
Timeline
StepGraph
MetricCard
PermissionGate
AsyncJobStatus
ConflictBanner
RiskBanner
VersionBadge
VerificationBadge
RuntimeInputPanel
```

`PermissionGate`는 UX helper일 뿐 보안 원본이 아니다.

로그인 Session의 `GET /auth/permissions` 유효 권한 코드(정식 bootstrap catalog)로
메뉴·버튼 표시를 제어한다. Mock 권한 코드(`agent.view`, `admin.view` 등)를
사용하지 않는다. 대응이 불명확한 화면은 게이트 없이 기존 표시를 보존한다.
부모 메뉴는 허용된 하위 메뉴가 하나 이상일 때만 표시한다.

---

## 7. Canonical Status 표시

### 7.1 Agent Request

```text
RECEIVED
ANALYZING
RETRIEVING
SELECTING
BUILDING_PARAMETERS
PLANNING
VALIDATING
WAITING_INPUT
WAITING_CONFIRMATION
READY
REJECTED
FAILED
CANCELLED
```

### 7.2 Execution

```text
CREATED
QUEUED
RUNNING
WAITING_INPUT
WAITING_APPROVAL
CANCEL_REQUESTED
SUCCEEDED
PARTIALLY_SUCCEEDED
FAILED
CANCELLED
TIMED_OUT
```

### 7.3 Step

```text
PENDING READY RUNNING WAITING_INPUT WAITING_APPROVAL
SUCCEEDED FAILED SKIPPED TIMED_OUT CANCELLED UNKNOWN_OUTCOME
```

### 7.4 Tool

```text
DISCOVERED ACTIVE INACTIVE MISSING BLOCKED
```

Tool Version validation:

```text
VALID INVALID WARNING
```

Tool Verification:

```text
PENDING VERIFIED FAILED EXPIRED
```

### 7.5 Version

AgentVersion/WorkflowVersion:

```text
DRAFT PUBLISHED DEPRECATED
```

UI에서 `PARTIAL`, Execution `REJECTED/EXPIRED`, Tool `UNAVAILABLE/INVALID` 같은 별도 상태를 만들지 않는다.

---

## 8. StatusBadge 의미

| 의미 | 대표 상태 |
|---|---|
| Neutral | `DRAFT`, `CREATED`, `QUEUED`, `PENDING` |
| Processing | `ANALYZING`, `PLANNING`, `RUNNING` |
| Waiting | `WAITING_INPUT`, `WAITING_CONFIRMATION`, `WAITING_APPROVAL`, `CANCEL_REQUESTED` |
| Success | `ACTIVE`, `PUBLISHED`, `SUCCEEDED`, `APPROVED`, `VERIFIED` |
| Warning | `PARTIALLY_SUCCEEDED`, `WARNING`, `MISSING`, `UNKNOWN_OUTCOME` |
| Error | `FAILED`, `REJECTED`, `TIMED_OUT`, `BLOCKED`, `INVALID` |
| Disabled | `INACTIVE`, `CANCELLED`, `EXPIRED`, `ARCHIVED`, `DEPRECATED` |

정확한 색상 token은 Figma Design System에서 확정한다.

---

## 9. 공통 화면 상태

모든 비정적 화면에 다음 Variant를 설계한다.

```text
Initial Loading
Loaded
Empty
Filtered Empty
Error
Permission Denied
Dependency Error
Saving
Saved
Conflict
Inactive/Archived
```

오류 화면은 가능한 경우 사용자용 메시지, `request_id`, retry 가능 여부를 표시한다. Permission 오류와 저장 충돌을 Toast만으로 처리하지 않는다.

---

# 10. Dashboard

`SCR-DASH-001`은 Role별 widget을 제공한다.

공통:

- 최근 실행
- 성공/부분성공/실패 요약
- 나의 `WAITING_INPUT`/`WAITING_APPROVAL`
- 최근 Agent/Workflow

Operator/Admin:

- Execution 상태/지연
- MCP Server 상태
- Tool `MISSING/BLOCKED`
- 검증 만료/실패 Tool
- 실패 Job
- 예약 실패/중복정책
- Tool Mapping 평가 요약

Widget 클릭은 필터가 적용된 상세목록으로 이동한다.

---

# 11. Agent 실행 UX

## 11.1 사용자 흐름

```text
기본 Agent 자동 지정 (필요 시 직접 선택)
 → 자연어 입력
 → Agent Request 분석
 → 추가정보가 필요하면 WAITING_INPUT
 → Plan 생성/검증
 → 확인 필요 시 WAITING_CONFIRMATION
 → READY
 → Execution 생성
 → 실행 진행
 → 실행 중 MCP 입력 필요 시 Execution WAITING_INPUT
 → 승인 필요 시 WAITING_APPROVAL
 → 최종 결과
```

운영 관리자가 기본 Agent를 지정하면 일반 Agent Run에서는 Agent 선택란 없이 바로 지시문을 입력한다. `GET /agent-requests/available-agents`의 `default_agent_id`가 없으면 기존 직접 선택 모드를 유지한다. 사용자는 언제든 'Agent 직접 선택'으로 전환할 수 있다. 자동 모드에서는 `POST /agent-requests`의 `agent_id`를 생략하며, 서버에서 가시성·ACTIVE/PUBLISHED를 재검증하고 AgentVersion을 고정한다.

**Planning 전 WAITING_INPUT**과 **Execution 중 MRTR WAITING_INPUT**을 UI에서 구분한다.

Agent Run의 `READY`는 실행 완료가 아니다. 채팅형에서는 서버가
`safe_auto_execute=true`(단일 또는 순차 2개 `READ_ONLY` Tool, 확인·승인 불필요)로
표시한 경우에만 같은 채팅 화면에서 Execution을 자동 시작하고 SSE/상태로 진행을
표시한다. 순차 pair는 단계 상태와 최종 결과만 채팅에 요약하고 결과 카드 중복
표시는 하지 않는다. 그 외 READY·확인·승인·입력 누락은 채팅에 질문/안내만 하고
실행하지 않는다. 비안전 경로의 명시 확인과 `Idempotency-Key`는 유지한다. 완료 후
소유자 전용 `GET .../chat-result`로 Tool 응답 안전성을 확인한 뒤 성공 결과에만 `POST .../compose-answer`를 호출하여 Agent 설정 LLM의 근거 기반 한국어 답변을 표시한다. 모델 오류 시 기존 결정적 요약으로 돌아가며, 생성 답변은 서버 ConversationMessage에 Execution 단위로 캐시되어 F5 재진입 때 재사용한다. 품종·수명·특징 등 실제 Tool 결과에 없는 사실은 추측하지 않는다. 고급 보기로
기존 단계별 UI·실행 상세(`/executions/:executionId`)에 접근한다. F5 재진입 시
`agent_request_id`로 기존 실행을 복원하고 중복 시작을 막는다. 다른 MCP Tool도 출력 스키마로 검증된 안전한 구조화 결과가 있으면 `display_items`가 비어 있어도 답변 생성 POST를 호출한다. 응답 형식이 불명확하거나 안전한 투영이 없을 때는 기존 안내 문구만 보여준다. MCP-ANS-01B: 기존 `answer_text`에 Backend가 실제 조회 근거에서 추출한 제한된 참고 출처와 부분 근거 안내를 추가한다. 모델 오류 시에도 가능한 참고 출처를 결정적 대체 응답으로 제공한다. 참고 출처는 문장별 인용 또는 외부 사이트 검증을 의미하지 않는다.
MCP-UX-06G: 현재 요청과 Execution ID가 일치하는 성공 결과에만 기본 접힌 `실제 조회 결과 펼쳐보기`를 제공한다. `chat-result.result_details`의 허용된 필드만 일반 텍스트로 표시하며 URL을 자동 실행하거나 클릭 가능한 링크로 변환하지 않는다. 원본 전체 응답이 아니며 비가용 상세는 안내만 제공한다. 펼치기/접기 자체는 추가 API 호출이나 실행을 발생시키지 않는다.

예:

```text
Agent needs information
MCP Tool requests information
```

## 11.2 Layout

```text
┌──────────────────────────────┬──────────────────────────────┐
│ Conversation                 │ Plan / Execution            │
│                              │                              │
│ User                         │ Request status              │
│ Assistant summary            │ Plan steps                  │
│ Clarification/Confirmation   │ Execution progress          │
│ Runtime MCP input            │                              │
│ Result                       │ [Open execution details]    │
│------------------------------│                              │
│ Ask MCPFlow...       [Send]  │                              │
└──────────────────────────────┴──────────────────────────────┘
```

## 11.3 Message/Card 유형

- User Message
- Public Analysis Summary
- Clarification Card
- Plan Card
- Confirmation Card
- Execution Card
- Runtime MCP Input Card
- Approval Waiting Card
- Result Message
- Error Message

내부 system prompt, model chain-of-thought, secret, 권한 내부규칙은 표시하지 않는다.

## 11.4 Plan Card

기본 표시:

- 목적
- Step 수
- 사용할 Tool 표시명
- `risk_class`
- 외부 전송/생성/수정/삭제 영향
- 사용자 확인/승인 여부

고급 펼침:

- Tool Server/Version
- Dependency
- non-secret Parameter
- timeout/retry 요약

---

# 12. Execution 상세 UX

`SCR-EXE-002`:

```text
Execution #...
Status / Source / Agent / Workflow / Initiator / Duration
                                              [Cancel]

[Overview] [Steps] [Events] [Inputs/Outputs] [Audit]

Step Graph
A → B ─┬→ D
       └→ C
```

표시 대상:

- Plan snapshot summary
- Step dependency
- Step status
- Attempts
- ToolVersion
- input/output summary
- error/error layer
- Verification/Approval link
- MRTR input rounds

### Cancel

`CANCEL_REQUESTED`가 intermediate status임을 표시한다. 버튼 클릭 직후 `CANCELLED`로 가정하지 않는다.

### Retry

- 안전한 retry만 표시
- 새 Attempt인지 새 Execution인지 label 구분
- `UNKNOWN_OUTCOME`에는 자동 Retry CTA를 제공하지 않고 운영 확인 안내

---

# 13. Runtime MCP Input UX

Execution 중 Current MCP MRTR 또는 Legacy adapter 사용자입력이 발생하면 `RuntimeInputPanel`을 사용한다.

표시:

- 요청한 MCP Server/Tool
- 사용자 친화적 message
- 입력 schema 기반 control
- 남은시간/만료
- 외부효과 관련 경고

`requestState` 같은 resume token은 사용자에게 표시하지 않는다.

사용자 응답은 `06`의 `/executions/:id/input-requests/.../responses` API를 사용한다.

---

# 14. Approval UX

## Approval 목록

- 목적
- 요청자
- Agent/Workflow
- Tool
- `risk_class`
- 요청/만료 시각
- status

## Approval 상세

결정 전에 표시:

- 원 요청 및 실행목적
- 완료된 선행 Step
- 승인 후 실행될 Tool
- masked input
- 외부전송/수정/삭제 영향
- ToolPolicy/ApprovalPolicy 요약
- 요청자/실행자
- expiry

Action:

```text
Approve
Reject
```

승인 snapshot과 실제 input이 달라지면 기존 승인을 재사용하지 않는다.

---

# 15. MCP Server UX

## 목록

컬럼:

```text
Name
Transport
Status
Protocol Era/Version
Discovery Mode
Tool Count
Last Health
Updated At
```

## 등록 Wizard

```text
1. Basic
2. Transport
3. Authentication / Secret Reference
4. Connection Test
5. Protocol / Capability
6. Tool Preview
7. Review & Register
```

Current MCP에서 `server/discover`가 없다는 이유만으로 실패 UI를 만들지 않는다. `INFERRED_CURRENT`로 정상 호환이 가능하면 이를 표시한다.

STDIO는 자유 command editor가 아니라 등록된 manifest 선택 UI를 사용한다.

---

# 16. MCP Tool UX

## 목록

필터:

```text
Server
Tool Status
Risk Class
Version Validation
Verification Status
Tag/Capability
```

컬럼:

```text
Display Name
Source Name
Server
Tool Status
Risk Class
Current Version
Validation
Verification
Used By
Updated At
```

## 상세 Tabs

```text
Overview
Input Schema
Output Schema
Policy
Verification
Test Call
Used By
Versions
Audit
```

Policy UI는 Canonical `risk_class`만 사용한다.

Verification Tab은 ToolVersion별 검증일, 검증자, Test Execution, criteria version, evidence를 표시한다.

### Verification Tab (FNC-TOOL-006)

- 선택 ToolVersion 기준 PENDING / FAILED 기록 및 VERIFIED 생성
- VERIFIED 입력: normal Manual Test Execution ID, error/timeout Execution ID,
  criteria version, optional expires_at
- VERIFIED에서 `result_summary` / `evidence_blob_id` 직접 입력 UI 없음 (서버 파생)
- 성공 후 VERIFIED badge, verified_at/by, normal/error Execution deep-link,
  derived checklist, evidence blob id 표시

### Test Call Tab (FNC-TOOL-005)

- 선택 ToolVersion + input_schema 기반 JSON arguments 입력
- `Run Test` → `POST /mcp/tools/{tool_id}/test-calls`
- 생성된 `execution_id` 표시, `실행 응답 확인 / 새로고침` 버튼으로 전용 조회
  `GET /mcp/tools/{tool_id}/test-calls/{execution_id}/result` 실행
- SUCCEEDED 시 응답 텍스트와 `입력 메시지 응답 포함 확인` 상태 표시
- 미완료 상태는 다시 조회 안내. 403/404 에러와 민감정보 비표시/길이 제한 안내
- 일반 Execution 상세 이동 유지 (원본 Tool content는 일반 Execution API에서 숨김)
- Loading / Error / Permission(FORBIDDEN) 상태 표시
- Test Call 성공만으로 Verification VERIFIED를 자동 생성하지 않는다
  (FNC-TOOL-006 Generate Verification 사용)

---

# 17. Agent 관리 UX

Agent 목록:

```text
Name
Logical Status
Current Published Version
Allowed Tools
Model Profile
Updated At
```

Agent 상세에서 Version history를 명확하게 표시한다.

```text
v3 DRAFT
v2 PUBLISHED  ← current
v1 DEPRECATED
```

편집은 DRAFT Version에만 적용한다.

Sections:

1. Basic
2. Instructions
3. Model Profile
4. Tool Scope
5. Planning/Confirmation Policy
6. Limits
7. Evaluation
8. Validate & Publish

Tool Grant API는 Version 단위다.

에이전트 목록·상세·편집의 주요 조작은 한국어로 안내한다. 신규 화면의
업무 지시문(Instructions)은 **역할·응답 방식·도구 사용 범위**를 작성하는
필수 입력으로 설명하고 비밀정보 입력을 경고한다. 신규 화면은 저장 전까지
로컬 초안이며, `초안 저장`은 게시/활성화를 수행하지 않는다.
`검증`은 저장된 버전만 확인하고, `게시·활성화`는 저장/검증 후
상태를 전환한다. 공개 범위·도구 선택 기준 등은 읽기 쉬운 표시명으로
제공하되 select option의 Canonical Code와 API payload는 변경하지 않는다.
공통 페이지 이동 버튼은 `이전`/`다음`으로 표시한다.

---

# 18. Workflow Designer

초기 Designer는 BPMN 전체가 아니라 Execution Plan v1만 표현한다.

### Live Workflow registry 및 초안 JSON 편집 (2026-11-09)

- 운영 경로 `/workflows`는 실제 `GET /api/v1/workflows` 목록으로 전환한다. 서버 필터/검색/페이지를 사용하고 예시 `mockWorkflows`를 운영 화면에 섞지 않는다.
- 신규 등록(`/workflows/new`)은 사용자가 명시적으로 등록 버튼을 누를 때 `POST /workflows`를 실행한다. 이름/설명/공개 범위를 등록하고, 미저장 취소 시 Workflow 레코드를 생성하지 않는다.
- 상세(`/workflows/:workflowId`)는 실제 `GET /workflows/{id}`와 버전 목록을 조회한다. 사용자가 명시적으로 요청할 때만 첫 DRAFT 버전을 생성하며, 게시 버전이 있으면 exact `source_version_id`로 복제한다.
- 실제 버전 편집 경로(`/workflows/:id/versions/:versionId/edit`)는 **시각 편집/고급 JSON 전환**을 지원한다. 모든 모드는 동일한 원본 `plan_definition`을 사용하며, 시각 편집은 인식한 필드만 부분 변경하고 알 수 없는 조건식·설정·메타데이터를 제거하지 않는다. DRAFT에서만 `PUT /plan`으로 저장한다. 저장 직전 `content_hash`를 재조회하여 stale-tab 덮어쓰기를 예방한다(현 Backend에 원자적 If-Match 버전 검증은 없음). 저장 후 검증 상태 초기화를 안내하며 저장된 내용만 별도 `/validate`한다.
- 워크플로 검증 결과 요약(2026-11-12): 버전 편집 화면의 마지막 `validation_report`는 기본적으로 한국어 상태 요약, 서버가 전달한 `checks` 항목, 오류 수 및 대표 메시지를 보여준다. 원본 JSON은 상세 펼침에서 읽기 전용으로 모두 확인할 수 있다. `validation_status=VALID`와 보고서 `valid=true` 및 정확한 `content_hash` 일치 시에만 현재 버전의 통과로 표시한다. 화면에서 미저장 편집 중이거나 검증 보고서/버전 불일치 시 과거 결과 또는 재검증 필요로 안내하며, 보고서의 미지 필드는 임의 변환하지 않고 원본에서 보존한다. 서버 검증/저장/게시/실행 API의 동작은 변경하지 않는다.
- 시각 편집 단계 추가 집중형 UI(2026-11-12): 왼쪽의 도구/조건/합류 추가 설정은 탭형 버튼으로 필요할 때만 노출하고, 완료 응답 다중 선택은 펼침 영역으로 분리한다. 기존 선택값과 원본 Plan은 탭 전환/접기만으로 변경되지 않는다. 오른쪽의 ToolVersion ID는 고급 상세에서 확인하도록 접고, BindingKind는 사용자 친화적 한국어 레이블을 쓰되 저장 값은 canonical 그대로 유지한다. 넓은 화면에서 그래프·단계 추가·선택 단계 설정의 비율을 조정하고, 작은 화면에서 수평 넘침을 피한다.
- 도구 단계 추가 안내형 UI(2026-11-12): 활성 MCP Tool을 서버 측 검색(q)·페이지 이동으로 탐색하고, 도구 표시명·원격명·설명·현재 버전 존재 여부를 확인한다. 추가 시 선행 단계(없음/일반 단계/CONDITION)를 선택할 수 있고, CONDITION을 선택한 경우 참 또는 거짓을 필수 선택하여 canonical `depends_on`과 `eq(STEP_OUTPUT /condition_result, LITERAL boolean)` `when`을 함께 생성한다. LOOP 범위·본문 연결은 거부하며, 고급 필드와 기 게시 버전은 그대로 보존한다. 추가 뒤 입력 바인딩·완료 응답을 확인하고 별도로 저장·검증해야 한다.
- 시각 편집에서는 실제 활성 MCP Tool의 current ToolVersion을 선택하여 TOOL Step을 추가하고, JOIN의 canonical `policy`, 단계명, 선행 단계, TOOL 입력 BindingKind를 편집한다. 순환 의존성 선택은 차단하며, 순서는 Canvas/카드 위치가 아닌 `depends_on`에 따른다. ToolVersion과 비밀값은 참조 ID만 표시/저장한다.
- CONDITION의 기본 Predicate(`exists`/`is_null`/문자열 `eq`/`ne`, `PLAN_INPUT` 또는 선행 `STEP_OUTPUT` 참조)는 출처를 명시적으로 선택한 뒤 시각적으로 추가·수정한다. 민감 입력은 조건 출처 선택에서 제외한다. 복합 `and/or/not`, 숫자·객체 비교, 특수 Binding, LOOP 본문 조건은 고급 JSON만 지원하며 원본을 변경하지 않는다. 승인·반복 config도 고급 JSON만 지원한다. 지원하지 않는 Plan 구조는 고급 JSON으로 돌아갈 수 있다. PARALLEL·END는 authorable Step으로 저장하지 않는다.
- React Flow 기반 그래프/목록 전환(2026-11-10): 그래프 노드는 기존 canonical Step ID로 식별하고 연결선은 `depends_on`만 표현한다. 노드 배치 좌표는 UI 세션의 시각 정보이고 Plan JSON에 저장하지 않는다. 새 연결은 자기 참조·중복·DAG cycle·직접 TOOL fan-in을 차단하며, 그래프와 오른쪽 선행 단계 체크박스가 동일한 규칙을 적용한다. LOOP 본문 범위 편집 및 선행 관계 해제 시 하위 Step의 전이적 STEP_OUTPUT 참조가 깨지는 작업은 차단하고 고급 JSON으로 안내한다. 조건 분기 선은 실행 조건 자체를 나타내지 않으며 Predicate와 `when`은 그대로 유지한다. 연결 편집은 DRAFT에서만 가능하고 저장/검증은 기존 독립 버튼으로 처리한다.
- 완료 응답 단계 선택(2026-11-10): 시각 편집에서 `completion.response_step_ids`를 다중 선택한다. 단계가 있을 때 최소 한 개를 선택하도록 안내하고, LOOP 본문 템플릿은 선택하지 못한다. 기존 `completion`의 다른 필드·미지 구조·Plan 메타데이터는 유지하며, 해석 불가능한 완료 응답 구조는 고급 JSON에서만 수정한다. 게시된 버전은 읽기 전용으로 유지하고 선택 변경도 기존 DRAFT 저장·서버 검증 절차를 거친다.
- 조건별 실행 분기(2026-11-10): TOOL/CONDITION/JOIN/APPROVAL 단계의 `when` 중 `eq(STEP_OUTPUT(condition_id, /condition_result), LITERAL(boolean))`만 시각적으로 생성·변경·해제한다. 조건 출처는 선택한 단계의 전이적 선행 CONDITION으로 제한하고, LOOP 자체/본문 템플릿은 변경하지 않는다. 기준 조건 선택 시 기본값은 `true`이며 `true`/`false`는 기존 canonical Boolean Binding을 사용한다. 기존 복합·미지원 `when` 및 추가 필드가 있는 AST는 수정하지 않고 고급 JSON으로 안내한다. 그래프의 조건 표시문은 `when`의 시각적 주석이며, 연결선 자체는 여전히 `depends_on`만 뜻한다. `when` 변경으로 인해 선행 STEP_OUTPUT 참조가 깨지는 연결 해제는 보호한다. 서버 Runtime·API·DB 변경 없이 기존 DRAFT 저장·검증 흐름을 따른다.
- PUBLISHED/DEPRECATED 버전은 시각/JSON 모두 읽기 전용이다. 실제 상세 화면에서는 검증 상태가 `VALID`이고 validation report의 `valid`·`content_hash`가 현재 초안과 일치할 때만 명시적 확인 대화상자에서 `POST /publish`를 호출한다. 게시 직전 서버 버전·현재 게시 포인터를 재조회하고, Backend는 의존성·검증 증거를 재확인한다. 게시로 이전 PUBLISHED 버전은 DEPRECATED가 될 수 있음을 안내하며, 게시만으로 논리 Workflow 상태가 ACTIVE로 변경되거나 실행되지는 않는다. 기존 mock 기반 디자이너는 운영 라우트에서 사용하지 않는다.
- Workflow 상세의 `활성화`/`비활성화`는 별도 확인 후 `PATCH /workflows/{id}`에 `lock_version`을 포함한다. 화면은 직전 상태·현재 게시 포인터의 변경을 재조회하여 차단하며, 최종 전환 가능 여부는 서버에서 판정한다. `수동 실행`은 ACTIVE 상태의 현재 PUBLISHED/VALID 버전에서만 열리며, 실제 외부 도구 호출 위험을 안내한다. 선언된 Plan 입력을 기반으로 타입별 폼(문자열/정수/숫자/참·거짓/JSON 객체·배열/Secret UUID)을 기본 제공하고, 선택 입력은 명시적으로 사용한 경우에만 전송한다. 고급 JSON 전환 시 값은 검증 후 양방향 동기화하며 입력 없는 Plan은 {}을 전달한다. 기존 JSON/SECRET_REF 계약은 유지한다. `POST /workflows/{id}/versions/{version_id}/executions`는 정확한 버전 ID와 재시도에 유지할 `Idempotency-Key`를 사용하고, 실행 생성 후 실행 상세로 이동한다. 서버의 Workflow·MCP Tool 권한/Policy 검증은 화면 조건으로 대체하지 않는다.
- 일정 설정의 기존 `listWorkflowTargets`/`listWorkflowTargetVersions` 호출 계약은 유지한다. Backend/DB/Workflow Runtime은 변경하지 않는다.

### 예시 화면 한국어 UX (2026-11-09)

- MCP 서버·도구 목록 사용성 개선(2026-11-12): 목록 제목·열·필터·도구 활성화 액션·연결 점검 결과를 한국어로 표시한다. 초보자에게 서버 등록→연결 확인→도구 탐색 미리보기/적용→도구 활성화 순서를 안내한다. 검색/필터 결과 없음과 최초 등록 없음은 다른 문구를 사용한다. Filter option value, MCP 서버·도구 canonical status, API 요청/응답·인가·도구 실행 로직은 변경하지 않는다.
- MCP 서버 등록·상세 안내(2026-11-12): 등록 마법사의 실제 수행 단계는 기본 정보→연결 설정→확인·등록의 3단계다. 연결 테스트·도구 탐색은 등록 시 수행하는 것처럼 표시하지 않고 상세 페이지에서 별도 실행한다. 현재 등록 UI에서 지원하는 Streamable HTTP/인증 없음 제약을 명시하고 비밀값 URL 입력을 금지한다. 상세 화면에서 연결 테스트→도구 탐색 미리보기→결과 적용→도구 활성화를 안내하며 서버 상태 전이·API·권한은 유지한다.
- MCP 서버 등록·Discovery 초보자 UX(2026-11-17): 등록·상세에 `등록 → 연결 확인 → 도구 탐색 → 결과 적용` 진행 단계와 다음 행동 안내를 표시한다. disabled 버튼 사유·연결 점검/Factory 정합성(`SUCCEEDED`/`CLEAN` 등)은 사용자용 한글로 본문에 표시하며, 실패·Empty 상태에도 다음 행동을 안내한다. 자동 적용·자동 활성화는 추가하지 않으며 API·권한·상태전이는 유지한다.
- MCP 도구 상세 한국어 UX(2026-11-13): 도구 상세 화면의 기본 정보·입력/출력 스키마·실행 정책·검증 이력·실행 테스트·사용처·버전·감사 이력 탭, 메타데이터 편집 액션과 설명을 한국어로 제공한다. 기본 정보 확인→실행 정책 확인→필요한 테스트/검증 이력 확인→활성화 순서를 안내한다. 활성화와 VERIFIED 검증은 별개이며, API·canonical 상태·lock_version/If-Match·버전별 검증 귀속·정책·실행 의미를 바꾸지 않는다.
- MCP 도구 목록·상세 활성화 UX(2026-11-17): 목록/상세에 `도구 찾기 → 상태 확인 → 실행 정책·권한 확인 → 활성화` 진행 안내를 표시한다. 활성화 불가 사유(누락/차단/현재 버전 없음/권한 부족 등)와 실패·Empty 다음 행동을 한글 본문으로 안내하고, 도구 ACTIVE/INACTIVE/DISCOVERED와 서버 DRAFT·버전 VERIFIED·실제 실행 가능 여부를 혼동하지 않도록 설명한다. 자동 활성화는 추가하지 않으며 API·DB·상태전이·권한 계약은 유지한다.
- ExecutionDetail 초보자 UX(2026-11-17): 실행 상세의 탭·주요 필드·연결 상태를 한국어로 표시한다. `WAITING_APPROVAL`/`WAITING_INPUT`/`FAILED`/`TIMED_OUT`/`PARTIALLY_SUCCEEDED`/`CANCEL_REQUESTED` 상태별 의미와 다음 행동을 안내하고, `UNKNOWN_OUTCOME`은 외부 결과 확인을 우선하며 자동 재시도 안내·신규 재시도/승인/실행 버튼을 추가하지 않는다. 기존 취소·MRTR 입력·SSE/폴링 동작과 API·권한·상태전이는 유지한다.
- Approvals·ApprovalDetail 초보자 UX(2026-11-17): 목록/상세에 `요청 확인 → 내용·위험 검토 → 승인/거절` 진행 안내와 Approval 상태별 의미·다음 행동을 한국어로 표시한다. 권한 부족·만료·중복 결정·Empty·403·충돌·실패 사유를 안내하고, Approval PENDING과 Execution WAITING_APPROVAL을 혼동하지 않으며 승인 후 즉시 실행 완료/RUNNING을 보장하지 않는다고 명시한다. 자동 결정·DB·API·권한·정책·상태전이는 변경하지 않는다.
- 실행 목록 한국어 UX(2026-11-18): `/executions` 제목·테이블·필터·정렬·상태·빈 목록 문구를 한국어로 표시하며 `labelExecutionStatus`/`labelExecutionSource` 등 domain 라벨을 재사용한다. 필터·정렬 API value, 검색·페이지네이션·라우팅은 유지한다.
- WorkflowDetail 실행 준비 UX(2026-11-18): 상세에 `초안 → 검증 → 게시 → 활성화 → 실행 가능` 진행 안내와 버튼 비활성 사유·다음 행동을 본문에 표시한다. ACTIVE+유효 게시 버전은 실행 가능이지 실행 완료가 아니며 실행 이력 없이 완료로 추정하지 않는다. 5xx·네트워크 등 결과 불명확 시 실행 목록 확인을 우선하고 무조건 재시도를 유도하지 않는다. 기존 입력 폼·JSON·idempotency key·버전 재검증·실행 상세 이동과 API·권한·상태전이는 유지하며 자동 실행·자동 재시도는 추가하지 않는다.
- WorkflowDetail 실행 권한 안내 UX-05F2(2026-12-03): lifecycle 준비에 더해 서버 `execution-authorization`의 `allowed=true`가 확인될 때만 수동 실행을 활성한다. 권한 조회 중·실패·미확인은 fail-closed이며 한글 reason 안내와 관리자 접근 권한 화면 링크·「권한 다시 확인」을 제공한다. 실제 실행의 Tool 권한·정책 재검증과 Form/JSON·Idempotency-Key는 유지한다.
- RBAC-UX01 Session 권한 표시(2026-11-18): `PermissionGate`·사이드바 메뉴가 Mock 권한 대신 `GET /auth/permissions` 유효 코드(정식 catalog)를 사용한다. 대응 불명확 항목(워크플로 목록, 사용자/역할/모델/Jobs/설정 등)은 게이트 없이 기존 표시를 보존한다. 부모 메뉴는 허용 하위가 있을 때만 표시한다. 역할 생성·자동 권한 부여·DB/CSRF/상태전이는 변경하지 않는다.
- MCP 도구 실행 정책 한국어 UX(2026-11-13): 정책 부재 안내·정책 생성/수정 화면의 위험도·자동 선택·사용자 확인·승인·실행 제한·재시도·데이터 분류 항목을 한국어로 표시한다. 화면 기본 입력값이 저장된 정책이나 자동 생성된 정책을 의미하지 않음을 명시한다. 정책 JSON 입력은 기존 객체 형식과 nullable 계약을 유지하며, 승인 정책 연결 미지원 제약·canonical 위험 분류·409 동시 수정 처리와 저장 API를 변경하지 않는다.
- MCP 도구 수동 실행 UX 보완(2026-11-16): 실제 E2E에서 관찰된 ToolPolicy 누락(409)은 실행 정책 탭으로 즉시 이동, 실행 권한/ResourceGrant 부족(403)은 관리자 역할·사용자별 도구 접근 권한 화면으로 이동할 수 있게 안내한다. UI가 정책/권한을 자동 생성하거나 부여하지 않으며 Backend의 fail-closed 검사는 유지한다. 저장된 실행 상태가 `FAILED`/`TIMED_OUT`이면 '아직 실행 중' 대신 종료된 오류라고 정확히 설명하고 기존 실행 상세에서 오류 코드를 확인하도록 한다.
- MCP 도구 검증·실행 테스트 한국어 UX(2026-11-13): ToolVerificationTab은 선택 버전에 종속되는 검증 이력·증빙 요구사항·상태별 생성 대화상자를 한국어로 안내한다. PENDING/FAILED/VERIFIED 옵션의 실제 value 및 검증 API 계약, 정상·오류 실행 증빙의 서로 다른 Execution ID, 서버 파생 결과 및 유효기간 판정은 유지한다. ToolTestCallTab은 실제 외부 도구가 실행될 수 있음을 알리고 입력 JSON·버전 유효성·응답 조회를 한국어로 표시한다. MANUAL_TOOL_TEST 생성과 VERIFIED 검증 생성은 별개이며, 자동 검증 생성/자동 실행을 추가하지 않는다.
- 외부 MCP 후보 검색 한국어 UX(2026-11-13): 검색 출처·후보 검색·후보 검토·승인/거절·DRAFT 서버 가져오기 단계의 제목과 안내를 한국어로 표시한다. 승인이나 가져오기가 연결 테스트·도구 탐색·검증·활성화를 자동 실행하지 않는다고 명확히 안내한다. Source ID와 APPROVE/REJECT/APPROVED, 전송 방식, 검토·가져오기 API, 안전한 http(s) URL 검사 및 미지원 패키지형 후보 Import 차단, 중복 가져오기 멱등 동작을 유지한다.

- 이전 `/workflows`, Workflow 상세, Designer는 `mockWorkflows` 등 예시 데이터 기반이었다. 위 Live UI 연동 후 예시 디자이너는 운영 라우트에서 사용하지 않는다.
- 공통 상태·위험도 배지 한국어 표시(2026-11-12): 실행·승인·도구 검증·에이전트·워크플로·MCP 서버/도구 화면의 `StatusBadge`와 `RiskBadge`, `VerificationBadge`에서 canonical 상태·위험도 코드를 한국어로 보여주며 원본 코드는 hover/title에서 확인할 수 있다. 알 수 없는 상태값은 무리하게 추정하거나 신규 상태로 변환하지 않고 원문을 표시한다. 실행 출처(Agent/Workflow/Schedule/테스트) 표시 역시 한국어로 바꾸되 persisted/API 원본 enum은 보존한다. 대시보드의 p95 수치는 실행의 95%가 해당 시간 이내 완료됨을 설명한다. 역할 권한·상태 판단·필터 API value·실행 동작은 변경하지 않는다.
- 운영 대시보드 한국어 표시(2026-11-12): 전체 사용자와 본인만 조회 가능한 사용자 모두 화면 제목·실행/승인/MCP/예약 지표·집계 기간·빈 상태·권한 안내를 한국어로 표시한다. 403 시 기존대로 본인의 최근 실행 목록만 조회하고, 전역 집계는 권한 없이 추정/가공해 표시하지 않는다. 서버의 `DashboardSummaryDto` 필드와 집계 계산, 경로·권한은 변경하지 않는다.
- UI 표시는 워크플로·초안·게시·실행 단계·선행 단계·조건식·입력값 연결 등 한국어로 제공한다. Canonical Workflow/WorkflowVersion 상태, Step Type, Binding Kind, Predicate/Join/Loop option value는 변경하지 않는다.
- 기존 Designer의 `Draft 저장`은 서버 요청 없이 화면만 이동하므로 저장 동작으로 표시하지 않는다. 화면 종료는 `시연 종료 (저장 안 됨)`으로 명시하고, 상세의 실제 게시 동작 없는 버튼은 비활성화한다.
- 목록의 검색·상태 필터는 브라우저에 표시한 예시 데이터에만 적용한다. 이 UI 변경은 서버 기능의 구현 완료를 의미하지 않는다.

Authoring Node:

```text
Tool
Condition
Parallel/Join
Approval
Loop
End (표현용)
```

**User Input Gate는 Plan v1 authoring node에서 제거한다.**

실행 중 MRTR 사용자입력은 Execution Graph에서 runtime waiting marker로 표현한다.

Designer 규칙:

- 임의 JavaScript/Python expression 금지
- Predicate Builder만 사용
- Binding selector는 `LITERAL/PLAN_INPUT/STEP_OUTPUT/EXECUTION_CONTEXT/LOOP_CONTEXT/SECRET_REF`
- cycle/invalid binding inline 표시
- Canvas position은 실행 semantics가 아니다.
- DRAFT Version만 저장/편집

---

# 19. Schedule UX

### UX-04 기본 입력과 고급 실행 설정 (Issue #184)

- 실행 대상·게시/검증 완료 버전·업무 내용 → 실행 일정 → 예약 이름 순서로 배치한다. 신규 이름을 비우면 선택한 대상명 기준 이름을 제안·저장하며 기존 예약 이름은 필수로 유지한다.
- 시간대·중복 실행·놓친 실행·최대 보충 횟수는 기본 접힘 상태이며 현재 값 요약을 표시한다. 펼침 여부는 값·PATCH 차이를 변경하지 않는다. 기본 Asia/Seoul, SKIP/SKIP/1 유지. 필수 고급 입력 누락 시 자동 펼침. 서버 검증/권한/명시적 Version ID pin 및 PAUSED 생성·명시 활성화는 불변이다.
- 이미 지원하는 Agent/Workflow ONCE/CRON/INTERVAL 및 고급 표현식·이력 갱신은 유지한다. 저장/상태 변경 중 중복 요청을 차단한다.


### Live registry UI (2026-11-06)

- `/schedules`는 실제 `GET /api/v1/schedules`를 조회한다. 이름 검색·상태 필터·페이지·새로고침·권한/오류 상태를 제공한다.
- 목록이 열린 브라우저 탭에서는 15초마다 현재 검색·필터·페이지의 서버 상태(`next_run_at`, `last_run_at`, `status` 포함)를 조용히 재조회한다. 탭이 숨겨지면 주기 조회를 건너뛰고 복귀 시 즉시 재조회한다. 일시적 자동 갱신 실패는 기존 목록을 유지하고 경고·최근 갱신 시각을 표시하며, 수동 새로고침을 계속 제공한다.
- 목록/설정 화면에서 `activate`·`pause`·`resume`은 사용자 클릭으로만 실행한다. Backend 상태 `ACTIVE/PAUSED/COMPLETED/ERROR`는 불변이고, UI는 별도 한국어 표시 라벨(활성화됨/일시정지/실행 완료/오류)을 사용한다. 목록의 기술 상태 코드는 툴팁으로 확인한다. `ACTIVE`는 예약이 켜진 상태이며 개별 실행이 진행 중이라는 뜻이 아니다.
- 신규 예약은 `POST /schedules`로 **PAUSED** 저장 후 별도 활성화한다. 자동으로 실행하지 않는다.
- 대상은 실제 Agent/Workflow 목록 및 `PUBLISHED` + `VALID` Version에서 **명시적 Version ID**를 선택한다. 목업 ID·임의 latest 대체 불가.
- `AGENT_VERSION`과 `WORKFLOW_VERSION` 모두 ONCE/CRON/INTERVAL을 선택할 수 있다. Agent 입력은 `inputs.request_text`(최대 4000자)이며 매 occurrence마다 독립 계획을 수행한다. Agent 수동 trigger는 지원하지 않는다.
- `ACTIVE`/`COMPLETED`/`ERROR`에서는 이름과 설명만 PATCH 가능하며, `PAUSED`에서만 일정·대상·정책을 수정한다. PATCH는 `lock_version` optimistic lock을 사용한다.
- 설정 화면은 `GET /schedules/{id}/occurrences` 최근 20건과 연결된 Execution 상세로의 이동을 제공한다. 열린 탭에서는 이력만 15초마다 조용히 갱신하고, 탭 숨김 시 조회를 건너뛰며 복귀 시 즉시 갱신한다. 갱신 실패 시 기존 이력을 보존하고 경고·마지막 갱신 시각·수동 이력 새로고침을 제공한다. 이력 갱신으로 예약 편집 폼을 다시 불러오거나 변경 중인 입력값을 초기화하지 않는다.
- 현 UI의 CRON 예시 텍스트는 실제 서버 계산 결과가 아니다. 서버 제공 preview API가 생기기 전까지 실행 예정 시각을 **추측 표시하지 않는다**.
- `INTERVAL`은 숫자+분/시간/일 단위 입력을 기본으로 하고 기존 ISO-8601 표현식은 고급 입력으로 보존한다. `CRON`은 매일/평일/특정 요일+시간 선택과 고급 5필드 직접 입력을 제공하며, 저장 API는 기존 `schedule_expression` 형식을 그대로 사용한다. 알 수 없는 기존 복합 표현식은 고급 모드에서 손실 없이 보존한다.
- 메인 사이드바의 메뉴는 한국어로 표기하되 기존 경로·권한은 유지한다. 예약 대상·주기·정책·최근 실행 이력은 초보자용 한국어로 설명하고, 정책의 `option.value`와 API 전송값은 기존 Canonical Code를 유지한다. 최근 실행 이력은 상태/판단 사유의 한국어 라벨을 표시하며 원본 코드를 툴팁으로 제공한다. 알 수 없는 판단 사유는 임의 번역하지 않고 원본 코드를 출력한다.

Form:

```text
Target Type: Agent Version / Workflow Version
Target Version
Input
One-time / Recurring
Date/Time
Timezone
Overlap Policy
Misfire Policy
Active/Pause
```

Target은 “최신 버전 자동사용”이 아니라 명시된 Version이다.

고급 cron 사용 시 parsed preview를 보여준다.

```text
Next runs
2026-09-03 09:00 KST
2026-09-04 09:00 KST
```

---

# 20. Approval Policy UX

`SCR-APR-POL-001`에서 관리:

```text
Policy Name
Decision Mode
Required Approvals
Approver Roles/Users
Expiry
Self Approval
Reject Comment Requirement
Status
```

Tool Policy와 Workflow Approval Step에서 기존 Policy를 선택한다.

---

# 21. Model Profile UX

`SCR-MDL-001/002`:

- LLM Profile
- Embedding Profile
- Provider/Model
- Base URL
- Secret configured 상태
- Connection Test
- Active for Tool Search

Secret 원문은 표시하지 않는다.

OPS-MODEL-01A: 목록/상세 화면은 기존 실제 GET LLM·Embedding API로 조회한다. 탭별 페이지네이션, 로딩/빈 결과/권한 오류/재시도, 정확한 UUID 상세 조회를 제공하며 Mock 대체 표시를 금지한다. Profile Secret 참조는 존재 여부만 표시하고 Gateway 환경변수 인증이나 연결 성공으로 해석하지 않는다. 이번 단계는 조회 전용이며 등록·수정·활성화 및 연결 테스트 UI는 후속 구현 대상이다. 시간 지연 기반 가짜 연결 성공은 제거한다. 기존 ADMIN 라우트/권한과 Agent 편집의 GET 계약은 유지한다.

OPS-MODEL-01B1: 기존 ADMIN POST/PATCH로 LLM·Embedding 프로필의 기본 설정을 등록·수정한다. 생성 시 Embedding은 서버 계약대로 비활성이다. 편집은 변경 필드만 전송하고 If-Match에 조회한 lock_version을 사용한다. 확인 체크 후에만 저장하고, 버전 충돌·결과 불확정 시 재전송하지 않고 최신 조회를 안내한다. Secret 원문 및 Gateway Key는 입력/표시하지 않으며 기존 Secret UUID 참조만 명시적으로 유지·해제·지정한다. 기존 LLM parameters는 보존한다. 활성 Tool 검색 Embedding은 이름·요청 제한 시간만 편집할 수 있도록 UI에서 제한하여 인덱스 재생성 및 추론을 유발하는 변경을 후속 단계로 분리한다(서버 권한·계약 변경 없음). 활성화·연결 테스트·고급 파라미터 편집은 후속 단계로 남긴다.

OPS-MODEL-01B2: ADMIN 상세 화면에서 확인 체크 후 기존 POST connection-tests를 명시적으로 실행한다. LLM은 모델 목록/ID 확인(대화 생성 아님), Embedding은 테스트 요청/차원 확인이다. 실제 저장된 프로필을 서버가 읽으며 응답에 버전이 없으므로 특정 조회 버전에 대한 증거로 해석하지 않는다. 결과는 이번 요청의 success/latency_ms/checked_at 및 허용된 오류 분류만 표시하고 원격 error_message 원문, 인증정보, 벡터는 표시하지 않는다. HTTP 200 + success=false는 실패이며 불완전·불일치 응답은 성공 처리하지 않는다. 자동 실행/자동 재검사/등록 상태 변경/활성화 없음. 기존 CSRF·ADMIN 계약 유지. 운영 실호출은 별도 승인 및 Gateway 준비 확인 후 수행한다. OPS-MODEL-01B1 잔여 입력 검증은 합성 UI 테스트에서 네 가지 잘못된 입력의 저장 클릭 후 오류 및 fetch 0건을 검증한다.

OPS-MODEL-01B3: 비활성 Embedding 상세에서만 기존 ADMIN POST activate-for-tools를 제공한다. 운영 전환 영향 및 별도 연결/차원 검증·승인 확인 체크와 대상 코드 일치 입력 후, 대상 lock_version을 If-Match로 전송한다. 확인 체크는 사용자 확인이며 서버에서 연결 성공 증거를 강제하는 신규 계약이 아니다. 이전 활성 프로필은 서버가 실행 시점에 잠그고 전환한다(이전 프로필에 대한 별도 CAS 없음). 활성화는 기존 활성 프로필 비활성화 및 누락/STALE/FAILED Tool 임베딩 재생성 예약을 유발할 수 있다. 응답의 대상 ID/활성 상태/대상 버전 증가 및 주요 모델 필드를 검증하며, 재생성 완료나 연결 성공으로 해석하지 않는다. 버전 충돌, 실패, 결과 불확정 모두 재전송 없이 닫고 최신 조회한다. 이미 활성인 프로필의 재활성화(재생성 예약 가능), 별도 비활성화, 검색 설정 직접 수정은 제공하지 않는다. 연결 테스트·추론·활성화 실호출은 별도 운영 승인 전까지 수행하지 않는다. 기존 서버 권한 및 계약 유지.

---

# 22. External Discovery / Factory UX

External MCP 후보는 “설치 가능한 신뢰 Tool”이 아니라 **검토 후보**로 표현한다.

## SCR-DISC-001 External Discovery (real API, PR #72)

Route: `/mcp/discovery`

Admin flow:

```text
Source (GET /mcp-discovery/sources)
→ Search Official MCP Registry (POST /mcp-discovery/searches)
→ Candidate review (APPROVE / REJECT)
→ APPROVED candidate Import (POST …/import)
→ MCP Server DRAFT
→ open Draft Server → Connection Test → Tool Discovery → Verification → Activation
```

UI states / actions:

| Area | Behavior |
|---|---|
| Source load | LoadingSkeleton; 403 → PermissionDenied; other errors → ErrorState + retry |
| Source select | API sources; default first **enabled**; disabled sources visible but not searchable |
| Search | trimmed `q`, limit 20; Enter/button; no mock filter; no polling (sync terminal response); a new search aborts/supersedes an in-flight request (monotonic seq ignores stale responses) |
| Search SUCCEEDED | render candidates + `candidate_count` |
| Search FAILED (HTTP 200) | InlineAlert with `error_message` + technical `error_code`; empty candidates |
| Candidate card | name/description/version/license/source/transport/endpoint; `review_state` UNREVIEWED / APPROVED / REJECTED |
| Links | repository/homepage clickable only for `http:` / `https:`; `target=_blank` + `rel=noopener noreferrer` |
| Review | Dialog + optional comment ≤1000; re-review allowed; does not connect/install/activate |
| Import gate | enabled only when APPROVED + not imported + endpoint + STREAMABLE_HTTP \| LEGACY_HTTP_SSE |
| Package/local-only | visible; Import disabled; no fabricated endpoint / STDIO conversion |
| Import success | `created` true/false both success; “DRAFT 생성 완료” + Draft Server 보기 → `/mcp/servers/{id}` |

Factory 흐름:
Tool Factory 화면 구분(2026-11-13): 현재 `/tool-factory`, `/tool-factory/new`, `/tool-factory/:buildId` 프론트엔드 경로는 실제 Factory API와 연결되지 않은 화면 예시다. 목록/상세에 사용한 `mockToolFactoryProjects`, 단계별 상태 및 성공 표시는 운영 증빙이 아니다. 운영 화면은 이 사실을 명확히 표시하고, `/tool-factory/new`의 가상 파일 업로드·시간 지연 기반 빌드·보안 테스트 통과·Publish 완료 시연을 실제 기능처럼 진행하지 않는다. 알 수 없는 예시 ID에 다른 샘플을 대체 표시하지 않는다. 실제 MCP 서버 등록은 `/mcp/servers/new`를 안내하며 Backend Factory 기능·API 자체와 구분한다.
Tool Factory 실제 작업 조회(2026-11-13): `/tool-factory/jobs`와 `/tool-factory/jobs/:jobId`는 기존 Backend `GET /api/v1/factory/jobs`, `GET /api/v1/factory/jobs/{job_id}`의 실제 분석 작업 이력과 상세를 조회한다. 기본 20건 페이지네이션, `-created_at` 정렬, 로딩/빈 결과/권한 오류 및 재시도, 버전·파일명·상태·분석 수·후보 수·오류를 표시한다. 실시간 새 작업·후보 생성·빌드·검토·게시 호출은 포함하지 않으며, PR #212의 `/tool-factory*` 시연 화면과 분리한다. 백엔드 실제 검증 증빙이 없는 결과를 완료로 표기하거나, 성공한 분석을 활성 도구로 표현하지 않는다.
Tool Factory 실제 OpenAPI 분석 생성(2026-11-13): `/tool-factory/jobs/new`에서 파일 선택 및 명시적 제출로 `POST /api/v1/factory/jobs` 요청을 전송한다. 지원 확장자 `.json/.yaml/.yml`, 빈 파일 및 2MiB 초과 클라이언트 사전 차단, `multipart/form-data` 필드 `source`, `Idempotency-Key` 및 기존 Session+CSRF 규칙 준수, 응답의 실제 Job ID 상세 이동, 오류 코드·Request ID 표시, 불확실한 요청 재시도 시 동일한 파일/키 유지가 필수다. 서버가 수용한 분석 작업은 비동기이며 작업 성공과 MCP 서버/도구 생성·활성화를 혼동시키지 않는다. 민감정보 업로드 주의 문구 제공. Python 업로드, Candidate Materialize/Build/Test/Review/Publish/Activate는 이 화면에서 실행하지 않는다.
Factory Candidate 및 Build 정의 연동(2026-11-13): `/tool-factory/jobs/:jobId/candidates`는 실제 `GET /api/v1/factory/jobs/{job_id}`와 `GET /api/v1/factory/jobs/{job_id}/candidates`를 호출하여 저장된 후보를 20개씩 조회한다. GET은 후보를 저장하지 않는다. `SUCCEEDED OPENAPI_ANALYZE` 분석에 대해서만 사용자의 명시적 클릭으로 후보 DB 저장(`POST /jobs/{id}/candidates/materialize`)을 호출한다. 체크박스로 다중 후보 선택(페이지 이동 간 유지) 후 `POST /jobs/{id}/builds`(candidate_ids, Idempotency-Key)를 명시적으로 실행해 실제 immutable Build **정의 및 스냅샷**을 생성한다. 결과는 `/tool-factory/builds/:buildId` 실제 단건 GET으로만 확인하며, Package Generate / TestRun / Review / Publish 및 MCP Tool 활성화를 실행하거나 완료로 표시하지 않는다. 서버의 mcp.server.read/manage 권한·lineage 확인·멱등성·고유 후보 ID 검증은 그대로 유지한다.
Factory 패키지 생성·샌드박스 검증 화면(2026-11-13): `/tool-factory/builds/:buildId`에서 `GET /factory/builds/{id}/artifacts`로 실제 패키지 목록을 조회하고 사용자 버튼을 통해 `POST /factory/builds/{id}/generate`(`Idempotency-Key`)로 선언형 패키지를 생성한다. `/tool-factory/artifacts/:packageId`는 패키지 `GET` 결과의 포함 도구와 `GET /factory/artifacts/{packageId}/tests`의 실제 검사 이력을 표시한다. 사용자가 명시적으로 `POST /factory/artifacts/{packageId}/tests`를 요청하면 실제 비동기 TestRun 생성 후 `/tool-factory/test-runs/:testRunId`로 이동해 `GET /factory/test-runs/{id}` 상태·결과·증빙을 새로고침으로 조회한다. `QUEUED/RUNNING`을 `PASS`로 간주하거나 시연용 로그를 표시하지 않는다. 패키지 생성은 검증·검토·게시·활성화가 아니며, Review/Publish/Runtime/Tool activation은 후속 구현 사항이다.
Factory 검토·게시 UI(2026-11-13): `/tool-factory/test-runs/:testRunId`에서 `SUCCEEDED/PASS` 및 64자 증빙 해시가 확인될 때만 1회성 검토 UI를 노출한다. `GET /factory/test-runs/{id}/review`의 404는 아직 미검토를 의미하며, GET은 DB에 쓰지 않는다. 승인/반려(`APPROVE`/`REJECT`)와 최대 500자의 검토 의견을 사용자 지정·명시적 체크 후 `POST /factory/test-runs/{id}/review`(CSRF, `Idempotency-Key`)로 저장한다. 저장된 Review를 다시 결정할 수 없다. `/tool-factory/reviews/:reviewId`는 실제 Review와 `GET /factory/reviews/{id}/publish`를 조회하고, `APPROVE`만 게시 확인 체크 후 `POST /factory/reviews/{id}/publish`를 명시적으로 실행한다. Publish/Import는 DRAFT MCP Server 및 INACTIVE MCP Tool 레코드 생성까지만 수행한다. 서버 연결·MCP Discovery·Tool 검증/ACTIVE 전환은 별도 절차이며, 승인만으로 자동 게시되지 않는다. 중복 게시·정합성/권한/증빙 검증은 Backend가 최종 처리한다. 실패 후 동일 결정·입력 재시도는 동일 멱등성 키를 사용한다.
Factory Runtime Binding 설정 UX(2026-11-13): 승인된 Review의 실제 Publish/Import 결과 상세에서 `GET /api/v1/factory/publishes/{publish_id}/runtime-binding`으로 연결 설정을 조회한다. 404는 신규 상태로 표시하고, 조회만으로 레코드를 생성하지 않는다. 명시적 확인 체크 후 `POST /publishes/{publish_id}/runtime-bindings`로 1회 DRAFT Binding 생성, 원본 REST API `base_url` 및 지원 인증 `NONE/BEARER/BASIC`(Secret 원문이 아닌 기등록 Secret UUID) 설정을 `PATCH /runtime-bindings/{id}`와 현재 `lock_version`으로 저장한다. 외부 URL은 Backend의 outbound allowlist/SSRF 정책이 최종 검사하며 저장된 내용은 실제 연결 성공을 의미하지 않는다. DRAFT에서만 별도 확인 체크 후 `POST /runtime-bindings/{id}/ready`에 최신 lock_version을 전송하여 서버 정책 및 승인된 패키지 lineage를 재검증한다. READY가 되면 읽기 전용 Binding/원본 API/MCP endpoint를 보여주고, 기존 `/mcp/servers/{server_id}` 연결 테스트·Discovery 화면으로 이동시킨다. READY는 연결 테스트, Tool 검증, Server/Tool ACTIVE를 자동 실행하지 않는다. DISABLED는 읽기 전용이다. Backend·DB·Worker·infra 변경 없음.
Factory MCP Endpoint 등록 UX(2026-11-13): READY Runtime Binding은 `mcp_endpoint_url`을 반환하지만 MCP Server의 `endpoint_url`을 자동 설정하지 않는다. Publish 상세에서 해당 Binding이 READY일 때 실제 `GET /mcp/servers/{mcp_server_id}`로 서버 상태·등록된 주소·`lock_version`을 조회한다. 서버 ID 일치, 서버 DRAFT/INACTIVE, endpoint 공백, 유효한 READY MCP 주소인 경우에만 별도 확인 체크 후 `PATCH /mcp/servers/{id}` 본문 `{endpoint_url: mcp_endpoint_url}` 및 `If-Match: lock_version`으로 수동 등록한다. 기존 다른 endpoint는 절대 자동 덮어쓰지 않는다. 최신 서버에 이미 정확히 같은 endpoint가 있으면 등록 완료로 표시하고 POST/PATCH하지 않는다. 등록 전에는 연결 테스트·Discovery 링크를 제공하지 않고, 성공 뒤 기존 MCP 서버 상세로 이동한다. URL 검증, Auth 및 동시성은 Backend가 다시 검사한다. 주소 등록은 연결 테스트/Discovery 성공이나 서버/도구 ACTIVE가 아니며 모든 후속 작업은 별도 사용자 행위이다. Backend·DB·Worker 변경 없음.
Factory Discovery 정합성·활성화 UX(2026-11-13): 기존 MCP 서버 상세 화면의 Discovery API 응답에서 `factory_diff`가 제공되면 일반적인 추가/변경/누락 개수와 혼동하지 않고 별도의 `CLEAN/MISMATCHED/AMBIGUOUS` 계약 정합성 결과, `matched/missing_expected/unexpected_remote/contract_changed`, 비일치 도구 및 오류를 표시한다. Factory 미리보기가 `CLEAN`일 때에만 **사용자 확인 후** `apply_changes=true`를 실행할 수 있으며, 실패·불일치·불명확한 결과는 적용 버튼 자체를 차단한다. Backend는 최신 Connection Test fingerprint, FactoryPublish membership 및 계약 정합성을 적용 시 재검증한다. CLEAN Preview는 서버·도구를 활성화하거나 저장된 CLEAN Apply 증거를 대체하지 않는다. 기존 일반 MCP 서버는 `factory_diff=null`인 Discovery 경로를 유지한다. 서버 ACTIVE 전환은 명시적 확인창으로 분리하고 Factory Server의 활성화 증거는 Backend가 다시 검증한다. Tool 자체의 ACTIVE/Verification은 별도 기능이며 이 화면에서 자동 실행하지 않는다.










```text
Source
→ Analyze
→ Candidate Tools
→ Build
→ Security/Contract Test
→ Review
→ Publish/Import as Draft MCP Server
```

생성 성공만으로 운영 Tool이 활성화되지 않는다.

---

# 23. SSE / Polling UX

`SCR-EXE-002` ExecutionDetail (frontend implemented):

1. REST snapshot 조회 (`GET /executions/{id}` + steps)
2. snapshot 성공 후 native `EventSource` 연결 (`GET /executions/{id}/events`)
3. custom named SSE event 수신 → durable bigint `id`로 duplicate/stale 무시
4. SSE payload는 UI status에 직접 적용하지 않음 — quiet REST snapshot refresh만 trigger
   (과거 durable replay가 `CREATED` 등으로 상태를 역행시키지 않음)
5. 단절 시 browser native reconnect + `Last-Event-ID` (EventSource 유지)
6. Polling fallback (active status만; 4초 REST)는 다음 중 하나로 진입:
   - 연속 EventSource `onerror`(기본 3회) → EventSource close
   - sustained browser `offline` grace(`SSE_OFFLINE_FALLBACK_GRACE_MS`=5s)
     — grace 내 `online`이면 timer 취소하고 native EventSource 유지
     — Chromium offline에서 `onerror`가 오지 않는 경우를 보완
   - fallback 시작 후 `online`은 이 slice에서 SSE로 자동 복귀하지 않음
7. terminal snapshot이면 polling 종료; offline watchdog도 terminal에는 적용하지 않음

Events tab은 deferred 문구 대신 SSE timeline(최대 200건, id ASC)과
Live / Reconnecting / Polling fallback / Disconnected·Unavailable 연결 상태를 표시한다.

Traefik/browser 실네트워크 단절 E2E(`E2E-010`) harness는 구현됨;
live reconnect/fallback PASS는 배포 fixture pilot 재실행으로만 기록.

---

# 24. Figma Component Naming

권장 이름:

```text
Shell/App
Navigation/Sidebar
Navigation/Topbar
Header/Page
Table/Data
Filter/Bar
Status/Badge
Version/Badge
Verification/Badge
Execution/StepNode
Execution/TimelineItem
Execution/RuntimeInput
Agent/PlanCard
Agent/ConfirmationCard
Approval/ContextCard
MCP/ServerCard
MCP/ToolCard
Feedback/Empty
Feedback/Error
Feedback/Conflict
Dialog/Confirm
Dialog/Danger
```

Component variant와 code component naming을 가능한 일치시킨다.

---

# 25. 접근성·반응형

- keyboard focus visible
- form label/description/error 연결
- icon-only action accessible name
- Status를 색상만으로 표현하지 않음
- Dialog focus trap/restore
- 최소 Desktop `1280x720`, 기본 `1440x900`
- 좁은 화면에서 Agent 실행 우측 Panel은 Drawer/Tab으로 전환

---

# 26. Figma 완료 기준

Figma Make 작업 완료 시 최소 다음을 확인한다.

- 핵심 Screen ID Frame 존재
- Loading/Empty/Error/Permission/Conflict variant
- Canonical StatusBadge mapping
- Agent Request와 Execution 상태 분리
- MCP Runtime Input과 Planning Clarification 시각적 구분
- Version lifecycle 표현
- Tool Verification 표현
- 위험/승인 UX
- API Route/Screen mapping 가능
- Desktop 중심 responsive rule

---

## 27. Frontend 구현 규칙

Figma 생성 코드를 반영할 때:

1. `06-api-design.md` API를 변경하지 않는다.
2. `05-data-model.md`에 없는 상태 enum을 만들지 않는다.
3. Domain status를 label/style 값으로 재해석하되 semantic은 변경하지 않는다.
4. API 호출은 shared typed client를 사용한다.
5. 서버 권한판단을 Client state로 대체하지 않는다.
6. 이후 작성할 `AGENTS.md`에서 동일 규칙을 공통 적용한다.


### UX-05A 워크플로 초보자 작성 안내

신규 등록에서 기본 정보 → 초안 편집 → 저장·서버 검증 → 별도 게시/활성화/실행 순서를 표시한다. 운영 WorkflowPlanEditor는 현재 편집 상태와 다음 행동을 안내하며 서버 검증 통과는 현재 저장본의 정확한 content_hash와 보고서가 일치할 때만 표시한다. 상세로 이동 버튼은 미저장 초안의 폐기 확인을 요구한다(전체 브라우저 이탈 방지는 별도 범위). 시각 편집에서 선택한 선행 단계 다음 도구 추가를 준비할 수 있지만 명시적 도구 추가 클릭 전 Plan은 변경하지 않는다. LOOP 보호 범위, 조건 분기, immutable 버전, 기존 API 및 실행 의미를 유지한다. 중복 등록·저장·검증 요청은 in-flight guard로 차단한다.


### UX-05B 도구 입력값 안내

시각 편집은 활성 도구 목록 또는 이번 편집 세션의 명시 선택에서 고정 ToolVersion의 소유 도구를 식별할 수 있을 때만 기존 GET 버전 API를 호출한다. 응답의 도구/버전 ID를 대조하며 과거 버전을 최신 버전으로 대체하지 않는다. 단순 최상위 properties/required를 표시하고 이름 선택은 바인딩 이름 입력만 채운다. 복합·미확인·조회 실패는 수동 입력과 고급 JSON을 유지한다. 기본값 자동 삽입 없음. 직접 입력 리터럴의 JSON 값은 명시 적용 시에만 해당 값만 변경하며 비표현 숫자 및 문법 오류는 기존 값을 유지한다. 서버 검증은 불변이다. 조회 전용 버전에서 편집 절차 안내는 숨긴다.


### UX-05C1 기본 반복 작성 안내

시각 편집에서 독립 FOR_EACH 부모와 새 TOOL 본문 하나를 명시적으로 추가한다. 필수 비밀 아님 배열 실행 입력을 선택하거나 중복 없는 새 배열 정의를 명시 생성한다. 본문은 고정 ToolVersion과 명시 입력 이름에 LOOP_CONTEXT /item을 연결한다. 기존 단계를 이동하지 않고 새 반복 부모/본문만 추가한다. 기존 LOOP가 있는 계획은 신규 반복 안내 대상에서 제외하며 max_iterations는 Plan 반복 한도 및 기존 단계 수를 고려한 전체 max_steps 이내로 제한한다. 완료 응답 자동 지정은 없다. 기존 단일 flat LOOP의 반복 횟수만 전체 단계 수를 고려한 보수적인 상한 내에서 명시 적용하고 본문/조건/연결/다른 필드를 보존한다. 복합 WHILE 작성, 중첩, 기존 반복 구조 변경과 연결은 고급 JSON에 남긴다. JOIN 정책 안내와 목록의 반복 본문 구분을 제공한다. 실제 실행 및 서버 검증 계약 불변.


### UX-05C2 조건·합류 및 연결 보호

기본 CONDITION은 canonical exists/is_null/eq/ne/gt/gte/lt/lte와 문자열·숫자·Boolean·null 스칼라 비교값을 지원한다. 순서 비교는 문자열 또는 숫자만 허용하며 실제 타입 일치는 서버 평가에 따른다. 조건 편집은 명시 적용 후 초안에 반영하고 복합 AST·특수 바인딩은 유지한다. JOIN 추가 시 선행 단계 하나 이상과 기존 정책을 명시 선택한다. 단일 flat LOOP 부모에서 일반 후속 단계로 나가는 연결만 허용하고 부모 입력·본문 연결·복합 반복은 고급 JSON에 남긴다. 연결 가드와 체크박스 및 그래프 삭제 가능 여부를 일치시키며 STEP_OUTPUT 및 마지막 JOIN 선행 연결을 보호한다.


### UX-05D 검증 오류 해결 안내

WorkflowVersion 서버 보고서의 실제 code 및 step_id를 한글 확인 항목과 해결 안내로 표현한다. 정확한 현재 content_hash, INVALID/valid=false, 미저장 변경 없음, DRAFT 조건일 때만 수정 위치 이동을 제공한다. 단계 ID가 유일하게 식별되는 경우만 시각 편집에서 해당 단계를 선택하고, 구조 오류는 고급 JSON 확인으로 안내한다. 위치 문자열·오류 메시지에서 단계 ID를 추정하지 않는다. `PLAN_BINDING_INVALID`의 `details.missing_field`(또는 동등 메시지)가 있으면 누락된 필수 입력 이름과 해결 방법을 표시하고 해당 단계 설정 영역으로 이동한다. 미검증·실패·통과·불일치·미저장 상태를 구분하고 SKIPPED는 미검사로 표시한다. 기존 원본 코드/전체 JSON, 미확인 오류 및 immutable 버전을 유지하며 이동 자체는 저장·검증·게시·Plan 변경을 발생시키지 않는다.


### UX-05F1 관리자 Workflow 접근 권한

관리자 사용자/역할 화면의 도구·Workflow 접근 권한 탭에서 exact `WORKFLOW` ResourceGrant를
조회·부여·회수한다. `workflow.execute` Permission과 직접 grant·역할 상속 grant 구분을
안내하고, MCP_TOOL 관리 및 SafeReadOnlyGrantPicker는 유지한다. 실행 준비 상태 연동은
포함하지 않는다.


### UX-05F2 Workflow 실행 준비 유효 권한 안내

WorkflowDetail은 lifecycle(ACTIVE + PUBLISHED/VALID)과
`GET /workflows/{id}/execution-authorization`의 `allowed=true`가 모두 확인될 때만
수동 실행을 활성한다. 조회 중·실패·미확인은 fail-closed이며 「권한 다시 확인」을
제공한다. `PERMISSION_MISSING` / `RESOURCE_GRANT_MISSING` / 기타 `reason_code`를
한글로 안내하고 관리자 사용자·역할의 도구·Workflow 접근 권한 설정으로 유도한다.
Workflow/세션 변경 시 이전 응답을 무효화한다. 확인창·submit은 동일 조건을 쓰며,
실제 실행 시 기존 서버 Tool 권한·정책 재검증은 유지한다(실행 가능 ≠ 실행 완료).
Form/JSON·Idempotency-Key·실패·재시도 UX는 유지한다.


MCP-UX-07B: Agent Run의 owner-only progress 응답에 표시 전용 `parameter_build.arguments` 및 `plan.preview_steps`를 추가한다. 실제 저장된 바인딩 및 PlanGenerationToolRef에 고정된 ToolVersion 기준이며 제한된 선언형 일반 검색/수치 입력만 표시한다. 자유 텍스트는 현재 사용자 원문에 그대로 포함된 값만 표시하고 그 외는 비공개 처리한다. SecretRef ID, 런타임 경로, 비밀/미확인/복합 값, 전체 schema·policy·binding snapshot은 반환하지 않는다. 값은 보수적 키/형식 검사 및 개수 제한을 적용하며 모든 자유 텍스트의 개인정보/비밀을 완전히 탐지한다는 보장은 없다. 정책 표시는 동일 PlanValidationRun의 계획 ID/hash 및 Tool 식별자 일치 시에만 제공한다. 계획은 실행 완료/허가가 아니며 기존 자동 실행·확인·승인·권한 조건은 변경하지 않는다. 일반 채팅에서 확인 버튼 앞에 표시하고 기존 고급 상세는 유지한다. 최대 20 Tool 단계 및 단계별 20 입력을 표시한다.
