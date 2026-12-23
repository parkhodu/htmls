# DevArchive Android 폴드8 호환성 검토

기준은 `420855a641ec36b676a4e9ddb5cfa1706715c6ac`의 Android 1.0.0이다. 검토 시작 시 작업 트리에는 1.0.1의 다중 선택 처리와 문서 묶음·모바일 UI 변경이 있었다. 이를 유지한 상태에서 소스와 테스트만 변경했다. 앱 설치, 실기기 실행, 서명, 운영 접속 및 배포는 하지 않았다. 검토 당시 1.0.1 APK에는 아래 네이티브 수정이 들어 있지 않았다. 후속 1.0.2 릴리스에 반영했다.

## 확인된 문제와 변경

| 영역 | 확인 내용 | 처리 |
|---|---|---|
| 화면 전환 | 기존 manifest에 화면 크기 분류가 바뀔 때 사용하는 screenLayout이 빠져 있었다. saveState에는 편집 중인 DOM이 보장되지 않는다. | AndroidManifest.xml에 screenLayout·density·keyboard를 추가했다. MainActivity.java는 일반 크기 변경 시 기존 WebView를 유지한다. 같은 프로세스에서 Activity가 즉시 교체되면 기존 WebView와 선택 콜백을 전달하고 컨텍스트와 클라이언트를 새 Activity에 연결한다. |
| 목록과 버전 | 좁아질 때만 mobilePane 이력이 추가되고 popstate가 항상 패널을 닫았다. 문서 행과 새 버전 버튼의 선택자가 겹쳤다. | app.js와 pages.py에서 분할 패널을 열 때 이력 한 건을 만들고 같은 패널에서 선택만 바뀌면 대체한다. 1000px 경계를 넘을 때 CSS만 전환한다. 문서 URL, 패널 요청, 탭 상태에 버전 ID를 사용한다. 목록의 정렬·필터·스크롤 복원을 유지한다. |
| 편집 | 최초 너비가 좁으면 이후에도 Monaco가 초기화되지 않았다. 넓게 전환하는 실험에서 HTML worker의 상대 경로 오류도 재현했다. | editor.js에서 64rem 이하 또는 coarse 포인터는 textarea를 사용한다. 넓은 fine 포인터에서는 Monaco를 한 번만 초기화하고 같은 출처 절대 경로를 쓴다. 양방향 값 동기화, 커서·스크롤 이전, 비교 기준과 탭 보존을 적용했다. 보이는 줄은 줄바꿈과 글꼴에 따라 달라질 수 있다. |
| 뒤로 가기 | 기존 네이티브 처리는 웹 이력 유무만 검사했다. 새 창 요청에서 팝업과 현재 탭 이동이 중복되는 경우를 테스트로 확인했다. | 시스템 키보드 → 열린 대화상자 → 모바일 메뉴·읽기 도구 → 전체화면 → 상세 패널 → 미저장 확인 → 페이지 이력 → 종료 순서다. 13 이상은 기본 우선순위 콜백을 쓰고 구버전과 같은 처리 함수로 모은다. 앱에서는 같은 출처의 문서를 현재 창에 열고 PC에서는 기존 팝업을 쓴다. |
| 저장과 로그인 | 기존 저장 코드는 리다이렉트의 도착 주소를 검사했지만 세션 만료 뒤 화면 내 재인증 경로가 없었다. | app.py에서 저장 성공 JSON을 명시적으로 반환한다. 저장 중 연속 제출을 막고 복원 취소·실패 시 입력을 유지한다. 만료 시 기존 계정으로 재인증하고 새 CSRF를 적용한다. 사용자가 내용을 확인하고 다시 제출한다. 일반 로그인과 비 JS 요청의 리다이렉트는 유지한다. |
| 다운로드 | 기존 첨부는 PDF와 Office를 모두 일반 바이너리로 반환했다. 기존 DownloadManager 요청에는 세션 쿠키가 포함됐고 완료 결과는 검사하지 않았다. | app.py는 형식별 MIME과 UTF-8 파일명을 반환한다. MainActivity.java와 DownloadFile.java는 정확한 앱 HTTPS 출처만 허용한다. 자동 리다이렉트를 끄고 200 attachment만 MediaStore의 비공개 대기 항목으로 쓴다. 길이가 제공된 경우 크기, 이름과 MIME, PDF의 %PDF- 시작 바이트를 검사하고 게시한다. android/build.py에 새 클래스를 포함했다. |
| 파일 선택 | 폴더 상대 경로와 일반 파일 선택은 같은 기능이 아니다. | 앱은 ACTION_OPEN_DOCUMENT로 읽기 권한이 있는 content URI만 받고 단일·다중 결과를 구분한다. 취소 시 콜백을 비운다. 앱의 폴더 직접 선택은 비활성화하고 다중 선택과 ZIP을 안내한다. 웹의 폴더 선택과 SHA-256 검사는 유지한다. |

### 높이와 보안 경계

