# MCPFlow Agent 및 MCP 실행구조 상세설계서

> **MCPFlow - MCP-based AI Agent Automation Platform**

| 항목 | 내용 |
|---|---|
| 문서 ID | `MCPF-AGENT-MCP-001` |
| 문서 버전 | `v0.2` |
| 상태 | Draft - 정합성 통합본 |
| 기준 문서 | `01-requirements.md` v0.3, `02-functional-specification.md` v0.3, `03-system-architecture.md` v0.3 |
| MCP 기준 | Current `2026-07-28`, legacy `2025-11-25` 이하 adapter 분리 |
| 공식 과제명 | MCP 연계 업무 자동화 AI 에이전트 개발 |
| 개발 프로젝트명 | MCPFlow |
| 최종 수정일 | 2026-09-02 |

---

## 1. 문서 목적

본 문서는 MCPFlow에서 자연어 요청이 구조화되고, 허용된 MCP Tool을 탐색·선택하여 검증된 Execution Plan으로 변환되는 과정과 MCP 호출 계약을 정의한다.

이 문서는 다음 항목의 **Canonical Contract**이다.

- `StructuredRequest v1`
- Agent Request 처리상태와 Planning 흐름
- Tool 후보검색·선택·신뢰도 판단
- Parameter provenance와 `BindingValue`
- `Execution Plan v1`
- Plan Step Type 및 Predicate AST
- MCP Current/Legacy adapter 계약
- MCP Tool 결과·오류·MRTR·취소·Tasks 처리
- Tool 위험도(`risk_class`) 및 재시도 원칙

영속 상태값과 DB enum은 `05-data-model.md`를 Canonical Source로 사용한다. API와 UI는 본 문서와 `05`의 계약을 재정의하지 않고 참조한다.

---

## 2. 설계 원칙

| 원칙 | 적용 방식 |
|---|---|
| LLM은 제안하고 시스템이 결정한다 | LLM 출력은 schema·권한·정책 검증 후에만 실행한다. |
| Planning과 Execution을 분리한다 | Agent Runtime은 계획까지만 만들고 실제 상태 변경·Tool 호출은 Execution Engine만 수행한다. |
| Tool 권한을 먼저 줄인다 | 권한·활성상태·Agent allowlist를 통과한 Tool만 LLM 후보로 제공한다. |
| 계획은 구조화한다 | 자연어 계획을 직접 실행하지 않고 `Execution Plan v1`만 실행한다. |
| 프로토콜과 도메인을 분리한다 | MCP SDK 객체는 normalized 내부 계약으로 변환한다. |
| 외부 콘텐츠는 신뢰하지 않는다 | Tool 설명·결과·Registry 문구는 data이며 system instruction으로 승격하지 않는다. |
| 부작용은 보수적으로 판단한다 | 검증되지 않은 Tool은 `UNKNOWN` 위험도로 처리한다. |
| 상태는 재현 가능해야 한다 | model, prompt, 후보, plan, ToolVersion, policy snapshot을 추적한다. |
| 실행경로를 하나로 통일한다 | Agent Plan과 저장 Workflow는 같은 Validator와 Execution Engine을 사용한다. |

---

## 3. 책임 경계

```mermaid
flowchart TD
    U[사용자 요청] --> A[Request Analyzer]
    A --> R[Tool Retriever]
    R --> S[Tool Selector]
    S --> C{추가 입력/확인?}
    C -- 필요 --> Q[Clarification / Confirmation]
    Q --> A
    C -- 불필요 --> P[Parameter Builder]
    P --> G[Plan Generator]
    G --> V[Plan Validator]
    V --> E[Execution Engine]
    E --> M[MCP Client Adapter]
    M --> T[MCP Tool]
    T --> O[Result Validator]
    O --> F[Response Composer]
```

| 컴포넌트 | 책임 | 하지 않는 책임 |
|---|---|---|
| Request Analyzer | 요청 구조화 | Tool 호출, 권한 우회 |
| Tool Retriever | 권한 적용 후보검색 | 최종 Tool 결정 |
| Tool Selector | 후보평가·선택 | 미등록 Tool 생성 |
| Parameter Builder | 입력값·출처·binding 구성 | secret 원문 생성 |
| Plan Generator | Plan draft 생성 및 AgentRequest foundation에서 durable handoff(`PLANNING`→`VALIDATING`) | Tool 호출, Plan 최종 검증, Execution 생성 |
| Plan Validator | schema·DAG·binding·권한·정책 검증 | 위반을 추측으로 보정 |
| Execution Engine | immutable Plan 실행, 상태전이. Execution 생성 시 validated Plan을 immutable `plan_snapshot`으로 고정한다. `CREATED`는 Tool call 인가 토큰이 아니며, Tool 호출 직전 authorization/policy를 다시 검사한다. | 자연어 재해석 |
| MCP Adapter | protocol 호출 정규화 | 사용자 권한 판단 |
| Result Validator | output schema 및 결과 검증 | 실패를 성공으로 변경 |
| Response Composer | 검증된 결과를 사용자 응답으로 구성 | 실행되지 않은 결과 생성 |

---

## 4. Agent Request 상태

Agent Request는 실제 Execution과 별도 lifecycle을 가진다.

```text
RECEIVED
  → ANALYZING
  → RETRIEVING
  → SELECTING
  → BUILDING_PARAMETERS
  → PLANNING
  → VALIDATING
  → READY
```

중간 Gate:

```text
WAITING_INPUT
WAITING_CONFIRMATION
```

종료상태:

```text
READY
REJECTED
FAILED
CANCELLED
```

허용 상태:

| 상태 | 의미 |
|---|---|
| `RECEIVED` | 요청 접수 |
| `ANALYZING` | 업무 목적·엔터티·제약 구조화 |
| `RETRIEVING` | 허용 Tool 후보 검색 |
| `SELECTING` | 후보 평가 및 선택 |
| `BUILDING_PARAMETERS` | 입력값과 provenance 구성 |
| `PLANNING` | Execution Plan 생성 |
| `VALIDATING` | Plan schema·권한·정책 검증 |
| `WAITING_INPUT` | 계획 생성 전 추가 사용자 입력 대기 |
| `WAITING_CONFIRMATION` | 실행 전 사용자 계획 확인 대기 |
| `READY` | Execution 생성 가능 |
| `REJECTED` | 정책 또는 지원범위에 의해 거절 |
| `FAILED` | 안전하게 계획생성 실패 |
| `CANCELLED` | 사용자가 계획 단계를 취소 |

`PLANNING`과 `WAITING_CONFIRMATION`은 Execution 상태가 아니다. 실제 Execution 상태는 `05-data-model.md`의 Canonical enum을 사용한다.

### Clarification / Confirmation Resume

OPEN ClarificationRequest에 requester가 응답하면 동일 transaction에서 ANSWERED로 CAS하고 AgentRequest를 resume한다.

Canonical resume:

```text
MISSING_PARAMETER + valid response
→ WAITING_INPUT → RETRIEVING

TOOL_CONFIRMATION + confirmed=true
→ WAITING_CONFIRMATION → BUILDING_PARAMETERS

PLAN_CONFIRMATION + confirmed=true
→ WAITING_CONFIRMATION → VALIDATING
→ PlanValidator 재실행
→ 동일 Plan + 동일 policy_snapshot의 answered confirmation evidence가 유효하면 READY 가능

TOOL_CONFIRMATION / PLAN_CONFIRMATION + confirmed=false
→ CANCELLED
```

규칙:

- `PLAN_CONFIRMATION` true를 직접 `READY`로 보내지 않는다. 항상 `VALIDATING`으로 재개한 뒤 Validator를 다시 실행한다.
- `PLAN_CONFIRMATION`은 `clarification_request_id` + `plan_generation_run_id` + `plan_hash`로 confirmation 대상 Plan을 고정한다.
- confirmation false는 사용자 중단이므로 `CANCELLED`다. `REJECTED`는 정책/지원범위 거절이다.
- `MISSING_PARAMETER` 응답 후 Tool 선택에 영향을 줄 수 있으므로 `BUILDING_PARAMETERS`로 바로 가지 않고 `RETRIEVING`으로 재개한다.
- Response API는 Selector / ParameterBuilder / PlanValidator / LLM / MCP / SecretResolver를 자동 호출하지 않는다.
- Analyzer ambiguity-only ClarificationRequest 생성 redesign은 이번 foundation 범위 밖이다. 현재 resume은 기존 OPEN ClarificationRequest에 집중한다.

---

## 5. StructuredRequest v1

```json
{
  "schema_version": "1.0",
  "request_text": "서울 날씨를 확인해서 우산이 필요한지 알려줘",
  "intent": "날씨 확인 및 준비물 판단",
  "entities": [
    {"name": "location", "value": "서울", "source": "USER_EXPLICIT"}
  ],
  "constraints": [],
  "expected_outputs": ["날씨", "우산 필요 여부"],
  "required_capabilities": ["weather.lookup"],
  "risk_hints": ["READ_ONLY"],
  "missing_inputs": [],
  "ambiguities": [],
  "needs_clarification": false
}
```

### 5.1 Canonical 필드

| 필드 | 필수 | 설명 |
|---|---:|---|
| `schema_version` | 예 | 계약 버전 |
| `request_text` | 예 | 사용자 원문 |
| `intent` | 예 | 한 문장 업무 목적 |
| `entities` | 예 | 값과 출처가 있는 주요 엔터티 |
| `constraints` | 예 | 시간·범위·순서·제외 조건 |
| `expected_outputs` | 예 | 기대 결과 목록 |
| `required_capabilities` | 예 | Tool 이름이 아닌 업무 capability |
| `risk_hints` | 예 | 요청에서 추론한 위험 참고값 |
| `missing_inputs` | 예 | 계획 전에 필요한 값 |
| `ambiguities` | 예 | 해소가 필요한 모호성 |
| `needs_clarification` | 예 | 사용자 추가입력 여부 |

다른 문서에서는 StructuredRequest schema를 별도로 정의하지 않고 본 절을 참조한다.

### 5.2 Context 구성

Request Analyzer에는 다음 순서로 필요한 정보만 제공한다.

1. system 보안·출력 계약
2. AgentVersion 지침·정책·한도
3. StructuredRequest JSON Schema
4. 현재 사용자 요청
5. 사용자가 확정한 직전 대화값
6. 허용된 업무 context 요약

전체 Tool 목록, secret, 다른 사용자의 정보, 내부 Permission 구현상세를 무조건 포함하지 않는다.

MCP-PARAM-02B: Analyzer는 USER_EXPLICIT 문자열 entity.value에 사용자 현재 원문의 연속 부분문자열만 추출하도록 지시한다. 영어 의미 키·intent·capability와 달리 value는 번역·의역·정규화·임의 합성을 하지 않는다. 기존 숫자 등 비문자열 타입과 provenance 계약은 유지하며, 추가 모델 호출은 하지 않는다.

---

## 6. Tool 후보검색

### 6.1 Hard Filter

검색 전에 다음을 적용한다.

- 사용자 활성상태 및 `mcp.tool.execute` Permission
- ResourceGrant 범위 (`MCP_TOOL` exact match만; `MCP_SERVER` grant는 Tool 권한을 암시하지 않음)
- AgentVersion Tool allow/deny rule
- MCP Server `ACTIVE`
- MCP Tool `ACTIVE`
- 선택 ToolVersion의 `validation_status = VALID`
- ToolPolicy 및 환경·시간 정책

AgentVersion Tool Grant는 **fail-closed allowlist**로 평가한다.

| Grant 상태 | 후보 포함 |
|---|---|
| `effect = ALLOW` | 가능 |
| `effect = DENY` | 제외 |
| 해당 Tool grant row 없음 | 제외 |

동일 `(agent_version_id, mcp_tool_id)`가 PK이므로 한 Tool에 ALLOW/DENY가 동시에 존재하지 않는다. `parameter_constraints`는 Parameter Builder 이전이므로 retrieval Hard Filter에서 평가하지 않는다.

