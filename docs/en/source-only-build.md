# Source-Only Distribution & Local Build

[English](source-only-build.md) · [한국어](../source-only-build.md) · [日本語](../ja/source-only-build.md)

This public repository provides ENE's own source code, redistributable libraries and license notices, and build instructions. Prebuilt APKs, Windows ZIPs, Cubism Core, SDK archives, and Live2D model data are not included. You do not need to delete any existing local files.

Separating Core does not imply distribution approval or a license exemption. ENE assumes it may fall under an expandable application that allows users to load their own models, and requires separate review under the [official Live2D Expandable Application policy](https://www.live2d.com/en/sdk/license/expandable/).

## 1. Prepare Cubism Core Manually

1. Review the terms on the [official Live2D Cubism SDK for Web page](https://www.live2d.com/en/sdk/download/web/). The file required by this project is listed under **Cubism Core for Web → Cubism 5.2**. Download the Core file directly from that link. **Cubism 5.2 (Legacy URL)** on the same page points to the same file. Do not use automated downloads or unofficial mirrors.
2. Keep the SDK in a private folder outside the repository. If stored inside the repository directory, place it in the git-ignored `local-sdk/` folder.
3. Copy your downloaded `live2dcubismcore.min.js` into each target repository you need. If you already have the SDK archive, `Core/live2dcubismcore.min.js` may also be used only if it matches the hash below:
   - PC: `assets/web/lib/live2dcubismcore.min.js`
   - Android: `app/src/main/assets/character/lib/live2dcubismcore.min.js`
4. Do not modify copyright or license notices inside the file. Never commit the full SDK or Core to Git.

The currently verified Core has SHA-256 `25ae938cb4fe282ce189b357bcc97e603d1e1f7ec78bf04150d401c23cdc792f` and public API version integer `83951616` (Core 5.1.0). Note that the product label **Cubism 5.2** on the official page differs from the internal Core version. On 2026-09-17, the official Cubism 5.2 and Legacy URLs were verified against this exact hash and file size (207,155 bytes).

On the official page, the latest full SDK is R5 and older downloads include R4. **Do not assume that the latest SDK or the Latest / Cubism 5.3 Core entries are compatible with this project.** Downloading the full SDK is not required for this build. If the official Core file does not match the hash above, the build will stop. Do not bypass the check or substitute an unofficial file; instead, verify compatibility and update both the PC contract and Android import manifest together. Version selection is based on the official [download metadata](https://cubism.live2d.com/sdk-web/js/download.js).

```powershell
python scripts/setup_web_libs.py --check-core
python tools/export_companion_character.py --check --require-core
```

Running `setup_web_libs.py` without flags prepares only the two redistributable display libraries and checks Core without downloading it. Since those two libraries are already included in the repository, you do not need to re-run that download step just to install Core.

## 2. Prepare Your Own Model

Place a Live2D model that you have permission to use in a private local folder, then select its `.model3.json` file in **Settings**. Hiyori model data is not included. If needed, review the [official Hiyori sample page](https://www.live2d.com/en/learn/sample/momose-hiyori/) and [Model Terms of Use](https://www.live2d.com/en/learn/sample/model-terms/) directly.

Default Hiyori path strings may still exist in code for backwards compatibility with existing configurations. This does not mean the model is bundled. You do not need to change existing local models or settings. Windows builds also do not automatically bundle models.

## 3. PC Verification & Local Build

Follow [README.md](../../README.md) and [TESTING.md](../../TESTING.md) (Korean) for standard setup, dependencies, and test environments. Source export checks and unit tests can run without Core; only integration tests that inspect the actual Core file are skipped when it is absent.

```powershell
python tools/export_companion_character.py --check
python -m pytest tests/test_local_core_setup.py tests/test_companion_character_export.py tests/test_build_windows_release.py -q
python scripts/build_windows_release.py --version local
```

Windows builds package only after verifying Core. Outputs under `dist/`, `build/`, and `release/` are strictly for local use and must not be published. Rather than running repeated builds in your daily runtime workspace, using a separate clone is recommended.

## 4. Android Source Sync & Build

```powershell
python tools/export_companion_character.py --android-root C:/work/ENE_APP
```

The contract tracks 20 entries including Core, while the export copies only the 19 non-Core source/library/notice files plus the manifest. A valid Core already installed manually in the Android repository is preserved and not overwritten; if an invalid Core is present, the export stops with an error. Models, settings, and conversations are never exported.

`ENE_APP` can be built from a standalone checkout following `docs/build-and-install.md` in that repository. JVM unit tests run without Core, while APK/AAB builds must pass the Core hash check.

## Public History Hygiene

Pre-cleanup branches, tags, and bundles are private recovery archives. Do not fetch or merge them back into the cleaned repository. Port needed changes via reviewed diffs into new commits. Never use `push --all`, `push --mirror`, or broad wildcard tag pushes.

Older tags retain past automated release workflow definitions, so before updating remote tags, disable automated releases in a separate approval step first. Do not assume that updating workflow settings on `main` alone prevents older tags from triggering releases.
