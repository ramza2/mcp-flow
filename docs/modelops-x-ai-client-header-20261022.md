# ModelOps Gateway X-AI-Client 적용 준비 — MCPFlow

**적용 범위:** MCPFlow Backend OpenAI-compatible 공통 모델 클라이언트

**현상:** MCPFlow에 사용할 ModelOps 서비스 키가 2026-10-22 프로젝트 대화로 전달되었습니다. **키 값은 코드·문서·테스트·PR에 보관하지 않으며 서버 환경변수에도 아직 적용하지 않았습니다.** MODELOPS_CLIENT_KEY를 비워두면 기존 요청에는 새 헤더가 붙지 않습니다. 실제 운영 반영과 호출 검증은 별도 승인 후 진행합니다.

## 준비된 동작

- app/model_provider/openai_compatible.py의 공통 HTTP 헤더 생성기가 환경변수의 실제 키를 읽어 X-AI-Client 헤더에 전달합니다.
- HTTPS https://modelops-gateway.openlink.kr 의 표준 443포트 요청에만 적용합니다. 임의 외부 OpenAI-compatible 서버에 프로젝트 키를 전달하지 않습니다.
- LLM JSON 생성, Embedding 생성, LLM 연결 점검, Embedding 연결 점검의 네 호출 경로에 동일한 헤더를 적용합니다.
- 값이 없거나 비어 있으면 기존 요청을 유지하며 X-AI-Client는 생략합니다.
- 헤더 값은 CR/LF 주입 방지를 위해 영문/숫자로 시작하는 1~128자리 A-Z a-z 0-9 . _ -만 허용합니다. 잘못된 형식은 HTTP 요청 전에 거부합니다.
- X-AI-Client는 **시스템 식별자**이며 Authorization 인증키와 별개입니다. Bearer Credential Secret 로직은 변경하지 않습니다.
- Base URL, Alias qwen3-14b/qwen25-vl/bge-m3, JSON/Streaming/Timeout/Embedding 차원은 변경하지 않습니다.
- Compose Backend 환경변수로 선택적 설정을 전달합니다. deploy.sh --reconfigure를 실행해도 기존 등록값을 유지합니다.

## 서비스 키 발급 후 적용

1. 사내 ModelOps 관리자 http://192.168.10.104:18081/clients 에서 AI 사용 시스템 → 신규 시스템 등록을 진행합니다.
2. **프로젝트 대화에서 이미 발급된 MCPFlow 전용 서비스 키**를 사용합니다. 식별자는 이 문서·Git 이력에 기록하지 않고 운영환경 변수로만 관리합니다.
3. **머지 및 배포에 대한 별도 승인 후**, 서버 ~/mcp-flow/.env.server에 MODELOPS_CLIENT_KEY를 적용합니다. 실제 값은 Git에 올리지 않습니다.
4. 서버에서 ./scripts/deploy.sh deploy 실행으로 백엔드 컨테이너를 재생성하고 환경변수를 반영합니다. docker compose restart만으로는 새로운 컨테이너 환경변수가 적용되지 않습니다.
5. 운영의 기존 Backend 기능으로 최소 호출 검증 후 ModelOps 관리자 화면에서 해당 서비스 ID로 집계되는지 확인합니다.

**이번 작업에서는 서비스 키가 전달되었더라도 PR Draft 검증만 수행합니다.** 머지·서버 환경변수 변경·재배포·실제 ModelOps 요청은 별도 승인 전까지 실행하지 않습니다.

## 네트워크 없는 회귀 테스트

- 미설정 시 헤더 생략
- LLM/Embedding/연결검사 4종에 정확한 식별 헤더 (VLM alias qwen25-vl의 텍스트 JSON Chat 경로 포함)
- 외부·위장 호스트·HTTP·비표준 포트에 헤더 미전송
- 잘못된 키는 요청 전에 차단
- 요청 Body의 모델명, JSON 파라미터, 응답 계약 불변

**CI 성공은 실키 발급이나 운영 등록/추적 성공의 증명이 아닙니다.**

## 현재 VLM 연계 범위

MCPFlow의 현재 모델 제공자 모듈에는 이미지 입력을 받는 별도의 VLM 전용 기능이 없습니다. 등록된 모델명을 qwen25-vl로 지정한 **텍스트/JSON Chat 호출**은 공통 어댑터를 사용하므로 헤더가 전달됩니다. 향후 이미지 기반 VLM 요청을 추가하는 경우에도 이 공통 모델 제공자 계층을 통해 호출하도록 구성해야 합니다. 멀티모달 메시지 전송을 이번 헤더 작업에서 신규 구현하거나 테스트 완료로 주장하지 않습니다.

## SEC-02B1-F2 — Gateway Bearer 인증 호환성

- 신규 `MODELOPS_API_KEY`는 기본 미설정이다. 실제 값은 승인 후 운영 환경에서만 주입하며 Git, API 응답, 로그, DB Model Profile에 저장하지 않는다.
- API, Worker, Agent Schedule Planner의 세 AI 호출 프로세스만 Compose에서 전달한다. 기존 X-AI-Client 설정과 기타 서비스는 그대로 유지한다.
- 설정된 Base URL과 정규화한 실제 요청 URL 모두 정확한 HTTPS Gateway Origin(기본 포트 또는 443)이어야 전용 Key 및 식별 헤더를 사용한다. 다른 Provider의 기존 Secret 기반 인증은 유지한다. Gateway Key를 다른 Origin의 Profile 인증으로 재사용하거나 서로 다른 Gateway 인증 값이 충돌하면 비재시도 AUTH 오류로 거부한다.
- 명시된 Secret ID 해석 실패는 기존 CREDENTIAL_UNAVAILABLE로 유지한다. 환경변수 Key로 우회하지 않는다. 기존 Secret Store/권한/Model Profile 계약은 변경하지 않는다.
- 공통 Adapter의 네 호출(LLM JSON, Embedding, LLM models 조회, Embedding 연결 점검) 모두 Redirect를 추적하지 않고 비-2xx를 실패로 처리한다. 주입 HTTP Client의 기본 Authorization/식별 헤더 및 인증 설정으로 명시적 정책을 우회하지 않는다. 401/403은 기존 비재시도 AUTH, 5xx는 기존 재시도 가능 HTTP 분류를 유지한다. 오류 메시지에 응답 원문 및 원본 예외 체인을 포함하지 않는다.
- 활성화 전 운영 서비스별 Profile의 Secret 참조와 상위 재시도/스케줄 정책을 확인한다. 기존 Agent/Execution/Tool 인증 및 승인 계약은 변경하지 않는다. 실제 Key 발급·운영 적용·OBSERVE/ENFORCE 전환은 별도 승인 대상이다.
