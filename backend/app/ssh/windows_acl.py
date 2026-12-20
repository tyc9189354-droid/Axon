"""Handle-based Win32 DACL validation for Axon's private SSH files.

No PowerShell, external process, or ACL cache. Open the actual object with
OPEN_REPARSE_POINT; reject reparse points and linked files before any change.
Only a newly-created object may be initialized by the caller.
"""
from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import stat


class ACLFailure(OSError):
    pass


def private_acl(paths: list[Path], *, initialize_directory: bool = False,
                initialize_files: bool = False) -> None:
    if initialize_directory and initialize_files:
        raise ACLFailure("Invalid ACL operation")
    # Import and bind only on Windows, never use caller-supplied DLL paths.
    k = c.WinDLL("kernel32", use_last_error=True)
    a = c.WinDLL("advapi32", use_last_error=True)
    P = c.c_void_p
    PP = c.POINTER(P)
    D = w.DWORD
    PD = c.POINTER(D)
    B = w.BOOL
    H = w.HANDLE

    def bind(lib, name, result, *args):
        f = getattr(lib, name)
        f.restype, f.argtypes = result, args
        return f

    current_process = bind(k, "GetCurrentProcess", H)
    close = bind(k, "CloseHandle", B, H)
    local_free = bind(k, "LocalFree", H, H)
    open_token = bind(a, "OpenProcessToken", B, H, D, c.POINTER(H))
    token_info = bind(a, "GetTokenInformation", B, H, D, P, D, PD)
    create_file = bind(k, "CreateFileW", H, w.LPCWSTR, D, D, P, D, D, H)
    get_info = bind(a, "GetSecurityInfo", D, H, D, D, PP, PP, PP, PP, PP)
    set_info = bind(a, "SetSecurityInfo", D, H, D, D, P, P, P, P)
    equal_sid = bind(a, "EqualSid", B, P, P)
    valid_sid = bind(a, "IsValidSid", B, P)
    sid_length = bind(a, "GetLengthSid", D, P)
    init_acl = bind(a, "InitializeAcl", B, P, D, D)
    add_ace = bind(a, "AddAccessAllowedAceEx", B, P, D, D, D, P)
    get_ace = bind(a, "GetAce", B, P, D, PP)
    valid_acl = bind(a, "IsValidAcl", B, P)
    sd_control = bind(a, "GetSecurityDescriptorControl", B, P, c.POINTER(w.WORD), PD)

    class FileInfo(c.Structure):
        _fields_ = [("attributes", D), ("created", w.FILETIME),
                    ("accessed", w.FILETIME), ("written", w.FILETIME),
                    ("volume", D), ("size_high", D), ("size_low", D),
                    ("links", D), ("index_high", D), ("index_low", D)]

    file_info = bind(k, "GetFileInformationByHandle", B, H, c.POINTER(FileInfo))

    class ACLHeader(c.Structure):
        _fields_ = [("revision", w.BYTE), ("sbz1", w.BYTE),
                    ("size", w.WORD), ("count", w.WORD), ("sbz2", w.WORD)]

    class ACEHeader(c.Structure):
        _fields_ = [("type", w.BYTE), ("flags", w.BYTE), ("size", w.WORD)]

    def require(ok):
        if not ok:
            raise ACLFailure("Win32 security operation failed")

    token = H()
    require(open_token(current_process(), 0x0008, c.byref(token)))  # TOKEN_QUERY
    try:
        needed = D()
        token_info(token, 1, None, 0, c.byref(needed))  # TokenUser
        require(0 < needed.value <= 65536)
        user = c.create_string_buffer(needed.value)
        require(token_info(token, 1, user, needed, c.byref(needed)))
        sid = c.cast(user, c.POINTER(P))[0]  # TOKEN_USER.User.Sid
        require(sid and valid_sid(sid))
        slen = sid_length(sid)
        require(8 <= slen <= 68)

        initializing = initialize_directory or initialize_files
        base_info = 0x1 | 0x4  # OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
        for path in paths:
            access = 0x00020000  # READ_CONTROL
            if initializing:
                access |= 0x00040000 | 0x00080000  # WRITE_DAC | WRITE_OWNER
            # Share read/write/delete without following a final reparse point.
            handle = create_file(str(path), access, 7, None, 3, 0x02200000, None)
            require(handle and handle != c.c_void_p(-1).value)
            try:
                fi = FileInfo()
                require(file_info(handle, c.byref(fi)))
                directory = bool(fi.attributes & stat.FILE_ATTRIBUTE_DIRECTORY)
                require(not fi.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
                require(directory or fi.links == 1)
                if initializing:
                    require(directory == initialize_directory)
                    # ACL header + ACCESS_ALLOWED_ACE fixed fields + exact SID.
                    acl_size = c.sizeof(ACLHeader) + 8 + slen
                    acl = c.create_string_buffer(acl_size)
                    require(init_acl(acl, acl_size, 2))
                    flags = 0x03 if directory else 0  # OBJECT/CONTAINER_INHERIT
                    require(add_ace(acl, 2, flags, 0x001F01FF, sid))  # FILE_ALL_ACCESS
                    require(set_info(handle, 1, base_info | 0x80000000,
                                     sid, None, acl, None) == 0)
                owner, dacl, descriptor = P(), P(), P()
                try:
                    require(get_info(handle, 1, base_info, c.byref(owner), None,
                                     c.byref(dacl), None, c.byref(descriptor)) == 0)
                    require(owner and dacl and valid_sid(owner) and equal_sid(owner, sid))
                    require(valid_acl(dacl))
                    count = ACLHeader.from_address(dacl.value).count
                    require(0 < count <= 1024)
                    control, revision = w.WORD(), D()
                    require(sd_control(descriptor, c.byref(control), c.byref(revision)))
                    if initializing:
                        require(control.value & 0x1000)  # SE_DACL_PROTECTED
                    for i in range(count):
                        ace = P()
                        require(get_ace(dacl, i, c.byref(ace)))
                        header = ACEHeader.from_address(ace.value)
                        # Only ordinary ACCESS_ALLOWED_ACE entries, for this SID.
                        require(header.type == 0 and header.size >= 16)
                        ace_sid = P(ace.value + 8)
                        require(valid_sid(ace_sid) and sid_length(ace_sid) <= header.size - 8
                                and equal_sid(ace_sid, sid))
                finally:
                    if descriptor:
                        local_free(descriptor)
            finally:
                close(handle)
    finally:
        close(token)
