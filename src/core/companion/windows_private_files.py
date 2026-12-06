"""Windows 키 저장소를 생성하고 소유자와 보호 DACL을 검증한다."""

from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
import msvcrt
import os
import stat


_advapi = C.WinDLL("advapi32", use_last_error=True)
_kernel = C.WinDLL("kernel32", use_last_error=True)
P = C.c_void_p
PP = C.POINTER(P)
_FILE_GENERIC_READ = 0x120089
_FILE_GENERIC_WRITE = 0x120116
_DELETE = 0x10000
_FILE_DELETE_CHILD = 0x40


def _function(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype, function.argtypes = result, list(arguments)
    return function


_free = _function(_kernel, "LocalFree", P, P)
_close = _function(_kernel, "CloseHandle", W.BOOL, W.HANDLE)
_find_first = _function(
    _kernel, "FindFirstFileW", W.HANDLE, W.LPCWSTR, C.POINTER(W.WIN32_FIND_DATAW)
)
_find_close = _function(_kernel, "FindClose", W.BOOL, W.HANDLE)
_process = _function(_kernel, "GetCurrentProcess", W.HANDLE)
_open_token = _function(
    _advapi, "OpenProcessToken", W.BOOL, W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)
)
_check_membership = _function(
    _advapi, "CheckTokenMembership", W.BOOL, W.HANDLE, P, C.POINTER(W.BOOL)
)
_token_info = _function(
    _advapi,
    "GetTokenInformation",
    W.BOOL,
    W.HANDLE,
    C.c_int,
    P,
    W.DWORD,
    C.POINTER(W.DWORD),
)
_sid_text = _function(_advapi, "ConvertSidToStringSidW", W.BOOL, P, C.POINTER(W.LPWSTR))
_parse_sd = _function(
    _advapi,
    "ConvertStringSecurityDescriptorToSecurityDescriptorW",
    W.BOOL,
    W.LPCWSTR,
    W.DWORD,
    PP,
    C.POINTER(W.DWORD),
)
_get_info = _function(
    _advapi,
    "GetNamedSecurityInfoW",
    W.DWORD,
    W.LPCWSTR,
    C.c_int,
    W.DWORD,
    PP,
    PP,
    PP,
    PP,
    PP,
)
_get_control = _function(
    _advapi,
    "GetSecurityDescriptorControl",
    W.BOOL,
    P,
    C.POINTER(W.WORD),
    C.POINTER(W.DWORD),
)
_acl_info = _function(_advapi, "GetAclInformation", W.BOOL, P, P, W.DWORD, C.c_int)
_get_ace = _function(_advapi, "GetAce", W.BOOL, P, W.DWORD, PP)


class _SecurityAttributes(C.Structure):
    _fields_ = [("length", W.DWORD), ("descriptor", P), ("inherit", W.BOOL)]


class _AclSize(C.Structure):
    _fields_ = [("count", W.DWORD), ("used", W.DWORD), ("free", W.DWORD)]


_mkdir = _function(
    _kernel, "CreateDirectoryW", W.BOOL, W.LPCWSTR, C.POINTER(_SecurityAttributes)
)
_create_file = _function(
    _kernel, "CreateFileW", W.HANDLE, W.LPCWSTR, W.DWORD, W.DWORD,
    C.POINTER(_SecurityAttributes), W.DWORD, W.DWORD, W.HANDLE
)


def _require(success):
    if not success:
        raise OSError("private_security_unavailable")


def reparse_tag(path):
    """lstat이 태그를 잃은 경로 하나의 원래 항목을 조회한다. 확인 불가 시 0을 반환한다."""
    data = W.WIN32_FIND_DATAW()
    handle = _find_first(str(path), C.byref(data))
    if handle == P(-1).value:
        return 0
    try:
        return data.dwReserved0 if data.dwFileAttributes & stat.FILE_ATTRIBUTE_REPARSE_POINT else 0
    finally:
        _find_close(handle)


def _token_member(sid):
    enabled = W.BOOL()
    _require(_check_membership(None, sid, C.byref(enabled)))
    return bool(enabled.value)


def _sid_string(sid):
    text = W.LPWSTR()
    _require(_sid_text(sid, C.byref(text)))
    try:
        return text.value
    finally:
        _free(C.cast(text, P))


