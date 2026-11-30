# MCPFlow Server Deployment Runbook

이 문서는 기존 **Traefik Docker provider + label 기반 Reverse Proxy**가 운영 중인 Linux 서버에 MCPFlow를 배포하는 절차를 정의한다.

서버 배포는 `compose.yaml` + `compose.server.yaml` 조합을 사용한다. 저장소에 포함된 embedded/file-provider Traefik은 서버 배포에서 기동하지 않는다.

## 1. 사전 조건

서버에는 다음이 준비되어 있어야 한다.

- Docker Engine
- Docker Compose v2 (`docker compose`)
- Python 3 (server secret ensure — 누락 secret 추가 생성 시 사용)
- 기존 Traefik 컨테이너
- Traefik Docker provider 활성화
- Traefik이 연결된 external Docker network
- 사용할 HTTPS entrypoint와 certificate resolver
- 서비스 도메인의 DNS가 해당 서버를 가리키도록 설정

MCPFlow의 PostgreSQL, Redis, Object Storage, worker, outbox는 외부 Traefik network에 연결하지 않는다. 외부 Traefik network에는 `frontend`와 `api`만 연결한다.

## 2. 배포 파일

```text
compose.yaml             공통 서비스/네트워크/볼륨 계약
compose.local.yaml       로컬 개발용 hot reload/진단 포트
compose.server.yaml      기존 외부 Traefik 연계 서버 배포 override
scripts/deploy.sh        서버 배포 진입점
.env.server              서버 비민감 배포 설정, 자동 생성, Git 제외
infra/secrets/server/    서버용 secret 파일, 자동 생성, Git 제외
```

서버에서 `compose.local.yaml`을 함께 사용하지 않는다.

## 2.1 수동 운영 이미지 pin 보호

운영 계정의 `~/.local/share/mcpflow/deploy` 경로가 존재하거나, Docker의 `mcpflow` 프로젝트 컨테이너(정지 포함)가 현재 저장소의 `compose.yaml,compose.server.yaml` 이외의 Compose config-files 계보를 사용하면 `deploy`, `--reconfigure`, `--restart`, `--down`은 설정 변경 전에 중단한다. Docker 조회 실패, 라벨 누락도 차단한다. 경로의 존재 자체를 보수적인 수동 운영 표식으로 간주하며 과거 롤백 파일만 남아 있어도 자동 해제하지 않는다.

`--status`, `--logs`, `--help`는 기존 조회 동작을 유지한다. 이 보호는 현재 스크립트의 진입점에 한정되며 이전 버전 스크립트나 직접 Docker 명령을 보호하지 않는다. 수동 운영 중에는 승인된 서비스 단위 override 절차를 사용하고, 차단을 우회하려고 파일/라벨을 삭제하지 않는다. 별도의 정합화 검증 후 표준 배포 전환을 승인받는다.

## 3. 최초 배포

PR/branch 또는 배포 대상 revision을 checkout한 뒤 저장소 루트에서 실행한다.

```bash
./scripts/deploy.sh
```

최초 실행 시 다음 값을 입력한다.

| 항목 | 필수 여부 | 기본값 |
|---|---|---|
| Service domain | 필수 | 없음 |
| Traefik Docker network | 선택 | `traefik` |
| Traefik HTTPS entrypoint | 선택 | `websecure` |
| TLS certificate resolver | 선택 | `letsencrypt` |
| Deployment environment | 선택 | `pilot` |
| Log level | 선택 | `INFO` |
| API docs enabled | 선택 | `false` |
| Image tag | 선택 | 현재 Git short SHA |
| Execution lease seconds | 선택 | `60` |

선택 항목은 Enter 입력 시 기본값을 사용한다.

예시:

```text
MCPFlow server deployment configuration

Service domain (required, e.g. mcpflow.example.com): mcpflow.example.com
Traefik Docker network [traefik]:
Traefik HTTPS entrypoint [websecure]:
TLS certificate resolver [letsencrypt]:
Deployment environment [pilot]:
Log level [INFO]:
API docs enabled (true/false) [false]:
Image tag [a1b2c3d]:
Execution lease seconds [60]:
```

설정은 `.env.server`에 저장되고 secret 값은 저장하지 않는다.

## 4. Secret

`./scripts/deploy.sh`는 매 배포마다 `infra/scripts/generate_local_secrets.py`
를 `--dir infra/secrets/server`로 호출한다. 생성기는 **`--force` 없이**
동작하므로:

