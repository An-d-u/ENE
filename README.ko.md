# <p align="center"><img src="assets/icons/tray_icon.png" alt="ENE 아이콘" width="96" /></p>

<h1 align="center">ENE</h1>

> 소스 공개 안내: 완성 APK·Windows ZIP·Core·모델은 제공하지 않습니다. 실행·빌드 전에 [Core 직접 설치 및 로컬 빌드 안내](docs/source-only-build.md)를 따르세요.

<p align="center">
  Live2D 존재감을 가진 장기기억 기반 AI 데스크톱 동반자.
</p>

<p align="center">
  <a href="README.md">English</a> |
  <a href="README.ko.md">한국어</a> |
  <a href="README.ja.md">日本語</a>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" />
  <img alt="PyQt6" src="https://img.shields.io/badge/PyQt6-Desktop-41CD52?logo=qt&logoColor=white" />
  <img alt="Live2D" src="https://img.shields.io/badge/Live2D-Overlay-FF6B81" />
  <img alt="Coverage" src="https://img.shields.io/badge/coverage%20gate-80%25-1f883d" />
  <img alt="Status" src="https://img.shields.io/badge/status-active%20development-1f883d" />
</p>

ENE는 작업 공간 위에 머무는 데스크톱 AI 파트너입니다. Live2D 오버레이, 장기기억, 개인화 프롬프트, 음성 출력, 노트, 목표, 약속, 기분 상태, 능동적 맥락을 하나의 동반자형 데스크톱 앱으로 묶습니다.

단순한 채팅 창을 목표로 하지 않습니다. ENE는 바탕화면 위의 존재감, 기억, 표정과 움직임, 필요할 때의 음성 출력, 노트와 리마인더 같은 일상 흐름을 중심에 둡니다.

> [!NOTE]
> ENE는 활발히 개발 중인 개인 프로젝트입니다. 사용할 수 있는 상태지만, 다양한 PC 환경과 공급자 조합에서 충분히 검증된 안정 버전은 아닙니다.

> [!IMPORTANT]
> 메모리 임베딩 흐름은 현재 Voyage 조합이 가장 안정적으로 테스트되었습니다. 다른 공급자는 이후 개선될 수 있습니다.

> [!TIP]
> 실용적인 기본 조합으로는 메인 LLM에 `Google Gemini`, TTS에 `GPT-SoVITS HTTP`를 추천합니다.

## 미리보기

| 데스크톱 동반자 | 채팅과 컨트롤 |
| :---: | :---: |
| ![ENE 데스크톱 미리보기](docs/screenshots/ene-desktop-preview.png) | ![ENE 데스크톱 미리보기 2](docs/screenshots/ene-desktop-preview-2.png) |

## 주요 기능

