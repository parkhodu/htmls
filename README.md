# 작업 문서함

HTML 산출물, DIFF, 작업 메모를 프로젝트별로 모아두는 개인 문서함입니다. 처음에는 관리자 계정으로 사용하고, 다른 계정을 추가하면 지정한 프로젝트를 읽을 수 있습니다.

## 로컬 시작

Python 3.12와 웹 브라우저가 필요합니다.

```powershell
python manage.py user owner --admin
python manage.py serve
```

브라우저에서 <http://localhost:8080>을 엽니다. **프로젝트 관리**에서 프로젝트와 폴더를 만든 뒤 HTML 또는 ZIP을 올립니다. 단일 HTML을 ZIP에 담거나, 여러 HTML이 있는 ZIP에는 시작 파일 `index.html`을 하나 지정합니다. HTML에서 쓰는 JS·CSS·이미지는 상대 경로로 참조하세요. Markdown·DIFF·텍스트는 별도로 첨부할 수 있습니다. 한 번에 압축을 푼 파일과 첨부의 합계를 24MB까지 지원합니다.

- 프로젝트 화면에서 폴더를 만들고, 폴더 화면의 **하위 폴더 만들기**로 한 단계 더 들어갈 수 있습니다. 폴더 화면의 문서 목록에는 해당 폴더의 문서가 표시됩니다.
- 단일 HTML은 올린 `.html` 또는 `.htm` 그대로 원본을 받습니다. **오프라인 작업 묶음 (.zip)** 은 프로젝트의 작업 기록과 연결 파일을 내려받는 기능입니다.
- 동적 뷰어는 별도 출처와 브라우저 샌드박스에서 동작합니다. 인라인 스크립트와 ZIP 자체의 상대 경로 리소스를 지원합니다. 외부 CDN, 외부 API, 브라우저 저장소처럼 별도 권한이 필요한 기능은 사용하기 전에 호환성을 확인하세요.
- 문서함 검색은 접근할 수 있는 최신 버전의 제목·본문·텍스트 첨부에서 문자열을 찾습니다. 문서 안 찾기는 뷰어에 현재 표시되는 텍스트를 대상으로 합니다.
- 프로젝트의 **작업 재개용 ZIP**에는 최신 메모와 연결된 문서의 당시 파일이 포함됩니다. 파일 없는 메모에도 특정 문서 버전을 연결할 수 있습니다. 연결을 생략하면 앞서 기록과 연결한 문서를 사용합니다. ZIP을 푼 뒤 `이어하기.html`을 여세요.

## 계정과 MCP

관리자는 **프로젝트 관리**에서 읽기 전용 계정을 만들고 프로젝트별 열람 권한을 부여하거나 회수할 수 있습니다.

```text
python manage.py user reader
python manage.py grant reader "예제 프로젝트"
python manage.py grant reader "예제 프로젝트" --revoke
python manage.py token local-codex "예제 프로젝트"
python manage.py token local-codex --revoke
```

토큰 발급 시 출력되는 값은 사용자 환경 변수 `DOCS_AGENT_TOKEN` 또는 MCP 클라이언트의 비밀 저장 기능에 넣습니다. 에이전트는 토큰에 지정된 프로젝트 하나에서만 폴더를 조회하고 문서를 등록할 수 있습니다. 여러 프로젝트를 쓰면 연결마다 프로젝트 토큰을 지정합니다.

Codex에서 사용할 수 있는 로컬 MCP 설정 예입니다. `DOCS_UPLOAD_ROOTS`에는 에이전트가 읽을 수 있는 작업 폴더를 지정합니다. Windows에서 여러 폴더는 세미콜론으로 연결합니다.

```toml
[mcp_servers.nas_docs]
command = "python"
args = ["D:/htmls/mcp_upload.py"]
env_vars = ["DOCS_AGENT_TOKEN"]

[mcp_servers.nas_docs.env]
DOCS_ORIGIN = "https://nas.example-tailnet.ts.net"
DOCS_UPLOAD_ROOTS = "D:/htmls"
```

