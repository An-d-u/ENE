<p align="center">
  <img src="assets/icons/tray_icon.png" alt="ENE アイコン" width="96" />
</p>

<h1 align="center">ENE</h1>

<p align="center">
  <strong>Live2D の存在感、長期記憶、画面認識を備えたデスクトップ AI コンパニオン。</strong>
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
  <a href="#プレビュー">プレビュー</a> •
  <a href="#なぜ-ene-なのか">特徴</a> •
  <a href="#主な機能一覧">機能一覧</a> •
  <a href="#クイックスタート">クイックスタート</a> •
  <a href="#機能とセットアップガイド">ガイド</a> •
  <a href="#ドキュメント">ドキュメント</a> •
  <a href="#開発とローカルビルド">開発</a>
</p>

> [!IMPORTANT]
> **ソースのみ公開のご案内:** ビルド済み APK、Windows ZIP、Cubism Core、Live2D モデルファイルはこのリポジトリに含まれていません。実行またはビルドの前に、[Core の手動セットアップとローカルビルド案内](docs/ja/source-only-build.md)をご確認ください。

---

## プレビュー

| デスクトップコンパニオン | チャットとコントロール |
| :---: | :---: |
| ![ENE デスクトッププレビュー](docs/screenshots/ene-desktop-preview.png) | ![ENE デスクトッププレビュー 2](docs/screenshots/ene-desktop-preview-2.png) |

---

## なぜ ENE なのか

ENE は単なるチャットウィンドウではなく、**存在感**を中心に設計されたデスクトップ AI パートナーです。デスクトップ上に常駐し、会話を重ねるほど記憶を深め、必要なときに画面を一緒に確認し、リップシンク付きの音声で応答しながら、日記や Obsidian ノート、モバイルコンパニオンでの会話まで自然につなげます。

- **デスクトップ上の豊かな存在感** — ポーズ中心の会話モーション、感情連動ジェスチャー、モデル対応リップシンクを備えた常駐型 Live2D オーバーレイに加え、イラストや生成画像で使える **画像アバターモード** を搭載しています。
- **時間とともに育つ記憶と関係性** — 多層的な長期記憶（要約、トピック記憶の手がかり、過去経験の想起、ユーザー・ENE プロフィール）、複数軸の気分エンジン、短期・長期目標、約束フォローアップ、セッション間の **生活記録**、さらに **記憶管理 → 一緒に過ごした時間** の会話カレンダー・時間帯統計をサポートします。
- **PC とモバイルをつなぐ視覚コンテキスト** — Windows の複数モニターや特定ウィンドウを共有し、質問時の画面参照や定期的な自動観察を行えるほか、その場の要約（**見た場面**）も後から確認できます。ペアリングした Android アプリ（`ENE_APP`）ではカメラ共有にも対応します。
- **柔軟なプロバイダー構成と Markdown プロンプト** — LLM・TTS・Embedding プロバイダーを自由に組み合わせ、自動 Web 検索や `/diary`・`/note`（Obsidian CLI）を活用できます。Python コードを変更せず、Markdown ファイルだけで ENE の口調や性格を調整できます。

> [!NOTE]
> ENE は活発に開発中の個人オープンソースプロジェクトです。Windows のローカル環境で日常利用できる水準にありつつ、初回オンボーディング、パッケージ配布、多様な環境での検証を引き続き進めています。

---

## 主な機能一覧