- 트레이 기반 데스크톱 앱으로 Live2D 동반자 오버레이를 표시합니다.
- 성격, 프롬프트, 메모리, 프로필, 기분 맥락을 사용해 채팅합니다.
- 이미지와 문서 첨부를 대화에 포함할 수 있습니다.
- 요약, 사실, 메타데이터, 검색 맥락을 포함한 장기기억을 저장합니다.
- 사용자 프로필과 ENE 프로필을 유지해 대화를 점점 개인화합니다.
- 여러 축의 기분 상태를 추적하고 말투, 표정 지침, UI 피드백에 반영합니다.
- ENE의 단기/장기 목표 상태를 관리합니다.
- 대화 중 생긴 약속을 기억하고 정해진 시점에 자연스럽게 다시 꺼냅니다.
- `/diary`로 일기형 내용을 저장합니다.
- `/note`로 노트 계획과 실행 흐름을 사용할 수 있습니다.
- Obsidian CLI 연동 시 선택된 파일 맥락을 프롬프트에 포함하고 제어된 노트 작업을 실행할 수 있습니다.
- 캘린더형 이벤트와 대화 활동 신호를 추출합니다.
- TTS, 브라우저 음성, 스트리밍 TTS, PTT 중단, 모델 인식 립싱크를 지원합니다.
- 자리 비움 안부를 켜면 대화와 PC 입력이 모두 뜸해졌을 때 채팅에 한마디를 남깁니다. 이 기능은 화면을 캡처하지 않습니다.
- Windows에서는 우측 상단 **⋯ → 화면 공유**에서 **질문할 때 화면 보기**와 **화면의 변화를 보고 먼저 말하기**를 각각 켤 수 있습니다. **전체 화면** 탭에서 공유할 모니터를 한 대 이상 체크하거나 **창** 탭에서 앱 창 하나를 고르세요. 모니터를 여러 대 고르면 선택한 화면이 배치에 맞춰 한 장에 담깁니다. 선택한 모니터의 연결이 끊기면 공유가 종료됩니다. 음성 질문에는 녹음을 마친 순간의 장면을 사용합니다.
- 공유 중에는 좌측 상단에 작은 모니터 아이콘이 표시됩니다. 아이콘을 누르면 공유 대상, 사용 중인 기능, 이미지를 받을 모델과 로컬·원격 여부를 확인할 수 있습니다. **공유 종료**를 누르면 두 화면 기능이 함께 멈춥니다. 모델이 지원하는 것으로 확인된 경우에만 공유를 시작할 수 있습니다.
- 페어링된 안드로이드 앱은 **＋ → 카메라 공유**에서 전면·후면 렌즈와 두 모드를 고를 수 있습니다. PC 질문에는 선택한 PC 화면을, 앱 질문에는 휴대폰 카메라를 사용합니다. 자동 관찰은 마지막으로 질문한 기기를 따르며 그 기기의 관찰을 끄면 멈춥니다.
- 자동 관찰은 기본 30초마다 화면 변화를 확인하고, 변화가 있을 때 최소 300초(5분) 간격으로 모델에 판단을 요청합니다. PC **설정 → 동작 설정 → 감지·기록 → 화면을 보고 먼저 말 걸기** 또는 앱 **⋯ → 화면 관찰 설정**에서 두 값을 바꾸면 양쪽에 함께 적용됩니다.
- 장면 요약이 있는 답변에는 **사진 액자 아이콘**이 표시됩니다. 아이콘을 누르면 **본 장면** 창에서 당시 장면의 요약을 읽을 수 있습니다. PC **설정 → 동작 설정 → 감지·기록 → 질문할 때 본 장면** 또는 앱 **⋯ → 화면 관찰 설정**에서 이후 몇 턴 동안 참고할지 정합니다. 기본은 5턴이며 0으로 설정해도 해당 답변에서 요약을 열 수 있습니다.
- 설정창에서 모델, 프롬프트, 프로필, TTS, 테마, 단축키, 메모리, Obsidian, 목표, 동작을 조정합니다.

## 현재 상태

ENE는 실제 로컬 개발 흐름을 갖춘 활성 개발 프로젝트입니다.

- 모델 데이터는 포함하지 않습니다. 사용 권한이 있는 모델을 직접 준비하세요.
- 사용자가 선택한 모델 경로는 재시작 후에도 유지됩니다.
- Live2D 모드와 함께 이미지 아바타 모드도 사용할 수 있으며, 감정별 이미지 전환과 이미지별 위치 조정이 가능합니다.
- `ene_goals.json`을 통해 ENE의 목표 상태를 유지할 수 있어, 단기/장기 목표 맥락을 동반자 동작에 반영할 수 있습니다.
- LLM 공급자 생성은 공급자별 모듈과 호환 facade로 분리되어 있습니다.
- 앱 시작 책임은 LLM, 메모리, TTS, 프로필 bootstrap 모듈로 나뉘어 있습니다.
- 큰 브리지 책임은 점차 더 작은 bridge mixin과 service 경계로 분리되어 안정성을 높이는 방향으로 정리되고 있습니다.
- CI는 Linux와 Windows에서 Python 3.11로 실행됩니다.
- 선별 대상 기준 커버리지 게이트는 현재 `80%`입니다.

첫 실행 안내, 패키징 릴리스, 설정 가져오기/내보내기, 공개 문서는 계속 개선 중입니다.

## 지원 언어

앱 UI 로케일은 다음 언어를 포함합니다.

- 영어
- 한국어
- 일본어

프롬프트 언어, 실제 답변 언어, TTS 언어는 선택한 공급자, 프롬프트 설정, 모델 동작에 따라 달라질 수 있습니다.

