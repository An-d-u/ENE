"""시험 소유 임시 폴더 안에서만 OS 접근 제한과 원자 보관을 검증한다."""

from contextlib import nullcontext
import json
import os
import stat
import subprocess
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("isolated_module_path", [False, True] if os.name == "nt" else [False])
def test_new_directory_and_written_file_have_private_os_permissions(
    tmp_path, monkeypatch, isolated_module_path
):
    from src.core.companion.private_files import PrivateDirectory

    folder = PrivateDirectory(tmp_path / "tls")
    folder.atomic_write("identity.json", b"synthetic-key-material")
    assert folder.read("identity.json") == b"synthetic-key-material"
    folder.verify()
    if os.name == "nt":
        if isolated_module_path:
            # 다른 PowerShell의 동명 모듈이 시스템 모듈보다 먼저 발견되는 환경이다.
            modules = tmp_path / "foreign_modules"
            manifest = modules / "Microsoft.PowerShell.Security/7.0.0/Microsoft.PowerShell.Security.psd1"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                "@{ModuleVersion='7.0.0'; PowerShellVersion='7.0'; "
                "GUID='6cab4630-3ee9-4693-8f30-427e028f2dd4'; "
                "CmdletsToExport=@('Get-Acl'); RootModule='unavailable.dll'}",
                encoding="utf-8",
            )
            monkeypatch.setenv("PSModulePath", str(modules) + os.pathsep + os.environ.get("PSModulePath", ""))
        environment = {
            # PowerShell 7 → Python → Windows PowerShell의 동명 모듈 충돌을 막는다.
            **{key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"},
            "ENE_TLS_TEST_PATH": str(folder.path / "identity.json"),
        }
        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "$ErrorActionPreference='Stop'; "
                "$a=Get-Acl -LiteralPath $env:ENE_TLS_TEST_PATH; "
                "[pscustomobject]@{Protected=$a.AreAccessRulesProtected; "
                "Count=@($a.Access).Count; Inherited=@($a.Access | Where-Object IsInherited).Count} | ConvertTo-Json -Compress",
            ],
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        assert not result.stderr, result.stderr
        assert json.loads(result.stdout) == {
            "Protected": True,
            "Count": 2,
            "Inherited": 0,
        }
    else:
        assert stat.S_IMODE(folder.path.stat().st_mode) == 0o700
        assert stat.S_IMODE((folder.path / "identity.json").stat().st_mode) == 0o600


def test_existing_unrestricted_directory_is_rejected_without_modifying_it(tmp_path):
    from src.core.companion.private_files import PrivateDirectory, PrivateFileError

    path = tmp_path / "unrestricted"
    path.mkdir(mode=0o755)
    if os.name != "nt":
        path.chmod(0o755)
    (path / "keep.txt").write_text("가상 보존 자료", encoding="utf-8")
    with pytest.raises(PrivateFileError, match="tls_storage_unsafe"):
        PrivateDirectory(path)
    assert (path / "keep.txt").read_text(encoding="utf-8") == "가상 보존 자료"


@pytest.mark.parametrize("name", ["../outside", ".", "..", "a/b", "a\\b", "C:outside"])
def test_file_names_cannot_escape_protected_directory(tmp_path, name):
    from src.core.companion.private_files import PrivateDirectory, PrivateFileError

    folder = PrivateDirectory(tmp_path / "tls")
    with pytest.raises(PrivateFileError):
        folder.atomic_write(name, b"synthetic")
    assert list(folder.path.iterdir()) == []


def test_temporary_key_file_is_removed_on_success_and_failure(tmp_path, monkeypatch):
    from src.core.companion.private_files import PrivateDirectory

    folder = PrivateDirectory(tmp_path / "tls")
    with folder.temporary_file(b"synthetic") as path:
        assert path.parent == folder.path
        assert path.read_bytes() == b"synthetic"
    assert not path.exists()
    with pytest.raises(RuntimeError):
        with folder.temporary_file(b"synthetic") as failed:
            raise RuntimeError("가상 로더 실패")
    assert not failed.exists()
    if os.name == "nt":
        def fail_transfer(_handle, _flags):
            raise OSError("가상 핸들 변환 실패")

        monkeypatch.setattr("msvcrt.open_osfhandle", fail_transfer)
        with pytest.raises(OSError, match="가상 핸들 변환 실패"), folder.temporary_file(b"synthetic"):
            pytest.fail("파일이 열리면 안 됨")
        assert list(folder.path.iterdir()) == []