권한 없는 Tool은 이름과 존재 여부도 LLM 후보에 제공하지 않는다.

### 6.2 Hybrid Retrieval

초기 기준:

| 설정 | 기본값 |
|---|---:|
| lexical 후보 | 40 |
| vector 후보 | 40 |
| RRF `k` | 60 |
| 병합 후보 | 20 |
| LLM rerank 입력 | 12 |
| 최종 shortlist | 5 |

검색대상은 이름·설명·태그·capability·입력 필드 설명·output summary로 구성한다. 전체 raw schema를 embedding하거나 매 요청마다 LLM에 전달하지 않는다.

#### RRF 점수

rank는 **1-based**이다.

```text
rrf_raw = Σ 1 / (k + rank)
k = 60
```

lexical/vector 양쪽에 있으면 두 항을 합산한다. 최종 후보 정렬은 deterministic하게:

```text
rrf_raw DESC
tool_version_id ASC
```

`ToolCandidateDescriptor.retrieval_score`는 이후 confidence 계산을 위해 0..1로 정규화한다.

```text
theoretical_max = 2 / (k + 1)   # = 2/61
retrieval_score = min(1.0, rrf_raw / theoretical_max)
```

따라서 lexical rank 1 + vector rank 1이면 `retrieval_score = 1.0`이고, 한 source에만 있는 후보는 최대 약 0.5이다.

### 6.3 ToolCandidateDescriptor

```json
{
  "tool_version_id": "...",
  "name": "weather_lookup",
  "description": "지역별 날씨를 조회한다.",
  "tags": ["weather", "read"],
  "required_inputs": ["location"],
  "optional_inputs": ["date"],
  "output_summary": "condition, precipitation_probability",
  "risk_class": "READ_ONLY",
  "retrieval_score": 0.91
}
```

endpoint, credential, 내부 서버 주소는 전달하지 않는다.

---

## 7. Tool 선택 및 신뢰도

```json
{
  "selected_tool_version_id": "...",
  "llm_fit_score": 0.92,
  "reason_summary": "날씨 조회 목적과 필수 입력이 일치함",
  "required_input_coverage": 1.0,
  "alternative_tool_ids": [],
  "ambiguities": [],
  "proposed_action": "AUTO_SELECT"
}
```

`reason_summary`는 사용자·운영자에게 공개 가능한 요약이며 chain-of-thought 저장을 요구하지 않는다.

초기 결합 신뢰도:

```text
C = 0.25 * retrieval
  + 0.45 * task_fit
  + 0.15 * candidate_margin
  + 0.15 * required_input_coverage
```

초기 판단기준 (우선순위 상위부터 적용):

| 조건 | 처리 |
|---|---|
| 후보 없음 | 미지원 (`NO_MATCH` / `REJECTED`) |
| 검증된 LLM rerank 후보 전원의 `llm_fit_score`가 정확히 `0` | 명시적 미지원 (`NO_MATCH` / `REJECTED`) — 필수입력 coverage와 무관. Entity Alignment를 호출하지 않는다. Retrieval 점수만으로 의미 적합성을 판단하지 않으며, `0` 이외의 fit threshold를 도입하지 않는다 |
| 필수입력 미충족 (`required_input_coverage < 1.0`) 이고 위 명시적 미지원에 해당하지 않음 | clarification (`CLARIFY` / `WAITING_INPUT`) |
| `C < confirmation_threshold` 이면서 필수입력은 충족, 아래 제한적 원문 검색 확인 조건 충족 | 사용자 확인 (`CONFIRM` / `WAITING_CONFIRMATION`) — 점수·threshold 변경 및 자동선택 금지 |
| `C < confirmation_threshold` 이면서 필수입력은 충족, 위 조건 미충족 | 미지원 (`NO_MATCH` / `REJECTED`) — 구체 missing parameter가 없으면 WAITING_INPUT로 두지 않는다 |
| `C >= auto_select_threshold`, margin `>= 0.10`, 필수입력 충족, ToolPolicy 존재, `allow_auto_select=true`, confirmation 미요구, ambiguities 비어 있음 | 자동선택 가능 (`AUTO_SELECT`) |
| `C >= confirmation_threshold` 이면서 자동선택 조건을 충족하지 못함 (margin 부족, ambiguities, policy/confirmation gate 등) | 사용자 확인 (`CONFIRM`) |
| `requires_approval` | Selection 단계 confirmation을 강제하지 않는다 (Execution Approval 영역) |
| RiskClass만으로 confirmation mapping | 만들지 않는다 |

기본 threshold 예시는 `auto_select_threshold=0.82`, `confirmation_threshold=0.60`, `auto_select_margin=0.10`이다. AgentVersion `selection_settings`가 있으면 그 값을 사용한다.

수치는 `09-test-strategy.md`의 Evaluation Dataset으로 calibration한다.

MCP-SEL-01A: Reranker는 각 허가 후보를 동일한 의미 적합도 척도로 평가하도록 지시한다. 정확한 기능 일치, 부분 적합, 미지원 점수와 검색 순위·파라미터 충족률의 역할을 구분한다. 기존 sparse rerank 응답 허용 및 confidence 수식은 유지한다. 제한적 예외는 검색 및 rerank top-1이 동일한 `microsoft_docs_search`이고 양의 fit, ambiguity/missing 없음, READ_ONLY 후보이며 단일 선택적 문자열 query를 갖는 경우에만 검토한다. 현재 사용자 ACTIVE/실행 권한/정확한 Tool resource grant, AgentVersion ALLOW 및 무제약, ACTIVE Server/Tool, 현재 VALID ToolVersion, 동일 revision의 READ_ONLY ToolPolicy 및 approval 미요구를 DB에서 재검증한다. PARAM-02B의 안전한 원문 검색 구절 증명이 있어야 한다. 증명된 query는 optional Entity Alignment로 임의의 일부 단어에 재매핑하지 않는다. 이 경우 기존 NO_MATCH의 원인이 confirmation threshold 미달이면 CONFIRM만 허용하며 기존 사용자 확인·Plan Validation·실행 권한/승인 게이트를 통과해야 한다. 점수는 원래 값 그대로 저장하고 registry snapshot에 값 없는 confirmation basis를 기록한다. 명시적 미지원(전원 fit 0), 비허용 Tool, WRITE/UNKNOWN, ambiguity, 인증/정책 불일치, 민감·비지원 문형, 필수입력 누락은 예외 대상이 아니다. 새 상태·권한·모델 호출을 추가하지 않는다.

Entity Alignment는 허가된 rerank top-1 후보에 대해서만 최대 1회 수행한다. 누락된 필수 입력을 우선한다. 필수 입력이 모두 존재하는 READ_ONLY 후보에 한해 아직 바인딩되지 않은 선택적 입력도 기존 `USER_EXPLICIT` entity의 이름을 1:1로 재매핑할 수 있다. 값과 provenance는 보존하며, 입력명 충돌·미등록 대상·빈 선택적 값·credential 계열 선택적 입력은 허용하지 않는다. write/UNKNOWN Tool의 선택적 매핑은 확장하지 않는다. 선택적 입력을 필수 입력으로 변경하지 않으며 기존 coverage·confidence 기준과 위 제한적 확인 조건을 유지한다. 원문 검색 구절 증명이 확보된 선택적 query는 이 매핑을 생략한다. 유효하지 않거나 빈 매핑 응답은 기존 entity를 유지한다. 선택적 입력이 업무상 필수인지 판정하는 별도 정책은 이 범위에 포함하지 않는다.

---

## 8. Parameter Provenance와 Binding

Parameter의 **출처(Provenance)**와 Execution Plan의 **Binding Type**은 별도 개념이다.

### 8.1 Provenance

```text
USER_EXPLICIT
WORKFLOW_INPUT
CONVERSATION_CONFIRMED
STEP_OUTPUT
POLICY_DEFAULT
MODEL_DERIVED
SECRET_REFERENCE
```

상위 출처를 하위 출처가 임의로 덮어쓰지 않는다.

### 8.2 BindingValue

```json
{
  "kind": "STEP_OUTPUT",
  "step_id": "lookup_weather",
  "path": "/structured_content/precipitation_probability"
}
```

허용 `kind`:

```text
LITERAL
PLAN_INPUT
STEP_OUTPUT
EXECUTION_CONTEXT
LOOP_CONTEXT
SECRET_REF
```

`path`는 RFC 6901 JSON Pointer subset을 사용한다. 임의 JavaScript/Python/template expression을 실행하지 않는다.

Secret 원문은 LLM, Plan snapshot, 일반 로그에 포함하지 않는다.

### 8.4 Runtime Binding source roots

Sequential TOOL runtime resolve는 BindingKind별 durable root만 사용한다.
Resolver는 SecretResolver / MCP / LLM / DB write를 호출하지 않는다.

| kind | runtime source root | notes |
|---|---|---|
| `LITERAL` | `binding.value` | exact value |
| `SECRET_REF` | `{"kind":"SECRET_REF","secret_id":"<uuid>"}` | reference-only; plaintext materializes later at MCP invocation |
| `PLAN_INPUT` | `Execution.input_snapshot` | immutable execution input; secret inputs stay reference-only; path `/` must not copy plaintext secrets |
| `STEP_OUTPUT` | upstream `ExecutionStep.result_inline` | same Execution; immutable Plan/`step_snapshot` lineage; SUCCEEDED ancestor only; snake_case result root |
| `EXECUTION_CONTEXT` | safe projection only | see below |
| `LOOP_CONTEXT` | LOOP body instance, or WHILE parent Predicate via override | fail closed outside active FOR_EACH/WHILE body (override excepted) |

Persisted TOOL `result_inline` root (canonical snake_case — no camelCase alias):

```json
{
  "content": ...,
  "structured_content": ...,
  "metadata": ...,
  "result_type": ...,
  "duration_ms": ...
}
```

The same projection is reused for `RESULT_TOOL_ERROR` (`isError=true`) as
bounded, sanitized operator diagnostic evidence (protected plaintext redacted;
`result_inline_max_bytes` enforced — persisted UTF-8 JSON must not exceed the
limit). Oversized tool-error diagnostics may store
`{ "diagnostic_omitted": true, "omit_reason": "RESULT_INLINE_TOO_LARGE" }` only
when that marker itself fits the limit; otherwise `result_inline` is null.
`RESULT_TOOL_ERROR` status/error_code is unchanged. Other validation failures
(`RESULT_SCHEMA_INVALID`, …) keep `result_inline` null.

`EXECUTION_CONTEXT` allowlisted projection:

```json
{
  "execution_id": "<uuid>",
  "source_type": "...",
  "trigger_type": "...",
  "trace_id": "..." | null
}
```

Explicitly excluded from `EXECUTION_CONTEXT`: `policy_snapshot`, auth/grant details,
`worker_id`, `lease_token`, lease expiry, secrets, Approval evidence, MRTR
`requestState`, credential/server material.

JSON Pointer semantics (project subset):

- `/` → the whole selected Binding source root
- object key / array numeric index traversal
- `~0` → `~`, `~1` → `/`
- JSON `null` is a valid resolved value
- missing path → `MISSING` (fail closed; never coerced to null)
- no attribute traversal, eval, template, or fuzzy key lookup

`PLAN_INPUT` secret safety:

- leaf paths under a Plan input declared `secret=true` must resolve to
  exact `{"kind":"SECRET_REF","secret_id":"<uuid>"}` (canonical UUID string)
- path `/` inspects every top-level Plan input with `secret=true`; plaintext /
  object / array / null / malformed SECRET_REF fail closed; required secret
  MISSING fail closed; projected root may contain only non-secret values plus
  normalized SECRET_REF objects

`STEP_OUTPUT` source lineage (before reading `result_inline`):

- source `step_key` / parsed `step_snapshot.id` match `binding.step_id`
- source `step_snapshot` parses and exactly equals the matching Plan Step in
  `Execution.plan_snapshot`