예: “예제 프로젝트의 01 작업 기록에 이 HTML과 DIFF를 올리고 변경 내용과 다음 할 일을 기록해줘.” 기존 문서에 버전을 추가할 때는 대상 문서 ID를 지정합니다. NAS 주소는 HTTPS를 사용합니다. 개발 서버는 루프백 HTTP도 지원합니다.

## DS1821+ 배포

이 저장소를 비공개 GitHub 저장소로 준비하면 `main`과 PR에서 테스트를 실행합니다. `v*` 태그 또는 `main`의 수동 배포 요청은 테스트 통과 후 AMD64 이미지를 GHCR에 게시하고, 이미지 다이제스트로 NAS 배포를 실행합니다.

```powershell
gh workflow run release.yml --repo parkhodu/htmls --ref main -f deploy=true
```

실행 결과는 GitHub Actions 또는 `gh run list --repo parkhodu/htmls --workflow release.yml`과 `gh run watch --repo parkhodu/htmls <실행ID> --exit-status`에서 확인할 수 있습니다.

### 저장소 연결 전 첫 설치

릴리스 소스 ZIP을 File Station으로 NAS의 새 앱 폴더에 풀고, PuTTY에서 그 폴더로 이동합니다. 로그인된 Tailscale 기기와 HTTPS 기능이 필요합니다. `sudo sh bootstrap-nas.sh`는 NAS에서 이미지를 빌드하고 두 컨테이너 포트가 정상인지 확인한 뒤, Tailscale Serve의 8443과 10000에 연결합니다. 이 포트들을 이미 사용하고 있으면 기존 설정을 유지하고 중단합니다. 앱의 로컬 포트는 18080과 18081입니다.

스크립트가 출력한 명령으로 문서함 관리자 계정을 만들고, 등록한 기기에서 출력된 앱 주소를 열어봅니다. 첫 실행 중 Compose는 정상인데 Tailscale Serve 설정에서 멈췄다면 앱 설정은 NAS에 저장되어 있습니다. 실패 원인을 확인한 뒤 빠진 Serve 설정만 적용합니다. PC에 둔 SSH 접속정보 파일을 NAS에 복사할 필요가 없습니다.

### NAS와 배포 러너 최초 연결

