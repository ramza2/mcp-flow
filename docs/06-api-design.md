# MCPFlow API 설계서

> **MCPFlow - MCP-based AI Agent Automation Platform**

| 항목 | 내용 |
|---|---|
| 문서 ID | `MCPF-API-001` |
| 문서 버전 | `v0.2` |
| 상태 | Draft - 정합성 통합본 |
| 기준 문서 | `01` v0.3, `02` v0.3, `03` v0.3, `04` v0.2, `05` v0.2 |
| API Prefix | `/api/v1` |
| 실시간 상태 | SSE + polling fallback |
| 인증 | 서버측 Session + CSRF |
| 공식 과제명 | MCP 연계 업무 자동화 AI 에이전트 개발 |
| 최종 수정일 | 2026-09-02 |

---

## 1. 문서 목적

본 문서는 Frontend와 Backend 사이의 REST/SSE 계약을 정의한다. Domain 상태, risk class, Step Type, Version lifecycle은 `04-agent-mcp-architecture.md`와 `05-data-model.md`의 Canonical 값을 그대로 사용하며 API가 별도 enum을 만들지 않는다.

---

## 2. 공통 API 원칙

### 2.1 Base URL

```text
/api/v1
```

Health endpoint는 API version prefix 밖에 둔다.

```text
/health/live
/health/ready
```

### 2.2 Media Type

기본:

```http
Content-Type: application/json
Accept: application/json
```

파일 업로드는 필요한 Endpoint에서만 `multipart/form-data`, 실행 event는 `text/event-stream`을 사용한다.

### 2.3 식별자와 시간

- Resource ID: UUID
- API timestamp: ISO 8601 timezone 포함
- DB 저장: UTC
- 요청 추적: `X-Request-ID` 허용, 없으면 서버 생성

### 2.4 Idempotency

중복 생성 위험 Endpoint는 다음 header를 지원한다.

```http
Idempotency-Key: <client-generated-key>
```

같은 principal/scope/key로 동일 요청이면 기존 결과를 반환한다. 같은 key에 다른 request hash면 `IDEMPOTENCY_KEY_REUSED`를 반환한다.

### 2.5 낙관적 잠금

Mutable Resource 변경은 `If-Match` 또는 body `lock_version` 중 프로젝트에서 확정한 단일 방식으로 처리한다. 초기 REST 계약은 다음을 권장한다.

```http
If-Match: "3"
```

충돌:

```http
409 Conflict
```

```json
{
  "error": {
    "code": "RESOURCE_VERSION_CONFLICT",
    "message": "다른 사용자가 먼저 변경했습니다.",
    "request_id": "...",
    "retryable": false
  }
}
```

---

## 3. 인증·Session·CSRF

### 3.1 Endpoint

```text
POST /auth/login
POST /auth/logout
GET  /auth/session
GET  /auth/csrf
GET  /auth/permissions
```

### 3.2 Login

Request body:

```json
{
  "username": "operator01",
  "password": "..."
}
```

로그인 성공 시 Session cookie를 발급한다. Cookie 이름:

```text
mcpflow_session
```

Password, hash, Session secret, Session raw token은 Response에 포함하지 않는다.

Auth Session Response 예:

```json
{
  "session_id": "...",
  "user": {
    "id": "...",
    "username": "operator01",
    "display_name": "Operator",
    "email": "operator01@example.com",
    "status": "ACTIVE"
  },
  "issued_at": "...",
  "expires_at": "..."
}
```

### 3.3 Effective permissions (session)

`GET /auth/permissions` returns the authenticated Session user's **effective**
permission codes (union of Role → Permission memberships for the ACTIVE user).

Response:

```json
{
  "permission_codes": [
    "agent.read",
    "execution.read"
  ]
}
```

Implementation reuses `AuthorizationResolver.get_effective_permission_codes`.
This endpoint is a read-only UX surface for frontend `PermissionGate` / menu
visibility. Backend authorization on each resource API remains authoritative.
It does not create Roles, invent permission codes, or auto-grant memberships.

Codes are the formal bootstrap catalog (`docs/05` / §6 Permission code 예),
sorted ascending. An ACTIVE user with no Role permissions receives `[]`.

### 3.4 CSRF

상태변경 Method(`POST`, `PUT`, `PATCH`, `DELETE`)는 Cookie Session 사용 시 CSRF 검증을 적용한다.

CSRF Synchronizer Token header:

```text
X-CSRF-Token
```

`GET /auth/csrf`는 authenticated Session이 필요하며 raw CSRF token을 반환한다. CSRF raw token은 DB에 저장하지 않고 hash만 저장한다.

---

## 4. 공통 Response

### 4.1 단건

불필요한 `data` wrapper 없이 Resource 자체를 반환한다.

```json
{
  "id": "...",
  "name": "Weather MCP",
  "status": "ACTIVE",
  "created_at": "2026-09-02T06:00:00Z",
  "updated_at": "2026-09-02T06:10:00Z",
  "lock_version": 2
}
```

### 4.2 목록

```json
{
  "items": [],
  "page": 1,
  "page_size": 20,
  "total": 0,
  "has_next": false
}
```

기준:

```text
page default 1
page_size default 20
page_size max 100
sort=-updated_at
```

Audit/Event처럼 append-only 대량 조회는 cursor pagination을 사용할 수 있다.

### 4.3 오류

```json
{
  "error": {
    "code": "MCP_CONNECTION_TIMEOUT",
    "message": "MCP Server 연결 시간이 초과되었습니다.",
    "details": [],
    "request_id": "...",
    "retryable": true
  }
}
```

오류 prefix는 `02`와 동일하게 사용한다.

---

## 5. Job API

```text
GET  /jobs
GET  /jobs/{job_id}
POST /jobs/{job_id}/cancel
```

Canonical status:

```text
PENDING QUEUED RUNNING SUCCEEDED FAILED CANCELLED TIMED_OUT
```

Job 상세 예:

```json
{
  "id": "...",
  "job_type": "MCP_TOOL_DISCOVERY",
  "status": "RUNNING",
  "progress_current": 14,
  "progress_total": 25,
  "current_phase": "SYNC_TOOL_SCHEMAS",
  "resource_type": "MCP_SERVER",
  "resource_id": "...",
  "heartbeat_at": "2026-09-02T06:00:08Z",
  "error": null
}
```

---

## 6. User / Role / Permission API

### User

```text
GET   /users
POST  /users
GET   /users/{user_id}
PATCH /users/{user_id}
POST  /users/{user_id}/password
DELETE /users/{user_id}
GET   /users/{user_id}/roles
PUT   /users/{user_id}/roles
GET   /users/{user_id}/resource-grants
POST  /users/{user_id}/resource-grants
DELETE /users/{user_id}/resource-grants/{grant_id}
```

User / Role / Permission administration authz (OPS-USER-01):

- `GET|POST|PATCH|DELETE /users…`, `GET|POST|PATCH|PUT /roles…`, `GET /permissions` require authenticated Session + CSRF (unsafe) **and** live ACTIVE User with live Role `code=ADMIN` (DB re-read). Non-admin → `403 FORBIDDEN`. No new Permission code / migration.
- `GET /auth/permissions` remains available to all authenticated users and additionally returns `role_codes` (live Role codes) for ADMIN-menu UX.

`POST /users` (OPS-USER-02):

- Existing fields (`username`, `display_name`, `email`, `status`) remain required.
- Optional `password` (Argon2id, length 8–1024) and optional `role_ids` are applied in the same TX as user insert.
- Omitting `password` / `role_ids` preserves the previous metadata-only create contract.
- Response never includes `password` or `password_hash`. Audit action `user.create` records only `password_set` / role count flags.

`POST /users/{user_id}/password` (OPS-USER-02):

- Admin password reset. Requires ADMIN + CSRF + `If-Match` / body `lock_version`.
- Same TX: set Argon2id hash, bump `lock_version`, revoke all Sessions, audit `user.password_reset`.
- Reuses ordered ADMIN locks / actor revalidation from OPS-USER-01. Password material is never returned.

`DELETE /users/{user_id}`:

- Soft delete (`deleted_at`). Requires `If-Match: lock_version`.
- Blocks self-delete (`409 USER_SELF_DELETE_FORBIDDEN`).
- Last ACTIVE ADMIN protection (`409 USER_LAST_ADMIN_PROTECTED`) also applies to status changes that leave ACTIVE and to ADMIN Role revocation on `PUT /users/{id}/roles`, with ordered ADMIN row locks and post-lock actor revalidation.
- Blocks when operational dependencies remain (`409 USER_HAS_DEPENDENCIES`) with stable `details[]` of `{dependency, count}` for `AGENT` / `WORKFLOW` / `SCHEDULE` / `ACTIVE_EXECUTION`. No cascade delete.
- Same TX: revoke Sessions, clear `user_roles`, delete direct User ResourceGrants, set `deleted_at`, append Audit action `user.delete`.
- Preserves Execution / Approval / Audit history. Soft-deleted username cannot be reused; email reuse follows the existing contract.

### Role/Permission

```text
GET   /roles
POST  /roles
GET   /roles/{role_id}
PATCH /roles/{role_id}
GET   /roles/{role_id}/permissions
PUT   /roles/{role_id}/permissions
GET   /roles/{role_id}/resource-grants
POST  /roles/{role_id}/resource-grants
DELETE /roles/{role_id}/resource-grants/{grant_id}
GET   /permissions
```

Permission code 예:

```text
mcp.server.read
mcp.server.manage
mcp.tool.read
mcp.tool.execute
agent.read
agent.manage
workflow.execute
execution.read
execution.cancel
approval.decide
approval.policy.manage
audit.read
audit.export
schedule.manage
```

`audit.read` — Audit query (list/detail). Privileged global reader; no ResourceGrant / own-events filter.

`audit.export` — reserved for asynchronous Audit export (Job/Object Storage). `POST /audit/exports` is **not** implemented in the Audit ledger foundation slice.

`approval.policy.manage` — ApprovalPolicy admin CRUD / activate / deactivate. Distinct from `approval.decide` (ApprovalRequest inbox / decisions).

ADMIN Role grant procedure (never grant to all users):

1. Apply Alembic `20261116_0039` (inserts permission; grants only if live Role `code=ADMIN` already exists).
2. If ADMIN Role is created later, call `grant_approval_policy_manage_to_admin_role(session)` (idempotent; ADMIN-only).
3. Verify with `verify_admin_approval_policy_manage_grant(session)` → `permission_present` and (when ADMIN exists) `granted=true`.
4. Do **not** bulk-insert into `user_roles` / grant every Role. Explicit non-ADMIN grants remain operator-driven via Role permission replace API.
---

## 7. Secret 및 Provider Profile API

### Secret

```text
GET  /secrets
POST /secrets
GET  /secrets/{secret_id}
POST /secrets/{secret_id}/rotate
POST /secrets/{secret_id}/deactivate
```

원문 조회 Endpoint는 제공하지 않는다.

### LLM Profile

```text
GET   /model-profiles/llm
POST  /model-profiles/llm
GET   /model-profiles/llm/{profile_id}
PATCH /model-profiles/llm/{profile_id}
POST  /model-profiles/llm/{profile_id}/connection-tests
```

### Embedding Profile

```text
GET   /model-profiles/embeddings
POST  /model-profiles/embeddings
GET   /model-profiles/embeddings/{profile_id}
PATCH /model-profiles/embeddings/{profile_id}
POST  /model-profiles/embeddings/{profile_id}/connection-tests
POST  /model-profiles/embeddings/{profile_id}/activate-for-tools
```

credential은 `secret_id`로만 전달한다.

OPS-USER-03: Model Profile 생성·수정·연결 테스트·활성화 API는 live ACTIVE `ADMIN` Role을 요구한다. 기존 Session + CSRF 계약은 유지하며 일반 사용자는 403 `FORBIDDEN`을 반환받는다. GET 목록·상세 조회는 Agent 편집 등 기존 인증 사용자 계약을 유지한다. 신규 Permission은 추가하지 않는다.

Create/Update/Response may include optional `request_timeout_ms`
(integer, `1000`–`300000`, or `null`). `null`/omitted keeps runtime default
`15000` for production `generate_json` / `embed_texts`. Connection-test
endpoints do not use this field for probe timeout.

---

## 8. MCP Server API