## 빠른 시작

### 1. 가상환경 생성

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

ENE는 PyQt 데스크톱 앱으로 실행되며 트레이 아이콘을 사용합니다. 설정창은 트레이 아이콘을 우클릭해서 열 수 있습니다.

**기억 관리 → 함께한 시간**에서 올해 1월부터 12월까지의 대화 달력과 시간대별 분포를 볼 수 있습니다. 통계는 현재 대화와 보관된 기억에서 질문·답변의 시각을 확인할 수 있는 기록을 집계합니다.

### 3. 공급자와 키 설정

ENE는 사용자 편집 가능한 런타임 파일을 사용자 데이터 폴더에 저장합니다.

- Windows: `%AppData%/ENE`

주요 파일:

- `config.json` - 런타임 설정과 기능 토글
- `api_keys.json` - 공급자 키와 비밀값
- `memory.json` - 장기기억 저장소
- `user_profile.json` - 사용자 프로필 사실
- `ene_goals.json` - ENE 목표 상태
- `calendar.json`, `mood_state.json`, `obs_config.json` - 보조 상태
- `prompts/*.md` - 편집 가능한 프롬프트 파일

> [!WARNING]
> 실제 비밀값은 `api_keys.json`에 두세요. 개인 API 키, 비공개 모델 자산, 메모리 파일, 프로필 파일은 커밋하지 마세요.

## 첫 설정 추천 흐름

1. `python main.py`로 ENE를 실행합니다.
2. 트레이 아이콘에서 설정창을 엽니다.
3. LLM 공급자, 모델, API 키를 설정합니다.
4. 직접 준비한 모델의 `.model3.json` 파일을 선택합니다.
5. 선택한 Live2D 모델의 표정 이름을 확인합니다.
6. 사용자 프로필과 ENE 프로필을 채웁니다.
7. 안정적인 메모리를 원하면 Voyage 임베딩을 설정합니다.
8. 텍스트 채팅이 정상 동작한 뒤 TTS를 켜고 조정합니다.
9. 로컬 노트 작업이 필요할 때만 Obsidian CLI 연동을 켭니다.

## 생활 기록

생활 기록은 승인된 대화 요약이 있는 세션의 종료부터 나중에 돌아온 시점까지 ENE가 텍스트 기반 생활 환경에서 무엇을 했는지 기록합니다. 기본값은 비활성화입니다. `설정 → 동작 설정 → 감지·기록 → 생활 기록`에서 켤 수 있으며, 세션 종료 후 최소 시간의 기본값은 60분이고 같은 곳에서 변경할 수 있습니다.

자유형 Markdown 생활 환경은 `설정 → 프롬프트 → 생활 환경`에서 편집합니다. 런타임 파일은 `%AppData%/ENE/prompts/life_world.md`입니다. 생활 환경을 의도적으로 비워 두면 생성을 건너뛰며 일반 채팅은 계속됩니다.

사용자가 승인해 실제 저장된 요약은 해당 세션이 시간 기준점을 만들 자격을 갖게 합니다. 자동 요약도 검토창에서 승인해야 저장됩니다. 설정 시간과 가상 생활 구간은 모두 그 세션이 끝난 시점부터 시작합니다. 이후 대화가 비어 있는 상태로 시작한 실행에서 설정 시간이 지난 뒤 보낸 첫 일반 메시지에만 생활 기록을 만들 수 있습니다. 너무 일찍 일반 메시지를 보내면 기준점은 소비되거나 이동하지 않지만 그 실행의 생성 기회는 닫히며, 명령이나 대화 초기화로는 기회가 소비되거나 다시 열리지 않습니다. 새 승인 요약이 없는 다음 세션도 기존의 미사용 기준점을 그대로 보존합니다.

