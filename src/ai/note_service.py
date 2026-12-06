"""
/note 명령 오케스트레이션 보조 서비스
"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path, PureWindowsPath
import re
import subprocess

from .prompt_language import resolve_prompt_language


@dataclass(frozen=True)
class NoteCommand:
    args: list[str]
    reason: str = ""


@dataclass(frozen=True)
class NotePlan:
    summary: str
    commands: list[NoteCommand]
    stop_on_error: bool = True


@dataclass(frozen=True)
class NoteCommandResult:
    args: list[str]
    returncode: int | None
    stdout: str
    stderr: str
    ok: bool


class NoteService:
    """LLM 계획 기반 /note 실행을 담당한다."""
    _WINDOWS_FORBIDDEN_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*]+')

    # https://aiandgamedev.com/ai/obsidian-cli-guide/ 기반으로 정리한 허용 명령 집합
    ALLOWED_COMMANDS = {
        "help",
        "version",
        "reload",
        "restart",
        "files",
        "file",
        "folders",
        "folder",
        "open",
        "create",
        "read",
        "append",
        "prepend",
        "move",
        "rename",
        "delete",
        "daily",
        "daily:path",
        "daily:read",
        "daily:append",
        "daily:prepend",
        "search",
        "search:context",
        "search:open",
        "backlinks",
        "links",
        "unresolved",
        "orphans",
        "deadends",
        "tags",
        "tag",
        "aliases",
        "properties",
        "property:set",
        "property:read",
        "property:remove",
        "tasks",
        "task",
        "templates",
        "template:read",
        "template:insert",
        "plugins",
        "plugins:enabled",
        "plugin:enable",
        "plugin:disable",
        "themes",
        "theme:set",
        "snippets",
        "snippet:enable",
        "snippet:disable",
        "vault",
        "vaults",
        "workspace",
        "workspace:save",
        "workspace:load",
        "tabs",
        "tab:open",
        "recents",
        "sync:status",
        "sync:start",
        "sync:stop",
        "history",
        "diff",
        # 기존 코드와의 호환
        "update",
        "write",
    }
    PATH_REQUIRED_COMMANDS = {
        "file",
        "open",
        "create",
        "read",
        "append",
        "prepend",
        "move",
        "rename",
        "delete",
        "backlinks",
        "links",
        "aliases",
        "properties",
        "property:set",
        "property:read",
        "property:remove",
        "tasks",
        "task",
        "template:insert",
        "tab:open",
        "history",
        "diff",
        "update",
        "write",
    }
    CONTENT_WRITE_COMMANDS = {
        "create",
        "write",
        "update",
        "append",
        "prepend",
        "daily:append",
        "daily:prepend",
    }

    def __init__(self, logs_dir: str | Path = "note_runs", ui_language: str | None = None, settings=None):
        self.logs_dir = Path(logs_dir)
        self.ui_language = ui_language
        self.settings = settings

    def _language(self, language: str | None = None) -> str:
        return resolve_prompt_language(language or self.ui_language, settings_source=self.settings)

    def load_cli_reference_text(self) -> str:
        """옵션: Obsidian CLI 명령 레퍼런스 md를 로드한다."""
        candidates = [
            Path("docs/obsidian_cli_commands.md"),
            Path("obsidian_cli_commands.md"),
        ]
        for path in candidates:
            if path.exists():
                try:
                    return path.read_text(encoding="utf-8-sig").strip()
                except Exception:
                    try:
                        return path.read_text(encoding="utf-8").strip()
                    except Exception:
                        continue
        return ""

    def build_plan_prompt(
        self,
        user_instruction: str,
        obs_tree_lines: list[str],
        checked_files: list[tuple[str, str]],
        recent_context: str = "",
        language: str | None = None,
    ) -> str:
        resolved_language = self._language(language)
        tree_block = "\n".join(f"- {line}" for line in (obs_tree_lines or []))
        checked_block_lines: list[str] = []
        for rel, content in checked_files or []:
            file_label = {"ko": "파일", "en": "File", "ja": "ファイル"}[resolved_language]
            checked_block_lines.append(f"[{file_label}:{rel}]")
            checked_block_lines.append(content)
        checked_block = "\n".join(checked_block_lines)
        recent_block = (recent_context or "").strip()

        cli_ref = self.load_cli_reference_text()
        labels = {
            "ko": {
                "ref": "Obsidian CLI 레퍼런스",
                "recent": "최근 대화 맥락",
                "tree": "Obsidian 트리 구조",
                "checked": "체크된 파일 본문",
                "request": "사용자 요청",
                "summary": "한 줄 요약",
                "reason1": "첫 명령 이유",
                "reason2": "둘째 명령 이유",
                "rules": "규칙:",
                "intro": "너의 작업은 /note 요청을 Obsidian CLI 실행 계획(Markdown)으로 만드는 것이다.",
                "strict": "반드시 아래 형식으로만 출력해라. 코드블록/부가 설명 금지.",
                "format": "형식:",
                "allowed": "- 허용 명령만 사용.",
                "danger": "- 외부 도구·파이프·리다이렉션은 사용하지 않는다. Markdown 본문은 따옴표로 묶은 content 값에 그대로 적는다.",
                "path": "- 경로는 Vault 상대경로만 사용.",
                "minimal": "- 최소 명령 수로 정확하게 수행.",
            },
            "en": {
                "ref": "Obsidian CLI Reference",
                "recent": "Recent Conversation Context",
                "tree": "Obsidian Tree Structure",
                "checked": "Checked File Contents",
                "request": "User Request",
                "summary": "one-line summary",
                "reason1": "reason for the first command",
                "reason2": "reason for the second command",
                "rules": "Rules:",
                "intro": "Your task is to turn the /note request into an Obsidian CLI execution plan (Markdown).",
                "strict": "Output only the format below. No code blocks or extra explanation.",
                "format": "Format:",
                "allowed": "- Use only allowed commands.",
                "danger": "- Do not use external tools, pipes, or redirects. Put the Markdown body in a quoted content value.",
                "path": "- Use Vault-relative paths only.",
                "minimal": "- Use the fewest commands needed to perform the request accurately.",
            },
            "ja": {
                "ref": "Obsidian CLIリファレンス",
                "recent": "最近の会話コンテキスト",
                "tree": "Obsidianツリー構造",
                "checked": "チェック済みファイル本文",
                "request": "ユーザー依頼",
                "summary": "1行要約",
                "reason1": "1つ目のコマンド理由",
                "reason2": "2つ目のコマンド理由",
                "rules": "ルール:",
                "intro": "/note依頼をObsidian CLI実行計画（Markdown）に変換することがあなたの作業です。",
                "strict": "必ず以下の形式だけで出力してください。コードブロックや追加説明は禁止です。",
                "format": "形式:",
                "allowed": "- 許可されたコマンドだけを使うこと。",
                "danger": "- 外部ツール、パイプ、リダイレクトは禁止。Markdown 本文は引用符で囲んだ content 値に記載する。",
                "path": "- パスはVault相対パスだけを使うこと。",
                "minimal": "- 最小限のコマンドで正確に実行すること。",
            },
        }[resolved_language]
        ref_block = f"\n[{labels['ref']}]\n{cli_ref}\n" if cli_ref else ""

        recent_context_section = ""
        if recent_block:
            recent_context_section = f"[{labels['recent']}]\n{recent_block}\n\n"

        return (
            f"{labels['intro']}\n"
            f"{labels['strict']}\n"
            f"{labels['format']}\n"
            "# NOTE PLAN\n"
            f"- summary: {labels['summary']}\n"
            "- stop_on_error: true\n"
            "## COMMANDS\n"
            "1. obsidian <command> <arg...>\n"
            "2. obsidian <command> <arg...>\n"
            "## REASONS\n"
            f"1. {labels['reason1']}\n"
            f"2. {labels['reason2']}\n"
            f"{labels['rules']}\n"
            f"{labels['allowed']}\n"
            f"{labels['danger']}\n"
            f"{labels['path']}\n"
            f"{labels['minimal']}\n"
            f"{ref_block}\n"
            f"[{labels['tree']}]\n"
            f"{tree_block}\n\n"
            f"[{labels['checked']}]\n"
            f"{checked_block}\n\n"
            f"{recent_context_section}"
            f"[{labels['request']}]\n"
            f"{user_instruction}\n"
        ).strip()

    def _extract_line_value(self, text: str, key: str, default: str = "") -> str:
        pattern = re.compile(rf"^(?:[-*]\s*)?{re.escape(key)}\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
        match = pattern.search(text or "")
        if not match:
            return default
        return (match.group(1) or "").strip()

    def _parse_command_lines(self, text: str) -> list[list[str]]:
        lines = iter((text or "").splitlines())
        commands: list[list[str]] = []
        in_commands = False
        for raw in lines:
            line = raw.strip()
            if line.lower() == "## commands":
                in_commands = True
            elif line.startswith("## ") and in_commands:
                break
            elif in_commands and line:
                entry = re.match(r"^(?:\d+\.|[-*])\s+(.+)$", raw.lstrip())
                if entry:
                    commands.append(self._tokenize_command(entry.group(1), lines))
                elif line.lower().startswith("obsidian "):
                    commands.append(self._tokenize_command(raw.lstrip(), lines))
        return commands

    def _parse_reason_lines(self, text: str) -> list[str]:
        lines = (text or "").splitlines()
        reasons: list[str] = []
        in_reasons = False
        for raw in lines:
            line = raw.strip()
            if not line:
                continue
            if line.lower() == "## reasons":
                in_reasons = True
                continue
            if line.startswith("## ") and in_reasons:
                break
            if not in_reasons:
                continue
            match = re.match(r"^\d+\.\s*(.+)$", line)
            if match:
                reasons.append(match.group(1).strip())
        return reasons

    @staticmethod
    def _tokenize_command(raw: str, lines: Iterator[str]) -> list[str]:
        tokens: list[str] = []
        buf: list[str] = []
        quote: str | None = None
        started = False
        i = 0
        while i < len(raw) or quote:
            if i == len(raw):
                next_line = next(lines, None)
                if next_line is None:
                    raise ValueError("노트 계획에서 닫히지 않은 인자가 있습니다.")
                buf.append("\n")
                raw, i = next_line, 0
                continue
            ch = raw[i]
            nxt = raw[i + 1:i + 2]
            if not quote and ch.isspace():
                if started:
                    tokens.append("".join(buf))
                    buf.clear()
                started = False
            elif not quote and ch in {"'", '"'}:
                quote = ch
                started = True
            elif ch == quote:
                quote = None
            elif ch == "\\" and nxt and (
                (quote == '"' and nxt in {'"', "\\"})
                or (not quote and (nxt.isspace() or nxt in {"'", '"'}))
            ):
                buf.append(nxt)
                started = True
                i += 1
            else:
                # 일반 역슬래시와 CLI의 두 글자 표기(예: \n)는 그대로 전달한다.
                buf.append(ch)
                started = True
            i += 1
        if started:
            tokens.append("".join(buf))
        if tokens and tokens[0].lower() == "obsidian":
            tokens = tokens[1:]
        return tokens

    @staticmethod
    def _strip_fenced_block(text: str) -> str:
        body = (text or "").strip()
        if not body.startswith("```"):
            return body
        body = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n?", "", body, flags=re.IGNORECASE)
        body = re.sub(r"\n?```$", "", body)
        return body.strip()

    def parse_plan(self, raw_text: str) -> NotePlan:
        body = self._strip_fenced_block(raw_text)
        if "# note plan" not in body.lower():
            raise ValueError("NOTE PLAN 형식을 찾지 못했습니다.")

        summary = self._extract_line_value(body, "summary", "요청 기반 실행")
        stop_raw = self._extract_line_value(body, "stop_on_error", "true").lower()
        stop_on_error = stop_raw not in {"false", "0", "no"}

        command_args = self._parse_command_lines(body)
        reason_lines = self._parse_reason_lines(body)
        commands: list[NoteCommand] = []
        for idx, args in enumerate(command_args[:8]):
            if not args:
                continue
            reason = reason_lines[idx] if idx < len(reason_lines) else ""
            commands.append(NoteCommand(args=args, reason=reason))

        if not commands:
            raise ValueError("실행할 commands가 비어 있습니다.")
        return NotePlan(summary=summary, commands=commands, stop_on_error=stop_on_error)

    def _find_primary_path(self, args: list[str]) -> str:
        # 이름이 붙은 경로를 먼저 찾고 문서 본문은 경로 후보에서 제외한다.
        for token in args[1:]:
            if token.lower().startswith(("path=", "file=", "target=")):
                return token.split("=", 1)[1].strip().strip('"').strip("'")
        if args and args[0].lower() == "create":
            name = self._extract_named_value(args, "name").strip()
            if name:
                return name
        for token in args[1:]:
            if "=" not in token and ("/" in token or "\\" in token or token.lower().endswith(".md")):
                return token.strip().strip('"').strip("'")
        return ""

    @staticmethod
    def _extract_named_value(args: list[str], key: str) -> str:
        prefix = f"{key.lower()}="
        for token in args[1:]:
            low = token.lower()
            if low.startswith(prefix):
                return token.split("=", 1)[1]
        return ""

    def _extract_content_value(self, args: list[str]) -> str:
        named = self._extract_named_value(args, "content")
        if named:
            return named
        head = str(args[0]).lower() if args else ""
        if head in {"write", "update", "append", "prepend"} and len(args) >= 3:
            return str(args[2])
        if head in {"daily:append", "daily:prepend"} and len(args) >= 2:
            return str(args[1])
        return ""

    @staticmethod
    def has_cli_error_output(stdout: str, stderr: str) -> bool:
        texts = [str(stderr or "").strip().lower(), str(stdout or "").strip().lower()]
        for text in texts:
            if not text:
                continue
            if text.startswith("error:"):
                return True
            if "no commands matching" in text:
                return True
            if "command \"" in text and "not found" in text:
                return True
            if "missing required parameter" in text:
                return True
        return False

    def _normalize_args_for_cli(self, args: list[str]) -> list[str]:
        if not args:
            return []
        head = str(args[0]).lower()
        if head in {"write", "update"}:
            return list(args)
        raw_rest = list(args[1:])
        named_map: dict[str, str] = {}
        named_tokens: list[str] = []
        positional: list[str] = []

        for token in raw_rest:
            token_str = str(token)
            key_name = token_str.partition("=")[0].lower()
            known_write_arg = key_name in {"path", "file", "name", "content", "heading", "template", "vault"}
            if "=" in token_str and (head not in self.CONTENT_WRITE_COMMANDS or known_write_arg):
                key, _ = token_str.split("=", 1)
                key_low = key.strip().lower()
                if key_low and key_low not in named_map:
                    named_map[key_low] = token_str
                    named_tokens.append(token_str)
                    continue
            positional.append(token_str)

        def ensure_named(key: str):
            key_low = key.lower()
            if key_low in {"path", "file"} and ("path" in named_map or "file" in named_map):
                return
            if key_low == "path" and head == "create" and "name" in named_map:
                return
            if key_low in named_map or not positional:
                return
            value = positional.pop(0)
            if value == "":
                return
            token = f"{key}={value}"
            named_map[key_low] = token
            named_tokens.append(token)

        if head in {"create", "file", "folder", "open", "read", "delete", "backlinks", "links", "aliases", "properties", "task", "history", "diff"}:
            ensure_named("path")
        elif head == "tab:open":
            ensure_named("file")
        elif head in {"append", "prepend"}:
            ensure_named("path")
            ensure_named("content")
        elif head in {"daily:append", "daily:prepend"}:
            ensure_named("content")
        elif head == "move":
            ensure_named("path")
            ensure_named("to")
        elif head == "rename":
            ensure_named("path")
            ensure_named("name")
        elif head in {"search", "search:context", "search:open"}:
            ensure_named("query")
        elif head == "property:set":
            ensure_named("path")
            ensure_named("name")
            ensure_named("value")
        elif head in {"property:read", "property:remove"}:
            ensure_named("path")
            ensure_named("name")
        elif head == "template:insert":
            ensure_named("name")

        return [str(args[0]), *named_tokens, *positional]

    def validate_plan(self, plan: NotePlan):
        for cmd in plan.commands:
            head = str(cmd.args[0]).lower()
            if head not in self.ALLOWED_COMMANDS:
                raise ValueError(f"허용되지 않은 명령: {head}")

            normalized = self._normalize_args_for_cli(cmd.args)
            for index, token in enumerate(normalized):
                if head in self.CONTENT_WRITE_COMMANDS and (
                    token.lower().startswith("content=")
                    or (head in {"write", "update"} and index == 2 and "=" not in normalized[1])
                ):
                    continue
                if any(x in token for x in ("&&", "||", ";", "|", ">", "<", "`", "$(")):
                    raise ValueError(f"위험한 토큰이 포함된 명령: {token}")

            if head in self.PATH_REQUIRED_COMMANDS:
                rel = self._find_primary_path(cmd.args)
                if not rel:
                    raise ValueError(f"{head} 명령에 경로가 없습니다.")
                # create의 이름과 경로를 함께 준 경우에도 둘 다 보관소 내부여야 한다.
                targets = (rel, self._extract_named_value(cmd.args, "name")) if head == "create" else (rel,)
                for target in targets:
                    norm = target.replace("\\", "/")
                    if norm.startswith("/") or PureWindowsPath(norm).drive or ".." in norm:
                        raise ValueError(f"허용되지 않은 경로: {target}")

            if head in {"write", "update", "append", "prepend", "daily:append", "daily:prepend"}:
                if not self._extract_content_value(cmd.args).strip():
                    raise ValueError(f"{head} 명령의 본문이 비어 있습니다.")

    @staticmethod
    def is_document_generation_request(user_instruction: str) -> bool:
        text = (user_instruction or "").strip().lower()
        if not text:
            return False
        hints = (
            "작성해줘",
            "써줘",
            "정리해줘",
            "문서",
            "초안",
            "자기소개",
            "일기",
            "계획서",
        )
        return any(h in text for h in hints)

    @staticmethod
    def extract_target_markdown_path(user_instruction: str) -> str:
        text = (user_instruction or "").strip()
        if not text:
            return ""
        quoted = re.search(r'''"([^"\r\n]+\.md)"|'([^'\r\n]+\.md)'|`([^`\r\n]+\.md)`''', text, re.IGNORECASE)
        if quoted:
            rel = next(part for part in quoted.groups() if part is not None)
        else:
            match = re.search(r'''(?<!\S)([^\s"'`]+\.md)''', text, re.IGNORECASE)
            if not match:
                return ""
            previous = text[:match.start()].split()
            if previous and ("/" in previous[-1] or "\\" in previous[-1]):
                return ""
            rel = match.group(1)
        rel = rel.strip().replace("\\", "/")
        if rel.startswith("/") or PureWindowsPath(rel).drive or ".." in rel:
            return ""
        return rel

    def has_content_writing_command(self, plan: NotePlan) -> bool:
        for cmd in plan.commands:
            head = str(cmd.args[0]).lower()
            if head not in self.CONTENT_WRITE_COMMANDS:
                continue
            if self._extract_content_value(cmd.args).strip():
                # write/update/append/prepend + path + non-empty text
                return True
        return False

    def has_successful_content_writing_result(self, plan: NotePlan, results: list[NoteCommandResult]) -> bool:
        for idx, result in enumerate(results):
            if idx >= len(plan.commands):
                break
            if not result.ok:
                continue
            cmd = plan.commands[idx]
            head = str(cmd.args[0]).lower()
            if head in self.CONTENT_WRITE_COMMANDS and self._extract_content_value(cmd.args).strip():
                return True
        return False

    def extract_target_markdown_path_from_plan(self, plan: NotePlan) -> str:
        for cmd in plan.commands:
            rel = self._find_primary_path(cmd.args)
            if not rel:
                continue
            norm = rel.strip().strip("'").strip('"').replace("\\", "/").strip("/")
            if not norm or ".." in norm:
                continue
            if norm.lower().endswith(".md"):
                return norm
        return ""

    @staticmethod
    def build_default_markdown(user_instruction: str, target_path: str = "") -> str:
        stem = Path(target_path).stem.strip() if target_path else ""
        title = stem or "노트"
        safe_title = re.sub(r"[_-]+", " ", title).strip() or "노트"
        body = (user_instruction or "").strip() or "요청 내용을 바탕으로 작성한 문서입니다."
        return f"# {safe_title}\n\n{body}\n"

    @staticmethod
    def build_generated_markdown_path(user_instruction: str) -> str:
        """
        명시적 .md 경로가 없는 문서 작성 요청용 기본 파일명을 생성한다.
        가능한 경우 요청 주제에 맞는 사람이 읽기 좋은 파일명을 만든다.
        """
        raw = (user_instruction or "").strip()
        now = datetime.now()
        yy = now.strftime("%y")
        month = str(now.month)
        day = str(now.day)
        if "일기" in raw:
            return f"{yy}년 {month}월 {day}일 에네의 일기.md"

        title = raw
        title = re.sub(r"^[\"']+|[\"']+$", "", title).strip()
        title = re.sub(r"\.md$", "", title, flags=re.IGNORECASE).strip()
        title = re.sub(r"^(오늘의\s+)", "", title).strip()
        title = re.sub(
            r"(?:을|를|이|가|은|는|에|의)?\s*(?:마크다운\s*형식으로\s*)?(?:작성|생성|정리|수정|작성해|생성해|정리해|만들어|써)(?:\s*줄래|\s*줘|\s*주세요)?[.!?]*$",
            "",
            title,
        ).strip()
        title = re.sub(
            r"(?:파일|문서|노트)(?:로)?\s*(?:작성|생성|정리|수정|작성해|생성해|정리해|만들어|써)(?:\s*줄래|\s*줘|\s*주세요)?[.!?]*$",
            "",
            title,
        ).strip()
        title = re.sub(r"(?:을|를|이|가|은|는)$", "", title).strip()
        title = re.sub(r"\s+", " ", title).strip(" .-_")
        title = title or raw or "노트"
        title = title.replace("\n", " ").replace("\r", " ")
        title = NoteService._WINDOWS_FORBIDDEN_FILENAME_CHARS.sub(" ", title)
        title = re.sub(r"\s+", " ", title).strip(" .-_")

        if not title:
            title = f"{yy}년 {month}월 {day}일 노트"
        if len(title) > 60:
            title = title[:60].rstrip(" .-_")
        return f"{title}.md"

    def execute_plan(self, obsidian_manager, plan: NotePlan) -> list[NoteCommandResult]:
        results: list[NoteCommandResult] = []
        for cmd in plan.commands:
            normalized_args = self._normalize_args_for_cli(cmd.args)
            try:
                completed = obsidian_manager.execute_cli_args(normalized_args)
                stdout = (completed.stdout or "").strip()
                stderr = (completed.stderr or "").strip()
                returncode = completed.returncode
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                stdout, stderr, returncode = "", str(exc), None
            result = NoteCommandResult(
                args=normalized_args,
                returncode=returncode,
                stdout=stdout[:5000],
                stderr=stderr[:3000],
                ok=returncode == 0 and not self.has_cli_error_output(stdout, stderr),
            )
            results.append(result)
            if (not result.ok) and plan.stop_on_error:
                break
        return results

    def build_report_context(
        self,
        user_instruction: str,
        plan: NotePlan,
        results: list[NoteCommandResult],
        planner_error: str = "",
        language: str | None = None,
    ) -> str:
        resolved_language = self._language(language)
        labels = {
            "ko": {
                "intro": "아래 실행 정보를 바탕으로 /note 실행 결과를 사용자에게 보고하세요.",
                "request": "사용자 요청",
                "error": "계획 오류",
                "summary": "실행 계획 요약",
                "commands": "실행 명령",
                "reason": "이유",
                "results": "실행 결과",
            },
            "en": {
                "intro": "Report the /note execution result to the user based on the execution information below.",
                "request": "User Request",
                "error": "Planning Error",
                "summary": "Execution Plan Summary",
                "commands": "Executed Commands",
                "reason": "Reason",
                "results": "Execution Results",
            },
            "ja": {
                "intro": "以下の実行情報をもとに、/noteの実行結果をユーザーへ報告してください。",
                "request": "ユーザー依頼",
                "error": "計画エラー",
                "summary": "実行計画の要約",
                "commands": "実行コマンド",
                "reason": "理由",
                "results": "実行結果",
            },
        }[resolved_language]
        lines = [
            labels["intro"],
            f"[{labels['request']}]",
            user_instruction,
        ]
        if planner_error:
            lines.extend([
                f"[{labels['error']}]",
                planner_error,
            ])
        lines.extend([
            f"[{labels['summary']}]",
            plan.summary,
            f"[{labels['commands']}]",
        ])
        for i, cmd in enumerate(plan.commands, start=1):
            lines.append(f"{i}. {' '.join(cmd.args)}")
            if cmd.reason:
                lines.append(f"   - {labels['reason']}: {cmd.reason}")
        lines.append(f"[{labels['results']}]")
        for i, item in enumerate(results, start=1):
            lines.append(f"{i}. rc={item.returncode} ok={item.ok} cmd={' '.join(item.args)}")
            if item.stdout:
                lines.append(f"   stdout: {item.stdout}")
            if item.stderr:
                lines.append(f"   stderr: {item.stderr}")
        return "\n".join(lines)

    def save_run_log(self, user_instruction: str, plan: NotePlan, results: list[NoteCommandResult], plan_raw: str, planner_error: str = ""):
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = self.logs_dir / f"{ts}.json"
        payload = {
            "timestamp": ts,
            "user_instruction": user_instruction,
            "plan_raw": plan_raw,
            "planner_error": planner_error,
            "plan": {
                "summary": plan.summary,
                "stop_on_error": plan.stop_on_error,
                "commands": [{"args": c.args, "reason": c.reason} for c in plan.commands],
            },
            "results": [
                {
                    "args": r.args,
                    "returncode": r.returncode,
                    "ok": r.ok,
                    "stdout": r.stdout,
                    "stderr": r.stderr,
                }
                for r in results
            ],
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
