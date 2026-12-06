# ENE 웹검색 동작과 공급자 호환성

자동 웹검색은 답변에 필요한 최신 공개 정보를 찾아오는 기능이다. 검색을 수행하는 코드는 ENE의 `WebSearchToolRunner`이고, 네트워크 검색 요청은 Tavily로 나간다. 모델에는 일반 사용자 정의 함수 `web_search(query)`만 선언한다. OpenAI·Anthropic의 서버 측 웹검색과 Gemini의 Google Search grounding은 사용하지 않는다.

## 한 턴의 요청 수

아래 숫자는 모델이 유효한 최종 답변을 첫 시도에 반환했을 때의 값이다. 출력 형식 오류 복구와 긴급 정책 재시도는 별개다.

| 사용자 턴 | 모델 호출 | Tavily 호출 |
|---|---:|---:|
| 함수 지원 경로에서 검색 없이 답변 | 1 | 0 |
| 모델이 함수를 요청해 새로 검색 | 2 | 1 |
| 모델이 함수를 요청하고 유효한 캐시를 사용 | 2 | 0 |
| 호환 경로에서 별도 판단 후 답변 | 2 | 판단과 캐시에 따라 0 또는 1 |
| 수동 `/search 검색어` | 1 | 캐시에 따라 0 또는 1 |

지원되는 경로에서는 첫 요청에 대화 입력과 함수 선언을 함께 싣는다. 모델이 답하면 턴을 끝낸다. 함수 호출을 반환하면 ENE가 인자를 확인하고 로컬 실행 결과를 두 번째 요청에 싣는다. 이때는 검색 함수를 제거한다. 여러 함수 호출을 한꺼번에 받거나 답변을 다시 생성하더라도 같은 턴에서 두 번째 검색을 실행하지 않는다.

호환 경로의 판단 요청에는 짧은 JSON 전용 시스템 지시와 `temperature=0`을 사용한다. 판단에는 최신 사용자 발화와 제한된 최근 맥락을 사용한다. 판단 실패나 잘못된 JSON은 검색 생략으로 처리한다. 이 설정은 노트 명령 등 다른 판단 요청에 적용하지 않는다.

## 공급자별 전송

| 연결 경로 | 모델이 함수를 요청하면 |
|---|---|
| OpenAI Chat Completions, OpenRouter | 응답의 `tool_calls`에 대응하는 ID와 `role=tool` 메시지를 다음 요청에 보낸다. |
| OpenAI Responses | `function_call`과 같은 `call_id`의 `function_call_output`을 보낸다. |
| Anthropic Messages | 모델의 `tool_use` 블록과 해당 ID를 가진 `tool_result` 블록을 보낸다. |
| Gemini 공식 SDK | `function_declarations`를 사용하고 모델의 함수 호출에 `function_response`로 답한다. |
| 공식 OpenAI·OpenRouter·Anthropic URL로 식별된 Custom API | 위 HTTP 형식과 해당 공급자 조합이면 같은 함수 경로를 쓴다. |
| 미등록 Custom API, Ollama, Mistral, Cohere, Google Cloud REST, DeepSeek | 별도 검색 판단을 사용한다. DeepSeek beta의 강제 응답 함수는 그대로 유지한다. |

서버가 검색 함수 자체 또는 구조화 출력과 함수의 조합을 명시적으로 거절하면 해당 조합에 대해 별도 판단으로 전환한다. 모델을 찾지 못했다는 일반 404는 그대로 알린다. 첫 시도에서 거절되면 거절된 요청, 별도 판단, 최종 답변까지 보통 세 번 전송한다. 같은 클라이언트의 해당 조합에서는 다음 턴부터 이미 확인한 거절을 다시 시험하지 않는다. 인증·사용량 한도·서버 장애는 조합 거절로 취급하지 않는다. 구조화된 최종 응답을 생성하는 기능과 웹검색 함수를 함께 쓸 수 있는지는 별도로 판단한다. Gemini 1·2 계열에서 JSON 스키마를 쓰면 처음부터 별도 판단을 사용한다. Gemini 3·4 및 식별되지 않은 새 모델은 먼저 함수 호출을 시도한다. [Google의 구조화 출력과 도구 지원 범위](https://ai.google.dev/gemini-api/docs/structured-output#tools)

각 형식에서 모델이 수행하는 일은 검색을 요청하는 것까지다. [OpenAI 함수 호출](https://developers.openai.com/api/docs/guides/function-calling/), [Anthropic 클라이언트 도구](https://platform.claude.com/docs/en/agents-and-tools/tool-use/how-tool-use-works), [Gemini 함수 호출](https://ai.google.dev/gemini-api/docs/function-calling)

## 설정과 수동 명령

웹검색은 기본적으로 꺼져 있다. `web_search_enabled`로 기능 전체를 켜고 `web_search_auto_enabled`로 자동 검색을 선택한다. Tavily 키는 기존 비밀 설정에 보관한다. 결과 수와 요청 시간 제한에는 기존 `web_search_max_results`와 `web_search_timeout_sec`를 사용한다.

- 자동 검색만 끈 경우에도 `/search 검색어`는 판단 호출 없이 동작한다. 빈 `/search`는 검색하지 않는다.
- 웹검색이 꺼져 있거나 키가 없으면 검색 함수를 선언하지 않는다. 기존 상태 블록은 검색 미실행 사유를 전달한다.
- 같은 클라이언트의 결과는 기존 5턴·3,600초 한도 안에서 재사용한다. 실제 외부 검색에서만 `searching`을 알리고, 완료되거나 실패하면 `thinking`으로 돌아간다.

## 결과와 대화 기록

도구 인자에는 대화와 무관한 정보나 개인 정보를 빼고 중립적인 검색어만 쓰도록 모델에 지시한다. Tavily에는 검색어와 검색 옵션이 전달된다. 모델 공급자에는 답변에 사용할 검색 상태와 결과가 전달되므로 외부 통신이 없는 기능은 아니다.

`[WEB_SEARCH_STATUS]`는 새 검색, 캐시 사용, 미실행을 구별한다. `[WEB_SEARCH_RESULTS]`의 제목, URL, 게시일, 발췌문은 신뢰하지 않는 외부 자료로 표시한다. 기존 정제 절차로 결과 안의 블록 경계가 모델 지시처럼 해석되지 않게 한다.

영구 대화 이력에는 원래 사용자 메시지와 최종 답변만 추가한다. 함수 인자, 도구 응답, 검색 블록은 해당 턴의 전송에만 사용한다. 공급자가 사용량을 반환하면 첫 요청과 최종 요청의 토큰을 모두 해당 턴에 합산한다. 화면 공유에서는 검색 및 후속 화면 전송 전에 프레임 권한을 다시 확인한다. 출력 복구나 정책 재시도에는 검색 함수를 선언하지 않는다.
