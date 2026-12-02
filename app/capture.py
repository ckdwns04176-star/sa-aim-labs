"""스크린샷 파일 OCR (Windows 전용 · 표준 라이브러리만).

v2.1.1 — 인게임 오버레이를 걷어 내고 **`F8` 스크린샷 파일**을 읽는다.
            여러 영역을 **한 번의 PowerShell**(raw·contrast·mask)로 읽는 `ocr_crops_batch` 추가.
서든어택은 `F8` 을 누르면 `내 문서\\SuddenAttack\\ScreenShot` 에 JPG 를 남기므로,
앱은 화면을 직접 캡처(CopyFromScreen)하지 않고 **파일 한 장**만 열어 OCR 한다.
덕분에 DPI·해상도 배율·게임 창 위치와 무관하고, 게임 화면을 건드리지 않는다.

* DLL 인젝션·후킹 없이 Windows 10/11 내장 OCR(`Windows.Media.Ocr`)을 쓴다.
* v2.2.6 — PowerShell 스크립트를 **%TEMP% 의 고유 이름 `.ps1`(UTF-8 BOM)** 로 떨어뜨려
  `-File` 로 실행하고 끝나면 지운다.  `-EncodedCommand` 는 UTF-16LE base64 라 스크립트
  1자당 2.67자로 불어나 **10칸 배치가 3만 1천 자**(Windows 한계 32,767자)까지 갔다.
  `.ps1` 을 못 쓰는 PC(권한·백신)에서는 예전처럼 `-EncodedCommand` 로, 그것도
  30,000자를 넘으면 실행하지 않고 이유를 알려 준다.
* v2.2.6 — C# 헬퍼(`SaFast`)는 **처음 한 번만** `Add-Type -OutputAssembly` 로 앱 데이터
  폴더에 DLL(이름에 소스 해시)로 컴파일하고, 다음부터는 `Add-Type -Path` 로 바로
  로드한다.  DLL 을 못 남기면 예전처럼 메모리에서 컴파일한다.
* PyInstaller onefile 빌드에서도 따로 챙길 리소스가 없다(스크립트는 실행 때 만든다).
* 줄 좌표(`OcrLine.Words` 의 `BoundingRect`)를 함께 돌려주므로, 대기실 5칸처럼
  가로로 늘어선 줄과 10인 화면처럼 위·아래 두 줄을 **위치로** 나눌 수 있다.
* 작은 한글은 `HighQualityBicubic` 이 획을 뭉개므로 `NearestNeighbor` 정수배
  확대(기본 2배)를 쓴다.

반환은 모두 dict.  실패하면 ``{"ok": False, "message": ...}`` 를 준다.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any, Sequence

from . import paths

CREATE_NO_WINDOW = 0x08000000
PS_TIMEOUT = 25.0
# CreateProcess 명령줄 한계는 32,767자다. `-EncodedCommand` 폴백은 이 길이 미만일 때만 쓴다.
PS_ENCODED_LIMIT = 30000
# 실행 정책이 `.ps1` 을 막은 PC용 재시도 한계 — v2.2.5 가 실제로 돌던 크기(10칸 31,184자)를
# 살리되 Windows 한계(32,767자) 아래로 둔다.
PS_ENCODED_RETRY = 32000

IMAGE_EXTS = (".jpg", ".jpeg", ".bmp", ".png")

# ---------------------------------------------------------------- C# 고속 헬퍼
# PowerShell 의 GetPixel/SetPixel 2중 루프는 몇 초씩 걸린다.
# LockBits 로 한 번에 읽고 쓰는 헬퍼를 같은 프로세스 안에서 컴파일해 쓴다.
_CS_HELPER = r"""
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;

public static class SaFast {
    public static Bitmap ToArgb(Bitmap src) {
        Bitmap dst = new Bitmap(src.Width, src.Height, PixelFormat.Format32bppArgb);
        using (Graphics g = Graphics.FromImage(dst)) {
            g.CompositingMode = CompositingMode.SourceCopy;
            g.InterpolationMode = InterpolationMode.NearestNeighbor;
            g.PixelOffsetMode = PixelOffsetMode.Half;
            g.DrawImage(src, new Rectangle(0, 0, src.Width, src.Height),
                        new Rectangle(0, 0, src.Width, src.Height), GraphicsUnit.Pixel);
        }
        return dst;
    }

    public static Bitmap Crop(Bitmap src, int x, int y, int w, int h) {
        if (w < 1) w = 1;
        if (h < 1) h = 1;
        Bitmap dst = new Bitmap(w, h, PixelFormat.Format32bppArgb);
        using (Graphics g = Graphics.FromImage(dst)) {
            g.PixelOffsetMode = PixelOffsetMode.Half;
            g.DrawImage(src, new Rectangle(0, 0, w, h), new Rectangle(x, y, w, h), GraphicsUnit.Pixel);
        }
        return dst;
    }

