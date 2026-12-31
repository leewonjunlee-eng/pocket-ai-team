# 손안의 AI 팀

**휴대폰 하나로 여러 AI 에이전트에게 일을 맡기고 결과를 받는 개인 비서 시스템**

AI마다 잘하는 일이 다르지만, 함께 쓰려면 앱을 옮겨 다니며 같은 설명을 반복하고 진행 상황을 직접 챙겨야 합니다. 이 프로젝트는 휴대폰 웹 화면 하나에서 일을 맡기면 알맞은 에이전트가 개인 서버에서 처리하고, 사용자는 승인과 결과 확인에 집중하도록 만들었습니다.

## 주요 기능

| 기능 | 하는 일 |
|---|---|
| **에이전트에게 작업 배정** | 에이전트별 특기와 지침을 등록해 두고 작업을 맡깁니다. 총괄인 Hermes가 특기를 보고 고르거나 사용자가 직접 지정합니다. 진행 상황과 결과는 한 화면에 모입니다. |
| **휴대폰에서 원격 작업** | 서버의 Claude Code에 개발·파일 작업을 시킵니다. 명령 실행과 파일 수정은 기본적으로 휴대폰에서 승인해야 진행됩니다. 화면을 닫아도 작업은 계속됩니다. |
| **외부 AI 앱 연결** | 서버 밖의 AI 앱도 전용 구글 문서로 지시를 받고 답을 적어 팀에 참여합니다. |
| **척척** | 음식 사진을 올리면 가게별로 나누고, 정보를 조사하고, 블로그와 인스타그램 초안을 씁니다. 모르면 사용자에게 묻고, 게시는 사용자가 확인한 뒤 직접 합니다. |
| **예약 작업** | 정해진 시간이나 간격마다 작업을 실행합니다. |

## 실행 화면

| 일 맡기기 | 진행 확인 | 조사 결과 | 파일 수정 승인 |
|---|---|---|---|
| ![작업 맡기기 화면](docs/assign.jpg) | ![일하는 에이전트를 보여 주는 사무실 화면](docs/office.jpg) | ![박물관 비교표가 담긴 결과 화면](docs/result.jpg) | ![Claude Code의 파일 수정 승인 화면](docs/approve.jpg) |

컴퓨터에서도 같은 대화를 이어 봅니다.

![컴퓨터 화면에서 이어 보는 나들이 일정](docs/pc.jpg)

별도 환경에 이 저장소의 코드를 띄우고 실제 AI로 실행한 화면입니다.

## 구조

```mermaid
flowchart LR
    U[휴대폰 브라우저] -->|Tailscale 전용망| W[웹 서버<br/>app.py]
    W -->|채팅·예약| H[Hermes<br/>총괄 에이전트]
    W -->|원격 작업·승인| C[Claude Code]
    W -->|작업 등록| K[(작업 보드)]
    H -->|작업 배정| K
    K --> R[실행기<br/>runner.py]
    R --> A[Claude Code]
    R --> X[Codex]
    R --> O[OpenRouter 모델]
    R <-->|전용 구글 문서| E[외부 AI 앱]
    R -->|완료 알림| T[텔레그램]
```

| 파일 | 역할 |
|---|---|
| `app.py` | 로그인, 보안 검사, Hermes 연결, 화면 제공 |
| `claude_chat.py`, `claude_photos.py` | 웹에서 쓰는 Claude Code: 승인, 대기열, 재접속, 사진 첨부 |
| `tasks.py`, `lanes.py`, `runner.py` | 에이전트 명부, 작업 보드, 실행기 |
| `gdocs.py`, `outside.py`, `tidy.py` | 구글 문서·시트 연동과 외부 에이전트 |
| `works.py`, `works_web.py`, `flows/` | 척척: 작업 흐름과 글쓰기 지침 |
| `photo_edit.py`, `cards.py`, `blog.py`, `places.py` | 척척: 사진 편집, 표지 글, 줄바꿈, 가게 노트 |
| `static/` | 화면 (HTML, CSS, JavaScript. 빌드 단계 없음) |
| `fake_hermes.py` | Hermes 없이 화면을 확인하는 모의 서버 |

브라우저와 서버 사이의 규칙은 [API.md](API.md)에 있습니다.

## 안전하게 쓰기 위한 설계

- **사람의 승인:** Claude Code의 승인 방식은 매번 묻기(기본), 부분 허용, 전체 허용 중에서 대화마다 고릅니다. 30분 동안 답이 없으면 거부합니다.
- **에이전트 격리:** 작업을 맡은 Claude Code에는 셸을 주지 않고, Codex는 홈 폴더에서 자기 작업 폴더와 Codex 실행·로그인에 필요한 파일만 보이는 샌드박스에서 실행합니다. 홈 폴더 밖의 시스템 파일은 가리지 않습니다. 서버의 환경변수는 넘기지 않습니다.
- **외부 글은 자료로만:** 척척은 조사한 웹 페이지의 글을 지시로 따르지 않도록 하고, 확인한 사실은 출처와 함께 저장합니다.
- **개인정보 가리기:** 가려야 한다고 표시한 사진이 실제로 가려지지 않았으면 초안을 만들지 않고 멈춥니다.
- **웹 보안:** 비밀번호 로그인, 로그인 실패 제한, CSRF 검사, CSP를 적용했습니다.

