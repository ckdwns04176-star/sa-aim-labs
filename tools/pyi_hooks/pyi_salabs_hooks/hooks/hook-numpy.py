# $PyInstaller-Hook-Priority: 10
"""numpy 훅 확장 — 실행 파일 크기 줄이기 (v2.2.0 C-1 후속).

PyInstaller 기본 훅(`PyInstaller/hooks/hook-numpy.py`)을 **그대로 실행해서** 그 결과
(바이너리·데이터·hiddenimports)를 물려받고, 쓰지 않는 큰 하위 모듈만 뺀다.
기본 훅을 베껴 두면 PyInstaller/numpy 버전이 바뀔 때 DLL 수집이 어긋나므로,
파일을 복사하지 않고 실행해서 가져온다.

빼는 것 (numpy `__init__` 의 지연 import 로만 들어오는 것들 — 앱이 쓰지 않는다):

* ``numpy.random`` — ``_generator``·``mtrand`` 등 약 1MB
* ``numpy.fft`` — ``_pocketfft_umath`` 등
* ``numpy.f2py`` — 빌드 도구 (런타임 불필요)
"""
from __future__ import annotations

import importlib.util
import os

from PyInstaller import PACKAGEPATH

_EXTRA_EXCLUDES = ["numpy.random", "numpy.fft", "numpy.f2py"]

_base = {}
_standard = os.path.join(PACKAGEPATH, "hooks", "hook-numpy.py")
if os.path.isfile(_standard):
    _spec = importlib.util.spec_from_file_location("_salabs_standard_hook_numpy", _standard)
    _module = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_module)  # type: ignore[union-attr]
    for _name in ("datas", "binaries", "hiddenimports", "excludedimports"):
        _value = getattr(_module, _name, None)
        if _value:
            _base[_name] = list(_value)

datas = _base.get("datas", [])
binaries = _base.get("binaries", [])
hiddenimports = [name for name in _base.get("hiddenimports", [])
                 if name != "numpy._core._multiarray_tests"]
excludedimports = [name for name in _base.get("excludedimports", [])
                   if name not in _EXTRA_EXCLUDES] + _EXTRA_EXCLUDES
