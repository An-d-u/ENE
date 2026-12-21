<p align="center">
  <img src="assets/icons/tray_icon.png" alt="ENE 아이콘" width="96" />
</p>

<h1 align="center">ENE</h1>

<p align="center">
  <strong>Live2D 존재감, 장기기억, 화면 인식을 갖춘 데스크톱 AI 동반자.</strong>
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.ja.md">日本語</a>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" />
  <img alt="PyQt6" src="https://img.shields.io/badge/PyQt6-Desktop-41CD52?logo=qt&logoColor=white" />
  <img alt="Avatar" src="https://img.shields.io/badge/Avatar-Live2D%20%26%20Image-FF6B81" />
  <img alt="UI Languages" src="https://img.shields.io/badge/UI-EN%20%7C%20KO%20%7C%20JA-6E56CF" />
  <img alt="Coverage Gate" src="https://img.shields.io/badge/coverage%20gate-80%25-1f883d" />
  <img alt="Status" src="https://img.shields.io/badge/status-active%20development-1f883d" />
</p>

<p align="center">
  <a href="#미리보기">미리보기</a> •
  <a href="#왜-ene인가요">왜 ENE인가요</a> •
  <a href="#핵심-기능-한눈에-보기">핵심 기능</a> •
  <a href="#빠른-시작">빠른 시작</a> •
  <a href="#기능-및-설정-가이드">상세 가이드</a> •
  <a href="#상세-문서">문서</a> •
  <a href="#개발-및-로컬-빌드">개발</a>
</p>

> [!IMPORTANT]
> **소스 공개 안내:** 완성 APK, Windows ZIP, Cubism Core, Live2D 모델 파일은 이 저장소에 포함하지 않습니다. 실행 또는 빌드 전에 [Core 직접 설치 및 로컬 빌드 안내](docs/source-only-build.md)를 먼저 따라 주세요.

---

## 미리보기

| 데스크톱 동반자 | 채팅과 컨트롤 |
| :---: | :---: |
| ![ENE 데스크톱 미리보기](docs/screenshots/ene-desktop-preview.png) | ![ENE 데스크톱 미리보기 2](docs/screenshots/ene-desktop-preview-2.png) |

---

## 왜 ENE인가요?

ENE는 단순한 채팅 창이 아니라 **존재감**을 중심으로 설계된 데스크톱 AI 파트너입니다. 바탕화면 위에 머물며 시간이 지날수록 대화를 기억하고, 원할 때 화면을 함께 보며, 립싱크된 음성으로 대답하고, 일기·Obsidian 노트·모바일 컴패니언 대화까지 자연스럽게 이어 줍니다.

- **생동감 있는 데스크톱 존재감** — 포즈 중심 대화 동작, 감정 연계 제스처, 모델 인식 립싱크를 지원하는 상주형 Live2D 오버레이와, 커스텀 일러스트·생성 이미지를 활용할 수 있는 **이미지 아바타 모드**를 제공합니다.
- **시간이 쌓이는 기억과 관계** — 다층 장기기억(요약, 주제 기억 단서, 과거 경험 회상, 사용자·ENE 프로필), 다축 기분 엔진, 단기·장기 목표, 약속 리마인더, 세션 사이의 **생활 기록**, 그리고 **기억 관리 → 함께한 시간** 대화 달력·시간대 통계를 지원합니다.
- **PC와 모바일을 잇는 시각 맥락** — Windows 다중 모니터 또는 특정 앱 창을 공유해 질문 시 화면을 참조하거나 주기적 자동 관찰을 켤 수 있으며, 당시 장면 요약(`본 장면`)도 다시 확인할 수 있습니다. 페어링된 안드로이드 앱(`ENE_APP`)에서는 카메라 공유까지 연결됩니다.
- **유연한 공급자 조합과 Markdown 프롬프트** — 다양한 LLM·TTS·임베딩 공급자를 자유롭게 조합하고, 자동 웹 검색과 `/diary`·`/note`(Obsidian CLI)를 사용할 수 있으며, Python 코드 수정 없이 Markdown 파일만으로 ENE의 말투와 성격을 조정할 수 있습니다.

