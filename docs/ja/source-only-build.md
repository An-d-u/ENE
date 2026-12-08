# ソースのみ公開とローカルビルド

[English](../en/source-only-build.md) · [한국어](../source-only-build.md) · [日本語](source-only-build.md)

この公開リポジトリでは、ENE 自身のソースコード、再配布可能なライブラリ・ライセンス表示、およびビルド手順のみを提供しています。ビルド済み APK、Windows ZIP、Cubism Core、SDK アーカイブ、Live2D モデルデータは含まれていません。既存のローカルファイルを削除する必要はありません。

Core の分離は、配信許可やライセンス免除を意味するものではありません。ENE はユーザーがモデルを追加できる拡張性アプリケーションに該当し得ることを前提としており、[公式の拡張性アプリケーション規約](https://www.live2d.com/en/sdk/license/expandable/)に基づく個別の確認が必要です。

## 1. Cubism Core の手動準備

1. [Live2D 公式 Cubism SDK for Web ページ](https://www.live2d.com/en/sdk/download/web/)で規約を確認します。このプロジェクトで必要なファイルは、同ページの **Cubism Core for Web → Cubism 5.2** です。該当リンクから Core ファイルを直接保存してください。同ページの **Cubism 5.2 (Legacy URL)** も同じファイルです。自動ダウンロードや非公式ミラーは使用しないでください。
2. SDK はリポジトリ外の非公開フォルダーに保管します。リポジトリ内に置く場合は Git 追跡対象外の `local-sdk/` を使用してください。
3. 直接保存した `live2dcubismcore.min.js` を必要な各リポジトリへコピーします。すでに SDK を保有している場合は、`Core/live2dcubismcore.min.js` も下記ハッシュと一致する場合に限り使用できます。
   - PC: `assets/web/lib/live2dcubismcore.min.js`
   - Android: `app/src/main/assets/character/lib/live2dcubismcore.min.js`
4. ファイル内の著作権表示やライセンス表示を変更しないでください。SDK 全体や Core を Git に追加しないでください。

現在検証済みの Core の SHA-256 は `25ae938cb4fe282ce189b357bcc97e603d1e1f7ec78bf04150d401c23cdc792f`、公開 API バージョン整数は `83951616`（Core 5.1.0）です。公式ページの製品表記である Cubism 5.2 と Core 自体の内部バージョンは異なります。2026-09-17 に公式 Cubism 5.2 および Legacy URL のファイルサイズ（207,155 バイト）とこのハッシュを直接照合しました。

公式ページの最新フル SDK は R5、旧バージョンダウンロードには R4 があります。**最新 SDK や Core の Latest / Cubism 5.3 をこのプロジェクトの互換バージョンとみなさないでください。** フル SDK のダウンロードはこのビルドの必須条件ではありません。公式 Core ファイルが上記ハッシュと異なる場合、ビルドは中断されます。検証を無効化したり非公式ファイルで合わせたりせず、互換性を検証した上で PC 契約と Android インポート manifest を同時に更新してください。バージョン選定の根拠は公式ページの[ダウンロード案内データ](https://cubism.live2d.com/sdk-web/js/download.js)です。

```powershell
python scripts/setup_web_libs.py --check-core
python tools/export_companion_character.py --check --require-core
```

`setup_web_libs.py` の通常実行は、公開配布が可能な 2 つの表示ライブラリのみを準備し、Core は検査のみ行います。この 2 つのライブラリはリポジトリにも含まれているため、Core 設置のためにダウンロード手順を繰り返す必要はありません。

## 2. モデルの手動準備

利用権限のある Live2D モデルを非公開のローカルフォルダーに用意し、設定画面で `.model3.json` を選択します。Hiyori モデルデータは含まれていません。必要な場合は[公式 Hiyori サンプルページ](https://www.live2d.com/en/learn/sample/momose-hiyori/)と[モデル利用条件](https://www.live2d.com/en/learn/sample/model-terms/)を直接ご確認ください。

既存設定との互換性のため、コード内に Hiyori のデフォルトパス文字列が残っている場合がありますが、モデルを同梱しているという意味ではありません。既存のローカルモデルや設定を変更する必要はありません。Windows ビルドにもモデルは自動同梱されません。

## 3. PC 検証とローカルビルド

一般的なインストール・依存関係・テスト環境は [README.ja.md](../../README.ja.md) および [TESTING.md](../../TESTING.md)（韓国語）に従ってください。Core がなくてもソース出力検証と単体テストは実行できます。実際の Core ファイルを確認する統合テストのみ、ファイルが存在しない場合にスキップされます。

```powershell
python tools/export_companion_character.py --check
python -m pytest tests/test_local_core_setup.py tests/test_companion_character_export.py tests/test_build_windows_release.py -q
python scripts/build_windows_release.py --version local
```

Windows ビルドは Core の確認後にのみパッケージングします。`dist/`、`build/`、`release/` の出力物はローカル利用専用であり、公開しないでください。普段利用している実行環境でビルドを繰り返すのではなく、別のクローンでビルドすることを推奨します。

## 4. Android ソース同期とビルド

```powershell
python tools/export_companion_character.py --android-root C:/work/ENE_APP
```

契約ファイルは Core を含む 20 項目を記録しますが、エクスポートでは Core を除くソース・ライブラリ・表示ファイル 19 件と manifest のみをコピーします。Android 側へ手動設置済みの正常な Core は保持され、上書きされません。不正な Core がすでにある場合はエラーで中断します。モデル・設定・会話データはエクスポートされません。

`ENE_APP` は独立したチェックアウトからビルドできます。該当リポジトリの `docs/build-and-install.md` に従ってください。JVM 単体テストは Core なしで実行できますが、APK / AAB ビルドは Core ハッシュ検証を通過する必要があります。

## 公開履歴の管理

整理前のブランチ・タグ・バンドルは復旧用の非公開保管物です。整理済みリポジトリへ再度 fetch / merge しないでください。必要なコードは差分を確認した上で新しいコミットへ移植します。`push --all`、`push --mirror`、包括的なタグ push は使用しないでください。

過去のタグには当時の自動リリース設定が残っているため、リモートタグを更新する前に別の承認ステップで自動リリースを先に停止してください。現在の `main` の設定変更だけで過去タグの実行を防げると想定しないでください。
