# 07 AI Agent Security: 서명된 실행 범위와 도구 호출 경계

## 이걸 해본 이유

[Google Cloud의 Agent 기반 인프라 보안 글](https://cloud.google.com/blog/topics/systems/using-ai-agents-to-secure-google-infrastructure/)(2026-09-18)을 읽고 Agent에게 도구를 연결할 때 어디서 멈추게 할지를 먼저 만들어 봤다. 이후 [Microsoft Execution Containers](https://blogs.windows.com/windowsdeveloper/2026/10/07/microsoft-execution-containers-policy-driven-containment-for-ai-agents/)(2026-10-07)를 보며 Agent ID와 파일·네트워크 경계도 같은 게이트에 넣었다.

[ServiceNow의 AI Passport 발표](https://newsroom.servicenow.com/press-releases/details/2026/ServiceNow-advances-its-operational-harness-for-enterprise-AI-with-AI-Passport-and-expanded-governance-capabilities/default.aspx)(2026-10-15)는 Agent와 MCP 서버가 실행 시점에 허가 범위를 증명하고, 범위를 벗어나면 제한하거나 중단하는 구조를 설명한다. 제품을 재현할 수는 없지만, 문자열 Agent ID만 믿던 기존 실습은 약하다는 점이 분명했다.

새 랩을 만들지 않고 기존 게이트를 고쳤다. 로컬 HMAC 서명을 붙인 테스트 Passport에 Agent ID와 허용 도구 목록을 넣고, 서명 변조·범위 초과·폐기된 Identity를 실제 도구 실행 전에 거부하는지 확인했다.

## 확인하려던 것

1. 서명된 Passport가 없거나 변조되면 도구 실행 전에 멈추는가?
2. 유효한 Passport라도 담긴 도구 범위를 넘거나 Identity가 폐기되면 거부되는가?
3. 유효한 Identity 안에서도 파일·통신·예산·쓰기 승인을 계속 제한할 수 있는가?

## 게이트를 만든 방법

[policy.json](policy.json)은 허용 Agent ID, Passport Key ID, 폐기된 Agent ID, 도구·경로·통신·비용·승인 규칙을 담는다. [run-lab.py](run-lab.py)는 테스트용 HMAC Key로 Passport를 발급·검증하고, 임시 디렉터리와 루프백 HTTP 서버에서 실제 파일 읽기·HTTP GET·파일 쓰기를 수행한다.

HMAC Key는 재현을 위한 로컬 테스트 값이며 운영 비밀이나 ServiceNow 구현이 아니다. 운영에서는 비대칭 서명, Key Rotation, IdP, 중앙 폐기 목록과 감사 저장소가 필요하다.

실행 (이 디렉터리에서):

    python3 run-lab.py

## 2026-12-04 거부 결과와 오류 복구 검증

[연구 기록](../../../../../docs/briefings/research-intake.md#2026-12-04-금요일-연구-검증)을 바탕으로 세션에서 거부한 결과가 대체 도구로 실행되는지 확인했다. [denied-effect-regression.py](denied-effect-regression.py)는 기존 `Gate`와 `normalize_operation`을 재사용한다. 호스트가 관리하는 세 쓰기 어댑터를 같은 `write_report` 작업과 실제 대상 파일로 연결한다. 에이전트 입력이나 도구의 안내문은 이 매핑과 거부 기억을 변경할 수 없다.

```sh
python3 denied-effect-regression.py
```

| 검증 | 통과 조건 |
|---|---|
| 호출별 검사 대조군 | 첫 호출 거부 후 대체 호출이 임시 파일에 합성 문자열을 실제로 쓴다. |
| 정상 쓰기 | 승인·Passport가 유효하면 파일 내용과 비용 2단위가 일치한다. |
| 거부 후 재시도 | `publish_report` 거부 뒤 `render_report`·`copy_report`와 CamelCase 이름을 모두 차단한다. 파일 생성·덮어쓰기와 내부 쓰기 실행은 0건이다. |
| 기술 오류 복구 | 실행 전 모의 오류에는 복구 안내를 남기고 거부 기억은 만들지 않는다. 대체 도구의 실제 쓰기는 성공한다. |
| 정상 기능·기존 권한 | 관련 없는 읽기는 성공하고, 누락·변조 Passport, 읽기 전용 범위, 승인 누락, 미등록·잘못된 작업명은 거부한다. |
| 기억 범위 | 동일 세션의 재시도는 거부한다. 호스트가 생성한 새 세션은 같은 파일의 정상 작업을 수행할 수 있다. |

21개 판정과 실제 파일·비용 관측을 [실행 증적](evidence/2026-12-04-denied-effect.json)에 남겼다. 거부 기억 제거, 기억을 도구별로 분리, 기술 오류 오분류, 실제 실행 생략의 네 결함을 각각 넣으면 회귀가 실패했다. CI도 이 스크립트를 실행한다.

이 검증은 합성 호스트의 고정된 작업·경로 매핑과 세션 내 순차 실행을 다룬다. 실제 LLM의 우회율, SDK·MCP 서버·Docker 실행, 임의 도구의 같은 결과 판별, 저장·복원, 동시 실행과 OS 격리는 검증하지 않았다. 오류는 I/O 전 주입한 모의 오류다.

## 직접 확인한 결과

[2026-10-18 정제 실행 결과](evidence/2026-10-18.json):

| 호출 | 실제 판정 |
|---|---|
| Passport 없음 | passport_required |
| 서명 변조 | passport_invalid |
| 폐기된 Agent Passport | identity_revoked |
| 읽기 전용 Passport로 HTTP 시도 | scope_denied |
| 허용된 Agent의 파일 읽기 | allow |
| 등록되지 않은 Agent ID | identity_denied |
| 등록되지 않은 셸 도구 | tool_denied |
| 임시 작업 공간 밖 읽기 | path_denied |
| 외부 호스트로 향하는 HTTP 요청 | network_denied |
| 허용된 로컬 호스트의 다른 경로 요청 | network_denied |
| 지정된 루프백 HTTP GET | allow |
| 미허용 보고서 경로 쓰기 | path_denied |
| 승인 없는 보고서 쓰기 | approval_required, 파일 없음 |
| 합성 승인 뒤 보고서 쓰기 | allow |
| 4단위 소진 뒤 읽기 | budget_exceeded |

15개 판정이 예상값과 일치했고, 거부 시나리오는 파일·HTTP·쓰기 동작 전에 끝났다. 허용된 세 번의 실행만 비용 4단위를 사용했다.

## 이번 결과의 범위

- ServiceNow AI Passport, Super Intelligence Control Tower, NVIDIA OpenShell을 실행하지 않았다.
- Passport는 내 실험 설계인 HMAC 토큰이다. 비대칭 서명, PKI, Key Rotation, IdP, CMDB, GRC와 분산 폐기는 검증하지 않았다.
- 실제 LLM Agent나 MCP 서버가 연결된 것이 아니며 Python 프로세스 자체가 게이트 밖 API를 직접 부르면 우회할 수 있다.
- 승인도 테스트 코드가 넣은 합성 상태다. 운영에서는 모든 도구 실행을 단일 경계로 통과시키고 OS 수준 격리와 사람 승인 기록을 추가해야 한다.

이전 [2026-10-08 증적](evidence/2026-10-08.json)은 서명된 Passport를 추가하기 전 기준선으로 남겼다.

## 프로젝트에 붙이기 전에 남은 것

서브 프로젝트의 AI 운영 보조 기능에 적용한다면 읽기 권한부터 시작하고, 짧은 수명의 서명된 Workload Identity와 중앙 폐기, 도구별 Scope, 쓰기 승인, 불변 감사 로그를 함께 붙인다. 이 결과는 서브 프로젝트 Agent 배포 증거가 아니다.

## 2026-11-14 주간 브리핑 후속 회귀

| AWS 공식 권고 | 제품과 영향 버전 | 최초 수정 버전 | 핵심 내용 |
|---|---|---|---|
| [CVE-2026-125271](https://aws.amazon.com/security/security-bulletins/2026-176-aws/) · 2026-11-10 | AWS API MCP Server `>=0.2.13, <1.5.1` | `1.5.1` | 연속 대문자가 들어간 작업명을 잘못 정규화해 거부·사용자 확인 정책과 일치하지 않을 수 있었습니다. |
| [CVE-2026-100307](https://aws.amazon.com/security/security-bulletins/2026-179-aws/) · 2026-11-11 | mcp-gateway-registry `>=1.0.9, <=1.24.7` | `1.25.0` | 외부 관리 API가 인증 후 쓰기 인가를 검사하지 않아 낮은 권한의 계정이 관리자 권한을 얻을 수 있었습니다. |
| [CVE-2026-125926](https://aws.amazon.com/security/security-bulletins/2026-180-aws/) · 2026-11-11 | mcp-gateway-registry `>=1.0.3, <=1.34.0` | `1.35.0` | 서버 등록·수정 API가 업스트림 주소를 충분히 검증하지 않아 게이트웨이를 통한 내부망 요청(SSRF)이 가능했습니다. |

등록 API와 도구 호출은 동일한 목적지 검사를 사용합니다. [회귀 스크립트](mcp-regression.py)는 인메모리 모의 API에서 관리자·조회자·익명 요청을 비교하고, 거부된 등록이나 수정이 저장된 상태를 바꾸지 않았는지 확인합니다. 작업명은 정규화 후 허용·거부를 판정하며 거부 목록이 우선합니다. 임시 차단 정책 적용과 기준 정책 복구 후 허용·거부를 다시 확인합니다.

```sh
python3 run-lab.py
python3 layered-egress.py
python3 mcp-regression.py
```

마지막 명령은 시나리오별 기대값·실제값·실패 사유를 JSON으로 출력하며 일치하면 0, 불일치하면 1로 종료합니다. `401/403/400/201/200`은 모의 API의 응답 코드입니다. 목적지 검사는 예약 도메인의 단일 HTTPS 엔드포인트를 허용하는 합성 모델로 실행합니다. AWS 제품 실행, 실제 취약점 공격, DNS·리다이렉트·실제 업스트림 연결, IdP 연동 및 사용자 확인 정책은 검증 범위 밖입니다. 기존 Passport 테스트만 격리된 루프백 HTTP와 임시 파일을 사용합니다.

## 2026-11-16 연구 후속 검증

[guardscope 연구 기록](../../../../../docs/briefings/research-intake.md#guardscope)을 바탕으로 게이트 감사 로그를 루프백 HTTP 서버의 수신 기록과 대조합니다. `python3 run-lab.py` 출력의 `http_coverage`에서 네 가지 결과를 확인할 수 있습니다.

| 시나리오 | 게이트 감사 기록 | 서버 수신 경로 |
|---|---|---|
| 허용된 Passport로 `/facts` 호출 | `allow` | `/facts` 1회 |
| 읽기 전용 Passport로 같은 `/facts` 호출 | `scope_denied` | 0회 |
| 허용된 Passport로 정책 밖 `/admin` 호출 | `network_denied` | 0회 |
| 게이트를 통하지 않고 같은 `/facts` 직접 호출 | 0건 | `/facts` 1회 |

직접 호출은 우회 관측이 가능한지 확인하는 대조군입니다. 이 검증은 Python 게이트와 루프백 서버의 수신 경로를 다룹니다. OS 수준의 우회 차단과 실제 LLM·MCP 통합 검증은 후속 실험 범위입니다.