조건을 충족한 첫 메시지에서는 생활 기록과 일반 답변을 위해 LLM을 순차적으로 두 번 호출할 수 있습니다. 가장 최근의 성공 기록은 일반 답변의 임시 맥락에 포함되고, 해당 턴의 토큰 사용량은 두 호출을 합산합니다. 새 승인 요약을 저장하지 않은 후속 실행의 실제 대화와 가상 생활 시간은 겹칠 수 있으며, 이 경우에도 원래 세션 종료 시각을 계속 사용합니다. V1은 이 기준점 상태가 도입되기 전의 과거 종료를 자동으로 승격하지 않습니다. 이전 요약 시각 방식에서 남은 미완료 claim은 시작 시 조정하며 기존 저장 기록은 다시 쓰지 않습니다. 답변을 리롤해도 생활 기록을 다시 만들지 않습니다.

`··· → 생활 기록`에서 날짜별 기록을 탐색할 수 있습니다. 과거 기록은 읽기 전용이고 가장 최신 기록만 재생성할 수 있습니다. 재생성에 실패하면 기존 기록을 유지합니다. 기록 파일 손상이나 생성 실패가 발생해도 일반 채팅 답변은 계속됩니다.

ENE 데이터를 옮기거나 복원하기 전에는 다음 사용자 파일 3개를 함께 백업하세요.

- `%AppData%/ENE/life_records.json`
- `%AppData%/ENE/life_session_state.json`
- `%AppData%/ENE/prompts/life_world.md`

저장소, 복구, 개인정보 보호, 릴리스 점검 방법은 [생활 기록 운영 및 복구](docs/life_records.md)를 참고하세요.

## 권장 공급자 설정

ENE와 잘 맞는 간단한 시작 조합은 아래와 같습니다.

- `LLM 공급자`: `Google Gemini API`
- `TTS 공급자`: `GPT-SoVITS HTTP`
- `임베딩 공급자`: `Voyage`

이 조합은 설정 난이도를 비교적 낮게 유지하면서도, 일반 대화 품질, 메모리 안정성, 캐릭터다운 음성 흐름을 함께 확보하기 좋습니다.

LLM 쪽은 설정창에서 `Google Gemini API`를 선택하고 Gemini API 키를 입력한 뒤, 특별한 이유가 없다면 기본 Gemini 모델부터 시작하는 것을 권장합니다.

TTS 쪽은 ENE 안에서 음성 출력을 테스트하기 전에 GPT-SoVITS 서버가 먼저 실행 중인지 확인하세요.

## GPT-SoVITS 빠른 설정

GPT-SoVITS는 ENE에 잘 맞는 TTS 경로입니다. 기본적인 일반 TTS보다 더 캐릭터다운 느낌을 만들기 쉽고, ENE를 단순 도우미가 아니라 동반자처럼 느끼게 만드는 데 유리합니다.

ENE가 GPT-SoVITS로 말하게 하고 싶다면:

1. 먼저 GPT-SoVITS HTTP 서버를 실행합니다.
2. ENE를 열고 트레이 아이콘에서 설정창으로 들어갑니다.
3. TTS 섹션에서 공급자를 `GPT-SoVITS HTTP`로 선택합니다.
4. `API URL`에 서버 주소를 입력합니다.
5. `Reference Audio Path`에 유효한 참조 음성 파일 경로를 넣습니다.
6. `Reference Text`에 그 참조 음성에 맞는 텍스트를 입력합니다.
7. 참조 언어와 대상 언어 값을 확인한 뒤 설정을 저장합니다.
8. 먼저 일반 텍스트 채팅과 기본 음성 재생이 정상 동작하는지 확인하고, 그 다음 추가 옵션을 하나씩 켜는 것을 권장합니다.

처음 결과를 좋게 만들려면, 짧고 깨끗한 참조 음성을 쓰고 그 내용과 정확히 일치하는 참조 텍스트를 넣는 것이 중요합니다. 참조 음성, 참조 텍스트, 언어 설정이 서로 어긋나면 음질이나 안정성이 빠르게 나빠지는 경우가 많습니다.

ENE의 현재 기본 동반자 분위기에 가장 자연스럽게 맞추고 싶다면, GPT-SoVITS에서도 우선 일본어 기준으로 시작하는 것이 가장 편합니다.

### 스트리밍 모드 켜기

스트리밍 모드를 켜려면 `음성 설정 → 음성 출력 (TTS)`에서 `GPT-SoVITS 스트리밍 TTS 사용` 옵션을 활성화하세요.

