# DevArchive 문서함 적용 계획

**목표** 승인된 단일 보기 시안을 기존 문서·작업 데이터에 적용한다.

**구조** Python WSGI와 SQLite의 기존 권한 및 버전 선택을 유지한다. pages.py가 목록과 공용 본문 탭을 생성하고 app.js에서 목록 정렬, 화면 전환, 위치 복원을 처리한다. 기존 CSS 자산을 사용한다.

**기준** 작업 폴더의 DevArchive-UX.html 단일 보기 수정본. 너비 1000px 이하에서는 단일 보기, 그 위에서는 기본 목록과 선택적 분할. PC 행 36px, 휴대폰 행 52px. 시안 데이터와 비교 UI는 제외한다.

## 검토 기준

- 긴 제목과 다단계 폴더에서 정렬 및 터치 영역 유지
- 필터·정렬 후 문서에서 목록으로 돌아올 때 스크롤 유지
- 권한 없는 계정에서 분할 문서와 작업 제목 비공개
- 폭 변경 후 현재 문서와 탭 유지
- HTML 격리 및 소스 이스케이프 유지

## 1. 공통 탐색과 목록

- [x] tests/test_workspace.py의 test_workspace_list에서 실제 형식과 별 상태를 검사한다. python -B -m unittest discover -s tests -k workspace_list 구현 전후 실패와 통과를 확인한다.
- [x] app.py의 list_documents 결과에 버전 ID를 추가한다. pages.home과 layout에서 목록 도구와 접을 수 있는 메뉴를 출력한다. app.js에서 정렬과 필터, 밀도, 목록 복귀를 처리한다.
- [x] app.css와 archive.css에서 sticky 헤더와 행 정렬을 맞춘다. EgoLite에서 360×780, 884×920, 1440×900의 행 수와 가로 넘침을 확인한다.

## 2. 본문과 분할

- [x] test_workspace_reader에서 권한 거부, sandbox 및 비 HTML 소스를 확인한다. 같은 unittest 명령에 -k workspace_reader를 사용한다.
- [x] /documents/{id}?pane=1도 document_allowed와 기존 버전 선택을 거친다. pages.document는 동일한 탭을 재사용한다. app.js는 최신 선택만 표시한다.
- [x] EgoLite에서 단일 보기와 브라우저 뒤로 가기, PC 분할, 탭 전환, 확대, 접기·펼치기 및 긴 이름을 확인한다.

## 3. 작업 관리와 검증

- [x] test_workspace_tasks에서 다른 프로젝트 차단과 변경 파일이 있는 작업의 노출을 확인한다. 같은 unittest 명령에 -k workspace_tasks를 사용한다.
- [x] archive.screen에서 접근 가능한 프로젝트의 작업과 변경 검토 목록을 표시한다. 기존 편집과 내보내기 경로를 유지한다.
- [x] 전체 unittest와 node --check app.js, node --check editor.js, git diff --check 통과 여부를 기록한다. README.md, docs/WORKLOG.md, STATUS.md를 갱신하고 형상관리는 02-OPS에 인계한다. 운영 배포 제외.