    public static Bitmap Scale(Bitmap src, int factor) {
        if (factor < 1) factor = 1;
        int w = src.Width * factor;
        int h = src.Height * factor;
        Bitmap dst = new Bitmap(w, h, PixelFormat.Format32bppArgb);
        using (Graphics g = Graphics.FromImage(dst)) {
            g.InterpolationMode = InterpolationMode.NearestNeighbor;
            g.PixelOffsetMode = PixelOffsetMode.Half;
            g.SmoothingMode = SmoothingMode.None;
            g.DrawImage(src, new Rectangle(0, 0, w, h),
                        new Rectangle(0, 0, src.Width, src.Height), GraphicsUnit.Pixel);
        }
        return dst;
    }

    private static byte[] Load(Bitmap src, out int w, out int h) {
        w = src.Width;
        h = src.Height;
        byte[] buf = new byte[w * h * 4];
        BitmapData sd = src.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadOnly,
                                     PixelFormat.Format32bppArgb);
        try {
            byte[] row = new byte[sd.Stride];
            int bytes = w * 4;
            for (int y = 0; y < h; y++) {
                Marshal.Copy(new IntPtr(sd.Scan0.ToInt64() + (long)y * sd.Stride), row, 0, row.Length);
                Buffer.BlockCopy(row, 0, buf, y * bytes, bytes);
            }
        } finally {
            src.UnlockBits(sd);
        }
        return buf;
    }

    private static Bitmap FromGray(int w, int h, byte[] gray) {
        Bitmap dst = new Bitmap(w, h, PixelFormat.Format32bppArgb);
        BitmapData dd = dst.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.WriteOnly,
                                     PixelFormat.Format32bppArgb);
        try {
            byte[] row = new byte[w * 4];
            for (int y = 0; y < h; y++) {
                for (int x = 0; x < w; x++) {
                    byte v = gray[y * w + x];
                    int i = x * 4;
                    row[i] = v; row[i + 1] = v; row[i + 2] = v; row[i + 3] = 255;
                }
                Marshal.Copy(row, 0, new IntPtr(dd.Scan0.ToInt64() + (long)y * dd.Stride), row.Length);
            }
        } finally {
            dst.UnlockBits(dd);
        }
        return dst;
    }

    // 밝은 획은 검정, 어두운 배경은 흰색 — OCR 이 가장 잘 읽는 반전 고대비.
    public static Bitmap Contrast(Bitmap src) {
        int w, h;
        byte[] px = Load(src, out w, out h);
        byte[] gray = new byte[w * h];
        for (int i = 0; i < w * h; i++) {
            int b = px[i * 4], g = px[i * 4 + 1], r = px[i * 4 + 2];
            int lum = (r * 299 + g * 587 + b * 114) / 1000;
            int v = 255 - Math.Min(255, Math.Max(0, (lum - 48) * 215 / 100));
            gray[i] = (byte)v;
        }
        return FromGray(w, h, gray);
    }

    // 청록 닉네임 + 밝은 흰색/금색 닉네임 → 검정 글자 마스크.
    // v2.1.1 — 임계값을 낮춰(밝기 120) 얇은 획(메·습·김·샌)이 끊기지 않게 하고,
    //          배경 남색·카드 테두리가 청록으로 새지 않도록 색 조건은 조금 조인다.
    public static Bitmap Mask(Bitmap src) {
        int w, h;
        byte[] px = Load(src, out w, out h);
        byte[] gray = new byte[w * h];
        for (int i = 0; i < w * h; i++) {
            int b = px[i * 4], g = px[i * 4 + 1], r = px[i * 4 + 2];
            int lum = (r * 299 + g * 587 + b * 114) / 1000;
            bool cyan = (g - r) >= 20 && (b - r) >= 20
                        && g >= 70 && b >= 70 && Math.Abs(g - b) <= 90;
            bool bright = lum >= 120;
            gray[i] = (cyan || bright) ? (byte)0 : (byte)255;
        }
        return FromGray(w, h, gray);
    }
}
"""

# ---------------------------------------------------------------- PowerShell
_AWAIT = r"""
function Await($WinRtTask, $ResultType) {
  $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
  $netTask = $asTask.Invoke($null, @($WinRtTask))
  $netTask.Wait(-1) | Out-Null
  $netTask.Result
}
"""

_OCR_HEAD = r"""
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch {}
Add-Type -AssemblyName System.Drawing
# C# 고속 헬퍼 소스 — DLL 캐시를 못 만드는 PC 를 위해 항상 들고 다닌다.
$csSource = @'
__CS__
'@
# v2.2.6 — 처음 한 번만 DLL 로 컴파일하고(이름에 소스 해시) 이후에는 Add-Type -Path 로 로드만 한다.
#   예전에는 PowerShell 을 띄울 때마다 csc 로 C# 을 컴파일해 1~2초를 버렸다.
$csDll = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('__CS_DLL_B64__'))
$csLoaded = $false
if ($csDll -and (Test-Path -LiteralPath $csDll)) {
  try {
    if (-not ([System.Management.Automation.PSTypeName]'SaFast').Type) { Add-Type -Path $csDll }
    $csLoaded = $true
  } catch { $csLoaded = $false }
}
if (-not $csLoaded -and $csDll) {
  # 다른 프로세스와 겹쳐도 깨지지 않게 임시 이름으로 컴파일한 뒤 제 이름으로 옮긴다.
  $csTemp = $csDll + '.' + [guid]::NewGuid().ToString('N') + '.tmp.dll'
  try {
    $csDir = [System.IO.Path]::GetDirectoryName($csDll)
    if ($csDir -and -not (Test-Path -LiteralPath $csDir)) { $null = New-Item -ItemType Directory -Force -Path $csDir }
    Add-Type -ReferencedAssemblies 'System.Drawing' -TypeDefinition $csSource -OutputAssembly $csTemp
    try { Move-Item -LiteralPath $csTemp -Destination $csDll -Force -ErrorAction Stop } catch {}
    if (-not ([System.Management.Automation.PSTypeName]'SaFast').Type) {
      if (Test-Path -LiteralPath $csDll) { Add-Type -Path $csDll } else { Add-Type -Path $csTemp }
    }
    $csLoaded = $true
  } catch {
    $csLoaded = $false
    if (Test-Path -LiteralPath $csTemp) { Remove-Item -LiteralPath $csTemp -Force -ErrorAction SilentlyContinue }
  }
}
if (-not $csLoaded) {
  # DLL 을 남길 수 없는 PC(권한·백신·읽기 전용) — 예전처럼 메모리에서 컴파일해 계속 돌아간다.
  Add-Type -ReferencedAssemblies 'System.Drawing' -TypeDefinition $csSource
}
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Foundation, ContentType=WindowsRuntime]
__AWAIT__
$engine = $null
foreach ($tag in @('ko-KR', 'ko')) {
  try {
    $lang = New-Object Windows.Globalization.Language($tag)
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
  } catch { $engine = $null }
  if ($engine) { break }
}
if (-not $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if (-not $engine) {
  Write-Output '{"ok":false,"message":"Windows OCR 언어팩(한국어)을 찾지 못했습니다"}'
  exit 0
}

function Invoke-Ocr($bitmap) {
  $ms = New-Object System.IO.MemoryStream
  $ras = $null
  $software = $null
  try {
    $bitmap.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
    $ms.Position = 0
    $ras = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($ms)
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $software = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    return Await ($engine.RecognizeAsync($software)) ([Windows.Media.Ocr.OcrResult])
  } finally {
    if ($software) { try { $software.Dispose() } catch {} }
    if ($ras) { try { $ras.Dispose() } catch {} }
    $ms.Dispose()
  }
}

# 줄 텍스트 + 줄 좌표(BoundingRect). 좌표는 확대 배율로 나눠 **원본 픽셀**로 돌려준다.
function Add-OcrLineBoxes($bitmap, [ref]$target, $scale) {
  $result = Invoke-Ocr $bitmap
  if (-not $result) { return }
  foreach ($line in $result.Lines) {
    $text = [string]$line.Text
    if (-not $text) { continue }
    $minX = [double]::MaxValue; $minY = [double]::MaxValue
    $maxX = -1.0; $maxY = -1.0
    foreach ($word in $line.Words) {
      $r = $word.BoundingRect
      if ($r.X -lt $minX) { $minX = $r.X }
      if ($r.Y -lt $minY) { $minY = $r.Y }
      if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
      if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
    }
    if ($maxX -lt 0) { continue }
    $s = [double]$scale
    if ($s -le 0) { $s = 1 }
    $target.Value += @{
      text = $text
      x = [int][math]::Round($minX / $s)
      y = [int][math]::Round($minY / $s)
      w = [int][math]::Round(($maxX - $minX) / $s)
      h = [int][math]::Round(($maxY - $minY) / $s)
    }
  }
}
"""

_IMAGE_SCRIPT = _OCR_HEAD + r"""
$path = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('__PATH_B64__'))
$crop = @{ x = __CX__; y = __CY__; w = __CW__; h = __CH__ }
$scale = __SCALE__
$minLines = __MIN_LINES__
$lines = @()
$errors = @()
$variant = 'raw'
$full = $null
$base = $null
$big = $null
try {
  $full = [System.Drawing.Bitmap]::FromFile($path)
  $work = [SaFast]::ToArgb($full)
  if ([int]$crop.w -gt 0 -and [int]$crop.h -gt 0) {
    $base = [SaFast]::Crop($work, [int]$crop.x, [int]$crop.y, [int]$crop.w, [int]$crop.h)
    $work.Dispose()
  } else {
    $base = $work
  }
  $big = [SaFast]::Scale($base, $scale)
  Add-OcrLineBoxes $big ([ref]$lines) $scale
  if ($lines.Count -lt $minLines) {
    $contrast = [SaFast]::Contrast($base)
    $contrastBig = [SaFast]::Scale($contrast, $scale)
    Add-OcrLineBoxes $contrastBig ([ref]$lines) $scale
    $variant = 'raw+contrast'
    $contrast.Dispose(); $contrastBig.Dispose()
  }
} catch {
  $errors += ($_.Exception.GetType().FullName + ': ' + $_.Exception.Message)
} finally {
  if ($big) { $big.Dispose() }
  if ($base) { $base.Dispose() }
  if ($full) { $full.Dispose() }
}
ConvertTo-Json -InputObject @{
  ok = ($errors.Count -eq 0)
  variant = $variant
  crop = @{ x = [int]$crop.x; y = [int]$crop.y; w = [int]$crop.w; h = [int]$crop.h }
  scale = $scale
  lines = @($lines)
  errors = @($errors)
} -Compress -Depth 6
"""


# ---------------------------------------------------------------- 배치 OCR (v2.1.1)
# v2.1.0 은 슬롯마다 PowerShell 을 새로 띄웠다(한 번에 1~2초).  5칸·10칸을 읽으면
# 5~10초가 그냥 사라졌다.  v2.1.1 부터는 **한 프로세스에서** 여러 영역을 읽는다.
#   * 파일은 한 번만 연다(SaFast.ToArgb) → 크롭·확대·전처리를 메모리에서.
#   * 영역마다 raw / contrast / mask 세 가지 전처리를 돌려 후보를 모은다.
#     (mask = 청록·밝은 글자만 남긴 흑백 — 대기실 닉네임 줄에 가장 강하다)
#   * 좌표는 크롭 기준 원본 픽셀(배율로 나눈 값)로 돌려준다. 원본 좌표는 Python 이 더한다.
_BATCH_SCRIPT = _OCR_HEAD + r"""
$path = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('__PATH_B64__'))
$jobsJson = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('__JOBS_B64__'))
$jobs = @($jobsJson | ConvertFrom-Json)
$out = @()
$errors = @()
$full = $null
try {
  $full = [System.Drawing.Bitmap]::FromFile($path)
  $work = [SaFast]::ToArgb($full)
  foreach ($job in $jobs) {
    $jid = [string]$job.id
    $jx = [int]$job.x
    $jy = [int]$job.y
    $jw = [int]$job.w
    $jh = [int]$job.h
    $jscale = [int]$job.scale
    if ($jscale -lt 1) { $jscale = 1 }
    if ($jw -lt 1 -or $jh -lt 1) { $jw = $work.Width; $jh = $work.Height; $jx = 0; $jy = 0 }
    $variants = @($job.variants)
    if ($variants.Count -lt 1) { $variants = @('raw') }
    $base = $null
    $variantOut = @{}
    $jobOk = $true
    try {
      $base = [SaFast]::Crop($work, $jx, $jy, $jw, $jh)
      foreach ($variant in $variants) {
        $lines = @()
        $img = $null
        $big = $null
        $ownImg = $false
        try {
          if ($variant -eq 'contrast') { $img = [SaFast]::Contrast($base); $ownImg = $true }
          elseif ($variant -eq 'mask') { $img = [SaFast]::Mask($base); $ownImg = $true }
          else { $img = $base }
          $big = [SaFast]::Scale($img, $jscale)
          Add-OcrLineBoxes $big ([ref]$lines) $jscale
        } catch {
          $jobOk = $false
          $errors += ($jid + '/' + [string]$variant + ': ' + $_.Exception.Message)
        } finally {
          if ($big) { $big.Dispose() }
          if ($ownImg -and $img) { $img.Dispose() }
        }
        $variantOut[[string]$variant] = @($lines)
      }
    } catch {
      $jobOk = $false
      $errors += ($jid + ': ' + $_.Exception.Message)
    } finally {
      if ($base) { $base.Dispose() }
    }
    $out += @{
      id = $jid; ok = $jobOk
      crop = @{ x = $jx; y = $jy; w = $jw; h = $jh }
      scale = $jscale; lines = $variantOut
    }
  }
  $work.Dispose()
} catch {
  $errors += $_.Exception.Message
} finally {
  if ($full) { $full.Dispose() }
}
ConvertTo-Json -InputObject @{
  ok = ($errors.Count -eq 0 -and $out.Count -gt 0)
  count = $out.Count
  jobs = @($out)
  errors = @($errors)
} -Compress -Depth 8
"""

# 전처리 후보의 이름 — 결과 dict 의 키이자 투표 가중치의 기준
VARIANTS = ("raw", "contrast", "mask")


def available() -> bool:
    """Windows 내장 OCR 을 쓸 수 있는 환경인지 (그 외 OS 는 안내만)."""
    return os.name == "nt"


def _powershell() -> str:
    return "powershell.exe" if os.name == "nt" else "pwsh"


# v2.1.4 — PC방에서 흔한 실패 두 가지는 원인과 해결책을 그대로 알려 준다.
PS_BLOCKED_HINT = (
    "Windows OCR(PowerShell)을 실행하지 못했습니다 · PC방 보안 정책이 PowerShell 을 "
    "막고 있을 수 있습니다 · 앱을 관리자 권한으로 실행하거나, 백신·보안 프로그램의 "
    "예외에 SA Labs 를 추가해 주세요")
LANG_PACK_HINT = (
    "Windows 한국어 OCR 언어팩이 없습니다 · 설정 → 시간 및 언어 → 언어 및 지역에서 "
    "한국어를 추가한 뒤 다시 시도해 주세요")
_PS_BLOCK_MARKERS = ("실행 실패", "winerror 2", "winerror 5", "액세스가 거부",
                     "액세스 거부", "access is denied", "cannot find", "not recognized")


def failure_hint(message: str) -> str:
    """OCR 실패 메시지 → PC방에서 쓸 수 있는 안내 문구 (모르는 실패면 빈 문자열)."""
    low = str(message or "").lower()
    if "언어팩" in low or "language pack" in low or "ocr language" in low:
        return LANG_PACK_HINT
    if any(marker in low for marker in _PS_BLOCK_MARKERS):
        return PS_BLOCKED_HINT
    return ""


def _fill(script: str, **values: str) -> str:
    out = script.replace("__CS_DLL_B64__", _b64(os.fspath(_cs_dll_path())))
    out = out.replace("__CS__", _CS_HELPER).replace("__AWAIT__", _AWAIT)
    for key, value in values.items():
        out = out.replace(f"__{key}__", str(value))
    return out


def _b64(text: str) -> str:
    return base64.b64encode(str(text).encode("utf-8")).decode("ascii")


# ---------------------------------------------------------------- C# DLL 캐시 (v2.2.6)
def _cs_source_hash(source: str = _CS_HELPER) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def _cs_dll_path(source: str = _CS_HELPER) -> Path:
    """C# 헬퍼 DLL 경로 — 이름에 소스 해시가 들어가 소스가 바뀌면 새 파일이 된다.

    앱 데이터 폴더를 못 쓰면(읽기 전용·권한) 임시 폴더로 간다 — 컴파일 캐시일 뿐이라
    어디에 있든 결과는 같다.
    """
    name = f"sa_fast_{_cs_source_hash(source)}.dll"
    try:
        return paths.cache_dir() / "ps" / name
    except OSError:
        return Path(tempfile.gettempdir()) / "sa_labs_ps" / name


# ---------------------------------------------------------------- 실행 (v2.2.6)
def _encode_command(script: str) -> str:
    """옛 방식 본문 — UTF-16LE base64 (`-EncodedCommand`)."""
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _command_length(argv: Sequence[str]) -> int:
    """CreateProcess 가 세는 명령줄 길이 — 인자마다 +1(구분자), 마지막은 NUL."""
    return sum(len(str(part)) + 1 for part in argv)


def _script_dir() -> Path:
    """스크립트를 둘 곳 — %TEMP% 우선, 안 되면 앱 데이터 폴더."""
    return paths.cache_dir() / "ps"


def _write_script_file(script: str) -> Path:
    """스크립트를 고유 이름 `.ps1` 로 쓴다 (**UTF-8 BOM**).

    PowerShell 5.1 은 BOM 이 없으면 `.ps1` 을 ANSI(cp949) 로 읽어 한글이 깨진다.
    그래서 BOM 을 붙인 UTF-8 로 쓴다.  실패하면 ``OSError`` — 부르는 쪽이
    `-EncodedCommand` 로 폴백한다.
    """
    payload = b"\xef\xbb\xbf" + script.encode("utf-8")
    error: OSError | None = None
    for folder in (Path(tempfile.gettempdir()), _script_dir()):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"sa_labs_ocr_{uuid.uuid4().hex}.ps1"
            path.write_bytes(payload)
            return path
        except OSError as exc:  # 읽기 전용 %TEMP%·백신 차단 → 다음 후보
            error = exc
    raise error or OSError("스크립트 파일을 쓸 곳이 없습니다")


def _file_command(path: Path | str) -> list[str]:
    """`.ps1` 실행 명령줄 — `Bypass` 는 사용자·로컬 정책을 넘기기 위한 것."""
    return [_powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(path)]


def _encoded_command(encoded: str) -> list[str]:
    return [_powershell(), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]


def _remove_file(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


# 실행 정책·스크립트 차단 흔적 — 이때만 옛 `-EncodedCommand` 로 한 번 더 시도한다.
#   v2.2.7 — 한국어 Windows PowerShell 이 내는 `UnauthorizedAccess`,
#   `PSSecurityException`, `Execution_Policies` 도 차단 신호로 본다(문자열은 모두 소문자로
#   비교하므로 소문자로 둔다).
_POLICY_BLOCK_MARKERS = ("executionpolicy", "execution policy", "실행 정책", "not digitally signed",
                         "디지털 서명", "cannot be loaded", "로드할 수 없습니다",
                         "스크립트를 실행할 수 없습니다", "running scripts is disabled",
                         "unauthorizedaccess", "pssecurityexception", "execution_policies")


def _policy_blocked(data: dict[str, Any]) -> bool:
    if data.get("ok") or data.get("lines"):
        return False
    low = str(data.get("message") or "").lower()
    return any(marker in low for marker in _POLICY_BLOCK_MARKERS)


def _decode_output(data: bytes | bytearray | None) -> str:
    """PowerShell 출력 바이트 → 문자열 (v2.2.7).

    한국어 Windows 의 PowerShell 5.1 은 출력을 콘솔 코드페이지(**CP949**)로 내보내는
    경우가 있다.  예전에는 ``utf-8`` strict 로만 풀어서, 한글 오류 문구·JSON 이
    섞인 출력에서 ``UnicodeDecodeError`` 가 나면 그 실행이 통째로 실패했다.
    이제 **utf-8 → cp949 → replace** 순서로 풀어, JSON 한 줄이라도 살린다.
    """
    raw = bytes(data or b"")
    for encoding in ("utf-8", "cp949"):
        try:
            return raw.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace").strip()


def _invoke(argv: Sequence[str], timeout: float) -> dict[str, Any]:
    """PowerShell 한 번 실행 → 마지막 JSON 줄을 dict 로."""
    try:
        proc = subprocess.run(
            list(argv),
            capture_output=True, timeout=max(4.0, float(timeout)),
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "message": f"OCR 실행 실패 · {exc}", "lines": []}
    raw = _decode_output(proc.stdout)
    if not raw:
        err = _decode_output(proc.stderr)
        return {"ok": False, "message": err[-300:] or "OCR 응답이 비어 있습니다", "lines": []}
    # v2.2.4 — PowerShell 5.1 이 경고를 stdout 에 남기면 JSON 이 마지막 줄이 아니게 된다.
    #   뒤에서부터 `{` 로 시작하는 줄을 찾아 파싱한다.
    rows = [row.strip() for row in raw.splitlines() if row.strip()]
    line = ""
    for candidate in reversed(rows):
        if candidate.startswith("{"):
            line = candidate
            break
    if not line:
        line = rows[-1] if rows else ""
    try:
        data = json.loads(line)
    except ValueError:
        return {"ok": False, "message": raw[-300:], "lines": []}
    return data if isinstance(data, dict) else {"ok": False, "message": "OCR 응답 형식 오류", "lines": []}


def _run(script: str, timeout: float = PS_TIMEOUT) -> dict[str, Any]:
    """PowerShell 스크립트 한 편을 실행한다.

    v2.2.6 — 명령줄 길이 때문에 프로세스가 아예 안 뜨는 일을 없앤다.
      ① 스크립트를 `.ps1`(UTF-8 BOM)로 써서 `-File` 로 실행하고 지운다(명령줄 약 104자).
      ② 파일을 못 쓰면 예전 `-EncodedCommand` — 30,000자 미만일 때만.
      ③ `-File` 이 실행 정책에 막히면(PC방 그룹 정책) 32,000자 미만일 때 한 번 더
         `-EncodedCommand` 로 시도한다 — v2.2.5 가 실제로 돌던 경로를 살린다.
    """
    file_error = ""
    try:
        script_file = _write_script_file(script)
    except OSError as exc:
        script_file = None
        file_error = str(exc)
    if script_file is not None:
        try:
            data = _invoke(_file_command(script_file), timeout)
        finally:
            _remove_file(script_file)
        if not _policy_blocked(data):
            return data
        encoded = _encode_command(script)
        if len(encoded) < PS_ENCODED_RETRY:
            return _invoke(_encoded_command(encoded), timeout)
        return data
    encoded = _encode_command(script)
    if len(encoded) >= PS_ENCODED_LIMIT:
        return {
            "ok": False, "lines": [],
            "message": ("OCR 스크립트를 임시 파일로 저장하지 못했습니다 · 스크립트가 길어 "
                        f"명령줄로도 실행할 수 없습니다({len(encoded):,}자 · 한계 "
                        f"{PS_ENCODED_LIMIT:,}자) · 임시 폴더 쓰기 권한이나 백신 예외를 "
                        f"확인해 주세요 · {file_error[:120]}"),
        }
    return _invoke(_encoded_command(encoded), timeout)


# ---------------------------------------------------------------- 이미지 크기
def image_size(path: str | os.PathLike[str]) -> tuple[int, int] | None:
    """JPG·PNG·BMP 헤더만 읽어 (가로, 세로) — OCR 없이 슬롯 좌표를 계산할 때 쓴다."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(32)
            if len(head) < 10:
                return None
            if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
                width, height = struct.unpack(">II", head[16:24])
                return int(width), int(height)
            if head[:2] == b"BM":
                fh.seek(18)
                raw = fh.read(8)
                width, height = struct.unpack("<ii", raw)
                return int(width), abs(int(height))
            if head[:2] == b"\xff\xd8":
                fh.seek(2)
                while True:
                    marker = fh.read(2)
                    if len(marker) < 2:
                        return None
                    if marker[0] != 0xFF:
                        continue
                    code = marker[1]
                    if code in (0xD8, 0xD9) or 0xD0 <= code <= 0xD7:
                        continue
                    length_raw = fh.read(2)
                    if len(length_raw) < 2:
                        return None
                    length = struct.unpack(">H", length_raw)[0]
                    if code in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                                0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        body = fh.read(5)
                        if len(body) < 5:
                            return None
                        height, width = struct.unpack(">HH", body[1:5])
                        return int(width), int(height)
                    fh.seek(max(0, length - 2), os.SEEK_CUR)
    except (OSError, struct.error):
        return None
    return None


