# 닉네임 인식 모델 학습 · 평가 (v2.2.0 C-1)

F8 스크린샷의 닉네임을 읽는 모델은 **PaddleOCR `korean_PP-OCRv5_mobile_rec`** 이다.
앱에는 이미 그 모델(ONNX 12.8MB)이 들어 있어서, 설치만 하면 바로 동작한다.
이 문서는 그 모델을 **서든어택 글씨에 맞춰 더 학습(fine-tune)** 시키는 절차다.

> C-1 단계에서는 **합성 데이터 1,000장으로 한 바퀴만** 돌려 도구가 동작하는지 확인했다.
> 실제 정확도 향상(목표 90% 이상)은 실제 스크린샷을 라벨링하는 **C-3** 에서 한다.

---

## 0. 준비 (한 번만)

```bash
# 1) PaddlePaddle (CPU) + 학습 도구
pip install paddlepaddle==3.0.0        # CPU 전용
pip install -r <(echo -e "shapely\nscikit-image\npyclipper\nlmdb\ntqdm\nrapidfuzz\npyyaml\nrequests\nalbumentations\nalbucore\npaddle2onnx\nonnx")

# 2) PaddleOCR 저장소 (학습기·설정·글자 사전)
git clone --depth 1 https://github.com/PaddlePaddle/PaddleOCR.git .ppocr

# 3) 한국어 학습 가중치 (공식)
curl -L -o korean_pretrained.pdparams \
  https://paddle-model-ecology.bj.bcebos.com/paddlex/official_pretrained_model/korean_PP-OCRv5_mobile_rec_pretrained.pdparams
```

* 글자 사전은 `.ppocr/ppocr/utils/dict/ppocrv5_korean_dict.txt` (11,945자 + 공백, 클래스 11,947).
* 가중치를 내려받지 못하면 **거기서 멈춘다.** 주소·오류를 그대로 보고하고, 다른 가중치로
  대신하거나 결과를 지어내지 않는다.

---

## 1. 학습 데이터 만들기

### 1-1. 합성 데이터 (실제 스크린샷 없이 연습)

```bash
python tools/ocr_train/synth.py --out tools/ocr_train/data/synth --count 1000
# 글씨체 지정: --font "C:/Windows/Fonts/NanumGothicBold.ttf"
```

* 닉네임처럼 생긴 문자열(한글·영문·숫자·특수문자, 1~12자)을 **글씨체로 그려** 만든다.
* 글자 높이 10~16px · 흰색/하늘색 · 어두운 카드 배경 · 약한 흐림 · JPEG 품질 60~95.
* 결과: `images/*.jpg` + `label.txt` + `train_list.txt` / `val_list.txt` (8:2).

### 1-2. 실제 스크린샷 라벨링 (C-3 에서 할 일)

```bash
# ① 라벨링 HTML 한 장 만들기 (현재 모델 예측이 미리 채워진다)
python tools/ocr_train/label.py make \
    --shots "C:/Users/<이름>/Documents/SuddenAttack/ScreenShot" \
    --layout lobby --out tools/ocr_train/data/label_lobby.html

#    10인 화면이면 --layout match10
```

1. 만들어진 `label_lobby.html` 을 **더블클릭**해 브라우저에서 연다.
2. 칸 그림 옆 입력칸에 예측 이름이 들어 있다. **틀린 것만 고친다.** (빈 칸 = 학습 제외)
3. `labels.json 저장` → 브라우저가 `labels_lobby.json` 을 내려받는다.

```bash
# ② labels.json → 학습/평가 데이터 (스크린샷 단위 8:2)
python tools/ocr_train/label.py split --labels labels_lobby.json \
    --shots "C:/Users/<이름>/Documents/SuddenAttack/ScreenShot" \
    --out tools/ocr_train/data/real
```

* 같은 스크린샷이 학습·평가에 동시에 들어가지 않게 **스크린샷 단위**로 나눈다.
* 클랜 이름은 닉네임이 아니므로 학습에서 뺀다.

> ⚠️ `tools/ocr_train/data/`, `out/`, `*.labels.json` 은 `.gitignore` 에 있다.
> 실제 플레이어 닉네임이 담긴 파일은 **절대 커밋하지 않는다** (공개 저장소).

---

## 2. 학습

### 메모리가 넉넉한 PC (권장)