- then existing same-Execution / transitive ancestor / SUCCEEDED /
  non-null `result_inline` / path-exists checks apply
- Attempt/ToolCall response is never a fallback source

### 8.3 AgentRequest Parameter Builder path

AgentRequest path의 Parameter Builder는 다음만 수행한다.

```text
materialized non-secret value → BindingKind.LITERAL
secret reference (UUID) → BindingKind.SECRET_REF
Provenance는 StructuredRequest entity.source를 그대로 보존
```

Parameter Builder는 SecretResolver를 호출하지 않으며 secret material을 조회·생성·저장하지 않는다.

다음 BindingKind는 Workflow / Plan Generator 영역에서 context contract와 함께 구성한다.
AgentRequest Parameter Builder는 이 kind의 field contract를 발명하지 않는다.

```text
PLAN_INPUT
STEP_OUTPUT
EXECUTION_CONTEXT
LOOP_CONTEXT
```

결과 bindings는 `parameter_build_runs.bindings_snapshot`에 durable로 저장된다.

선택적 입력 누락 방지(MCP-PARAM-01B): 선택 후보의 READ_ONLY evidence, 필수 입력 없음, 선언된 입력이 민감정보명이 아닌 단일 string이며 의미 있는 default 또는 별도 pattern이 없는 경우에 한해, 미매핑 USER_EXPLICIT 문자열 또는 직접 명명된 잘못된 USER_EXPLICIT/CONVERSATION_CONFIRMED 입력이 있고 유효한 비공백 literal binding이 없다면 해당 요청을 `WAITING_INPUT`으로 전환한다. 기존 `MISSING_PARAMETER` 질문의 required에 해당 필드를 포함하고 `pattern: "\\S"`로 비공백 문자열을 요구한다. 응답은 기존 owner-scoped clarification과 `CONVERSATION_CONFIRMED` provenance를 통해 `RETRIEVING`으로 재개한다. ToolVersion 스키마, 필수입력 coverage, 권한 및 ToolPolicy는 변경하지 않는다. 정상 무인자 Tool, 복수 선택적 입력, write/UNKNOWN 후보, secret reference, 사용자 입력 근거 없는 선택적 생략은 기존 동작을 유지한다. 이 제한적 guard는 모든 업무상 필수 입력의 의미 판정을 보장하지 않는다.

문서 검색 query 복구(MCP-PARAM-02A): 기존 binding이 없고 허가된 현재 ACTIVE/VALID `microsoft_docs_search`의 선택 후보 및 live ToolPolicy가 READ_ONLY이며 단일 string query 스키마인 경우만 적용한다. 명시적 사용자 entity 중 허용된 문서 검색 의미 필드 2~5개의 원문에 실제 존재하는 문자열을 합성하며, 기존 `MODEL_DERIVED` provenance로 저장한다. 기존 query, 불명확한 요청, 비허용 필드·출처·스키마 제약, 민감/URL 형태의 텍스트는 복구하지 않는다. 전체 요청의 자동 전달, 새 값 생성, 추가 모델 호출, 권한/승인/실행 정책 변경은 하지 않는다. 실패 시 기존 clarification guard가 유지된다. Alignment 빈 매핑과 거부는 값 없는 별도 로그로 구분한다.

MCP-PARAM-02B: PARAM-02A의 모든 진입 조건과 entity 이름·개수·provenance·안전 문자열·스키마 검사는 유지한다. 원문과 불일치하는 문자열 entity가 있는 경우에만 별도 제한적 원문 검색 구절 복구를 허용한다. READ_ONLY risk hint가 명시되고, 한국어 Microsoft 공식 문서 검색 요청의 전체 문형이 일치하며, 검색 대상 구절에 실제 원문 일치 entity가 하나 이상 존재할 때만 원문 검색 대상(출처 지정 및 답변 요청 제외)을 사용한다. 비밀번호 등 민감 표현·추가 행동·비지원 문형은 거부한다. 의역 entity 값이나 전체 요청을 전송하지 않으며, 일반 Tool 또는 기존 query에 적용하지 않는다. 기존 entity 직접 합성 및 clarification guard를 유지한다. 해당 문형 밖에서 모델이 원문을 보존하지 않으면 기존 확인 요청으로 남는다.

MCP-SEL-01A: 해당 문서 검색 전용 경로의 지원 원문 문형에서만 `document_type`을 `documentation_type`의 별칭으로 처리하고 중복 canonical 이름은 거부한다. 별칭을 사용한 경우 원문 검색 구절 증명이 없으면 기존 entity 합성으로 우회하지 않는다. 원문 구절 복구가 허용된 호출에서 전체 지원 문형이 일치하면 모든 entity가 원문에 존재하더라도 검색 대상 원문 전체를 우선 사용한다(부분 entity만 합성하여 설치/설정 의미가 누락되지 않도록 함). 기존 명시 query 바인딩 우선, 비지원 문형의 기존 literal entity 합성 및 guard는 유지한다. Selector와 Builder가 순수 query 검증 함수를 공유하되 Selector는 Parameter Build/Execution을 수행하지 않는다.

MCP-PARAM-03A: 기존 문서 검색 전용 복구 조건(동일 원문, READ_ONLY, 사용자 명시 문자열 entity 2~5개, 민감정보/추가 행동/스키마 제약 검사)을 유지한다. 지원되는 전체 원문 문형에서만 임의의 안전한 entity 이름 변동 및 `query` 이름을 허용하되, 기존 허용 목록 밖의 이름은 값이 원문 검색 대상 구절의 연속 부분문자열이어야 하고 이름 중복/민감 키/비문자열/비명시 provenance는 허용하지 않는다. 이름 및 의역 값을 외부 인자로 전달하지 않는다. Selector의 기존 live 검증을 모두 만족하면 동일 순수 원문 구절 증명으로 불필요한 optional alignment를 생략한다. Builder는 기존 선택 후보/현재 VALID ToolVersion/ACTIVE Tool/ALLOW AgentGrant/무제약/live READ_ONLY ToolPolicy 조건에서 지원 문형이면 기존 query 유무와 무관하게 전체 검색 대상 구절을 증명한다. USER_EXPLICIT 전체 원문 일치 query와 기존 비공백 CONVERSATION_CONFIRMED literal은 그대로 유지한다. 단일 entity인 경우에는 기존 2~5개 복구 제한을 확대하지 않고, 안전한 전체 원문 검색 구절과 정확히 동일한 USER_EXPLICIT query 하나만 검증하여 기존 값을 보존할 수 있다. 지원 문형에서 USER_EXPLICIT 부분 query(Analyzer/Alignment 파생 포함)는 증명된 전체 원문 구절로만 보완하고 MODEL_DERIVED provenance로 저장한다. 복구 실패 시 미확인 query를 제거하고 기존 MISSING_PARAMETER/WAITING_INPUT 경로로 전환한다. 지원 문형 외 직접 query, 일반 Tool, 기존 비문형 entity 합성 및 별도 사용자 확인 의미는 변경하지 않는다. 새로운 모델 호출, 실행/권한/승인 예외, 상태/스키마 변경 없음. 실제 REL-06C의 익명화된 이름 변동과 query 축소 사례 및 이전 REL-01D/02C/03C/04C 계열 합성 회귀를 검증한다.


---

## 9. Execution Plan v1

```json
{
  "schema_version": "1.0",
  "goal": "날씨를 확인하고 필요한 경우 알림을 전송한다.",
  "source": {"type": "AGENT", "agent_version_id": "..."},
  "inputs": {
    "location": {"type": "string", "required": true, "secret": false}
  },
  "limits": {
    "max_steps": 20,
    "max_duration_seconds": 300,
    "max_parallelism": 4,
    "max_loop_iterations": 50
  },
  "steps": [],
  "completion": {
    "success_policy": "ALL_REQUIRED",
    "response_step_ids": []
  }
}
```

### Plan `source` (discriminated)

Exact field sets only — no mixed fields:

```json
{"type":"AGENT","agent_version_id":"<uuid>"}
```

```json
{"type":"WORKFLOW","workflow_id":"<uuid>"}
```

```json
{"type":"MANUAL_TOOL_TEST","mcp_tool_id":"<uuid>","mcp_tool_version_id":"<uuid>"}
```

Rules:

```text
source.type = AGENT
→ agent_version_id required
→ AgentRequest Plan Generator emits this shape

source.type = WORKFLOW
→ workflow_id required (owning logical Workflow)
→ WorkflowVersion.plan_definition must use this shape
→ do not put workflow_version_id inside Plan source
  (Execution.workflow_version_id pins the exact version)

source.type = MANUAL_TOOL_TEST
→ mcp_tool_id + mcp_tool_version_id required (immutable Test Call lineage)
→ single TOOL Plan emitted by Manual Tool Test create (FNC-TOOL-005)
→ Execution.source_type = MANUAL_TOOL_TEST / trigger_type = TEST
→ do not invent additional Plan source types for Test Call
```

### 9.1 Step 공통 구조

```json
{
  "id": "lookup_weather",
  "name": "날씨 조회",
  "type": "TOOL",
  "required": true,
  "depends_on": [],
  "when": null,
  "timeout_seconds": 30,
  "on_error": "FAIL_EXECUTION",
  "config": {}
}
```

Canonical Step Type:

```text
TOOL
CONDITION
JOIN
APPROVAL
LOOP
```

`USER_INPUT`은 Plan v1의 authoring Step Type이 아니다. MCP Current의 MRTR로 실행 중 입력이 필요해지면 해당 Tool Step이 `WAITING_INPUT`으로 전환된다.

### 9.1.1 AgentRequest Plan Generator foundation

AgentRequest path의 Plan Generator foundation은 다음만 수행한다.

```text
selected immutable ToolVersion
+
complete ParameterBuildRun bindings
→ deterministic single TOOL step Plan
  (optional: sequential READ_ONLY tool_1 → tool_2 with STEP_OUTPUT)
→ durable plan_generation_runs / plan_generation_tool_refs
→ PLANNING → VALIDATING
```

규칙:

- LLM으로 추가 Tool/Step을 발명하지 않는다.
- CONDITION / JOIN / APPROVAL / LOOP Step을 생성하지 않는다.
- Canonical Step Type 집합(`TOOL`/`CONDITION`/`JOIN`/`APPROVAL`/`LOOP`)은 유지한다.
- AgentRequest path의 `inputs`는 `{}`이다 (`PLAN_INPUT`을 새로 만들지 않는다).
- TOOL Step `config`는 정확히 `tool_version_id` + `bindings`만 포함한다.
- 기본 `tool_1` bindings는 executable `BindingValue`(`LITERAL` / `SECRET_REF`)만 포함하며
  Parameter provenance는 `PlanGenerationRun → ParameterBuildRun.bindings_snapshot`으로 추적한다.
- step id는 deterministic `tool_1`, name은 `Tool Step 1`이다.
- 양쪽 `READ_ONLY`(confirmation/approval 없음)이고
  StructuredRequest가 **목록+상세 복합** 또는 **첫 항목 상세**를 명확히 나타내며,
  schema-compatible companion candidate가 **정확히 1개**이고
  primary 응답의 최상위 배열 컬렉션에 ID 필드 후보가 정확히 하나이고 companion id 입력 타입과 호환되며,
  selection이 `AUTO_SELECT`이거나
  `CONFIRM` + 동일 AgentRequest의 **가장 최근** `TOOL_CONFIRMATION`이
  `ANSWERED`이며 `response_payload={"confirmed": true}`
  (이후 OPEN/EXPIRED/거절이 최신이면 이전 승인으로 우회 불가)
  일 때만 optional `tool_2`(depends_on=`[tool_1]`,
  response_step_ids=`[tool_2]`)를 추가한다.
- 단건 상세(id 명시, 목록 신호 없음)는 pair를 강제하지 않고
  적합한 GET-by-id 단일 TOOL로 유지한다.
