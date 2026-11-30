# $PyInstaller-Hook-Priority: 10
"""PIL.Image 훅 재정의 — 실행 파일 크기 줄이기 (v2.2.0 C-1 후속).

기본 훅은 이름에 ``ImagePlugin`` 이 들어간 **모든** 플러그인을 넣는다. 그 탓에
쓰지도 않는 AVIF 코덱(``PIL._avif`` 약 7.5MB) · WebP · EPS · FITS 까지 함께 묶여
실행 파일이 커졌다.

SA Labs 는 F8 스크린샷(JPEG·PNG)만 열고, 없으면 ``Image.init()`` 이 그 플러그인을
조용히 건너뛰므로 아래 다섯 개만 남긴다.
"""
hiddenimports = [
    "PIL.BmpImagePlugin",
    "PIL.GifImagePlugin",
    "PIL.IcoImagePlugin",
    "PIL.JpegImagePlugin",
    "PIL.PngImagePlugin",
]