스트리밍은 전체 음성 결과를 모두 기다리지 않고 조금 더 빨리 말하기 시작할 수 있어서, ENE의 응답이 더 즉각적으로 느껴질 수 있습니다. 특히 짧게 주고받는 대화에서 체감이 좋은 편입니다.

다만 먼저 일반 GPT-SoVITS 재생이 안정적으로 되는지 확인한 뒤 스트리밍을 켜는 것을 권장합니다. 기본 비스트리밍 경로가 안정적일 때 스트리밍 문제도 훨씬 쉽게 구분할 수 있습니다.

### GPT-SoVITS 설정에서 자주 막히는 부분

- `아예 소리가 안 남`: GPT-SoVITS 서버가 실행 중이 아니거나, `API URL`이 틀렸거나, 실제 TTS 공급자가 `GPT-SoVITS HTTP`로 선택되지 않은 경우가 많습니다.
- `음성이 이상하거나 불안정함`: 참조 음성, 참조 텍스트, 언어 설정이 서로 충분히 맞지 않는 경우가 흔합니다.
- `텍스트 답변은 나오는데 말은 안 함`: 공급자 설정만 맞고 TTS 자체 활성화가 꺼져 있는 경우를 확인하세요.
- `스트리밍이 끊기거나 지연됨`: 먼저 스트리밍을 끄고 일반 재생이 안정적인지 확인한 뒤, 다시 스트리밍을 켜서 비교해보는 편이 좋습니다.
- `음질이 약함`: 더 깨끗한 참조 음성, 더 정확한 참조 텍스트, 샘플과 정확히 맞는 언어 값을 다시 써보는 것이 좋습니다.
- `말은 하는데 ENE답지 않음`: `sub_prompt_body.md`에서 spoken style을 조정한 뒤 음성 설정도 함께 다시 보는 것을 권장합니다.

## Live2D 대화 동작

PC의 **설정 → 모델 설정 → 응답 동작 → 움직임 방식**에서 **포즈 중심**을 선택합니다. 기본값은 **기존 ENE**입니다. 이전에 시선 선행을 선택했다면 포즈 중심으로 전환됩니다.

- **동작 프리셋**은 기본·절제형·발랄형·부드러운형 중에서 고릅니다. 절제형에서는 끄덕임이 짧은 맞장구로, 부드러운형에서는 고개 젓기가 부드러운 거절 동작으로 바뀝니다.
- **표정에 감정 동작 더하기**를 켜면 응답 표정에 맞춰 고개와 몸통이 움직입니다. **모델 표정**에서 파일을 선택하면 **연결할 감정 동작**에 현재 연결이 표시됩니다. 예를 들어 `happy`의 기본값은 **자동 (기쁨)**입니다. 원하는 동작을 직접 고르거나 **표정만 사용**을 선택하고 저장하세요. **자동**을 다시 선택하면 파일명에 따른 기본 연결로 돌아갑니다. 이 선택은 모델별로 저장됩니다.
- 새 표정은 모델 옆 `emotions` 폴더에 `*.exp3.json` 파일을 넣은 뒤 **모델 표정** 옆 **새로고침**을 눌러 연결할 수 있습니다. 자동 연결이 없는 표정은 동작을 지정할 때까지 표정만 표시합니다.
- 감정 동작과 응답 제스처의 고개·몸통 강도는 각각 0~200%로 조절할 수 있습니다. 포즈 중심은 몸통 Z축을 모델의 중립값에 유지합니다.
- **응답 제스처 사용**을 켜면 **이 모델의 최대 추가 반복 횟수**를 0~3회로 설정할 수 있습니다. 기본값 0회는 첫 동작을 한 번 재생합니다. 긴 답변에서는 음성이 이어지는 동안 설정한 횟수까지 추가로 재생하며, 강도는 첫 동작 대비 차례로 100%, 90%, 80%입니다.
- PC ENE와 ENE_APP을 함께 업데이트하면 휴대폰 캐릭터도 PC에서 저장한 현재 모델의 표정 연결, 프리셋, 강도, 추가 반복 횟수를 따릅니다. 휴대폰 화면에 돌아왔을 때는 현재 표정을 복원하고, 다음 답변에서 감정 동작을 다시 재생합니다.

## 이미지 아바타 모드