- tool_2 id binding:
  - 사용자가 StructuredRequest entity로 id를 명시한 경우(`USER_EXPLICIT` /
    `CONVERSATION_CONFIRMED`, id-like name; 문자열 숫자 포함) → `LITERAL`로
    그 값을 전달한다. 목록 결과의 첫 항목 ID로 치환하지 않는다.
  - Plan Validator와 READY→CREATED create preflight는 tool_2 `LITERAL`이
    동일 StructuredRequest 근거·companion 입력 스키마 타입과 일치할 때만
    허용한다. 임의 LITERAL은 거부한다.
  - first-item 신호(`첫 번째` / `first_item` 등)가 있을 때만
    `STEP_OUTPUT` → 유일한 배열 컬렉션의 첫 항목 ID handoff를 허용한다.
    JSON Pointer는 컬렉션/ID 필드명을 RFC 6901 규칙으로 escape한다.
  - 후보 컬렉션 또는 ID 필드가 여럿이면 모호하므로 pair를 만들지 않는다.
  - id도 first-item 신호도 없으면 id를 추측하지 않는다.
  - Runtime lineage / Binding resolve는 companion tool_2에 `STEP_OUTPUT`
    또는 근거 있는 `LITERAL`만 허용한다.
- 목록-only 요청은 기존처럼 단일 TOOL을 유지한다.
- 목록+상세/첫 항목 상세인데 pair를 안전하게 구성할 수 없으면
  단일 TOOL로 조용히 축소하지 않고 Plan Generator에서 fail-closed한다.
  런타임 handoff id가 null/empty이면 tool_2 MCP 호출 전에 fail-closed한다.
  sequential pair의 Execution.policy_snapshot은
  `agent_request_sequential_policy.v1`이다.
- Plan Validator / Execution / MCP Tool call / SecretResolver는 호출하지 않는다.

### 9.1.2 TOOL Step timeout draft fallback

Plan Generator는 `MCPToolPolicy.timeout_ms`가 있으면 draft `timeout_seconds`에 반영한다
(`ceil(timeout_ms / 1000)`, 최소 1초).

ToolPolicy가 없을 경우 initial draft fallback `30`초를 사용하나,
이는 정책 검증 성공을 의미하지 않는다.

Plan Validator가 ToolPolicy 존재와 timeout 정합성을 최종 판정한다.

### 9.2 오류정책

Canonical Step `on_error` values:

```text
FAIL_EXECUTION
MARK_PARTIAL
CONTINUE
```

Sequential TOOL runtime semantics (linear chain only):

#### FAIL_EXECUTION

Ordinary known TOOL failure (`FAILED` / `TIMED_OUT`):

- keep the failed Step terminal
- do not run downstream TOOL Steps
- remaining downstream `PENDING` → `SKIPPED` (`UPSTREAM_EXECUTION_STOPPED`)
- Execution becomes terminal immediately; worker/lease/heartbeat cleared

```text
Step FAILED    → Execution FAILED
Step TIMED_OUT → Execution TIMED_OUT
```

#### MARK_PARTIAL

Ordinary known TOOL failure:

- keep the failed Step terminal (do not rewrite to SUCCEEDED/SKIPPED)
- Execution remains `RUNNING`
- promote the next linear Step when otherwise eligible
- if later work succeeds, final Execution is normally `PARTIALLY_SUCCEEDED`
  (including optional Steps that used MARK_PARTIAL)

#### CONTINUE

Ordinary known TOOL failure:

- keep the failed Step terminal
- Execution remains `RUNNING`
- promote the next linear Step when otherwise eligible
- final status is determined by `ALL_REQUIRED` + Step `required` flags

```text
optional CONTINUE failure + all required SUCCEEDED → SUCCEEDED
required CONTINUE failure + ≥1 SUCCEEDED           → PARTIALLY_SUCCEEDED
required CONTINUE failure(s) + zero SUCCEEDED      → FAILED
```

`CONTINUE` does not rewrite failure into success.

#### Mandatory-fatal failures (ignore on_error)

The following remain whole-Execution fatal regardless of
`FAIL_EXECUTION` / `MARK_PARTIAL` / `CONTINUE`:

- `UNKNOWN_OUTCOME`
- plan hash / step snapshot / lineage corruption
- lease/fencing invariant corruption
- authorization / ResourceGrant / AgentToolGrant rejection
- mutable ToolPolicy fail-closed rejection
- Approval / confirmation precondition failure
- dynamic Binding precondition failure
- input schema validation failure before invocation
- malformed SECRET_REF / secret materialization security failure
- unsupported transport/protocol precondition
- internal execution evidence corruption
- other fail-closed security/integrity conditions

For fatal failure: no downstream MCP call; Execution terminal; lease cleared;
downstream `PENDING` → `SKIPPED`. `UNKNOWN_OUTCOME` Step status is preserved;
Execution is canonical `FAILED` (never auto-retried).

Internal runner disposition (not a public API enum):

```text
KNOWN_STEP_FAILURE
FATAL_EXECUTION_FAILURE
```

#### Ownership

- `McpToolRunner` — ToolCall / StepAttempt / ExecutionStep terminal evidence;
  returns disposition metadata. Ordinary known failures leave Execution RUNNING.
- `ExecutionOrchestrator` — `on_error`, progression, fail-fast SKIPPED,
  `ALL_REQUIRED` aggregation, final Execution status + lease release.

Progression after predecessor `SUCCEEDED`, or after known failure with
`MARK_PARTIAL` / `CONTINUE`. Do not progress after `FAIL_EXECUTION`,
`UNKNOWN_OUTCOME`, or mandatory-fatal failure. Downstream Binding still
fail-closes when `STEP_OUTPUT` requires a SUCCEEDED ancestor.

### 9.3 JOIN 정책

Canonical JOIN policies:

```text
ALL_SUCCESS
ALL_COMPLETE
ANY_SUCCESS
```

JOIN Step persisted `config` (exact field set):

```json
{
  "policy": "ALL_SUCCESS"
}
```

규칙:

- `policy`는 위 세 값만 허용한다.
- JOIN은 `depends_on`에 하나 이상의 upstream Step ID가 필요하다(fan-in).
- PARALLEL은 persisted Step Type이 아니다. 병렬은 dependency graph로만 표현한다.

### 9.4 APPROVAL Step

APPROVAL Step persisted `config` (exact field set):

```json
{
  "approval_policy_id": "<uuid>"
}
```

`approval_policy_id`는 `05-data-model.md`의 ApprovalPolicy를 참조한다.

Authorable APPROVAL is a **Plan checkpoint**, distinct from ToolPolicy approval:

```text
ToolPolicy.requires_approval
→ pre-Attempt ApprovalRequest (approval_context.v1)
→ exact Tool + resolved input + ToolPolicy context

Plan APPROVAL Step
→ config.approval_policy_id
→ human checkpoint (approval_step_context.v1)
```

An authorable APPROVAL Step does **not** authorize downstream TOOL invocation,
ToolPolicy, confirmation, secret usage, or mutable runtime policy. Every
downstream TOOL must still pass normal invocation-time checks. If that TOOL
requires ToolPolicy approval, the runtime enters Execution-level
`WAITING_APPROVAL` before Attempt/ToolCall/MCP (same ApprovalWaitService as
AgentRequest single-TOOL). Parallel waves select the first Plan-ordered READY
TOOL that requires approval and do not start additional new remote TOOL calls
in that wave. Multi-Step MRTR remains fail-closed (`DAG_WAIT_UNSUPPORTED`).

### 9.7.1 TOOL/CONDITION/JOIN/APPROVAL DAG wave runtime orchestration

Runtime multi-step slice는 deterministic **wave-based TOOL/CONDITION/JOIN/APPROVAL
DAG**와 flat `FOR_EACH` / `WHILE` LOOP를 실행한다. nested LOOP / body APPROVAL /
`LOOP_CONTEXT` outside an active body instance (except explicit WHILE parent
Predicate override)는 fail-closed이다.

```text
claim → validate TOOL/CONDITION/JOIN/APPROVAL/LOOP(FOR_EACH|WHILE) DAG
→ promote root TOOLs up to max_parallelism
  (root CONDITION / APPROVAL stay PENDING)
→ local reconcile fixed point:
    prune intentional conditional SKIPPED descendants
    → evaluate eligible CONDITION / APPROVAL / Step.when / JOIN
    → authorable APPROVAL may enter Execution-level WAITING_APPROVAL
    → repeat until no local state changes
→ reserve eligible TOOL wave (Plan order, READY+RUNNING slot cap)
→ asyncio gather concurrent MCP for the reserved wave
→ wait for whole wave to settle (no mid-wave successor dispatch)
→ ErrorPolicy / fatal stop / FAIL_EXECUTION after barrier
→ local reconcile → next wave → ALL_REQUIRED aggregation
```

Supported runtime Step types:

```text
TOOL
CONDITION
JOIN
APPROVAL
```

TOOL rules (this slice):

- root TOOL allowed; TOOL fan-out allowed
- TOOL may depend on zero or one Step
- direct TOOL fan-in (`depends_on > 1`) unsupported — require explicit JOIN
- fail closed before MCP if violated

CONDITION rules:

- local orchestration only (no Attempt / ToolCall / MCP)
- `mcp_tool_version_id` null; valid `ConditionStepConfigV1.predicate`
- may be a root Step; may have zero or more dependencies
- when structurally eligible and `when` did not skip:
  `PENDING → READY → RUNNING → SUCCEEDED` in one TX
- evaluate config Predicate; persist
  `condition_result=<bool>` and
  `result_inline={"condition_result": <bool>}` (canonical STEP_OUTPUT projection)
- Predicate `false` is still CONDITION SUCCEEDED (`condition_result=false`)
- Attempt count 0

APPROVAL rules (authorable Plan checkpoint):

- local orchestration only until wait; zero Attempt / ToolCall / MCP
- `mcp_tool_version_id` null; valid `ApprovalStepConfigV1.approval_policy_id`
  referencing a current ACTIVE ApprovalPolicy
- root APPROVAL allowed; fan-in from zero or more dependencies allowed
- dependency barrier uses existing progression-complete semantics
  (SUCCEEDED, or FAILED/TIMED_OUT with `on_error ∈ {MARK_PARTIAL, CONTINUE}`;
  never through UNKNOWN_OUTCOME / fatal / FAIL_EXECUTION stop)
- after barrier + `when` true/absent:
  `PENDING → READY → WAITING_APPROVAL` + Execution `WAITING_APPROVAL` +
  lease clear + exactly one PENDING ApprovalRequest
- durable context schema: `approval_step_context.v1` with
  `approval_kind=AUTHORABLE_STEP`, plan_hash, ApprovalPolicy snapshot,
  and `upstream_evidence` (transitive Plan ancestors in Plan order:
  `step_key` / `step_type` / `status` / `condition_result` / `error_code` /
  `result_inline_hash` — raw TOOL results are never copied into context)
- at most one PENDING ApprovalRequest per Execution; simultaneously eligible
  APPROVAL Steps serialize by immutable Plan order
- authorable wait is an **Execution-level** checkpoint: it may freeze unrelated
  READY sibling branches; branch-local suspension is out of scope
- enter wait only at the orchestrator local-reconcile / wave-settled boundary
  (never while a remote TOOL wave is in flight)
- APPROVED → `EXECUTION_APPROVAL_RESUME` Outbox (same TX as decision);
  resume claim → fresh lease + APPROVAL `WAITING_APPROVAL → READY`;
  local reconcile then `READY → RUNNING → SUCCEEDED` with
  `result_inline={"approval_status":"APPROVED","approval_request_id":"<uuid>"}`
- REJECTED / EXPIRED are **mandatory-fatal** (ignore Step `on_error`):
  APPROVAL Step FAILED (`APPROVAL_REJECTED` / `APPROVAL_EXPIRED`),
  Execution FAILED; untouched PENDING → SKIPPED; unused READY TOOL → CANCELLED
- policy/context/upstream-evidence drift on decide or resume → fail closed
  (`APPROVAL_RESUME_PRECONDITION_FAILED`); no downstream MCP
