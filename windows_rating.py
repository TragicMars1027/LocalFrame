"""Read/write Windows Explorer's native ``System.Rating`` photo property.

Explorer stores ``System.Rating`` as a 0-99 value (1, 25, 50, 75, 99 for
1-5 stars).  JPEG and TIFF are the writable containers supported by the
Windows photo property handler; other formats are kept in the LocalFrame
catalog only.
"""
from __future__ import annotations

import ctypes
import os
import uuid
from pathlib import Path

RATING_VALUES = {0: 0, 1: 1, 2: 25, 3: 50, 4: 75, 5: 99}
WINDOWS_RATING_EXTENSIONS = frozenset({".jpg", ".jpeg", ".jpe", ".jfif", ".tif", ".tiff"})

_RPC_E_CHANGED_MODE = 0x80010106
_COINIT_APARTMENTTHREADED = 0x2
_GPS_READWRITE = 0x2
_VT_EMPTY = 0
_VT_UI4 = 19
_IID_IPropertyStore = "886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"


class WindowsRatingError(OSError):
    """The Windows property store rejected a rating operation."""


class WindowsRatingUnsupported(WindowsRatingError):
    """The file format or platform cannot store Windows System.Rating."""


def stars_to_property_value(stars: int) -> int:
    if stars not in RATING_VALUES:
        raise ValueError("星级必须为 0–5")
    return RATING_VALUES[stars]


def property_value_to_stars(value: int) -> int:
    value = max(0, min(99, int(value or 0)))
    if value <= 0:
        return 0
    if value <= 12:
        return 1
    if value <= 37:
        return 2
    if value <= 62:
        return 3
    if value <= 87:
        return 4
    return 5


def supports_windows_rating(path: str | Path) -> bool:
    return Path(path).suffix.casefold() in WINDOWS_RATING_EXTENSIONS


def _hr_text(hr: int) -> str:
    return f"0x{hr & 0xFFFFFFFF:08X}"


def _api():
    global _API
    try:
        api = _API
    except NameError:
        api = None
    if api is None:
        api = _RatingComAPI()
        _API = api
    return api


_RatingComAPI = None