- Android 10~14에서는 adjustResize와 기본 창 맞춤을 유지한다. Android 15 이상에서는 루트가 시스템 바·컷아웃·IME의 합집합에 해당하는 가장 큰 가장자리 여백을 한 번 적용하고 inset을 소비한다. archive.css에서는 앱에 한해 safe-area 추가 차감을 제거했다. 웹은 남은 뷰포트의 100dvh를 사용하고 IME 높이를 다시 빼지 않는다. 짧은 화면에서는 로그인 여백을 줄이고 업로드·저장 버튼을 대화상자 안에 고정한다.
- 네이티브 뒤로 가기는 신뢰한 최상위 화면에서만 evaluateJavascript로 상태를 묻는다. 반환값은 handled, dirty, leave로 제한한다. 네이티브 객체를 웹에 주입하지 않는다. 문서와 실시간 미리보기는 기존의 격리된 출처, sandbox 및 CSP를 유지한다. TLS 오류 무시, 혼합 콘텐츠 허용, 파일·콘텐츠 URL 접근 허용은 추가하지 않았다.
- PDF 원본은 /versions/{id}/original이나 해당 PDF의 /file로 받고, Office 원본은 /original, 변환본은 /file?name=_preview.pdf로 받는다. 세 경로 모두 attachment다. 뷰어 출처의 /view 응답은 inline이다. 다운로드 쿠키를 뷰어로 복사하지 않는다. 본문 다운로드 링크는 download 속성을 쓰고, WebView가 링크를 일반 탐색으로 처리하는 경우에도 앱 출처의 파일 요청만 네이티브로 전환한다.

## 로컬 검증

- Python 회귀 테스트 71개 중 70개 통과. 로컬 Tesseract 부재로 기존 test_real_ocr 1개를 건너뛰었다. tests/test_fold.py는 실패 로그인·로그아웃·세션 만료·다른 계정 거부·쿠키 속성·CSRF 갱신·중복 저장 방지와 한글 원본명·다운로드 권한·inline PDF를 검사한다.
- tests/fold_browser.py와 fold_browser.cjs는 임시 SQLite, 루프백 앱·뷰어, 데스크톱 Chrome과 Monaco 0.52.2로 실행했다. fine·coarse 두 조건과 PC 팝업이 통과했다. 380, 820, 1000, 1001, 1200~1280px을 오갔고 낮은 높이는 뷰포트 축소로 모사했다. 네트워크 실패, 쿠키 제거 후 재로그인, 선택 취소·재선택·첨부·중복·버전 재시도도 포함한다. Office 변환은 테스트 대역을 사용했다.
- JDK 21, SDK 36, Build Tools 36.0.0에서 aapt2 리소스 컴파일·링크, javac --release 11, D8 --min-api 29를 실행했다. 하위 호환 API에 대한 deprecation 안내가 있다. tests/DownloadFileTest.java로 허용 출처, 한글·중복 이름, MIME, 잘린 파일, 잘못된 PDF 및 오류 응답 거부를 검증했다. 서명 빌드 스크립트는 실행하지 않았다.

저장소 루트에서 다음 명령으로 다시 확인할 수 있다. 브라우저 검증은 기존 playwright-core를 Node에서 찾을 수 있어야 하며 MONACO_VS는 로컬 monaco-editor 0.52.2의 min/vs 디렉터리를 가리켜야 한다. 앱을 설치할 필요가 없다.

```powershell
python -B -X utf8 -m unittest discover -s tests
node --check app.js
node --check editor.js
python -B -X utf8 tests/fold_browser.py
$classes = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))
javac --release 11 -encoding UTF-8 -d $classes.FullName android/DownloadFile.java tests/DownloadFileTest.java
java -ea -cp $classes.FullName me.i234.benoit08.devarchive.DownloadFileTest
```

## 폴드8 최소 실기기 검증안 · 이번에는 미실행

향후 별도로 승인된 검증 환경에서 테스트 계정과 가상 문서만 사용한다. OS, One UI, WebView 버전과 제스처 설정을 기록한다. 구버전 경로는 해당 OS 환경에서 별도 확인한다. 기기에서 1000px을 넘지 않는 경우 분할 패널은 큰 창이나 외부 디스플레이에서 따로 확인한다.

로그는 DevArchiveUI 태그의 이벤트, 경과 시간, 상태 코드, 불리언과 수치만 수집한다. 로그캣 전체, 네트워크 덤프, 전체 URL·쿼리, 계정, 비밀번호, 쿠키, CSRF, 파일명·URI, 문서 본문 및 편집 화면 캡처를 남기지 않는다.