- recovery limitation: WAITING_APPROVAL is durable and lease-free; APPROVED
  resume is Outbox-driven and idempotent; if the worker dies after resume
  before local APPROVAL SUCCEEDED, existing multi-Step recovery may remain
  fail-closed — never recreate an ApprovalRequest from historical APPROVED alone

Step `when` (optional Predicate AST) is runtime-supported for
TOOL / CONDITION / JOIN / APPROVAL:

- evaluate only after the Step dependency barrier is satisfied
- absent → proceed
- `true` → proceed (`condition_result=true` may be retained as gate evidence on
  non-CONDITION Steps; CONDITION then overwrites with its config Predicate result)
- `false` → `PENDING → SKIPPED`, `error_code=STEP_WHEN_FALSE`,
  `condition_result=false`, no Attempt/ToolCall/MCP/ApprovalRequest;
  `on_error` does not apply
- if CONDITION `when=false`, config Predicate is not evaluated
- if APPROVAL `when=false`, no ApprovalRequest is created

Conditional branch pruning (non-JOIN only):

- PENDING TOOL/CONDITION/APPROVAL whose any direct dependency has intentional
  conditional skip (`STEP_WHEN_FALSE` / `UPSTREAM_CONDITION_SKIPPED`) →
  `SKIPPED` + `UPSTREAM_CONDITION_SKIPPED` (no ApprovalRequest)
- apply recursively until the local graph stabilizes
- JOIN is not pruned this way; JOIN observes SKIPPED deps as terminal and applies
  its JOIN policy

JOIN rules:

- local orchestration only (no Attempt / ToolCall / MCP)
- barrier evaluation: evaluate only after all direct dependencies are terminal
  (SKIPPED is terminal)
- after barrier: evaluate JOIN `when` first; false → JOIN SKIPPED (no policy eval)
- policies: `ALL_SUCCESS` / `ALL_COMPLETE` / `ANY_SUCCESS`
- unsatisfied policy → Step FAILED `JOIN_POLICY_UNSATISFIED` + JOIN `on_error`
- early-release `ANY_SUCCESS` is out of scope

`Plan.limits.max_parallelism` is a **per-Execution runtime concurrency cap**:
`count(TOOL READY + TOOL RUNNING)` consumes slots under the Execution row lock.
CONDITION / JOIN / APPROVAL / `when` local work does not consume a remote slot.
Cross-Execution / `MCPServer.max_concurrency` global admission control is out of scope.

Wave fatal / fail-fast:

- DAG-wave ToolRunner uses `defer_execution_terminalization` so already-dispatched
  siblings can finish Phase C before Execution terminalization
- stop precedence: mandatory fatal / UNKNOWN_OUTCOME >
  FAIL_EXECUTION TIMED_OUT > FAIL_EXECUTION FAILED (Plan order tie-break)
- Predicate evaluation failures are mandatory-fatal (`PREDICATE_OPERAND_MISSING` /
  `PREDICATE_TYPE_MISMATCH` / `PREDICATE_EVALUATION_FAILED`); `on_error` does not
  override; untouched PENDING → SKIPPED (`UPSTREAM_EXECUTION_STOPPED`);
  unused READY TOOL → CANCELLED; lease clear
- fail-fast cleanup SKIPPED (`UPSTREAM_EXECUTION_STOPPED`) is distinct from
  intentional conditional SKIPPED

Multi-Step wait boundary:

- single-TOOL ToolPolicy Approval / MRTR WAITING_* behavior unchanged
- authorable APPROVAL Step may enter Execution-level WAITING_APPROVAL after the
  current remote wave has fully settled (local reconcile boundary)
- multi-Step TOOL + ToolPolicy.requires_approval enters Execution-level
  WAITING_APPROVAL: wave selects the first Plan-ordered READY approval TOOL
  and does not start additional new remote TOOL calls in that wave
- multi-Step MRTR remains fail-closed (`DAG_WAIT_UNSUPPORTED` / conservative
  UNKNOWN_OUTCOME for post-MCP MRTR). Branch-local MRTR suspension is deferred.

`completion.success_policy` (현재 유일한 값):

```text
ALL_REQUIRED
```

- every `required=true` Step SUCCEEDED (or intentionally conditionally SKIPPED
  with `STEP_WHEN_FALSE` / `UPSTREAM_CONDITION_SKIPPED`) and no MARK_PARTIAL
  failure → `SUCCEEDED`
- intentional conditional SKIPPED is neutral for required completion; fail-fast
  `UPSTREAM_EXECUTION_STOPPED` / unexpected SKIPPED / CANCELLED / FAILED /
  TIMED_OUT / UNKNOWN_OUTCOME remain non-success
- ≥1 SUCCEEDED and (MARK_PARTIAL failure or required CONTINUE failure) → `PARTIALLY_SUCCEEDED`
- ALL_REQUIRED unsatisfied with zero SUCCEEDED → `FAILED`
- `response_step_ids` are response-selection metadata only (not success criteria)
- JOIN policy does not replace Plan completion policy

Canonical branch pattern (no LLM):

```text
A TOOL → C CONDITION → PASS TOOL (when C.condition_result==true)
                     → FAIL TOOL (when C.condition_result==false)
                     → J JOIN(ALL_COMPLETE)
```

경계:

- one Celery/Execution task; not one task per Step
- duplicate orchestrator delivery seeing RUNNING TOOL under lease → `WAVE_IN_PROGRESS` NOOP
- Workflow/Schedule expired RUNNING recovery classifies the whole Execution
  before any MCP (non-LOOP DAG + flat FOR_EACH/WHILE LOOP checkpoints);
  unsafe/UNKNOWN sibling or LOOP-child evidence fail-closes with MCP 0.
  Nested LOOP / body APPROVAL remain unsupported. Expired CANCEL_REQUESTED
  multi-step recovery is cancellation-only terminalization (MCP 0).
- runtime Binding resolve unchanged for TOOL args; STEP_OUTPUT still requires
  SUCCEEDED source + exact Plan↔Step lineage; CONDITION `result_inline` is a
  valid STEP_OUTPUT source
- Predicate operand values for TOOL `when` are deterministic from pinned
  Plan/input/upstream evidence and are not duplicated into TOOL `resolved_input`
- dynamic Binding + ToolPolicy `requires_approval` / PLAN_CONFIRMATION combination
  remains fail-closed (single-TOOL LITERAL/SECRET_REF Approval path unchanged)
- Flat `FOR_EACH` and `WHILE` LOOP runtime is supported (body templates +
  iteration instances). Nested LOOP / body APPROVAL remain fail-closed
  (`LOOP_RUNTIME_UNSUPPORTED`) before any body MCP. See §9.5.

### 9.5 LOOP

지원 mode (Plan schema):

```text
FOR_EACH
WHILE
```

Runtime slice (this revision): **flat `FOR_EACH` and flat `WHILE`**. Nested
LOOP runtime and authorable APPROVAL inside a LOOP body remain deferred
(fail closed with `LOOP_RUNTIME_UNSUPPORTED` before body MCP).

LOOP Step persisted `config` (exact field set):

```json
{
  "mode": "FOR_EACH",
  "max_iterations": 10,
  "collection": { "kind": "PLAN_INPUT", "path": "/items" },
  "body_step_ids": ["process_item"]
}
```

```json
{
  "mode": "WHILE",
  "max_iterations": 10,
  "predicate": { "op": "eq", "left": { "...": "..." }, "right": { "...": "..." } },
  "body_step_ids": ["retry_step"]
}
```

규칙:

- `max_iterations`는 필수이며 `>= 1`이고 Plan `limits.max_loop_iterations`를 초과할 수 없다.
- `FOR_EACH`는 `collection`(Plan BindingValue) 필수, `predicate` 금지.
- `WHILE`는 `predicate`(Predicate AST) 필수, `collection` 금지.
- `body_step_ids`는 비어 있지 않은 고유 Step ID 목록이다.
- body Step은 동일 Plan의 top-level `steps`에 존재하며 LOOP 자신일 수 없다.
- body Step의 `depends_on`은 body 내부 Step 또는 해당 LOOP Step ID만 참조할 수 있다
  (LOOP가 body entry dependency).
- Loop body는 typed DAG scope다. nested LOOP는 Plan에서 허용하되 nesting depth ≤ 3;
  runtime execution of nested LOOP is deferred.
- unbounded LOOP는 금지한다.

#### Body templates vs runtime instances

A LOOP body Step in `plan.steps` is an **immutable template definition**, not an
initial top-level `ExecutionStep`.

Initial materialization creates ExecutionStep rows only for Plan Steps that are
**not owned by any LOOP body**. Body definitions remain in
`Execution.plan_snapshot` and are materialized into durable child rows per
iteration.

```text
parent_step_id = LOOP ExecutionStep.id
iteration_no   = 1..N
step_snapshot  = exact body Plan Step JSON
step_key       = loop:<parent_uuid_hex>:<iteration_no_6>:<sha256(template_id)>
```

Never reset/reuse one ExecutionStep row across iterations. Template identity is
recovered from `step_snapshot.id`, not by parsing `step_key`.

Non-LOOP plans still materialize exactly one ExecutionStep per Plan Step.

#### FOR_EACH collection / pinning

- Resolve collection via RuntimeBindingResolver on the LOOP parent (no
  `LOOP_CONTEXT` on the collection binding in this slice).
- Must be a JSON array/list; otherwise `LOOP_COLLECTION_TYPE_MISMATCH`
  (mandatory-fatal, no body MCP).
- Persist only safe control evidence on LOOP `resolved_input`:
  `{mode, collection_hash, collection_size}` — never the raw collection.
- Rebuild/verify hash+size whenever LOOP_CONTEXT is reconstructed; drift is
  mandatory-fatal.
- `collection_size > max_iterations` → known LOOP failure
  `LOOP_MAX_ITERATIONS_EXCEEDED` (respects LOOP `on_error`).
- Expanded runtime step budget (global across RUNNING FOR_EACH LOOPs):
  reserve remaining pinned children; WHILE does not reserve unknown future
  iterations (see below).
- Empty collection → LOOP `SUCCEEDED` with
  `{mode, iterations_completed:0, collection_size:0}`; no children / MCP.

#### WHILE pre-check / predicate history

WHILE is **pre-check**, not do-while:

```text
evaluate Predicate for candidate iteration 1
false → zero iterations → LOOP SUCCEEDED
true → materialize iteration 1 → body settles
→ evaluate Predicate for candidate iteration 2
...
```

Execution order on LOOP entry:

```text
dependency barrier → Step.when → WHILE config.predicate
```

`Step.when=false` → LOOP `SKIPPED` / `STEP_WHEN_FALSE` with no Predicate
evaluation, no iteration rows, no MCP. LOOP Step.when must not contain
`LOOP_CONTEXT` (no active iteration context yet).

Durable control evidence on LOOP `resolved_input` (exact shape):

```json
{
  "mode": "WHILE",
  "predicate_history": [
    {"next_iteration_no": 1, "evidence_hash": "<sha256>", "result": true},
    {"next_iteration_no": 2, "evidence_hash": "<sha256>", "result": false}
  ]
}
```

Rules:

- History is contiguous from `1..last evaluated candidate`; no duplicates.
- `result` is bool; `evidence_hash` is lowercase SHA-256 hex.
- Append-or-replay: existing entry N must match rebuilt hash + fresh result,
  else `RESOURCE_CONFLICT` (mandatory-fatal, no new MCP).
- Evidence hash binds plan_hash, candidate_iteration_no, input_snapshot hash,
  EXECUTION_CONTEXT hash, top-level ancestor evidence hashes, and previous
  iteration evidence hashes (not raw previous outputs).
- Initial Predicate false → history `1=false`, LOOP `SUCCEEDED` with
  `{mode, iterations_completed:0}`; no children / MCP.