def test_atomic_failure_preserves_old_bytes_and_removes_staging_file(tmp_path):
    from src.core.companion.private_files import PrivateDirectory, PrivateFileError

    folder = PrivateDirectory(tmp_path / "tls")
    folder.atomic_write("identity.json", b"before")

    def fail_replace(_source, _target):
        raise OSError("가상 저장 실패")

    with pytest.raises(PrivateFileError, match="tls_write_failed"):
        folder.atomic_write("identity.json", b"after", replace_file=fail_replace)
    assert folder.read("identity.json") == b"before"
    assert [item.name for item in folder.path.iterdir()] == ["identity.json"]


def test_after_replace_failure_is_reported_as_uncertain(tmp_path):
    from src.core.companion.private_files import PrivateDirectory, PrivateFileError

    folder = PrivateDirectory(tmp_path / "tls")
    folder.atomic_write("identity.json", b"before")

    def fail_after_replace(source, target):
        os.replace(source, target)
        raise OSError("가상 내구 확인 실패")

    with pytest.raises(PrivateFileError, match="tls_storage_uncertain"):
        folder.atomic_write("identity.json", b"after", replace_file=fail_after_replace)


def test_hard_link_file_is_not_accepted(tmp_path):
    from src.core.companion.private_files import PrivateDirectory, PrivateFileError

    folder = PrivateDirectory(tmp_path / "tls")
    folder.atomic_write("identity.json", b"synthetic")
    linked = tmp_path / "linked.json"
    os.link(folder.path / "identity.json", linked)
    with pytest.raises(PrivateFileError, match="tls_storage_unsafe"):
        folder.read("identity.json")


def test_oversize_read_is_rejected(tmp_path):
    from src.core.companion.private_files import PrivateDirectory, PrivateFileError

    folder = PrivateDirectory(tmp_path / "tls")
    folder.atomic_write("identity.json", b"x" * 33)
    with pytest.raises(PrivateFileError, match="tls_storage_invalid"):
        folder.read("identity.json", max_bytes=32)


def test_cleanup_only_removes_recognized_owned_temporary_files(tmp_path):
    from src.core.companion.private_files import PrivateDirectory

    folder = PrivateDirectory(tmp_path / "tls")
    stale = "tls-load-" + "0" * 32 + ".pem"
    folder.atomic_write(stale, b"synthetic")
    folder.atomic_write("keep.pem", b"preserve")
    folder.cleanup_temporary()
    assert not (folder.path / stale).exists()
    assert folder.read("keep.pem") == b"preserve"


@pytest.mark.parametrize("junction", [False, True] if os.name == "nt" else [False])
def test_directory_link_is_rejected_without_touching_target(tmp_path, junction):
    from src.core.companion.private_files import PrivateDirectory, PrivateFileError

    target = PrivateDirectory(tmp_path / "tls")
    target.atomic_write("keep.json", b"preserve")
    link = tmp_path / "link"
    if junction:
        import _winapi

        _winapi.CreateJunction(str(target.path), str(link))
    else:
        try:
            link.symlink_to(target.path, target_is_directory=True)
        except OSError:
            pytest.skip("현재 시험 계정에 심볼릭 링크 생성 권한 없음")
    try:
        if junction:
            from src.core.companion.windows_private_files import reparse_tag

            assert reparse_tag(link) == stat.IO_REPARSE_TAG_MOUNT_POINT
            assert reparse_tag(target.path) == reparse_tag(tmp_path / "missing") == 0
        for path in (link, link / "child"):
            with pytest.raises(PrivateFileError, match="tls_storage_unsafe"):
                PrivateDirectory(path)
        assert not (target.path / "child").exists()
        assert target.read("keep.json") == b"preserve"
    finally:
        link.rmdir() if junction else link.unlink()


@pytest.mark.parametrize(("marked", "tag", "native_tag", "accepted"), [
    ("parent", 0x9000F01A, None, True), ("parent", 0x9000001C, None, True),
    ("parent", 0xA0001234, None, False), ("parent", 0, None, False),
    ("parent", 0, 0x9000001A, True), ("parent", 0, 0xA0000003, False),
    ("tls", 0x9000001A, None, False), ("file", 0x9000001A, None, False),
])
def test_reparse_metadata_is_accepted_only_for_non_link_ancestors(
    tmp_path, monkeypatch, marked, tag, native_tag, accepted
):
    from src.core.companion.private_files import PrivateDirectory, PrivateFileError

    folder = PrivateDirectory(tmp_path / "tls")
    folder.atomic_write("identity.json", b"synthetic")
    marked_path = {"parent": tmp_path, "tls": folder.path, "file": folder.path / "identity.json"}[marked]
    lstat = type(tmp_path).lstat
    if native_tag is not None:
        if os.name != "nt":
            pytest.skip("Windows 원본 태그 조회")
        from src.core.companion import windows_private_files as win

        monkeypatch.setattr(win, "reparse_tag", lambda path: native_tag if path == marked_path else 0)

    def metadata(path):
        info = lstat(path)
        if path == marked_path:
            return SimpleNamespace(st_mode=info.st_mode, st_nlink=info.st_nlink,
                                   st_file_attributes=0x400, st_reparse_tag=tag)
        return info

    monkeypatch.setattr(type(tmp_path), "lstat", metadata)
    if accepted:
        assert PrivateDirectory(folder.path).read("identity.json") == b"synthetic"
    else:
        with pytest.raises(PrivateFileError, match="tls_storage_unsafe"):
            PrivateDirectory(folder.path).read("identity.json")