```text
GET   /mcp/servers
POST  /mcp/servers
GET   /mcp/servers/{server_id}
PATCH /mcp/servers/{server_id}
POST  /mcp/servers/{server_id}/activate
POST  /mcp/servers/{server_id}/deactivate
POST  /mcp/servers/{server_id}/connection-tests
POST  /mcp/servers/{server_id}/discoveries
GET   /mcp/servers/{server_id}/discoveries
GET   /mcp/servers/{server_id}/impact
GET   /mcp/servers/{server_id}/tools
```

### 8.1 Server 생성

```json
{
  "name": "Weather MCP",
  "description": "Weather lookup tools",
  "transport_type": "STREAMABLE_HTTP",
  "endpoint_url": "https://mcp.example.internal/mcp",
  "auth_type": "BEARER",
  "auth_secret_id": "...",
  "connect_timeout_ms": 10000,
  "call_timeout_ms": 60000,
  "max_concurrency": 5
}
```

Canonical auth type:

```text
NONE BEARER API_KEY_HEADER BASIC OAUTH2 CUSTOM_HEADERS STDIO_ENV
```

STDIO는 자유 command를 받지 않고 다음을 사용한다.

```json
{
  "transport_type": "STDIO",
  "stdio_manifest_id": "filesystem-readonly-v1"
}
```

### 8.2 Discovery

```http
POST /api/v1/mcp/servers/{server_id}/discoveries
```

```json
{
  "mode": "FULL",
  "apply_changes": false
}
```

Current MCP에서 `server/discover`는 optional이다. 결과에는 다음 `discovery_mode` 중 하나를 사용한다.

```text
EXPLICIT_DISCOVERY
INFERRED_CURRENT
LEGACY_HANDSHAKE
```

`apply_changes=false`이면 diff만 저장하고 Tool 운영상태를 자동 변경하지 않는다.

---

## 9. MCP Tool API

```text
GET   /mcp/tools
GET   /mcp/tools/{tool_id}
PATCH /mcp/tools/{tool_id}
POST  /mcp/tools/{tool_id}/activate
POST  /mcp/tools/{tool_id}/deactivate
GET   /mcp/tools/{tool_id}/versions
GET   /mcp/tools/{tool_id}/versions/{version_id}
GET   /mcp/tools/{tool_id}/policy
PUT   /mcp/tools/{tool_id}/policy
POST  /mcp/tools/{tool_id}/test-calls
GET   /mcp/tools/{tool_id}/test-calls/{execution_id}/result
GET   /mcp/tools/{tool_id}/impact
```

### 9.0 Manual Tool Test Call (FNC-TOOL-005)

```text
POST /mcp/tools/{tool_id}/test-calls
```

- Cookie Session + CSRF required (unsafe)
- Header `Idempotency-Key` required (≤128)
- Authz: User ACTIVE + `mcp.tool.execute` + exact `MCP_TOOL` ResourceGrant
- Creates `Execution` with `source_type=MANUAL_TOOL_TEST`, `trigger_type=TEST`
- Does **not** create ToolVerification / evidence blobs

Request:

```json
{
  "mcp_tool_version_id": "<uuid>",
  "arguments": { "location": "Seoul" }
}
```

Response `201`:

```json
{
  "id": "<execution_id>",
  "status": "CREATED",
  "source_type": "MANUAL_TOOL_TEST",
  "trigger_type": "TEST",
  "mcp_tool_id": "<uuid>",
  "mcp_tool_version_id": "<uuid>",
  "plan_hash": "<64-hex>",
  "requested_at": "...",
  "step_count": 1
}
```

Execution 상태 및 일반적인 이력은 기존 Execution query API에서 조회한다.
Tool 원본 응답(result_inline)은 일반 Execution API에 포함하지 않는다.

전용 응답 텍스트 확인 (2026-11-03):

```text
GET /mcp/tools/{tool_id}/test-calls/{execution_id}/result
```

- Cookie Session 필수 (GET, CSRF 불필요).
- 해당 Execution의 requester 본인만 조회. 다른 requester, source_type 불일치,
  tool/version lineage 불일치 → 동일한 404.
- 조회 시점마다 User ACTIVE + `mcp.tool.execute` + 해당 `MCP_TOOL`
  ResourceGrant 재확인. 권한 회수 시 403.
- `SUCCEEDED` 전에는 `available=false`와 상태 코드만 반환.
- 완료 시 저장된 `execution_steps.result_inline.content` 중 텍스트만
  최대 4건 / 4096 bytes 범위에서 반환. credential 패턴 포함 텍스트 가림,
  긴 텍스트 제한. 원본 `metadata`, `structured_content`, 이미지, 바인딩,
  비밀값 및 입력 snapshot 미반환.
- 입력 인자 `message`가 실제 저장된 응답 텍스트에 포함되었는지만
  `message_echoed`로 표현 (`null`: message 인자 없음).
- 기존 실행 이력 API 응답 구조 및 Verification 생성 정책 변경 없음.

성공 응답 예시:

```json
{
  "execution_id": "<uuid>",
  "status": "SUCCEEDED",
  "available": true,
  "text_items": [
    "{\"message\":\"MCPFlow echo E2E 테스트 성공\"}"
  ],
  "message_echoed": true,
  "truncated": false,
  "unavailable_reason": null
}
```


Canonical Tool status:

```text
DISCOVERED ACTIVE INACTIVE MISSING BLOCKED
```

ToolVersion validation:

```text
VALID INVALID WARNING
```

### 9.1 Tool Policy

```json
{
  "risk_class": "NON_IDEMPOTENT_WRITE",
  "requires_confirmation": true,
  "requires_approval": true,
  "approval_policy_id": "...",
  "timeout_ms": 30000,
  "max_attempts": 1,
  "max_result_bytes": 10485760,
  "allow_auto_select": false,
  "lock_version": 2
}
```

Canonical risk:

```text
READ_ONLY
IDEMPOTENT_WRITE
NON_IDEMPOTENT_WRITE
DESTRUCTIVE
UNKNOWN
```

`risk_level=WRITE`나 별도 `idempotency_class`를 사용하지 않는다.

### 9.2 Tool Verification API

```text
GET  /mcp/tools/{tool_id}/versions/{version_id}/verifications
POST /mcp/tools/{tool_id}/versions/{version_id}/verifications
GET  /mcp/tools/{tool_id}/versions/{version_id}/verifications/{verification_id}
```

`POST` requires authenticated Session. For `status=VERIFIED`, authorization reuses
`mcp.tool.execute` + exact `MCP_TOOL` ResourceGrant.

`VERIFIED` create request (client-supplied evidence fields rejected):

```json
{
  "status": "VERIFIED",
  "criteria_version": "tool-verification-v1",
  "test_execution_id": "...",
  "error_test_execution_id": "...",
  "expires_at": "2026-12-31T00:00:00Z"
}
```

Server response derives:

```json
{
  "status": "VERIFIED",
  "verified_by": "...",
  "verified_at": "...",
  "test_execution_id": "...",
  "criteria_version": "tool-verification-v1",
  "result_summary": {
    "schema_valid": true,
    "normal_call_passed": true,
    "error_handling_checked": true,
    "error_test_execution_id": "...",
    "connection_check_id": "...",
    "discovery_id": "..."
  },
  "evidence_blob_id": "..."
}
```

Rules:

- Client-supplied `result_summary` / `evidence_blob_id` on `VERIFIED` → `422`
- Normal/error Execution must be durable `MANUAL_TOOL_TEST` rows for the target
  ToolVersion; random UUIDs / AGENT / WORKFLOW / wrong version → reject
- Evidence report is stored in Object Storage under
  `verification-reports/{evidence_blob_id}.json`; PUT failure → no VERIFIED row
- `PENDING` / `FAILED` may still record optional client `result_summary`;
  they do not create evidence blobs and keep `verified_by=null`

Canonical verification status:

```text
PENDING VERIFIED FAILED EXPIRED
```

---

## 10. Agent API

### Logical Agent

```text
GET    /agents
POST   /agents
GET    /agents/{agent_id}
PATCH  /agents/{agent_id}
DELETE /agents/{agent_id}
GET    /agents/{agent_id}/versions
POST   /agents/{agent_id}/versions
GET    /agents/{agent_id}/versions/{version_id}
POST   /agents/{agent_id}/versions/{version_id}/validate
POST   /agents/{agent_id}/versions/{version_id}/publish
POST   /agents/{agent_id}/versions/{version_id}/deprecate
```

### Ownership and visibility

- `POST /agents` sets `owner_id` (and `created_by`) from the authenticated Session principal. Clients must not supply `owner_id`.
- Default `visibility` is `PRIVATE` (`PRIVATE` / `RESTRICTED` / `INTERNAL`).
- MCP-SEC-03A: all registry GET endpoints (Agent list/detail, version list/detail, Tool Grant list) require live ACTIVE User + `agent.read`. All registry POST/PATCH/DELETE/PUT endpoints require live ACTIVE User + `agent.manage`. Permission is resolved from current DB Roles per request, not from a Session snapshot or client header. Missing permission returns `403 AUTH_FORBIDDEN` before registry lookup/mutation. ADMIN membership, ownership and ResourceGrant do not substitute for these Permission codes; `agent.manage` does not imply `agent.read` or vice versa.
- With `agent.read`, registry GET exposes `INTERNAL` Agents to authenticated actors, and `PRIVATE` / `RESTRICTED` only to the owner. Non-visible Agents return `404 NOT_FOUND` (not `403`).
- With `agent.manage`, mutations (`PATCH`, `DELETE`, version create/validate/publish/deprecate, Tool Grant `PUT`) additionally require ownership; non-owners receive `404 NOT_FOUND`. Existing CSRF, version lifecycle and optimistic concurrency rules remain unchanged. No permission seed/grant migration; verify actual operator permissions before deployment. Scope is the registry router only; Agent Run, Workflow, Schedule and execution authorization are unchanged.
- Agent Run `GET /agent-requests/available-agents` uses the same visibility rule for runnable `ACTIVE` + current `PUBLISHED` Agents.

### Delete

- `DELETE /agents/{agent_id}` soft-deletes (`deleted_at`) an Agent owned by the caller.
- Allowed only when logical status is `DRAFT`, there is no `current_version_id`, and no version has publish history (`PUBLISHED` / `DEPRECATED` / `published_at`).
- Rejected (`409 RESOURCE_CONFLICT`) when ACTIVE or when conversations / agent requests / schedules reference the Agent.
- Emits Audit action `agent.delete`. Does not hard-delete versions or rewrite evaluation Agent ownership.

### Version Tool Grants

Grant는 AgentVersion에 귀속된다.

```text
GET /agents/{agent_id}/versions/{version_id}/tool-grants
PUT /agents/{agent_id}/versions/{version_id}/tool-grants
```

`PUT`은 `DRAFT` AgentVersion에서만 허용한다.

Logical Agent status:

```text
DRAFT ACTIVE INACTIVE ARCHIVED
```

AgentVersion status:

```text
DRAFT PUBLISHED DEPRECATED
```

### Agent Version 생성

MCP-UX-07A: 선택 입력 `expected_latest_version_no` (0 이상의 정수, 버전 없음은 0)를 제공하면 Agent row lock 내부에서 실제 최신 version_no와 비교한다. 불일치 시 `409 RESOURCE_VERSION_CONFLICT`로 신규 행을 생성하지 않는다. 기존 호출에서 생략하면 기존 명시적 버전 생성 동작을 유지한다. 편집 UI는 조회한 최신 버전 번호를 보내고, 충돌/응답 불명 시 자동으로 최신 번호를 재조회하여 재시도하지 않는다. 동일 내용도 사용자가 최신 번호로 명시적으로 새 버전을 생성할 수 있다. 기존 Version 삭제/병합, 상태·DB 스키마 변경 없음.

```json
{
  "system_instruction": "허용된 Tool만 사용하여 안전하게 업무를 계획한다.",
  "llm_profile_id": "...",
  "request_schema_version": "1.0",
  "plan_schema_version": "1.0",
  "selection_settings": {
    "auto_select_threshold": 0.82,
    "confirmation_threshold": 0.60,
    "max_candidates": 5
  }
}
```

---

## 11. Conversation / Agent Request API

```text
GET  /conversations
POST /conversations
GET  /conversations/{conversation_id}
GET  /conversations/{conversation_id}/messages
POST /conversations/{conversation_id}/messages
POST /conversations/{conversation_id}/agent-requests
GET  /agent-requests/{request_id}
GET  /agent-requests/{request_id}/plan
POST /agent-requests/{request_id}/clarifications/{clarification_id}/responses
POST /agent-requests/{request_id}/confirmations
POST /agent-requests/{request_id}/executions
POST /agent-requests/{request_id}/cancel
```