# ---------------------------------------------------------------- OCR
def _clean_lines(raw: Sequence[Any], origin: tuple[int, int] = (0, 0)) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int]] = set()
    ox, oy = origin
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        try:
            box = {k: int(item.get(k) or 0) for k in ("x", "y", "w", "h")}
        except (TypeError, ValueError):
            continue
        key = (text, (box["x"] + ox) // 8, (box["y"] + oy) // 8)
        if key in seen:
            continue
        seen.add(key)
        out.append({"text": text, "x": box["x"] + ox, "y": box["y"] + oy,
                    "w": box["w"], "h": box["h"]})
    out.sort(key=lambda row: (row["y"], row["x"]))
    return out


def ocr_image(path: str | os.PathLike[str], *, crop: Sequence[int] | None = None,
              scale: int = 2, min_lines: int = 6, timeout: float = PS_TIMEOUT) -> dict[str, Any]:
    """스크린샷 파일 한 장을 OCR 한다 — 줄 텍스트 + 원본 픽셀 좌표.

    ``crop`` = (x, y, w, h) 원본 픽셀.  좌표는 **원본 이미지 기준**으로 돌려준다.
    """
    target = os.fspath(path)
    if not os.path.isfile(target):
        return {"ok": False, "supported": available(), "message": "스크린샷 파일이 없습니다", "lines": []}
    size = image_size(target)
    x = y = 0
    w = h = 0
    if crop and len(crop) >= 4:
        x, y, w, h = (max(0, int(v)) for v in crop[:4])
        if size:
            w = min(w, max(0, size[0] - x))
            h = min(h, max(0, size[1] - y))
        if w <= 0 or h <= 0:
            return {"ok": False, "supported": available(), "message": "자를 영역이 없습니다", "lines": []}
    script = _fill(_IMAGE_SCRIPT, PATH_B64=_b64(target), CX=x, CY=y, CW=w, CH=h,
                   SCALE=str(max(1, int(scale))), MIN_LINES=str(max(0, int(min_lines))))
    data = _run(script, timeout=timeout)
    lines = _clean_lines(data.get("lines") or [], (x, y))
    if not data.get("ok") and not lines:
        return {**data, "supported": available(), "lines": [], "count": 0,
                "message": str(data.get("message") or "OCR 실패")[:300]}
    return {
        "ok": bool(lines) or bool(data.get("ok")),
        "supported": available(),
        "lines": lines,
        "count": len(lines),
        "variant": str(data.get("variant") or ""),
        "crop": {"x": x, "y": y, "w": w, "h": h},
        "size": {"w": size[0], "h": size[1]} if size else None,
        "errors": [str(e)[:200] for e in (data.get("errors") or [])][:6],
        "message": f"{len(lines)}줄 인식" if lines else "OCR 문자를 찾지 못했습니다",
    }


def crop_job(rect: Sequence[int], *, scale: int = 4, variants: Sequence[str] = VARIANTS,
             label: str = "") -> dict[str, Any]:
    """배치 OCR 한 칸 — (x, y, w, h) 원본 픽셀 + 배율 + 전처리 목록."""
    x, y, w, h = (max(0, int(v)) for v in list(rect)[:4])
    return {"id": str(label or f"{x}_{y}"), "x": x, "y": y, "w": w, "h": h,
            "scale": max(1, int(scale)),
            "variants": [v for v in variants if v in VARIANTS] or ["raw"]}


def ocr_crops_batch(path: str | os.PathLike[str], jobs: Sequence[dict[str, Any]], *,
                    timeout: float = 45.0) -> list[dict[str, Any]]:
    """여러 영역을 **PowerShell 한 번**으로 읽는다 — 영역마다 전처리별 줄 목록.

    돌려주는 것은 ``jobs`` 와 같은 순서의 목록이고 한 칸은::

        {"ok": bool, "id": str, "crop": {...}, "scale": int,
         "variants": {"raw": [{"text","x","y","w","h"}], "contrast": [...], "mask": [...]},
         "lines": [모든 전처리 줄], "count": int, "errors": [...]}

    좌표는 **원본 이미지 기준**(자른 영역의 x·y 를 더한 값)이다.  실패해도 예외를
    던지지 않고 빈 결과를 돌려주므로 호출 쪽이 한 영역씩 읽는 옛 방식으로
    되돌릴 수 있다.
    """
    target = os.fspath(path)
    empty = [{"ok": False, "id": str((job or {}).get("id") or ""),
              "crop": {k: int((job or {}).get(k) or 0) for k in ("x", "y", "w", "h")},
              "scale": int((job or {}).get("scale") or 1),
              "variants": {}, "lines": [], "count": 0, "errors": []}
             for job in (jobs or [])]
    if not jobs:
        return []
    if not os.path.isfile(target):
        return [dict(row, message="스크린샷 파일이 없습니다") for row in empty]
    prepared = []
    for job in jobs:
        row = dict(job or {})
        row["id"] = str(row.get("id") or f"{row.get('x', 0)}_{row.get('y', 0)}")
        row["scale"] = max(1, int(row.get("scale") or 1))
        row["variants"] = [v for v in (row.get("variants") or list(VARIANTS)) if v in VARIANTS] or ["raw"]
        row["x"], row["y"], row["w"], row["h"] = (int(row.get(k) or 0) for k in ("x", "y", "w", "h"))
        prepared.append(row)
    script = _fill(_BATCH_SCRIPT, PATH_B64=_b64(target),
                   JOBS_B64=_b64(json.dumps(prepared, ensure_ascii=False)))
    data = _run(script, timeout=timeout)
    raw_jobs = data.get("jobs")
    if isinstance(raw_jobs, dict):
        raw_jobs = [raw_jobs]
    if not isinstance(raw_jobs, list) or not raw_jobs:
        message = str(data.get("message") or "OCR 응답을 받지 못했습니다")[:300]
        return [dict(row, message=message, supported=available()) for row in empty]
    by_id: dict[str, dict[str, Any]] = {}
    for item in raw_jobs:
        if isinstance(item, dict):
            by_id[str(item.get("id") or "")] = item
    out: list[dict[str, Any]] = []
    for index, job in enumerate(prepared):
        item = by_id.get(job["id"]) or (raw_jobs[index] if index < len(raw_jobs) else {})
        origin = (int((item.get("crop") or {}).get("x") or job["x"]),
                  int((item.get("crop") or {}).get("y") or job["y"]))
        groups: dict[str, list[dict[str, Any]]] = {}
        raw_variants = item.get("lines") if isinstance(item.get("lines"), dict) else {}
        for name in job["variants"]:
            rows = raw_variants.get(name) if isinstance(raw_variants, dict) else None
            if isinstance(rows, dict):
                rows = [rows]
            groups[name] = _clean_lines(rows or [], origin)
        merged: list[dict[str, Any]] = []
        seen: set[tuple[str, int, int]] = set()
        for rows in groups.values():
            for row in rows:
                key = (row["text"], row["x"] // 4, row["y"] // 4)
                if key in seen:
                    continue
                seen.add(key)
                merged.append(row)
        merged.sort(key=lambda row: (row["y"], row["x"]))
        out.append({
            "ok": bool(item.get("ok")) or bool(merged),
            "id": job["id"],
            "crop": {"x": origin[0], "y": origin[1], "w": job["w"], "h": job["h"]},
            "scale": int(item.get("scale") or job["scale"]),
            "variants": groups,
            "lines": merged,
            "count": len(merged),
            "errors": [str(e)[:200] for e in (item.get("errors") or data.get("errors") or [])][:6],
            "supported": available(),
        })
    return out