```bash
python tools/ocr_train/train.py \
    --data tools/ocr_train/data/real \
    --ppocr .ppocr --pretrained korean_pretrained.pdparams \
    --out tools/ocr_train/out/real \
    --epochs 5 --batch 16 --lr 0.0005 --warmup 1
```

### CPU 2코어 · 3GB 처럼 빠듯할 때

batch 8 만 되어도 OOM 이 난다. 학습 목록을 조각내어 **이어서** 학습한다.

```bash
python tools/ocr_train/finetune_cpu.py \
    --data tools/ocr_train/data/synth \
    --ppocr .ppocr --pretrained korean_pretrained.pdparams \
    --out tools/ocr_train/out/synth \
    --shards 6 --batch 4 --lr 0.0002 --warmup 0
```

* `--start 3 --end 3` 처럼 조각을 골라 돌릴 수 있다 (앞 조각 가중치를 이어받는다).
* 결과: `out/synth/shard6/latest.pdparams` (+ `train_config.yml`).

바꾼 설정(공식 `korean_PP-OCRv5_mobile_rec.yml` 대비): `use_gpu:false`, `distributed:false`,
`num_workers:0`, `RecConAug.prob 0`(CPU 메모리), `epoch_num`·`batch`·`lr` 은 인자로.

---

## 3. ONNX 변환

```bash
python tools/ocr_train/export_onnx.py --ppocr .ppocr \
    --config tools/ocr_train/out/synth/shard6/train_config.yml \
    --weights tools/ocr_train/out/synth/shard6/latest.pdparams \
    --out tools/ocr_train/out/korean_sudden.onnx
```

* `tools/export_model.py` → `inference.json/pdiparams` → `paddle2onnx` → `.onnx`.
* 변환 뒤 앱과 같은 경로(`app.paddle_ocr`)로 한 문장을 읽어 확인한다.
* 앱에 적용하려면 `assets/ocr/korean_rec.onnx` 를 이 파일로 바꾸면 된다
  (환경변수 `SA_AL_OCR_MODEL` 로 다른 경로를 쓸 수도 있다).

---

## 4. 평가

```bash
python tools/ocr_train/eval_onnx.py --data tools/ocr_train/data/synth --split val
python tools/ocr_train/eval_onnx.py --data tools/ocr_train/data/synth --split val \
    --model tools/ocr_train/out/korean_sudden.onnx --out tools/ocr_train/out/eval_after.json
```

출력: **완전 일치율 · 글자 정확도 · 틀린 예시 20개**.
`--split train` 은 과적합 확인, `--split all` 은 전체.

### C-3 결과 (실제 스크린샷 76칸 + 합성 400장)

C-2 에서 라벨링한 실기 스크린샷 9장(10인 7장 · 대기실 2장)의 85칸 중
**닉네임 76칸**(10인 66 + 대기실 이름 10)을 썼다. 클랜 9칸은 닉네임이 아니라 뺐고,
`★`·`|` 바코드로만 보이는 이름 3칸(`lllll` 처럼 잘못 적히는 칸)도 뺐다.

```bash
# C-1 가중치에서 이어서: 실제 76칸 ×4 반복 + 합성 400장 혼합
python tools/ocr_train/finetune_cpu.py \
    --data tools/ocr_train/data/mix --ppocr .ppocr \
    --pretrained tools/ocr_train/out/synth/shard6/latest.pdparams \
    --out tools/ocr_train/out/real --shards 8 --batch 4 --lr 0.0001 --warmup 0 --epochs 2

python tools/ocr_train/export_onnx.py --ppocr .ppocr \
    --config tools/ocr_train/out/real/shard8/train_config.yml \
    --weights tools/ocr_train/out/real/shard8/latest.pdparams \
    --out tools/ocr_train/out/real.onnx

python tools/ocr_train/quantize_onnx.py \
    --src tools/ocr_train/out/real.onnx --out tools/ocr_train/out/real_int8.onnx
```

평가는 **학습에 쓰지 않은 실기 스크린샷 3장 30칸**(10인 20 + 대기실 이름 5 + 클랜 5)으로 했다.

| 모델 | 완전 일치 | 글자 정확도 | 이름 | 클랜 |
|---|---|---|---|---|
| 내장 int8 (C-1) | 14/30 (46.7%) | 76.32% | 9/25 | 5/5 |
| C-3 fp32 | 20/30 (66.7%) | 85.33% | 15/25 | 5/5 |
| C-3 int8 (내장) | 20/30 (66.7%) | 85.33% | 15/25 | 5/5 |