AgentRequest Canonical status:

```text
RECEIVED ANALYZING RETRIEVING SELECTING BUILDING_PARAMETERS
PLANNING VALIDATING WAITING_INPUT WAITING_CONFIRMATION
READY REJECTED FAILED CANCELLED
```

### 11.1 Agent Request 생성

```json
{
  "agent_version_id": "...",
  "message_id": "...",
  "context_message_ids": ["..."],
  "execution_mode": "PLAN_ONLY"
}
```

허용 mode:

```text
PLAN_ONLY
AUTO_EXECUTE_SAFE
```

기본은 `PLAN_ONLY`다.

### 11.1.1 Agent Run UI 단계별 연동 (기존 Canonical 경로 유지)

`/run` UI의 실제 접수·분석·선택 흐름은 아래 편의 API를 사용한다.
기존 `POST /conversations/{conversation_id}/agent-requests` 계약을 대체하지 않는다.

```text
GET  /api/v1/agent-requests/available-agents
POST /api/v1/agent-requests
POST /api/v1/agent-requests/{request_id}/analyze
GET  /api/v1/agent-requests/{request_id}
GET  /api/v1/agent-requests/conversations/{conversation_id}/latest
GET  /api/v1/agent-requests/{request_id}/selection
POST /api/v1/agent-requests/{request_id}/select-tool
GET  /api/v1/agent-requests/{request_id}/progress
POST /api/v1/agent-requests/{request_id}/build-parameters
POST /api/v1/agent-requests/{request_id}/generate-plan
POST /api/v1/agent-requests/{request_id}/validate-plan
POST /api/v1/agent-requests/{request_id}/clarifications/{clarification_id}/responses
GET  /api/v1/agent-requests/{request_id}/chat-result
POST /api/v1/agent-requests/{request_id}/compose-answer
```