@pytest.mark.skipif(os.name != "nt", reason="Windows 전용 DACL")
@pytest.mark.parametrize(("directory", "lock", "identity", "accepted"), [
    ("(A;;0x1000a3;;;{user})", None, "(A;;0x110089;;;{user})", True),
    ("(A;OICI;0x1301bf;;;{user})(A;OIIO;FR;;;SY)(A;CI;FR;;;BA)", None, None, True),
    (None, "(A;ID;FR;;;{user})(A;;FW;;;{user})(A;;FR;;;BA)", "(A;;FR;;;{user})", True),
    ("(A;ID;GRGWGX;;;{user})", None, "(A;OI;GRSD;;;{user})", True),
    ("(A;;0x1200a3;;;{user})", None, "(A;;FRFW;;;{user})", False),
    ("(A;;FR;;;{user})(A;OIIO;FA;;;{user})", None, None, False),
    ("(A;;FA;;;{user})(A;OIIO;FR;;;WD)", None, None, False),
    (None, "(A;;FR;;;{user})(A;;FA;;;BA)", None, "admin"),
    (None, "(A;;FA;;;BA)", None, False),
    (None, "(A;;FA;;;SY)", None, False),
    (None, "(D;;FW;;;BA)(A;;FA;;;{user})", None, False),
])
def test_existing_windows_private_permissions(tmp_path, monkeypatch, directory, lock, identity, accepted):
    import ctypes
    import msvcrt

    from src.core.companion import windows_private_files as win
    from src.core.companion.private_files import PrivateDirectory, PrivateFileError

    folder = tmp_path / "tls"
    for name, aces, data in (("", directory, None), ("identity.lock", lock, b"\0"),
                             ("identity.json", identity, b"before")):
        # 임시 시험 객체 생성 시 NTFS에 직접 ACL을 지정하고 이후 재개 경로를 검사한다.
        descriptor = win.P()
        sddl = ("O:{user}D:P" + (aces or "(A;;FA;;;{user})")).format(user=win._current_sid())
        assert win._parse_sd(sddl, 1, ctypes.byref(descriptor), None)
        try:
            attrs = win._SecurityAttributes(ctypes.sizeof(win._SecurityAttributes), descriptor, False)
            if not name:
                assert win._mkdir(str(folder), ctypes.byref(attrs))
                if directory and not accepted and identity is None:
                    break
            else:
                handle = win._create_file(str(folder / name), 0x40000000, 3, ctypes.byref(attrs), 1, 0x80, None)
                assert handle != win.P(-1).value
                with os.fdopen(msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY), "wb") as stream:
                    stream.write(data)
        finally:
            win._free(descriptor)
    if accepted == "admin":
        # 호스트의 관리자 토큰 유무와 별도로, 활성 그룹이 보충하는 권한을 검사한다.
        with monkeypatch.context() as enabled:
            enabled.setattr(
                win, "_token_member", lambda sid: win._sid_string(sid) == "S-1-5-32-544"
            )
            win.verify_private(folder / "identity.lock", directory=False)
        accepted = bool(ctypes.windll.shell32.IsUserAnAdmin())
    with nullcontext() if accepted else pytest.raises(PrivateFileError, match="tls_storage_unsafe"):
        with PrivateDirectory(folder).lease() as reopened:
            assert reopened.read("identity.json") == b"before"
            reopened.atomic_write("identity.json", b"after")
            assert reopened.read("identity.json") == b"after"


def test_two_owners_cannot_use_the_identity_directory_concurrently(tmp_path):
    from src.core.companion.private_files import PrivateDirectory, PrivateFileError

    first = PrivateDirectory(tmp_path / "tls")
    second = PrivateDirectory(first.path)
    with first.lease():
        with pytest.raises(PrivateFileError, match="tls_storage_in_use"):
            with second.lease():
                pytest.fail("동시에 두 보관 소유자가 들어오면 안 됨")
    with second.lease():
        second.atomic_write("identity.json", b"after-release")