ENE는 Live2D 모델 외에도 이미지 아바타 모드를 사용할 수 있습니다. 동일한 캐릭터의 여러 감정 이미지를 폴더에 넣어 두고, 설정창에서 아바타 모드를 `image`로 바꾸면 정적인 이미지 기반 동반자로 표시됩니다. 생성 이미지처럼 매번 완전히 같은 Live2D 자산을 만들기 어려운 작업 흐름에 특히 적합합니다.

이미지 폴더는 감정별 파일명으로 준비합니다. `normal` 이미지는 필수이며, 예를 들어 `normal.png`, `happy.png`, `sad.png`, `angry.webp`처럼 영어 감정 키를 파일명으로 사용합니다. 지원 확장자는 `.png`, `.webp`, `.jpg`, `.jpeg`입니다.

등록된 감정 파일명은 내부 프롬프트의 사용 가능 감정 목록에 반영됩니다. 따라서 폴더에 실제로 있는 감정만 모델이 선택하도록 안내할 수 있습니다.

설정창에서는 이미지 폴더를 선택하고, 감정별 이미지를 미리 보면서 각 이미지의 scale, x, y 위치를 독립적으로 조절할 수 있습니다. TTS 중 말하는 상태는 입 모양 이미지를 바꾸는 방식이 아니라 아바타가 위아래로 살짝 움직이는 방식으로 표현됩니다.

## 프롬프트 파일

ENE는 Python 코드를 바꾸지 않고 캐릭터 행동을 조정할 수 있도록 Markdown 프롬프트 파일을 사용합니다.

기본 위치:

- Windows: `%AppData%/ENE/prompts`

핵심 파일:

- `base_system_prompt.md` - ENE의 정체성, 관계, 핵심 행동
- `sub_prompt_body.md` - 말투와 추가 행동 규칙
- `emotion_guides.md` - 표정 키와 사용 지침

일반 채팅은 기본 프롬프트, 코드에서 생성되는 분석/일정/약속 규칙, 생성된 런타임 계약, 보조 프롬프트 본문, 모델 인식 표정 지침을 조합합니다. `/note` 계획 흐름은 더 제한된 맥락을 사용하므로 일반 보조 프롬프트 경로와 다르게 동작합니다.

## 음성, TTS, 립싱크

ENE는 여러 음성 경로를 지원합니다.

- GPT-SoVITS 계열 HTTP TTS
- OpenAI 호환 audio speech
- ElevenLabs
- 브라우저 speech synthesis
- 지원되는 경우 스트리밍 TTS

앱은 화면 응답, 오디오 재생, Live2D 입 움직임의 시작 시점을 맞추려고 합니다. 입 파라미터가 풍부한 모델에서는 모델 인식 립싱크 프로필과 viseme blending을 사용할 수 있고, 단순 모델에서는 기본 입 열림 방식으로 폴백합니다.

PTT는 ENE가 말하는 중에도 현재 TTS를 끊고 입력을 시작할 수 있게 합니다.

## 노트와 Obsidian

ENE에는 두 가지 노트 지향 명령이 있습니다.

- `/diary` - 일기형 로컬 작성
- `/note` - 계획과 실행 기반 노트 작업

Obsidian CLI 연동을 켜면 선택된 파일을 확인하고, 해당 맥락을 프롬프트에 넣고, 설정된 흐름을 통해 제어된 노트 작업을 실행할 수 있습니다.

## 프로젝트 구조

```text
main.py                     PyQt 진입점과 런타임 프리로드
src/core/app.py             애플리케이션 조립
src/core/app_*_bootstrap.py LLM, 메모리, TTS, 프로필 시작 헬퍼
src/core/bridge.py          QWebChannel 브릿지 facade
src/core/bridge_mixins/     브릿지 기능 영역
src/ai/                     LLM, 메모리, 프롬프트, 프로필, 목표, 기분
src/ui/                     설정창과 데스크톱 UI 헬퍼
assets/web/                 Live2D 웹 런타임
assets/live2d_models/       번들 가능한 모델 자산
scripts/                    setup과 release 스크립트
tests/                      회귀 테스트와 단위 테스트
```

