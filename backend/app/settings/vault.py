"""One app-owned credential record in the user's OS credential vault.

No secrets are written to app files, passed in process arguments, or logged.
Native failures are reported generically; there is deliberately no plaintext
fallback. Linux development can still use the operator's environment settings.
"""
from __future__ import annotations

import ctypes
import sys
from threading import Lock
from typing import Protocol

# CRED_TYPE_GENERIC permits at most 5 * 512 bytes on supported Windows.
# Reserve headroom and impose the same bounded record on both platforms.
MAX_RECORD = 2400


class VaultUnavailable(RuntimeError):
    """The credential record could not be safely accessed."""


class ModelVault(Protocol):
    def read(self) -> bytes | None: ...
    def write(self, record: bytes) -> None: ...


class UnavailableVault:
    def read(self) -> bytes | None:
        raise VaultUnavailable("OS credential storage is unavailable.")

    def write(self, record: bytes) -> None:
        raise VaultUnavailable("OS credential storage is unavailable.")


class WindowsVault:
    TARGET = "Axon/ModelSettings/v1"

    def _api(self):
        from ctypes import wintypes as w

        class Credential(ctypes.Structure):
            _fields_ = [
                ("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR),
                ("Comment", w.LPWSTR), ("LastWritten", w.FILETIME),
                ("CredentialBlobSize", w.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", w.DWORD), ("AttributeCount", w.DWORD),
                ("Attributes", ctypes.c_void_p), ("TargetAlias", w.LPWSTR),
                ("UserName", w.LPWSTR),
            ]

        # Load only the trusted system DLL (LOAD_LIBRARY_SEARCH_SYSTEM32).
        dll = ctypes.WinDLL("Advapi32.dll", use_last_error=True, winmode=0x800)
        dll.CredReadW.argtypes = [
            w.LPCWSTR, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.POINTER(Credential))
        ]
        dll.CredReadW.restype = w.BOOL
        dll.CredWriteW.argtypes = [ctypes.POINTER(Credential), w.DWORD]
        dll.CredWriteW.restype = w.BOOL
        dll.CredFree.argtypes = [ctypes.c_void_p]
        dll.CredFree.restype = None
        return dll, Credential

    def read(self) -> bytes | None:
        try:
            dll, Credential = self._api()
            pointer = ctypes.POINTER(Credential)()
            # CRED_TYPE_GENERIC = 1; ERROR_NOT_FOUND = 1168.
            if not dll.CredReadW(self.TARGET, 1, 0, ctypes.byref(pointer)):
                if ctypes.get_last_error() == 1168:
                    return None
                raise VaultUnavailable("OS credential storage is unavailable.")
            try:
                value = pointer.contents
                length = value.CredentialBlobSize
                if not 0 < length <= MAX_RECORD or not value.CredentialBlob:
                    raise VaultUnavailable("Stored model settings are unavailable.")
                return ctypes.string_at(value.CredentialBlob, length)
            finally:
                dll.CredFree(pointer)
        except VaultUnavailable:
            raise
        except (OSError, ValueError, AttributeError, TypeError):
            raise VaultUnavailable("OS credential storage is unavailable.") from None

    def write(self, record: bytes) -> None:
        if not 0 < len(record) <= MAX_RECORD:
            raise VaultUnavailable("Model settings exceed storage limits.")
        try:
            dll, Credential = self._api()
            blob = (ctypes.c_ubyte * len(record)).from_buffer_copy(record)
            value = Credential()
            value.Type = 1
            value.TargetName = self.TARGET
            value.CredentialBlobSize = len(record)
            value.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte))
            # CRED_PERSIST_LOCAL_MACHINE persists for this OS user on this
            # machine, across application restarts, without roaming.
            value.Persist = 2
            value.UserName = "Axon Model Settings"
            try:
                if not dll.CredWriteW(ctypes.byref(value), 0):
                    raise VaultUnavailable("OS credential storage is unavailable.")
            finally:
                ctypes.memset(ctypes.addressof(blob), 0, len(record))
        except VaultUnavailable:
            raise
        except (OSError, ValueError, AttributeError, TypeError):
            raise VaultUnavailable("OS credential storage is unavailable.") from None


# The Security.framework interaction preference is process-wide. Native
# credential lookups never display a surprise unlock/authentication prompt;
# restore the previous value before leaving and serialize our own calls.
_KEYCHAIN_LOCK = Lock()