| 分野 | 主な機能 |
| :--- | :--- |
| **アバターと存在感** | トレイ常駐型 PyQt6 デスクトップオーバーレイ、Live2D ポーズ中心の会話モーション・感情ジェスチャー、モデル対応 viseme リップシンク、感情別配置調整が可能な画像アバターモード |
| **記憶と状態** | 長期記憶の要約・事実、トピック記憶（`knowledge_map.json`）、過去経験の想起、ユーザー・ENE プロフィール、複数軸の気分エンジン、短期・長期目標（`ene_goals.json`）、約束フォローアップ、生活記録、**記憶管理 → 一緒に過ごした時間** 統計 |
| **画面・カメラ認識** | Windows 複数モニター・単一ウィンドウ共有、テキスト・音声での画面質問、間隔調整可能な自動観察、**見た場面** 要約の閲覧、ロック・UAC・スリープ時の自動保護、ペアリング済み Android カメラ共有 |
| **音声 (TTS / STT)** | `GPT-SoVITS HTTP`（ストリーミング対応）、`Genie-TTS HTTP`、`Fish Audio`、`OpenAI Audio Speech` / OpenAI 互換、`ElevenLabs`、ブラウザー標準 TTS、TTS 割り込み対応の PTT 音声入力 |
| **日常ワークフロー** | 画像・文書添付、自動ローカル Web 検索、`/diary` 日記作成、`/note` 計画・実行ノート作業、Obsidian CLI チェック済みファイル連携、カレンダーイベント抽出、離席時あいさつ（画面キャプチャなし） |
| **プロバイダーと連携** | `Google Gemini`、`OpenAI`、`Anthropic Claude`、`OpenRouter`、`DeepSeek`、`Ollama`、`Custom API` に対応；UI は **英語・韓国語・日本語** 対応；Android コンパニオンアプリ（`ENE_APP`）同期 |

---

## クイックスタート

### 事前準備

- **Python 3.11+**（デスクトップオーバーレイや画面共有の全機能には Windows を推奨）
- **Cubism Core for Web**（Live2D モードに必須）— [docs/ja/source-only-build.md](docs/ja/source-only-build.md) に従って手動設置
- **利用権限のある Live2D モデル**（`.model3.json`）または画像アバター用の **感情画像フォルダー**

### 1. 仮想環境の作成と依存関係のインストール

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

### 2. ENE の起動

```powershell
python main.py
```

ENE はシステムトレイアイコンを使う PyQt6 デスクトップアプリとして起動します。トレイアイコンを右クリックして **設定** 画面を開けます。

### 3. 初回セットアップのおすすめ手順