> [!NOTE]
> ENE는 활발히 개발 중인 개인 오픈소스 프로젝트입니다. Windows 로컬 환경에서 실사용 가능한 수준으로 운영 중이며, 첫 실행 온보딩, 패키징 릴리스, 다양한 환경 검증을 계속 확장하고 있습니다.

---

## 핵심 기능 한눈에 보기

| 영역 | 주요 기능 |
| :--- | :--- |
| **아바타 & 존재감** | 트레이 기반 PyQt6 데스크톱 오버레이, Live2D 포즈 중심 대화 동작·감정 제스처, 모델 인식 viseme 립싱크, 감정별 위치 조정이 가능한 이미지 아바타 모드 |
| **기억 & 상태** | 장기기억 요약·사실, 주제 기억(`knowledge_map.json`), 과거 경험 회상, 사용자·ENE 프로필, 다축 기분 엔진, 단기·장기 목표(`ene_goals.json`), 약속 후속 대화, 생활 기록, **기억 관리 → 함께한 시간** 통계 |
| **화면 & 카메라 인식** | Windows 다중 모니터·단일 창 공유, 텍스트·음성 화면 질문, 주기 설정 가능한 자동 관찰, **본 장면** 요약 열람, 잠금·UAC·절전 자동 보호, 페어링된 안드로이드 카메라 공유 |
| **음성 (TTS & STT)** | `GPT-SoVITS HTTP`(스트리밍 지원), `Genie-TTS HTTP`, `Fish Audio`, `OpenAI Audio Speech` / OpenAI 호환, `ElevenLabs`, 브라우저 기본 TTS, TTS 중단이 가능한 PTT 음성 입력 |
| **일상 워크플로우** | 이미지·문서 첨부, 자동 로컬 웹 검색, `/diary` 일기 작성, `/note` 계획·실행 노트 작업, Obsidian CLI 체크 파일 맥락 연동, 캘린더 이벤트 추출, 자리 비움 안부(화면 미캡처) |
| **공급자 & 모바일 연동** | `Google Gemini`, `OpenAI`, `Anthropic Claude`, `OpenRouter`, `DeepSeek`, `Ollama`, `Custom API` 지원; **한국어·영어·일본어** UI 로케일; 안드로이드 컴패니언 앱(`ENE_APP`) 동기화 |

---

## 빠른 시작

### 사전 준비

- **Python 3.11+** (전체 데스크톱 오버레이 및 화면 공유 기능은 Windows 권장)
- **Cubism Core for Web** (Live2D 모드 사용 시 필수) — [docs/source-only-build.md](docs/source-only-build.md) 안내에 따라 수동 설치
- **사용 권한이 있는 Live2D 모델**(`.model3.json`) 또는 이미지 아바타용 **감정 이미지 폴더**

### 1. 가상환경 생성 및 의존성 설치

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

### 2. ENE 실행

```powershell
python main.py
```

ENE는 시스템 트레이 아이콘을 사용하는 PyQt6 데스크톱 앱으로 실행됩니다. 트레이 아이콘을 우클릭해 **설정** 창을 열 수 있습니다.

### 3. 첫 설정 추천 순서