- 이미 있는 secret 파일 값은 덮어쓰지 않는다
- 디렉터리가 비어 있지 않은 기존 설치에서도, 누락된 파일만 추가 생성한다
  (예: 이전 5개 secret만 있는 서버에 `secret_master_key` 추가)

필수 server secret 목록:

```text
postgres_admin_password
postgres_migration_password
postgres_app_password
minio_root_user
minio_root_password
secret_master_key
```

`secret_master_key`는 AES-256-GCM master key(standard base64, 32 bytes)이며
`worker`만 `/run/secrets/secret_master_key`로 mount한다. Secret 값은 배포
로그에 출력하지 않는다.

### Master key 주의

- 최초 생성·백업은 지원한다. 키를 안전한 별도 위치에 보관한다.
- `secret_records`가 해당 키로 암호화된 동안 키를 교체/삭제하지 않는다.
- 키 파일만 바꾸고 `worker`를 재시작하는 것으로는 회전되지 않는다
  (기존 ciphertext가 읽히지 않는다).
- local `--force`는 postgres/minio 자격증명만 재생성하며 **기존
  `secret_master_key`는 덮어쓰지 않는다**.
- 향후 회전은 old key decrypt → new key re-encrypt가 필요하며, PR #30에는
  자동 회전이 없다. DB volume reset은 회전 수단이 아니다.

`.env.server`와 `infra/secrets/server/`는 Git 대상이 아니다.

## 5. 배포 순서

`./scripts/deploy.sh`는 다음 순서를 수행한다.

```text
Docker / Docker Compose 확인
→ external Traefik network 확인
→ server 설정/secret 확인
→ docker compose config 검증
→ backend/frontend image build
→ PostgreSQL / Redis / Object Storage 기동
→ dependency health 확인
→ Alembic migration one-shot
→ migration exit code 0 확인
→ API / Worker / Outbox / Frontend 기동
→ runtime health 확인
→ https://<domain>/health/ready smoke test
```

Migration이 실패하면 API/worker/outbox/frontend rollout을 진행하지 않는다.

## 6. Traefik Routing

`compose.server.yaml`이 Docker label로 다음 routing을 등록한다.

```text
https://<host>/api/v1
https://<host>/api/v1/*
https://<host>/health
https://<host>/health/*
    → api:8000

https://<host>/*
    → frontend:8080
```

API/health router priority는 100, frontend catch-all priority는 1이다.

Path boundary는 `/api/v1` 및 `/api/v1/`, `/health` 및 `/health/`만 매칭하도록 정의한다. `/api/v10` 같은 경로가 API router에 잘못 매칭되지 않아야 한다.

TLS 종료와 인증서 발급은 기존 서버 Traefik이 담당한다. `MCPFLOW_TRAEFIK_ENTRYPOINT`와 `MCPFLOW_TRAEFIK_CERTRESOLVER` 값은 서버 Traefik 설정과 일치해야 한다.

## 7. 재배포 및 운영 명령

기존 설정을 사용한 재배포:

```bash
./scripts/deploy.sh
```

설정을 다시 입력하고 재배포:

```bash
./scripts/deploy.sh --reconfigure
```

상태 확인:

```bash
./scripts/deploy.sh --status
```

주요 서비스 로그:

```bash
./scripts/deploy.sh --logs
```

API/worker/outbox/frontend 재시작 후 health/smoke 확인:

```bash
./scripts/deploy.sh --restart
```

서비스 중지:

```bash
./scripts/deploy.sh --down
```

`--down`은 named volume을 삭제하지 않는다. PostgreSQL/Redis/Object Storage volume 삭제는 일반 배포 절차에 포함하지 않는다.

## 8. 배포 후 확인

최소 확인 항목:

```text
migration     Exited (0)
postgres      healthy
redis         healthy
object-storage healthy
api           healthy
frontend      healthy
worker        running
outbox        running
```

HTTPS 확인:

```bash
curl -fsS https://<domain>/health/live
curl -fsS https://<domain>/health/ready
```

Traefik에서 API router와 frontend router가 같은 host에 등록되고, API router가 더 높은 priority를 갖는지 확인한다.

## 9. 보안/운영 원칙

