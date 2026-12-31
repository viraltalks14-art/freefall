"""Windows replacement for the Unix owner/mode check on a CLI we will run.

A path is trusted when its owner is this user, Administrators, SYSTEM or
TrustedInstaller, and no allow entry gives anyone else a way to change it.
The file (or folder) and, for a file, its folder must not be writable by
anyone else. Every folder above must not let anyone else delete, rename or
take over what is in it. Reparse points (junctions, symlinks) and network
paths are refused. Anything unreadable or unrecognised is untrusted.
"""

import os
import re

_TRUSTED = {
    "BA",
    "S-1-5-32-544",  # Administrators
    "SY",
    "S-1-5-18",  # SYSTEM
    "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",  # TrustedInstaller
}
_OWNER_ALIASES = {"CO", "OW", "S-1-3-0", "S-1-3-4"}  # stand for the (already checked) owner
_RIGHTS = {
    "GA": 0x10000000, "GW": 0x40000000, "GR": 0x80000000, "GX": 0x20000000,
    "FA": 0x1F01FF, "FW": 0x120116, "FR": 0x120089, "FX": 0x1200A0,
    "RC": 0x20000, "SD": 0x10000, "WD": 0x40000, "WO": 0x80000,
    "CC": 0x1, "DC": 0x2, "LC": 0x4, "SW": 0x8, "RP": 0x10, "WP": 0x20, "DT": 0x40, "LO": 0x80, "CR": 0x100,
}  # fmt: skip
# write data, append, delete child, delete, change DACL, change owner, generic all/write
_DANGEROUS = 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x10000000 | 0x40000000


# An ancestor may let others add new entries (C:\ does); it must not let them
# delete or replace one, or change the folder's own permissions.
_ANCESTOR_DANGEROUS = 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x10000000
_REPARSE_POINT = 0x400


def _mask(rights: str) -> int | None:
    if rights.startswith("0x"):
        try:
            return int(rights, 16)
        except ValueError:
            return None
    mask = 0
    for i in range(0, len(rights), 2):
        bit = _RIGHTS.get(rights[i : i + 2])
        if bit is None:
            return None
        mask |= bit
    return mask


def sddl_trusted(sddl: str, user_sid: str, dangerous: int = _DANGEROUS) -> bool:
    trusted = _TRUSTED | {user_sid}
    if user_sid.endswith("-500"):
        trusted.add("LA")
    m = re.fullmatch(r"O:(.+?)D:([A-Z_]*)((?:\([^()]*\))*)(?:S:.*)?", sddl)
    if not m or m[1] not in trusted or "NO_ACCESS_CONTROL" in m[2]:
        return False
    for ace in re.findall(r"\(([^()]*)\)", m[3]):
        parts = ace.split(";")
        if len(parts) != 6:
            return False
        kind, flags, rights, _, _, sid = parts
        if kind in ("D", "OD") or "IO" in flags:
            continue
        if kind not in ("A", "OA"):
            return False
        mask = _mask(rights)
        if mask is None or (mask & dangerous and sid not in trusted | _OWNER_ALIASES):
            return False
    return True


def _current_user_sid(ctypes, wintypes, advapi32, kernel32) -> str | None:
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x8, ctypes.byref(token)):  # TOKEN_QUERY
        return None
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            return None
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p(sid), ctypes.byref(text)):
            return None
        value = text.value
        kernel32.LocalFree(text)
        return value
    finally:
        kernel32.CloseHandle(token)


def path_trusted(path: str) -> bool:
    """Windows only: `path` and the whole chain of folders above it."""
    full = os.path.abspath(path)
    if full.startswith("\\\\"):  # network or device path
        return False
    chain = [full]
    while (parent := os.path.dirname(chain[-1])) != chain[-1]:
        chain.append(parent)
    strict = 1 if os.path.isdir(full) else 2  # a file's own folder is strict too (DLL planting)
    try:
        for i, item in enumerate(chain):
            if os.lstat(item).st_file_attributes & _REPARSE_POINT:
                return False
            if not _entry_trusted(item, _DANGEROUS if i < strict else _ANCESTOR_DANGEROUS):
                return False
    except OSError:
        return False
    return True


def _entry_trusted(path: str, dangerous: int) -> bool:
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ptr = ctypes.POINTER(ctypes.c_void_p)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]  # fmt: skip
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ptr, ptr, ptr, ptr, ptr]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p,
    ]  # fmt: skip

    user = _current_user_sid(ctypes, wintypes, advapi32, kernel32)
    if not user:
        return False
    info = 0x1 | 0x4  # owner, DACL
    descriptor = ctypes.c_void_p()
    if advapi32.GetNamedSecurityInfoW(str(path), 1, info, None, None, None, None, ctypes.byref(descriptor)):
        return False
    try:
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            descriptor, 1, info, ctypes.byref(text), None
        ):
            return False
        value = text.value
        kernel32.LocalFree(text)
        return sddl_trusted(value, user, dangerous)
    finally:
        kernel32.LocalFree(descriptor)