| 항목 | 진행 절차 | 기대 결과 | 실패 시 수집 |
|---|---|---|---|
| A 화면 | 접힌 상태에서 기존 계정으로 로그인한다. 검색한 문서의 이전 버전을 열고 스크롤한다. 펼치기 → 회전 → 다시 접기를 거친다. 분할에서도 뒤로·앞으로를 확인한다. | 문서·버전·활성 탭이 유지된다. 불필요한 이력이 증가하지 않는다. 목록으로 한 번에 복귀한다. | create, configuration changed, recreate, retained WebView 순서와 창 너비·높이, 탭 종류, 버전 일치 여부, 스크롤 이동량, 이력 개수 |
| B 미저장 | HTML을 수정하고 키보드가 열린 채 펼친다. 탭을 바꿨다가 편집으로 돌아온다. 뒤로 가기로 키보드를 닫고 유지와 폐기를 각각 시험한다. 앱 이력이 없는 편집 화면에서도 반복한다. | 첫 뒤로는 키보드만 닫는다. 내용과 저장 버튼이 보인다. 확인은 한 번만 뜬다. 유지 시 입력이 남고 폐기하면 이동 또는 종료한다. | IME 가시성, 루트 하단 inset, WebView 높이, 편집기 종류, dirty 여부, 확인창 횟수 |
| C 저장 | 이전 버전 복원을 취소한다. 저장 전 네트워크를 끊고 실패 후 연결을 복원한다. 저장 중 회전하고 재시도한다. | 복원 취소와 저장 실패 시 입력이 남는다. 성공 시 새 버전 한 건만 생성되고 추가 폐기 확인이 없다. 응답 유실 시 최신 버전을 먼저 확인한다. | 요청 횟수, HTTP 상태, 리다이렉트 여부, 저장 전후 버전 개수, 편집 가능 여부 |
| D 뒤로 | 메뉴, 검색·업로드 모달, 읽기 도구, 전체화면, 상세 패널을 각각 열고 제스처와 버튼으로 돌아간다. 문서 새 창 링크도 누른다. | 한 번에 가장 앞의 UI만 닫힌다. 상세 패널 뒤에는 목록이 보인다. 앱에서 별도 팝업이나 외부 뷰어 탐색이 생기지 않는다. | OS API, 뒤로 방식, 열린 UI 종류, 처리 횟수, 이전·이후 이력 길이 |
| E 다운로드 | 로그인 후 한글 PDF, Office 원본, Office 변환 PDF를 각각 저장해 Downloads에서 연다. 같은 이름으로 반복한다. 세션 만료·권한 철회도 시험한다. | 파일마다 listener 또는 navigation이 한 번 동작한다. 이름과 MIME이 맞고 PDF는 %PDF-로 시작하며 열린다. 변환본은 _preview.pdf 또는 충돌 시 번호가 붙는다. 실패 시 완료 표시와 불완전한 공개 파일이 없다. | download listener 또는 download navigation, published 또는 failed, HTTP 상태, MIME·크기·이름·시그니처 일치 여부 |
| F 업로드 | Office 원본을 올리고 같은 파일을 재선택한다. 변경본은 새 버전으로 올린다. HTML, PDF, 텍스트 첨부와 다중 선택도 반복한다. | 동일본은 전송하지 않는다. 변경본은 같은 문서에 한 버전만 추가된다. 선택 수와 첨부가 일치하고 폴더 대체 안내가 보인다. | 파일 개수·확장자·크기, 읽기 권한 유무, 해시 일치 여부, 검사·업로드 상태, 버전 증가량 |
| G 취소와 재로그인 | 선택기를 취소한 뒤 다시 연다. 다른 앱을 거쳐 돌아온다. 편집 또는 파일 선택 후 세션을 만료시키고 로그인 실패·성공·재시도·로그아웃을 확인한다. | 취소 후 다시 선택할 수 있다. 만료나 로그인 실패를 저장 성공으로 보지 않는다. 같은 계정으로 로그인하면 입력과 선택이 남고 재시도할 수 있다. 로그아웃 뒤 뒤로 가기로 보호 화면이 열리지 않는다. | picker accepted 또는 picker cancelled or denied, 백그라운드 전후 Activity 이벤트, HTTP 상태, 쿠키 존재 여부, CSRF 교체 여부, 선택 개수 |

## 잔여 위험과 참고 자료

프로세스 강제 종료, 렌더러 손실, 강제 중지 뒤의 미저장 본문 복구는 보장하지 않는다. 문서 본문이나 입력을 별도 영구 저장소에 쓰지 않는다. 실제 폴드8의 재생성 여부와 키보드·뒤로 콜백 순서, 제공자별 URI 읽기, DownloadListener 호출 및 MediaStore 파일 열기는 실기기 결과가 필요하다. PDF 시작 바이트 검사는 전체 PDF 렌더링을 검증하지 않는다.

- [Android 구성 변경과 크기 전환](https://developer.android.com/guide/topics/resources/runtime-changes) 및 [WebView 상태 저장의 범위](https://developer.android.com/reference/android/webkit/WebView#saveState(android.os.Bundle))
- [창 가장자리와 inset 처리](https://developer.android.com/develop/ui/views/layout/edge-to-edge) 및 [뒤로 가기 콜백](https://developer.android.com/guide/navigation/custom-back/predictive-back-gesture)
- [WebView 파일 선택](https://developer.android.com/reference/android/webkit/WebChromeClient.FileChooserParams) 및 [MediaStore 대기 항목](https://developer.android.com/reference/android/provider/MediaStore.MediaColumns#IS_PENDING)