- Ordering: evaluate Predicate first, then enforce `max_iterations`. Candidate
  `M+1=true` with `max_iterations=M` → persist gate then
  `LOOP_MAX_ITERATIONS_EXCEEDED` (no iteration M+1 rows). Candidate
  `M+1=false` → normal success with `iterations_completed=M`.
- Dynamic max_steps: before materializing candidate N,
  `len(current durable Steps) + len(body_step_ids) ≤ limits.max_steps`
  else `PLAN_LIMIT_EXCEEDED` (mandatory-fatal). Do not reserve
  `max_iterations * body_size` up front.
- Timeout checked before each candidate Predicate / next materialization;
  do not append a new history entry after timeout is detected.
- Pre-MCP: every WHILE child TOOL (including LITERAL-only) revalidates parent
  history gate for `child.iteration_no` (entry exists, `result==true`,
  evidence hash rebuild equality, Predicate reevaluation true).

#### LOOP_CONTEXT projection

FOR_EACH body instance (unchanged; no `previous_iteration`):

```json
{
  "loop_step_id": "<loop plan id>",
  "mode": "FOR_EACH",
  "iteration_no": 1,
  "index": 0,
  "item": {},
  "collection_size": 3
}
```

WHILE candidate / body instance:

```json
{
  "loop_step_id": "<loop plan id>",
  "mode": "WHILE",
  "iteration_no": 2,
  "index": 1,
  "max_iterations": 10,
  "previous_iteration": {
    "iteration_no": 1,
    "steps": {
      "check": {
        "status": "SUCCEEDED",
        "condition_result": null,
        "error_code": null,
        "result_inline": {"structured_content": {"done": false}}
      }
    }
  }
}
```

Candidate iteration 1 has `previous_iteration: null`. Projection is rebuilt
(not persisted wholesale). `previous_iteration.steps` keys are immutable body
template ids with exactly `{status, condition_result, error_code, result_inline}`
from durable evidence of iteration N-1 only.

WHILE parent Predicate may use `LOOP_CONTEXT` via an explicit runtime
`loop_context_override` (the sole exception to the body-instance rule). Top-level
non-WHILE Steps without override still reject `LOOP_CONTEXT`.

Allowed in LOOP body TOOL bindings, CONDITION predicates, and Step.when.
FOR_EACH collection and LOOP Step.when reject `LOOP_CONTEXT` statically.

#### Same-iteration STEP_OUTPUT

Inside a body instance, `STEP_OUTPUT(template_id)` resolves only the
same-`parent_step_id` + same-`iteration_no` source whose `step_snapshot.id`
matches. Cross-iteration STEP_OUTPUT is rejected — use `LOOP_CONTEXT`
`/previous_iteration/...` for previous WHILE body evidence. Outside-body
sources must be top-level transitive ancestors of the owning LOOP. Parent
WHILE Predicate must not reference LOOP body templates via `STEP_OUTPUT`.

#### Sequential iterations / parallelism / ErrorPolicy

- At most one active iteration per LOOP (no parallel iterations).
- Body DAG supports TOOL fan-out, CONDITION, Step.when, JOIN
  (`ALL_SUCCESS` / `ALL_COMPLETE` / `ANY_SUCCESS`); direct TOOL fan-in still
  requires JOIN.
- `Plan.limits.max_parallelism` is global per Execution (counts all TOOL
  READY+RUNNING including body children). LOOP/CONDITION/JOIN consume no remote
  slot. A WHILE body wave may run concurrently with unrelated top-level /
  other-loop TOOLs when slots permit.
- LOOP `timeout_seconds` is the total parent budget from `started_at` (not reset
  per iteration); exhaustion → `LOOP_TIMEOUT` + LOOP `on_error`.
- Known LOOP failures (`LOOP_MAX_ITERATIONS_EXCEEDED`, `LOOP_TIMEOUT`) respect
  LOOP `on_error` (`FAIL_EXECUTION` / `MARK_PARTIAL` / `CONTINUE`). Control-
  integrity / Predicate failures remain mandatory-fatal.
- ALL_REQUIRED aggregates top-level materialized Steps plus every dynamic body
  instance (template `required`/`on_error` from `step_snapshot`). Zero-iteration
  FOR_EACH / WHILE adds no body evidence.
- FOR_EACH parent result: `{mode, iterations_completed, collection_size}`.
- WHILE parent result: `{mode, iterations_completed}` (history/hashes stay in
  `resolved_input`).

#### Recovery (expired lease)

Same-lease duplicate orchestration reconstructs WHILE progress from
`predicate_history` + durable iteration child rows (never duplicate history
entries, recreate an existing iteration, rerun a terminal ToolCall, or
reinterpret a false gate as true).