- `POST /agent-requests`는 `request_text`와 선택적 `agent_id`로 Conversation·USER message·RECEIVED AgentRequest만 원자적으로 생성한다. 명시한 `agent_id`는 기존대로 유효성·가시성을 검증한다. 생략하면 `MCPFLOW_DEFAULT_AGENT_ID`에 명시된 Agent 또는 사용자에게 실행 가능한 Agent가 정확히 하나일 때만 자동 결정하고, 다수·없음·설정 Agent 접근 불가 시 409로 거절한다. 서버는 결정된 `ACTIVE` Agent의 현행 `PUBLISHED` AgentVersion을 요청과 Conversation에 그대로 고정한다.
- `GET /agent-requests/available-agents`는 기존 소유권 필터 목록 외 `default_agent_id`(UUID 또는 `null`)를 제공한다. 숨김·비활성·미게시 Agent는 기본값으로 공개하지 않는다. 운영 기본값은 API Compose 환경변수 `MCPFLOW_DEFAULT_AGENT_ID`로 지정하며, 비어 있으면 단일 후보만 자동 지정한다. 클라이언트가 목록 첫 항목을 임의 기본값으로 가정하지 않는다.
- `analyze`는 RECEIVED 상태에서만 기존 RequestAnalyzer를 명시적으로 한 번 호출한다.
- `select-tool`은 RETRIEVING 상태에서만 기존 ToolSelector(권한 적용 검색/평가)를 명시적으로 호출한다. MCP Tool 호출이나 Execution 생성은 하지 않는다.
- `GET /selection`은 요청 소유자에게 최근 ToolSelectionRun의 안전한 요약(`decision`, 선택 Tool 이름/버전, `confidence`, `reason_summary`, 시각)과 현재 요청 상태를 반환한다. 실행 증적/비밀/내부 프롬프트는 노출하지 않는다. 선택 이력이 없으면 `selection=null`이다.
- 상태는 AgentRequest와 ToolSelectionRun을 그대로 사용하며 별도 상태값·DB 테이블은 추가하지 않는다. 중복 요청은 상태 검사/CAS로 거절하며 클라이언트 자동 재시도는 없다.
- `build-parameters`는 BUILDING_PARAMETERS에서 기존 ParameterBuilder를 호출해 PLANNING 또는 WAITING_INPUT으로 전이한다.
- `generate-plan`은 PLANNING에서 deterministic PlanGenerator를 호출해 VALIDATING으로 전이한다. 기본은 단일 TOOL이며, safe READ_ONLY companion이 있으면 `tool_1→tool_2` STEP_OUTPUT 순차 pair를 생성할 수 있다. 일반 Workflow 저작 UI를 새로 만들지 않는다.
- `validate-plan`은 VALIDATING에서 기존 PlanValidator를 호출해 READY/WAITING_CONFIRMATION/REJECTED/FAILED로 전이한다.
- `GET /progress`는 요청 소유자에게 최근 ParameterBuild/PlanGeneration/PlanValidation와 현재 OPEN Clarification의 제한된 요약을 반환한다. 원본 `bindings_snapshot`, `plan_snapshot`, secret·response payload·정책 상세는 내보내지 않는다. `safe_auto_execute`는 서버가 READY + (단일 TOOL 또는 순차 2 TOOL) + 각 Tool `READ_ONLY` + 확인/승인 불필요일 때만 true로 계산하며 `policy_snapshot` 자체는 노출하지 않는다.
- 사용자 확인은 기존 `POST /clarifications/{id}/responses`의 `{"response_payload":{"confirmed":true|false}}`를 사용한다. 동의 후에는 계획을 다시 VALIDATING에서 검증하고, 거절은 CANCELLED로 종료한다.
- 채팅형 Agent Run UI는 위 단계 API를 순서대로 자동 호출할 수 있다. Execution 생성은 `safe_auto_execute=true`일 때만 자동으로 `POST /executions`를 호출하고, 그 외(확인·승인·권한·검증 실패)는 채팅에 안내만 표시한다. Policy/승인 경계를 우회하지 않는다.
- `GET /chat-result`는 **요청 소유자 전용** Tool 결과 표시 API다. Operations `GET /executions/{id}` safe detail을 확장하지 않는다. 소유권 불일치·타 사용자 추측 UUID는 404. 성공 단말 Execution의 response TOOL `result_inline`만 민감키 마스킹·크기 제한·(있을 때) `output_schema` 재검증 후 `display_items`/`summary_text`로 투영하고, `steps`로 단계별 상태를 함께 반환한다. 기존 pets 항목은 `display_items`로 보여주며, 다른 Tool의 구조화 응답은 검증된 출력 스키마에서 선언한 필드만 내부 `safe_evidence`로 투영한다. 이 경우 `available=true`여도 `display_items=[]`일 수 있으며 원본 Tool payload를 GET으로 공개하지 않는다. 출력 스키마 또는 안전한 투영이 없으면 `NO_SAFE_PROJECTION`을 유지한다. MCP-ANS-01A: SUCCEEDED response Step의 저장된 inline 응답(최대 256,000 UTF-8 JSON bytes)을 전체 감사 로그 snapshot 제한과 분리하여 원래 저장된 구조화 payload를 먼저 output_schema로 재검증한다. 선언된 비민감 필드만 depth 4 / object 30 fields / array 20 rows / string 400 chars 및 총 6,144 UTF-8 JSON bytes로 투영하고, 긴 응답은 가능한 일부 근거를 유지하며 크기 때문에 생략되면 `truncated=true`를 반환한다. 짧은 제목/식별자와 완전한 URL을 긴 본문보다 우선하며 URL은 자르거나 userinfo/query/fragment를 가진 주소를 전달하지 않는다. 알려진 민감키·metadata·binding·requestState와 redaction marker가 포함된 값은 제외한다. Factory 형태에서 upstream ok/2xx가 아닌 응답 및 schema mismatch는 fail closed한다. 스키마 없는 일반 text/Markdown, 원본 content block, 실패 Step 진단 payload를 답변 근거로 승격하지 않는다. 기존 pets allowlist 및 API 응답 필드 유지. `requestState`·Secret·원본 binding은 노출하지 않는다.
- MCP-UX-06G: 기존 소유자 전용 `GET /chat-result`에 선택적 표시용 `result_details` 배열을 추가한다(항상 반환, 비가용 시 빈 배열). AGENT_REQUEST의 성공한 response TOOL에서 기존 전체 스키마 검증과 크기 검사를 통과한 저장 결과만 사용한다. 별도의 엄격한 allowlist로 제목·이름·상태·완전한 URL·티켓 번호·우선순위·건수만 최대 10개 행 및 6,144 UTF-8 JSON bytes로 반환한다. 알려진 민감 패턴·민감 표시 스키마·미지원 필드와 긴 값은 생략하며 URL은 query/fragment/userinfo/encoded path를 제외한다. 원문/본문·내부 safe_evidence·임의 JSON·메타데이터는 반환하지 않는다. 이는 보수적 표시 정책이지 완전한 DLP 보장은 아니다. 기존 요청/Execution 소유권 및 역사적 결과 조회 경계를 유지하며 신규 Tool/LLM 호출, DB 변경, Operations API 변경은 없다.
- `POST /compose-answer`는 소유자 전용으로 완료된 성공 Execution의 **검증·마스킹·크기 제한된 Tool 출력**만 AgentVersion에 고정된 LLM Profile로 보내 질문에 맞는 한국어 응답을 생성한다. 결과는 `ConversationMessage`(ASSISTANT, USER)에 Execution ID와 연결해 저장하고 반복 호출 시 저장된 답변을 재사용한다. 모델 오류·응답 형식 오류·결과 비가용 시에는 검증된 결정적 요약으로 대체한다. Tool/Execution 상태는 변경하지 않으며 추가 MCP 호출·외부 지식 보강도 하지 않는다. 생성은 명시적 POST만 수행하고 GET 조회에서는 LLM을 호출하지 않는다. 응답은 `answer_text`, `generated`, `from_cache`, `fallback_reason`, `agent_request_id`, `execution_id`로 구성한다. MCP-ANS-01B: LLM은 URL/링크/출처 목록이 없는 단일 `answer` 문자열만 생성하며 링크 유사 표현, 추가 JSON 필드, 마스킹 표시 및 제어문자는 보수적으로 거절한다. Backend가 제한된 동일 근거의 URL 선언 필드에서 완전한 http(s) 주소만 중복 제거 후 최대 3건(출처 섹션 최대 850자) 추출하여 `answer_text`에 참고 출처로 추가한다. 제목은 안전한 짧은 값만 선택적으로 사용하며 URL을 자르지 않는다. 근거 일부 사용 시 명시한다. MCP-ANS-02A: 모델 입력에서 문자열 URL 선언 필드만 제외하고 원래 제한된 근거는 서버 출처 구성에 유지한다. 본문 최대 1,500자, 참고 출처 섹션 최대 850자 및 일부 근거 안내를 포함한 최종 최대 2,400자로 분리한다. 모델 출력 예산은 1,024 토큰이며 재호출하지 않는다. 근거에 명시된 wsl.exe는 단독 ASCII 인라인 코드 토큰으로만 허용하며 일반 도메인·링크 검증은 유지한다. 실패 시 fallback_reason과 로그에 모델 출력 형식/빈 본문/본문 길이/마스킹/제어문자/링크/결합 길이 및 provider protocol/기타 오류를 값 없는 고정 문자열로 구분한다. 모델 원문·민감정보·내부 추론은 기록하지 않는다. 모델 실패/형식 오류/길이 초과 시 같은 안전한 참고 출처를 포함한 결정적 대체 응답을 반환한다. 기존 pets 결정적 요약 유지. 신규 캐시 종류 `AGENT_RUN_GROUNDED_ANSWER_V2`만 재사용하며 기존 V1 기록은 변경하지 않는다. MCP-ANS-03A: 원래 제한된 근거 및 서버 출처는 변경하지 않고 모델 전용 투영에서는 URL 선언 필드(배열 포함)와 일반 문자열 내 링크 유사 공백 구분 토큰을 생략한다. 좁은 ASCII wsl.exe 실행 파일 토큰은 보존한다. 단독 코드 토큰 이외의 wsl.exe 인라인 명령은 모델에 제공된 근거에 정확히 존재하는 전체 명령이고 제한된 ASCII 인자 및 독립 토큰 경계를 만족할 때만 허용한다. 임의 실행 파일·도메인·경로·링크 문법 예외는 추가하지 않는다. 모델이 답변 끝의 독립 출처 행에 이미 서버가 표시할 동일 URL을 반복한 경우 그 행과 선택적인 출처 제목만 제거하고 나머지 본문을 기존 검증으로 재검사한다. 본문 없는 출처만의 응답 및 미검증 URL·부분 URL·변형 URL·본문 링크·Markdown 링크는 거부한다. 링크 거절 시 SCHEME_OR_AUTHORITY / DOTTED_TOKEN / MARKUP 유형만 요청 ID와 함께 기록하고 매치 원문은 기록하지 않는다. 기존 V2 캐시, 본문/최종 길이, JSON 형식, 마스킹, 제어문자 검사 및 모델 호출 1회 원칙 유지. MCP-ANS-04A: 소유자 전용 성공 Execution의 출력 스키마 재검증 후, 정확한 remote_name `microsoft_docs_search` 및 AGENT_REQUEST 실행에만 `results[].content`의 질문 관련 후반 구절을 원문에서 선택한다. 기존 400자 및 총 6,144 UTF-8 JSON bytes 제한, 깊이·행·필드·민감키 제한은 유지한다. 기존 앞부분 최대 250자와 뒤쪽 관련 구절을 생략 구분자로 분리하며, 전체 토큰 경계를 지키고 관련 구절 선택이 불가능하면 기존 앞부분 투영을 유지한다. 질문의 제한된 키워드 및 설치/설정 등의 제한된 한영 검색어 대응은 구절 선택용이며 답변 사실이나 신규 Tool 입력으로 사용하지 않는다. 모델에 서버가 실제 추가할 참고 출처 개수만 전달하고 URL은 계속 제외한다. 출처가 존재하는데 일반적인 출처 부재를 단정하는 문장은 거절한다. 해당 문서 검색 결과의 WSL 옵션 명령은 단일 ASCII 인라인 코드로 모델 근거에 존재하는 명령 표기 전체를 사용해야 하며 근거 없는 명령은 거절한다. 일반 명령어 또는 사실의 의미적 진실성을 보장하는 검사는 아니다. 실패 시 값 없는 고정 코드 `MODEL_ANSWER_SOURCE_CONTRADICTION` 또는 `MODEL_ANSWER_COMMAND_UNGROUNDED`를 기존 fallback 경로에 사용한다. 기존 V2 답변은 그대로 재사용하고 자동 무효화/재생성하지 않는다. 신규 저장 메시지에 답변 정책 식별자 `MCP-ANS-04A`를 기록한다. 기존 링크/크기/형식 검증, 단일 모델 호출, 소유권 및 404 정책을 유지한다. 출처는 조회 근거에 실제 포함된 링크이며, 외부 사이트 검증이나 문장별 의미적 인용 검증은 아니다. API 필드·DB·권한·Tool 호출 변경 없음.
- MCP-ANS-05A: 서버가 실제 렌더링할 참고 출처가 있으면 모델은 질문의 본문만 작성하고 출처 부재 안내를 하지 않도록 한다. 기존 원본 JSON 형식·본문 길이·마스킹·제어문자 및 링크 검증을 먼저 적용한다. 실제 렌더링된 URL이 있고 독립된 마지막 일반 텍스트 문단 전체가 제한된 일반 출처 부재 문장과 정확히 일치하는 경우, 앞에 완결된 비어 있지 않은 본문이 있고 다른 출처 부재 표현이나 코드 펜스/미완결 백틱이 없을 때만 해당 문단 하나를 제거한다. 문장 내 혼합 표현, 한 줄로 이어진 표현, 특정 문서에 관한 표현, 인용·목록·모호한 문장 및 본문 없는 경우는 기존 모순 거절을 유지한다. 출처가 실제로 없는 경우 정제하지 않으며 사실·근거 부족 안내는 유지한다. 기존 WSL 명령 근거 검사와 최종 길이 검사 및 서버 출처 결합을 그대로 적용하고, 정제 성공은 요청 ID와 고정 이벤트명만 기록한다. 신규 저장 메시지에 정책 식별자 `MCP-ANS-05A`를 기록하되 기존 V2 캐시 재사용, 원문 및 비밀 비기록, 호출 1회, 자동 재시도 없음, API/DB/권한/Tool 호출 계약은 유지한다.
- MCP-ANS-06A: 동일한 문서 검색 범위에서 질문 관련 서로 다른 명령어 앵커를 우선하고, 앞부분과 최대 3개의 명령어 중심 원문 구간을 원래 순서로 생략 표시와 함께 투영한다. 단일 구절 및 명령어 구간이 없는 경우 키워드/앞부분 대체 경로를 유지한다. 400자/6,144 UTF-8 JSON bytes, 전체 스키마 재검증 및 민감정보 제한은 변경하지 않는다. 문서 발췌 구간은 공백 토큰과 인식된 옵션 명령·인라인 코드 경계를 지키며 남은 바이트 예산 때문에 명령어를 일반 문자열처럼 잘라내지 않는다. 모델에는 단일 연속 근거에서 전체 명령 표기를 그대로 복사하고, 완전한 명령이 없다면 추측하지 않고 근거가 있는 설명만 작성하도록 지시한다. 앵커는 구절 선택 힌트이며 실행 승인·명령어 허용 목록·범용 명령어 검증기가 아니다. 기존 WSL 명령 근거 검사, URL 및 출처 모순 검사, V2 캐시 사용, 호출 1회, 자동 재시도 없음 및 API/DB/권한 계약을 그대로 유지한다. 신규 저장 정책 식별자는 `MCP-ANS-06A`이다.
- MCP-ANS-06B: 문서별 앞부분과 이미 선택한 구간에서 다룬 실행 파일·옵션 조합을 추적한다. 질문에 관련된 후보 중 새로운 첫 옵션, 새로운 후속 옵션, 기존 옵션의 인자 변형 순으로 우선하며 같은 우선순위에서는 질문 일치도와 원문 순서를 따른다. 같은 명령이나 같은 보호 구간을 중복 선택하지 않는다. 최대 3개 구간과 기존 길이·바이트 제한을 유지하므로 모든 명령의 포함을 보장하지 않는다. 발췌 순위만 조정하며 원문 표기, 답변 검증, 캐시 정책 식별자 및 호출 횟수는 유지한다.
- MCP-ANS-07A / MCP-UX-08A — 문서 검색은 검증된 URL을 중복 제거한 뒤 질문 용어와 제목·경로의 일치도로 정렬한다. 공통 경로만으로 관련성을 부여하지 않는다. 동점은 조회 순서를 유지하며 일치 항목이 없으면 기존 순서를 사용한다. 여러 용어가 일치하는 문서가 있으면 한 용어만 일치한 문서는 제외한다. 모델에 전달할 출처 수와 생성·검증·대체 답변은 동일한 선택 기준을 사용한다. 기존 보안 검증을 통과하고 실제 표시할 출처가 있는 경우에만 제한된 형식의 마지막 서버 주소 제공 안내를 제거한다. 화면은 생성 답변의 연속 번호 단계와 인라인 코드를 텍스트로 표시하고 HTML이나 링크를 실행하지 않는다. 저장된 답변과 API 필드는 유지한다.
- MCP-ANS-08A: 문서 검색의 `results` 행에 실제 렌더링되는 URL이 있는 경우 동일 URL을 포함한 행만 모델에 전달한다(중복 URL 행의 근거는 유지). 순위·출처 개수·850자 제한으로 제외된 행 및 관련 없는 최상위 필드는 모델 근거에서 제외하며, 공개 조회 상세와 저장된 Tool 원문은 변경하지 않는다. 실제 표시 가능한 출처가 없으면 기존 제한 근거 경로를 유지한다. 모델/본문 검증/출처 결합/실패 대체는 한 번 구성한 동일 근거와 출처를 사용한다. 모델 전용 투영의 `content`에서 원본 제한 근거에도 존재하는 완전한 인라인 옵션 명령 또는 명확한 경계가 있는 옵션 명령을 중복 제거하여 최대 12개 `command_examples`로 제공한다. URL 정제, 생략 경계, 기존 답변 검증을 통과한 복사 힌트만 포함하고 근거와 힌트 합산 UTF-8 JSON 6,144 bytes를 초과하지 않는다. 힌트는 불완전할 수 있으며 실행 권한 또는 새로운 검증 예외가 아니다. 명령어 근거 거절 시 기존 `MODEL_ANSWER_COMMAND_UNGROUNDED`를 유지하고 로그에 형식/경계, 명령어 형태/길이, 근거 부재, 옵션 연속 경계의 고정 분류별 개수만 요청 ID와 함께 기록한다. 모델 원문과 명령어/근거/비밀은 기록하지 않는다. 기존 보안 검증, V2 캐시 재사용, 모델 호출 1회, 자동 재시도 없음, API/DB/권한/Tool 호출 계약을 유지하고 신규 정책 식별자는 `MCP-ANS-08A`이다.
- MCP-ANS-08B: 실제 렌더링 URL 기반 참고 출처 선별과 모델의 추가 조회 근거 보존을 구분한다. 렌더링된 URL 행을 먼저 유지하고 원본 제한 행의 완전 동일 중복만 제거한다. 혼합 출처에서 안전한 제목이 렌더링된 행과 정확히 같고 질문의 독립 검색어가 2개 이상 일치하며 동일 제목의 확인된 URL이 하나인 경우에 한해, URL 선언 필드가 없는 제한 행의 제목·content만 최대 2개 추가할 수 있다. 제목은 관련성 신호이며 URL 동일성 증명이 아니다. 원본 및 URL 정제 근거의 동일 content에 존재하고 기존 출력 검증을 통과하는 신규 완전 명령어가 실제 복사 힌트에 추가되는 경우만 허용한다. 기존 힌트와 참고 출처를 밀어내지 않으며 다른 유효/무효 URL 필드가 있는 행을 보충 경로로 우회하지 않는다. 모델 전용 JSON unlinked_document_rows는 이러한 1-based 행 위치를 표시하고, 서버가 참고 출처에 귀속하지 않는 근거임을 고정 안내한다. 주소를 추정·복원·연결하지 않으며 공개 조회 상세/원문 및 실제 표시 가능 URL 목록은 변경하지 않는다. 안전한 출처가 전혀 없는 경우 기존 경로 유지. 완전한 단일/이중 백틱 코드 및 균형 잡힌 독립 코드 펜스의 완전 명령 행, 명확한 일반 문장 내 명령 명명 경계에서만 복사 힌트를 추출하고, 애매한 인수·연속 옵션·부분 코드·생략 구간 결합·링크 합성을 거절한다. 모델 출력은 종전과 동일한 단일 인라인 코드 및 근거/링크/모순 검증을 사전 적용한다(코드 펜스 입력 허용은 출력 검증 예외가 아님). 출처 안내 포함 섹션 850자, 근거·명령 힌트·미연결 행 위치 합산 UTF-8 JSON 6,144 bytes, 힌트 12개 제한과 기존 V2 캐시, 소유권, 모델 호출 1회, 자동 재시도 없음, API/DB/권한/Tool 호출 계약을 유지한다. 신규 정책 식별자는 `MCP-ANS-08B`이다. REL-11A-R1 저장 문서 재검증 및 운영 실연동은 별도 승인 단계에서 수행한다.
- MCP-ANS-08C: 문서 검색의 기존 검증된 복사 힌트에만 해당 답변 요청 내 순서대로 `cmd_01`~`cmd_12` 참조 ID를 부여하여 모델 전용 `command_examples`를 ID → 정확한 명령 문자열 객체로 전달한다. 실제 객체 직렬화(키 포함)를 기존 근거·미연결 행 위치 합산 6,144 UTF-8 JSON bytes 및 12개 제한에 포함한다. 근거를 밀어내거나 검증되지 않은 명령을 추가하지 않는다. 모델 응답은 기존 단일 `answer` 문자열 계약을 유지하며, 옵션 명령이 필요한 위치에는 `[[cmd_01]]` 형태의 등록 참조를 독립된 줄에만 사용한다(백틱, 목록 접두어, 추가 인수 없이). Backend가 동일 요청 카탈로그의 정확한 문자열을 단일 인라인 코드로 렌더링한다. 등록되지 않은 ID, 잘못된/위조된/잔류 참조, 12회 초과 참조, 코드 구간 내 참조, 직접 작성된 옵션 명령 또는 독립 옵션 연장(기존의 보수적 어휘 검출 범위)은 실패 처리한다. 사용할 참조가 없으면 근거가 있는 일반 설명만 생성하도록 유도한다. 이 방식은 임의 셸 문법의 완전한 분석 또는 실행 권한 검증이 아니다. 원래 답변 길이와 모델 JSON 형식 제한을 유지하고 렌더링 결과 전체에 기존 링크·근거·출처 모순·마스킹·제어문자·본문/결합 길이 검증을 동일하게 적용한다. 참조 오류는 기존 `MODEL_ANSWER_COMMAND_UNGROUNDED` 대체 경로 및 값 없는 고정 분류 로그로 구분하며 원문/ID/근거/비밀을 기록하지 않는다. 기존 참고 출처 선별, URL 미확인 행 고지, V2 캐시 재사용, 소유권, 단일 모델 호출, 자동 재시도 없음 및 공개 API/DB/권한/Tool 호출 계약 유지. 신규 정책 식별자는 `MCP-ANS-08C`이다. REL-11D-R1에서 복구한 세 명령 및 두 거절 유형의 회귀는 합성 근거로 검증하며 실제 운영 인수는 별도 승인 단계이다.
- MCP-ANS-08D: 문서 검색의 모델 응답 계약을 정확히 하나의 `blocks` 배열로 분리한다. 각 요소는 설명 `{"type":"text","text":"..."}` 또는 명령 선택 `{"type":"command_ref","id":"cmd_01"}` (해당 요청에 등록된 ID만) 중 하나이다. 배열 순서대로 Backend가 설명과 정확한 명령 문자열을 독립 줄의 인라인 코드로 결정적으로 렌더링한다. 기존 모델용 단일 `answer` 문자열 계약은 비문서 검색에만 유지하며 문서 검색에서는 거절한다. 빈 배열, 빈 설명, 미등록 유형·필드·ID, 잘못된 타입, 48개 블록/12회 참조 초과, 모델 작성 백틱·펜스·참조 마커 및 직접 옵션 명령을 실패 폐쇄 처리한다. 등록 ID의 공백·대소문자·Unicode 변형을 보정하지 않는다. 합성 전 1,500자 및 기존 렌더링 후 본문/결합 길이 검증, 모든 기존 링크·근거·출처 모순·마스킹·제어문자 검증 및 고정 분류 로그를 유지한다. 근거 추출/선별·참조 카탈로그·출처 고지·V2 캐시·공개 API/DB 계약·단일 모델 호출을 변경하지 않는다. REL-12D-R1의 CODE_CONTEXT 원인에 대한 구조적 개선이며 실제 거절 모델 원문은 재생하지 않는다. 정책 식별자는 `MCP-ANS-08D`이다.
- MCP-ANS-08E (오프라인 준비, 운영 활성화 HOLD): 기존 문서 검색 `blocks` 계약 및 원래 순서·근거·카탈로그·결정적 렌더링을 유지한다. 서버가 해당 요청의 기존 command_examples ID만으로 strict JSON Schema를 생성한다. 닫힌 object와 1~48개 array, 판별자가 배타적인 oneOf, 실제 ID enum을 사용하며 등록 ID가 없으면 text 블록만 허용한다. 설명에는 백틱·틸드 및 해당 전각 문자를 금지하는 단순 pattern을 적용한다(길이와 결합하지 않음). uniqueItems, 임의 스키마 입력, 빈 enum, $ref/unknown keyword는 사용하지 않는다. 총 본문 1,500자, 12회 참조, 공백/Unicode/옵션 명령/링크/출처 모순/마스킹 및 근거 검증은 기존 렌더러에 남기며 Schema 적합성을 답변의 사실성 또는 실행 권한 증명으로 해석하지 않는다. 서버 전용 인터페이스는 인증 및 정확한 HTTPS ModelOps Gateway /v1/chat/completions 경로를 유지하고, Schema 경로의 profile parameter override를 거절하며 명시적 enable_thinking=false, temperature=0, max_tokens=1024를 사용한다. 운영 8,192토큰 입력+출력 한도와 Gateway 토큰 검사 정책은 변경하지 않으며 로컬 문자 수를 실제 토큰 수로 간주하거나 별도 tokenize 호출을 추가하지 않는다. Schema 응답의 finish_reason은 stop만 허용하고, 독립 JSON Schema 검증·중복 JSON 키/비JSON 상수 검증 후 기존 응답 검증을 수행한다. 별도 reasoning 필드는 노출하지 않고 구조화 경로에서 content 내 think 접두어는 허용하지 않는다. 오류는 기존 결정적 fallback이며 자동 재호출/JSON Object 전환 호출 및 실패 메시지 저장을 하지 않는다. 신규 경로는 내부 명시적 provider/HTTP 주입 및 두 경계 opt-in이 모두 필요하고 API/환경/Profile로 활성화되지 않는다. 실제 운영 route trust는 ModelOps 별도 검증·승인 의존성이므로 이 변경은 route 허용/운영 활성화가 아니다. 기존 JSON Object 경로 및 V2 캐시·소유권·공개 API/DB/Tool 호출 계약은 유지하며 기존 경로 저장 정책 식별자는 MCP-ANS-08D, 명시적 Schema 경로 성공만 MCP-ANS-08E이다. STRUCT-01이 금지하는 우회 생성 필드는 profile parameters에서도 거절한다. ModelOps STRUCT-01 (022f0561) 및 동일 이미지 STRUCT-02 CPU 검증을 근거로 제한 subset만 사용하며, 정확한 MCPFlow Schema의 실서빙 제한 생성·토큰 패리티·reasoning 분리는 미입증이다.
- 각 planning 단계는 명시적 1회 호출이며 상태/CAS 충돌은 409로 거절한다. 클라이언트는 모호한 네트워크 실패에 자동 재시도하지 않는다.