1. NAS에 Container Manager와 Tailscale을 준비합니다. NAS 배포 디렉터리에 `.env.example`을 복사해 `.env`로 저장하고, 두 HTTPS 주소를 실제 주소에 맞춥니다. NAS 사용자가 Docker Compose를 실행할 수 있어야 합니다. 배포 디렉터리의 `backups`에는 컨테이너 사용자 UID 10001의 쓰기 권한을 부여합니다.
2. NAS에서 Tailscale Serve를 이용해 아래 예처럼 앱과 뷰어를 각각 프록시합니다. 지정한 포트와 DSM의 기존 서비스가 겹치는지 먼저 확인합니다. Compose의 HTTP 포트는 NAS 루프백에만 연결됩니다. [Tailscale Serve 명령](https://tailscale.com/docs/reference/tailscale-cli/serve)

   ```sh
   tailscale serve --bg --https=443 http://127.0.0.1:8080
   tailscale serve --bg --https=8443 http://127.0.0.1:8081
   ```

3. NAS 배포 계정에는 GHCR의 패키지 읽기 권한을 가진 자격 증명으로 `docker login ghcr.io`을 구성합니다. 신뢰할 수 있는 Linux 또는 Windows 머신에 비공개 저장소 전용 GitHub Actions 러너를 등록하고 `docs-deploy` 라벨을 추가합니다. Windows 러너에는 Git Bash가 필요합니다. 러너에는 NAS SSH 키와 검증된 호스트 키를 등록하고, 해당 NAS 계정의 Docker 접근이 비대화형 SSH에서도 되는지 확인합니다.
4. GitHub의 `production` 환경 변수 `NAS_SSH_TARGET`에 `계정@호스트`를, `NAS_DEPLOY_PATH`에 NAS 절대 경로를 설정합니다. SSH 포트를 변경했으면 `NAS_SSH_PORT`도 지정합니다. 첫 릴리스 배포가 끝나면 NAS에서 다음 명령으로 관리자 계정을 만듭니다.

   ```sh
   docker compose --env-file .env --env-file .deploy.env exec docs python manage.py user owner --admin
   ```

배포 시 이전 릴리스가 있으면 SQLite 백업을 먼저 만들고, 앱과 뷰어의 상태를 모두 확인합니다. 상태 검사에 실패하면 직전 이미지로 되돌립니다. 향후 스키마 변경이 들어가는 릴리스는 이전 이미지가 새 DB를 읽을 수 있는지 확인하고, 호환되지 않으면 점검 시간에 백업을 복원합니다.

### NAS 주소로 외부 HTTPS 접속

기존 NAS 주소에 HTTPS 인증서를 설정하고 DSM 역방향 프록시에서 문서함과 HTML 뷰어를 두 HTTPS 포트로 연결합니다. 아래는 외부 18443·18444를 사용하는 예입니다. 인증서에는 실제 NAS 호스트 이름을 사용합니다. [Synology 역방향 프록시 설정](https://kb.synology.com/en-my/DSM/help/DSM/AdminCenter/system_login_portal_advanced)

| 브라우저 주소 | DSM 역방향 프록시 대상 |
| --- | --- |
| `https://nas.example.net:18443` | `http://127.0.0.1:18080` |
| `https://nas.example.net:18444` | `http://127.0.0.1:18081` |

NAS에 있는 문서함 운영용 `.env`에 다음 값을 적용합니다. 현재 앱이 다른 루프백 포트로 설치돼 있다면 두 대상과 `DOCS_*_LOCAL_PORT`를 그 값에 맞춥니다. PC의 SSH 접속정보 파일은 이 설정과 별개입니다.

```dotenv
DOCS_ORIGIN=https://nas.example.net:18443
DOCS_VIEWER_ORIGIN=https://nas.example.net:18444
DOCS_LOCAL_PORT=18080
DOCS_VIEWER_LOCAL_PORT=18081
DOCS_PUBLIC_HTTPS=1
```

이미 NAS에 설치했다면 최신 소스 ZIP을 기존 앱 폴더에 푼 뒤 `sudo sh switch-https.sh NAS호스트이름`을 실행하면 기존 볼륨을 유지하면서 이 설정으로 전환합니다. 시작 전에 DB를 백업하며 앱이나 뷰어 상태 검사에 실패하면 이전 이미지와 설정으로 돌립니다.

두 브라우저 주소는 같은 호스트 이름과 서로 다른 HTTPS 포트를 사용합니다. 새 버전으로 컨테이너를 재시작한 뒤, 공유기에서는 DSM 역방향 프록시의 외부 포트 두 개를 NAS에 전달합니다. 전화의 모바일 데이터에서 로그인과 문서 열람을 확인하세요. 시크릿 탭에 HTML 뷰어 링크만 붙여 넣었을 때 로그인했던 브라우저에서 다시 열라는 메시지가 표시되어야 합니다.

### 백업과 복구

한 SQLite 백업에 원본, 첨부, 버전, 메모, 사용자와 권한을 담습니다. NAS의 기존 백업 작업에 배포 디렉터리의 `backups`를 포함하고, 배포 사이에도 필요에 따라 같은 명령을 예약 실행합니다.

```sh
docker compose --env-file .env --env-file .deploy.env exec -T docs \
  python manage.py backup "/backups/manual-$(date -u +%Y%m%dT%H%M%SZ).sqlite3"
```

복구할 때는 서비스를 중지하고 기존 볼륨의 DB와 WAL 파일을 먼저 보존합니다. 검사한 백업을 볼륨의 `documents.sqlite3`로 설치하고 UID 10001이 읽고 쓸 수 있게 한 뒤 서비스를 시작합니다. 로그인, 기존 문서 다운로드, 검색이 되는지 확인하면 복구 검증이 끝납니다.

## 검증

```powershell
python -m unittest discover -s tests -v
node --check app.js
```