- 서버 배포에서 MCPFlow 자체 Traefik 컨테이너를 기동하지 않는다.
- PostgreSQL, Redis, Object Storage admin port를 host에 publish하지 않는다.
- `frontend`와 `api`만 external Traefik network에 연결한다.
- Secret을 `.env.server`, Git, Docker image layer에 저장하지 않는다.
- deployment 전에 DB/Object Storage의 복구 지점을 운영 정책에 따라 확인한다.
- destructive migration 또는 volume 삭제는 `deploy.sh`에서 자동 수행하지 않는다.
- 운영 장애 시 migration/runtime 로그와 기존 Traefik 로그를 함께 확인한다.

## 10. 수동 Compose 진단

배포 스크립트가 사용하는 Compose 조합은 다음과 같다.

```bash
docker compose \
  --env-file .env.server \
  -f compose.yaml \
  -f compose.server.yaml \
  config
```

서버에서 별도 진단이 필요한 경우 이 조합을 기준으로 한다.


## OPS-02 자동 백업 운영

### OPS-02 자동 백업

- 운영 계정의 `~/mcpflow-ops-backups/auto` 전용 디렉터리, 매일 04:30 KST user timer(미실행분 즉시 재실행하지 않음). 설치/활성화 및 최초 백업은 별도 승인 후 수행한다.
- PostgreSQL custom dump + roles-only, mcpflow-factory 버킷 mirror, .env.server, 서버 secret 6종, base/server Compose, 수동 배포 YAML pin 및 컨테이너 image/lineage manifest를 포함한다. Redis broker 및 Docker 이미지 본체는 포함하지 않는다.
- 전체 tar를 OpenSSL AES-256-CBC PBKDF2(iterations 200000)로 암호화한다. 외부 키 파일 `~/.config/mcpflow/backup.key`(운영 계정 전용 0600, 충분한 무작위 키)를 별도 안전하게 준비하고 오프사이트에 보관한다. 키는 자동 생성/회전하지 않는다.
- SHA256, pg_restore TOC, object tar 구조, 암호화 round-trip 검증 후 atomic rename/verified.ok. SHA256은 손상 검출용이며 악의적 변경에 대한 인증을 제공하지 않는다.
- flock으로 자동 백업 중복 방지, 정상 완료 후 최근 14개 일별 날짜 및 추가 4개 ISO 주별 최신본 보존. 수동/레거시/미검증/손상 백업은 자동 삭제하지 않는다. 정상 실패는 staging 정리, 강제 종료 잔여 staging(평문 가능)은 관리자가 확인 후 안전하게 처리한다.
- DB와 Object Storage 사이의 원자적 시점 일관성은 보장하지 않는다. mirror는 객체 파일 표현/복구 제약을 검증해야 하며, 이미지 본체/키/백업의 외부 보관과 격리 복구 훈련이 별도 필요하다. 복구 성공은 백업 성공과 별도 판정한다.

템플릿: `infra/systemd/mcpflow-backup.service`, `infra/systemd/mcpflow-backup.timer`. 운영 적용 전 격리된 모의 테스트와 서버 preflight로 명령, 권한, 저장 경로, mc 지원, 스케줄 충돌, 키 보관을 검증한다. 승인된 설치 후 user systemd의 unit 상태 및 journal에서 MCPFLOW_AUTO_BACKUP_PASS/FAIL을 확인한다. 백업 스크립트는 지정 컨테이너의 데이터만 읽으며 배포 스크립트를 호출하지 않는다.

### MinIO 객체 아카이브 호환성

MinIO 컨테이너에는 tar 실행 파일이 필요하지 않다. 지정 컨테이너의 고유한 0700 임시 디렉터리에서 mc mirror로 mcpflow-factory 객체만 수집한 뒤 `docker cp <container-id>:<temporary-directory>/objects -`의 Docker daemon 아카이브 스트림을 호스트의 private staging에 저장한다. mc 설정/인증정보 디렉터리는 복사하지 않는다. 정상·오류 모두 해당 임시 경로만 정리하며 실패 시 백업 확정 및 retention을 수행하지 않는다. 강제 종료·컨테이너 장애로 정리에 실패하면 임시 파일이 남을 수 있으므로 관리자가 해당 경로를 확인 후 안전하게 정리한다. 운영 적용 전 비민감 임시 fixture를 사용하여 실제 Docker cp 스트림의 objects 루트와 파일 내용을 검증한다. 이미지 변경·패키지 설치·재시작은 필요하지 않다.