### 11.2 READY Response

```json
{
  "id": "...",
  "status": "READY",
  "selection_summary": {
    "selected_tools": [
      {
        "tool_id": "...",
        "tool_version_id": "...",
        "display_name": "Send Mail",
        "confidence": 0.91
      }
    ]
  },
  "plan_summary": {
    "schema_version": "1.0",
    "step_count": 2,
    "requires_confirmation": false
  },
  "can_execute": true
}
```

Client가 수정한 Plan JSON을 실행 입력으로 다시 보내지 않는다. 서버에 저장된 validated plan snapshot을 사용한다.

### 11.3 Clarification Response

```http
POST /api/v1/agent-requests/{request_id}/clarifications/{clarification_id}/responses
```

Session 인증이 필요하며 unsafe POST이므로 CSRF가 필요하다.

AgentRequest `requester_id`와 동일한 authenticated principal만 응답할 수 있다. 다르면 `403 FORBIDDEN`이며 Clarification 존재 여부를 불필요하게 노출하지 않는다.

Missing parameter 예:

```json
{
  "response_payload": {
    "location": "서울"
  }
}
```

Confirmation 예:

```json
{
  "response_payload": {
    "confirmed": true
  }
}
```

응답 예:

```json
{
  "agent_request_id": "...",
  "clarification_id": "...",
  "clarification_status": "ANSWERED",
  "agent_request_status": "RETRIEVING"
}
```

`POST /agent-requests/{request_id}/confirmations` convenience endpoint는 별도 범위다. 이번 foundation의 canonical path는 clarifications responses다.

### 11.4 Execution 생성 (AgentRequest foundation)

```http
POST /api/v1/agent-requests/{request_id}/executions
```

Session 인증이 필요하며 unsafe POST이므로 CSRF가 필요하다.

Required headers:

```http
Idempotency-Key: <client-generated-key>
X-CSRF-Token: <csrf-token>
```

Request body는 없다. Client는 Plan JSON을 다시 제출하지 않는다. 서버가 READY AgentRequest의 latest READY `PlanValidationRun` → exact `PlanGenerationRun` → current preflight로 immutable `plan_snapshot`을 materialize한다.

성공 응답 `201 Created` 예:

```json
{
  "id": "...",
  "status": "CREATED",
  "source_type": "AGENT_REQUEST",
  "trigger_type": "USER",
  "agent_request_id": "...",
  "agent_version_id": "...",
  "plan_hash": "...",
  "requested_at": "2026-09-15T00:00:00Z",
  "step_count": 1
}
```

Idempotency (`operation_scope = AGENT_REQUEST_EXECUTION_CREATE_V1`):

```text
동일 Idempotency-Key + 동일 request hash
→ 기존 Execution 반환 (201, replay)

동일 Idempotency-Key + 다른 request hash
→ 409 IDEMPOTENCY_KEY_REUSED

preflight 실패
→ Idempotency-Key를 소비하지 않음
```

`request_hash`는 `{agent_request_id, source_type=AGENT_REQUEST, trigger_type=USER}`의 canonical JSON SHA-256이다.

AgentRequest `requester_id`와 동일한 authenticated principal만 생성할 수 있다. AgentRequest가 `READY`가 아니거나 preflight가 실패하면 Execution을 만들지 않는다.

---

## 12. Workflow API

```text
GET   /workflows
POST  /workflows
GET   /workflows/{workflow_id}
GET   /workflows/{workflow_id}/execution-authorization
PATCH /workflows/{workflow_id}
GET   /workflows/{workflow_id}/versions
POST  /workflows/{workflow_id}/versions
GET   /workflows/{workflow_id}/versions/{version_id}
PUT   /workflows/{workflow_id}/versions/{version_id}/plan
POST  /workflows/{workflow_id}/versions/{version_id}/validate
POST  /workflows/{workflow_id}/versions/{version_id}/publish
POST  /workflows/{workflow_id}/versions/{version_id}/deprecate
POST  /workflows/{workflow_id}/versions/{version_id}/executions
GET   /workflows/{workflow_id}/impact
```

`GET .../execution-authorization` is a read-only UX preflight for the **current**
Session principal only (`CurrentPrincipalDep`). Any client-supplied `user_id`
(query/body/header) is ignored; authorization is always fixed to the current
principal. Other users' authorization cannot be queried. It reuses Workflow
lookup + `AuthorizationResolver.authorize_resource` for `workflow.execute` +
exact `WORKFLOW` ResourceGrant (direct or role-inherited). Response is
`AuthorizationDecision` (`allowed`, `reason_code`). It does not create
Executions, mutate grants/policies, expose other users' grants, or change
execution-creation authorization. Missing Workflow → 404; unauthenticated →
existing Session auth failure.

`PUT .../plan`은 `DRAFT` Version에서만 허용한다. Incomplete DRAFT Plan objects may be
saved; save resets `validation_status=INVALID`, clears `validation_report`, and clears
`workflow_version_tool_refs`.

`POST .../validate` is the authoritative DRAFT validation action (static Plan + pinned
ToolVersion availability + `ToolVersion.input_schema.required` vs TOOL `config.bindings`
presence + ApprovalPolicy dependency checks). Missing required Binding keys emit
`PLAN_BINDING_INVALID` with `step_id`, `details.missing_field`, and
`details.reason=required_binding_missing`. Schema inconsistency
(`required` key absent from declared `properties`) uses
`reason=required_not_in_properties`. Omitted `properties` / absent `required` remain
compatible with Tool schema normalize rules (`{"type":"object"}` is VALID). Optional
schema properties are not forced. Binding kinds already allowed by Execution Plan v1
(`LITERAL` / `PLAN_INPUT` / `STEP_OUTPUT` / …) remain valid when present. It does not
create Execution, call MCP/LLM, or resolve Secrets.

`POST .../publish` requires a fresh VALID report matching `content_hash` and rechecks
stale dependencies (including required Tool Bindings) before flipping
`current_version_id`. Stale VALID evidence cannot bypass a failing recheck. Published
versions are immutable.
Logical Workflow ACTIVE/INACTIVE remains a separate PATCH on the Workflow resource.

`POST .../executions` creates a durable `WORKFLOW_VERSION` Execution for the exact
route pair (`workflow_id`, `version_id`) when:

```text
Workflow.status == ACTIVE
Workflow.current_version_id == version_id
WorkflowVersion.status == PUBLISHED
WorkflowVersion.validation_status == VALID
```

Authorization requires current `workflow.execute` + `WORKFLOW` ResourceGrant, plus
per-TOOL `mcp.tool.execute` + `MCP_TOOL` ResourceGrant at creation and again at
Attempt / final pre-send. Creation is strict (`PUBLISHED` +
`current_version_id`); already-created Executions remain pinned to their
`workflow_version_id` even if that version later becomes `DEPRECATED`. Plan
inputs (`ExecutionPlanV1.inputs`) are the runtime input authority
(`secret=true` requires exact `SECRET_REF`). Idempotency scope is
`WORKFLOW_VERSION_EXECUTION_CREATE_V1`. Response schema is
`WorkflowExecutionCreateResult` (no `input_snapshot` / policy evidence).