1. `python main.py` で ENE を起動し、トレイアイコンから **設定** 画面を開きます。
2. LLM プロバイダー、モデル、API キーを設定します。
   - 変更を保存すると、次のメッセージから新しい設定で会話を続けられます。送信済みのメッセージには変更前のモデルが回答します。モデルやプロバイダーを変更した後も画面やモバイルカメラを共有する場合は、共有をもう一度オンにしてください。
   - Gemini では **LLM 設定 → Model and response style → 思考レベル** から[モデルが対応するレベル](https://aistudio.google.com/docs/thinking#thinking-levels)を選べます。`gemini-helium` で応答を速くしたい場合は **最小 (minimal)** を選びます。指定を解除するには **モデルのデフォルト** に戻してください。
   - 思考レベルはモデルごとに保存されます。対応レベルを確認できないモデルではメニューが非表示になります。
3. 自身で用意した Live2D モデルの `.model3.json` を選んで表情名を確認するか、**画像アバターモード** に切り替えます。
4. **ユーザープロフィール** と **ENE プロフィール** を入力し、最初から自然な会話ができるように整えます。
5. 記憶検索のために **Google Gemini (`gemini-embedding-2`)** の Embedding を設定します。
6. まず通常のテキストチャットが正常に動くことを確認してから、TTS を有効化して調整します。
7. ローカルノート連携が必要な場合のみ **Obsidian CLI** 連携を有効化します。

### 推奨ベースライン構成

会話品質、記憶検索の安定性、キャラクターらしい音声を比較的シンプルに両立できるおすすめの初期構成です。

| 役割 | 推奨プロバイダー | 補足 |
| :--- | :--- | :--- |
| **メイン LLM** | `Google Gemini` | API キー入力後、特別な理由がなければデフォルトの Gemini モデルから開始するのがおすすめ |
| **TTS** | `GPT-SoVITS HTTP` | キャラクターらしい音声演出に最適。テスト前に GPT-SoVITS サーバーを起動してください |
| **Embedding** | `Google Gemini` (`gemini-embedding-2`) | ENE のメモリ Embedding フローにおすすめのモデル |

> [!TIP]
> アプリ UI のロケールは **英語**・**韓国語**・**日本語** に対応しています。プロンプト言語、実際の応答言語、TTS の発話言語は選択したプロバイダー、プロンプトファイル、モデル設定に依存します。

---

## 機能とセットアップガイド

各項目をクリックすると、詳細な設定手順・動作ルール・トラブルシューティングを展開できます。

<details>
<summary><strong>GPT-SoVITS クイックセットアップ、ストリーミング、よくあるつまずき</strong></summary>

GPT-SoVITS は、一般的なデフォルト TTS よりもキャラクターらしい親しみやすい声を作りやすく、ENE をコンパニオンらしく演出するのに適しています。

**セットアップ手順**
1. 先に GPT-SoVITS HTTP サーバーを起動します。
2. トレイアイコンから **設定** 画面を開き、TTS セクションへ進みます。
3. プロバイダーを `GPT-SoVITS HTTP` に設定します。
4. `API URL` にサーバーアドレスを入力します。
5. `Reference Audio Path` に有効な参照音声ファイルのパスを、`Reference Text` に内容が完全に一致するテキストを入力します。
6. 参照言語と対象言語を確認して設定を保存します。
7. 追加オプションをオンにする前に、通常のテキストチャットと非ストリーミング再生が安定して動くことを確認します。

> 最初の品質を高めるには、短くてノイズの少ない参照音声と、発話内容に正確に一致するテキスト・言語設定を使うことが重要です。現在の標準的なコンパニオンらしさに素早く近づけたい場合は、まず日本語ベースで始めるのが最も簡単です。

**ストリーミングモードの有効化**
- `音声設定 → 音声出力 (TTS)` で `GPT-SoVITS ストリーミング TTS を使う` をオンにすると、音声全体の生成を待たずに早く話し始められます。
- まず通常の非ストリーミング再生が安定していることを確認してから有効化することをおすすめします。

**よくあるつまずき**
- **まったく音が出ない**: GPT-SoVITS サーバーが起動しているか、`API URL` が正しいか、TTS プロバイダーが実際に `GPT-SoVITS HTTP` になっているか確認してください。
- **テキスト応答は出るのに話さない**: プロバイダー項目だけでなく、TTS 自体の有効化スイッチがオンになっているか確認してください。
- **音声が不自然・不安定**: 参照音声、参照テキスト、言語設定の整合性が十分に取れていない場合が多くあります。
- **ストリーミングが途切れる・遅い**: 一度ストリーミングをオフにして通常再生が安定するか確認し、再度オンにして比較してください。
- **音質が弱い**: よりきれいな参照音声、正確な参照テキスト、サンプルに一致する言語設定を試してください。
- **声は出るが ENE らしくない**: `sub_prompt_body.md` で話し方（spoken style）を調整した上で、音声設定もあわせて見直してください。

</details>

<details>
<summary><strong>画面共有、自動観察、モバイルカメラ連携</strong></summary>

**Windows 画面共有**
- 右上の **⋯ → 画面共有** から **質問時に画面を見る** と **画面の変化を見て自分から話す** を個別にオンにできます。
- **全画面** タブで共有するモニターを 1 台以上選択する（複数選択すると配置に合わせて 1 枚に結合）か、**ウィンドウ** タブで特定のアプリウィンドウを 1 つ選択します。
- 音声質問では、録音を終えた瞬間の画面フレームを使用します。
- 画像送信に対応する API 形式であれば、新しいモデルやモデル情報を取得できない場合でも画面質問を試行できます。

**プライバシー・ロック保護と状態確認**
- Windows のロック画面、UAC 確認画面、スリープ中は画面キャプチャと送信を自動停止します。復帰後も同じ対象が有効であれば新しい画面から再開しますが、ウィンドウが閉じた・モニター構成が変わった・ログオフやセッション切断が起きた場合は再選択が必要です。
- 共有中は左上に小さなモニターアイコンが表示されます。クリックすると共有対象、有効な機能、送信先モデルとローカル・リモートの区別を確認でき、**共有終了** を押すと両方の画面機能が同時に停止します。

**自動観察と「見た場面」要約**
- 自動観察はデフォルトで **30 秒** ごとに画面変化を確認し、変化があれば最小 **300 秒（5 分）** 間隔でモデルに判断を依頼します。PC の **設定 → 動作設定 → 検知・記録 → 画面を見て自分から話しかける** またはアプリの **⋯ → 画面観察設定** で両方の値を変更すると、双方に同期されます。
- 場面要約を含む応答には **写真フレームアイコン** が表示されます。クリックすると **見た場面** ダイアログで当時の要約を読めます。同じ設定メニューの **質問時に見た場面** で後続何ターンまで参照するかを設定できます（デフォルト **5 ターン**；**0** にしても該当応答から要約を開けます）。

**ペアリング済み Android アプリ（`ENE_APP`）のカメラ共有**
- ペアリング済み Android アプリの **＋ → カメラ共有** で前面・背面レンズと 2 つのモードを選択できます。
- PC からの質問には選択した PC 画面を、アプリからの質問にはスマホカメラを使用します。自動観察は最後に質問した端末に従い、その端末で観察をオフにすると停止します。

</details>

<details>
<summary><strong>Live2D 会話モーション（ポーズ中心・表情連携・ジェスチャー）</strong></summary>

PC の **設定 → モデル設定 → 応答モーション → 動きの方式** で **ポーズ中心** を選択します（デフォルトは **従来の ENE**。以前の視線先行設定はポーズ中心へ移行されます）。

- **モーションプリセット**: `基本`、`控えめ`、`元気`、`やわらかめ` から選択できます。`控えめ` ではうなずきが短い相づちに、`やわらかめ` では首振りが穏やかな否定動作に変わります。
- **表情に感情モーションを加える**: オンにすると応答表情に合わせて頭や体も動きます。**モデル表情** でファイルを選ぶと **関連付ける感情モーション** に現在の設定が表示されます（例：`happy` のデフォルトは **自動（喜び）**）。任意のモーションや **表情のみ使用** を選んで保存でき、**自動** に戻すとファイル名ベースの標準マッピングへ復帰します。設定はモデルごとに保存されます。
- **新しい表情の追加**: モデル横の `emotions` フォルダーに `*.exp3.json` を追加し、**モデル表情** 横の **更新** を押して紐付けます。自動一致がない表情は、動作を指定するまで表情のみ表示されます。
- **強度と追加リピート**: 感情モーションと応答ジェスチャーの頭・体の強度はそれぞれ **0〜200%** で調整可能です（ポーズ中心では体の Z 軸をモデルの中立値に保ちます）。**応答ジェスチャーを使用** を有効にすると **このモデルの最大追加リピート回数** を **0〜3 回** に設定できます（デフォルト `0 回` は初回 1 回のみ再生；長い応答では音声が続く間、設定回数まで初回比 `100%`、`90%`、`80%` の強度で追加再生されます）。
- **モバイル同期**: PC 版 ENE と `ENE_APP` を一緒にアップデートすると、スマホ側キャラクターにも PC で保存した現在モデルの表情連携・プリセット・強度・追加リピート回数が反映されます。スマホ画面に戻った際は現在の表情を復元し、次の応答から感情モーションを再開します。

</details>

<details>
<summary><strong>画像アバターモード</strong></summary>

Live2D モデル一式を用意しにくいイラストや生成画像の運用では、**画像アバターモード** を利用できます。

- 同一キャラクターの感情別画像を 1 つのフォルダーにまとめ、設定画面でアバターモードを `image` に切り替えます。
- `normal` 画像は必須です。`normal.png`、`happy.png`、`sad.png`、`angry.webp` のように英語の感情キーをファイル名にしてください（対応拡張子：`.png`、`.webp`、`.jpg`、`.jpeg`）。
- 登録された感情ファイル名は内部プロンプトの利用可能感情リストに自動反映され、フォルダー内に実在する感情だけをモデルが選ぶよう案内されます。
- 設定画面では感情別画像をプレビューしながら、画像ごとに `scale`、`x`、`y` の位置を個別に調整できます。TTS 再生中の発話表現は、口開閉画像の差し替えではなくアバターが上下に軽く弾む動きで行われます。

</details>

<details>
<summary><strong>生活記録（セッション間の活動ログ）</strong></summary>

**生活記録** は、ユーザーが離れているあいだに ENE がテキストベースの生活環境で何をしていたかを記録する機能です。デフォルトは **無効** で、`設定 → 動作 → 検知・記録 → 生活記録` から有効化できます（デフォルトの最小経過時間：**60 分**）。

- 自由形式の Markdown 生活環境は `設定 → プロンプト → 生活環境`（`%AppData%/ENE/prompts/life_world.md`）で編集します。意図的に空にしておくと生成をスキップし、通常チャットはそのまま続行します。
- ユーザーが承認して保存された会話要約を含むセッションが終了すると時間の基準点が設定されます（自動要約も確認画面での承認が必要）。その後、会話が空の状態で開始した実行で設定時間が経過した後の最初の通常メッセージにより生活記録を生成し、最新の成功記録を通常応答の一時コンテキストに含めます（最大 2 回の順次 LLM 呼び出し。トークン使用量は合算表示）。
- 設定時間より早く通常メッセージを送った場合、未使用の基準点は保持されますがその実行での生成機会は閉じます。コマンドや会話クリアで機会が消費・再開放されることはありません。応答のリロールで生活記録は再生成されず、ファイル破損や生成失敗が通常チャットを妨げることもありません。
- `··· → 生活記録` から日付別に記録を閲覧できます。過去の記録は読み取り専用で、最新の記録のみ再生成可能です（再生成に失敗した場合は以前の記録を保持します）。

ENE のデータを移行・復元する際は、次の **3 ファイルをまとめてバックアップ** してください。
- `%AppData%/ENE/life_records.json`
- `%AppData%/ENE/life_session_state.json`
- `%AppData%/ENE/prompts/life_world.md`

運用ルール・復旧・プライバシー点検の詳細は [docs/life_records.md](docs/life_records.md)（韓国語）を参照してください。

</details>

<details>
<summary><strong>音声 (TTS / STT)、リップシンク、PTT</strong></summary>

**対応 TTS 経路**
- `GPT-SoVITS HTTP`（通常およびストリーミング）
- `Genie-TTS HTTP`
- `Fish Audio` — 詳細は [docs/fish-audio-tts.md](docs/fish-audio-tts.md)（韓国語）を参照
- `OpenAI Audio Speech` および `OpenAI Compatible Audio Speech`
- `ElevenLabs`
- ブラウザー標準 TTS（`speechSynthesis`）

**リップシンクと PTT 割り込み**
- 画面上のテキスト応答、音声再生、Live2D の口の動きのタイミングを同期します。口パラメーターが豊富なモデルではモデル対応リップシンクプロファイルと viseme blending を使用し、単純なモデルでは基本の口開閉にフォールバックします。
- PTT（Push-to-Talk）により、ENE が話している途中でも現在の TTS を即座に停止して音声入力を始められます。
- PC の最大録音時間はデフォルト **30 秒** で、`%AppData%/ENE/config.json` の `stt_max_record_sec` により **1〜300 秒** の範囲で変更可能です。スマホ音声入力も同じ設定を参照し、最大 **30 秒** まで録音します。

</details>

<details>
<summary><strong>ノート（`/diary`・`/note`）と Obsidian CLI 連携</strong></summary>

ENE には 2 つのノート向けスラッシュコマンドがあります。
- `/diary` — 日記形式のローカル書き込みと完了フォローアップ
- `/note` — 計画と実行に基づく構造化ノートワークフロー

**Obsidian CLI** 連携を有効にすると、チェック済みの Obsidian ファイルを確認し、選択したファイルの文脈をプロンプトへ含め、制御されたノート操作を実行できます。対応コマンド一覧は [docs/obsidian_cli_commands.md](docs/obsidian_cli_commands.md)（韓国語）を参照してください。

</details>

<details>
<summary><strong>プロンプトファイルとユーザーデータフォルダー（<code>%AppData%/ENE</code>）</strong></summary>

ENE はユーザーが編集可能な設定・状態・Markdown プロンプトをローカルのユーザーデータフォルダー（Windows：`%AppData%/ENE`）に保存します。

| パス | 役割 |
| :--- | :--- |
| `config.json` | ランタイム設定、機能トグル、選択したモデルパス（再起動後も保持） |
| `api_keys.json` | プロバイダー API キーと秘密情報（絶対にコミットしない） |
| `memory.json` | 長期記憶の要約、事実、メタデータ |
| `knowledge_map.json` | キーワードベースのトピック記憶の手がかり |
| `user_profile.json` | 学習およびユーザー編集によるプロフィール事実 |
| `ene_goals.json` | ENE の短期・長期目標状態 |
| `calendar.json`, `mood_state.json`, `obs_config.json` | カレンダー信号、複数軸の気分状態、Obsidian 設定 |
| `life_records.json`, `life_session_state.json` | 生活記録データとセッション基準点状態 |
| `prompts/base_system_prompt.md` | ENE のアイデンティティ、関係性、基本動作 |
| `prompts/sub_prompt_body.md` | 話し方と追加の振る舞いルール |
| `prompts/emotion_guides.md` | 表情キーと使い分けガイド |
| `prompts/life_world.md` | 生活記録で使う自由形式 Markdown の生活環境 |

通常チャットでは、基本プロンプト、コード生成の分析・予定・約束ルール、ランタイム契約、補助プロンプト本文、モデル対応の表情ガイドを組み合わせます。`/note` の計画フローはより制限された専用コンテキストを使用します。

> [!WARNING]
> 実際の秘密情報は必ず `api_keys.json` に保存してください。個人 API キー、非公開モデル素材、個人音声、メモリファイル、プロフィールファイル、デバッグログを公開リポジトリへコミットしないでください。

</details>

---

## ドキュメント

> [!NOTE]
> 必須のセットアップおよびローカルビルド案内は日本語・英語・韓国語で提供しています。その他の運用リファレンスは現在韓国語で管理されています。

| ドキュメント | 言語 | 内容 |
| :--- | :---: | :--- |
| [docs/ja/source-only-build.md](docs/ja/source-only-build.md) | JA / EN / KO | Cubism Core の手動設置、ハッシュ検証、PC / Android ローカルビルド |
| [docs/life_records.md](docs/life_records.md) | 韓国語 | 生活記録の運用、復旧、バックアップ単位、プライバシー確認 |
| [docs/debug-mode.md](docs/debug-mode.md) | 韓国語 | デバッグログ（`log/`）形式とマスク済み診断共有パッケージの作成 |
| [docs/fish-audio-tts.md](docs/fish-audio-tts.md) | 韓国語 | Fish Audio TTS の接続、保存方式、エラー案内 |
| [docs/obsidian_cli_commands.md](docs/obsidian_cli_commands.md) | 韓国語 | `/note` ワークフロー向け Obsidian CLI コマンドリファレンス |
| [TESTING.md](TESTING.md) | 韓国語 | テストガイドと集中回帰テストグループ |

---

## 開発とローカルビルド

### プロジェクト構成

```text
main.py                     PyQt エントリーポイントとランタイムプリロード
src/core/app.py             アプリケーション構成
src/core/app_*_bootstrap.py LLM・メモリ・TTS・プロフィール起動ヘルパー
src/core/bridge.py          QWebChannel bridge facade
src/core/bridge_mixins/     機能別 bridge mixin モジュール
src/ai/                     LLM/TTS クライアント、メモリ、Web 検索、プロンプト、目標、気分
src/ui/                     設定画面とデスクトップ UI ヘルパー
assets/web/                 Live2D Web ランタイム（Cubism Core 除外）
assets/live2d_models/       ローカル専用モデルディレクトリ（モデルファイル未同梱）
scripts/                    セットアップおよび Windows リリースビルドスクリプト
tools/                      コンパニオンキャラクター出力・検証ツール
tests/                      単体テストおよび回帰テスト
```

### 静的チェック・テスト・カバレッジ

CI は **Linux** と **Windows** 上で **Python 3.11** により実行され、`src` に対する **80%** カバレッジゲートを維持しています。

```powershell
pip install -r requirements-dev.txt

# 高速な構文・静的チェック
python -m ruff check . --select E9,F63,F7,F82

# CI と同等のカバレッジゲート
python -m coverage run --source=src -m pytest -q
python -m coverage report --show-missing --skip-empty --precision=6 --fail-under=80
```

集中回帰テストセットと詳細なテスト手順は [TESTING.md](TESTING.md)（韓国語）を参照してください。

### デバッグログ

問題調査が必要な場合は `設定 → 動作設定 → 検知・記録 → デバッグ → デバッグログを保存` をオンにしてください（デフォルトはオフ）。ENE 実行フォルダー内の `log/` にプロンプト全文、LLM・TTS モデル、応答時間、エラー原文を記録します。ログには会話や個人情報が含まれる可能性があるため、外部共有には内蔵の **診断共有パッケージ作成** 機能を使用してください（[docs/debug-mode.md](docs/debug-mode.md)・韓国語）。

### Web ランタイム素材と Windows ポータブルビルド

このリポジトリには Cubism Core を除いた Web ランタイムソースと再配布可能ライブラリが含まれています。Core は [docs/ja/source-only-build.md](docs/ja/source-only-build.md) に従って手動設置してください。以下のコマンドは再配布可能な 2 つのライブラリのみを準備し、Core はダウンロードしません。

```powershell
python scripts/setup_web_libs.py
```

ローカルでポータブル版 Windows リリースをビルドすると、`release/` 以下に `ENE.exe`、`assets/icons`、`assets/web` を含む ZIP が生成されます。

```powershell
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
python scripts/build_windows_release.py --version v0.1.0
```

> [!CAUTION]
> 生成された ZIP は **ローカル利用専用** です。Cubism Core、SDK アーカイブ、モデルファイル、個人音声、API キー、会話履歴、設定ファイル、ビルド済みバイナリを公開リポジトリやリリースへアップロードしないでください。

---

## ロードマップ

- 初回オンボーディングと設定検証の改善
- パッケージ化されたデスクトップリリースの改善
- 設定、プロンプト、プロフィール、メモリの import / export
- メモリ制御の改善と Memory 2.0 の JSON ストレージから SQLite への移行
- 表情選択と能動的な会話タイミングの改善
- プロバイダー設定ガイドの強化
- 安定性向上に役立つ範囲での大きな bridge / runtime 表面の縮小

---

## サードパーティライセンス

- ENE は Web UI の複数のコントロールで `paperclip`、`pencil`、`rotate-ccw` などの Lucide SVG アイコンをインライン使用しています。
- これらのアイコンはプロジェクト UI で直接使われており、Forui framework 経由で提供されているものではありません。
- Lucide アイコンは ISC License で配布されています。
- これらのアイコン素材や変更した SVG markup を再配布する場合は、適切な upstream attribution と license notice を保持してください。