def _current_sid():
    token = W.HANDLE()
    _require(_open_token(_process(), 0x8, C.byref(token)))
    try:
        size = W.DWORD()
        _token_info(token, 1, None, 0, C.byref(size))
        if not 0 < size.value <= 65536:
            raise OSError("private_security_unavailable")
        buffer = C.create_string_buffer(size.value)
        _require(_token_info(token, 1, buffer, size, C.byref(size)))
        return _sid_string(P.from_buffer(buffer))
    finally:
        _close(token)


@contextmanager
def _security_attributes(directory):
    sid = _current_sid()
    flags = "OICI" if directory else ""
    descriptor = P()
    text = f"O:{sid}D:P(A;{flags};FA;;;{sid})(A;{flags};FA;;;SY)"
    _require(_parse_sd(text, 1, C.byref(descriptor), None))
    try:
        attributes = _SecurityAttributes(C.sizeof(_SecurityAttributes), descriptor, False)
        yield C.byref(attributes)
    finally:
        _free(descriptor)


def create_directory(path):
    with _security_attributes(True) as attributes:
        if not _mkdir(str(path), attributes) and C.get_last_error() != 183:
            raise OSError("private_security_unavailable")


def create_file(path):
    """부모의 상속 설정에 관계없이 생성 순간부터 보호된 새 파일만 연다."""
    with _security_attributes(False) as attributes:
        # GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, CREATE_NEW
        handle = _create_file(str(path), 0x40000000, 3, attributes, 1, 0x80, None)
        if handle == P(-1).value:
            raise C.WinError(C.get_last_error())
    try:
        return msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
    except BaseException:
        _close(handle)
        path.unlink(missing_ok=True)
        raise


def _owner_access(path):
    owner, dacl, descriptor = P(), P(), P()
    _require(
        _get_info(
            str(path),
            1,
            0x5,
            C.byref(owner),
            None,
            C.byref(dacl),
            None,
            C.byref(descriptor),
        )
        == 0
    )
    try:
        sid = _current_sid()
        control, revision, size = W.WORD(), W.DWORD(), _AclSize()
        _require(_get_control(descriptor, C.byref(control), C.byref(revision)))
        if not dacl.value or not control.value & 0x1000 or _sid_string(owner) != sid:
            raise PermissionError("private_security_invalid")
        _require(_acl_info(dacl, C.byref(size), C.sizeof(size), 2))
        trusted = {sid, "S-1-5-18", "S-1-5-32-544"}
        # OWNER RIGHTS ACE를 허용하지 않으므로 소유자에게는 READ_CONTROL이 보장된다.
        owner_access = 0x20000
        owner_present = False
        for index in range(size.count):
            ace = P()
            _require(_get_ace(dacl, index, C.byref(ace)))
            header = C.string_at(ace, 8)
            mask = int.from_bytes(header[4:8], "little")
            flags = header[1]
            if (
                header[0] != 0
                or flags & ~0x1F
                or (flags & 0x0C and not flags & 0x03)
            ):
                raise PermissionError("private_security_invalid")
            trustee_sid = P(ace.value + 8)
            trustee = _sid_string(trustee_sid)
            if trustee not in trusted:
                raise PermissionError("private_security_invalid")
            if flags & 0x08:  # 상속 전용 ACE는 현재 객체에 적용되지 않는다.
                continue
            if trustee == sid:
                owner_present = True
            elif not _token_member(trustee_sid):
                continue
            owner_access |= mask
        if not owner_present:
            raise PermissionError("private_security_invalid")
        return owner_access
    finally:
        _free(descriptor)


def verify_private(path, *, directory):
    access = _owner_access(path)
    if directory:
        # 목록 조회·파일 생성·통과·속성 조회·권한 읽기·동기화
        required = 0x1200A3
    elif path.name.lower() == "identity.lock":
        required = _FILE_GENERIC_READ | _FILE_GENERIC_WRITE
    else:
        # 신원과 임시 파일은 읽고 교체·정리한다. Windows는 부모의 자식 삭제권도 인정한다.
        required = _FILE_GENERIC_READ
        if not access & _DELETE and not _owner_access(path.parent) & _FILE_DELETE_CHILD:
            raise PermissionError("private_security_invalid")
    if access & required != required:
        raise PermissionError("private_security_invalid")