`GET .../impact` remains a future slice.

Canonical Version status:

```text
DRAFT PUBLISHED DEPRECATED
```

Plan은 `04`의 Execution Plan v1을 사용한다. 지원 Step Type은 다음뿐이다.

```text
TOOL CONDITION JOIN APPROVAL LOOP
```

일반 authoring `USER_INPUT` Step은 v1에서 제공하지 않는다.

---

## 13. Approval Policy / Approval API

### Approval Policy

```text
GET   /approval-policies
POST  /approval-policies
GET   /approval-policies/{policy_id}
PATCH /approval-policies/{policy_id}
POST  /approval-policies/{policy_id}/activate
POST  /approval-policies/{policy_id}/deactivate
```

Admin API (current implementation):

- Session + CSRF (unsafe) + `CurrentPrincipalDep`
- 권한은 `approval.policy.manage` (ACTIVE user). `approval.decide`로 게이트하지 않음
- `POST` 생성: `code` 필수·고유, 기본 `status=ACTIVE`
- `decision_mode` ∈ `ANY|ALL|QUORUM`; `ANY`는 `required_approvals=1` 고정
- `approver_scope`: `null` / `{}` / `{"role_codes":[...]}` only; role_codes는 기존 Role에 존재해야 함
- `PATCH`: If-Match 또는 body.`lock_version` 필수; `code`/`status`는 PATCH로 변경 불가
- `deactivate`: ToolPolicy(`requires_approval`+동일 policy), PENDING ApprovalRequest, 또는 DRAFT/PUBLISHED WorkflowVersion APPROVAL Step 참조 시 409. DEPRECATED WorkflowVersion(과거 이력)은 차단하지 않음
- activate/deactivate는 idempotent (이미 목표 status면 그대로 반환)
- ApprovalRequest / Workflow / ToolPolicy mutation API는 본 슬라이스 범위 밖
- `approval.policy.manage`는 ADMIN Role에만 자동 부여(Role이 이미 있을 때); 전체 사용자 자동 부여 금지

Policy 예:

```json
{
  "code": "external-transfer",
  "name": "외부 전송 승인",
  "decision_mode": "ANY",
  "required_approvals": 1,
  "approver_scope": {"role_codes": ["APPROVER"]},
  "default_expiry_seconds": 3600,
  "allow_self_approval": false,
  "reject_comment_required": true
}
```

### Approval Request

```text
GET  /approvals
GET  /approvals/{approval_id}
POST /approvals/{approval_id}/decisions
```

Approval status:

```text
PENDING APPROVED REJECTED EXPIRED CANCELLED
```

Decision:

```json
{
  "decision": "APPROVE",
  "comment": "확인 완료"
}
```

`GET /approvals` / `GET /approvals/{approval_id}` (query / pending inbox foundation):

- Session + `CurrentPrincipalDep`; 권한은 현재 DB `approval.decide` (별도 `approval.read` 없음). 부족/비활성 → 403 `AUTH_FORBIDDEN`
- 기본 `status=PENDING` inbox: actionable만 (미만료, 현재 role scope + snapshotted self 규칙, actor 미투표). 권한 필터는 count/OFFSET 이전
- filters: `status`, `execution_id`, `requested_by`, `page`, `page_size`, `sort` (`requested_at`/`-requested_at`/`expires_at`/`-expires_at`, default `expires_at` ASC)
- list item: id/status/execution_id/step_execution_id/requested_by/decision_mode/required_approvals/requested_at/expires_at/resolved_at/approve_count/reject_count/`can_decide`
- detail: list fields + `safe_context` + `decisions` (decided_at ASC, id ASC). `safe_context`는 stored snapshot 무결성 검증 후 명시 projection; SECRET_REF는 `{kind, masked:true}`만. raw context_snapshot/context_hash/secret_id/approval_scope 비노출
- 존재하지만 현재 actor 비적격 detail → 404 `NOT_FOUND` (IDOR에 403 미사용)
- GET은 ApprovalRequest/Decision/Execution/Outbox를 변경하지 않음 (만료 sweep 소유권은 expiry service)

`POST /approvals/{approval_id}/decisions` (현재 구현):

- Session + CSRF + `CurrentPrincipalDep`
- body: `decision` (`APPROVE`|`REJECT`), optional `comment` (client는 `context_hash`를 제출하지 않음)
- 201 only when a decision row is persisted
- response (safe subset): `decision_id`, `approval_request_id`, `approval_status`, `execution_id`, `step_execution_id`, `execution_status`, `step_status`, `decision`, `decided_by`, `decided_at`, `resume_enqueued`
- APPROVED → `resume_enqueued=true`이며 Execution/Step은 `WAITING_APPROVAL` 유지(API가 RUNNING으로 올리지 않음)
- 권한/scope/self/comment/expiry/context 실패 → 403/409/422, decision row 없음
- 동일 actor 재투표 → 409 `RESOURCE_CONFLICT`

승인 거절/만료를 Execution status `REJECTED/EXPIRED`로 반환하지 않는다. ToolPolicy foundation에서 REJECT/EXPIRED는 Execution/Step `FAILED`로 종료한다.

---

## 14. Execution API

```text
GET  /executions                              # PR #58 — own vs execution.read
POST /executions                              # not used; create via Agent/Workflow/Schedule
GET  /executions/{execution_id}               # PR #58 safe detail
GET  /executions/{execution_id}/steps         # PR #58
GET  /executions/{execution_id}/steps/{step_execution_id}  # PR #58 + attempts/tool_calls
GET  /executions/{execution_id}/events        # SSE — durable execution_events (PR #63)
GET  /executions/{execution_id}/event-history # deferred
POST /executions/{execution_id}/cancel
POST /executions/{execution_id}/retry         # deferred
GET  /executions/{execution_id}/artifacts     # deferred
GET  /executions/{execution_id}/metrics       # deferred
```

Agent Run 화면에서는 검증 완료된 `READY` 요청을 사용자가 명시적으로 확인한 뒤
`POST /agent-requests/{request_id}/executions`를 호출한다. 생성 응답은
`CREATED`이며 실제 Worker 완료를 의미하지 않는다. 진행 상태·Step·결과는 기존
Execution 상세 조회와 SSE(실패 시 polling)로 확인한다. 모호한 네트워크 실패 시
생성을 자동 재호출하지 않고 이력 조회로 영속 상태부터 확인한다.

`GET /api/v1/executions`는 선택적 UUID 필터 `agent_request_id`를 지원한다.
해당 요청의 Execution을 F5 이후에도 복원하기 위한 필터이며, 기존 자기 이력
또는 `execution.read` 권한 범위는 동일하게 적용된다.

### 14.1 Execution Source

```text
AGENT_REQUEST
WORKFLOW_VERSION
SCHEDULE_OCCURRENCE
MANUAL_TOOL_TEST
FACTORY_TEST
```

예:

```json
{
  "source_type": "WORKFLOW_VERSION",
  "source_id": "...",
  "inputs": {
    "report_date": "2026-09-02"
  },
  "timezone": "Asia/Seoul"
}
```

Retry는 `source_type=RETRY`를 만들지 않고 새 Execution의 `parent_execution_id`와 `trigger_type=RETRY`로 관리한다.

### 14.2 Execution Status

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

`PLANNING`, `WAITING_CONFIRMATION`은 AgentRequest 상태다.

`PARTIAL`, `REJECTED`, `EXPIRED`는 Execution canonical status가 아니다.

### 14.3 Step Status

```text
PENDING
READY
RUNNING
WAITING_INPUT
WAITING_APPROVAL
SUCCEEDED
FAILED
SKIPPED
TIMED_OUT
CANCELLED
UNKNOWN_OUTCOME
```

### 14.4 Cancel

```http
POST /api/v1/executions/{id}/cancel
```

Request (`ExecutionCancelRequest`):

```json
{"reason":"사용자 요청"}
```

`reason`은 optional string | null, max 500. 공백은 null로 normalize.

Response (`ExecutionCancelResult`):

```json
{
  "id": "...",
  "status": "CANCELLED",
  "cancel_requested_at": "2026-10-02T06:00:00Z",
  "finished_at": "2026-10-02T06:00:00Z"
}
```

권한: `User ACTIVE` + `execution.cancel` + `execution.requester_id == actor`. 타 requester는 `404 NOT_FOUND`. lease/worker 필드는 노출하지 않는다. 이미 inactive인 session은 Cookie Session 검증이 `401 AUTH_SESSION_INVALID`를 반환할 수 있으며, 서비스 계층 ACTIVE 검사는 403이다 session 무효화를 약화하지 않는다.

응답 직후 `CANCELLED`를 가정하지 않는다. STARTED ToolCall이 있으면 `CANCEL_REQUESTED`가 될 수 있고, in-flight 원격 호출 정산 후 `CANCELLED`로 전환된다. 이미 `CANCELLED`/`CANCEL_REQUESTED`면 idempotent. 비취소 terminal이면 `409 RESOURCE_CONFLICT`.

### 14.5 Retry

서버가 다음을 판단한다.

- 새 Attempt
- 안전한 지점 재개
- `parent_execution_id`가 있는 새 Execution
- `UNKNOWN_OUTCOME`이므로 수동 확인 필요

Client가 idempotency/risk 정책을 강제 우회하지 않는다.

---

## 15. MRTR Input API

Current MCP `resultType=input_required` 또는 Legacy adapter의 사용자입력을 동일 API로 노출한다.

```text
GET  /executions/{execution_id}/input-requests
GET  /executions/{execution_id}/input-requests/{input_request_id}
POST /executions/{execution_id}/input-requests/{input_request_id}/responses
POST /executions/{execution_id}/input-requests/{input_request_id}/reject
```

조회 예:

```json
{
  "id": "...",
  "status": "OPEN",
  "source": "MCP_MRTR",
  "step_execution_id": "...",
  "round_no": 1,
  "input_requests": {
    "confirm": {
      "type": "elicitation",
      "message": "3건을 삭제하시겠습니까?",
      "schema": {"type": "boolean"}
    }
  },
  "expires_at": "..."
}
```

응답:

```json
{
  "responses": {
    "confirm": true
  }
}
```

`requestState`는 Server 내부 opaque resume token이므로 일반 UI가 수정할 수 없고 API 응답에서도 불필요하게 노출하지 않는다.

---

## 16. SSE Execution Event API

```http
GET /api/v1/executions/{execution_id}/events
Accept: text/event-stream
Last-Event-ID: 10293
```

`Last-Event-ID`는 durable bigint `execution_events.id` cursor이다 (UUID `event_id`가 아님).
Absent → `0`부터 replay. Negative/malformed → `422 VALIDATION_ERROR`. Query는
`execution_id` scope + `id > cursor` + `id ASC` bounded batch.

Wire:

```text
id: <execution_events.id>
event: <event_type>
data: <compact JSON envelope>
```

Envelope (visibility 미노출): `event_id`, `execution_id`, `step_execution_id`,
`event_type`, `payload`, `payload_version`, `occurred_at`. Lifecycle payload는
최소 status 정보만 (plan/input/policy snapshot, resolved_input, raw errors,
ToolCall meta/content, MRTR `requestState`, secrets, Approval context/comment 금지).