현재 구조는 `app.py`를 조립 코드에 가깝게 유지하고, 시작 책임을 bootstrap 모듈로 분리합니다. `WebBridge`는 QWebChannel 통합 지점이며, 기능별 동작은 bridge mixin과 service 모듈로 나뉩니다.

## 개발

개발 의존성 설치:

```powershell
pip install -r requirements-dev.txt
```

빠른 문법/정적 검사:

```powershell
python -m ruff check . --select E9,F63,F7,F82
```

CI와 같은 커버리지 게이트:

```powershell
python -m coverage run --source=src --omit="src/core/app.py,src/core/audio_player.py,src/core/global_ptt.py,src/core/overlay_window.py,src/core/bridge_workers.py,src/core/bridge_mixins/attachments.py,src/core/bridge_mixins/away.py,src/core/bridge_mixins/memory_summary.py,src/core/bridge_mixins/mood.py,src/core/bridge_mixins/obsidian.py,src/ui/drag_bar.py,src/ui/settings_dialog_hotkeys.py,src/ui/settings_dialog_profile.py,src/ui/settings_dialog_prompt.py,src/ui/settings_dialog_theme.py,src/ui/settings_dialog_tts.py,src/ui/settings_dialog_widgets.py,src/ai/http_llm_clients.py,src/ai/http_llm_common.py,src/ai/http_llm_openai.py,src/ai/http_llm_custom_providers.py,src/ai/http_llm_anthropic.py,src/ai/http_llm_ollama.py,src/ai/llm_client.py" -m pytest -q
python -m coverage report --show-missing --skip-empty --fail-under=80
```

유지되는 테스트 가이드와 집중 회귀 묶음은 [TESTING.md](TESTING.md)를 참고하세요.

## 디버그 로그

문제 진단이 필요하면 `설정 → 동작 설정 → 감지·기록 → 디버그 → 디버그 로그 저장`을 켜세요. ENE 실행 폴더의 `log/`에 프롬프트 전문, LLM·TTS 모델, 생성 시간과 오류 원문을 기록합니다. 기본값은 꺼짐이며, 로그에는 대화와 개인정보가 포함될 수 있습니다. 저장 형식과 공급자별 범위는 [디버그 로그 안내](docs/debug-mode.md)를 참고하세요.

## 웹 런타임 자산

Core를 제외한 웹 실행부 소스와 라이브러리를 포함합니다. Core는 공식 SDK에서 직접 설치해야 합니다. 아래 명령은 두 공개 라이브러리만 준비하며 Core를 다운로드하지 않습니다.

```powershell
python scripts/setup_web_libs.py
```

## Windows 릴리스 빌드

로컬에서 portable Windows 릴리스를 빌드합니다.

```powershell
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
python scripts/build_windows_release.py --version v0.1.0
```

빌드는 `release/` 아래에 `ENE.exe`와 번들 런타임 파일을 포함한 zip을 만듭니다.

로컬 빌드에 포함하는 자산:

- `assets/icons`
- `assets/web`

결과 ZIP은 로컬 전용입니다. Core·SDK·모델·개인 음성·키·대화·설정·완성 바이너리를 공개 저장소나 릴리스에 올리지 않습니다.

## 로드맵

- 첫 실행 온보딩과 설정 검증 개선
- 패키징된 데스크톱 릴리스 다듬기
- 설정, 프롬프트, 프로필, 메모리 가져오기/내보내기
- 메모리 제어 개선과 Memory 2.0 JSON 저장소의 SQLite 전환
- 표정 선택과 능동적 대화 타이밍 개선
- 공급자 설정 안내 강화
- 안정성에 도움이 되는 범위에서만 큰 bridge/runtime 표면 축소

## 서드파티 라이선스

- ENE는 웹 UI의 여러 컨트롤에서 `paperclip`, `pencil`, `rotate-ccw` 같은 Lucide SVG 아이콘을 인라인으로 사용합니다.
- 이 아이콘은 프로젝트 UI에서 직접 사용되며 Forui framework를 통해 제공되지 않습니다.
- Lucide 아이콘은 ISC License로 배포됩니다.
- 이 아이콘 자산이나 수정된 SVG markup을 재배포할 때는 적절한 upstream attribution과 license notice를 유지하세요.