if os.name == "nt":
    from ctypes import wintypes

    _HRESULT = ctypes.c_long

    class _GUID(ctypes.Structure):
        _fields_ = [("data", ctypes.c_ubyte * 16)]

        @classmethod
        def parse(cls, text: str):
            return cls.from_buffer_copy(uuid.UUID(text).bytes_le)

    class _PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", _GUID), ("pid", wintypes.DWORD)]

    class _PropVariantValue(ctypes.Union):
        _fields_ = [("uiVal", wintypes.DWORD), ("padding", ctypes.c_ubyte * 16)]

    class _PROPVARIANT(ctypes.Structure):
        _anonymous_ = ("value",)
        _fields_ = [
            ("vt", ctypes.c_ushort),
            ("r1", ctypes.c_ushort),
            ("r2", ctypes.c_ushort),
            ("r3", ctypes.c_ushort),
            ("value", _PropVariantValue),
        ]

    class _RatingComAPI:
        def __init__(self):
            self.ole32 = ctypes.WinDLL("ole32")
            self.shell32 = ctypes.WinDLL("shell32")
            self.propsys = ctypes.WinDLL("propsys")
            self.ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
            self.ole32.CoInitializeEx.restype = _HRESULT
            self.ole32.CoUninitialize.argtypes = []
            self.ole32.PropVariantClear.argtypes = [ctypes.POINTER(_PROPVARIANT)]
            self.ole32.PropVariantClear.restype = _HRESULT
            self.propsys.PSGetPropertyKeyFromName.argtypes = [
                wintypes.LPCWSTR,
                ctypes.POINTER(_PROPERTYKEY),
            ]
            self.propsys.PSGetPropertyKeyFromName.restype = _HRESULT
            self.shell32.SHGetPropertyStoreFromParsingName.argtypes = [
                wintypes.LPCWSTR,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(_GUID),
                ctypes.POINTER(ctypes.c_void_p),
            ]
            self.shell32.SHGetPropertyStoreFromParsingName.restype = _HRESULT
            self.iid = _GUID.parse(_IID_IPropertyStore)

        @staticmethod
        def _invoke(ptr, slot, restype, *argtypes):
            vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
            table = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))
            function = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
            return function(table[slot])

        def _enter_com(self) -> bool:
            hr = self.ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
            if (hr & 0xFFFFFFFF) == _RPC_E_CHANGED_MODE:
                return False
            if hr < 0:
                raise WindowsRatingError(f"COM 初始化失败：{_hr_text(hr)}")
            return True

        def _leave_com(self, owned: bool) -> None:
            if owned:
                self.ole32.CoUninitialize()

        def _key(self):
            key = _PROPERTYKEY()
            hr = self.propsys.PSGetPropertyKeyFromName("System.Rating", ctypes.byref(key))
            if hr < 0:
                raise WindowsRatingError(f"无法读取 System.Rating 属性键：{_hr_text(hr)}")
            return key

        def _open_store(self, path: Path, readwrite: bool):
            store = ctypes.c_void_p()
            flags = _GPS_READWRITE if readwrite else 0
            hr = self.shell32.SHGetPropertyStoreFromParsingName(
                str(path), None, flags, ctypes.byref(self.iid), ctypes.byref(store)
            )
            if hr < 0:
                if flags & _GPS_READWRITE:
                    raise WindowsRatingError(f"无法打开系统评分属性：{_hr_text(hr)}")
                raise WindowsRatingError(f"无法读取系统评分属性：{_hr_text(hr)}")
            return store

        def _release(self, store) -> None:
            try:
                release = self._invoke(store, 2, ctypes.c_ulong)
                release(store)
            except Exception:
                pass

        def _get_value(self, store, key):
            pv = _PROPVARIANT()
            get_value = self._invoke(
                store, 5, _HRESULT, ctypes.POINTER(_PROPERTYKEY), ctypes.POINTER(_PROPVARIANT)
            )
            hr = get_value(store, ctypes.byref(key), ctypes.byref(pv))
            if hr < 0:
                raise WindowsRatingError(f"读取系统评分失败：{_hr_text(hr)}")
            try:
                if pv.vt == _VT_EMPTY:
                    return None
                if pv.vt == _VT_UI4:
                    return int(pv.uiVal)
                return int(pv.uiVal)
            finally:
                self.ole32.PropVariantClear(ctypes.byref(pv))

        def read(self, path: Path) -> int:
            owned = self._enter_com()
            try:
                key = self._key()
                store = self._open_store(path, False)
                try:
                    raw = self._get_value(store, key)
                finally:
                    self._release(store)
                return property_value_to_stars(raw or 0)
            finally:
                self._leave_com(owned)

        def write(self, path: Path, stars: int) -> bool:
            target = stars_to_property_value(stars)
            owned = self._enter_com()
            try:
                key = self._key()
                store = self._open_store(path, True)
                try:
                    current = self._get_value(store, key)
                    if (current or 0) == target:
                        return False
                    pv = _PROPVARIANT()
                    pv.vt = _VT_UI4
                    pv.uiVal = target
                    set_value = self._invoke(
                        store,
                        6,
                        _HRESULT,
                        ctypes.POINTER(_PROPERTYKEY),
                        ctypes.POINTER(_PROPVARIANT),
                    )
                    hr = set_value(store, ctypes.byref(key), ctypes.byref(pv))
                    if hr < 0:
                        raise WindowsRatingError(f"系统评分写入被拒绝：{_hr_text(hr)}")
                    commit = self._invoke(store, 7, _HRESULT)
                    hr = commit(store)
                    if hr < 0:
                        raise WindowsRatingError(f"系统评分保存失败：{_hr_text(hr)}")
                    return True
                finally:
                    self._release(store)
            finally:
                self._leave_com(owned)

else:

    class _RatingComAPI:
        def __init__(self):
            raise WindowsRatingUnsupported("Windows 系统评分仅在 Windows 上可用")


def read_windows_rating(path: str | Path) -> int:
    path = Path(path)
    if not supports_windows_rating(path):
        raise WindowsRatingUnsupported("该格式不支持 Windows 系统评分")
    if not path.is_file():
        raise WindowsRatingError("文件不存在")
    return _api().read(path)


def write_windows_rating(path: str | Path, stars: int) -> bool:
    """Write Explorer's System.Rating; return True when the file was updated."""
    stars_to_property_value(stars)
    path = Path(path)
    if not supports_windows_rating(path):
        raise WindowsRatingUnsupported("该格式不支持 Windows 系统评分")
    if not path.is_file():
        raise WindowsRatingError("文件不存在")
    return _api().write(path, stars)