1. `python main.py`로 ENE를 실행하고 트레이 아이콘에서 **설정** 창을 엽니다.
2. LLM 공급자, 모델, API 키를 입력합니다.
   - **변경사항 저장**을 누르면 다음 메시지부터 새 설정으로 대화가 이어집니다. 이미 보낸 메시지에는 기존 모델이 답합니다. 모델이나 공급자를 바꾼 뒤 화면이나 모바일 카메라를 공유하려면 공유를 다시 켜세요.
   - Gemini는 **LLM 설정 → 모델과 응답 스타일 → 추론 수준**에서 [모델이 지원하는 수준](https://aistudio.google.com/docs/thinking#thinking-levels)을 선택할 수 있습니다. `gemini-helium`에서 빠른 답변을 원하면 **최소 (minimal)** 를 선택하세요. **모델 기본값**으로 되돌리면 추론 수준 지정을 해제합니다.
   - 추론 수준은 모델별로 저장됩니다. 지원 수준을 알 수 없는 모델은 메뉴가 숨겨집니다.
3. 직접 준비한 Live2D 모델의 `.model3.json`을 선택해 표정 이름을 확인하거나, **이미지 아바타 모드**로 전환합니다.
4. **사용자 프로필**과 **ENE 프로필**을 입력해 처음부터 대화가 자연스럽게 이어지도록 맞춥니다.
5. 메모리 검색을 위해 **Google Gemini (`gemini-embedding-2`)** 임베딩을 설정합니다.
6. 일반 텍스트 채팅이 정상 동작하는지 먼저 확인한 뒤 TTS를 켜고 조정합니다.
7. 로컬 노트 작업이 필요할 때만 **Obsidian CLI** 연동을 켭니다.

### 권장 시작 조합

대화 품질, 안정적인 메모리 회상, 캐릭터다운 음성을 비교적 적은 설정 부담으로 함께 확보할 수 있는 기본 조합입니다.

| 역할 | 권장 공급자 | 참고 사항 |
| :--- | :--- | :--- |
| **메인 LLM** | `Google Gemini` | API 키 입력 후 특별한 이유가 없다면 기본 Gemini 모델부터 시작 권장 |
| **TTS** | `GPT-SoVITS HTTP` | 캐릭터다운 음성 연출에 적합; 테스트 전 GPT-SoVITS 서버를 먼저 실행 |
| **임베딩** | `Google Gemini` (`gemini-embedding-2`) | ENE의 메모리 임베딩 흐름에 권장되는 모델 |

> [!TIP]
> 앱 UI는 **한국어**, **영어**, **일본어** 로케일을 제공합니다. 실제 프롬프트 언어, 응답 언어, TTS 발화 언어는 선택한 공급자, 프롬프트 파일, 모델 설정에 따라 달라질 수 있습니다.

---

## 기능 및 설정 가이드

각 항목을 클릭하면 상세 설정 방법, 동작 규칙, 문제 해결 팁을 펼쳐 볼 수 있습니다.

<details>
<summary><strong>GPT-SoVITS 빠른 설정, 스트리밍 및 자주 막히는 문제</strong></summary>

GPT-SoVITS는 일반 기본 TTS보다 훨씬 캐릭터다운 목소리를 만들기 쉬워, ENE를 단순 도우미가 아닌 동반자처럼 느끼게 해 줍니다.

**설정 순서**
1. 먼저 GPT-SoVITS HTTP 서버를 실행합니다.
2. 트레이 아이콘에서 **설정** 창을 열고 TTS 섹션으로 이동합니다.
3. 공급자를 `GPT-SoVITS HTTP`로 선택합니다.
4. `API URL`에 서버 주소를 입력합니다.
5. `Reference Audio Path`에 유효한 참조 음성 파일 경로를, `Reference Text`에 정확히 일치하는 대사를 입력합니다.
6. 참조 언어와 대상 언어를 확인한 뒤 저장합니다.
7. 추가 옵션을 켜기 전에 일반 텍스트 채팅과 비스트리밍 음성 재생이 정상 동작하는지 먼저 확인합니다.

> 첫 결과를 좋게 만들려면 짧고 깨끗한 참조 음성과 정확히 일치하는 참조 텍스트·언어 설정을 사용하는 것이 중요합니다. 현재 기본 동반자 분위기에 빠르게 맞추고 싶다면 일본어 기준으로 시작하는 편이 가장 쉽습니다.

**스트리밍 모드 켜기**
- `음성 설정 → 음성 출력 (TTS)`에서 `GPT-SoVITS 스트리밍 TTS 사용`을 켜면 전체 음성이 완성되기 전에 더 빠르게 말하기 시작합니다.
- 먼저 일반 비스트리밍 재생이 안정적인지 확인한 뒤 스트리밍을 켜서 비교하는 것을 권장합니다.

**자주 막히는 문제**
- **아예 소리가 안 남**: GPT-SoVITS 서버 실행 여부, `API URL`, 그리고 실제 선택된 TTS 공급자가 `GPT-SoVITS HTTP`인지 확인하세요.
- **텍스트 답변은 나오는데 말은 안 함**: 공급자 설정뿐 아니라 TTS 자체 활성화 스위치가 켜져 있는지 확인하세요.
- **음성이 이상하거나 불안정함**: 참조 음성, 참조 텍스트, 언어 설정이 서로 정확히 일치하지 않는 경우가 많습니다.
- **스트리밍이 끊기거나 지연됨**: 스트리밍을 끄고 일반 재생이 안정적인지 확인한 뒤 다시 켜서 비교해 보세요.
- **음질이 약함**: 더 깨끗한 참조 음성, 정확한 참조 텍스트, 샘플과 일치하는 언어 값을 다시 지정해 보세요.
- **말은 하는데 ENE답지 않음**: `sub_prompt_body.md`에서 말투(spoken style)를 다듬고 음성 설정도 함께 점검해 보세요.

</details>

<details>
<summary><strong>화면 공유, 자동 관찰 및 모바일 카메라 연동</strong></summary>

**Windows 화면 공유**
- 우측 상단 **⋯ → 화면 공유**에서 **질문할 때 화면 보기**와 **화면의 변화를 보고 먼저 말하기**를 각각 켤 수 있습니다.
- **전체 화면** 탭에서 공유할 모니터를 한 대 이상 체크하거나(여러 대를 고르면 배치에 맞춰 한 장으로 합쳐짐), **창** 탭에서 앱 창 하나를 고릅니다.
- 음성 질문에는 녹음을 마친 순간의 화면을 사용합니다.
- 화면을 보낼 수 있는 API 형식이면 새 모델이거나 모델 메타데이터를 조회할 수 없어도 화면 질문을 시도할 수 있습니다.

**보안·잠금 보호 및 상태 제어**
- Windows 잠금, UAC 확인 화면, 절전 중에는 화면 캡처와 전송을 자동으로 멈춥니다. 복귀 후 같은 대상이 유효하면 새 화면부터 이어서 공유하며, 선택한 창이 닫히거나 모니터 구성이 바뀐 경우 또는 로그오프·세션 연결 해제 시에는 다시 선택해야 합니다.
- 공유 중에는 좌측 상단에 작은 모니터 아이콘이 표시됩니다. 아이콘을 누르면 공유 대상, 사용 중인 기능, 이미지를 받을 모델과 로컬·원격 여부를 확인할 수 있으며, **공유 종료**를 누르면 두 화면 기능이 함께 멈춥니다.

**자동 관찰 및 본 장면 요약**
- 자동 관찰은 기본 **30초**마다 화면 변화를 확인하고, 변화가 있을 때 최소 **300초(5분)** 간격으로 모델에 판단을 요청합니다. PC **설정 → 동작 설정 → 감지·기록 → 화면을 보고 먼저 말 걸기** 또는 앱 **⋯ → 화면 관찰 설정**에서 두 값을 바꾸면 양쪽에 함께 적용됩니다.
- 장면 요약이 있는 답변에는 **사진 액자 아이콘**이 표시됩니다. 아이콘을 누르면 **본 장면** 창에서 당시 장면의 요약을 읽을 수 있습니다. 같은 설정 메뉴의 **질문할 때 본 장면**에서 이후 몇 턴 동안 참고할지 정할 수 있습니다(기본 **5턴**; **0**으로 설정해도 해당 답변에서 요약 열람 가능).

**화면·카메라 질문 수정과 리롤**
- 마지막 질문을 보낸 기기에서 같은 공유가 유지되는 동안 수정 내용을 저장하거나 리롤하면 이미지를 선택할 수 있습니다. **예**는 이전 이미지를 다시 보내고, **아니오**는 같은 화면이나 카메라에서 새 장면을 캡처해 보냅니다. 창을 닫으면 전송을 취소합니다.
- 새 답변이 표시되면 **본 장면** 요약도 갱신됩니다. PC 본체는 재전송용으로 마지막 장면 한 장을 메모리에 보관하며, 다음 질문을 받거나 공유를 종료하거나 대화를 초기화하면 폐기합니다. 직접 첨부한 사진은 기존 첨부를 사용합니다.

**페어링된 안드로이드 앱(`ENE_APP`) 카메라 공유**
- 페어링된 안드로이드 앱의 **＋ → 카메라 공유**에서 전면·후면 렌즈와 두 모드를 선택할 수 있습니다.
- PC 질문에는 선택한 PC 화면을, 앱 질문에는 휴대폰 카메라를 사용합니다. 자동 관찰은 마지막으로 질문한 기기를 따르며, 그 기기의 관찰을 끄면 멈춥니다.

</details>

<details>
<summary><strong>Live2D 대화 동작 (포즈 중심, 표정 연결 및 제스처)</strong></summary>

PC의 **설정 → 모델 설정 → 응답 동작 → 움직임 방식**에서 **포즈 중심**을 선택합니다(기본값은 **기존 ENE**이며, 이전 시선 선행 설정은 포즈 중심으로 전환됩니다).

- **동작 프리셋**: `기본`, `절제형`, `발랄형`, `부드러운형` 중에서 고릅니다. 절제형에서는 끄덕임이 짧은 맞장구로, 부드러운형에서는 고개 젓기가 부드러운 거절 동작으로 바뀝니다.
- **표정에 감정 동작 더하기**: 활성화하면 응답 표정에 맞춰 고개와 몸통이 함께 움직입니다. **모델 표정**에서 파일을 선택하면 **연결할 감정 동작**에 현재 연결이 표시됩니다(예: `happy`의 기본값은 **자동 (기쁨)**). 원하는 동작이나 **표정만 사용**을 지정해 저장할 수 있고, **자동**을 다시 선택하면 파일명 기준 기본 연결로 돌아갑니다. 이 설정은 모델별로 저장됩니다.
- **새 표정 추가**: 모델 옆 `emotions` 폴더에 `*.exp3.json` 파일을 넣은 뒤 **모델 표정** 옆 **새로고침**을 눌러 연결합니다. 자동 연결이 없는 표정은 동작을 지정할 때까지 표정만 표시합니다.
- **강도 및 추가 반복**: 감정 동작과 응답 제스처의 고개·몸통 강도는 각각 **0~200%**로 조절할 수 있으며, 포즈 중심은 몸통 Z축을 모델 중립값에 유지합니다. **응답 제스처 사용**을 켜면 **이 모델의 최대 추가 반복 횟수**를 **0~3회**로 설정할 수 있습니다(기본 `0회`는 첫 동작 1회 재생; 긴 답변에서는 음성이 이어지는 동안 설정 횟수까지 첫 동작 대비 `100%`, `90%`, `80%` 강도로 추가 재생).
- **모바일 동기화**: PC ENE와 `ENE_APP`을 함께 업데이트하면 휴대폰 캐릭터도 PC에서 저장한 현재 모델의 표정 연결, 프리셋, 강도, 추가 반복 횟수를 따릅니다. 휴대폰 화면에 돌아오면 현재 표정을 복원하고 다음 답변에서 감정 동작을 다시 재생합니다.

</details>

<details>
<summary><strong>이미지 아바타 모드</strong></summary>

Live2D 모델 전체를 제작하기 어려운 일러스트나 생성 이미지 환경에서는 **이미지 아바타 모드**를 사용할 수 있습니다.

- 같은 캐릭터의 감정별 이미지를 한 폴더에 모아 두고, 설정창에서 아바타 모드를 `image`로 전환합니다.
- `normal` 이미지는 필수이며, `normal.png`, `happy.png`, `sad.png`, `angry.webp`처럼 영어 감정 키를 파일명으로 사용합니다(지원 확장자: `.png`, `.webp`, `.jpg`, `.jpeg`).
- 등록된 감정 파일명은 내부 프롬프트의 사용 가능 감정 목록에 자동 반영되어, 모델이 폴더에 실제 존재하는 감정만 선택하도록 유도합니다.
- 설정창에서 감정별 이미지를 미리 보며 `scale`, `x`, `y` 위치를 이미지마다 독립적으로 조절할 수 있습니다. TTS 발화 중에는 입 이미지를 바꾸는 대신 아바타가 위아래로 살짝 움직이는 연출을 사용합니다.

</details>

<details>
<summary><strong>생활 기록 (세션 사이 활동 기록)</strong></summary>

**생활 기록**은 사용자가 자리를 비운 사이 ENE가 텍스트 기반 생활 환경에서 무엇을 했는지 기록하는 기능입니다. 기본값은 **비활성화**이며, `설정 → 동작 설정 → 감지·기록 → 생활 기록`에서 켤 수 있습니다(기본 최소 경과 시간: **60분**).

- 자유형 Markdown 생활 환경은 `설정 → 프롬프트 → 생활 환경`(`%AppData%/ENE/prompts/life_world.md`)에서 편집합니다. 의도적으로 비워 두면 생성을 건너뛰며 일반 채팅은 정상 진행됩니다.
- 사용자가 승인해 저장된 대화 요약이 있는 세션이 종료되면 시간 기준점이 만들어집니다(자동 요약도 검토창 승인 필요). 이후 대화가 비어 있는 상태로 시작한 실행에서 설정 시간이 지난 뒤 보낸 첫 일반 메시지에 생활 기록을 생성하고, 최신 성공 기록을 일반 답변의 임시 맥락에 포함합니다(최대 2회 순차 LLM 호출, 토큰 사용량 합산 표시).
- 너무 일찍 일반 메시지를 보내면 기준점은 보존되지만 해당 실행의 생성 기회는 닫히며, 명령이나 대화 초기화로는 기회가 소비되거나 다시 열리지 않습니다. 답변 리롤 시 생활 기록은 재생성되지 않으며, 기록 오류나 생성 실패가 일반 채팅을 막지 않습니다.
- `··· → 생활 기록`에서 날짜별로 기록을 열람할 수 있습니다. 과거 기록은 읽기 전용이고 최신 기록만 재생성할 수 있으며, 재생성 실패 시 기존 기록을 유지합니다.

ENE 데이터를 옮기거나 복원할 때는 아래 **파일 3개를 함께 백업**하세요.
- `%AppData%/ENE/life_records.json`
- `%AppData%/ENE/life_session_state.json`
- `%AppData%/ENE/prompts/life_world.md`

자세한 운영 규칙, 복구, 개인정보 점검은 [docs/life_records.md](docs/life_records.md)를 참고하세요.

</details>

<details>
<summary><strong>음성 (TTS / STT), 립싱크 및 PTT</strong></summary>

**지원 TTS 경로**
- `GPT-SoVITS HTTP` (일반 및 스트리밍)
- `Genie-TTS HTTP`
- `Fish Audio` — 상세 설정은 [docs/fish-audio-tts.md](docs/fish-audio-tts.md) 참고
- `OpenAI Audio Speech` 및 `OpenAI Compatible Audio Speech`
- `ElevenLabs`
- 브라우저 기본 TTS (`speechSynthesis`)

**립싱크 및 PTT 중단**
- 화면 텍스트, 음성 재생, Live2D 입 움직임의 타이밍을 맞춥니다. 입 파라미터가 풍부한 모델은 모델 인식 립싱크 프로필과 viseme blending을 사용하고, 단순 모델은 기본 입 열림 방식으로 폴백합니다.
- PTT(Push-to-Talk)를 누르면 ENE가 말하는 도중에도 현재 TTS를 즉시 중단하고 음성 입력을 시작할 수 있습니다.
- PC 최대 녹음 시간은 기본 **30초**이며 `%AppData%/ENE/config.json`의 `stt_max_record_sec`로 **1~300초**까지 조정할 수 있습니다. 휴대폰 음성 입력도 같은 설정을 따르며 최대 **30초**까지 녹음합니다.

</details>

<details>
<summary><strong>노트 (`/diary`, `/note`) 및 Obsidian CLI 연동</strong></summary>

ENE는 두 가지 노트 지향 슬래시 명령을 제공합니다.
- `/diary` — 일기형 로컬 작성 및 완료 후속 대화
- `/note` — 계획과 실행 기반의 구조화된 노트 작업

**Obsidian CLI** 연동을 켜면 체크된 Obsidian 파일을 확인하고, 선택한 파일 맥락을 프롬프트에 포함하며, 제어된 노트 작업을 실행할 수 있습니다. 지원하는 명령 목록은 [docs/obsidian_cli_commands.md](docs/obsidian_cli_commands.md)를 참고하세요.

</details>

<details>
<summary><strong>프롬프트 파일 및 사용자 데이터 폴더 (<code>%AppData%/ENE</code>)</strong></summary>

ENE는 사용자가 편집할 수 있는 설정, 상태, Markdown 프롬프트 파일을 로컬 사용자 데이터 폴더(Windows: `%AppData%/ENE`)에 저장합니다.

| 경로 | 역할 |
| :--- | :--- |
| `config.json` | 런타임 설정, 기능 토글, 선택한 모델 경로(재시작 후 유지) |
| `api_keys.json` | 공급자 API 키 및 비밀값 (절대 커밋 금지) |
| `memory.json` | 장기기억 요약, 사실, 메타데이터 |
| `knowledge_map.json` | 키워드 기반 주제 기억 단서 |
| `user_profile.json` | 학습 및 사용자 편집 프로필 사실 |
| `ene_goals.json` | ENE의 단기·장기 목표 상태 |
| `calendar.json`, `mood_state.json`, `obs_config.json` | 캘린더 신호, 다축 기분 상태, Obsidian 설정 |
| `life_records.json`, `life_session_state.json` | 생활 기록 데이터 및 세션 기준점 상태 |
| `prompts/base_system_prompt.md` | ENE의 핵심 정체성, 관계, 기본 행동 |
| `prompts/sub_prompt_body.md` | 말투와 추가 행동 규칙 |
| `prompts/emotion_guides.md` | 표정 키와 사용 지침 |
| `prompts/life_world.md` | 생활 기록에서 사용하는 자유형 Markdown 생활 환경 |

일반 채팅은 기본 프롬프트, 코드 생성 분석·일정·약속 규칙, 런타임 계약, 보조 프롬프트 본문, 모델 인식 표정 지침을 조합합니다. `/note` 계획 흐름은 더 제한된 전용 맥락을 사용합니다.

> [!WARNING]
> 실제 비밀값은 반드시 `api_keys.json`에 보관하세요. 개인 API 키, 비공개 모델 자산, 개인 음성, 메모리 파일, 프로필 파일, 디버그 로그는 공개 저장소에 커밋하지 마세요.

</details>

---

## 상세 문서

> [!NOTE]
> 필수 설치 및 로컬 빌드 안내는 한국어·영어·일본어로 제공하며, 그 외 운영·참고 문서는 현재 한국어로 관리합니다.

| 문서 | 언어 | 다루는 내용 |
| :--- | :---: | :--- |
| [docs/source-only-build.md](docs/source-only-build.md) | KO / EN / JA | Cubism Core 수동 설치, 해시 검증, PC / Android 로컬 빌드 |
| [docs/life_records.md](docs/life_records.md) | 한국어 | 생활 기록 운영, 복구, 백업 단위, 개인정보 점검 |
| [docs/debug-mode.md](docs/debug-mode.md) | 한국어 | 디버그 로그(`log/`) 저장 형식 및 마스킹된 진단 공유본 생성 |
| [docs/fish-audio-tts.md](docs/fish-audio-tts.md) | 한국어 | Fish Audio TTS 연결, 저장 방식, 오류 안내 |
| [docs/obsidian_cli_commands.md](docs/obsidian_cli_commands.md) | 한국어 | `/note` 워크플로우용 Obsidian CLI 명령 레퍼런스 |
| [TESTING.md](TESTING.md) | 한국어 | 테스트 가이드 및 집중 회귀 테스트 묶음 |

---

## 개발 및 로컬 빌드

### 프로젝트 구조

```text
main.py                     PyQt 진입점과 런타임 프리로드
src/core/app.py             애플리케이션 조립
src/core/app_*_bootstrap.py LLM, 메모리, TTS, 프로필 시작 헬퍼
src/core/bridge.py          QWebChannel 브릿지 facade
src/core/bridge_mixins/     기능별 브릿지 mixin 모듈
src/ai/                     LLM/TTS 클라이언트, 메모리, 웹 검색, 프롬프트, 목표, 기분
src/ui/                     설정창과 데스크톱 UI 헬퍼
assets/web/                 Live2D 웹 런타임 (Cubism Core 제외)
assets/live2d_models/       로컬 전용 모델 디렉터리 (모델 파일 미포함)
scripts/                    셋업 및 Windows 릴리스 빌드 스크립트
tools/                      컴패니언 캐릭터 내보내기 및 검증 도구
tests/                      단위 테스트 및 회귀 테스트
```

### 린트, 테스트 및 커버리지

CI는 **Linux**와 **Windows**에서 **Python 3.11**로 실행되며, `src` 기준 **80%** 커버리지 게이트를 유지합니다.

```powershell
pip install -r requirements-dev.txt

# 빠른 문법 / 정적 검사
python -m ruff check . --select E9,F63,F7,F82

# CI 기준 커버리지 게이트
python -m coverage run --source=src -m pytest -q
python -m coverage report --show-missing --skip-empty --precision=6 --fail-under=80
```

집중 회귀 테스트 묶음과 상세 테스트 방법은 [TESTING.md](TESTING.md)를 참고하세요.

### 디버그 로그

문제 진단이 필요하면 `설정 → 동작 설정 → 감지·기록 → 디버그 → 디버그 로그 저장`을 켜세요(기본값 꺼짐). ENE 실행 폴더의 `log/`에 프롬프트 전문, LLM·TTS 모델, 생성 시간, 오류 원문을 기록합니다. 로그에는 대화와 개인정보가 포함될 수 있으므로 외부 공유 시에는 내장된 **진단 공유본 만들기** 기능을 사용하세요([docs/debug-mode.md](docs/debug-mode.md)).

### 웹 런타임 자산 및 Windows 포터블 빌드

저장소는 Cubism Core를 제외한 웹 실행부 소스와 재배포 가능한 라이브러리를 포함합니다. Core는 [docs/source-only-build.md](docs/source-only-build.md)를 따라 직접 설치해야 하며, 아래 명령은 공개 라이브러리 2종만 준비하고 Core는 다운로드하지 않습니다.

```powershell
python scripts/setup_web_libs.py
```

로컬에서 포터블 Windows 릴리스를 빌드하면 `release/` 아래에 `ENE.exe`와 `assets/icons`, `assets/web`을 묶은 ZIP이 생성됩니다.

```powershell
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
python scripts/build_windows_release.py --version v0.1.0
```

> [!CAUTION]
> 생성된 ZIP은 **로컬 전용**입니다. Cubism Core, SDK 압축파일, 모델 파일, 개인 음성, API 키, 대화, 설정, 완성 바이너리를 공개 저장소나 릴리스에 올리지 마세요.

---

## 로드맵

- 첫 실행 온보딩과 설정 검증 개선
- 패키징된 데스크톱 릴리스 다듬기
- 설정, 프롬프트, 프로필, 메모리 가져오기/내보내기
- 메모리 제어 개선과 Memory 2.0 JSON 저장소의 SQLite 전환
- 표정 선택과 능동적 대화 타이밍 개선
- 공급자 설정 안내 강화
- 안정성에 도움이 되는 범위에서만 큰 bridge/runtime 표면 축소

---

## 서드파티 라이선스

- ENE는 웹 UI의 여러 컨트롤에서 `paperclip`, `pencil`, `rotate-ccw` 같은 Lucide SVG 아이콘을 인라인으로 사용합니다.
- 이 아이콘은 프로젝트 UI에서 직접 사용되며 Forui framework를 통해 제공되지 않습니다.
- Lucide 아이콘은 ISC License로 배포됩니다.
- 이 아이콘 자산이나 수정된 SVG markup을 재배포할 때는 적절한 upstream attribution과 license notice를 유지하세요.