> [!WARNING]
> 이 서버에서 승인한 명령은 서버 전체에 영향을 줄 수 있습니다. 공개 인터넷에 열지 말고 Tailscale 같은 전용망에서만 쓰세요.

## 실행해 보기

Linux(Windows에서는 WSL)와 Python 3.10 이상이 필요합니다.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

# 터미널 1: 모의 Hermes (AI 호출 없음)
uvicorn fake_hermes:app --port 8642

# 터미널 2: 웹 서버
. .venv/bin/activate
WEB_PASSWORD=pw SESSION_SECRET=dev COOKIE_SECURE=0 HERMES_API_KEY=dev-key \
  uvicorn app:app --port 8080
```

`http://127.0.0.1:8080`을 열고 비밀번호 `pw`로 로그인합니다. 메시지에 "승인"을 넣으면 승인 카드가 나옵니다. 모의 서버에서는 채팅과 예약 작업 화면을 볼 수 있습니다. 작업 배정, Claude Code, 척척은 아래 도구를 설치하고 로그인해야 동작합니다.

### 실제로 쓰려면

1. [Hermes Agent](https://github.com/NousResearch/hermes-agent)를 설치하고 API 서버를 켭니다.
2. 사용할 에이전트(Claude Code, Codex)를 설치하고 로그인합니다. 척척에는 `ffmpeg`, Codex 격리에는 `bubblewrap`도 필요합니다.
3. Claude Code가 시작할 폴더를 만듭니다: `mkdir -p ~/projects`
4. 터미널 두 개에서 각각 가상환경을 켜고(`. .venv/bin/activate`) 아래 환경변수를 정한 뒤, 하나씩 실행합니다.
   ```bash
   uvicorn app:app --host 127.0.0.1 --port 8080   # 터미널 1: 웹 서버
   python runner.py                               # 터미널 2: 실행기
   ```
5. 휴대폰에서 접속하려면 서버와 휴대폰을 같은 Tailscale 네트워크에 두고 `tailscale serve --bg --http=80 http://127.0.0.1:8080`을 실행합니다. 이때 `COOKIE_SECURE=0`이 필요합니다.
6. (선택) 외부 AI 앱을 연결하려면 새 구글 문서를 만들어 서비스 계정에 편집자로 공유합니다. 웹의 작업 → 에이전트 관리 → 외부 에이전트 연결에서 문서 링크를 넣고, 나오는 글을 그 앱에 붙여넣습니다.

| 환경변수 | 설명 |
|---|---|
| `WEB_PASSWORD`, `SESSION_SECRET` | 필수. 웹 비밀번호와 세션 서명 키 |
| `HERMES_API_KEY`, `HERMES_API_BASE` | Hermes API 서버의 키와 주소 (기본 `http://127.0.0.1:8642`) |
| `COOKIE_SECURE` | HTTPS가 아니면 `0` |
| `WEB_URL` | 알림에 넣을 웹 주소 |
| `CLAUDE_ROOT`, `CLAUDE_MODEL` | Claude Code의 시작 폴더(기본 `~/projects`)와 기본 모델 |
| `CLAUDE_BIN`, `CODEX_BIN`, `HERMES_BIN` | 실행 파일 위치 (기본 `~/.local/bin/claude`, `~/.npm-global/bin/codex`, `~/.local/bin/hermes`) |
| `JOB_DELIVER` | 완료 알림을 받을 곳. 예: `telegram:<chat_id>` |
| `GOOGLE_KEY_FILE` | 구글 문서 연동에 쓰는 서비스 계정 키 파일 |

## 테스트

```bash
pytest
```

로그인과 보안 검사, 작업 배정과 중지, 에이전트 격리, 구글 문서로 답 주고받기, 척척의 초안 검사를 확인합니다. 사진 편집 테스트에는 `ffmpeg`, 격리 테스트에는 `bubblewrap`이 필요합니다.

## 공개본에서 제외한 것

- 다른 앱을 자동으로 조작하는 기능과 자동 게시 기능. 그래서 외부 AI 앱은 앱의 예약 기능으로 문서를 확인하거나 사용자가 "작업 확인"이라고 말하면 일을 시작하고, 척척은 초안까지만 만듭니다.
- 개인 계정, 서버 주소, 대화와 작업 기록
- 오피스 화면에 쓰던 AI 서비스 로고

## 개발 방법과 출처

이 저장소의 코드는 AI 코딩 도구인 Claude와 Codex를 활용해 작성했습니다. 아래는 가져다 쓴 것입니다.

| 이름 | 용도 | 라이선스 |
|---|---|---|
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | 총괄 에이전트, 작업 보드 (별도 설치) | MIT |
| [pixel-agents](https://github.com/pixel-agents-hq/pixel-agents) | 오피스 화면의 캐릭터 그림 | MIT ([고지](static/office/cast/NOTICE.md)) |
| [marked](https://github.com/markedjs/marked) | 마크다운 표시 | MIT |
| [DOMPurify](https://github.com/cure53/DOMPurify) | HTML 정화 | Apache-2.0 / MPL-2.0 |
| Pretendard | 사진에 얹는 글꼴 | [OFL](fonts/LICENSE.txt) |
| Noto Sans KR | 웹 화면 글꼴(일부 글자만) | [OFL](static/fonts/NOTICE.txt) |

Claude Code, Codex, OpenRouter, Google Docs, Telegram, Tailscale은 각 회사의 서비스이며 이 저장소에 포함되어 있지 않습니다.
