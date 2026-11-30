"""SA Labs PyInstaller 훅 패키지.

`pyinstaller40` 진입점(`hook-dirs`)으로 `hooks/` 디렉터리를 PyInstaller 에 알려 준다.
빌드 명령(`pyinstaller ... main.py`)을 바꿀 수 없어, 훅을 패키지로 등록해 끼워 넣는다.
"""
from __future__ import annotations

import os


def get_hook_dirs() -> list[str]:
    """PyInstaller 가 찾는 훅 디렉터리 (이 패키지 안 `hooks/`)."""
    return [os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks")]