* int8 양자화로 잃는 정확도는 없었다(30칸 예측이 fp32 와 완전히 같음).
* 합성 평가 200장도 55.5% → 63.5% 로 올라 잊어버림이 없었다.
* 크기 13.45MB → **8.53MB** (실행 파일 49.5MB 유지).
* 2코어 CPU · 8조각 × 2에폭 ≈ 25분 · int8 로 실기 30칸 20/30.

### C-4 결과 (실기 138칸 + 합성 400장 · v2.2.7 내장)

C-3 실기 76칸에 **Batch 2 실기 62칸**(12-01 스크린샷 9장)을 더했다. Batch 2 라벨은
대기실 5장·10인 7장에서 이름 86칸이었고, 클랜 16칸과 세로줄 바코드 1칸
(`IIIIIlllllIlII`)을 빼고, 눈으로 확인한 오타 2칸(`둘리는일먹살` → `둘리는일억살`)을
고쳐 썼다. 평가는 학습에 쓰지 않은 스크린샷 3장(이름 23 + 클랜 4칸)으로 했다.

```bash
# C-3 최종 가중치에서 이어서: 실기 (76+62)=138칸 ×4 + 합성 400장, 10조각 × 2에폭
python tools/ocr_train/finetune_cpu.py --data <mix> --ppocr .ppocr \
    --pretrained <C-3>/shard8/latest.pdparams --out <C-4> \
    --shards 10 --batch 4 --lr 0.0001 --warmup 0 --epochs 2
```

| 모델 | 새 평가 27칸 | C-3 평가 30칸 | 합성 200장 | 이름/클랜 |
|---|---|---|---|---|
| C-3 int8 (이전 내장) | 21/27 (77.8%) · 88.76% | 20/30 (66.7%) · 85.33% | 63.5% | 32/48 · 9/9 |
| C-4 int8 (현재 내장) | 23/27 (85.2%) · 89.88% | 20/30 (66.7%) · 83.66% | 77.5% | 34/48 · 9/9 |

* 새로 넣은 27칸에서 +2칸(고친 칸 2 · 나빠진 칸 0), C-3 평가셋은 일치 수가 같고
  글자 정확도만 1.7%p 낮다(그 3칸은 모두 여전히 오답).
* 합성 200장이 63.5% → 77.5% (글자 88.96% → 95.09%) — 실기 데이터가 2배가 되며
  좁은 데이터에 과적합하던 문제가 줄었다.
* int8 양자화 손실 없음(fp32 와 27칸 예측 동일) · 12.82MB → **8.13MB**.
* 2코어 CPU · 10조각 × 2에폭 ≈ 29분.

### C-1 한 바퀴 결과 (합성 1,000장 · 평가 200장)

| 모델 | 완전 일치 | 글자 정확도 |
|---|---|---|
| 내장 `korean_PP-OCRv5_mobile_rec` | 112/200 (56.0%) | 88.05% |
| 합성 800장 1에폭 fine-tune | 137/200 (68.5%) | 92.95% |

* 2코어 CPU · batch 4 · 6조각 이어학습 · 총 약 16분 (조각당 약 160초).
* 합성 데이터는 실제 화면보다 특수문자·긴 이름이 많아 절대 수치가 낮다.
  실제 스크린샷으로 학습하는 C-3 에서 90% 를 노린다.

---

## 5. 자주 막히는 곳

| 증상 | 원인 · 해결 |
|---|---|
| `libgomp.so.1: cannot open shared object file` | 리눅스 최소 이미지. `libgomp1` 패키지를 풀어 `LD_LIBRARY_PATH` 에 넣는다 |
| `MemoryError: Fail to alloc memory` | batch 를 4로, `--shards` 로 조각내기 (위 2번) |
| `paddle2onnx 가 없습니다` | `pip install paddle2onnx onnx` |
| 추론 모델이 `inference.json` | Paddle 3 형식 — `export_onnx.py` 가 둘 다 처리한다 |
| 평가에서 완전 일치가 낮다 | 글자 높이·배경이 학습 데이터와 다른지 확인. 실제 스크린샷으로 라벨링해 학습 |