class MacVault:
    SERVICE = b"com.axon.studio.model-settings.v1"
    ACCOUNT = b"model-settings"

    @staticmethod
    def _api():
        # The system login/default keychain is used instead of a custom file
        # or a subprocess (which would expose password data to argv/stdout).
        security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
        core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ref = ctypes.c_void_p
        u32 = ctypes.c_uint32
        status = ctypes.c_int32
        boolean = ctypes.c_ubyte
        p_ref = ctypes.POINTER(ref)
        types = {
            "SecKeychainGetUserInteractionAllowed": ([ctypes.POINTER(boolean)], status),
            "SecKeychainSetUserInteractionAllowed": ([boolean], status),
            "SecKeychainCopyDefault": ([p_ref], status),
            "SecKeychainFindGenericPassword": (
                [ref, u32, ctypes.c_char_p, u32, ctypes.c_char_p,
                 ctypes.POINTER(u32), p_ref, p_ref], status
            ),
            "SecKeychainAddGenericPassword": (
                [ref, u32, ctypes.c_char_p, u32, ctypes.c_char_p, u32, ref, p_ref], status
            ),
            "SecKeychainItemModifyAttributesAndData": ([ref, ref, u32, ref], status),
            "SecKeychainItemFreeContent": ([ref, ref], status),
        }
        for name, (args, result) in types.items():
            function = getattr(security, name)
            function.argtypes = args
            function.restype = result
        core.CFRelease.argtypes = [ref]
        core.CFRelease.restype = None
        return security, core

    def _access(self, data: bytes | None) -> bytes | None:
        # errSecItemNotFound; any other result (including locked keychain or
        # ACL denial after a publisher update) is a fail-closed error.
        not_found = -25300
        with _KEYCHAIN_LOCK:
            try:
                security, core = self._api()
                previous = ctypes.c_ubyte()
                if security.SecKeychainGetUserInteractionAllowed(ctypes.byref(previous)):
                    raise VaultUnavailable("OS credential storage is unavailable.")
                if security.SecKeychainSetUserInteractionAllowed(0):
                    raise VaultUnavailable("OS credential storage is unavailable.")
                keychain = ctypes.c_void_p()
                item = ctypes.c_void_p()
                content = ctypes.c_void_p()
                length = ctypes.c_uint32()
                try:
                    if security.SecKeychainCopyDefault(ctypes.byref(keychain)) or not keychain.value:
                        raise VaultUnavailable("OS credential storage is unavailable.")
                    arguments = (keychain, len(self.SERVICE), self.SERVICE,
                                 len(self.ACCOUNT), self.ACCOUNT)
                    if data is None:
                        code = security.SecKeychainFindGenericPassword(
                            *arguments, ctypes.byref(length), ctypes.byref(content), None)
                        if code == not_found:
                            return None
                        if code or not content.value or not 0 < length.value <= MAX_RECORD:
                            raise VaultUnavailable("Stored model settings are unavailable.")
                        return ctypes.string_at(content, length.value)
                    code = security.SecKeychainFindGenericPassword(
                        *arguments, None, None, ctypes.byref(item))
                    blob = ctypes.create_string_buffer(data, len(data))
                    try:
                        if code == not_found:
                            result = security.SecKeychainAddGenericPassword(
                                *arguments, len(data), blob, None)
                        elif not code and item.value:
                            result = security.SecKeychainItemModifyAttributesAndData(
                                item, None, len(data), blob)
                        else:
                            raise VaultUnavailable("OS credential storage is unavailable.")
                        if result:
                            raise VaultUnavailable("OS credential storage is unavailable.")
                        return None
                    finally:
                        ctypes.memset(ctypes.addressof(blob), 0, len(data))
                finally:
                    if content.value:
                        security.SecKeychainItemFreeContent(None, content)
                    if item.value:
                        core.CFRelease(item)
                    if keychain.value:
                        core.CFRelease(keychain)
                    security.SecKeychainSetUserInteractionAllowed(previous.value)
            except VaultUnavailable:
                raise
            except (OSError, ValueError, AttributeError, TypeError):
                raise VaultUnavailable("OS credential storage is unavailable.") from None

    def read(self) -> bytes | None:
        return self._access(None)

    def write(self, record: bytes) -> None:
        if not 0 < len(record) <= MAX_RECORD:
            raise VaultUnavailable("Model settings exceed storage limits.")
        self._access(record)


def native_vault() -> ModelVault:
    if sys.platform == "win32":
        return WindowsVault()
    if sys.platform == "darwin":
        return MacVault()
    return UnavailableVault()