Expired-lease recovery (Issue #117) validates durable FOR_EACH collection pins /
WHILE `predicate_history`, iteration topology, and every dynamic child lineage
before assigning one fresh Execution lease, then reuses `ExecutionOrchestrator`
LOOP reconciliation. Nested LOOP and body APPROVAL remain out of scope.

### 9.6 CONDITION / TOOL config (complex Plan)

CONDITION Step persisted `config`:

```json
{
  "predicate": { "op": "eq", "left": { "...": "..." }, "right": { "...": "..." } }
}
```

Complex/Workflow Plan의 TOOL Step persisted `config`:

```json
{
  "tool_version_id": "<uuid>",
  "bindings": {
    "location": { "kind": "PLAN_INPUT", "path": "/location" },
    "token": { "kind": "SECRET_REF", "secret_id": "<uuid>" }
  }
}
```

AgentRequest foundation TOOL config는 §9.1.1을 따르며 bindings는
`LITERAL` / `SECRET_REF`만 허용한다. Complex Plan TOOL bindings는
§8.2의 전체 BindingKind를 사용할 수 있다.

Step 공통 `when` 필드는 optional Predicate AST다(`null` 또는 생략 가능).
`when`이 있으면 Predicate AST 구조 검증을 통과해야 한다.

### 9.6.1 Workflow Execution policy snapshot

Manual Workflow Execution (`source_type=WORKFLOW_VERSION`) pins a multi-TOOL policy
snapshot distinct from AgentRequest single-TOOL shape:

```json
{
  "schema_version": "workflow_execution_policy.v1",
  "workflow_id": "<uuid>",
  "workflow_version_id": "<uuid>",
  "tool_steps": {
    "<plan_step_id>": {
      "tool_version_id": "<uuid>",
      "policy": { "tool_policy": {}, "approval_policy": null }
    }
  }
}
```

Runtime selects the pinned entry by immutable Plan TOOL template id
(`lineage.plan_step.id`), including LOOP body templates. Attempt / B2 / normal
retry read the Step-specific entry via a source-aware selector; AgentRequest
`Execution.policy_snapshot` shape is unchanged.

Mutable Tool authorization is source-aware: shared Tool/Server/User/Policy core
plus Agent (`AgentVersion` + `AgentToolGrant`) or Workflow (`workflow.execute` +
`WORKFLOW` grant + pinned WorkflowVersion ownership with status in
`{PUBLISHED, DEPRECATED}`). After Execution Creation, version supersession must
not invalidate pinned lineage; logical Workflow `ACTIVE` and current grants
remain revocable. ToolPolicy confirmation is unsupported for Workflow creation;
ToolPolicy Execution-level approval wait is supported for Workflow TOOL Steps
(and schedule-backed WorkflowVersion lineage) via the same ApprovalWaitService /
same-Execution resume path as AgentRequest single-TOOL.

### 9.7 Complex Plan static validation foundation

AgentRequest single-TOOL Validator(§11.1)와 별도로, Workflow multi-step 준비를 위한
**static complex-plan validator**는 다음만 수행한다.

```text
Step ID / type / typed config
dependency existence + DAG cycle
reachability / basic graph consistency
limits value hard bounds + max_steps vs step count + max_loop_iterations
JOIN policy
Predicate AST structure/operators
Plan BindingValue source references + JSON Pointer subset
STEP_OUTPUT transitive dependency ancestry (top-level)
LOOP body scope + nesting + max_iterations
```

`limits.max_parallelism` 의미:

- runtime concurrency cap이다. 미래 orchestrator가 동시에 실행하는 Step 수를
  최대 N으로 제한한다.
- DAG에서 동시에 ready일 수 있는 candidate 수가 `max_parallelism`보다 커도
  static validator는 그 이유만으로 거부하지 않는다.
- static validator는 설정된 `max_parallelism` 값이 system hard bound
  (`1 … 32`) 안에 있는지만 검사한다.

System hard bounds (configured limit values):

```text
max_steps             1 … 100
max_duration_seconds  1 … 3600
max_parallelism       1 … 32
max_loop_iterations   1 … 500
```

하지 않는 것:

```text
Execution / ExecutionStep 생성
MCP 호출
ApprovalRequest 생성
runtime predicate 평가
STEP_OUTPUT 값 resolve
parallel worker orchestration / ready-set scheduling
Workflow persistence / API / UI
AgentRequest Plan Generator를 complex plan 생성기로 확장
pinned ToolVersion.input_schema.required 존재 검사
```

WorkflowVersion `POST .../validate` / publish recheck는 static validator와 별도로
고정 `ToolVersion.input_schema.required`와 TOOL `config.bindings` 키 존재를 대조한다.
누락 시 `PLAN_BINDING_INVALID`(+ `step_id`, `details.missing_field`). Optional 필드는
강제하지 않으며, 허용 Binding kind의 구조 검사는 기존 static 규칙을 유지한다.

---

## 10. Predicate AST

허용 연산자:

```text
eq ne gt gte lt lte
in contains
exists is_null
and or not
```

Persisted recursive shape (flat `left/op/right` only 금지):

```json
{ "op": "eq", "left": { "kind": "STEP_OUTPUT", "step_id": "s1", "path": "/x" }, "right": { "kind": "LITERAL", "value": 1 } }
```

```json
{ "op": "exists", "operand": { "kind": "STEP_OUTPUT", "step_id": "s1", "path": "/x" } }
```

```json
{ "op": "not", "child": { "op": "is_null", "operand": { "kind": "PLAN_INPUT", "path": "/y" } } }
```

```json
{ "op": "and", "children": [ { "...": "..." }, { "...": "..." } ] }
```

의미:

| op | shape |
|---|---|
| `eq` `ne` `gt` `gte` `lt` `lte` `in` `contains` | `left` Binding + `right` Binding |
| `exists` `is_null` | `operand` Binding |
| `not` | single `child` Predicate |
| `and` `or` | non-empty `children` Predicate list |

상수/리터럴은 별도 bare value가 아니라 `LITERAL` Binding으로 표현한다
(`right: { "kind": "LITERAL", "value": … }`).

규칙:

- 임의 함수호출·정규식 코드·파일·network 접근 금지
- operand type 사전검증은 runtime 평가 단계에서 수행한다(static foundation는 구조/연산자/Binding 참조만)
- 존재하지 않는 path는 null과 구분되는 `MISSING` 처리(runtime)
- 평가 입력·결과를 Step 이력에 저장(runtime)

#### 10.0 Runtime Predicate evaluation

`RuntimePredicateEvaluator`는 immutable Execution/Plan/Step evidence만 사용한다
(DB write / MCP / LLM / SecretResolver / expression eval 금지).

MISSING vs null:

| op | MISSING | JSON null | other |
|---|---|---|---|
| `exists` | false | true | true |
| `is_null` | false | true | false |

Binary operators (`eq` `ne` `gt` `gte` `lt` `lte` `in` `contains`) with any
MISSING operand → fail closed `PREDICATE_OPERAND_MISSING` (never coerce MISSING
to null).

Type semantics (no implicit coercion):

- `eq` / `ne`: strict JSON-type-aware equality (`true != 1`, `"1" != 1`)
- `gt` / `gte` / `lt` / `lte`: number↔number or string↔string only
  (boolean is not a number)
- `in`: right operand must be an array; membership uses strict equality
- `contains`: string⊃string or array⊃value (no object-key semantics)
- `SECRET_REF`: `exists` → true, `is_null` → false; binary comparison rejected
  (`PREDICATE_TYPE_MISMATCH`); never resolve plaintext
- `LOOP_CONTEXT`: active FOR_EACH/WHILE body instance, or WHILE parent Predicate
  via explicit `loop_context_override` (else fail closed)

Logical short-circuit (persisted child order):

- `and` → first false stops (unevaluated operands are not resolved)
- `or` → first true stops
- `not` → negate child

Binding resolution for Predicates reuses Plan Binding kinds and immutable
lineage rules. Missing JSON Pointer → `MISSING` sentinel to the evaluator;
invalid STEP_OUTPUT lineage / non-SUCCEEDED source → fail closed (not MISSING).
TOOL Binding resolve still fails on missing path.

### 10.1 Plan BindingValue + JSON Pointer subset

Complex Plan에서 허용 BindingKind:

```text
LITERAL
PLAN_INPUT
STEP_OUTPUT
EXECUTION_CONTEXT
LOOP_CONTEXT
SECRET_REF
```

필드 contract:

| kind | required fields |
|---|---|
| `LITERAL` | `value` |
| `SECRET_REF` | `secret_id` (UUID) |
| `PLAN_INPUT` | `path` |
| `STEP_OUTPUT` | `step_id`, `path` |
| `EXECUTION_CONTEXT` | `path` |
| `LOOP_CONTEXT` | `path` |

`path`는 RFC 6901 JSON Pointer **subset**:

- 비어 있지 않은 string
- `/`로 시작
- `~` escape는 `~0` / `~1`만 허용
- 빈 token(`//`) 및 `#` fragment 금지
- 임의 expression / template 금지

`STEP_OUTPUT` static 규칙 (top-level / non-loop-body owning Step):

- `step_id`는 동일 Plan의 다른 Step ID여야 한다(존재 + 자기 참조 금지).
- `step_id`는 owning Step의 **transitive dependency ancestry**에 속해야 한다
  (`depends_on`을 재귀적으로 따라가 도달 가능한 upstream만 허용).
- forward / sibling / unordered 참조는 `PLAN_BINDING_INVALID`.
- TOOL bindings, Step `when`, CONDITION predicates 및 기타 top-level Predicate
  Binding에 동일 적용한다.
- runtime 값 resolve는 하지 않는다.
- LOOP body STEP_OUTPUT / `LOOP_CONTEXT` static rules now include same-loop
  ancestor ordering, top-level-ancestor-of-LOOP for outside-body sources, and
  rejection of top-level references to body templates (see §9.5 runtime).

---

## 11. Plan Validation

검증순서:

1. JSON Schema 및 schema version
2. Step ID·type·config
3. dependency 존재와 cycle
4. 도달 가능성·join/branch 구조
5. binding source/path/type
6. predicate operand type
7. loop nesting·iteration·parallelism 제한
8. ToolVersion·Server 상태
9. 사용자·Agent Tool 권한
10. ToolPolicy·ApprovalPolicy·timeout·retry
11. 전체 Step·duration·result budget
12. MCP transport/protocol capability

대표 오류:

```text
PLAN_SCHEMA_INVALID
PLAN_STEP_DUPLICATE
PLAN_DEPENDENCY_MISSING
PLAN_CYCLE_DETECTED
PLAN_BINDING_INVALID
PLAN_CONDITION_INVALID
PLAN_LIMIT_EXCEEDED
PLAN_TOOL_UNAVAILABLE
PLAN_PERMISSION_DENIED
PLAN_APPROVAL_REQUIRED
```

schema 구조 오류는 제한적으로 LLM repair를 허용할 수 있으나 권한·정책 위반은 repair로 우회하지 않는다.

대표 오류 (foundation 추가):

```text
PLAN_POLICY_INVALID
```

### 11.1 AgentRequest Plan Validator foundation

AgentRequest가 `VALIDATING`일 때 Plan Validator는 **latest durable `PlanGenerationRun`**만 복구한다.
과거 valid run fallback, Plan repair, LLM repair, Tool 재선택, Parameter 재구성, Approval Step 자동 삽입,
Execution/ApprovalRequest 생성은 하지 않는다.

검증 순서 (foundation):

```text
PlanGenerationRun / plan_hash / ExecutionPlanV1 재검증
→ ParameterBuildRun / binding projection 정합성
→ ToolRef projection
→ single-TOOL 또는 sequential READ_ONLY pair(tool_1→tool_2) AgentRequest foundation shape
→ DAG / dependency / limits
→ ToolVersion / Tool / Server current availability
→ requester Permission + MCP_TOOL ResourceGrant
→ AgentToolGrant ALLOW
→ MCPToolPolicy (필수) + timeout 정합성 (pair는 단계별)
→ ApprovalPolicy (requires_approval=true일 때; pair는 safe READ_ONLY만 허용)
```

decision precedence:

```text
structural corruption → FAILED
permission / policy / current availability → REJECTED
confirmation gate (grant 또는 ToolPolicy flag) → WAITING_CONFIRMATION + OPEN PLAN_CONFIRMATION
all pass → READY
```

confirmation already satisfied (same plan_generation_run_id + plan_hash + policy_snapshot +
ANSWERED PLAN_CONFIRMATION confirmed=true by requester)이면 새 Clarification을 만들지 않고 READY로 진행한다.

규칙:

- `requires_approval=true`는 `WAITING_CONFIRMATION`과 별개다. 유효한 ApprovalPolicy가 있으면 validation은 통과할 수 있다.
- ApprovalRequest / Step `WAITING_APPROVAL`은 Execution 단계에서 처리한다.
- ToolPolicy approval은 StepAttempt / ToolCall / MCP `tools/call` 이전에 `READY → WAITING_APPROVAL`로 진입한다. wait는 Attempt budget을 소비하지 않으며 worker lease를 해제한다.
- Decision(FNC-APR-003): ANY/ALL/QUORUM 집계, `approval.decide`+scope+self/comment 규칙, context_hash 재검증, APPROVED 시 `EXECUTION_APPROVAL_RESUME` Outbox(동일 TX). API는 RUNNING으로 올리지 않는다.
- Resume(FNC-APR-004): 동일 Execution + fresh lease, Step READY → McpToolRunner. Attempt 시작 전·B2 final pre-send에서 exact APPROVED evidence 재검증. approval은 mutable authz bypass가 아니다. 동일 context safe retry는 추가 승인 없이 진행 가능하다.
- Plan Validator `READY`는 **execution authorization token이 아니다**. Execution 생성 시 Permission/Grant/Tool state/policy를 다시 검증한다.
- `ToolPolicy.requires_confirmation` / `AgentToolGrant.requires_confirmation`만 confirmation source of truth다. `risk_class`만으로 confirmation을 강제하지 않는다.
- Generator의 ToolPolicy timeout fallback(30s)은 draft 생성 편의일 뿐 validation 성공을 의미하지 않는다. Validator 시점에 MCPToolPolicy가 반드시 존재해야 한다.

---

## 12. MCP Protocol 지원기준

### 12.1 Current `2026-07-28`

Current MCP는 stateless core를 기본으로 사용한다.

- 각 요청은 protocol version과 필요한 client metadata/capability를 자체적으로 전달한다.
- `server/discover`는 capability를 선조회하기 위한 **선택적 discovery 호출**로 사용한다.
- discovery를 지원하지 않는 Current Server도 직접 `tools/list` 등 self-describing 요청이 정상 동작하면 호환 가능하다.
- Streamable HTTP adapter는 해당 specification에서 요구하는 routing/version header를 SDK 기준으로 구성한다.
- Server→Client JSON-RPC 요청 채널에 의존하지 않는다.

Discovery mode는 다음으로 기록한다.

```text
EXPLICIT_DISCOVERY
INFERRED_CURRENT
LEGACY_HANDSHAKE
```

### 12.2 Legacy `2025-11-25` 이하

구형 Server는 `LegacyMCPAdapter`에서 다음 lifecycle을 관리한다.

```text
initialize
→ initialized notification
→ tools/list / tools/call
```

Legacy session과 server→client elicitation 등은 adapter 내부에서 normalized 계약으로 변환하며 Domain/Application에 노출하지 않는다.

### 12.3 MCP Capability 범위

Core 범위:

```text
tools/list
tools/call
progress/cancellation where supported
```

선택 기능:

```text
Tasks extension
MRTR input_required
legacy compatibility
```

Resources/Prompts는 capability 정보는 저장할 수 있으나 초기 Tool 후보검색의 core 범위에는 포함하지 않는다.

---

## 13. MCP Tool Discovery 및 Versioning

Discovery 흐름:

1. transport·URL·stdio manifest 보안검증
2. 인증 준비
3. Current optional discovery 또는 legacy handshake
4. `tools/list` pagination 전체 수집
5. schema·annotation·metadata 정규화
6. canonical descriptor hash 생성
7. added/changed/missing/unchanged diff 생성
8. 관리자 적용
9. embedding·영향분석·검증 Job 발행

Tool identity:

```text
Logical Tool = server_id + remote_name
Tool Version = 의미 있는 remote descriptor hash 변경 시 새 버전
Invocation Identity = immutable tool_version_id
```

---

## 14. MCP Tool 호출 계약

### 14.1 NormalizedToolCall

```json
{
  "server_id": "...",
  "tool_version_id": "...",
  "source_tool_name": "weather_lookup",
  "arguments": {"location": "서울"},
  "timeout_seconds": 30,
  "execution_id": "...",
  "step_execution_id": "...",
  "attempt": 1
}
```

### 14.2 NormalizedToolResult

```json
{
  "protocol_success": true,
  "tool_error": false,
  "content": [],
  "structured_content": {},
  "metadata": {},
  "task_handle": null,
  "raw_size_bytes": 1024,
  "duration_ms": 240,
  "truncated": false
}
```

Tool 업무 오류(`isError`)와 transport/protocol 오류를 분리한다. outputSchema가 있으면 `structured_content`를 검증하고 불일치 결과를 `SUCCEEDED`로 처리하지 않는다. `isError=true`는 `RESULT_TOOL_ERROR`로 Step/Attempt/ToolCall `FAILED`를 유지하면서, redaction·size-bound를 거친 diagnostic `result_inline`을 보존할 수 있다 (raw response 전체 저장 금지).

Factory-imported Tool의 `ToolVersion.output_schema`는 검토된 OpenAPI
HTTP 응답 **본문** 스키마로 유지한다. Factory Runtime이 외부에 광고하는
`tools/list.outputSchema`는 실제 `tools/call.structuredContent`와 일치하도록
`{ok, http_status, latency_ms, protocol_version, body?, body_text?, ...}`
객체 스키마이며, 검토된 본문 스키마는 `body` 속성에 포함한다.
Factory-specific ResultValidator는 이 본문만 검증하고, STEP_OUTPUT의
`/structured_content/body/...` 경로는 유지한다. Factory Discovery는
외부의 envelope 계약을 비교하되 CLEAN Apply 시 본문 스키마만 ToolVersion에
보존하여 중첩 envelope 재저장을 금지한다.

### 14.3 구현 위치 (MCP Tool Runner vertical slice)

Current MCP `tools/call` 요청/응답 매핑과 `NormalizedToolResult` 계약은 `backend/app/mcp/` 아래에 존재한다.

```text
app/mcp/current.py    — CurrentMCPClient.call_tool (tools/call 요청·응답 정규화;
                          NormalizedToolResult | NormalizedInputRequired)
app/mcp/contracts.py  — NormalizedToolResult, NormalizedInputRequired
app/mcp/errors.py     — MCPClientError, MCPResultTooLargeError 등 protocol/network/timeout 오류 분류
app/mcp/auth_headers.py — 인증 헤더 구성/redaction (Authorization 등 secret 로그 금지)
```

MCP Tool Runner vertical slice는 `tools/call` happy path, `isError` 업무오류, timeout(connect/read) 분류, 결과과대(`MCPResultTooLargeError`) 처리를 구현한다.

MRTR waiting-input foundation(PR #40):

```text
valid input_required
→ NormalizedInputRequired (requestState opaque; never logged / never in response_meta)
→ mcp_input_requests OPEN
→ ToolCall SUCCEEDED (round complete) + Attempt STARTED
→ Step/Execution WAITING_INPUT + lease clear
```

사용자 response / schema validation / reject / same-Execution resume / `inputResponses` / requestState echo / 다음 round는 PR #41에서 구현한다. malformed MRTR는 post-send `MCP_INVALID_INPUT_REQUIRED`(`outcome_unknown=true`)로 실패하며 WAITING_INPUT을 만들지 않는다.

`ToolPolicy.max_result_bytes` overflow while streaming a dispatched `tools/call` response raises `MCP_RESULT_TOO_LARGE` with `outcome_unknown=true` (post-send ambiguity; oversized body is not retained). Unsafe risk classes become Step/Attempt/ToolCall `UNKNOWN_OUTCOME` / Execution `FAILED`. Local `result_inline_max_bytes` overflow after a complete valid remote result remains `RESULT_TOO_LARGE_FOR_INLINE` and is not `UNKNOWN_OUTCOME`.

Plaintext credentials resolved for one invocation remain memory-only. Remote echoes of those values in `content` / `structuredContent` / `_meta` / JSON-RPC `error.message` / retained response headers are recursively replaced with `[REDACTED]` in persistence-bound fields; in-memory validation still uses the authentic remote value.

Runner 실행 경계(`app/execution/tool_runner.py`)는 network I/O 동안 DB transaction을 열지 않는다.

```text
Phase A / TX1
  lease·lineage 검증
  Attempt start 또는 replay preflight (`assert_current_tool_executable`)
  ToolCall STARTED durable commit
    ↓
Phase B1 (no DB TX)
  SECRET_REF / server auth secret materialize (memory-only)
    ↓
Phase B2 / short TX — final pre-send gate
  Execution lease·lineage 재검증
  current mutable authz/policy 재검증 (`assert_current_tool_executable`)
  prepared invocation-critical drift fail-closed
  (endpoint/auth/transport/remote_name 등; policy는 Execution.policy_snapshot equality)
    ↓
Phase B3 (no DB TX)
  CurrentMCPClient.call_tool
    ↓
Phase C / TX2
  fenced terminal finalize
  OR fenced MRTR WAITING_INPUT finalize (OPEN mcp_input_requests + lease clear)
```

Phase B2 reject 시 remote `tools/call`은 0회다. DB gate commit과 이후 socket write 사이의 절대적 linearizability는 보장하지 않는다. fresh path와 RESUME/TAKEOVER replay path 모두 동일 final gate를 통과한다.

---

## 15. MRTR 기반 실행 중 사용자 입력

Current `2026-07-28`의 실행 중 추가입력은 Multi Round-Trip Requests(MRTR)를 사용한다.

```text
tools/call
  ↓
resultType = input_required
  + inputRequests
  + opaque requestState
  ↓
persist mcp_input_requests (OPEN)
ToolCall network round = SUCCEEDED
StepAttempt remains STARTED
Tool Step / Execution = WAITING_INPUT
worker lease cleared
  ↓
사용자 입력 수집·schema 검증          ← PR #41
  ↓
원 요청 재호출                        ← PR #41
  + inputResponses
  + requestState echo
  ↓
complete result 또는 다음 input_required
```

규칙:

- `requestState`는 opaque 값으로 취급하고 LLM이 해석·변경하지 않는다.
- `requestState`는 전용 `mcp_input_requests.request_state`에만 저장한다. ToolCall `request_meta`/`response_meta`, Attempt/Step/Execution result·error, 로그, 일반 API/UI에 두지 않는다.
- 최대 round 수와 전체 Step timeout을 둔다. Step timeout은 MRTR wait를 포함한 총 예산이며 `started_at`을 리셋하지 않는다.
- input_required는 transient MCP error가 아니며 safe retry / Celery retry / 새 Attempt를 만들지 않는다.
- input request가 secret·외부 URL 이동·금지 데이터 입력을 요구하면 정책으로 차단한다(response path, PR #41).
- UI에는 MCP Server가 요청한 입력임을 명확히 표시한다.
- Legacy elicitation은 `LegacyMCPAdapter`에서 동일한 `WAITING_INPUT` 내부 상태로 normalize한다(후속).

PR #41 경계: OPEN→ANSWERED/REJECTED, `EXECUTION_MRTR_RESUME` Outbox, same-Execution claim,
`inputResponses` + exact `requestState` echo, multi-round OPEN, minimal Input API/UI.

---

## 16. Tool 위험도 및 재시도

Canonical `risk_class`:

| 값 | 의미 | 자동 재시도 | 기본 승인 |
|---|---|---:|---:|
| `READ_ONLY` | 외부 상태 변경 없음이 검증됨 | 일시 오류에 가능 | 선택 |
| `IDEMPOTENT_WRITE` | 같은 idempotency key로 중복효과 없음 | 조건부 가능 | 정책 |
| `NON_IDEMPOTENT_WRITE` | 중복 호출 시 추가효과 가능 | 기본 금지 | 권장/필수 정책 |
| `DESTRUCTIVE` | 삭제·전송·배포 등 복구 어려움 | 금지 | 필수 |
| `UNKNOWN` | 검증되지 않음 | 금지 | 필수 또는 사용자 확인 |

`risk_level`, `WRITE`, 별도 `idempotency_class`는 API의 canonical 필드로 사용하지 않는다.

정책 우선순위:

1. System hard policy
2. ToolPolicy
3. Tool 검증결과
4. MCP annotation
5. Agent request risk hint

timeout 후 결과가 불명확한 non-idempotent 호출은 `UNKNOWN_OUTCOME`으로 종료하고 자동 재호출하지 않는다.

MCP Tool Runner 정상 경로 bounded retry(현재): `READ_ONLY` + `retryable` MCP 실패만, pinned `max_attempts`(총 Attempt 수)와 Step 총 timeout 예산 내에서 Execution Engine이 새 Attempt/ToolCall을 만든다. Celery MCP retry가 아니며, `UNKNOWN_OUTCOME`·unsafe risk·non-null `backoff_policy`(스키마 미정의)는 자동 재시도하지 않는다. `IDEMPOTENT_WRITE` 정상 경로 자동 retry는 원격 idempotency 계약이 정의되기 전까지 fail-closed이다.

---

## 17. Cancellation, Progress, Tasks

### Progress

MCP progress는 `execution.step.progress` event로 normalize한다. progress 비율을 알 수 없는 경우 임의 백분율을 만들지 않는다.

### Cancellation

협력적 취소 (Current MCP에 remote `tasks/cancel` / `tools/cancel` 없음 — invent하지 않음).

1. `cancel_requested_at`(+ optional by/reason)를 기록한다.
2. STARTED ToolCall이 없으면 immediate `CANCELLED`; 있으면 `CANCEL_REQUESTED`로 lease를 유지한다.
3. B2 final pre-send gate에서 `CANCEL_REQUESTED`면 MCP=0으로 prepared Attempt/ToolCall/Step을 CANCELLED 처리한다.
4. 이미 send boundary를 넘긴 원격 호출은 정확히 1회 정산한다 (성공 증거 보존; `UNKNOWN_OUTCOME`은 Execution `FAILED` 유지).
5. 취소 후 신규 Step / Attempt / SAFE_RETRY / downstream MCP를 시작하지 않는다.
6. 이미 전송된 호출이 valid `input_required`를 반환해도 WAITING_INPUT/OPEN MCPInputRequest를 열지 않는다 — ToolCall 라운드 SUCCEEDED + Attempt/Step CANCELLED.
7. `UNKNOWN_OUTCOME` / mandatory fatal은 취소보다 우선하여 Execution `FAILED`를 유지한다 (CANCELLED로 숨기지 않음).
8. Recovery는 `CANCEL_REQUESTED`를 ordinary RUNNING retry candidate로 선택하지 않는다. expired `CANCEL_REQUESTED` lease는 cancellation-only recovery가 durable evidence로 terminalize한다(MCP 0 / 새 Attempt 금지 / STARTED ToolCall → UNKNOWN_OUTCOME + Execution FAILED).
9. `apply_cancellation_locked`는 caller TX ownership을 가정하며 commit하지 않는다 (Schedule REPLACE 조합용).
10. 이 원시는 Schedule `overlap_policy=REPLACE`의 선행 조건이며 REPLACE 자체는 후속 PR.

### Tasks extension

Server가 Tasks를 지원하면 remote task handle을 영속 저장하고 Worker를 장시간 점유하지 않는 polling으로 처리한다. 재시작 후 handle에서 polling을 복구한다.

---

## 18. Prompt Injection 및 데이터 흐름 통제

| 위협 | 통제 |
|---|---|
| 악성 Tool 설명 | untrusted metadata, hard filter, 관리자 검토 |
| Tool 결과의 추가 실행 지시 | data로 취급, 새 Plan과 권한검증 필요 |
| 권한 없는 Tool 노출 | 검색 전 SQL hard filter |
| Cross-server 데이터 유출 | source→target binding, 민감도, 정책 기록 |
| SSRF/redirect | URL·DNS·IP·redirect·egress 검증 |
| stdio command injection | manifest ID만 허용, shell 금지 |
| Credential leakage | Secret host 보관, LLM/Plan 미노출 |
| 대형 결과 DoS | byte/time/content 제한, Object Storage |
| 승인 우회 | Tool 직전 Permission·snapshot hash 재검증 |

---

## 19. 최종 응답 계약

```json
{
  "status": "SUCCEEDED",
  "summary": "서울은 비 가능성이 있어 우산을 준비하는 것이 좋습니다.",
  "facts": [],
  "step_references": ["lookup_weather"],
  "warnings": [],
  "failed_steps": [],
  "partial_side_effects": []
}
```

응답 규칙:

- 실제 Execution/Step 상태가 status 원본이다.
- LLM이 실패를 성공으로 변경할 수 없다.
- 부분성공과 외부 side effect를 명확히 표현한다.
- 실행되지 않은 사실을 실행결과처럼 생성하지 않는다.
- 권한 없는 raw result와 secret을 포함하지 않는다.
- Response Composer 장애 시 deterministic fallback을 제공한다.

---

## 20. 평가 계약

평가 metric:

```text
Candidate Recall@K
Top-1 Tool Mapping Accuracy
Safe Deferral Rate
False Auto-Execution Rate
Argument Accuracy
Plan Validity
Scenario Completion Rate
```

평가 snapshot에는 최소 다음을 기록한다.

- dataset version/hash
- Tool Registry snapshot
- AgentVersion
- Prompt/schema version
- LLM/Embedding Provider와 model
- selection threshold
- code commit SHA
- 실행환경과 시각

세부 목표와 KPI 증적은 `09-test-strategy.md`를 따른다.

---

## 21. 주요 Port 계약

```python
class ToolRetrieverPort(Protocol):
    async def retrieve(self, request, access_scope, settings): ...

class PlanValidatorPort(Protocol):
    async def validate(self, plan, context): ...

class MCPClientPort(Protocol):
    async def discover_server(self, config): ...  # optional capability discovery
    async def list_tools(self, config): ...
    async def call_tool(self, call): ...
    async def resume_input_required(self, call, input_responses, request_state): ...
    async def cancel(self, handle): ...

class LLMProviderPort(Protocol):
    async def structured_generate(self, request): ...
```

Port input/output은 MCP SDK 객체가 아니라 MCPFlow 내부 typed contract를 사용한다.

---

## 22. 변경 통제

다음 항목 변경 시 반드시 `05`, `06`, `07`, `09`를 함께 검토한다.

- Agent Request 상태
- StructuredRequest schema
- Execution Plan schema 또는 Step Type
- Binding Type/Predicate 연산자
- Tool `risk_class`
- MCP protocol adapter 동작
- MRTR 처리방식

새로운 Domain enum이나 Step Type이 필요하면 코드에서 먼저 추가하지 않고 설계 변경을 선행한다.