Auth (PR #58 history와 동일):

- ordinary ACTIVE owner → 자기 Execution의 **USER** events만
- foreign Execution → `404 NOT_FOUND`
- ACTIVE + `execution.read` → USER + OPERATOR
- **INTERNAL**은 외부 SSE에 절대 미노출
- long-lived stream은 poll cycle마다 ACTIVE / visibility를 재확인

표준 event catalog:

```text
execution.created
execution.queued
execution.started
execution.waiting_input
execution.waiting_approval
execution.cancel_requested
execution.succeeded
execution.partially_succeeded
execution.failed
execution.cancelled
execution.timed_out
execution.step.ready
execution.step.started
execution.step.progress
execution.step.waiting_input
execution.step.waiting_approval
execution.step.retrying
execution.step.succeeded
execution.step.failed
execution.step.skipped
approval.requested
approval.decided
artifact.created
```

PR #63 backend producers: lifecycle Execution/Step/Approval 위 목록 중
`execution.step.progress`, `execution.step.retrying`, `artifact.created`는 deferred.
Step `TIMED_OUT` / `CANCELLED` / `UNKNOWN_OUTCOME`용 신규 event type은 발명하지 않음.

PostgreSQL durable `execution_events`를 기준으로 누락 event를 재전송한다. SSE 불가 시
frontend polling fallback은 deferred.

---

## 17. Schedule API

**Runtime slice:** 모든 route는 Session 인증 + `schedule.manage` + owner isolation(타 owner 404). `POST /trigger`는 Idempotency-Key 필수. Scheduler는 dedicated PostgreSQL polling process(`python -m app.entrypoints.scheduler`)이며 Celery Beat를 사용하지 않는다.

```text
GET   /schedules
POST  /schedules
GET   /schedules/{schedule_id}
PATCH /schedules/{schedule_id}          (If-Match 또는 body.lock_version 필수)
POST  /schedules/{schedule_id}/activate
POST  /schedules/{schedule_id}/pause
POST  /schedules/{schedule_id}/resume
POST  /schedules/{schedule_id}/trigger  (Idempotency-Key 필수)
GET   /schedules/{schedule_id}/occurrences
```

Manual trigger: `source_type=SCHEDULE_OCCURRENCE`, `trigger_type=USER`.
Automatic fire: `source_type=SCHEDULE_OCCURRENCE`, `trigger_type=SCHEDULE`.

AGENT_VERSION Schedule (ONCE/CRON/INTERVAL):
- Create/activate requires valid `schedule_type` and `inputs.request_text` (non-empty, ≤4000).
- Automatic due fire enqueues durable Outbox `AGENT_SCHEDULE_PLAN` (no LLM under Schedule lock), then AgentRequest pipeline → safe auto Execution.
- Manual `POST /trigger` remains fail-closed for AGENT_VERSION.
- Each recurring occurrence has its own unique Outbox/AgentRequest/Execution lineage; in-progress Agent planning participates in overlap decisions.

`POST` 생성 기본값: `status=PAUSED`, `next_run_at=null`, `overlap_policy=SKIP`, `misfire_policy=SKIP`, `max_catch_up=1`.

Response `target_id`는 XOR FK(`agent_version_id` | `workflow_version_id`)의 단일 UUID projection.

Expression API contract는 FNC-SCH-001과 동일(CRON 5-field numeric grammar / ONCE local / INTERVAL ISO subset).

생성 예:

```json
{
  "name": "매일 보고서 생성",
  "target_type": "WORKFLOW_VERSION",
  "target_id": "...",
  "schedule_type": "CRON",
  "schedule_expression": "0 9 * * 1-5",
  "timezone": "Asia/Seoul",
  "inputs": {"department":"RND"},
  "overlap_policy": "SKIP",
  "misfire_policy": "RUN_ONCE"
}
```

Target:

```text
AGENT_VERSION WORKFLOW_VERSION
```

Overlap:

```text
ALLOW SKIP QUEUE REPLACE
```

Misfire:

```text
SKIP RUN_ONCE CATCH_UP_LIMITED
```

---

## 18. Operations / Audit / Artifact

### Operation

```text
GET /ops/dashboard/summary
GET /ops/execution-stats
GET /ops/tool-stats          # deferred
GET /ops/agent-stats         # deferred
GET /ops/system-health
```

#### PR #58 Execution history + Ops read APIs

```text
GET /executions
GET /executions/{execution_id}
GET /executions/{execution_id}/steps
GET /executions/{execution_id}/steps/{step_execution_id}

GET /ops/dashboard/summary
GET /ops/execution-stats
GET /ops/system-health
```

Authorization:

- Own history (no `execution.read`): `requester_id == actor` only; cross-user → 404.
  Foreign `requester_id` filter → 403 `AUTH_FORBIDDEN`.
- Global Operator: ACTIVE + `execution.read` for list/detail across all Executions
  and all `/ops/*` endpoints. Aggregate MCP/Approval/Schedule counts do **not**
  grant `mcp.*.read` / `schedule.manage` / `approval.decide`.

`GET /executions` query: `page`, `page_size` (max 100), `status` (comma-separated
canonical), `source_type`, `trigger_type`, `requester_id`, `agent_version_id`,
`workflow_version_id`, `schedule_occurrence_id`, `parent_execution_id`,
`tool_version_id` (EXISTS on Steps), `error_code`, `from`/`to` (timezone-aware;
`from < to` when both set; inclusive/exclusive), `q` (≤128 literal substring;
`%`/`_`/`\` escaped for ILIKE; id/trace_id/error_code), `sort` allowlist
(`±requested_at|started_at|finished_at|status`, default `-requested_at`) with
`NULLS LAST` on nullable `started_at`/`finished_at` + `id DESC` tie-break.

`GET /ops/dashboard/summary`: metrics use `from`/`to`; `recent_executions` is
the latest global list (not window-scoped).

`GET /ops/system-health`: authenticated DB-backed operational projection
(database / execution queue / scheduler durable state / outbox durable state).
Public readiness remains `GET /health/ready`.

Safe projections omit snapshots, leases, raw error_message, ToolCall meta,
MRTR requestState, SecretRefs, `result_inline`, Tool content/structured_content.
Detail may include existing minimal `result_summary` only — re-review if runtime
semantics change. Optional `error_category` is read-side only.
`GET /executions/{id}/events` SSE backend (PR #63). Retry, artifacts, metrics deferred.
No Audit append on these GETs. No migration in #58 (Alembic head remains `20261006_0024`).

### Audit

```text
GET  /audit/events
GET  /audit/events/{event_id}
POST /audit/exports          # deferred — Job/Object Storage slice; audit.export reserved
```

수정/삭제 Endpoint는 제공하지 않는다.

`GET /audit/events` filters (keyset cursor pagination, `occurred_at DESC, id DESC`):

```text
cursor?, limit (1..100, default 50)
actor_type?, actor_id?
action?, resource_type?, resource_id?
result?
request_id?, trace_id?, execution_id?
from? (inclusive), to? (exclusive) — timezone-aware only
```

List items omit `before_data` / `after_data` / `change_set`. Detail includes those sanitized snapshots plus `source_ip_hash`.

Requires ACTIVE User + `audit.read`. Audit query itself does not produce AuditEvents.

### Artifact

```text
GET /artifacts/{artifact_id}
GET /artifacts/{artifact_id}/content
```

Storage bucket/key/credential을 직접 노출하지 않는다.

---

## 19. External MCP Discovery API

```text
GET  /mcp-discovery/sources
POST /mcp-discovery/searches
GET  /mcp-discovery/searches/{search_id}
GET  /mcp-discovery/candidates/{candidate_id}
POST /mcp-discovery/candidates/{candidate_id}/reviews
POST /mcp-discovery/candidates/{candidate_id}/import
```

### Permissions

| Operation | Permission |
|---|---|
| GET sources / searches / candidates | `mcp.server.read` |
| POST searches / reviews / import | `mcp.server.manage` |

No ResourceGrant on candidates (not yet `MCP_SERVER` resources). Missing → 404;
unauthorized → 403 `AUTH_FORBIDDEN`.

### Search

```text
POST body: { source_id, q (1..128), limit (1..50, default 20) }  # extra=forbid
```

Persists RUNNING search, calls injected provider outside the DB transaction,
then finishes SUCCEEDED (candidates) or FAILED (stable `error_code`, bounded
`error_message`). Provider failure returns the durable FAILED Search resource
(HTTP 200) — not a 500 — when failure evidence was recorded.

Provider routing (PR #71):

- `provider_key=official.mcp.registry` → Official MCP Registry adapter
  (`https://registry.modelcontextprotocol.io`, allowlisted HTTPS only)
- unknown `provider_key` → unavailable / fail-closed
  (`EXTERNAL_DISCOVERY_PROVIDER_UNAVAILABLE`)
- `source.base_url` must not redirect outbound calls to arbitrary hosts

Official Registry search uses `GET /v0.1/servers` with `search`, `version=latest`,
bounded `limit`, and cursor pagination. Redirects fail closed; response size /
timeouts are bounded. Package/local-only records remain discoverable without
fabricated `endpoint_url` (import still fails closed under #70 rules).

### Candidate / review

Candidate responses expose typed safe metadata + effective `review_state`
(`UNREVIEWED` / `APPROVED` / `REJECTED` from latest immutable review).
`IMPORTED` is not a review state; use `imported_mcp_server_id`.

```text
POST review: { decision: APPROVE|REJECT, comment?: max 1000 }  # extra=forbid
```

Re-review appends history; latest decision is authoritative.

### Import

Requires latest review APPROVE. Idempotent: existing `imported_mcp_server_id`
returns `created=false`. Creates `mcp_servers` **DRAFT** only
(`STREAMABLE_HTTP` / `LEGACY_HTTP_SSE`, `auth_type=NONE`, endpoint URL via
existing MCP URL validation). Never auto connection-test / Tool Discovery /
activation. STDIO → 422 `EXTERNAL_DISCOVERY_STDIO_IMPORT_UNSUPPORTED`.

```text
import response: { candidate_id, mcp_server_id, created, server_status: DRAFT }
```

---

## 20. Tool Factory API

### Implemented foundation — durable OpenAPI analysis Jobs

```text
POST /factory/jobs
GET  /factory/jobs
GET  /factory/jobs/{job_id}
GET  /factory/jobs/{job_id}/candidates
POST /factory/jobs/{job_id}/candidates/materialize
GET  /factory/candidates/{candidate_id}
POST /factory/jobs/{job_id}/builds
GET  /factory/jobs/{job_id}/builds
GET  /factory/builds/{build_id}
```

- `POST` multipart field `source` (`.json` / `.yaml` / `.yml`) + required
  `Idempotency-Key` (`FACTORY_OPENAPI_ANALYZE_V1`)
- Auth: Session + CSRF; `mcp.server.manage` to create; `mcp.server.read` to list/detail
- Create path: bounded upload → Object Storage put → durable Job `QUEUED` +
  idempotency + `FACTORY_JOB_DISPATCH` Outbox (same TX); outbox relay enqueues
  `mcpflow.factory.analyze_openapi` (returns before analysis)
- Response exposes safe Job metadata only (never raw OpenAPI source / object keys)
- Detail may include sanitized `analysis` + `analysis_artifact` summary after worker completion
- Analyzer / missing-object / corrupt-object failures → durable Job `FAILED`
  (create itself remains HTTP 201 with `QUEUED`)
- Oversize source → `413 FACTORY_SOURCE_TOO_LARGE` (no Job row)

### Candidate Tools

- `GET /factory/jobs/{job_id}/candidates` — paged **read-only** list of persisted
  Candidate Tools (does not insert/materialize)
- `POST /factory/jobs/{job_id}/candidates/materialize` — durable idempotent
  materialization from the Job's `OPENAPI_ANALYSIS` artifact
  (`mcp.server.manage`; Job must be `SUCCEEDED`; commits)
- `GET /factory/candidates/{candidate_id}` — Candidate Tool detail
- Auth: `mcp.server.read` for GET; `mcp.server.manage` for materialize; ACTIVE user
- Worker also materializes candidates before marking the analysis Job `SUCCEEDED`
- Responses expose sanitized operation contracts + lineage
  (`job_id`, `analysis_artifact_id`, `source_sha256`, `analyzer_version`) only
- Never returns raw OpenAPI source bytes, Object Storage keys, or secrets
- Does **not** create/activate `MCPTool` / `MCPServer`

### Builds (foundation)

- `POST /factory/jobs/{job_id}/builds` — create Build from explicit
  `candidate_ids` (1..`MAX_OPERATIONS`/2000) + required `Idempotency-Key`
  (`FACTORY_BUILD_CREATE_V1`); Job must be `OPENAPI_ANALYZE` + `SUCCEEDED`;
  fails closed on empty/over-limit/duplicate/missing/cross-job candidates or
  wrong `job_type`; stores immutable `candidates_snapshot` + deterministic hashes
- `GET /factory/jobs/{job_id}/builds` — paged Build list for a Job
- `GET /factory/builds/{build_id}` — Build detail with immutable snapshot
- Auth: `mcp.server.manage` create; `mcp.server.read` list/detail; ACTIVE user
- Responses never include raw OpenAPI source, Object Storage keys, or secrets
- Does **not** generate executable code, start sandboxes, or create MCP entities

### Generated Packages (foundation)

- `POST /factory/builds/{build_id}/generate` — create declarative Generated
  Package from Build `candidates_snapshot` + required `Idempotency-Key`
  (`FACTORY_PACKAGE_GENERATE_V1`); revalidates snapshot/build_input hashes
  fail-closed; unique `(build_id, generator_version)`; stores package bytes in
  Object Storage and metadata/hashes in PostgreSQL
- `GET /factory/builds/{build_id}/artifacts` — paged Generated Packages for a Build
- `GET /factory/artifacts/{artifact_id}` — Generated Package detail with tools
- Auth: `mcp.server.manage` generate; `mcp.server.read` list/detail; ACTIVE user
- Responses never include Object Storage keys/credentials, raw OpenAPI, or secrets
- Does **not** exec/import Python, install deps, build Docker images, start MCP,
  or create `MCPTool` / `MCPServer`

### Sandbox Security/Contract TestRuns (foundation)

- `POST /factory/artifacts/{package_id}/tests` — enqueue durable sandbox
  TestRun for a Generated Package + required `Idempotency-Key`
  (`FACTORY_TEST_RUN_CREATE_V1`); same TX creates `QUEUED` TestRun +
  `FACTORY_TEST_RUN_DISPATCH` Outbox; unique
  `(generated_package_id, security_policy_version, contract_policy_version)`
- `GET /factory/artifacts/{package_id}/tests` — paged TestRuns for a package
- `GET /factory/test-runs/{test_run_id}` — TestRun detail with safe projections
  (`status`, optional `result`, `security_result`, `contract_result`,
  `evidence_hash`, safe error fields); never exposes Object Storage keys,
  raw package bytes, or internal lease/worker fencing fields as credentials
- Auth: `mcp.server.manage` create; `mcp.server.read` list/detail; ACTIVE user
- factory-worker runs versioned security (`factory-security-policy-v1`) then
  contract (`factory-contract-policy-v1`) after Object Storage size/hash/lineage
  revalidation; declarative only — no package exec/import/subprocess/deps/
  Docker/network/MCP startup
- Does **not** create `MCPTool` / `MCPServer` (Publish/Import is Review-scoped)

### Reviews (foundation)

- `POST /factory/test-runs/{test_run_id}/review` — create terminal
  `APPROVE`/`REJECT` Review + required `Idempotency-Key`
  (`FACTORY_REVIEW_CREATE_V1`); body `{decision, comment?}`; unique one Review
  per `test_run_id`; same TX with idempotency record
- `GET /factory/reviews/{review_id}` — Review detail
- `GET /factory/test-runs/{test_run_id}/review` — Review for a TestRun
- Auth: `mcp.server.manage` create; `mcp.server.read` detail; ACTIVE user
- Before accept: revalidate TestRun PASS eligibility, evidence_hash,
  security/contract passed flags, TestRun↔Package lineage, Object Storage
  size/hash; fail closed on mismatch
- Responses expose decision, lineage hashes, `test_evidence_hash`,
  `review_evidence_hash`, reviewer/timestamps — never Object Storage keys,
  raw package bytes, or full `review_evidence` secrets

### Publishes (foundation)

- `POST /factory/reviews/{review_id}/publish` — Publish/Import APPROVE Review
  into DRAFT MCP assets + required `Idempotency-Key`
  (`FACTORY_PUBLISH_IMPORT_V1`); unique one Publish per `review_id`; same TX
  with publish row + MCP Server/Tools + idempotency record
- `GET /factory/publishes/{publish_id}` — Publish detail
- `GET /factory/reviews/{review_id}/publish` — Publish for a Review
- Auth: `mcp.server.manage` create; `mcp.server.read` detail; ACTIVE user
- Before accept: revalidate Review `decision=APPROVE` + sealed Review evidence,
  TestRun PASS sealed evidence, Review↔TestRun↔Package lineage, Object Storage
  size/hash, package schema/kind/generator/tool_count; fail closed
- REJECT Review → `FACTORY_PUBLISH_REJECTED_REVIEW` (zero MCP side effects)
- Creates exactly one `MCPServer` (`DRAFT`, `endpoint_url` unset / connection
  deferred) and `tool_count` `MCPTool` rows (`INACTIVE`) with ToolVersion
  declarative descriptors (`operation_key`/`method`/`path`/schemas)
- Responses expose lineage hashes, `mcp_server_id`, `mcp_tool_ids`,
  `publish_evidence_hash` — never Object Storage keys or raw evidence blobs
- Publish itself does **not** Activate / Connection Test / Discovery / package
  execution

### RuntimeBindings (safe declarative adapter foundation)

```text
POST /factory/publishes/{publish_id}/runtime-bindings
GET  /factory/publishes/{publish_id}/runtime-binding
GET  /factory/runtime-bindings/{binding_id}
PATCH /factory/runtime-bindings/{binding_id}
POST /factory/runtime-bindings/{binding_id}/ready
POST /factory/runtime-bindings/{binding_id}/disable
```

- Auth: `mcp.server.manage` mutate; `mcp.server.read` detail; ACTIVE user
- Create validates FactoryPublish + APPROVE Review + GeneratedPackage bytes
  SHA-256 + MCP Server lineage + non-empty `mcp_tool_ids` (server-derived;
  client lineage fields are not accepted)
- Unique one RuntimeBinding per `publish_id` / `mcp_server_id`
  (`FACTORY_RUNTIME_ALREADY_EXISTS`)
- PATCH configures explicit `base_url` (SSRF-validated; OpenAPI servers inference
  forbidden), optional canonical `auth_type` + `auth_secret_id` Secret reference,
  and bounded timeouts/response size; READY→DRAFT on config change
- `POST .../ready` requires valid lineage + `base_url` + loadable reviewed
  contracts; response may include `mcp_endpoint_url` only when status is READY
- Endpoint form (shared `factory-runtime` service):
  `{FACTORY_RUNTIME_PUBLIC_BASE_URL}/factory-runtime/{binding_id}/mcp`
- MCP Server `endpoint_url` provisioning still uses canonical
  `PATCH /mcp/servers/{server_id}` (Issue #97 fingerprint lifecycle); RuntimeBinding
  READY alone does **not** Connection Test / Discovery / Activate
- Responses never expose raw secrets, package bytes, or Object Storage keys
- Factory Runtime `tools/list.outputSchema` describes its MCP
  `tools/call.structuredContent` envelope
  (`ok`, `http_status`, `latency_ms`, `protocol_version`, optional
  `body`/`body_text`, error diagnostics). When a reviewed OpenAPI response
  schema exists, it is nested under `body` in the advertised envelope.
  `ToolVersion.output_schema` continues to store the reviewed HTTP body
  schema for Factory-specific result validation, not the envelope.

### Factory connection configuration + Connection Test + Discovery (reuses MCP Server API)

Factory-imported DRAFT servers continue on the canonical MCP Server routes
(no Factory-only transport model):

```text
PATCH /mcp/servers/{server_id}
POST  /mcp/servers/{server_id}/connection-tests
POST  /mcp/servers/{server_id}/discoveries
POST  /mcp/servers/{server_id}/activate
```

- Configure real `endpoint_url` (and optional canonical `auth_type` /
  `auth_secret_id`) with existing optimistic locking (`If-Match` /
  `lock_version`)
- Valid endpoint persist clears effective `connection_deferred` in
  `transport_config` while preserving Factory lineage metadata
- Deferred / missing endpoint → Connection Test `RESOURCE_CONFLICT`
- Connection Test writes `MCPServerCheck` +
  `connection_test_verified_fingerprint`
- Factory Discovery requires that Connection Test fingerprint for the current
  config; response may include `factory_diff`
  (`MATCHED` / `MISSING_EXPECTED` / `UNEXPECTED_REMOTE` / `CONTRACT_CHANGED`)
- Preview: no Tool mutation and no
  `connection_discovery_verified_fingerprint` write; Apply: fail closed unless
  plan `CLEAN`; CLEAN apply reconciles MATCHED only (Tools stay `INACTIVE`)
  then stores `connection_discovery_verified_fingerprint`; mismatch apply →
  `FACTORY_DISCOVERY_RECONCILE_FAILED` with zero partial mutation (mismatch /
  ambiguity clears discovery fingerprint)
- Factory Activate requires Connection Test + Discovery fingerprints matching
  current connection config + latest Check `SUCCEEDED` (CLEAN preview alone
  does not satisfy Discovery evidence)
- Factory Discovery compares the reviewed HTTP schema against the derived
  wire-envelope schema; CLEAN Apply retains the reviewed HTTP body schema in
  ToolVersion (even when a new remote descriptor version is recorded).
- Non-Factory MCP Server routes keep prior semantics

### Aspirational (not implemented by this slice)

```text
GET  /factory/projects
POST /factory/projects
GET  /factory/projects/{project_id}
POST /factory/projects/{project_id}/sources
POST /factory/projects/{project_id}/analyze
POST /factory/projects/{project_id}/builds   # project-scoped create remains aspirational
POST /factory/builds/{build_id}/tests       # superseded by artifact-scoped tests above
POST /factory/builds/{build_id}/publish     # superseded by review-scoped publish above
POST /factory/builds/{build_id}/rollback
```

Python/package source를 API process에서 직접 import/exec하지 않는다.
Generic product-wide `/jobs` API is also not implemented here.

---

## 21. Evaluation API

```text
GET  /evaluations/datasets
POST /evaluations/datasets
GET  /evaluations/datasets/{dataset_id}/cases
POST /evaluations/datasets/{dataset_id}/cases
POST /evaluations/runs
GET  /evaluations/runs/{run_id}
GET  /evaluations/runs/{run_id}/cases
```

평가 실행은 production 권한/Tool policy를 우회하지 않는다.

---

## 22. System Settings / Capability

```text
GET   /system/settings
PATCH /system/settings/{setting_key}
GET   /system/capabilities
```

Bootstrap Secret(DB URL, encryption master key 등)은 API로 조회/변경하지 않는다.

---

## 23. Filter/Sort 규격

기간:

```text
from=<ISO8601 inclusive>
to=<ISO8601 exclusive>
```

다중 status:

```text
status=FAILED,TIMED_OUT
```

검색:

```text
q=weather
```

Client가 DB column명을 임의 전달하도록 허용하지 않는다.

---

## 24. 보안 계약

- `/api/v1`은 별도 명시 없으면 인증 필요
- Health와 Login만 최소 공개
- Cookie Session state change는 CSRF 검증
- 운영 CORS allowlist
- URL 입력 SSRF 방어
- Payload/file 크기 제한
- secret/password/token/cookie/encryption key를 Response/SSE/Audit에 평문 미노출
- Tool descriptor/result/Registry/Factory source는 untrusted content
- Tool Test/Evaluation도 정책 우회 금지

---

## 25. FastAPI 구현 기준

권장 Router 단위:

```text
auth
users
roles
secrets
model_profiles
jobs
mcp_servers
mcp_tools
agents
conversations
workflows
approval_policies
approvals
executions
schedules
operations
audit
artifacts
mcp_discovery
factory
evaluations
system
health
```

Router는 Application use-case를 호출하고 Domain state를 직접 조작하지 않는다. Pydantic API schema와 SQLAlchemy model을 동일 객체로 사용하지 않는다.

---

## 26. API 계약 변경 규칙

다음 변경은 Breaking 영향 검토가 필요하다.

- Canonical enum 변경
- Execution Plan/StructuredRequest schema 변경
- Resource ID 또는 Version 의미 변경
- Endpoint/필수 field 삭제
- error code semantic 변경

새 status/risk/Step Type은 API 문서에서 먼저 만들지 않고 `04`/`05` 변경 후 반영한다.


MCP-UX-07B: Agent Run의 owner-only progress 응답에 표시 전용 `parameter_build.arguments` 및 `plan.preview_steps`를 추가한다. 실제 저장된 바인딩 및 PlanGenerationToolRef에 고정된 ToolVersion 기준이며 제한된 선언형 일반 검색/수치 입력만 표시한다. 자유 텍스트는 현재 사용자 원문에 그대로 포함된 값만 표시하고 그 외는 비공개 처리한다. SecretRef ID, 런타임 경로, 비밀/미확인/복합 값, 전체 schema·policy·binding snapshot은 반환하지 않는다. 값은 보수적 키/형식 검사 및 개수 제한을 적용하며 모든 자유 텍스트의 개인정보/비밀을 완전히 탐지한다는 보장은 없다. 정책 표시는 동일 PlanValidationRun의 계획 ID/hash 및 Tool 식별자 일치 시에만 제공한다. 계획은 실행 완료/허가가 아니며 기존 자동 실행·확인·승인·권한 조건은 변경하지 않는다. 일반 채팅에서 확인 버튼 앞에 표시하고 기존 고급 상세는 유지한다. 최대 20 Tool 단계 및 단계별 20 입력을 표시한다.
