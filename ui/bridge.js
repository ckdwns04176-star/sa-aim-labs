/* =====================================================================
   SA LABS · ui/bridge.js
   ---------------------------------------------------------------------
   index.html 의 정적 화면을 pywebview.api (app/api.py) 에 연결합니다.

   · 창 제어 (최소화 / 닫기 확인 팝업 / 트레이로 숨기기)
   · 병영수첩 전적 불러오기 · 순위표 일괄 갱신 · 닉네임 등록·삭제
   · 스카우팅(솔로/파티 분리) · 듀오 시너지 · 내전 팀 · 파티 맵 밴픽
   · F8 스크린샷 감시 (대기실 5인 · 10인 매치 → 매치 보드 자동 전환)
   · 최적화 유틸 (Drs 서든어택 그래픽 · 마우스 가속, 전원/게임 모드, 백업/복원)
   · 설정 (닉네임 · F8 스크린샷 폴더 · 회원 로그인/클라우드 동기화)
   · 서버가 돌려준 state 로 홈·병영수첩·맵 분석·순위표 다시 그리기

   브라우저로 index.html 을 열면 (pywebview 없음) AL.real = false 로 두고
   index.html 의 샘플 데이터 동작을 그대로 둡니다.
   ===================================================================== */
(function () {
  'use strict';

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const n0 = (v, d = 0) => (v === null || v === undefined || v === '' || Number.isNaN(Number(v)))
    ? '—' : Number(v).toLocaleString('ko-KR', { minimumFractionDigits: d, maximumFractionDigits: d });

  const AL = (window.AL = window.AL || {});
  AL.real = false;
  AL.ready = false;
  AL.state = null;


  /* ------------------------------------------------------------------
     v1.0.1 (#10) — 로그인 상태인데 서든 닉네임이 없으면 홈에서 바로 연결 팝업
     · 닉네임 / 병영수첩 주소(…SA) / ouid 모두 connect_nickname 이 처리한다
     ------------------------------------------------------------------ */
  function openNickLink(auto) {
    const mask = $('#nick-mask');
    if (!mask) return;
    if (auto) AL.nickAutoShown = true;
    mask.classList.add('show');
    const input = $('#nick-input');
    if (input) setTimeout(() => input.focus(), 60);
    const box = $('#nick-result');
    if (box) { box.hidden = true; box.textContent = ''; }
  }

  function closeNickLink(later) {
    const mask = $('#nick-mask');
    if (mask) mask.classList.remove('show');
    if (later) AL.nickLater = true;
  }

  async function submitNickLink() {
    const input = $('#nick-input');
    const value = input ? String(input.value || '').trim() : '';
    const box = $('#nick-result');
    if (!value) { toast('닉네임 또는 병영수첩 주소를 입력해 주세요', false); return; }
    if (!AL.real) { toast('앱(.exe)에서 연결할 수 있습니다', false); return; }
    if (box) { box.hidden = false; box.textContent = '조회 중…'; }
    busy(true, '닉네임을 확인하고 전적을 불러오는 중…');
    const res = await call('connect_nickname', value);
    busy(false);
    if (!res || !res.ok) {
      if (box) box.textContent = (res && res.message) || '연결하지 못했습니다';
      toast((res && res.message) || '연결하지 못했습니다', false, 5200);
      return;
    }
    if (res.state) applyState(res.state);
    if (box) box.textContent = res.message || `${res.nickname || value} 연결 완료`;
    toast(`🪖 ${res.message || (res.nickname || value) + ' 연결 완료'}`, true, 5200);
    setTimeout(() => closeNickLink(false), 700);
  }

  AL.openNickLink = openNickLink;
  AL.closeNickLink = closeNickLink;

  /* v1.0.1 — 65초 자동 최신화 등 백그라운드 갱신 후 화면 다시 그리기 */
  async function reloadState() {
    if (!AL.real) return null;
    const res = await call('get_state');
    if (res && res.state) { applyState(res.state); }
    return res && res.state;
  }
  AL.stateReload = reloadState;

  /* v1.0.1 (#11) — 대기실 단축키로 읽은 5인을 파티랭크 슬롯에 채우고 바로 분석 */
  AL.partyAutoFill = async function (names) {
    const list = (Array.isArray(names) ? names : []).map((n) => String(n || '').trim()).filter(Boolean).slice(0, 5);
    if (!list.length) return;
    const input = $('#party-names');
    if (input) input.value = list.join(', ');
    AL.partyAutoNames = list;
    /* 같은 5인을 2분 안에 다시 읽었으면 또 돌리지 않는다 (API 한도 보호) */
    const key = list.join('|').toLowerCase();
    const now = Date.now();
    if (AL.partyAutoKey === key && AL.partyAutoAt && now - AL.partyAutoAt < 120000) return;
    AL.partyAutoKey = key;
    AL.partyAutoAt = now;
    if (typeof runPartyMap === 'function') await runPartyMap(true);
    toast(`파티 ${list.length}명 자동 입력 · 맵 밴·픽 분석 완료`, true, 4200);
  };

  const hasApi = (name) => !!(window.pywebview && window.pywebview.api && typeof window.pywebview.api[name] === 'function');

  /* ------------------------------------------------------------------ 스타일 */
  const style = document.createElement('style');
  style.textContent = [
    '.field input.inp{width:100%;outline:none;font-family:var(--num);font-size:11px;color:#CBD8E8}',
    '.field input.inp::placeholder{color:transparent}',
    /* v1.0.1 — 닉네임 연결 팝업은 라벨 외에 예시가 보여야 한다 */
    '#nick-input::placeholder{color:#6E7F95;opacity:1;font-family:Pretendard,sans-serif;font-size:10px;text-align:left}',
    '.field input.inp:focus{border-color:rgba(56,189,248,.55);box-shadow:0 0 0 2px rgba(56,189,248,.10)}',
    '.set-card{overflow:auto;min-height:0;gap:7px;padding:11px 13px}',
    '.set-card .rowline{padding:6px 0}',
    '.set-card .field{gap:4px}',
    '.set-card .field .inp{height:29px}',
    '.set-card::-webkit-scrollbar{width:6px}',
    '.set-card::-webkit-scrollbar-thumb{background:rgba(148,163,184,.22);border-radius:4px}',
    '.set-actions{display:flex;gap:6px;flex-wrap:wrap;margin-top:auto}',
    'input[type=number]::-webkit-inner-spin-button,input[type=number]::-webkit-outer-spin-button{-webkit-appearance:none;margin:0}',
    'input[type=number]{-moz-appearance:textfield;appearance:textfield}',
    '.set-note{font-size:9px;color:#64748B;font-weight:600;line-height:1.55}',
    '.set-note b{color:#A9B9CE}',
    '.bn-empty{position:relative;z-index:2;display:flex;align-items:center;gap:9px;color:#93A4BA;font-size:12px;font-weight:700}',
    '.bn-empty b{color:#FBD48F}',
    '.score-row{display:grid;grid-template-columns:minmax(0,1fr) 92px 40px;align-items:center;gap:9px}',
    '.score-row .nm{font-size:11px;font-weight:700;color:#E4ECF8;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
    '.score-row .ar{font-size:8.5px;color:#6E7F95;font-weight:600;margin-top:2px}',
    '.score-row input{height:29px;border-radius:7px;background:rgba(7,11,19,.8);border:1px solid rgba(148,163,184,.2);',
    '  color:#F1F6FF;font-family:var(--num);font-size:12px;text-align:right;padding:0 9px;outline:none}',
    '.score-row input:focus{border-color:rgba(245,158,11,.6);box-shadow:0 0 0 2px rgba(245,158,11,.12)}',
    '.score-row .unit{font-size:9px;color:#7E8FA6;font-weight:700}',
    '.br-view table.maps-t td.l{text-align:left}',
    '.set-status{font-size:9.5px;font-weight:700;color:#8B9BB1}',
    '.set-status.on{color:#9AE6C9}',
    /* v2.2.12 — 시작 오류 화면도 제목줄(38px)은 비워 둔다.  전체를 덮으면 브리지가
       죽었을 때 ✕·―·창 끌기가 전부 막혀 '먹통' 처럼 보인다. */
    '#al-bridge-error{position:fixed;inset:38px 0 0 0;z-index:10000;display:none;align-items:center;justify-content:center;',
    '  background:radial-gradient(120% 120% at 50% 0%,#0D1626 0%,#070B13 60%);padding:28px}',
    '#al-bridge-error[hidden]{display:none!important}',
    '#al-bridge-error .abx-card{width:min(560px,100%);border:1px solid rgba(148,163,184,.18);border-radius:16px;',
    '  background:rgba(11,17,28,.92);box-shadow:0 24px 60px rgba(0,0,0,.55);padding:26px 26px 22px;',
    '  display:flex;flex-direction:column;gap:11px}',
    '#al-bridge-error .abx-tag{font-size:9.5px;font-weight:800;letter-spacing:.14em;color:#F0938C}',
    '#al-bridge-error .abx-title{margin:0;font-size:19px;font-weight:800;color:#EDF4FF}',
    '#al-bridge-error .abx-msg{margin:0;font-size:12.5px;line-height:1.65;color:#B9C7D9;white-space:pre-wrap;word-break:break-word}',
    '#al-bridge-error .abx-hints{margin:2px 0 0;padding-left:16px;font-size:11.5px;line-height:1.7;color:#8FA2BA}',
    '#al-bridge-error .abx-log{display:flex;align-items:center;gap:9px;flex-wrap:wrap;font-size:10px;color:#7E8FA6;',
    '  background:rgba(7,11,19,.75);border:1px solid rgba(148,163,184,.14);border-radius:9px;padding:8px 10px}',
    '#al-bridge-error .abx-log code{font-family:var(--num);font-size:10px;color:#C8D6E6;word-break:break-all}',
    '#al-bridge-error .abx-status{font-size:10.5px;font-weight:700;color:#FBD48F}',
    '#al-bridge-error .abx-status[hidden]{display:none}',
    '#al-bridge-error .abx-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:4px}',
    '#al-bridge-error .abx-btn{height:34px;padding:0 15px;border-radius:9px;border:1px solid rgba(148,163,184,.26);',
    '  background:rgba(148,163,184,.08);color:#D7E3F2;font-family:inherit;font-size:11.5px;font-weight:800;cursor:pointer}',
    '#al-bridge-error .abx-btn:hover{background:rgba(148,163,184,.16)}',
    '#al-bridge-error .abx-btn.primary{background:#F59E0B;border-color:#F59E0B;color:#1B1300}',
    '#al-bridge-error .abx-btn.primary:hover{background:#FBBF24}',
    '#al-bridge-error .abx-btn.ghost{background:transparent;color:#8B9BB1}'
  ].join('\n');
  document.head.appendChild(style);

  /* ------------------------------------------------------------------ 토스트 */
  let toastTimer = null;
  function toast(message, ok, ms, action) {
    const t = $('#app-toast');
    if (!t) return;
    t.textContent = '';
    t.appendChild(document.createTextNode(String(message || '')));
    if (action && action.label) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'tt-act';
      btn.textContent = action.label;
      btn.addEventListener('click', (e) => { e.stopPropagation(); if (typeof action.onClick === 'function') action.onClick(); });
      t.appendChild(btn);
    }
    t.classList.toggle('ok', !!ok);
    t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove('show'), ms || (ok ? 2600 : 4200));
  }
  AL.toast = toast;

  function fail(result, fallback) {
    const message = (result && result.message) || fallback || '요청을 처리하지 못했습니다';
    const quota = !!(result && (result.quota || /한도|OPENAPI00007/.test(message)));
    toast(quota ? (message || '오늘 넥슨 API 일일 호출 한도(1,000건)를 초과했어요. 자정 이후 초기화됩니다')
                : prettyError(message, fallback), false, quota ? 8000 : 4200);
    return result;
  }

  /* ------------------------------------------------------------------
     v2.0.9 — 브리지 오류를 사람 말로
     파이썬 예외 문구(Object of type ... is not JSON serializable, Traceback ...)나
     영문 스택이 화면에 그대로 뜨지 않게 한국어 안내로 바꾸고, 원문은 콘솔에만 남긴다.
     ------------------------------------------------------------------ */
  function prettyError(raw, fallback) {
    const text = String(raw == null ? '' : raw).trim();
    if (!text) return fallback || '요청을 처리하지 못했습니다';
    const low = text.toLowerCase();
    if (/not json serializable|object of type|circular reference/.test(low)) {
      return '앱 내부 값 변환에 실패했습니다 · 잠시 후 다시 시도해 주세요';
    }
    if (/traceback \(most recent|\.py\", line |attributeerror|keyerror|indexerror|valueerror|typeerror|nameerror|oserror|importerror/.test(low)) {
      return '앱 내부 처리 중 오류가 났습니다 · 다시 시도해 주세요 (자세한 내용은 로그에 남겼습니다)';
    }
    if (/pywebview|bridge|is not a function|undefined is not/.test(low)) {
      return '앱 연결이 잠시 끊겼습니다 · 다시 시도해 주세요';
    }
    if (/timed? ?out|timeout|시간이 지났/.test(low)) {
      return '응답이 늦어지고 있습니다 · 잠시 후 다시 시도해 주세요';
    }
    if (/[a-z]{4,}\s+[a-z]{4,}/.test(low) && !/[가-힣]/.test(text)) {
      /* 한국어가 전혀 없는 영문 예외 — 원문을 그대로 보여 주지 않는다 */
      return fallback || '요청을 처리하지 못했습니다 · 잠시 후 다시 시도해 주세요';
    }
    return text;
  }
  AL.prettyError = prettyError;

  /* ------------------------------------------------------------------ API 호출 */
  async function call(name, ...args) {
    if (!hasApi(name)) {
      return { ok: false, bridge: false, message: '앱 브리지가 연결되지 않았습니다 · .exe 로 실행해 주세요' };
    }
    try {
      const result = await window.pywebview.api[name](...args);
      return result === undefined || result === null ? { ok: true } : result;
    } catch (err) {
      const detail = String((err && err.message) || err);
      try { console.error('[bridge] ' + name + ' failed:', detail); } catch (e) { /* ignore */ }
      return { ok: false, message: prettyError(detail), detail };
    }
  }
  AL.call = call;

  /* ------------------------------------------------------------------ 진행 표시 */
  let busyTimer = null;
  let busySuppressed = false;   // 중지 직후엔 백엔드 진행 콜백이 표시를 되살리지 않게
  function busy(on, label) {
    const el = $('#busy');
    if (!el) return;
    clearTimeout(busyTimer);
    if (on) {
      busySuppressed = false;
      const l = $('#busy-label');
      const c = $('#busy-count');
      if (l) l.textContent = label || '전적을 불러오는 중…';
      if (c) c.textContent = '';
      el.classList.add('show');
      busyTimer = setTimeout(() => el.classList.remove('show'), 120000);
    } else {
      el.classList.remove('show');
    }
  }
  window.__alProgress = function (done, total, label) {
    if (busySuppressed) return;
    const el = $('#busy');
    if (!el || !el.classList.contains('show')) {
      if (total && done >= total) return;
      busy(true, label || '전적을 불러오는 중…');
    }
    const c = $('#busy-count');
    if (c) c.textContent = total ? ` ${done} / ${total}` : '';
    const l = $('#busy-label');
    if (l && label) l.textContent = label;
  };

  /* ==================================================================
     v2.2.11 — 조회 중지(✕)
     긴 조회(병영수첩·순위표·계정 확인)는 화면이 토큰을 하나 만들어 보낸다.
     중지하면 ①대기 표시를 바로 끄고 ②늦게 온 응답은 통째로 버리고
     ③백엔드에 취소를 알려(op.token) 남은 넥슨 호출을 멈춘다.
     ================================================================== */
  let busyOp = null;
  let busySeq = 0;

  function opStart(label) {
    const op = { id: ++busySeq, label: String(label || ''), cancelled: false,
                 token: 'op' + Date.now().toString(36) + '-' + busySeq };
    busyOp = op;
    busySuppressed = false;
    busy(true, op.label);
    const el = $('#busy');
    if (el) { el.classList.add('cancellable'); el.dataset.op = op.token; }
    return op;
  }

  function opEnd(op) {
    if (op && busyOp === op) busyOp = null;
    if (busyOp) return;
    busy(false);
    const el = $('#busy');
    if (el) { el.classList.remove('cancellable'); delete el.dataset.op; }
  }

  function opCancelled(op) {
    return !!(op && op.cancelled);
  }

  async function cancelBusy(quiet) {
    const op = busyOp;
    busyOp = null;
    busySuppressed = true;
    busy(false);
    const el = $('#busy');
    if (el) { el.classList.remove('cancellable'); delete el.dataset.op; }
    if (!op) return false;
    op.cancelled = true;
    let res = null;
    try { res = await call('cancel_task', op.token); } catch (err) { /* 중지 알림 실패는 무시 */ }
    /* v2.2.11 — 백엔드가 "그 토큰은 이미 끝났다"고 하면 저장까지 끝났을 수 있다.
       늦은 응답을 기다리지 않고 상태만 한 번 맞촌다.  pending(조회 시작 전)이면
       그 조회는 곧 취소로 끝나므로 받지 않는다. */
    if (res && res.ok && res.cancelled !== true && res.pending !== true) {
      await syncStateQuietly();
    }
    if (!quiet) toast('✕ 조회를 중지했습니다', true, 2000);
    return true;
  }
  AL.cancelBusy = cancelBusy;

  /* v2.2.11 — 중지했지만 백엔드 조회가 **이미 저장까지 끝낸** 경우.
     늦은 응답 본문은 쓰지 않는다(사용자가 멈춘 화면은 그대로).  다만 백엔드는
     저장을 마쳤으므로 화면만 옛 값으로 남으면 다음 동작에서 어긋난다 —
     `state` 를 한 번만 다시 받아 맞춘다.  `cancelled:true` 면 백엔드도 멈춘
     것이라 아무 것도 받지 않는다. */
  let stateSyncAt = 0;
  async function syncStateQuietly() {
    const now = Date.now();
    if (now - stateSyncAt < 800) return;   // 두 경로(취소 응답·늦은 응답)가 겹칠 때 한 번만
    stateSyncAt = now;
    try {
      const res = await call('get_state');
      if (res && res.ok && res.state) applyState(res.state);
    } catch (err) { /* 맞추기 실패는 조용히 — 다음 갱신에서 다시 맞춘다 */ }
  }

  async function syncAfterDiscard(result) {
    if (!result || result.ok !== true || result.cancelled === true) return;
    await syncStateQuietly();
  }

  /* ==================================================================
     STATE → 기존 index.html 렌더러에 반영
     ================================================================== */
  const fmtLabel = (iso) => {
    if (!iso) return '—';
    const s = String(iso);
    if (s.length >= 16) return s.replace('T', ' ').slice(5, 16);
    return s;
  };
  const mdLabel = (iso) => String(iso || '').slice(5).replace('-', '.');



  /* 서버 rec → 화면 rec (오늘 내 점수 포함) */


  /* v2.2.8 — 로그인 필수 게이트 ---------------------------------------
     로그인 전에는 auth-mask 를 사용자가 닫을 수 없다(✕·닫기·바깥 클릭·ESC 무시).
     그만 쓰려는 사람은 모달 아래 '프로그램 종료' 로 앱을 끝낸다. */
  function authSignedIn() {
    const acc = (AL.state || {}).account || {};
    return !!acc.signed_in;
  }
  AL.authSignedIn = authSignedIn;

  function setAuthGate(on) {
    AL.authGate = !!on;
    const mask = $('#auth-mask');
    if (mask) mask.classList.toggle('gate', !!on);
  }
  AL.setAuthGate = setAuthGate;

  /* ==================================================================
     v2.2.10 — 업데이트 내역(패치노트)
     로그인한 뒤 새 버전의 내역을 아직 안 봤으면 홈에서 한 번 띄운다.
     문구는 날짜 · 버전 · 한 줄 — 사용자 요청대로 줄줄 쓰지 않는다.
     새 버전을 낼 때는 맨 위에 한 줄만 더하면 된다.
     ================================================================== */
  const PATCHNOTES = [
    { date: '12/04', ver: 'v2.2.12', what: '서든 실행·해상도 전환 때 창이 멈추던 문제 · 로그인 창에서도 창 이동·최소화·닫기 · 연결 실패 안내' },
    { date: '12/04', ver: 'v2.2.11', what: '내 계정 2·3번 칸 비우기(✕) · 계정 칸 편집 오류 수정 · 조회 중지(✕) 안정화' },
    { date: '12/03', ver: 'v2.2.10', what: '10인 매치 OCR 팝업 자동 탐지(해상도·화면 배치 변화 대응) · 업데이트 내역 안내' },
    { date: '12/03', ver: 'v2.2.9', what: '가입 시 서든 닉네임 필수 확인 · 한/한자 1글자 지원 · 대기실 5인 최근 50판 맵 집계 · 창 축소 비율 유지' },
    { date: '12/02', ver: 'v2.2.8', what: '회원 로그인 필수 게이트 · 선택 재조회 OCR 자동 개선 수집' },
    { date: '12/01', ver: 'v2.2.2~v2.2.7', what: 'PaddleOCR 한국어 엔진 기본 탑재 · 10인 보드 1화면 정리 · 팀별 ACE 뱃지 · 설정창 개편' },
    { date: '11/30', ver: 'v2.1.3~v2.1.5', what: 'PC방 로그인 유지 선택(보안) · 클라우드 기록 유실 방지 · F8 폴더 감시 안정화' },
    { date: '11/28', ver: 'v2.1.0~v2.1.2', what: 'F8 스크린샷 자동 분석 & 매치 보드 출시 · 닉네임 교차 검증' },
    { date: '11/27', ver: 'v2.0.0', what: '서든어택 전용(병영수첩·스카우팅·그래픽/핑/사플 최적화) 전면 개편' },
  ];
  const PN_KEY = 'sa_patchnotes_seen_v2210';   // localStorage 키(같은 이름 유지)

  function pnVersion() {
    const v = (((AL.state || {}).meta || {}).version) || '';
    return String(v || '2.2.12').replace(/^v/, '');
  }

  /* 본 적 있는 버전 — localStorage(화면)와 설정(data.json) 둘 다 본다.
     file:// 처럼 localStorage 가 막힌 환경에서도 두 번 뜨지 않게. */
  function pnSeen() {
    let local = '';
    try { local = localStorage.getItem(PN_KEY) || ''; } catch (e) { local = ''; }
    const saved = ((AL.state || {}).settings || {}).patchnotes_seen;
    return { local: String(local).replace(/^v/, ''), saved: String(saved || '').replace(/^v/, '') };
  }

  function pnUnseen() {
    const cur = pnVersion();
    const seen = pnSeen();
    return seen.local !== cur && seen.saved !== cur;
  }

  function markPatchNotesSeen() {
    const cur = pnVersion();
    try { localStorage.setItem(PN_KEY, cur); } catch (e) { /* 저장 못 하는 환경 */ }
    AL.state = AL.state || {};
    AL.state.settings = Object.assign({}, AL.state.settings || {}, { patchnotes_seen: cur });
    if (AL.real) { try { call('save_settings', { patchnotes_seen: cur }); } catch (e) { /* 로그아웃 상태 등 */ } }
  }

  function renderPatchNotes() {
    const box = $('#pn-list');
    if (!box) return;
    const cur = pnVersion();
    box.innerHTML = PATCHNOTES.map((row, i) => {
      const isNew = i === 0 && String(row.ver).replace(/^v/, '') === cur;
      return `<div class="pn-row${isNew ? ' new' : ''}">`
        + `<div class="pn-when"><b>${esc(row.date)}</b><span class="pn-ver">${esc(row.ver)}</span></div>`
        + `<div class="pn-what">${esc(row.what)}${isNew ? '<em class="pn-new">NEW</em>' : ''}</div>`
        + '</div>';
    }).join('');
    const sub = $('#pn-sub');
    if (sub) sub.textContent = `지금 v${cur} · 고친 것만 날짜별로 짧게`;
  }

  function openPatchNotes() {
    renderPatchNotes();
    const mask = $('#patchnotes-mask');
    if (mask) mask.classList.add('show');
  }
  AL.openPatchNotes = openPatchNotes;

  function closePatchNotes() {
    const mask = $('#patchnotes-mask');
    if (mask) mask.classList.remove('show');
    markPatchNotesSeen();
  }
  AL.closePatchNotes = closePatchNotes;
  AL.patchNotes = PATCHNOTES;

  /* 로그인 뒤 · 다른 창이 없을 때 · 아직 안 본 버전일 때 한 번만.
     로그인 전(auth-mask)이나 온보딩·업데이트 창이 떠 있으면 절대 먼저 뜨지 않는다. */
  function maybeShowPatchNotes(st) {
    if (!AL.real || !st || AL.pnShown) return;
    if (!authSignedIn()) return;
    if ((st.onboarding || {}).needed) return;
    if ($$('.mask.show').length) return;
    if (!pnUnseen()) return;
    AL.pnShown = true;
    setTimeout(() => {
      if ($$('.mask.show').length) { AL.pnShown = false; return; }
      openPatchNotes();
    }, 700);
  }
  AL.maybeShowPatchNotes = maybeShowPatchNotes;

  /* v1.3.0 — 기록 한 건의 종합 점수 (0~3,600) · 저장된 원점수를 게임 기준값으로 환산 */
  const GAME_REF = { kovak: 200, aimlab: 100000 };
  const AREA_KEYS = ['precision', 'wide', 'micro', 'track', 'switch'];

  let digestShown = false;
  /* v1.0.1 (#10) — 로그인(앱) 상태인데 내 서든 닉네임이 없으면 홈에서 바로 연결 팝업 */
  function maybeShowNickLink(st) {
    if (!AL.real || !st) return;
    if (AL.nickLater || AL.nickAutoShown) return;
    if (!(st.account || {}).signed_in) return;   /* 게스트는 로그인 안내가 먼저 */
    if (AL.peek) return;
    const nick = String(((st.nexon || {}).nickname) || ((st.settings || {}).nickname) || '').trim();
    const hasBarracks = !!(st.barracks && (st.barracks.nickname || (st.barracks.basic || {}).name));
    if (nick || hasBarracks) return;
    if ((st.onboarding || {}).needed) return;   // 첫 실행 온보딩이 먼저다
    const modalOpen = $$('.mask.show').some((m) => m.id !== 'nick-mask');
    if (modalOpen) return;
    setTimeout(() => { if (!AL.nickLater) openNickLink(true); }, 500);
  }

  /* v2.0.1 — 예전에는 로그인 안내 모달이 아예 뜨지 않았다(auto 호출 누락).
     이제는 앱 실행 후 한 번, 로그인 안 되어 있으면 로그인/회원가입 모달을 띄운다.
     - 첫 실행 온보딩이 먼저 필요하면 건너뛴다
     - 사용자가 한 번 닫으면 이번 실행 동안은 다시 띄우지 않는다 */
  function maybeShowLogin(st) {
    if (!AL.real || !st || AL.authAutoShown) return;
    const acc = st.account || {};
    if (acc.signed_in) return;
    /* v2.2.8 — 로그인 필수 게이트.  첫 실행 온보딩보다 로그인이 먼저다.
       (온보딩은 로그인 뒤 applyState 가 이어서 띄운다) */
    /* v2.0.7 — 요약 팝업을 한 번 봤다는 이유로 로그인 안내를 영영 건너뛰지 않는다.
       팝업이 떠 있으면 아래 blocking 검사가 막고, 닫히면 afterMaskClosed 가 다시 부른다. */
    const blocking = $$('.mask.show').some((m) => m.id !== 'auth-mask');
    if (blocking) return;
    AL.authAutoShown = true;
    setTimeout(() => {
      if (AL.authLater) return;
      const stillOpen = $$('.mask.show').some((m) => m.id !== 'auth-mask');
      if (stillOpen) return;
      openAuth('login');
    }, 650);
  }

  /* ==================================================================
     v2.0.8 — 창 안 자체 배너 (우측 160×600 · 하단 2칸 나란히 각 667×90 · v2.0.9 우하단 끝까지)
     ================================================================== */
  const AD_TAGS = { rail: '세로', bottom_left: '가로', bottom_right: '가로' };

  function adSoft(hex) {
    const text = String(hex || '#FF4655').replace('#', '');
    const full = text.length === 3 ? text.split('').map((c) => c + c).join('') : text;
    const num = parseInt(full || 'FF4655', 16);
    const r = (num >> 16) & 255, g = (num >> 8) & 255, b = num & 255;
    return { soft: `rgba(${r},${g},${b},.22)`, line: `rgba(${r},${g},${b},.42)` };
  }

  function adVars(item) {
    const tone = adSoft(item && item.accent);
    return `--ad-accent:${escAttr(item && item.accent || '#FF4655')};`
      + `--ad-soft:${tone.soft};--ad-line:${tone.line};`;
  }

  function adRailHTML(item) {
    if (!item) return '<div class="ad-empty"></div>';
    const img = item.image
      ? `<img class="ad-img" src="${escAttr(item.image)}" alt="" loading="lazy">` : '';
    const tag = item.house ? '' : '<span class="ad-tag">AD</span>';
    const points = (item.points || []).map(
      (p) => `<span class="ad-pt"><i></i>${esc(p)}</span>`).join('');
    const stats = (item.stats || []).map(
      (row) => `<span class="ad-stat"><b>${esc(row.v)}</b><i>${esc(row.l)}</i></span>`).join('');
    return `<button class="ad-card" type="button" style="${adVars(item)}"
        data-ad-id="${escAttr(item.id)}" data-ad-url="${escAttr(item.url)}" data-ad-house="${item.house ? '1' : ''}"
        title="${escAttr(item.title)}">
      ${img}${tag}
      <span class="ad-in">
        <span class="ad-head">
          <span class="ad-mark">${esc(item.kicker || (item.house ? 'SA LABS' : 'SPONSORED'))}</span>
          <span class="ad-title">${esc(item.title)}</span>
          ${item.sub ? `<span class="ad-sub">${esc(item.sub)}</span>` : ''}
        </span>
        ${points ? `<span class="ad-points">${points}</span>` : ''}
        ${stats ? `<span class="ad-stats">${stats}</span>` : ''}
        <span class="ad-art" aria-hidden="true">
          <svg viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="0.9">
            <path d="M16 2.6l11.6 6.7v13.4L16 29.4 4.4 22.7V9.3z"/>
            <circle cx="16" cy="16" r="5.2" opacity=".75"/>
            <circle cx="16" cy="16" r="1.7" fill="currentColor" stroke="none"/>
            <path d="M16 5.6v4.4M16 22v4.4M5.6 16H10M22 16h4.4" stroke-linecap="round" opacity=".7"/>
          </svg>
        </span>
        <span class="ad-mid">
          ${item.body ? `<span class="ad-body">${esc(item.body)}</span>` : ''}
          <span class="ad-note">${esc(item.note || (item.house ? '서든어택 유저 전용 도구' : ''))}</span>
        </span>
        <span class="ad-cta">${esc(item.cta || '자세히 보기')}<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M5 12h13M13 6l6 6-6 6"/></svg></span>
        ${item.email ? `<span class="ad-foot">${esc(item.email)}</span>` : ''}
      </span>
    </button>`;
  }

  function adBottomHTML(item, slot) {
    if (!item) return '<div class="ad-empty"></div>';
    const img = item.image
      ? `<img class="ad-img" src="${escAttr(item.image)}" alt="" loading="lazy">` : '';
    const tag = item.house ? '' : '<span class="ad-tag">AD</span>';
    return `<button class="ad-card" type="button" style="${adVars(item)}"
        data-ad-id="${escAttr(item.id)}" data-ad-slot="${escAttr(slot || item.slot || 'bottom_left')}"
        data-ad-url="${escAttr(item.url)}" data-ad-house="${item.house ? '1' : ''}"
        title="${escAttr(item.title)}">
      ${img}${tag}
      <span class="ad-in">
        <span style="min-width:0">
          <span class="ad-title" style="display:block">${esc(item.title)}</span>
          ${item.sub ? `<span class="ad-sub" style="display:block">${esc(item.sub)}</span>` : ''}
        </span>
        <span class="ad-right">
          ${item.email ? `<span class="ad-mail">${esc(item.email)}</span>` : ''}
          <span class="ad-cta">${esc(item.cta || '문의하기')}<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M5 12h13M13 6l6 6-6 6"/></svg></span>
        </span>
      </span>
    </button>`;
  }

  function renderBanners(st) {
    const ad = (st && st.banners) || {};
    const rail = $('#ad-rail-slot');
    const bottom = $('#ad-bottom-slot');
    if (!rail && !bottom) return;
    const left = (ad.bottom_left || [])[0];
    const right = (ad.bottom_right || [])[0];
    const visible = ad.visible !== false
      && (ad.rail || []).length + (left ? 1 : 0) + (right ? 1 : 0) > 0;
    document.body.classList.toggle('ad-off', !visible);
    if (!visible) { if (rail) rail.innerHTML = ''; if (bottom) bottom.innerHTML = ''; return; }
    AL.ads = { rail: ad.rail || [], bottom_left: left ? [left] : [],
               bottom_right: right ? [right] : [], railIndex: 0 };
    if (rail) rail.innerHTML = adRailHTML(AL.ads.rail[0]);
    if (bottom) bottom.innerHTML = adBottomHTML(left, 'bottom_left') + adBottomHTML(right, 'bottom_right');
    countImpressions();
    if (AL.ads.rail.length > 1 && !AL.adTimer) {
      AL.adTimer = setInterval(() => {
        if (!AL.ads || !AL.ads.rail.length) return;
        AL.ads.railIndex = (AL.ads.railIndex + 1) % AL.ads.rail.length;
        const box = $('#ad-rail-slot');
        if (box) { box.innerHTML = adRailHTML(AL.ads.rail[AL.ads.railIndex]); countImpressions(); }
      }, 18000);
    }
  }
  AL.renderBanners = renderBanners;

  function countImpressions() {
    if (!AL.real || !AL.ads) return;
    const ids = [];
    const first = AL.ads.rail[AL.ads.railIndex || 0];
    if (first && first.id) ids.push(first.id);
    [AL.ads.bottom_left[0], AL.ads.bottom_right[0]].forEach((item) => {
      if (item && item.id) ids.push(item.id);
    });
    AL.adSeen = AL.adSeen || {};
    const fresh = ids.filter((id) => id && !AL.adSeen[id]);
    if (!fresh.length) return;
    fresh.forEach((id) => { AL.adSeen[id] = 1; });
    try { call('banner_impression', fresh); } catch (err) { /* 카운터 실패는 무해 */ }
  }

  async function adClick(card) {
    if (!card) return;
    const id = card.dataset.adId || '';
    const url = card.dataset.adUrl || '';
    const house = card.dataset.adHouse === '1';
    if (AL.real) {
      try {
        const res = await call('banner_click', id, house ? '' : url);
        if (res && res.house) return openPartner();
        if (res && res.url) {
          if (!res.opened) call('open_external', res.url);
          return;
        }
        /* 브리지 응답이 없으면 아래 폴백으로 (자사 배너는 문의 창구) */
      } catch (err) { /* 아래 폴백 */ }
    }
    if (house) return openPartner();
    if (url) call('open_external', url);
  }

  /* ==================================================================
     v2.0.7 — 시스템 최적화: 네트워크 핑 · 사플 EQ
     ================================================================== */
  const NET_LABELS = { tcp: 'TCP ACK · Nagle 끄기', throttle: '네트워크 스로틀링 해제',
    priority: '서든 CPU 우선순위 높음', nic: '랜카드 절전 끄기' };

  function tweakRow(label, done, right) {
    return '<span class="tw-row' + (done ? ' on' : '') + '"><i class="dot"></i>'
      + esc(label) + '<b>' + esc(right) + '</b></span>';
  }

  function renderTweaks(st) {
    const net = (st && st.netopt) || {};
    const nvState = ((st && st.home) || {}).nvidia || {};
    const rows = $('#net-rows');
    const counts = net.counts || {};
    if (rows && !net.pending) {
      rows.innerHTML = Object.keys(NET_LABELS).map((key) => {
        const c = counts[key] || [0, 0];
        const done = c[1] > 0 && c[0] === c[1];
        return tweakRow(NET_LABELS[key], done, c[1] ? `${c[0]}/${c[1]}` : '—');
      }).join('');
    }
    const chip = $('#net-chip');
    if (chip) {
      chip.textContent = !net.supported ? '윈도우 전용'
        : net.pending ? '확인 중' : (net.applied ? '적용됨' : '적용 전');
      chip.className = 'ustate' + (net.applied ? ' on' : (net.supported ? ' warn' : ''));
    }
    const note = $('#net-note');
    if (note) {
      note.textContent = net.applied
        ? '적용됨 · 재부팅하면 확실히 반영됩니다 · 원상 복구는 백업으로'
        : '적용 전 값은 자동 백업 · 재부팅 후 확실히 반영';
    }

    const au = (st && st.audioeq) || {};
    const apo = au.apo || {};
    const loud = au.loudness || {};
    const eqRows = $('#eq-rows');
    if (eqRows && !au.pending) {
      const devices = (loud.devices || []).length;
      eqRows.innerHTML = tweakRow('Equalizer APO',
        !!apo.installed, apo.installed ? (apo.preset ? '프리셋 적용' : '설치됨') : '없음')
        + tweakRow('윈도우 음량 균등화', !!loud.applied,
          loud.applied ? '적용됨' : (devices ? `출력 ${devices}개` : '장치 없음'));
    }
    const eqChip = $('#eq-chip');
    if (eqChip) {
      eqChip.textContent = !au.supported ? '윈도우 전용'
        : au.pending ? '확인 중' : (au.active ? '적용됨' : (apo.installed ? 'APO 감지' : '적용 전'));
      eqChip.className = 'ustate' + (au.active ? ' on' : (au.supported ? ' warn' : ''));
    }
    const nvLast = $('#nv-last');
    if (nvLast) {
      const changes = (((st && st.utils) || {}).last_changes || {});
      const rows = (changes.rows || []).slice(0, 4);
      if (rows.length) {
        nvLast.innerHTML = '<div class="nl-hd">마지막 적용에서 바뀐 값</div>' + rows.map((r) => {
          const before = r.label_before || r.before || '—';
          const after = r.label_after || r.after || '—';
          return '<div class="nl-row"><b>' + esc(r.name || r.id || '') + '</b><i>' + esc(before) + '</i>'
            + '<em>' + esc(after) + '</em></div>';
        }).join('');
      } else {
        nvLast.innerHTML = '<div class="nl-row"><b>변경 내역 없음</b><i>적용하면 바뀐 값이 여기에 남습니다</i></div>';
      }
    }

    const sumNv = $('#sum-nv');
    if (sumNv) sumNv.textContent = nvState.applied ? (nvState.label || '적용됨') : '적용 전';
    const sumNet = $('#sum-net');
    if (sumNet) {
      const done = Number(net.done || 0), total = Number(net.total || 0);
      sumNet.textContent = total ? (done === total ? `적용됨 ${done}/${total}` : `${done}/${total}`) : '—';
    }
    const sumEq = $('#sum-eq');
    if (sumEq) sumEq.textContent = au.active ? '적용됨' : (apo.installed ? 'APO 감지' : '적용 전');

    const eqNote = $('#eq-note');
    if (eqNote) {
      eqNote.textContent = apo.preset
        ? 'Equalizer APO 프리셋 적용됨 · 해제하면 원본 config 로 되돌립니다'
        : apo.installed
          ? 'Equalizer APO 감지됨 · 사플 EQ 적용을 누르면 2~6kHz 프리셋을 넣습니다'
          : 'Equalizer APO 가 없으면 윈도우 음량 균등화 값으로 적용합니다 (원본 자동 백업)';
    }
  }
  AL.renderTweaks = renderTweaks;

  async function netAction(kind) {
    if (!AL.real) return toast('앱(.exe)에서 적용할 수 있습니다', false);
    busy(true, kind === 'apply' ? '네트워크 최적화 적용 중…' : '네트워크 설정 복구 중…');
    const fn = kind === 'apply' ? 'apply_net_opt' : 'restore_net_opt';
    let res = await call(fn, false);
    if (res && (res.can_elevate || res.needs_admin)) {
      busy(true, '관리자 권한을 요청합니다 · UAC 창을 승인해 주세요');
      const up = await call(fn, true);
      if (up && up.elevated) res = await call('wait_netopt_result', 45);
      else res = up || res;
    }
    busy(false);
    if (res && res.state) applyState(res.state);
    toast((res && res.message) || (res && res.ok ? '완료했습니다' : '적용하지 못했습니다'),
      !!(res && res.ok), 6200);
  }

  async function eqAction(kind) {
    if (kind === 'sound') {
      const r = AL.real ? await call('open_sound_panel') : null;
      return toast((r && r.message) || '사운드 속성 창을 열었습니다', !!(r && r.ok));
    }
    if (!AL.real) return toast('앱(.exe)에서 적용할 수 있습니다', false);
    busy(true, kind === 'apply' ? '사플 EQ 적용 중…' : '사플 EQ 되돌리는 중…');
    const fn = kind === 'apply' ? 'apply_audio_eq' : 'remove_audio_eq';
    let res = await call(fn, false);
    if (res && (res.can_elevate || res.needs_admin)) {
      busy(true, '관리자 권한을 요청합니다 · UAC 창을 승인해 주세요');
      const up = await call(fn, true);
      if (up && up.elevated) res = await call('wait_audioeq_result', 45);
      else res = up || res;
    }
    busy(false);
    if (res && res.state) applyState(res.state);
    toast((res && res.message) || (res && res.ok ? '완료했습니다' : '적용하지 못했습니다'),
      !!(res && res.ok), 6800);
  }

  function bindTweaks() {
    document.addEventListener('click', (e) => {
      const t = e.target.closest ? e.target.closest('#net-apply, #net-restore, #eq-apply, #eq-remove, #eq-sound') : null;
      if (!t) return;
      e.preventDefault();
      if (t.id === 'net-apply') netAction('apply');
      else if (t.id === 'net-restore') netAction('restore');
      else if (t.id === 'eq-apply') eqAction('apply');
      else if (t.id === 'eq-remove') eqAction('remove');
      else if (t.id === 'eq-sound') eqAction('sound');
    });
  }

  function openPartner() {
    const mask = $('#partner-mask');
    if (mask) mask.classList.add('show');
  }
  AL.openPartner = openPartner;

  /* v2.0.7 — 다른 팝업(요약·온보딩·업데이트·설정)이 닫힌 직후 로그인 안내를 이어 띄운다. */
  const LOGIN_AFTER_MASKS = ['digest-mask', 'onb-mask', 'update-mask', 'settings-mask',
    'compare-mask', 'guide-mask', 'nick-mask', 'balance-mask', 'changes-mask'];
  function afterMaskClosed(id) {
    if (!id || LOGIN_AFTER_MASKS.indexOf(id) < 0) return;
    setTimeout(() => {
      if ($$('.mask.show').some((m) => m.id !== 'auth-mask')) return;
      maybeShowLogin(AL.state || {});
      maybeShowPatchNotes(AL.state || {});
    }, 420);
  }
  AL.afterMaskClosed = afterMaskClosed;

  function maybeShowDigest() {
    const d = AL.state && AL.state.digest;
    if (!d || !d.show || digestShown) return;
    if (AL.peek) return;
    if (AL.suppressDigest) return;   // 계정 전환·설정 저장처럼 화면만 갱신할 때는 띄우지 않는다
    if (AL.suppressDigestUntil && Date.now() < AL.suppressDigestUntil) return;
    digestShown = true;
    if (typeof renderDigest === 'function') renderDigest(d);
    const mask = $('#digest-mask');
    if (mask) mask.classList.add('show');
  }

  function applyTheme(key) {
    const theme = ['coral', 'ice', 'gold'].includes(String(key)) ? String(key) : 'coral';
    document.documentElement.setAttribute('data-theme', theme);
    AL.theme = theme;
  }

  /* v2.2.9 — 창이 기본 레이아웃(1280×780)보다 작아지면(듀얼모니터 세로 배치 등)
     화면 전체를 **비율 그대로** 줄인다.  body{zoom:var(--ui)} 가 이미 있으므로
     이 값만 내리면 좌측 레일·본문·하단/우측 광고 4개가 같은 비율로 남는다. */
  const FIT_W = 1280, FIT_H = 780;
  function fitWindowZoom() {
    const iw = Number(window.innerWidth) || FIT_W;
    const ih = Number(window.innerHeight) || FIT_H;
    const raw = Math.min(iw / FIT_W, ih / FIT_H);
    const zoom = Math.max(0.4, Math.min(1, raw));
    document.documentElement.style.setProperty('--ui', String(Math.round(zoom * 1000) / 1000));
    return zoom;
  }
  AL.fitWindowZoom = fitWindowZoom;

  function applyUiScale(px) {
    /* v2.0.7 — 100% 고정 (사용자 요청 · 설정 UI 숨김).  예전 저장값이 남아 있어도 무시한다.
       v2.2.9 — 창이 기본 레이아웃보다 작으면 비율 유지 축소로 넘긴다. */
    if (window.innerWidth >= FIT_W && window.innerHeight >= FIT_H) {
      document.documentElement.style.setProperty('--ui', '1');
    } else {
      fitWindowZoom();
    }
    AL.uiScale = 100;
  }

  /* v2.0.9 — 렌더러 하나가 터져도 화면 전체(스플래시·부팅)가 멈추지 않게 한다. */
  function safeRender(label, fn) {
    try {
      return fn();
    } catch (err) {
      try { console.error('[render] ' + label + ' 실패', err); } catch (e) { /* ignore */ }
      return undefined;
    }
  }
  AL.safeRender = safeRender;

  function applyState(st) {
    if (!st) return;
    AL.state = st;
    applyTheme(st.theme || 'coral');
    if (st.ui_scale) applyUiScale(st.ui_scale);
    const meta = st.meta || {};
    const set = st.settings || {};
    const home = st.home || {};
    AL.meta = meta;
    safeRender('accounts', () => renderAccounts(st));
    safeRender('banners', () => renderBanners(st));
    safeRender('tweaks', () => renderTweaks(st));
    /* 설정창 닉네임 칸을 현재 계정과 맞춘다 (입력 중이면 건드리지 않는다). */
    syncNickInputs(String(home.nickname || (st.nexon || {}).nickname || set.nickname || '').trim());

    /* ---------- 상단 · 사이드바 ---------- */
    const nick = String(home.nickname || (st.nexon || {}).nickname || set.nickname || '').trim();
    if (nick) ME = nick;
    const pfName = $('#pf-name');
    if (pfName) pfName.textContent = nick || '닉네임 미등록';
    const avatar = $('#pf-avatar');
    if (avatar && nick) {
      const letter = nick.charAt(0).toUpperCase();
      if (avatar.firstChild && avatar.firstChild.nodeType === 3) avatar.firstChild.nodeValue = letter;
      else avatar.insertBefore(document.createTextNode(letter), avatar.firstChild);
    }
    const pillText = $('#tb-pill-text');
    if (pillText) {
      const nx = st.nexon || {};
      const pillEl = $('#tb-pill');
      if (pillEl) pillEl.classList.remove('off');   /* v2.2.12 — 부팅 실패 표시 해제 */
      const viaProxy = nx.endpoint === 'proxy' || (!nx.connected && !!nx.proxy);
      pillText.textContent = nx.connected ? 'NEXON API 연결됨'
        : viaProxy ? 'NEXON API 연결됨 · 프록시'
        : 'NEXON API 연결 안 됨';
    }
    const sync = $('#sync-line');
    if (sync) {
      const cloud = st.cloud || {};
      sync.innerHTML = cloud.signed_in
        ? `<span class="pulse"></span>로그인 · ${fmtLabel(cloud.last_sync) === '—' ? '동기화 전' : '마지막 ' + fmtLabel(cloud.last_sync)}`
        : `<span class="pulse"></span>자동 저장 · ${fmtLabel(meta.now)}`;
    }
    const clanEl = $('#pf-clan');
    if (clanEl) clanEl.textContent = ((st.barracks || {}).basic || {}).clan && (st.barracks || {}).basic.clan !== '-'
      ? `${st.barracks.basic.clan} 클랜` : '클랜 없음';
    const rank = home.rank || {};
    const solo = rank.solo || {};
    if (solo.rp > 0) {
      const rn = $('#pf-rank-name'); if (rn) rn.textContent = `솔로 ${solo.name || solo.band}`;
      const rp = $('#pf-rp'); if (rp) rp.textContent = `${n0(solo.rp)} RP`;
      const bar = $('#pf-bar-i'); if (bar) bar.style.width = `${Math.max(0, Math.min(100, Number((solo.progress || {}).pct || 0))).toFixed(1)}%`;
      const lo = $('#pf-cap-lo'); if (lo) lo.textContent = n0((solo.progress || {}).start || 0);
      const hi = $('#pf-cap-hi'); if (hi) hi.textContent = (solo.progress || {}).next ? `${n0((solo.progress || {}).end)}` : 'MAX';
    } else {
      const rn = $('#pf-rank-name'); if (rn) rn.textContent = '전적 미연동';
      const rp = $('#pf-rp'); if (rp) rp.textContent = '언랭크';
    }

    /* ---------- 공통 데이터 ---------- */
    const barracks = st.barracks || null;
    MAPS = (barracks && barracks.maps) || [];
    GOALS = (st.goals || []).map((g) => ({
      label: g.label, target: g.target || '', cur: g.cur, tgt: g.tgt, unit: g.unit || '',
      gap: g.gap, gaptxt: g.gaptxt
    }));
    MEMBERS = (st.leaderboard || []).map((m) => ({ ...m }));
    if (!MEMBERS.length && nick) {
      MEMBERS.push({ name: nick, me: true, clan: ((barracks || {}).basic || {}).clan || '친구', weapon: 'sniper',
        solo: 0, party: null, kd: null, dmg: null, win: null });
    }
    if (st.memos) { MEMOS = st.memos; AL.memos = st.memos; }
    if (Array.isArray(st.map_guides)) {
      MAP_GUIDES = {};
      st.map_guides.forEach((g) => { if (g && g.map) MAP_GUIDES[g.map] = g; });
    }
    if (st.digest) DIGEST = st.digest;

    /* ---------- 유틸 ---------- */
    const utils = st.utils || {};
    const nv = utils.mode;
    UTIL.rifle = nv === 'rifle';
    UTIL.sniper = nv === 'sniper';
    UTIL.alias = !!utils.alias;
    if (typeof utils.accel === 'boolean') UTIL.accel = utils.accel;
    UTIL.backups = (utils.backups || []).length;
    AL.utils = utils;
    const bkMembers = $('#bk-members');
    if (bkMembers) bkMembers.textContent = `${n0((st.leaderboard || []).length)}명`;
    const lbMe = $('#lb-me-name');
    if (lbMe) lbMe.textContent = nick || '—';

    /* ---------- 다시 그리기 (v2.0.9 — 한 렌더러가 터져도 나머지는 그린다) ---------- */
    safeRender('refreshAll', refreshAll);
    safeRender('utils', () => renderUtilsState(utils));
    safeRender('barracks', () => (AL.peek ? renderPeek() : renderBarracks(barracks, st)));
    safeRender('settings', () => renderSettings(st));
    safeRender('account', () => renderAccount(st));
    safeRender('cloud', () => renderCloudState(st));
    safeRender('util recent', () => renderUtilRecent(st));
    safeRender('notes', () => { if (typeof compactGrayNotes === 'function') compactGrayNotes(); });
    safeRender('update', () => renderUpdate(st.update));
    safeRender('tray', () => renderTray(st.tray));
    safeRender('digest', maybeShowDigest);
    safeRender('home', () => { if (typeof drawHome === 'function') drawHome(); });
    safeRender('onboarding', () => maybeShowOnboarding(st));
    safeRender('update gate', () => maybeShowUpdateGate(st));
    safeRender('login', () => {
      /* v2.2.8 — 로그아웃하면 게이트를 다시 세운다(이번 실행에서 이미 봤어도) */
      const signedNow = authSignedIn();
      if (!signedNow && AL.authWasSignedIn) { AL.authLater = false; AL.authAutoShown = false; }
      AL.authWasSignedIn = signedNow;
      if (signedNow && AL.authGate) setAuthGate(false);
      maybeShowLogin(st);
    });
    safeRender('patchnotes', () => maybeShowPatchNotes(st));
    const tbVer = $('#tb-ver');
    if (tbVer) tbVer.textContent = `v${pnVersion()}`;
    /* v2.2.9 — 서든 닉네임 연결 팝업(#nick-mask) 자동 오픈 제거.
       회원가입에서 닉네임을 필수로 받으므로 가입·로그인 직후 따로 띄우지 않는다.
       (수동 경로 — 설정 닉네임 칸 · 병영수첩 1·2·3 슬롯 · 온보딩 — 은 그대로 남는다) */
  }
  AL.applyState = applyState;

  /* ==================================================================
     대시보드 · 기타 렌더 보조
     ================================================================== */

  function renderUtilsState(utils) {
    if (utils && utils.last_changes) LAST_CHANGES = utils.last_changes;
    const points = (utils.points || []);
    const box = $('#nv-points');
    if (box) {
      box.innerHTML = points.length
        ? points.map((p) => `<div class="gi"><b>${esc(String(p.at || '').slice(11, 19) || '—')}</b>${esc(p.label || '설정 변경')}<i>복구 가능</i></div>`).join('')
        : '<div class="gi"><b>—</b>복구 지점이 없습니다<i>백업 없음</i></div>';
    }
    const backup = $('#nv-backup');
    if (backup) backup.textContent = points.length ? (String(points[0].at || '').slice(11, 19) || '—') : '—';
    const lbl = $('#bk-last');
    if (lbl) lbl.textContent = utils.last_backup_at ? String(utils.last_backup_at).replace('T', ' ').slice(0, 16) : '—';
    const rst = $('#bk-restore');
    if (rst) rst.textContent = utils.last_restore_at ? String(utils.last_restore_at).replace('T', ' ').slice(0, 16) : '—';
    const chip = $('#accel-chip');
    if (chip && typeof utils.accel !== 'boolean') {
      chip.className = 'ustate';
      chip.textContent = '확인 불가';
    }
  }

  function partyBand(rp) {
    const bands = [
      { min: 0, n: '언랭크', img: 'solo_100' },
      { min: 1600, n: '실버 III', img: 'party_10' },
      { min: 1800, n: '골드 I', img: 'party_10' },
      { min: 2000, n: '골드 II', img: 'party_10' },
      { min: 2200, n: '골드 III', img: 'party_10' },
      { min: 2400, n: '마스터 I', img: 'party_10' },
      { min: 2600, n: '마스터 II', img: 'party_11' },
      { min: 2800, n: '마스터 III', img: 'party_12' },
      { min: 3000, n: '그랜드마스터 I', img: 'party_13' },
      { min: 3200, n: '그랜드마스터 II', img: 'party_14' },
      { min: 3400, n: '그랜드마스터 III', img: 'party_15' },
      { min: 3600, n: '레전드', img: 'party_16' }
    ];
    let out = bands[0];
    bands.forEach((b) => { if ((rp || 0) >= b.min) out = b; });
    return out;
  }

  function rankCard(kind, tierRow) {
    const rp = Number((tierRow || {}).rp || 0);
    const band = kind === 'party' ? partyBand(rp) : bandOf(rp);
    /* v2.0.1 — 이름 우선. 별레전드·불레전드는 RP 컷이 없어 이름으로만 구분된다 */
    const name = (window.tierNameOf ? tierNameOf((tierRow || {}).name, rp, kind === 'party') : null)
      || (tierRow || {}).name || band.n;
    const mark = window.tierMark ? tierMark((tierRow || {}).name, rp, kind === 'party') : band.img;
    let start = 0;
    let end = 200;
    if (kind === 'party') {
      start = [1600, 1800, 2000, 2200, 2400, 2600, 2800, 3000, 3200, 3400, 3600].filter((v) => rp >= v).pop() || 0;
      end = start ? start + 200 : 1600;
    } else {
      start = band.min;
      const next = SOLO_BANDS.find((b) => b.min > start);
      end = next ? next.min : start + 200;
    }
    const pct = end > start ? Math.max(0, Math.min(100, ((rp - start) / (end - start)) * 100)) : 100;
    const remain = Math.max(0, end - rp);
    return `<div class="card rank">
      <div class="rank-emb"><img src="assets/${escAttr(mark)}.png" alt="${escAttr(name)}"></div>
      <div class="rank-body">
        <div class="rank-mode"><span class="mode">${kind === 'party' ? '랭크전 파티' : '랭크전 솔로'}</span>${kind === 'party' ? '2인 이상' : '개인전'}</div>
        <div class="rank-title ${kind === 'party' ? 'v2' : ''}"><h3>${name}</h3><span class="rp">${n0(rp)}<i>RP</i></span></div>
        <div class="rank-bar ${kind === 'party' ? 'gold' : ''}"><i style="width:${pct.toFixed(1)}%"></i></div>
        <div class="rank-foot"><span>${n0(start)} → ${n0(end)}</span><span class="need">다음 구간까지 <b>${n0(remain)} RP</b></span></div>
      </div>
    </div>`;
  }

  function renderCoach(barracks) {
    const list = $('#br-coach-list');
    const chip = $('#br-coach-chip');
    const sub = $('#br-coach-sub');
    if (!list) return;
    const tips = (barracks && barracks.play_coaching) || [];
    if (!tips.length) {
      list.innerHTML = `<div class="coach-row"><div class="ic">📊</div><div class="tx">
        <div class="t">코칭할 표본이 아직 없습니다</div>
        <div class="d">병영수첩 <b>전적 불러오기</b>를 누르면 최근 100판 승률·K/D·딜량·맵별 강약으로 바로 계산합니다.</div>
      </div></div>`;
      if (chip) { chip.textContent = '표본 없음'; chip.className = 'chip'; }
      return;
    }
    list.innerHTML = tips.map((t) => `
      <div class="coach-row ${t.tone || ''}">
        ${(function(){
          const head=String(t.title||'').split(' ')[0];
          const src=window.mapImg?window.mapImg(head):'';
          return src?`<div class="coach-map"><img src="${src}" alt=""></div>`:`<div class="ic">${t.icon || '🧭'}</div>`;
        })()}
        <div class="tx">
          <div class="t" title="${esc(t.title)}">${esc(t.title)}</div>
          <div class="d">${esc(t.text)}</div>
        </div>
      </div>`).join('');
    if (chip) {
      const stats = barracks.stats || {};
      chip.textContent = `최근 ${stats.games || 0}판 · ${tips.length}가지`;
      chip.className = 'chip amber';
    }
    if (sub) {
      const tier = barracks.tier || {};
      const solo = (tier.solo || {}).rp || 0;
      const party = (tier.party || {}).rp || 0;
      sub.textContent = `솔로 ${Number(solo).toLocaleString()} RP · 파티 ${Number(party).toLocaleString()} RP`
        + ' · 최근 100판 기준';
    }
  }
  AL.renderCoach = renderCoach;

  /* ==================================================================
     v2.0.0 · 회원(로그인·회원가입·비밀번호 찾기) · 요금제
     ================================================================== */
  function renderAccount(st) {
    const acc = (st && st.account) || {};
    const plan = acc.plan || {};
    const signed = !!acc.signed_in;
    const btn = $('#home-plan');
    if (btn) {
      btn.textContent = signed ? (plan.label || '무료') : '로그인';
      btn.classList.toggle('pro', plan.plan === 'pro');
      btn.title = signed ? `${acc.email || ''} · ${plan.plan === 'pro' ? 'PRO' : '무료'}` : '로그인 · 회원가입';
    }
    const sub = $('#home-account-sub');
    if (sub) sub.textContent = signed ? (acc.email || '로그인됨') : '로그인하면 다른 PC에서도 이어집니다';
    const chip = $('#home-account-st');
    if (chip) {
      chip.textContent = signed ? (plan.plan === 'pro' ? 'PRO' : '무료') : '로그인';
      chip.className = 'st ' + (plan.plan === 'pro' ? 'on' : '');
    }
    const quota = acc.quota || {};
    AL.quota = quota;
  }
  AL.renderAccount = renderAccount;

  const AUTH_LABEL = { login: ['로그인', '로그인'], signup: ['회원가입', '회원가입'], recover: ['비밀번호 찾기', '재설정 메일 보내기'] };

  function openAuth(mode) {
    const mask = $('#auth-mask');
    if (!mask) return;
    setAuthMode(mode || 'login');
    /* v2.2.8 — 로그인 전이면 게이트 모드: 닫기·✕ 숨김 + 종료 버튼 노출 */
    setAuthGate(!authSignedIn());
    mask.classList.add('show');
    const email = $('#auth-email');
    const st = AL.state || {};
    if (email && !email.value) email.value = ((st.account || {}).email || (st.cloud || {}).email || '');
    // v2.1.5 — PC방 공용 PC: 기본은 꺼짐. 지난번에 켰으면 그 선택을 보여준다.
    const keep = $('#auth-keep');
    if (keep) keep.checked = !!((st.cloud || {}).keep);
    setTimeout(() => (email || {}).focus && email.focus(), 80);
  }
  AL.openAuth = openAuth;

  function setAuthMode(mode) {
    /* v2.2.9 점검 — 가입 탭을 떠나면 보관해 둔 병영주소를 지운다 (30분 TTL + 즉시 정리). */
    if (AL.authMode === 'signup' && mode !== 'signup' && AL.real) {
      try { call('clear_pending_barracks'); } catch (e) { /* 가입 탭 정리 실패는 무시 */ }
    }
    AL.authMode = mode;
    $$('#auth-tabs [data-auth-tab]').forEach((b) => b.classList.toggle('on', b.dataset.authTab === mode));
    const labels = AUTH_LABEL[mode] || AUTH_LABEL.login;
    const title = $('#auth-title'); if (title) title.textContent = labels[0];
    const submit = $('#auth-submit'); if (submit) submit.textContent = labels[1];
    const pw = $('#auth-pw-field'); if (pw) pw.hidden = mode === 'recover';
    /* v2.2.9 — 서든 닉네임은 회원가입 탭에서만 필수로 받는다 */
    const nickField = $('#auth-nick-field'); if (nickField) nickField.hidden = mode !== 'signup';
    const barrField = $('#auth-barracks-field'); if (barrField) barrField.hidden = mode !== 'signup';
    const note = $('#auth-note');
    if (note) {
      note.innerHTML = mode === 'recover'
        ? '가입한 이메일로 <b>비밀번호 재설정 링크</b>를 보냅니다 · 링크에서 새 비밀번호를 정하면 됩니다.'
        : mode === 'signup'
          ? '이메일 확인이 켜져 있으면 인증 메일이 먼저 옵니다 · 지금은 무료 운영 기간이라 모든 기능을 제한 없이 씁니다.'
          : '로그인하면 랭크전 전적·설정이 클라우드에 백업됩니다 · 지금은 무료 운영 기간입니다.';
    }
  }

  async function submitAuth() {
    const mode = AL.authMode || 'login';
    const emailEl = $('#auth-email'), pwEl = $('#auth-password');
    const email = emailEl ? String(emailEl.value || '').trim() : '';
    const pw = pwEl ? String(pwEl.value || '') : '';
    /* v2.2.9 — 회원가입은 서든 닉네임(또는 병영수첩 주소)이 필수 */
    const nickEl = $('#auth-nick'), barrEl = $('#auth-barracks');
    const nick = nickEl ? String(nickEl.value || '').trim() : '';
    const barr = barrEl ? String(barrEl.value || '').trim() : '';
    if (!email) { toast('이메일을 입력해 주세요', false); return; }
    if (mode !== 'recover' && !pw) { toast('비밀번호를 입력해 주세요', false); return; }
    /* v2.2.9 점검 — 이메일·비밀번호를 닉네임 조회 전에 먼저 검사한다 */
    if (mode === 'signup') {
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
        toast('이메일 주소를 확인해 주세요', false);
        if (emailEl) emailEl.focus();
        return;
      }
      if (pw.length < 6) {
        toast('비밀번호는 6자 이상으로 정해 주세요', false);
        if (pwEl) pwEl.focus();
        return;
      }
    }
    if (mode === 'signup' && !nick && !barr) {
      toast('서든어택 닉네임을 입력해 주세요 · 가입에 꼭 필요합니다', false);
      if (nickEl) nickEl.focus();
      return;
    }
    if (!AL.real) { toast('앱(.exe)에서 로그인합니다', false); return; }
    busy(true, mode === 'recover' ? '재설정 메일을 보내는 중…'
      : mode === 'signup' ? '닉네임을 확인하고 가입하는 중…' : '로그인하는 중…');
    const keep = !!($('#auth-keep') || {}).checked;      // v2.1.5 · 기본 꺼짐
    const res = mode === 'login' ? await call('auth_login', email, pw, keep)
      : mode === 'signup' ? await call('auth_signup', email, pw, keep, nick, barr)
      : await call('auth_recover', email);
    busy(false);
    if (!res || !res.ok) {
      /* v2.0.7 — 비밀번호 찾기는 발송 한도·잘못된 주소·네트워크를 구분해 안내한다.
         (예전에는 무엇이 실패해도 "네트워크 오류"만 보였다) */
      const msg = (res && res.message) || '요청을 처리하지 못했습니다';
      if (mode === 'recover') {
        const note = $('#auth-note');
        if (note) {
          note.innerHTML = res && res.status === 429
            ? `<b style="color:#FBD48F">${esc(msg)}</b>`
            : `<b style="color:#F7AFAE">${esc(msg)}</b>`
            + '<br>같은 주소로 다시 보내려면 잠시 기다린 뒤 눌러 주세요.';
        }
      } else if (mode === 'signup' && res.nick_check_failed) {
        /* v2.2.9 점검 — 넥슨 조회 실패(네트워크·한도)를 '닉네임이 틀렸다'로 안내하지 않는다 */
        const note = $('#auth-note');
        if (note) {
          note.innerHTML = `<b style="color:#F7AFAE">${esc(msg)}</b>`
            + '<br>잠시 뒤 다시 눌러 주세요 · 계속 안 되면 넥슨 점검 여부를 확인해 주세요.';
        }
        toast(msg, false, 6400);
        return;
      } else if (mode === 'signup' && (res.need_nick || res.not_found || res.blocked)) {
        /* v2.2.9 — 닉네임을 확인하지 못해 가입을 멈춘 경우: 이유를 남기고 닉네임 칸으로 */
        const note = $('#auth-note');
        if (note) {
          note.innerHTML = `<b style="color:#F7AFAE">${esc(msg)}</b>`
            + (res.blocked
              ? '<br>병영수첩 주소는 저장해 두었습니다 · 인게임 닉네임(특수문자 포함)을 <b>닉네임 칸</b>에 적고 다시 눌러 주세요.'
              : '<br>인게임에서 쓰는 닉네임을 그대로 적어 주세요.');
        }
        if (nickEl) nickEl.focus();
      }
      toast(msg, false, 6400);
      return;
    }
    if (res.state) applyState(res.state);
    if (mode === 'recover') {
      const note = $('#auth-note');
      if (note) {
        note.innerHTML = `✅ <b>${esc(email)}</b> 로 재설정 메일을 보냈습니다.<br>`
          + '메일이 안 보이면 스팸함도 확인해 주세요 · 링크는 1시간 동안 쓸 수 있습니다.';
      }
    }
    toast(res.message || '완료했습니다', true, 4200);
    if (mode !== 'recover') {
      const signedNow = authSignedIn();
      setAuthGate(!signedNow);
      if (signedNow) {
        const mask = $('#auth-mask');
        if (mask) mask.classList.remove('show');
        if (pwEl) pwEl.value = '';
        /* v2.2.10 — 로그인이 끝나면 홈에서 업데이트 내역을 한 번 보여 준다.
           (applyState 시점에는 로그인 창이 아직 떠 있어 양보했을 수 있다) */
        maybeShowPatchNotes(AL.state || {});
      } else {
        /* v2.2.8 — 이메일 확인이 필요한 가입은 아직 로그인 전이다.  게이트를 유지하고 안내한다. */
        const note = $('#auth-note');
        if (note) {
          note.innerHTML = '<b style="color:#FBD48F">확인 메일</b>을 열어 인증한 뒤 다시 로그인해 주세요 · 인증 전에는 앱을 쓸 수 없습니다.';
        }
      }
    }
  }
  AL.submitAuth = submitAuth;

  /* ==================================================================
     v2.2.5 — 타인 A + 타인 B 듀오 시너지 제거
     두 사람 말고 여러 짝을 비교하는 데이터가 없어(짝 1개당 각자 최근 경기 조회)
     깐부 시너지와 같은 꼴로 채울 수 없다.  사용자 지시에 따라 모달·카드·진입점을 걷어냈다.
     (1:1 전적 비교는 순위표 행 클릭 → showCompare 로 그대로 쓴다)
     ================================================================== */

  /* ==================================================================
     v2.0.0 · 최근 상대 팀 (서버 최신 조회 · stale 구분)
     ================================================================== */
  function renderRecentOpp(res) {
    const box = $('#util-opp');
    const meta = $('#util-recent-meta');
    if (!box) return;
    AL.recentOpp = res || null;
    const rows = ((res && res.opponents) || []);
    if (meta) {
      const m = (res && res.match) || {};
      const stamp = m.at || '';
      meta.textContent = res && res.stale
        ? `저장된 판 ${stamp} · 최신 조회 실패${res.error ? ` (${res.error})` : ''}`
        : (m.map ? `${m.map} · ${m.result || ''} · ${stamp}` : '최근 매치');
      meta.classList.toggle('warn', !!(res && res.stale));
    }
    if (!rows.length) {
      box.innerHTML = `<span style="font-size:10px;color:#6E7F95;font-weight:600">${esc((res && res.message) || '상대 5명을 찾지 못했습니다')}</span>`;
      return;
    }
    box.innerHTML = rows.map((n) => `<button class="chip" data-opp="${escAttr(n)}" style="height:24px;font-size:9.5px;cursor:pointer" title="이 닉네임으로 스카우팅">${esc(n)}</button>`).join('')
      + `<button class="ubtn" id="util-opp-run" style="height:24px;padding:0 10px;font-size:9.5px">이 ${rows.length}명 분석</button>`;
    const run = $('#util-opp-run');
    if (run) run.addEventListener('click', () => { AL.pendingScout = rows; runScoutAuto(); });
    box.querySelectorAll('[data-opp]').forEach((btn) => btn.addEventListener('click', () => {
      const input = $('#scout-nicks');
      if (input) input.value = btn.dataset.opp;
      openScout();
    }));
  }

  async function loadRecentOpponents(force) {
    if (!AL.real) return null;
    const res = await call('recent_opponents', force !== false);
    renderRecentOpp(res);
    return res;
  }
  AL.loadRecentOpponents = loadRecentOpponents;
  AL.refreshBarracks = async function () {
    if (!AL.real) { toast('앱(.exe)에서 전적을 최신화합니다', false); return; }
    const res = await call('fetch_barracks', null, null);
    if (res && res.state) applyState(res.state);
    toast((res && res.message) || '전적을 최신화했습니다', !!(res && res.ok), 4200);
    if (window.drawHome) drawHome();
  };
  AL.openWeakMap = function (name) { if (typeof openMapGuide === 'function') openMapGuide(name); };

  function renderBarracks(barracks, st) {
    try { renderCoach(barracks || null); } catch (err) { /* 코칭은 보조 정보 */ }
    const banner = $('#br-banner');
    const ranks = $('#br-ranks');
    const updated = $('#br-updated');
    const lbUpdated = $('#lb-updated');
    const meta = (st && st.meta) || {};

    if (updated) {
      updated.textContent = barracks && barracks.updated_at
        ? `최신화 ${String(barracks.updated_at).replace('T', ' ').slice(5, 16)}`
        : '최신화 —';
    }
    if (lbUpdated) {
      const stamp = (st.leaderboard || []).map((m) => m.updated_at).filter(Boolean).sort().pop();
      lbUpdated.textContent = stamp ? `최신화 ${String(stamp).replace('T', ' ').slice(5, 16)}` : '최신화 —';
    }

    if (!barracks) {
      if (banner) {
        banner.innerHTML = `<div class="bn-empty">🪖 <span>NEXON Open API 키와 닉네임을 저장한 뒤 <b>전적 불러오기</b>를 눌러 주세요</span></div>`;
      }
      if (ranks) ranks.innerHTML = '';
      return;
    }

    const basic = barracks.basic || {};
    const tier = barracks.tier || { solo: { rp: 0, name: '언랭크' }, party: { rp: 0, name: '언랭크' } };
    const stats = barracks.stats || {};
    const soloMark = window.tierMark ? tierMark((tier.solo || {}).name, Number(tier.solo.rp || 0), false) : bandOf(Number(tier.solo.rp || 0)).img;
    /* v1.3.1 — 무기 표기는 '스나' / '라플' 만 (앞의 '주무기 ' 제거) */
    const weaponLabel = Number((barracks.recent || {}).sniper || 0) >= Number((barracks.recent || {}).assault || 0)
      ? '스나' : '라플';
    /* v1.5.0 (#2) — 병영수첩 프로필 사진이 있으면 그대로, 없으면 전술 엠블럼 */
    const _links = (st && st.barracks_links) || {};
    const photo = String(_links.photo || '').trim();
    const hasPhoto = !!photo && !/user_img\.(jpg|png)/i.test(photo);
    const EMBLEM = '<span class="bn-emb"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><use href="#i-shield"/></svg></span>';
    const avaInner = hasPhoto
      ? `${EMBLEM}<img src="${esc(photo)}" alt="" loading="lazy" onerror="this.remove()">`
      : EMBLEM;
    const initial = (barracks.nickname || '?').charAt(0);
    const clanRaw = String(basic.clan || '').trim();
    const clan = (!clanRaw || clanRaw === '-') ? '클랜 없음' : clanRaw;
    /* v1.3.1 — 어제(직전 최신화) 대비 변화량: ▲/▼ + 상승 초록·하락 빨강 그라데이션 */
    const digest = (st && st.digest) || null;
    const deltaOf = (key) => {
      if (!digest || !digest.available) return null;
      const row = (digest.metrics || []).find((m) => m.key === key);
      if (!row || row.diff === null || row.diff === undefined) return null;
      return row.diff;
    };
    const deltaHtml = (key) => {
      const diff = deltaOf(key);
      if (diff === null) return '';
      const up = diff > 0;
      const txt = Math.abs(diff).toLocaleString('ko-KR', { maximumFractionDigits: 1 });
      return `<i class="bn-delta ${up ? 'up' : diff < 0 ? 'down' : 'same'}">${diff === 0 ? '—' : (up ? '▲' : '▼') + ' ' + txt}</i>`;
    };
    const deltaCls = (key) => {
      const diff = deltaOf(key);
      return diff === null ? '' : diff > 0 ? ' up' : diff < 0 ? ' down' : '';
    };

    if (banner) {
      const flow = (st && st.condition && st.condition.streak) || null;
      const flowBadge = (flow && flow.n >= 2)
        ? `<span class="streak-badge ${flow.kind === '승' ? 'win' : 'loss'}">${flow.n}연${flow.kind} 중</span>` : '';
      banner.innerHTML = `
        <div class="emb-bg"><img src="assets/${escAttr(soloMark)}.png" alt=""></div>
        <div class="bn-left">
          <div class="bn-ava${hasPhoto ? ' photo' : ''}">${avaInner}<i></i></div>
          <div>
            <div class="bn-name"><h2 class="bn-self" role="button" tabindex="0" data-ouid="${esc(barracks.ouid || '')}"
                title="내 병영수첩 상세 페이지 열기">${esc(barracks.nickname || '')}</h2>
              <span class="tag ${weaponLabel === '스나' ? 'amber' : 'cyan'}" id="bn-user">${weaponLabel}</span>${flowBadge}</div>
            <div class="bn-sub">
              <a class="bn-clan" role="button" tabindex="0" data-clan="${esc(clan)}" data-ouid="${esc(barracks.ouid || '')}"
                title="${esc(clan)} · 클랜 홈페이지 열기">${esc(clan)}</a>
              ${((st && st.delta) || []).slice(0, 4).map((d) => `<em class="bn-chip ${d.tone === 'up' ? 'up' : 'down'}" title="직전 최신화 대비">${esc(d.text)}</em>`).join('')}
            </div>
          </div>
        </div>
        <div class="bn-stats">
          <div class="bn-stat"><span>최근 100판</span><b>${n0(stats.games)}<i>판</i></b></div>
          <div class="bn-stat${deltaCls('win')}"><span>승률</span><b>${n0(stats.win, 1)}<i>%</i></b>${deltaHtml('win')}</div>
          <div class="bn-stat${deltaCls('kd')}"><span>K/D</span><b>${n0(stats.kd, 1)}<i>%</i></b>${deltaHtml('kd')}</div>
          <div class="bn-stat${deltaCls('dmg')}"><span>평균 딜량</span><b>${n0(stats.dmg)}</b>${deltaHtml('dmg')}</div>
        </div>`;
    }
    if (ranks) ranks.innerHTML = rankCard('solo', tier.solo) + rankCard('party', tier.party);
    /* 맵·약점 분석은 별도 화면 — 데이터만 갱신해 둔다 */
    MAPS = barracks.maps || [];
    if (typeof drawMaps === 'function') drawMaps();
  }

  function renderMatches(barracks) {
    const table = $('#map-table');
    if (!table) return;
    /* v1.3.1 — 저장은 최근 100판이지만 이 화면은 '최근 20판'만 보여 준다
       (맵별 전체 전적은 맵 행을 클릭하면 팝업으로 본다) */
    const rows = (barracks.matches || []).slice(0, 20);
    if (!rows.length) {
      table.innerHTML = '<tbody><tr><td class="l" style="color:#6E7F95">최근 경기가 없습니다</td></tr></tbody>';
      return;
    }
    table.innerHTML = `
      <thead><tr><th class="l" style="width:74px">일시</th><th class="l">맵</th><th>구분</th><th>결과</th><th>K</th><th>D</th><th>K/D</th><th>딜량</th></tr></thead>
      <tbody>${rows.map((m) => `
        <tr>
          <td class="l">${m.date ? String(m.date).slice(5) : '—'} ${m.time || ''}</td>
          <td class="l map"><span class="map-cell">${(function(){const src=(window.mapImg?window.mapImg(m.map):'');
            return src?`<span class="mthumb"><img src="${src}" alt=""></span>`:`<span class="mthumb"><svg viewBox="0 0 24 24"><use href="#i-map"/></svg></span>`;})()}${esc(m.map)}</span></td>
          <td>${esc(m.type)}</td>
          <td class="${m.result === '승' ? 'pos' : 'neg'}">${m.result}</td>
          <td>${m.k}</td><td>${m.d}</td>
          <td>${n0(m.kd, 1)}</td>
          <td>${m.damage === null || m.damage === undefined ? '—' : n0(m.damage)}</td>
        </tr>`).join('')}</tbody>`;
  }

  function renderMaps(barracks) {
    /* 정렬·약점 클릭은 index.html 의 drawMaps 가 담당한다 (v1.3.0) */
    MAPS = (barracks && barracks.maps) || MAPS || [];
    if (typeof drawMaps === 'function') drawMaps();
  }

  /* ==================================================================
     설정 화면
     ================================================================== */
  function inputRow(id, label, value, opts) {
    const o = opts || {};
    return `<div class="field"><label>${label}</label>
      <input id="${id}" class="inp" value="${value == null ? '' : String(value).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;')}"
        placeholder="${o.placeholder || ''}" ${o.type ? `type="${o.type}"` : ''} ${o.maxlength ? `maxlength="${o.maxlength}"` : ''} ${o.readonly ? 'readonly' : ''}>
      ${o.hint ? `<div class="hint">${o.hint}</div>` : ''}</div>`;
  }

  function toggleRow(key, title, desc, on) {
    return `<div class="rowline"><div><div class="t">${title}</div><div class="d">${desc}</div></div>
      <div class="toggle ${on ? '' : 'off'}" data-toggle="${key}" role="switch" style="cursor:pointer"><i></i></div></div>`;
  }

  /* ================= v2.2.2 설정 리뉴얼 =================
     왼쪽 카테고리 · 상단 툴바(초기화 / 저장소 / 검색) · 오른쪽 1열 리스트.
     예전 중첩 카드(.set-card)를 걷어내고 `제목 + 1줄 설명 + 오른쪽 컨트롤` 만 남긴다. */
  function setItem(title, desc, ctl, opts) {
    const o = opts || {};
    /* v2.2.5 — 각 항목 아래 회색 설명 글씨는 사용자 지시로 전부 없앴다.
       예외는 '데이터 폴더'의 실제 경로 하나뿐이므로 keepDesc 로 표시한다. */
    const line = (desc && o.keepDesc) ? `<div class="d keep-path">${desc}</div>` : '';
    return `<div class="set-item${o.cls ? ' ' + o.cls : ''}"${o.id ? ` id="${o.id}"` : ''}>`
      + `<div class="tx"><div class="t">${title}</div>${line}</div>`
      + `<div class="ctl">${ctl || ''}</div></div>`;
  }
  function setSwitch(key, on) {
    return `<div class="switch ${on ? 'on' : ''}" data-switch="${key}" role="switch" aria-checked="${on ? 'true' : 'false'}"><i></i></div>`;
  }
  function setInp(id, value, opts) {
    const o = opts || {};
    return `<input id="${id}" class="inp" ${o.type ? `type="${o.type}"` : 'type="text"'} value="${escAttr(value == null ? '' : value)}" `
      + `placeholder="${escAttr(o.placeholder || '')}" ${o.maxlength ? `maxlength="${o.maxlength}"` : ''} `
      + `autocomplete="off" spellcheck="false"${o.style ? ` style="${o.style}"` : ''}>`;
  }
  function setNote(html) {
    return `<div class="set-note-line js-off">${html}</div>`;
  }
  /* v2.2.3 — 1페이지 설정의 섹션 머리.  왼쪽 메뉴가 이 머리로 앵커 점프한다.
     v2.2.5 — 오른쪽 회색 부제는 사용자 지시로 표시하지 않는다(인자는 호환용). */
  function secHd(key, title, desc) {
    return `<div class="set-sec-hd" id="sec-${key}" data-sec="${key}">`
      + `<i class="ic"></i><b>${title}</b></div>`;
  }
  /* 카테고리 이름 — 왼쪽 메뉴·crumb 이 같이 쓴다 */
  const SET_TABS = {
    api: { group: '앱', name: '테마', pane: 'api', nav: 'api' },
    cloud: { group: '계정 · 연결', name: '클라우드 · 백업', pane: 'cloud', nav: 'cloud' },
    f8: { group: 'F8 스크린샷', name: '폴더 · 감지 · 글자 인식', pane: 'f8', nav: 'f8' },
    /* v2.2.3 — OCR 은 따로 탭을 두지 않고 F8 섹션 안 '글자 인식 엔진' 으로 합쳤다.
       예전 이름(setTab('ocr'))으로 부르면 F8 섹션의 그 줄로 건너뛰고 강조한다. */
    ocr: { group: 'F8 스크린샷', name: '글자 인식 엔진', pane: 'f8', nav: 'f8', focus: 'set-ocr-item' },
    run: { group: '전적 · 목표', name: '전적 최신화 · 목표', pane: 'run', nav: 'run' },
    more: { group: '앱 · 시스템', name: '앱 · 데이터', pane: 'more', nav: 'more' },
  };
  let SET_CUR = 'api';
  let spyLockUntil = 0;

  /* 왼쪽 메뉴 하이라이트 + crumb 만 바꾼다 (스크롤은 건드리지 않음) */
  function setActiveNav(key) {
    const info = SET_TABS[key] || SET_TABS.api;
    const navKey = info.nav || info.pane || 'api';
    SET_CUR = navKey;
    $$('#set-tabs [data-set-tab]').forEach((b) => b.classList.toggle('on', b.dataset.setTab === navKey));
    const crumb = $('#set-crumb');
    if (crumb) crumb.textContent = `${info.group} / ${info.name}`;
    return navKey;
  }

  /* v2.2.3 — 한 페이지 설정: 메뉴를 누르면 그 섹션 머리가 스크롤 영역 맨 위로 온다. */
  function setTab(tab, opts) {
    const o = opts || {};
    const key = SET_TABS[tab] ? tab : 'api';
    const info = SET_TABS[key];
    setActiveNav(key);
    const box = $('#set-panes');
    const sec = document.getElementById('sec-' + info.pane);
    if (box && sec && !o.keepScroll) {
      /* 바닥 근처 섹션도 머리까지 올라올 수 있게, 모자란 만큼만 밑에 여유를 둔다 */
      box.style.paddingBottom = '';
      let top = sec.getBoundingClientRect().top - box.getBoundingClientRect().top;
      const need = top - (box.scrollHeight - box.clientHeight - box.scrollTop);
      if (need > 0) {
        const cur = parseFloat(getComputedStyle(box).paddingBottom) || 0;
        box.style.paddingBottom = `${cur + need + 2}px`;
        top = sec.getBoundingClientRect().top - box.getBoundingClientRect().top;
      }
      if (Math.abs(top) > 1) {
        /* 메뉴로 건너뛸 때는 그 섹션을 계속 켜 둔다 (마지막 섹션은 끝까지 구를 수밖에 없다) */
        spyLockUntil = Date.now() + 900;
        try { sec.scrollIntoView({ behavior: o.instant ? 'auto' : 'smooth', block: 'start' }); }
        catch (e) { box.scrollTop = Math.max(0, box.scrollTop + top); }
      }
    }
    if (info.focus) {
      const el = $('#' + info.focus);
      if (el) {
        el.classList.add('hl');
        setTimeout(() => el.classList.remove('hl'), 1200);
      }
    }
    setFilter($('#set-search') ? $('#set-search').value : '');
  }

  /* v2.2.3 — 스크롤을 따라 왼쪽 메뉴 하이라이트가 움직인다 (지금 보고 있는 섹션) */
  function bindSetSpy() {
    const box = $('#set-panes');
    if (!box || box.dataset.spyBound) return;
    box.dataset.spyBound = '1';
    let raf = 0;
    box.addEventListener('scroll', () => {
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        if (Date.now() < spyLockUntil) return;
        const panes = $$('#set-panes .set-pane').filter((p) => !p.classList.contains('hide'));
        if (!panes.length) return;
        const top = box.getBoundingClientRect().top;
        let active = panes[0];
        panes.forEach((p) => {
          const h = p.querySelector('.set-sec-hd');
          if (h && h.getBoundingClientRect().top - top <= 16) active = p;
        });
        if (box.scrollTop + box.clientHeight >= box.scrollHeight - 3) active = panes[panes.length - 1];
        const key = active.dataset.pane;
        if (key && SET_TABS[key] && SET_TABS[key].nav !== SET_CUR) setActiveNav(key);
      });
    }, { passive: true });
  }

  /* 설정 검색 — 1페이지 전체에서 맞는 줄만 남기고, 한 줄도 없는 섹션은 통째로 접는다 */
  function setFilter(query) {
    const q = String(query || '').trim().toLowerCase();
    let total = 0;
    $$('#set-panes .set-pane').forEach((pane) => {
      let paneHits = 0;
      $$('.set-item', pane).forEach((item) => {
        const text = String(item.textContent || '').toLowerCase();
        const ok = !q || text.indexOf(q) >= 0;
        item.classList.toggle('hide', !ok);
        if (ok) paneHits += 1;
      });
      total += paneHits;
      pane.classList.toggle('hide', !!q && paneHits === 0);
    });
    const box = $('#set-panes');
    if (box && q) box.scrollTop = 0;
    const none = $('#set-none');
    if (none) none.hidden = !(q && total === 0);
    return total;
  }

  function renderSettings(st) {
    const set = (st && st.settings) || {};
    const nexon = (st && st.nexon) || {};
    const cloud = (st && st.cloud) || {};
    const meta = (st && st.meta) || {};
    const goals = set.goals || {};
    const account = (st && st.account) || {};
    const plan = account.plan || {};
    /* v2.1.0 — F8 스크린샷 감시 상태 (state.f8) */
    const f8 = (st && st.f8) || {};
    /* v2.2.0 — 글자 인식 엔진(PaddleOCR / Windows OCR) */
    const ocr = (st && st.ocr) || {};
    const ocrEngine = ocr.engine || 'auto';
    const ocrChoices = ocr.choices || [{ value: 'auto', label: '자동(PaddleOCR 우선)' },
                                       { value: 'windows', label: 'Windows OCR' }];

    /* ---------- 앱 · 테마 / 테마 ---------- */
    const api = $('#set-api');
    if (api) {
      /* v2.2.5 — 서든어택 닉네임 칸은 없앴다(병영수첩 1·2·3 슬롯과 회원가입에서 등록). */
      api.innerHTML = [
        setItem('테마', '',
          `<div class="pill-seg" id="set-theme">
             ${(st.themes || []).map((t) => `<button type="button" data-theme-key="${t.key}" class="${st.theme === t.key ? 'on' : ''}"><i style="background:${t.hex || '#8B96A8'}"></i>${t.name}</button>`).join('')}
             <span class="pill-thumb"></span>
           </div>`, { id: 'sec-api' }),
      ].join('');
      requestAnimationFrame(() => syncPill($('#set-theme')));
    }

    /* ---------- F8 스크린샷 / 폴더 · 감지 + 글자 인식 OCR ---------- */
    const f8pane = $('#set-f8');
    if (f8pane) {
      const last = f8.last || null;
      const lastAt = last && last.at ? String(last.at).replace('T', ' ').slice(5, 16) : '';
      const folder = f8.folder || '';
      /* v2.2.4 — 입력칸에는 **저장된 설정값**(빈 값 허용)을 넣는다. 예전에는 해석된
         절대경로(f8.folder)를 넣어, '저장'만 눌러도 f8_watch_dir 가
         C:\Users\…\ScreenShot 로 굳었다(내 문서 위치가 바뀌어도 따라가지 않음).
         지금 읽는 폴더는 안내 문구로 보여 준다. */
      const folderSet = String(set.f8_watch_dir || '');
      const enabled = f8.running !== false;
      const supported = f8.supported !== false;
      f8pane.innerHTML = [
        secHd('f8', 'F8 스크린샷'),
        setItem('F8 스크린샷 자동 감지', '', setSwitch('f8_watch_enabled', enabled)),
        setItem('스크린샷 폴더', '',
          `${setInp('set-f8-dir', folderSet, { placeholder: folder || '내 문서\\SuddenAttack\\ScreenShot' })}
           <button class="btn btn-ghost" data-act="f8-save">저장</button>
           <button class="btn btn-ghost" data-act="f8-folder">열기</button>
           <button class="btn btn-ghost" data-act="f8-default">기본</button>`),
        setItem('글자 인식 엔진', '',
          `<select id="set-ocr-engine">
             ${ocrChoices.map((c) => `<option value="${escAttr(c.value)}" ${c.value === ocrEngine ? 'selected' : ''}>${esc(c.label)}</option>`).join('')}
           </select>
           <button class="btn btn-ghost" data-act="ocr-engine-save">저장</button>`, { id: 'set-ocr-item' }),
        /* v2.2.7 — 선택 재조회로 고쳐 넥슨 조회에 성공한 칸의 그림·정답을 익명으로 보낸다 */
        setItem('선택 재조회 오답 익명 수집', '',
          `<span title="매치 보드에서 선택 재조회로 닉네임을 고쳐 넥슨 조회에 성공한 칸만, 그 칸 그림과 정답을 익명으로 보내 OCR 을 더 학습합니다. 계정·내 닉네임은 보내지 않습니다.">${setSwitch('ocr_feedback', set.ocr_feedback !== false)}</span>`,
          { id: 'set-ocr-feedback-item' }),
        setItem('버그 · 기능 건의', '',
          `<button class="btn btn-ghost" data-act="feedback">건의하기</button>`),
      ].join('');
    }

    /* ---------- 전적 최신화 · 목표 ---------- */
    const run = $('#set-run');
    if (run) {
      run.innerHTML = [
        secHd('run', '전적 최신화 · 목표'),
        setItem('전적 최신화', '', `<button class="btn btn-ghost" data-act="refresh-now">지금 최신화</button>`),
        /* v2.2.5 — 목표 입력칸을 다른 행처럼 오른쪽 컨트롤 영역으로 옮겼다 */
        setItem('목표', '',
          `<span class="lbl">승률</span><input id="set-goal-win" class="inp goal" type="number" value="${goals.win != null ? goals.win : 55}">
           <span class="lbl">K/D</span><input id="set-goal-kd" class="inp goal" type="number" value="${goals.kd != null ? goals.kd : 60}">
           <span class="lbl">딜량</span><input id="set-goal-dmg" class="inp goal" type="number" value="${goals.dmg != null ? goals.dmg : 1400}">
           <span class="lbl">RP</span><input id="set-goal-rp" class="inp goal" type="number" value="${goals.rp != null ? goals.rp : 4000}">
           <button class="btn btn-primary" data-act="save-goals">목표 저장</button>`),
      ].join('');
    }

    /* ---------- 클라우드 · 백업 ---------- */
    const cl = $('#set-cloud');
    if (cl) {
      cl.innerHTML = [
        secHd('cloud', '클라우드 · 백업'),
        setItem('로그인 상태', '',
          cloud.signed_in
            ? `<button class="btn btn-ghost" data-act="auth-open">계정 · 비밀번호</button><button class="btn btn-ghost" data-act="auth-out">로그아웃</button>`
            : `<button class="btn btn-primary" data-act="auth-open">로그인 · 회원가입</button>`),
        setItem('자동 백업', '', setSwitch('auto_cloud', set.auto_cloud !== false)),
        setItem('수동 백업', '',
          `<button class="btn btn-ghost" data-act="cloud-push">지금 올리기</button><button class="btn btn-ghost" data-act="cloud-pull">내려받기</button>`),
      ].join('');
    }

    /* ---------- 앱 · 데이터 ---------- */
    const more = $('#set-more');
    if (more) {
      more.innerHTML = [
        secHd('more', '앱 · 데이터'),
        setItem('데이터 폴더', `<b style="word-break:break-all">${esc(meta.data_dir || '')}</b>`,
          `<button class="btn btn-ghost" data-act="open-folder">폴더 열기</button>`, { keepDesc: true }),
        setItem('백업 · 복원', '',
          `<button class="btn btn-ghost" data-act="backup">백업 저장</button><button class="btn btn-ghost" data-act="restore">백업 복원</button>`),
      ].join('');
    }

    const metaLine = $('#set-meta-line');
    if (metaLine) metaLine.textContent = `v${meta.version || '2.2.5'}`;
    setTab(SET_CUR, { keepScroll: true });
  }

  function switchRow(key, title, desc, on) {
    return `<div class="switch-row"><div class="tx">
        <div class="t">${title}</div><div class="d">${desc}</div></div>
      <div class="switch ${on ? 'on' : ''}" data-switch="${key}" role="switch" aria-checked="${on ? 'true' : 'false'}"><i></i></div></div>`;
  }

  function renderCloudState(st) {
    const cloud = (st && st.cloud) || {};
    const sub = $('#set-cloud-sub');
    if (sub) sub.textContent = cloud.signed_in ? `클라우드 · ${cloud.email || '로그인됨'}` : '클라우드 저장소';
    const note = $('#cloud-note');
    if (note) {
      note.innerHTML = cloud.signed_in
        ? `프로젝트 <b>${String(cloud.url || '').replace('https://', '')}</b> · 순위표와 훈련 기록이 계정에 저장되어 다른 PC 에서 이어집니다.`
        : '앱에 기본 클라우드 서버가 이미 들어 있습니다 · 이메일로 로그인하면 다른 PC 와 기록이 이어집니다.';
    }
  }

  function collectSettings() {
    const read = (id) => { const el = $('#' + id); return el ? String(el.value || '').trim() : ''; };
    const num = (id) => { const el = $('#' + id); return el && String(el.value).trim() !== '' ? Number(el.value) : undefined; };
    const patch = {};
    const nick = read('set-nick'); if (nick) patch.nickname = nick;
    const themeBtn = document.querySelector('#set-theme button.on');
    if (themeBtn) patch.theme = themeBtn.dataset.themeKey;
    /* v2.0.7 — 화면 배율은 100% 고정 (설정 UI 숨김) */
    /* v2.2.4 — 감시 폴더는 입력칸이 있을 때만 보낸다. read() 는 칸이 없으면 '' 를
       돌려주므로, 다른 패널에서 '저장'할 때 저장된 절대경로를 지워 버렸다. */
    const f8dirEl = $('#set-f8-dir');
    if (f8dirEl) patch.f8_watch_dir = String(f8dirEl.value || '').trim();
    const goals = {};
    ['win', 'kd', 'dmg', 'rp'].forEach((k) => {
      const v = num('set-goal-' + k);
      if (v !== undefined && !Number.isNaN(v)) goals[k] = v;
    });
    if (Object.keys(goals).length) patch.goals = goals;
    /* 스위치 상태 (set-panes 안의 data-switch) */
    $$('#set-panes [data-switch]').forEach((el) => {
      const key = el.dataset.switch;
      patch[key] = el.classList.contains('on');
    });
    return patch;
  }

  /* ==================================================================
     병영수첩 · 순위표
     ================================================================== */

  async function fetchBarracks(andTest, nickOverride) {
    if (!AL.real) return notReady();
    const nickEl = $('#set-nick');
    const keyEl = $('#set-key');
    /* v2.2.5 — 설정창 닉네임 칸이 없어졌으므로, 칸이 없으면 state 의 닉네임을 쓴다. */
    const stateNick = String((((AL.state || {}).settings || {}).nickname)
      || (((AL.state || {}).nexon || {}).nickname) || '').trim();
    const nick = nickOverride != null
      ? String(nickOverride || '').trim()
      : (nickEl ? String(nickEl.value || '').trim() : stateNick);
    const key = keyEl ? String(keyEl.value || '').trim() : '';
    if (key) {
      const saved = await call('save_settings', { api_key: key });
      if (saved && saved.state) applyState(saved.state);
      if (keyEl) keyEl.value = '';
    }
    const op = opStart('병영수첩을 불러오는 중… (최근 100판 · 이미 받은 경기는 캐시 재사용)');
    let result;
    try {
      result = await call('fetch_barracks', nick || null, key || null, op.token);
    } finally {
      opEnd(op);
    }
    if (opCancelled(op)) { await syncAfterDiscard(result); return; }   // 중지 — 화면은 이전 그대로
    if (!result || !result.ok) {
      const message = (result && result.message) || '전적을 불러오지 못했습니다';
      if (/닉네임|API 키/.test(message)) {
        /* v2.0.1 — 설정은 화면이 아니라 모달이다 (showScreen('settings') 는 없던 화면) */
        if (typeof window.openSettings === 'function') window.openSettings();
      }
      fail(result, message);
      return;
    }
    if (result.state) applyState(result.state);
    AL.peek = null;
    renderPeek();
    /* v1.3.1 — '전적 불러오기' 뒤에 어제(직전 최신화) 대비 변화를 자연스럽게 이어서 보여 준다 */
    try {
      const d = (AL.state && AL.state.digest) || (result.state && result.state.digest);
      if (d && d.available) {
        digestShown = true;
        if (typeof renderDigest === 'function') renderDigest(d);
        const mask = $('#digest-mask');
        if (mask) mask.classList.add('show');
      }
    } catch (err) { /* 변화 팝업은 보조 */ }
    const b = result.barracks || {};
    const calls = typeof result.calls === 'number' ? result.calls : null;
    toast(
      `🪖 ${b.nickname || '전적'} 최신화 · ${n0((b.stats || {}).games)}판 · 승률 ${n0((b.stats || {}).win, 1)}%`
      + (calls !== null ? ` · API ${calls}회` : ''),
      true
    );
  }

  async function fetchLeaderboard() {
    if (!AL.real) return notReady();
    const names = (MEMBERS || []).map((m) => m.name).filter(Boolean).slice(0, 10);
    const op = opStart('순위표 전적을 갱신하는 중… (ouid 기준 · 상세는 캐시만 사용)');
    let result;
    try {
      result = await call('fetch_leaderboard', names, null, null, op.token);
    } finally {
      opEnd(op);
    }
    if (opCancelled(op)) { await syncAfterDiscard(result); return; }
    if (!result || !result.ok) return fail(result, '순위표를 갱신하지 못했습니다');
    if (result.state) applyState(result.state);
    toast(result.message || `🔄 ${names.length}명 전체 갱신 완료`, true);
  }

  /* ==================================================================
     병영수첩 · 닉네임 검색 (임시 조회)
     ================================================================== */
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
  /* 속성값용 — 같은 함수로 충분하다 (따옴표까지 막는다) */
  const escAttr = esc;

  /* v2.0.1 — 티어 이름이 있으면 이름으로, 없으면 RP 구간으로 마크를 고른다 */
  function bandImg(rp, name, party) {
    try {
      if (window.tierMark) return tierMark(name, Number(rp) || 0, !!party) || 'solo_100';
      return (bandOf(Number(rp) || 0) || { img: 'solo_100' }).img || 'solo_100';
    } catch (e) { return 'solo_100'; }
  }

  function searchResultBox(html) {
    const box = $('#br-search-result');
    if (!box) return;
    box.hidden = false;
    box.innerHTML = html;
  }

  async function searchUser() {
    const input = $('#br-search-input');
    const nick = input ? String(input.value || '').trim() : '';
    if (!nick) return toast('검색할 서든어택 닉네임을 입력해 주세요', false);
    if (!AL.real) return notReady();
    /* v1.5.0 (#13) — 병영수첩 주소(...SA/detail)를 붙여넣으면 ID 로 바로 연결한다 */
    if (/[0-9A-Fa-f]{16}SA/.test(nick)) {
      busy(true, '병영수첩 ID 로 닉네임을 확인하는 중…');
      const linked = await call('link_barracks_url', nick);
      busy(false);
      if (linked && linked.state) applyState(linked.state);
      searchResultBox(`<div class="sr-none">${esc((linked && linked.message) || '병영수첩 ID 를 저장했습니다')}</div>`);
      toast((linked && linked.message) || '병영수첩 ID 를 저장했습니다', !!(linked && linked.ok), 5200);
      if (linked && linked.ok && linked.nickname) { input.value = linked.nickname; await searchUser(); }
      return;
    }
    searchResultBox('<div class="sr-none">조회 중…</div>');
    const op = opStart(`'${nick}' 계정을 확인하는 중…`);
    let result;
    try {
      result = await call('search_user', nick, null, op.token);
    } finally {
      opEnd(op);
    }
    if (opCancelled(op)) {
      searchResultBox('<div class="sr-none">조회를 중지했습니다</div>');
      await syncAfterDiscard(result);
      return;
    }
    if (!result || !result.ok) {
      searchResultBox(`<div class="sr-none">${esc((result && result.message) || '조회하지 못했습니다')}</div>`);
      return;
    }
    if (!result.found) {
      searchResultBox(`<div class="sr-none"><b>'${esc(nick)}'</b> · 조회 결과 없음</div>`);
      return;
    }
    const u = result.user || {};
    searchResultBox(`
      <div class="sr-hit" data-peek="1" data-nick="${esc(u.name)}" data-ouid="${esc(u.ouid)}">
        <div class="emb"><img src="assets/${escAttr(bandImg(u.solo, u.solo_tier, false))}.png" alt="${escAttr(u.solo_tier || '')}"></div>
        <div style="min-width:0">
          <div class="nm">${esc(u.name)}</div>
          <div class="meta">솔로 ${esc(u.solo_tier || '언랭크')} · ${n0(u.solo)} RP · ${esc(u.clan && u.clan !== '-' ? u.clan + ' 클랜' : '클랜 없음')}${u.party ? ' · 파티 ' + n0(u.party) + ' RP' : ''}</div>
        </div>
        <span class="go">클릭해서 병영수첩 보기 ›</span>
      </div>`);
  }

  async function openPeek(nick, ouid) {
    if (!AL.real) return notReady();
    const op = opStart(`'${nick}' 병영수첩을 불러오는 중… (최근 100판)`);
    let result;
    try {
      result = await call('lookup_barracks', nick, ouid, null, op.token);
    } finally {
      opEnd(op);
    }
    if (opCancelled(op)) { await syncAfterDiscard(result); return; }   // 중지 — 보던 화면 그대로
    if (!result || !result.ok) return fail(result, '병영수첩을 불러오지 못했습니다');
    AL.peek = result.barracks || null;
    renderPeek();
    if (typeof showScreen === 'function') showScreen('barracks');
    toast(`🪖 ${(AL.peek || {}).nickname || nick} 병영수첩을 보고 있습니다`, true);
  }

  function peekGoals(barracks) {
    const st = (barracks && barracks.stats) || {};
    const tier = (barracks && barracks.tier) || {};
    const g = ((AL.state && AL.state.settings) || {}).goals || {};
    const rows = [
      ['목표 승률', Number(st.win || 0), Number(g.win || 55), '%'],
      ['목표 K/D', Number(st.kd || 0), Number(g.kd || 60), '%'],
      ['목표 평균 딜량', Number(st.dmg || 0), Number(g.dmg || 1400), ''],
      ['목표 솔로 RP', Number(((tier.solo || {}).rp) || 0), Number(g.rp || 4000), '']
    ];
    GOALS = rows.map(([label, cur, tgt, unit]) => {
      const gap = cur - tgt;
      return { label, cur: Math.round(cur * 10) / 10, tgt, unit, gap,
               gaptxt: `${Math.abs(gap).toFixed(1)}`.replace(/\.0$/, '') };
    });
    if (typeof drawGoals === 'function') drawGoals();
  }

  function renderPeek() {
    const bar = $('#br-peek-bar');
    const nameEl = $('#br-peek-name');
    const on = !!AL.peek;
    if (bar) bar.hidden = !on;
    if (nameEl) nameEl.textContent = on ? (AL.peek.nickname || '—') : '—';
    if (on) {
      renderBarracks(AL.peek, AL.state);
      peekGoals(AL.peek);
    } else if (AL.state) {
      renderBarracks(AL.state.barracks, AL.state);
      if (Array.isArray(AL.state.goals)) {
        GOALS = AL.state.goals.map((g) => ({ label: g.label, cur: g.cur, tgt: g.tgt,
          unit: g.unit || '', gap: g.gap, gaptxt: g.gaptxt }));
        if (typeof drawGoals === 'function') drawGoals();
      }
    }
  }
  AL.renderPeek = renderPeek;

  /* ==================================================================
     최적화 유틸
     ================================================================== */
  function changeBundle(result, mode) {
    const rows = (result && result.changes) || [];
    const baseRows = (result && result.base_changes) || [];
    const count = rows.length + baseRows.length;
    return {
      rows,
      base_rows: baseRows,
      files: (result && result.files) || [],
      profile_items: (result && result.profile_items) || [],
      checklist: (result && result.checklist) || [],
      reason: (result && result.unchanged_reason) || '',
      message: (result && result.message) || '',
      mode: (result && result.mode) || mode,
      at: (AL.state && AL.state.meta && AL.state.meta.now) || '',
      count
    };
  }

  async function applyNvidia(mode) {
    /* v2.0.5 — UI는 '서든어택 그래픽 최적화' 버튼 하나만 보낸다(rifle). 라플·스나 팩의
       suddenattack.exe 프로필 값이 같아서 예전처럼 나눠 적용할 이유가 없다.
       API는 하위 호환으로 rifle / sniper 를 그대로 받는다. */
    if (!['rifle', 'sniper'].includes(String(mode))) mode = 'rifle';
    busy(true, '그래픽 최적화 적용 중… (Drs DB 백업 후 교체)');
    let result = await call('apply_nvidia_profile', mode, false);
    busy(false);
    if (result && !result.ok && (result.can_elevate || result.needs_admin)) {
      // 관리자 권한이 필요 → UAC 승인 요청 (사용자 확인 후)
      const go = window.confirm(`${result.message}\n\n지금 관리자 권한으로 다시 적용할까요?`);
      if (!go) return;
      busy(true, '관리자 권한 요청 중… (UAC 창 확인)');
      const help = await call('apply_nvidia_profile', mode, true);
      if (!help || !help.ok) { busy(false); return fail(help, '관리자 권한 요청을 보내지 못했습니다'); }
      busy(true, '관리자 권한으로 적용하는 중… (UAC 승인 후 최대 30초)');
      result = await call('wait_elevated_result', 30);
      busy(false);
      if (!result || !result.ok) return fail(result, result && result.timeout
        ? 'UAC 창을 승인했는지 확인해 주세요' : '관리자 권한 적용에 실패했습니다');
    }
    if (!result || !result.ok) return fail(result, '프로필을 적용하지 못했습니다');
    if (result.state) applyState(result.state);
    const bundle = changeBundle(result, mode);
    LAST_CHANGES = bundle;
    AL.lastChanges = bundle;
    toast(result.message || (result.game_running
      ? '✅ 적용 완료! 서든어택을 재실행해야 적용됩니다'
      : '그래픽 최적화 적용 완료'), true, 5200);
    /* 항상 변경 내역 창을 연다 — 바뀐 값이 없으면 이유와 현재 프로필 값을 보여 준다 */
    setTimeout(() => {
      if (typeof window.openChanges === 'function') window.openChanges(bundle);
    }, 180);
  }

  async function toggleAlias() {
    const on = !UTIL.alias;
    busy(true, on ? '그래픽 설정 적용 중…' : '그래픽 설정 복구 중…');
    const result = on
      ? await call('apply_nvidia_profile', 'stairfix', false)
      : await call('toggle_nvidia_alias', false);
    busy(false);
    if (!result || !result.ok) return fail(result, '그래픽 설정을 바꾸지 못했습니다');
    if (result.state) applyState(result.state);
    toast(result.message || (on ? '✨ 그래픽 호환 설정 적용' : '✨ 그래픽 설정 복구'), true);
  }

  async function restoreNvidia() {
    if (!UTIL.rifle && !UTIL.sniper && !UTIL.alias) {
      toast('복구할 적용 내역이 없습니다 · 지금은 기본값 상태', false);
      return;
    }
    busy(true, '기본값 복구 중…');
    let result = await call('restore_nvidia_profile');
    if (result && !result.ok && (result.can_elevate || result.needs_admin)) {
      const go = window.confirm(`${result.message}\n\n지금 관리자 권한으로 복구할까요?`);
      if (!go) { busy(false); return; }
      const help = await call('restore_nvidia_profile', null, true);
      if (!help || !help.ok) { busy(false); return fail(help, '관리자 권한 요청을 보내지 못했습니다'); }
      busy(true, '관리자 권한으로 복구하는 중… (UAC 승인 후 최대 30초)');
      result = await call('wait_elevated_result', 30);
    }
    busy(false);
    if (!result || !result.ok) return fail(result, '복구하지 못했습니다 · 관리자 권한이 필요할 수 있습니다');
    if (result.state) applyState(result.state);
    toast(result.message || '↩️ 기본값 복구했습니다', true);
  }

  async function toggleAccel() {
    const next = !UTIL.accel;
    busy(true, next ? '마우스 가속 켜는 중…' : '마우스 가속 끄는 중…');
    const result = await call('set_mouse_accel', next);
    busy(false);
    if (!result || !result.ok) return fail(result, '마우스 설정을 바꾸지 못했습니다');
    if (result.state) applyState(result.state);
    toast(result.message || (next ? '마우스 가속을 켰습니다' : '🖱️ 마우스 가속 끄기 완료'), true);
  }

  async function backupNow() {
    busy(true, '내 기록을 백업하는 중…');
    const result = await call('export_backup');
    busy(false);
    if (!result || !result.ok) return fail(result, '백업하지 못했습니다');
    if (result.state) applyState(result.state);
    toast(result.message || `💾 백업 완료 · ${result.path || ''}`, true);
  }

  async function restoreBackup() {
    busy(true, '백업 파일을 불러오는 중…');
    const result = await call('import_backup');
    busy(false);
    if (result && result.cancelled) return toast(result.message || '파일 선택이 취소되었습니다', false);
    if (!result || !result.ok) return fail(result, '기록을 불러오지 못했습니다');
    if (result.state) applyState(result.state);
    toast(result.message || '📂 기록 불러오기 완료', true);
  }

  /* ==================================================================
     클라우드
     ================================================================== */
  let cloudMode = 'signin';

  function openCloudModal(mode) {
    cloudMode = mode || 'signin';
    const mask = $('#cloud-mask');
    if (!mask) return;
    const email = $('#cloud-email');
    if (email && !email.value && AL.state?.cloud?.email) email.value = AL.state.cloud.email;
    const keep = $('#cloud-keep');                       // v2.1.5 · 기본 꺼짐
    if (keep) keep.checked = !!((AL.state || {}).cloud || {}).keep;
    setCloudMode(cloudMode);
    mask.classList.add('show');
  }
  AL.openCloudModal = openCloudModal;

  function setCloudMode(mode) {
    cloudMode = mode;
    $$('#cloud-tabs button').forEach((b) => b.classList.toggle('on', b.dataset.tab === mode));
    const submit = $('#cloud-submit');
    if (submit) submit.textContent = mode === 'signup' ? '회원가입' : '로그인';
    const note = $('#cloud-note');
    if (note) {
      note.innerHTML = mode === 'signup'
        ? '가입 후 인증 메일의 링크를 눌러야 로그인됩니다 · 이미 가입된 이메일이면 로그인 탭을 쓰세요.'
        : 'Supabase 프로젝트에 이메일 로그인이 켜져 있어야 합니다.';
    }
  }

  async function submitCloud() {
    const email = ($('#cloud-email') || {}).value || '';
    const pw = ($('#cloud-pw') || {}).value || '';
    if (!email.includes('@')) return toast('이메일을 확인해 주세요', false);
    if (pw.length < 6) return toast('비밀번호는 6자 이상이어야 합니다', false);
    const btn = $('#cloud-submit');
    if (btn) { btn.disabled = true; btn.textContent = '처리 중…'; }
    busy(true, cloudMode === 'signup' ? '회원가입 처리 중…' : '로그인 중…');
    const keep = !!($('#cloud-keep') || {}).checked;    // v2.1.5 · 기본 꺼짐
    const result = cloudMode === 'signup'
      ? await call('cloud_signup', email, pw, keep)
      : await call('cloud_signin', email, pw, keep);
    busy(false);
    if (btn) {
      btn.disabled = false;
      btn.textContent = cloudMode === 'signup' ? '회원가입' : '로그인';
    }
    if (!result || !result.ok) return fail(result, '로그인에 실패했습니다');
    if (result.state) applyState(result.state);
    if (result.needs_confirmation) {
      toast(result.message || '가입 확인 메일을 보냈습니다 · 메일 인증 후 로그인해 주세요', true);
      return;
    }
    const mask = $('#cloud-mask');
    if (mask) mask.classList.remove('show');
    toast(result.message || '☁️ 클라우드 로그인 완료', true);
  }

  async function cloudAction(kind) {
    if (kind === 'check') {
      const url = ($('#set-sb-url') || {}).value || '';
      const key = ($('#set-sb-key') || {}).value || '';
      busy(true, 'Supabase 연결 확인 중…');
      const result = await call('save_cloud_config', url.trim(), key.trim());
      busy(false);
      if (result && result.state) applyState(result.state);
      const probe = (result && result.probe) || {};
      toast(probe.message || (probe.ok ? 'Supabase 연결 확인됨' : '연결하지 못했습니다'), !!probe.ok);
      return;
    }
    if (kind === 'out') {
      const result = await call('cloud_signout');
      if (result && result.state) applyState(result.state);
      toast((result && result.message) || '로그아웃했습니다', true);
      return;
    }
    if (kind === 'push') {
      busy(true, '클라우드에 올리는 중…');
      const result = await call('cloud_push');
      busy(false);
      if (!result || !result.ok) return fail(result, '클라우드에 올리지 못했습니다');
      if (result.state) applyState(result.state);
      toast(result.message || '☁️ 클라우드에 기록을 올렸습니다', true);
      return;
    }
    if (kind === 'pull') {
      if (!window.confirm('클라우드 기록으로 덮어씁니다. 현재 상태는 백업 파일로 보관됩니다. 계속할까요?')) return;
      busy(true, '클라우드 기록을 내려받는 중…');
      const result = await call('cloud_pull');
      busy(false);
      if (!result || !result.ok) return fail(result, '내려받지 못했습니다');
      if (result.state) applyState(result.state);
      toast(result.message || '☁️ 클라우드 기록을 내려받았습니다', true);
    }
  }

  /* ==================================================================
     v1.2.0 — 인사이트(잔디·최근 폼) · 업데이트 · 트레이
     · 5분 워밍업 · 리포트 카드 · 1:1 비교 · 전원/게임 모드 · 플레이리스트
     ================================================================== */

  function renderUpdate(update) {
    if (update) AL.update = update;
    const data = AL.update || null;
    const bar = $('#update-banner');
    const ver = $('#update-banner-ver');
    const show = !!(data && data.ok && data.newer);
    if (bar) {
      bar.hidden = !show;
      if (show) {
        bar.title = `${data.message || '새 버전이 있습니다'} · 클릭하면 릴리스 페이지가 열립니다`;
        if (ver) ver.textContent = data.latest ? ('v' + String(data.latest).replace(/^v/, '')) : (data.name || '새 빌드');
      }
    }
    const info = $('#set-update-info');
    if (info) {
      if (!data) info.textContent = `현재 v${(AL.state && AL.state.meta && AL.state.meta.version) || '1.2.0'} · 업데이트를 확인해 보세요`;
      else if (data.ok && data.newer && data.latest) info.textContent = `새 버전 v${data.latest} 있음 · ${fmtLabel(data.published_at)} 공개`;
      else if (data.ok && data.newer) info.textContent = `새 빌드 있음 · ${data.name || 'Latest build'} (${String(data.build_at || '').slice(0, 16).replace('T', ' ')})`;
      else if (data.ok) info.textContent = `최신입니다 · v${data.current}`;
      else info.textContent = data.message || '업데이트를 확인하지 못했습니다';
      info.classList.toggle('on', !!(data && data.ok && !data.newer));
    }
  }

  async function checkUpdate(force, silent) {
    if (!AL.real) {
      if (!silent) toast('앱(.exe)에서 실행하면 새 버전을 확인합니다', false);
      return;
    }
    if (!silent) toast('🔎 새 버전을 확인하는 중…', true, 1600);
    const result = await call('check_update', force !== false);
    if (!result) return;
    if (result.pending) { if (!silent) toast(result.message || '확인 중입니다', true); return; }
    AL.update = result;
    renderUpdate(result);
    if (silent) {
      if (result.ok && result.newer) toast(`${result.message} · 상단 배너를 눌러 내려받으세요`, true, 6000);
      return result;
    }
    if (!result.ok) return toast(result.message || '업데이트를 확인하지 못했습니다', false);
    if (!result.newer) return toast(result.message || '최신 버전입니다', true);
    if (window.confirm(`${result.message}\n\n지금 릴리스 페이지를 열까요?`)) {
      call('open_external', result.url || result.download || '');
    } else {
      toast(result.message, true);
    }
  }

  function renderTray(trayState) {
    if (trayState) AL.tray = trayState;
    renderSettingsTray(AL.tray);
  }

  function renderSettingsTray(trayState) {
    const box = $('#set-tray-state');
    if (!box) return;
    const t = trayState || {};
    if (!t.supported) {
      box.textContent = '트레이 · 단축키는 윈도우에서만 동작합니다';
      return;
    }
    const bits = [];
    bits.push(t.icon ? '트레이 아이콘 켜짐' : '트레이 아이콘 꺼짐');
    if (t.background) bits.push('닫으면 숨기기');
    box.textContent = bits.join(' · ') + (t.error ? ` · ${t.error}` : '');
  }

  /* ------------------------------------------------------------ 백그라운드 상태 갱신 */




  /* ------------------------------------------------------------ 5분 워밍업 */
  /* ---------- 오늘 훈련 시작 팝업 (바로 Steam 을 켜지 않는다) ---------- */





  /* ------------------------------------------------------------ 1:1 전적 비교 */

  /* v2.0.1 — showCompare 가 v1 삭제 때 함께 빠져 순위표 클릭이 오류로 끝났다 */
  function showCompare(cmp) {
    const mask = $('#compare-mask');
    const box = $('#cmp-result');
    if (!mask || !box) return;
    if (!cmp) { box.innerHTML = '<div class="mnote" style="display:block">비교할 값이 없습니다</div>'; }
    else {
      const rows = cmp.rows || [];
      const head = `<div class="cmp-grid">
        <div class="duo-card"><div class="nm">${esc((cmp.me || {}).name)}</div>
          <div class="m">솔로 ${esc((cmp.me || {}).solo_tier || '—')} · 파티 ${esc((cmp.me || {}).party_tier || '—')}</div></div>
        <div class="duo-card"><div class="nm">${esc((cmp.friend || {}).name)}</div>
          <div class="m">솔로 ${esc((cmp.friend || {}).solo_tier || '—')} · 파티 ${esc((cmp.friend || {}).party_tier || '—')}</div></div>
      </div>`;
      const body = rows.map((r) => {
        const up = r.better === 'me';
        const tie = r.better === 'none';
        const a = r.text ? esc(r.me) : `${esc(r.me == null ? '—' : r.me)}${esc(r.unit || '')}`;
        const b = r.text ? esc(r.friend) : `${esc(r.friend == null ? '—' : r.friend)}${esc(r.unit || '')}`;
        return `<div class="duo-pairs"><div class="row">
          <span class="${up ? 'up' : ''}">${a}</span>
          <span class="map">${esc(r.label)}</span>
          <b class="${tie ? '' : up ? 'down' : 'up'}">${b}</b>
        </div></div>`;
      }).join('');
      box.innerHTML = `${head}<div class="duo-verdict ${(cmp.score || {}).me >= (cmp.score || {}).friend ? 'good' : 'mid'}">
          <b>${esc(cmp.verdict || '')}</b><span>${n0((cmp.score || {}).me)} : ${n0((cmp.score || {}).friend)}</span></div>
        ${body}
        <div class="mnote" style="display:block">${esc(cmp.note || '')}</div>`;
    }
    mask.classList.add('show');
  }

  async function compareFriend(name) {
    if (!AL.real) return toast('앱(.exe)에서 1:1 비교를 볼 수 있습니다', false);
    const result = await call('compare_friend', name);
    if (!result || !result.ok) return fail(result, '비교할 전적이 없습니다');
    showCompare(result.compare);
  }


  AL.compareFriend = compareFriend;
  AL.showCompare = showCompare;

  /* ------------------------------------------------------------ 주간 목표 수정 */


  /* ------------------------------------------------------------ 전원 · 게임 모드 */
  function renderPerf(perf) {
    if (!perf) return;
    AL.perf = perf;
    const gmOn = !!(perf.game_mode && perf.game_mode.enabled === true);
    /* v1.3.1 — 스위치는 '지금 적용해 둔 상태'로 판단한다.
       powercfg /duplicatescheme 으로 새 GUID 가 생기면 perf.optimal 이 false 로
       남아, 적용했는데도 스위치가 왼쪽에 머무르던 버그를 없앤다. */
    const optimal = !!(perf.active || perf.applied || perf.optimal);
    UTIL_PERF.on = optimal;
    const sw = $('#perf-switch');
    if (sw) {
      sw.classList.toggle('on', optimal);
      sw.setAttribute('aria-checked', optimal ? 'true' : 'false');
    }
    const detail = $('#perf-detail');
    if (detail) {
      const power = perf.power ? (perf.power.name || perf.power.guid) : (perf.label || '—');
      detail.textContent = `전원 옵션 ${power} · 게임 모드 ${gmOn ? '켜짐' : '꺼짐'}`;
    }
    const chip = $('#perf-chip');
    if (chip) {
      chip.textContent = !perf.supported ? '윈도우 전용' : (optimal ? '적용됨' : '대기');
      chip.className = 'ustate' + (optimal ? ' on' : (perf.supported ? ' warn' : ''));
    }
    const stateEl = $('#perf-state');
    if (stateEl) {
      const gm = perf.game_mode || {};
      const gmTxt = gm.enabled === true ? '켜짐' : (gm.enabled === false ? '꺼짐' : '기본값');
      stateEl.textContent = `게임 모드 ${gmTxt} · ${optimal ? '적용됨' : '적용 전'}`;
      stateEl.className = '';
    }
    const label = $('#perf-label');
    if (label) {
      const power = perf.power ? (perf.power.name || perf.power.guid) : (perf.label || '—');
      label.textContent = `전원 옵션 · ${power}`;
    }
  }

  async function perfRefresh(force) {
    if (!AL.real) return;
    const result = await call('perf_state', !!force);
    if (result && result.ok) renderPerf(result.perf);
  }

  async function togglePerfSwitch() {
    if (!AL.real) {
      UTIL_PERF.on = !UTIL_PERF.on;
      if (typeof renderPerfSwitch === 'function') renderPerfSwitch();
      return toast(UTIL_PERF.on ? '⚡ 고성능 전원 + 게임 모드 적용' : '↩️ 원래 전원 옵션으로 복구', true);
    }
    const on = !(AL.perf && (AL.perf.active || AL.perf.applied || AL.perf.optimal));
    if (on) return perfApply();
    return perfRestore();
  }

  async function perfApply() {
    if (!AL.real) return toast('앱(.exe)에서 적용할 수 있습니다', false);
    busy(true, '전원 옵션 · 게임 모드를 적용하는 중…');
    const result = await call('apply_perf_mode');
    busy(false);
    if (!result) return;
    if (result.perf) renderPerf(result.perf);
    toast(result.message || (result.ok ? '⚡ 적용 완료' : '적용하지 못했습니다'), !!result.ok, 5200);
  }

  async function perfRestore() {
    if (!AL.real) return toast('앱(.exe)에서 복구할 수 있습니다', false);
    busy(true, '원래 전원 옵션으로 복구하는 중…');
    const result = await call('restore_perf_mode');
    busy(false);
    if (!result) return;
    if (result.perf) renderPerf(result.perf);
    toast(result.message || (result.ok ? '원래대로 복구했습니다' : '복구 지점이 없습니다'), !!result.ok, 5200);
  }

  /* ------------------------------------------------------------ 리포트 카드 PNG */
  function rr(g, x, y, w, h, r) {
    const rad = Math.max(0, Math.min(r, h / 2, w / 2));
    g.beginPath();
    g.moveTo(x + rad, y);
    g.arcTo(x + w, y, x + w, y + h, rad);
    g.arcTo(x + w, y + h, x, y + h, rad);
    g.arcTo(x, y + h, x, y, rad);
    g.arcTo(x, y, x + w, y, rad);
    g.closePath();
  }



  /* ------------------------------------------------------------ 트레이로 */
  async function trayHide() {
    if (!AL.real) return toast('앱(.exe)에서 트레이로 숨길 수 있습니다', false);
    const result = await call('tray_hide');
    if (!result || !result.ok) return fail(result, '트레이로 숨기지 못했습니다');
    toast(result.message || '트레이로 숨겼습니다', true, 5200);
  }

  /* 창을 다시 열면: 저장된 state 로 화면을 다시 그린다 */
  let lastAutoFill = 0;

  /* ==================================================================
     이벤트 연결
     ================================================================== */
  let bound = false;

  /* ==================================================================
     v1.4.0 — 스카우팅 · 듀오 시너지 · 맞춤 .plo · 온보딩 · 업데이트 · 연패 알림
     ================================================================== */
  const thCls = (v) => (Number(v) >= 75 ? 'hot' : Number(v) >= 55 ? 'mid' : 'low');



  function rolesApplied(rows) {
    const roles = AL.scoutRoles || {};
    return (rows || []).map((r) => {
      if (!r || !r.weapon) return r;
      const role = roles[r.name] || r.weapon.key;
      return { ...r, weapon: { ...r.weapon, key: role, label: role === 'sniper' ? '스나' : '라플', manual: !!roles[r.name] } };
    });
  }

  /* 화면에서 역할을 바꾸면 팀 스나수/전략을 즉시 다시 계산한다 (서버 규칙과 동일) */
  function localTeam(rows) {
    const players = (rows || []).filter((r) => r && !r.error);
    if (!players.length) return { threat: 0, label: '정보 없음', tips: [], snipers: [], sniper_count: 0, sniper_style: '' };
    const ranked = [...players].sort((a, b) => (b.threat || 0) - (a.threat || 0));
    const avg = players.reduce((a, r) => a + (r.threat || 0), 0) / players.length;
    const threat = Math.round(Math.min(100, avg * 0.65 + (ranked[0].threat || 0) * 0.35));
    const label = threat >= 75 ? '위협' : threat >= 55 ? '경계' : threat >= 35 ? '평범' : '무난';
    const snipers = players.filter((r) => (r.weapon || {}).key === 'sniper')
      .sort((a, b) => ((b.weapon || {}).sniper_kd || 0) - ((a.weapon || {}).sniper_kd || 0));
    const core = snipers.slice(0, 2);
    const count = snipers.length;
    let style = '';
    let styleText = '';
    const teamSize = players.length;
    if (count >= 4 || (count === 3 && teamSize >= 6)) {
      style = `${count}스나 과다`;
      styleText = `상대 스나 ${count}명 — 연막·플래시로 시야를 끊고 숏·중거리 러시로 붙어서 싸우면 유리합니다.`;
    } else if (count === 2) {
      style = teamSize >= 6 ? '정석 2스나' : '정석 1~2스나';
      styleText = '상대가 2스나 조합입니다. A롱·설대 긴 각만 피하고 2스나 각이 겹치는 구간을 먼저 끊으세요.';
    } else if (count === 1) {
      style = teamSize <= 5 ? '1스나 변칙' : '0~1스나 · 라플 위주';
      styleText = `상대 스나가 ${count}명뿐인 라플 위주 팀입니다. 긴 거리에서 견제하며 먼 각에서 먼저 한 명을 따면 유리합니다.`;
    } else {
      style = '스나 없음 · 라플 위주';
      styleText = '상대에 스나가 없습니다. 긴 각에서 먼저 한 명을 따고 천천히 밀어붙이면 유리합니다.';
    }
    const tips = [];
    tips.push(`가장 위협적인 상대는 ${ranked[0].name} (${ranked[0].threat_label} ${ranked[0].threat}) — 솔로 ${ranked[0].solo_tier || '—'} · 최근 폼 K/D ${ranked[0].kd == null ? '—' : ranked[0].kd}%.`);
    if (core.length) {
      tips.push(`핵심 스나수 — ${core.map((c) => `${c.name}(스나 K/D ${(c.weapon || {}).sniper_kd == null ? '—' : (c.weapon || {}).sniper_kd}%)`).join(', ')}. 이 둘의 각을 동시에 주지 말고 연막으로 순서를 나눠 끊으세요.`);
    }
    tips.push(styleText);
    const weak = players.map((r) => (r.weak_maps || [])[0]).find(Boolean);
    if (weak) tips.push(`상대들이 약한 맵 ${weak.map} 를 유도하면 승률이 올라갑니다.`);
    const sniperCount = count;
    const rifleCount = players.length - sniperCount;
    const teamN = players.length;
    const ideal = teamN <= 5 ? (sniperCount === 1 || sniperCount === 2) : sniperCount === 2;
    const balance = ideal ? 100 : sniperCount === 3 ? 74 : sniperCount === 0 ? 52
      : sniperCount === 4 ? 44 : 24;
    const balanceTxt = ideal ? (teamN <= 5 ? '정석 1~2스나' : '정석 2스나')
      : sniperCount === 3 ? '3스나 편중' : sniperCount === 0 ? '스나 없음'
      : sniperCount === 4 ? '4스나 편중' : `${sniperCount}스나 과다`;
    const top2 = ranked.slice(0, 2);
    const ace = Math.round(top2.reduce((a, r) => a + (r.threat || 0), 0) / Math.max(1, top2.length));
    const power = Math.round(players.reduce((a, r) => a + (r.threat || 0), 0) / players.length);
    const synScore = Math.round(balance * 0.45 + ace * 0.35 + power * 0.20);
    const synLabel = synScore >= 80 ? '완성형 조합' : synScore >= 65 ? '균형 잡힌 조합' : synScore >= 50 ? '무난한 조합' : '구멍 있는 조합';
    const synergy = { score: synScore, label: synLabel, balance, balance_txt: balanceTxt, ace,
      sniper_count: sniperCount, rifle_count: rifleCount,
      comment: `${balanceTxt} · 스나 ${sniperCount} / 라플 ${rifleCount} — 에이스 화력 ${ace}점` };
    /* 실전 전력 = 기본 티어력 + 조합 시너지 보정 */
    let adjust = 0;
    const notes = [];
    if (sniperCount === 2) { adjust += 6; notes.push('2스나 + 라플 보완 (+6)'); }
    else if (teamN <= 5 && sniperCount === 1 && rifleCount >= 3) { adjust += 5; notes.push('5:5 1스나 변칙 (+5)'); }
    else if (sniperCount > 2) { adjust -= 8 * (sniperCount - 2); notes.push(`스나 ${sniperCount}명 중복 (${-8 * (sniperCount - 2)})`); }
    else if (sniperCount === 0) { adjust -= 6; notes.push('스나 없음 (-6)'); }
    const styles = players.map((r) => (r.style || {}).key || '');
    const rushN = styles.filter((x) => x === 'rush').length;
    const stableN = styles.filter((x) => x === 'stable').length;
    const supportN = styles.filter((x) => x === 'support').length;
    const aceN = styles.filter((x) => x === 'ace').length;
    if (rushN >= 1 && (stableN >= 1 || supportN >= 1)) { adjust += 4; notes.push('돌격형 + 안정/지원형 상성 (+4)'); }
    if (stableN >= 3) { adjust -= 6; notes.push(`수비형 ${stableN}명 중복 (-6)`); }
    if (rushN >= 3) { adjust -= 4; notes.push(`돌격형 ${rushN}명 · 앵커 부재 (-4)`); }
    if (aceN >= 1) { adjust += 2; notes.push('에이스 캐리형 보유 (+2)'); }
    const byDmg = [...players].filter((r) => r.dmg).sort((a, b) => b.dmg - a.dmg)[0];
    const byWin = [...players].filter((r) => r.win != null).sort((a, b) => b.win - a.win)[0];
    if (byDmg && byWin) {
      if (byDmg.name !== byWin.name) { adjust += 4; notes.push('공격형+안정형 상호보완 (+4)'); }
      else { adjust += 1; notes.push('에이스 단일 의존 (+1)'); }
    }
    const namesSet = new Set(players.map((r) => r.name));
    let pairs = 0;
    let pairBonus = 0;
    players.forEach((r) => {
      Object.entries(r.team_mates || {}).forEach(([mate, stat]) => {
        if (mate === r.name || !namesSet.has(mate)) return;
        const g = Number((stat || {}).games || 0);
        if (g < 2) return;
        pairs += 1;
        const jointWin = Number((stat || {}).wins || 0) / g * 100;
        if (jointWin >= Number(r.win || 0) + 2) pairBonus += 5;
        else if (jointWin <= Number(r.win || 0) - 2) pairBonus -= 5;
      });
    });
    if (pairs) {
      pairBonus = Math.max(-10, Math.min(10, Math.round(pairBonus / Math.max(1, Math.floor(pairs / 2)))));
      adjust += pairBonus;
      notes.push(`합동 전적 케미 ${pairBonus >= 0 ? '+' : ''}${pairBonus}`);
    }
    const basePower = Math.round(avg);
    const force = { base: basePower, adjust, power: Math.max(0, Math.min(100, basePower + adjust)), notes, pairs };
    return { threat, label, tips, snipers: core, sniper_count: count, sniper_style: style, synergy, force };
  }

  function renderScoutSum(rows, team) {
    const sum = $('#scout-sum');
    if (!sum) return;
    if (!rows.length) { sum.hidden = true; sum.innerHTML = ''; return; }
    sum.hidden = false;
    const force = team.force || { base: 0, adjust: 0, power: 0, notes: [] };
    /* v2.2.5 — 상단 4칸을 하나로 줄여 '실전 전력'만 크게 남긴다 */
    sum.innerHTML = `<span class="lb">실전 전력</span>
      <div class="val">${force.power || 0}<i>${esc(team.synergy ? team.synergy.label : '')}</i></div>
      <div class="nl">${esc((force.notes || []).join(' · ') || '티어 · 포지션 · 합동 전적을 합산했습니다')}</div>`;
  }

  function renderScoutTips(rows, team) {
    const box = $('#scout-tips');
    if (!box) return;
    const tips = (team && team.tips) || [];
    box.innerHTML = tips.length
      ? tips.map((t) => `<div class="ti">${esc(t)}</div>`).join('')
      : `<div class="ti">${rows.length ? '아직 추천할 대응이 없습니다 · 상대를 더 조회해 보세요' : '상대를 조회하면 대응 팁이 나옵니다'}</div>`;
  }

  function scoutMapSummary(rows) {
    /* v1.5.0 (#12) — 이 상대들이 약한 맵 TOP · 강한 맵 TOP (판 수 가중 승률) */
    const table = new Map();
    rows.forEach((r) => {
      (r.maps || []).forEach((m) => {
        const name = String(m.map || '').trim();
        const g = Number(m.games || 0);
        if (!name || g <= 0) return;
        const slot = table.get(name) || { map: name, games: 0, win: 0 };
        slot.games += g;
        slot.win += Number(m.win || 0) * g;
        table.set(name, slot);
      });
    });
    const list = [...table.values()]
      .filter((s) => s.games >= 3)
      .map((s) => ({ map: s.map, games: s.games, win: s.win / s.games }));
    list.sort((a, b) => a.win - b.win);
    return { weak: list.slice(0, 3), strong: [...list].reverse().slice(0, 3) };
  }

  function renderScoutMaps(rows) {
    const box = $('#scout-maps');
    if (!box) return;
    /* v2.0.1 — 스카우팅은 경기 상세를 받지 않으므로 맵별 표본이 없다.
       (빈 카드 두 개를 남기지 않는다. 맵 분석은 병영수첩 '맵·약점' 화면에서 본다) */
    const hasMaps = rows.some((r) => (r.maps || []).length);
    if (!rows.length || !hasMaps) { box.hidden = true; box.innerHTML = ''; return; }
    const { weak, strong } = scoutMapSummary(rows);
    const line = (m) => {
      const src = window.mapImg ? window.mapImg(m.map) : '';
      const thumb = src
        ? `<span class="mthumb"><img src="${src}" alt=""></span>`
        : '<span class="mthumb"><svg viewBox="0 0 24 24"><use href="#i-map"/></svg></span>';
      return `<div class="sm-row">${thumb}<span class="nm">${esc(m.map)}</span>
        <span class="pc">${m.win.toFixed(1)}%</span><span class="pc" style="color:#5C6577">${m.games}판</span></div>`;
    };
    box.hidden = false;
    box.innerHTML = `
      <div class="sm-col">
        <div class="sm-hd">이 상대가 약한 맵 <b>TOP 3</b></div>
        ${weak.length ? weak.map(line).join('') : '<div class="sm-empty">표본이 쌓이면 표시됩니다</div>'}
      </div>
      <div class="sm-col">
        <div class="sm-hd">이 상대가 강한 맵 <b>TOP 3</b></div>
        ${strong.length ? strong.map(line).join('') : '<div class="sm-empty">표본이 쌓이면 표시됩니다</div>'}
      </div>`;
  }

  /* v2.0.1 — 티어 이름 약어 (그랜드마스터 II → 그마 II) */
  const SHORT_TIER = {
    '언랭크': '언랭', '브론즈': '브론즈', '실버': '실버', '골드': '골드', '마스터': '마스터',
    '그랜드마스터': '그마', '레전드': '레전', '불레전드': '불레', '별레전드': '별레'
  };
  function shortTier(name) {
    const text = String(name == null ? '' : name).trim();
    if (!text) return '언랭크';
    const parts = text.split(' ');
    const head = SHORT_TIER[parts[0]] || parts[0];
    return parts.length > 1 ? head + ' ' + parts.slice(1).join(' ') : head;
  }

  /* 2줄 카드용 짧은 티어 — '그랜드마스터'만 '그마'로 줄이고 나머지는 그대로 */
  function compactTier(name) {
    const text = String(name == null ? '' : name).trim();
    if (!text) return '언랭크';
    return text.replace(/^그랜드마스터/, '그마').replace(/^언랭크$/, '언랭');
  }

  /* 한 모드(솔로/파티) 랭크 칸 — 티어 · RP · 승률 · K/D */
  function scoutModeCell(stats, fallbackTier, fallbackRp, label) {
    const st = stats || {};
    const games = Number(st.games || 0);
    const rp = Number(st.rp != null ? st.rp : (fallbackRp || 0)) || 0;
    const tier = st.tier || fallbackTier || (rp > 0 ? '' : '언랭크');
    /* v2.2.6 — 2줄 카드의 아랫줄에 솔로·파티·무기가 같이 들어가도록 티어는 약어로 */
    const tierText = compactTier(tier || '언랭크');
    const win = st.win == null ? null : Number(st.win);
    const kd = st.kd == null ? null : Number(st.kd);
    const line1 = `${esc(tierText)}${rp > 0 ? ` · <span style="color:#7E8FA6">${n0(rp)}</span>` : ''}`;
    const line2 = games
      ? `${win == null ? '승률 —' : `승률 ${n0(win, 1)}%`}${kd == null ? '' : ` · K/D ${n0(kd, 1)}%`}`
      : '최근 표본 없음';
    const tip = games ? `최근 ${games}판 기준` : '최근 랭크전 표본이 없습니다';
    return `<div class="v mc" title="${escAttr(tip)}">${label ? `<label>${esc(label)}</label>` : ''}<b>${line1}</b><i>${line2}</i></div>`;
  }

  function renderScout(res) {
    const raw = (res && res.rows) || [];
    AL.scout = res || AL.scout || {};
    if (!AL.scoutRoles) AL.scoutRoles = {};
    const rows = rolesApplied(raw);
    const team = rows.length ? localTeam(rows) : ((res && res.team) || {});
    renderScoutSum(rows, team);
    renderScoutTips(rows, team);
    renderScoutMaps(rows);
    const table = $('#scout-table');
    if (table) {
      if (!rows.length) {
        table.innerHTML = '<div class="empty">상대 닉네임을 입력하고 <b>조회</b>를 누르면 비교표가 나옵니다</div>';
      } else {
        const head = `<div class="scout-row hd"><span class="l">상대</span><span>솔로 · 파티 랭크 / 무기</span></div>`;
        const coreNames = new Set((team.snipers || []).map((s) => s.name));
        const body = rows.map((r) => {
          if (r.error) {
            return `<div class="scout-row" style="border-color:rgba(239,68,68,.28)">
              <div class="sr-top"><div class="nm"><b>${esc(r.name)}</b></div>
                <span class="th hot">${esc(r.error)}</span></div></div>`;
          }
          const w = r.weapon || {};
          const core = coreNames.has(r.name);
          const styleDesc = (r.style && r.style.desc) || '';
          const form = `최근 ${r.form && r.form.games ? n0(r.form.games) : n0(r.games)}판 폼${r.form && r.form.streak >= 2 ? ' · ' + n0(r.form.streak) + '연승' : ''}`;
          return `<div class="scout-row"${core ? ' style="border-color:rgba(56,189,248,.34);background:rgba(56,189,248,.06)"' : ''}>
            <div class="sr-top">
              <div class="nm">
                <b>${esc(r.name)}</b>
                ${core ? '<span style="flex:0 0 auto;font-size:7.6px;color:#A9E5F8;font-weight:800;border:1px solid rgba(56,189,248,.32);border-radius:3px;padding:0 3px">핵심 스나</span>' : ''}
                ${r.style ? `<span style="flex:0 0 auto;font-size:7.6px;color:#FCD9A0;font-weight:800;background:rgba(245,158,11,.12);border:1px solid rgba(245,158,11,.24);border-radius:3px;padding:0 3px" title="${escAttr(styleDesc)}">${esc(r.style.emoji || '')} ${esc(r.style.label || '')}</span>` : ''}
              </div>
              <span class="sr-meta">${r.clan && r.clan !== '-' ? esc(r.clan) + ' 클랜 · ' : ''}${form}</span>
              <span class="th ${thCls(r.threat)}">${n0(r.threat)} · ${esc(r.threat_label || '')}</span>
            </div>
            <div class="sr-bot">
              ${scoutModeCell(r.solo_stats, r.solo_tier, r.solo, '솔로')}
              ${scoutModeCell(r.party_stats, r.party_tier, r.party, '파티')}
              <div class="sr-wp" title="스나 K/D ${w.sniper_kd == null ? '—' : n0(w.sniper_kd, 1)}% · 라플 K/D ${w.assault_kd == null ? '—' : n0(w.assault_kd, 1)}% · 클릭해서 스나 ↔ 라플">
                <label>무기</label>
                <button class="btn-tiny" data-role="${escAttr(r.name)}" title="클릭해서 역할을 스나 ↔ 라플 로 바꿉니다" style="height:18px;font-size:8.5px;padding:0 5px">${esc(w.manual ? w.label : (w.estimate || w.label || '—'))}</button>
                <i>스나 ${w.sniper_kd == null ? '—' : n0(w.sniper_kd, 1)} · 라플 ${w.assault_kd == null ? '—' : n0(w.assault_kd, 1)}</i>
              </div>
            </div>
          </div>`;
        }).join('');
        table.innerHTML = head + body;
      }
    }
  }

  function openDuo() {
    const mask = $('#duo-mask');
    if (mask) mask.classList.add('show');
    if (AL.real && !AL.duoRankLoaded) { AL.duoRankLoaded = true; runDuoRank(); }
    const input = $('#duo-nick');
    if (input && !input.value) {
      const friend = (MEMBERS || []).find((m) => !m.me && m.name);
      if (friend) input.value = friend.name;
    }
  }

  async function runDuo() {
    const input = $('#duo-nick');
    const names = String(input ? input.value : '').trim();
    if (!names) { toast('함께 뛰는 친구 닉네임을 입력해 주세요', false); return; }
    if (!AL.real) { renderDuo({ available: false, reason: '앱(.exe)에서 내 최근 매치 기록으로 분석합니다', friend: names }); return; }
    busy(true, '최근 매치에서 함께 뛴 판을 찾는 중…');
    const res = await call('duo_synergy', names);
    busy(false);
    AL.duo = res;
    renderDuo(res || {});
  }

  function renderDuo(d) {
    const box = $('#duo-body');
    if (!box) return;
    if (!d || !d.available) {
      box.innerHTML = `<div class="digest-advice" style="background:rgba(245,158,11,.07);border-color:rgba(245,158,11,.24);color:#FDE8BD">
          <span class="ic">🤝</span><span>${esc((d && (d.reason || d.label)) || '함께 뛴 판을 찾지 못했습니다')}</span></div>
        <div class="mnote">병영수첩의 <b>전적 불러오기</b>를 한 번 실행해 두면 최근 100판의 같은 팀 정보로 비교합니다.</div>`;
      return;
    }
    const t = d.together || {};
    const a = d.alone || {};
    const dl = d.delta || {};
    const fmt = (v, u) => (v === null || v === undefined ? '—' : (u === '%' ? Number(v).toFixed(1) + '%' : n0(v)));
    box.innerHTML = `
      <div class="duo-grid">
        <div class="duo-card together"><span>함께 뛴 판</span><b>${fmt(t.win, '%')}</b><i>승률 · ${t.games || 0}판</i></div>
        <div class="duo-card alone"><span>혼자 뛴 판</span><b>${fmt(a.win, '%')}</b><i>승률 · ${a.games || 0}판</i></div>
        <div class="duo-card"><span>차이</span><b style="color:${(dl.win || 0) >= 0 ? '#6EE7C0' : '#F7AFAE'}">${dl.win == null ? '—' : (dl.win > 0 ? '+' : '') + dl.win + '%p'}</b><i>K/D ${dl.kd == null ? '—' : (dl.kd > 0 ? '+' : '') + dl.kd + '%'} · 딜 ${dl.dmg == null ? '—' : (dl.dmg > 0 ? '+' : '') + n0(dl.dmg)}</i></div>
      </div>
      <div class="digest-advice" style="background:rgba(52,211,153,.07);border-color:rgba(52,211,153,.26);color:#CFF6E6">
        <span class="ic">${d.tone === 'warn' ? '⚠️' : '🤝'}</span><span><b>${esc(d.verdict || '')}</b> · ${esc(d.label || '')}</span>
      </div>
      ${d.force ? `<div style="display:flex;align-items:center;gap:8px;padding:7px 10px;border-radius:8px;background:rgba(148,163,184,.05);border:1px solid rgba(148,163,184,.12);font-size:10px;font-weight:700;color:#93A4BA">
        <span>기본 전력 <b class="num" style="color:#C7D3E4">${d.force.base}</b></span>
        <span style="color:#4E5C72">+</span>
        <span>케미 보정 <b class="num" style="color:${d.force.adjust >= 0 ? '#6EE7C0' : '#F7AFAE'}">${d.force.adjust > 0 ? '+' : ''}${d.force.adjust}</b></span>
        <span style="color:#4E5C72">=</span>
        <span>실전 전력 <b class="num" style="color:#FDE8BD;font-size:12px">${d.force.power}</b></span>
        <span style="margin-left:auto;font-size:9px;color:#7E8FA6">${(d.force.notes || []).join(' · ')}</span>
      </div>` : ''}`;
  }

  function renderUtilRecent(st) {
    const opp = $('#util-opp');
    const friends = $('#util-friends');
    const meta = $('#util-recent-meta');
    if (!opp || !friends) return;
    const barracks = ((st || AL.state || {}).barracks) || {};
    const matches = (barracks.matches || []).slice();
    /* v1.0.1 (#14) — 최신 판이 맨 앞에 오도록 날짜·시간으로 정렬 (캐시 순서에 기대지 않는다) */
    const stamp = (m) => `${m.date || ''} ${m.time || ''}`;
    matches.sort((a, b) => String(stamp(b)).localeCompare(String(stamp(a))));
    const first = matches[0] || null;
    const me = String(((st || AL.state || {}).nexon || {}).nickname ||
      (((st || AL.state || {}).settings || {}).nickname) || '').trim().toLowerCase();
    /* v1.0.1 (#14) — 플레이어 항목의 2번째 값이 '팀'/'적' 이다. 상대만 고른다(아군이 섞이던 버그) */
    const names = [];
    const detailed = ((first && first.players) || []).filter((p) => String((p && p[1]) || '') === '적');
    const rowsSource = detailed.length ? detailed : ((first && first.players) || []);
    rowsSource.forEach((p) => {
      const nm = String((p && p[0]) || '').trim();
      if (!nm || nm.toLowerCase() === me) return;
      if (detailed.length === 0 && String((p && p[1]) || '') === '팀') return;
      if (!names.includes(nm)) names.push(nm);
    });
    const opponents = names.slice(0, 6);
    if (meta) {
      const when = first ? `${String(first.date || '').replace(/-/g, '.')} ${first.time || ''}`.trim() : '';
      meta.textContent = first ? `${first.map || '최근 매치'} · ${first.result || ''} · ${when}` : '최근 매치 없음';
    }
    opp.innerHTML = opponents.length
      ? opponents.map((n) => `<button class="chip" data-opp="${escAttr(n)}" style="height:24px;font-size:9.5px;cursor:pointer" title="이 닉네임으로 스카우팅">${esc(n)}</button>`).join('')
        + `<button class="ubtn" id="util-opp-run" style="height:24px;padding:0 10px;font-size:9.5px">이 5명 분석</button>`
      : '<span style="font-size:10px;color:#6E7F95;font-weight:600">병영수첩을 불러오면 상대 5명이 자동으로 표시됩니다</span>';
    const table = {};
    matches.slice(0, 30).forEach((m) => {
      (m.players || []).forEach((p) => {
        const nm = String((p && p[0]) || '').trim();
        if (!nm || nm.toLowerCase() === me) return;
        table[nm] = table[nm] || { games: 0, wins: 0 };
        table[nm].games += 1;
        if (String(m.result) === '승') table[nm].wins += 1;
      });
    });
    const top = Object.entries(table).sort((a, b) => b[1].games - a[1].games).slice(0, 4);
    friends.innerHTML = top.length
      ? `<div style="font-size:9px;font-weight:800;color:#71829A;letter-spacing:.04em">최근 함께 뛴 친구</div>` + top.map(([nm, v]) =>
        `<div style="display:flex;align-items:center;gap:6px;font-size:10px;color:#C7D3E4"><span style="font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${nm}</span>
          <span style="margin-left:auto;font-family:var(--num);font-size:9px;color:#8FA1B8">${v.games}판 · ${Math.round(v.wins / v.games * 100)}%</span></div>`).join('')
      : '';
    const run = $('#util-opp-run');
    if (run) run.addEventListener('click', () => { AL.pendingScout = opponents; runScoutAuto(); });
    opp.querySelectorAll('[data-opp]').forEach((b) => b.addEventListener('click', () => {
      const input = $('#scout-nicks');
      if (input) input.value = b.dataset.opp;
      openScout();
    }));
  }

  /* ---------- v1.5.0 · 파티랭크 5인 맵 밴·픽 ---------- */
  function partyRow(row, kind, i) {
    const src = row.image || '';
    const thumb = src
      ? `<span class="mthumb"><img src="${src}" alt=""></span>`
      : `<span class="mthumb"><svg viewBox="0 0 24 24"><use href="#i-map"/></svg></span>`;
    const pct = Number(row.expected || 0);
    const bg = (typeof mapImg === 'function') ? mapImg(row.map) : '';
    return `<div class="party-row ${kind}">
      ${bg ? `<span class="party-bg" style="background-image:url('${bg}')"></span>` : ''}
      <span class="pk">${i + 1}</span>${thumb}
      <span class="nm">${esc(row.map)}</span>
      <span class="gm">${row.games}판</span>
      <span class="ex">${pct.toFixed(1)}%</span>
    </div>`;
  }

  function renderPartyMap(plan) {
    const picks = $('#party-picks'), bans = $('#party-bans'), meta = $('#party-meta');
    if (!picks || !bans) return;
    const p = plan || {};
    picks.innerHTML = (p.picks || []).length
      ? p.picks.slice(0, 3).map((r, i) => partyRow(r, 'pick', i)).join('')
      : '<div class="party-empty">파티원을 불러오면 추천 픽이 나옵니다</div>';
    bans.innerHTML = (p.bans || []).length
      ? p.bans.slice(0, 3).map((r, i) => partyRow(r, 'ban', i)).join('')
      : '<div class="party-empty">밴 추천 대기</div>';
    if (meta) {
      const n = (p.member_count || (p.members || []).length || 0);
      meta.textContent = n ? `파티 ${n}명 · ${p.sample_games || 0}판` : '파티원 0명';
    }
  }

  async function loadPartyMembers() {
    const input = $('#party-names');
    if (!input) return;
    const st = AL.state || {};
    const me = (st.settings && st.settings.nickname) || '';
    const mates = ((st.leaderboard) || []).filter((m) => !m.me).map((m) => m.name);
    const names = [me, ...mates].filter(Boolean).slice(0, 5);
    if (!names.length) { toast('순위표에 멤버가 없습니다 · 닉네임을 직접 입력해 주세요', false); return; }
    input.value = names.join(', ');
    toast(`파티원 ${names.length}명을 채웠습니다 · 분석을 누르면 전적을 모읍니다`, true);
  }

  async function runPartyMap(silent) {
    if (!AL.real) { toast('앱(.exe)에서 파티 전적을 불러옵니다', false); return; }
    const input = $('#party-names');
    const names = String((input && input.value) || '').trim();
    if (!names) { toast('파티원 닉네임을 입력해 주세요', false); return; }
    busy(true, '파티원 맵 전적을 모으는 중…');
    const res = await call('party_map_plan', names || null, false);
    busy(false);
    if (!res || res.ok === false) {
      /* v1.0.1 (#11) — 자동 입력 직후에는 실패 토스트를 띄우지 않는다(오버레이가 이미 결과를 보여 줌) */
      if (!silent) { fail(res, '맵 밴·픽을 계산하지 못했습니다'); renderPartyMap(res || null); }
      return;
    }
    AL.partyMap = res;
    renderPartyMap(res);
    if (!silent) toast(res.message || '파티 맵 밴·픽을 계산했습니다', true, 5000);
  }

  async function runScoutAuto() {
    if (!AL.real) { toast('앱(.exe)에서 방금 끝난 판 상대를 불러옵니다', false); return; }
    busy(true, '방금 끝난 판 상대를 불러오는 중…');
    const res = await call('scout_last_match');
    busy(false);
    if (!res || res.ok === false) { fail(res, '상대를 불러오지 못했습니다'); return; }
    AL.scout = res;
    AL.scoutRoles = {};
    const input = $('#scout-nicks');
    if (input && (res.opponents || []).length) input.value = res.opponents.join(', ');
    const mask = $('#scout-mask');
    if (mask) mask.classList.add('show');
    renderScout(res);
    toast(res.message || '방금 끝난 판 상대를 분석했습니다', true, 5000);
  }

  /* ---------- 내전 팀 자동 짜기 ---------- */
  let balanceShown = false;

  function renderBalanceCandidates() {
    const box = $('#balance-members');
    if (!box) return;
    const members = (AL.balanceCands && AL.balanceCands.members) || [];
    const mates = (AL.balanceCands && AL.balanceCands.coplayers) || [];
    const picked = new Set((AL.balancePicked || []).map((n) => n.toLowerCase()));
    const row = (c) => {
      const role = (AL.balanceRoles || {})[c.name] || (c.weapon === 'rifle' ? 'rifle' : 'sniper');
      const on = picked.has(String(c.name).toLowerCase());
      return `<label style="display:flex;align-items:center;gap:6px;padding:5px 8px;border-radius:7px;background:rgba(255,255,255,.025);border:1px solid ${on ? 'var(--ac22)' : 'var(--line)'};cursor:pointer">
        <input type="checkbox" data-bal-name="${esc(c.name)}" ${on ? 'checked' : ''} style="accent-color:var(--ac)">
        <span style="font-size:11px;font-weight:700;color:#EAF1FB;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(c.name)}${c.me ? ' <small style="color:var(--txt2)">ME</small>' : ''}</span>
        <button type="button" data-bal-role="${esc(c.name)}" title="클릭해서 스나 ↔ 라플" style="height:17px;font-size:8.5px;font-weight:800;padding:0 5px;border-radius:4px;border:1px solid var(--line2);background:${role === 'sniper' ? 'var(--ac10)' : 'rgba(255,255,255,.06)'};color:${role === 'sniper' ? 'var(--ac)' : 'var(--txt2)'}">${role === 'sniper' ? '스나' : '라플'}</button>
        <span style="margin-left:auto;font-family:var(--num);font-size:9px;color:#8FA1B8;white-space:nowrap">${c.source === 'match' ? `동반 ${c.games}판` : (c.solo ? n0(c.solo) + ' RP' : '언랭크')}</span>
        <button type="button" data-bal-remove="${esc(c.name)}" title="목록에서 빼기" style="flex:0 0 auto;width:15px;height:15px;border:0;background:none;color:#5C6577;font-size:10px;cursor:pointer;padding:0">✕</button>
      </label>`;
    };
    const head = (t) => `<div style="grid-column:1/-1;font-size:8.5px;font-weight:800;color:#71829A;letter-spacing:.05em;margin:2px 0 -1px">${t}</div>`;
    box.innerHTML = (members.length ? head('순위표 멤버') + members.map(row).join('') : '')
      + (mates.length ? head('최근 매치 동반 플레이어 (캐시)') + mates.map(row).join('') : '');
    if (!members.length && !mates.length) {
      box.innerHTML = '<div class="mnote">후보가 없습니다 · 병영수첩을 최신화하거나 순위표에 친구를 등록해 주세요</div>';
    }
  }

  function balanceNames() {
    return $$('#balance-members input[data-bal-name]:checked').map((el) => el.dataset.balName);
  }


  function renderBalance(res) {
    const box = $('#balance-result');
    if (!box) return;
    if (!res || res.available === false) {
      box.innerHTML = `<div class="digest-advice" style="background:rgba(245,158,11,.08);border-color:rgba(245,158,11,.28);color:#FDE8BD"><span class="ic">⚖️</span><span>${(res && (res.reason || res.message)) || '멤버를 2명 이상 선택해 주세요'}</span></div>`;
      return;
    }
    /* v2.2.5 — 오른쪽 위 블루팀 · 바로 아래 레드팀 (색으로 확실히 구분) */
    const team = (t, label, tone) => `
      <div class="bal-team ${tone}">
        <div class="bal-hd"><i class="bal-dot"></i><b>${label}</b>
          <span>평균 ${t.power} · 스나 ${t.snipers}명</span></div>
        ${(t.rows || []).map((r) => `<div class="bal-row">
          <span style="color:${r.role === 'sniper' ? '#FCD9A0' : '#A9E5F8'};font-weight:800">${r.role === 'sniper' ? '스나' : '라플'}</span>
          <span style="font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.name)}</span>
          <span style="font-size:9px;color:#7E8FA6">${esc(r.style_emoji || '')}${esc(r.style || '')}</span>
          <span class="pw">${r.power}</span>
        </div>`).join('')}
      </div>`;
    box.innerHTML = `${team(res.a, '블루팀', 'blue')}${team(res.b, '레드팀', 'red')}
      <div class="digest-advice" style="background:rgba(52,211,153,.07);border-color:rgba(52,211,153,.26);color:#CFF6E6">
        <span class="ic">⚖️</span><span><b>${esc(res.verdict)}</b> · ${esc(res.note)}</span>
      </div>`;
  }

  AL.renderBalance = renderBalance;
  AL.renderBalanceCandidates = renderBalanceCandidates;

  async function runDuoRank() {
    if (!AL.real) { toast('앱(.exe)에서 순위표 멤버로 분석합니다', false); return; }
    const box = $('#duo-rank');
    if (box) box.innerHTML = '<div class="mnote">최근 매치에서 함께 뛴 판을 세는 중…</div>';
    const res = await call('duo_rank', []);
    renderDuoRank(res || {});
  }

  function renderDuoRank(res) {
    const box = $('#duo-rank');
    if (!box) return;
    const rows = (res && res.rows) || [];
    if (!rows.length) {
      box.innerHTML = `<div class="mnote">${esc((res && (res.note || res.message)) || '함께 뛴 판이 2판 이상인 친구가 없습니다 — 병영수첩을 최신화해 주세요')}</div>`;
      return;
    }
    const medal = ['🥇', '🥈', '🥉'];
    box.innerHTML = rows.map((r, i) => `
      <div style="display:grid;grid-template-columns:26px minmax(0,1fr) 58px 72px 70px;gap:7px;align-items:center;padding:6px 8px;border-radius:7px;background:rgba(7,11,19,.5);border:1px solid ${i === 0 ? 'rgba(245,158,11,.34)' : 'rgba(148,163,184,.12)'}">
        <div style="font-size:12px;text-align:center">${medal[i] || (i + 1)}</div>
        <div style="min-width:0"><div style="font-size:11px;font-weight:800;color:#EAF1FB;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.friend)}</div>
          <div style="font-size:8.5px;color:#7E8FA6;font-weight:600">함께 ${r.games}판 · 혼자 ${r.alone_games}판</div></div>
        <div class="num" style="font-size:11px;text-align:right;color:${(r.win_delta || 0) >= 0 ? '#6EE7C0' : '#F7AFAE'}">${r.win_delta == null ? '—' : (r.win_delta > 0 ? '+' : '') + r.win_delta + '%p'}</div>
        <div class="num" style="font-size:10px;text-align:right;color:#C7D3E4">K/D ${r.kd_delta == null ? '—' : (r.kd_delta > 0 ? '+' : '') + r.kd_delta}%</div>
        <div style="text-align:right"><span class="num" style="font-size:11px;font-weight:800;color:#FDE8BD">${r.score}</span>
          <div style="font-size:8px;color:#8FA1B8;font-weight:700">${esc(r.verdict || '')}</div></div>
      </div>`).join('');
  }




  /* ---------- 온보딩 ---------- */
  let onbShown = false;
  let onbStep = 0;
  const onbPick = { weapon: 'sniper', game: 'kovak' };

  function maybeShowOnboarding(st) {
    if (!AL.real || onbShown) return;
    const ob = (st && st.onboarding) || {};
    if (!ob.needed) return;
    /* v2.2.8 — 로그인 필수 게이트가 먼저다.  로그인하면 applyState 가 이어서 온보딩을 띄운다. */
    if (!authSignedIn()) return;
    onbShown = true;
    /* v2.2.4 — 예전 전역 `weapon`·`game` 은 에임 연습 제거(v2.0.0) 때 함께 사라져
       여기서 ReferenceError 가 나고, safeRender 가 이를 삼켜 온보딩이 안 떴다.
       (그 상태에서는 로그인·닉네임 안내도 서로를 건너뛰어 신규 사용자가 아무 안내도 못 봤다) */
    onbPick.weapon = ob.weapon || 'sniper';
    onbPick.game = ob.game || 'kovak';
    onbStep = 0;
    const nick = $('#onb-nick');
    if (nick) nick.value = (st.nexon || {}).nickname || '';
    paintOnb();
    const mask = $('#onb-mask');
    if (mask) mask.classList.add('show');
  }

  function paintOnb() {
    const s0 = $('#onb-step-0');
    const s1 = $('#onb-step-1');
    const s2 = $('#onb-step-2');
    if (s0) s0.hidden = onbStep !== 0;
    if (s1) s1.hidden = onbStep !== 1;
    if (s2) s2.hidden = onbStep !== 2;
    ['0', '1', '2'].forEach((i) => { const d = $('#onb-dot-' + i); if (d) d.classList.toggle('on', onbStep >= Number(i)); });
    const prev = $('#onb-prev');
    if (prev) prev.hidden = onbStep <= 1;
    const next = $('#onb-next');
    if (next) { next.hidden = onbStep === 0; next.textContent = onbStep === 1 ? '다음' : '시작하기'; }
    const skip = $('#onb-skip');
    if (skip) skip.textContent = onbStep === 0 ? '건너뛰고 로컬로 시작' : '건너뛰기';
    $$('#onb-weapons button').forEach((b) => b.classList.toggle('on', b.dataset.onbWeapon === onbPick.weapon));
    $$('#onb-games button').forEach((b) => b.classList.toggle('on', b.dataset.onbGame === onbPick.game));
  }

  async function onbCloud(signup) {
    if (!AL.real) { toast('앱(.exe)에서 로그인합니다', false); return; }
    const email = String(($('#onb-email') || {}).value || '').trim();
    const pw = String(($('#onb-pw') || {}).value || '');
    const note = $('#onb-cloud-note');
    if (!email || !pw) { toast('이메일과 비밀번호를 입력해 주세요', false); return; }
    if (note) note.textContent = signup ? '가입 중…' : '로그인 중…';
    const keep = !!($('#onb-keep') || {}).checked;      // v2.1.5 · 기본 꺼짐
    const res = await call(signup ? 'cloud_signup' : 'cloud_signin', email, pw, keep);
    if (!res || res.ok === false) {
      if (note) note.textContent = (res && res.message) || '로그인에 실패했습니다';
      fail(res, '로그인에 실패했습니다');
      return;
    }
    if (signup) {
      if (note) note.textContent = '가입되었습니다 · 이어서 닉네임과 API 키를 설정합니다';
      onbStep = 1;
      paintOnb();
      return;
    }
    // v2.1.5 — 내려받기는 앱이 로그인 직후에 먼저 확인해 처리한다(여기서 따로 cloud_pull 하지 않는다)
    busy(true, '클라우드 기록을 확인하는 중…');
    const done = await call('complete_onboarding', { nickname: '', api_key: '', weapon: onbPick.weapon, game: onbPick.game });
    busy(false);
    const mask = $('#onb-mask');
    if (mask) mask.classList.remove('show');
    if (done && done.state) applyState(done.state);
    toast((res && res.sync && res.sync.message) || '클라우드 기록을 불러왔습니다 · 환영합니다', true, 4200);
  }

  async function finishOnboarding(skip) {
    const mask = $('#onb-mask');
    if (mask) mask.classList.remove('show');
    if (!AL.real) { toast('앱(.exe)에서 저장합니다', true); return; }
    if (skip) {
      const res = await call('skip_onboarding');
      if (res && res.state) applyState(res.state);
      return;
    }
    const nick = ($('#onb-nick') || {}).value || '';
    const key = ($('#onb-key') || {}).value || '';
    const res = await call('complete_onboarding', {
      nickname: nick.trim(), api_key: key.trim(), weapon: onbPick.weapon, game: onbPick.game,
    });
    if (!res || res.ok === false) { fail(res, '설정을 저장하지 못했습니다'); return; }
    if (res.state) applyState(res.state);
    if (nick.trim()) ME = nick.trim();
    toast(res.message || '준비가 끝났습니다', true);
  }

  /* ---------- 구버전 차단 · 원클릭 업데이트 ---------- */
  let gateShown = false;
  function maybeShowUpdateGate(st) {
    const g = (st && st.update_gate) || {};
    AL.gate = g;
    const mask = $('#update-mask');
    if (!mask) return;
    if (!g.blocked) {
      if (gateShown && !mask.classList.contains('show')) return;
      return;
    }
    if (gateShown) return;
    gateShown = true;
    const title = $('#update-title');
    if (title) title.textContent = '새 버전으로 업데이트해 주세요';
    const sub = $('#update-sub');
    if (sub) sub.textContent = '이 버전은 더 이상 지원되지 않습니다 · 업데이트해야 계속 사용할 수 있습니다';
    const ver = $('#update-version');
    if (ver) ver.textContent = `v${g.current || ''} → ${g.latest ? 'v' + g.latest : 'new'}`;
    const close = $('#update-close');
    if (close) close.hidden = true;
    const later = $('#update-later');
    if (later) later.hidden = true;
    const hint = $('#update-hint');
    if (hint) hint.innerHTML = '내려받기 → 앱 종료 → 파일 교체 → 자동 재시작까지 한 번에 진행됩니다.<br><b style="color:#F7AFAE">구버전은 계속 사용할 수 없습니다.</b>';
    mask.classList.add('show');
  }

  async function runUpdate() {
    if (!AL.real) { toast('앱(.exe)에서 새 버전을 내려받습니다', false); return; }
    const btn = $('#update-go');
    if (btn) { btn.disabled = true; btn.textContent = '내려받는 중…'; }
    const res = await call('install_update');
    if (btn) { btn.disabled = false; btn.textContent = '지금 업데이트'; }
    if (!res || res.ok === false) { fail(res, '업데이트에 실패했습니다'); return; }
    const hint = $('#update-hint');
    if (hint) hint.innerHTML = `<b style="color:#B7F5DA">${res.message || '새 버전을 받았습니다'}</b><br>[프로그램 종료]를 누르면 교체 후 자동으로 다시 시작됩니다.`;
    const close = $('#update-close');
    if (close) close.hidden = false;
    const later = $('#update-later');
    if (later) { later.hidden = false; later.textContent = '프로그램 종료'; }
  }

  function openScout() {
    const mask = $('#scout-mask');
    if (mask) mask.classList.add('show');
    const input = $('#scout-nicks');
    if (input && !input.value) {
      const names = (MEMBERS || []).filter((m) => !m.me && m.name).slice(0, 3).map((m) => m.name);
      if (names.length) input.value = names.join(', ');
    }
  }

  async function runScout() {
    const input = $('#scout-nicks');
    const raw = input ? input.value : '';
    const names = raw.split(/[,，\n\t ]+/).map((s) => s.trim()).filter(Boolean).slice(0, 12);
    if (!names.length) { toast('상대 닉네임을 1명 이상 입력해 주세요', false); return; }
    if (!AL.real) { toast('앱(.exe)에서 상대 전적을 조회합니다', false); return; }
    AL.scoutRoles = {};
    busy(true, '상대 전적을 확인하는 중…');
    const res = await call('scout_team', names.slice(0, 6));
    busy(false);
    if (!res || res.ok === false && !(res.rows || []).length) { fail(res, '스카우팅에 실패했습니다'); renderScout(res || {}); return; }
    AL.scout = res;
    renderScout(res);
    if (res.message) toast(res.message, res.ok !== false);
  }

  async function runScoutAuto() {
    if (!AL.real) { toast('앱(.exe)에서 방금 끝난 판 상대를 불러옵니다', false); return; }
    busy(true, '방금 끝난 판 상대를 불러오는 중…');
    const res = await call('scout_last_match');
    busy(false);
    if (!res || res.ok === false) { fail(res, '상대를 불러오지 못했습니다'); return; }
    AL.scout = res;
    AL.scoutRoles = {};
    const input = $('#scout-nicks');
    if (input && (res.opponents || []).length) input.value = res.opponents.join(', ');
    const mask = $('#scout-mask');
    if (mask) mask.classList.add('show');
    renderScout(res);
    toast(res.message || '방금 끝난 판 상대를 분석했습니다', true, 5000);
  }

  async function openBalance() {
    const mask = $('#balance-mask');
    if (mask) mask.classList.add('show');
    if (!AL.real || balanceShown) return;
    balanceShown = true;
    const box = $('#balance-members');
    if (box) box.innerHTML = '<div class="mnote">순위표 · 최근 동반 플레이어를 불러오는 중…</div>';
    const res = await call('balance_candidates');
    AL.balanceCands = res || {};
    renderBalanceCandidates();
  }

  async function runBalance() {
    if (!AL.real) { toast('앱(.exe)에서 팀을 나눕니다', false); return; }
    const names = balanceNames();
    if (!names.length) { toast('내전 인원을 체크해 주세요', false); return; }
    if (names.length < 2) { toast('내전 인원을 2명 이상 체크해 주세요', false); return; }
    const box = $('#balance-result');
    if (box) box.innerHTML = '<div class="mnote">균형을 계산하는 중…</div>';
    const roles = {};
    names.forEach((n) => { if ((AL.balanceRoles || {})[n]) roles[n] = AL.balanceRoles[n]; });
    const res = await call('balance_teams', names, 0, roles);
    AL.balanceResult = res || {};
    renderBalance(res || {});
  }

  /* ===================== v2.0.4 — 내 계정 3칸 (원클릭 전환) ===================== */
  const ACCT_MAX = 3;
  let acctEdit = null;      // v2.2.11 — 지금 열려 있는 편집칸 { index, box, input, finish }
  let acctEditBusy = false; // 칸을 옴기는 중 (저장 응답을 기다리는 사이 재진입 금지)
  const acctEsc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function acctState(st) {
    /* v2.0.7 — 칸 번호를 위치로 고정한다.  빈 칸을 걸러 내면 3번 칸이 1번으로
       당겨져 등록·전환이 어긋나므로, 항상 3칸을 같은 순서로 유지한다. */
    const acc = (st && st.accounts) || {};
    const items = Array.isArray(acc.items) ? acc.items.slice(0, ACCT_MAX).map((row) => ({
      nickname: String((row || {}).nickname || '').trim(),
      label: String((row || {}).label || ''),
    })) : [];
    while (items.length < ACCT_MAX) items.push({ nickname: '', label: '' });
    const nick = String(((st || {}).settings || {}).nickname || ((st || {}).nexon || {}).nickname || '').trim();
    if (!items.some((row) => row.nickname) && nick) items[0] = { nickname: nick, label: '' };
    let active = Number(acc.active);
    if (!Number.isFinite(active) || active < 0 || active >= ACCT_MAX) {
      active = Math.max(0, items.findIndex((row) => row.nickname.toLowerCase() === nick.toLowerCase()));
    }
    if (!items[active] || !items[active].nickname) {
      const filled = items.findIndex((row) => row.nickname);
      active = filled < 0 ? 0 : filled;
    }
    return { items, active, max: Number(acc.max) || ACCT_MAX };
  }

  function acctBarHTML(st, big) {
    const { items, active } = acctState(st);
    const slots = [];
    for (let i = 0; i < ACCT_MAX; i += 1) {
      const row = items[i];
      if (row && row.nickname) {
        const on = i === active ? ' on' : '';
        /* v2.2.11 — 2·3번 칸은 ✕ 로 비울 수 있다.  1번 칸은 삭제 대신 교체만
           (홁·병영수첩의 기준 계정이 비면 화면이 빈다 — 삭제 버튼을 달지 않는다). */
        const del = i >= 1
          ? '<i class="acct-del" data-acct-del="' + i + '" title="이 칸 비우기">✕</i>'
          : '';
        slots.push('<button class="acct-slot' + on + '" data-acct="' + i + '" type="button"'
          + ' title="' + acctEsc(row.nickname) + ' 계정으로 전환">'
          + '<b>' + (i + 1) + '</b><span class="acct-name">' + acctEsc(row.nickname) + '</span>'
          + '<i class="acct-edit" data-acct-edit="' + i + '" title="닉네임 수정">✎</i>' + del + '</button>');
      } else {
        slots.push('<button class="acct-slot empty" data-acct-edit="' + i + '" type="button"'
          + ' title="닉네임 등록"><b>' + (i + 1) + '</b><span class="acct-name">계정 추가</span></button>');
      }
    }
    const label = big ? '내 계정' : '계정';
    return '<span class="acct-lb">' + label + '</span>' + slots.join('')
      + '<span class="acct-hint">클릭하면 바로 전환</span>';
  }

  function renderAccounts(st, force) {
    const state = st || AL.state || {};
    [['#home-accounts', false], ['#br-accounts', true], ['#set-accounts', false]].forEach(([sel, big]) => {
      const box = $(sel);
      if (!box) return;
      const focused = document.activeElement;
      // 입력 중 보호 — 단, 방금 확정한 칸(finish)이나 강제 갱신은 예외.
      if (!force && focused && focused.closest && focused.closest(sel)) return;
      // v2.2.11 — 열려 있는 편집칸은 어떤 갱신에서도 지우지 않는다 (늦게 온 저장 응답 포함).
      //   예전에는 그 응답의 강제 렌더가 방금 열린 입력칸을 지워, 치던 값이 사라졌다.
      if (acctEdit && acctEdit.input && acctEdit.input.isConnected && box.contains(acctEdit.input)) return;
      const html = acctBarHTML(state, big);
      if (box.innerHTML !== html) box.innerHTML = html;
    });
  }

  /* v2.0.7 — 계정이 바뀌면 설정창 닉네임 칸도 같이 맞춘다.
     (전환 후 fetchBarracks 가 설정창의 옛 닉네임을 읽어 1번 계정으로 되돌리던 문제) */
  function syncNickInputs(nick) {
    const value = String(nick || '').trim();
    const el = $('#set-nick');
    if (el && document.activeElement !== el && el.value !== value) el.value = value;
    return value;
  }

  async function switchAccount(index) {
    if (!AL.real) return toast('앱(.exe)에서 계정을 전환할 수 있습니다', false);
    const st = AL.state || {};
    const { items } = acctState(st);
    if (!items[index] || !items[index].nickname) return toast('빈 칸입니다 · ✎ 로 닉네임을 등록해 주세요', false);
    busy(true, '계정을 전환하는 중…');
    AL.suppressDigest = true;
    AL.suppressDigestUntil = Date.now() + 6000;   // 전적 새로 불러오는 동안 요약 팝업 금지
    const res = await call('switch_account', { index });
    busy(false);
    if (!res || !res.ok) { AL.suppressDigest = false; return toast((res && res.message) || '계정을 전환하지 못했습니다', false); }
    if (res.state) applyState(res.state);
    const nextNick = syncNickInputs(
      (res.nickname || ((res.state || {}).settings || {}).nickname || items[index].nickname || ''));
    renderAccounts(res.state || AL.state || {}, true);
    toast('🪪 ' + (res.message || '계정을 전환했습니다'), true);
    setTimeout(() => { AL.suppressDigest = false; }, 1200);
    try { fetchBarracks(false, nextNick); } catch (err) { /* 전적 자동 갱신은 보조 */ }
    return true;
  }

  /* v2.2.11 — 편집 중 재진입 금지 (구글폼 제보: "2번째 칸에 닉네임 적고 엔터 → 1번까지
     같이 초기화되며 '계정을 비웠습니다'").
     원인은 두 가지였다.
       ① 편집 중인 칸을 다시 누르면 startAcctEdit 이 또 돌아 방금 친 <input> 이 사라지고
          (19px ✎ 안에 입력칸이 들어가 옆 칸 버튼을 덮어, 그 자리를 누르면 옆 칸 편집이 열렸다)
       ② 그렇게 포커스가 튄 입력칸의 blur 가 **빈 값**을 저장해 칸이 지워졌다.
     이제는 ①이미 열린 입력칸은 새로 만들지 않고(같은 칸이면 포커스만), ②입력칸 클릭은
     문서 클릭 처리로 흘러가지 않게 막고, ③빈 값은 저장하지 않고 되돌린다. */
  function acctSlotEl(bar, index) {
    if (!bar) return null;
    const hit = bar.querySelector('[data-acct-edit="' + index + '"]');
    const node = hit && hit.closest ? hit.closest('.acct-slot') : null;
    return node || bar.querySelector('.acct-slot[data-acct="' + index + '"]');
  }

  /* 한 칸의 편집칸을 연다 — 입력칸은 반드시 **슬롯 버튼 안**에 넣는다.
     (예전에는 19px ✎ 안에 넣어 옆 칸 버튼을 덮었고, 그 자리를 누르면 옆 칸 편집이 열렸다) */
  function acctOpenEditor(bar, index) {
    const box = acctSlotEl(bar, index);
    if (!box) return;
    const { items } = acctState(AL.state || {});
    const current = items[index] && index < ACCT_MAX ? items[index].nickname : '';
    box.classList.add('editing');
    const input = document.createElement('input');
    input.maxLength = 12;
    input.value = current;
    input.placeholder = '닉네임';
    input.className = 'acct-input';
    box.innerHTML = '';
    box.appendChild(input);
    input.focus();
    input.select();
    /* 입력칸 안에서 누른 마우스·클릭은 문서 클릭 처리(재편집)로 보내지 않는다 */
    ['mousedown', 'mouseup', 'click', 'dblclick'].forEach((type) => {
      input.addEventListener(type, (ev) => { ev.stopPropagation(); });
    });
    let done = false;
    const revert = () => renderAccounts(AL.state || {}, true);
    const finish = async (save) => {
      if (done) return;
      done = true;
      if (acctEdit && acctEdit.input === input) acctEdit = null;
      const value = String(input.value || '').trim();
      /* v2.0.7 — 포커스를 먼저 떼어 낸다.  입력칸이 포커스를 쥔 채로 두면
         renderAccounts 의 '입력 중 보호'에 걸려 칸이 갱신되지 않고, 입력칸만
         사라져 등록이 안 된 것처럼 보였다. */
      try { input.blur(); } catch (err) { /* blur 실패는 무시 */ }
      /* v2.2.11 — 빈 값은 저장하지 않는다 (blur·엔터 모두).  예전에는 이 경로가
         save_account(index, "") 로 들어가 '계정을 비웠습니다'가 뜨고 칸이 지워졌다. */
      if (!value) {
        revert();
        if (save) toast(current ? '닉네임을 입력해 주세요 · 저장하지 않았습니다'
                                : '닉네임을 입력하면 이 칸에 저장됩니다', false, 2800);
        return;
      }
      if (!save || value === current) { revert(); return; }
      if (!AL.real) { revert(); return toast('앱(.exe)에서 저장할 수 있습니다', false); }
      busy(true, '계정을 저장하는 중…');
      const res = await call('save_account', { index, nickname: value });
      busy(false);
      if (!res || !res.ok) { revert(); return toast((res && res.message) || '저장하지 못했습니다', false); }
      if (res.state) applyState(res.state);
      renderAccounts(res.state || AL.state || {}, true);
      return toast('💾 ' + (res.message || '계정을 저장했습니다'), true);
    };
    input.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') { ev.preventDefault(); ev.stopPropagation(); finish(true); }
      if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); finish(false); }
    });
    input.addEventListener('blur', () => { finish(true); });
    acctEdit = { index, box, input, finish };
  }

  /* v2.2.11 — 계정 칸 비우기(✕).  엔터·blur 의 '빈 값 저장 금지'는 그대로 두고,
     지우는 일은 이 버튼 + 확인창 한 번으로만 한다(실수로 지워지지 않게). */
  let acctDelBusy = false;

  async function clearAccount(index) {
    if (acctDelBusy) return;
    if (!(index >= 1 && index < ACCT_MAX)) {
      return toast('1번 칸은 비울 수 없습니다 · ✎ 로 닉네임만 바꿔 주세요', false);
    }
    const { items } = acctState(AL.state || {});
    const current = String((items[index] || {}).nickname || '').trim();
    if (!current) return;
    if (busyOp) return toast('조회가 끝난 뒤에 비울 수 있습니다', false);
    if (!AL.real) return toast('앱(.exe)에서 계정을 비울 수 있습니다', false);
    const go = window.confirm(
      `${index + 1}번 칸의 닉네임 '${current}' 을(를) 비울까요?\n\n`
      + '전적 기록은 그대로 남고, 이 칸만 빈 칸이 됩니다.');
    if (!go) return;
    acctDelBusy = true;
    busy(true, '계정 칸을 비우는 중…');
    try {
      const res = await call('save_account', { index, nickname: '' });
      busy(false);
      if (!res || !res.ok) return toast((res && res.message) || '비우지 못했습니다', false);
      if (res.state) applyState(res.state);
      renderAccounts(res.state || AL.state || {}, true);
      return toast(`🗑 ${index + 1}번 칸을 비웠습니다`, true);
    } finally {
      acctDelBusy = false;
    }
  }

  async function startAcctEdit(target) {
    if (!target || !target.dataset || acctEditBusy) return;
    const index = Number(target.dataset.acctEdit);
    if (!Number.isFinite(index) || index < 0 || index >= ACCT_MAX) return;
    const bar = target.closest('.acct-bar');
    if (acctEdit && acctEdit.input && acctEdit.input.isConnected) {
      if (acctEdit.index === index) {   // 같은 칸 — 치던 값을 그대로 살린다
        try { acctEdit.input.focus(); acctEdit.input.select(); } catch (err) { /* 무시 */ }
        return;
      }
      /* 다른 칸으로 옮길 때: 치던 값은 blur 규칙대로 저장하고(빈 값은 저장 안 함),
         저장이 끝난 뒤 옮길 칸을 연다 — 저장 응답이 새 입력칸을 지우지 않게. */
      const prev = acctEdit;
      acctEdit = null;
      acctEditBusy = true;
      try { await prev.finish(true); } catch (err) { /* 무시 */ }
      acctEditBusy = false;
      acctOpenEditor(bar, index);
      return;
    }
    acctEdit = null;
    acctOpenEditor(bar, index);
  }


  /* 설정 테마 — 슬라이딩 pill 위치를 활성 버튼에 맞춘다 */
  function syncPill(seg) {
    try {
      if (!seg) return;
      const thumb = seg.querySelector('.pill-thumb');
      const btn = seg.querySelector('button.on') || seg.querySelector('button');
      if (!thumb || !btn) return;
      const pad = 3;
      thumb.style.width = (btn.offsetWidth + 'px');
      thumb.style.transform = 'translateX(' + (btn.offsetLeft - pad) + 'px)';
    } catch (err) { /* 위치 계산 실패는 치명적이지 않다 */ }
  }
  AL.syncPill = syncPill;

  function bindBanners() {
    document.addEventListener('click', (e) => {
      const card = e.target.closest && e.target.closest('.ad-card');
      if (card) { e.preventDefault(); adClick(card); return; }
      if (e.target.closest && e.target.closest('#partner-copy')) {
        const input = $('#partner-email');
        const email = (input && input.value) || 'salabs.kr@gmail.com';
        if (AL.real) call('copy_text', email);
        else if (navigator.clipboard) navigator.clipboard.writeText(email).catch(() => {});
        toast('📋 문의 이메일을 복사했습니다 · ' + email, true, 4200);
        return;
      }
      if (e.target.closest && e.target.closest('#partner-open')) {
        const url = 'https://sa-labs.pages.dev/#partner';
        if (AL.real) call('open_external', url);
        toast('홈페이지 문의 페이지를 엽니다', true);
        return;
      }
    });
  }

  function bindAccounts() {
    /* v2.2.11 — 누른 순간에 편집칸을 연다.  click 까지 기다리면, 앞 칸의 blur 저장이
       응답을 받아 칸을 다시 그리는 사이에 그 버튼이 사라져 클릭이 먹힐 수 있다.
       대신 그 mousedown 뒤에 오는 click 은 한 번만 무시한다 (같은 일을 두 번 하지 않게). */
    let mousedownHandled = false;
    document.addEventListener('mousedown', (e) => {
      /* 비우기(✕)는 click 에서 처리한다 — 포커스만 옮기지 않게 막아 둔다 */
      const del = e.target.closest && e.target.closest('[data-acct-del]');
      if (del) { e.preventDefault(); return; }
      const edit = e.target.closest && e.target.closest('[data-acct-edit]');
      if (!edit) { mousedownHandled = false; return; }
      mousedownHandled = true;
      /* 기본 동작(버튼으로 포커스 이동)을 막지 않으면 방금 연 입력칸에서 포커스가
         버튼으로 돌아가 blur → 되돌림으로 입력칸이 사라진다. */
      e.preventDefault();
      startAcctEdit(edit);
    });
    document.addEventListener('click', (e) => {
      if (mousedownHandled) {
        mousedownHandled = false;
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      /* v2.2.11 — 계정 칸 비우기(✕).  계정 전환 클릭으로 새지 않게 먼저 막는다. */
      const del = e.target.closest && e.target.closest('[data-acct-del]');
      if (del) {
        e.preventDefault();
        e.stopPropagation();
        clearAccount(Number(del.dataset.acctDel));
        return;
      }
      const edit = e.target.closest('[data-acct-edit]');
      if (edit) {
        e.preventDefault();
        e.stopPropagation();
        startAcctEdit(edit);
        return;
      }
      const slot = e.target.closest('[data-acct]');
      if (slot) {
        e.preventDefault();
        switchAccount(Number(slot.dataset.acct));
      }
    });
    window.addEventListener('resize', () => syncPill($('#set-theme')));
  }

  function bind() {
    if (bound) return;
    bound = true;
    bindAccounts();
    bindBanners();
    bindTweaks();
    bindShare();

    /* v2.2.11 — 진행 표시의 중지(✕) 버튼 */
    const busyCancel = $('#busy-cancel');
    if (busyCancel) {
      busyCancel.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        cancelBusy();
      });
    }

    /* ---------- 창 이동 (v1.3.1 · Win32 커서 추적 + JS 폴백) ----------
       frameless 창에서 pywebview JS API 는 백그라운드 스레드에서 돌기 때문에
       ReleaseCapture()+WM_NCLBUTTONDOWN 방식이 실패할 수 있다. 그래서
       ① 타이틀바에 pywebview-drag-region 클래스를 항상 붙여 두고(공식 경로),
       ② mousedown 시 start_window_drag() 로 Win32 커서 추적 이동을 시작한다.
          (SetWindowPos SWP_NOSIZE|SWP_NOZORDER|SWP_NOACTIVATE — 크기·Z순서 불변)
       ③ Win32 이동을 못 쓰는 환경에서는 move_window(dx,dy) 로 직접 따라간다.
       최대화는 없앴다 — 더블클릭해도 아무 일도 하지 않는다 (1200×750 고정). */
    const titlebar = $('#titlebar');
    if (titlebar) {
      titlebar.classList.add('pywebview-drag-region');
      let dragMode = 'both';
      let jsDrag = null;
      titlebar.addEventListener('mousedown', async (e) => {
        /* v2.2.12 — 부팅이 실패해 AL.real=false 여도 브리지 함수가 살아 있으면 창은 움직인다 */
        if (e.button !== 0 || (!AL.real && !hasApi('start_window_drag'))) return;
        if (e.target.closest('.winbtns, button, input, a')) return;
        e.preventDefault();
        if (dragMode === 'js') {
          jsDrag = { x: e.screenX, y: e.screenY };
          document.body.classList.add('is-dragging');
          return;
        }
        /* 두 경로를 함께 켠다 — 둘 다 '시작 지점 + 커서 이동량'으로 같은 위치를
           계산하므로 서로 부딪히지 않고, 한쪽이 막혀도 창은 반드시 따라온다.
             ① Win32 커서 추적 루프 (start_window_drag)
             ② JS mousemove → move_window(dx, dy) */
        jsDrag = { x: e.screenX, y: e.screenY };
        document.body.classList.add('is-dragging');
        const result = await call('start_window_drag');
        if (result && result.supported === false) dragMode = 'js';
      });
      window.addEventListener('mousemove', (e) => {
        if (!jsDrag) return;
        call('move_window', e.screenX - jsDrag.x, e.screenY - jsDrag.y);
      });
      window.addEventListener('mouseup', () => {
        if (!jsDrag) return;
        jsDrag = null;
        document.body.classList.remove('is-dragging');
        call('end_window_drag');
      });
    }

    /* ---------- v2.2.9 · 창 크기 조절 (테두리 없는 창) ----------
       가장자리·모서리 8곳에 투명한 띠를 두고, 누르면 파이썬이 커서를 따라
       SetWindowPos 로 크기를 바꾼다.  최소 640×480 · 최대 기본(1440×880)까지.
       좁은 세로 모니터에서 줄이면 fitWindowZoom 이 화면 전체를 비율로 줄인다. */
    const WRES_MIN = { w: 640, h: 480 };
    /* 최대는 앱 시작 크기 — python 이 DPI 배율·작업 영역으로 정한다 (0,0 = 위임).
       드래그 시작 크기를 쓰면 한 번 줄인 창을 다시 키울 수 없다 (v2.2.9 점검) */
    const WRES_MAX = { w: 0, h: 0 };
    $$('.wres').forEach((grip) => {
      grip.addEventListener('mousedown', async (e) => {
        if (!AL.real || e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();
        const edge = String(grip.dataset.edge || '');
        if (!edge) return;
        const start = { x: e.screenX, y: e.screenY };
        let usedJs = false;
        const result = await call('start_window_resize', edge, WRES_MIN.w, WRES_MIN.h, WRES_MAX.w, WRES_MAX.h);
        if (result && result.supported === false) usedJs = true;
        if (!usedJs) return;
        // 폴백 — Win32 를 못 쓰는 환경: 화면 좌표 차이를 그대로 넘긴다.
        const move = (ev) => {
          call('resize_window', edge, ev.screenX - start.x, ev.screenY - start.y,
               WRES_MIN.w, WRES_MIN.h, WRES_MAX.w, WRES_MAX.h);
        };
        const up = () => {
          window.removeEventListener('mousemove', move);
          window.removeEventListener('mouseup', up);
        };
        window.addEventListener('mousemove', move);
        window.addEventListener('mouseup', up);
      });
    });

    /* ---------- v2.2.9 · 창 크기에 맞춰 비율 유지 축소 ---------- */
    let fitRaf = 0;
    const refit = () => {
      if (fitRaf) return;
      fitRaf = requestAnimationFrame(() => { fitRaf = 0; fitWindowZoom(); });
    };
    window.addEventListener('resize', refit);
    fitWindowZoom();

    /* ---------- v2.2.9 · 조용한 자율 후원 버튼 (강제 아님) ---------- */
    const supportBtn = $('#support-btn');
    if (supportBtn) {
      supportBtn.addEventListener('click', async () => {
        const url = 'https://buymeacoffee.com/salabs';
        if (!AL.real) { try { window.open(url, '_blank'); } catch (e) { /* ignore */ } return; }
        const res = await call('open_external', url);
        if (res && res.ok) toast('☕ 응원 감사합니다 · 후원 페이지를 브라우저로 열었습니다', true, 4200);
        else toast('후원 페이지를 열지 못했습니다 · 잠시 후 다시 시도해 주세요', false);
      });
    }

    /* ---------- v2.0.0 · 회원 로그인 · 듀오 시너지 ---------- */
    const authTabs = $('#auth-tabs');
    if (authTabs) authTabs.addEventListener('click', (e) => {
      const b = e.target.closest('[data-auth-tab]');
      if (b) setAuthMode(b.dataset.authTab);
    });
    const authSubmit = $('#auth-submit');
    if (authSubmit) authSubmit.addEventListener('click', submitAuth);
    ['#auth-email', '#auth-password'].forEach((sel) => {
      const el = $(sel);
      if (el) el.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); submitAuth(); } });
    });
    const cmpRun = $('#cmp-run');
    if (cmpRun) cmpRun.addEventListener('click', duoFromCard);

    /* ---------- v2.0.1 · 왼쪽 레일 · 설정 · 닫기 팝업 (누락된 리스너 복구) ---------- */
    const railHome = $('#rail-home');
    if (railHome) {
      const goHome = () => {
        if (typeof window.showScreen === 'function') window.showScreen('home');
        else $$('.screen').forEach((s) => { s.hidden = s.id !== 's-home'; });
        if (AL.onScreen) AL.onScreen('home');
      };
      railHome.addEventListener('click', goHome);
      railHome.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); goHome(); }
      });
    }
    const settingsBtn = $('#settings-btn');
    if (settingsBtn) {
      settingsBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        if (typeof window.openSettings === 'function') window.openSettings();
        else AL.openSettings();
      });
    }
    const closeTray = $('#close-to-tray');
    if (closeTray) closeTray.addEventListener('click', async () => {
      const mask = $('#close-mask');
      if (mask) mask.classList.remove('show');
      await AL.hideToTray();
    });
    const closeQuit = $('#close-quit');
    if (closeQuit) closeQuit.addEventListener('click', async () => {
      const mask = $('#close-mask');
      if (mask) mask.classList.remove('show');
      await AL.quitApp();
    });

    /* ---------- 창 제어 ---------- */
    const winMin = $('#win-min');
    if (winMin) winMin.addEventListener('click', (e) => { e.stopPropagation(); if (AL.real) call('minimize_window'); });
    const winClose = $('#win-close');
    if (winClose) winClose.addEventListener('click', (e) => {
      e.stopPropagation();
      /* 22. X 는 항상 '트레이로 / 프로그램 종료' 확인창 (v1.3.0) */
      const mask = $('#close-mask');
      if (mask) mask.classList.add('show');
      else call('close_window');
    });

    /* v2.2.12 — 제목줄 연결 배지: 부팅이 실패해 '연결 실패 · 다시 시도' 로 바뀌었을 때
       누르면 브리지를 다시 기다린다. (실패 메시지에서 헤매지 않도록) */
    const pillRetry = $('#tb-pill');
    if (pillRetry) pillRetry.addEventListener('click', () => {
      if (phase === 'failed') retryBridge();
    });

    const updateBar = $('#update-banner');
    if (updateBar) {
      updateBar.addEventListener('click', () => {
        const u = AL.update || {};
        if (u.url) call('open_external', u.url);
        else toast(u.message || '새 버전 정보가 없습니다', false);
      });
    }
    const cmpRefresh = $('#cmp-refresh');
    if (cmpRefresh) {
      cmpRefresh.addEventListener('click', () => {
        const mask = $('#compare-mask');
        if (mask) mask.classList.remove('show');
        if (AL.real) fetchLeaderboard();
      });
    }
    const perfApplyBtn = $('#perf-apply');
    if (perfApplyBtn) perfApplyBtn.addEventListener('click', perfApply);
    const perfRestoreBtn = $('#perf-restore');
    if (perfRestoreBtn) perfRestoreBtn.addEventListener('click', perfRestore);

    /* ---------- v1.4.0 · 전술 도구 · 스카우팅 · 듀오 · 맞춤 .plo ---------- */
    ['#util-scout', '#br-scout', '#lb-scout'].forEach((sel) => {
      const b = $(sel);
      if (b) b.addEventListener('click', (e) => { e.preventDefault(); openScout(); });
    });
    ['#util-duo', '#br-duo', '#lb-duo'].forEach((sel) => {
      const b = $(sel);
      if (b) b.addEventListener('click', (e) => { e.preventDefault(); openDuo(); });
    });
    const scoutRun = $('#scout-run');
    if (scoutRun) scoutRun.addEventListener('click', () => runScout());
    const scoutTable = $('#scout-table');
    if (scoutTable) scoutTable.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-role]');
      if (!btn) return;
      e.preventDefault();
      const name = btn.dataset.role;
      const current = (AL.scoutRoles || {})[name]
        || (((AL.scout && AL.scout.rows) || []).find((r) => r.name === name) || {}).weapon?.key
        || 'sniper';
      AL.scoutRoles = { ...(AL.scoutRoles || {}), [name]: current === 'sniper' ? 'rifle' : 'sniper' };
      renderScout(AL.scout || {});
    });
    const scoutInput = $('#scout-nicks');
    if (scoutInput) scoutInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); runScout(); } });
    const scoutCopy = $('#scout-copy');
    if (scoutCopy) scoutCopy.addEventListener('click', () => {
      const team = (AL.scout && AL.scout.team) || {};
      const text = [team.top ? `최고 위협: ${team.top} (${team.threat})` : '', ...(team.tips || [])].filter(Boolean).join('\n');
      if (!text) { toast('먼저 스카우팅을 실행해 주세요', false); return; }
      try {
        navigator.clipboard.writeText(text);
        toast('카운터 전략을 복사했습니다 · 디스코드에 붙여넣으세요', true);
      } catch (err) { toast(text, true, 8000); }
    });
    const scoutAuto = $('#scout-auto');
    if (scoutAuto) scoutAuto.addEventListener('click', () => runScoutAuto());
    const utilScoutAuto = $('#util-scout-auto');
    if (utilScoutAuto) utilScoutAuto.addEventListener('click', () => runScoutAuto());
    const utilDuoPick = $('#util-duo-pick');
    if (utilDuoPick) utilDuoPick.addEventListener('click', () => openDuo());
    const utilBalanceQuick = $('#util-balance-quick');
    if (utilBalanceQuick) utilBalanceQuick.addEventListener('click', () => openBalance());
    /* v2.1.0 — 스카우팅 패널의 F8 스크린샷 버튼 */
    const paneF8Now = $('#pane-f8-now');
    if (paneF8Now) paneF8Now.addEventListener('click', () => runF8Scan());
    const paneF8Board = $('#pane-f8-board');
    if (paneF8Board) paneF8Board.addEventListener('click', () => {
      if (typeof showScreen === 'function') showScreen('matchboard');
      if (window.AL && AL.onScreen) AL.onScreen('matchboard');
    });
    const paneF8Folder = $('#pane-f8-folder');
    if (paneF8Folder) paneF8Folder.addEventListener('click', () => openF8Folder());

    /* ---------- v1.5.0 · 파티랭크 5인 맵 밴·픽 ---------- */
    const partyRun = $('#party-run');
    if (partyRun) partyRun.addEventListener('click', () => runPartyMap());
    const partyInput = $('#party-names');
    if (partyInput) partyInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); runPartyMap(); } });
    $('#util-pane-duo') && renderPartyMap(AL.partyMap || null);

    /* ---------- v1.0.0 · 자유 1:1 비교 (양쪽 아무 닉네임) ---------- */
    const cmpLeft2 = $('#cmp-left'), cmpRight2 = $('#cmp-right');
    const myNick = ((AL.state && AL.state.settings && AL.state.settings.nickname) ||
                    (AL.state && AL.state.nexon && AL.state.nexon.nickname) || '');
    if (cmpLeft2 && !cmpLeft2.value) cmpLeft2.value = myNick;
    const utilBalance = $('#util-balance');
    if (utilBalance) utilBalance.addEventListener('click', () => openBalance());
    const balBox = $('#balance-members');
    if (balBox) balBox.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-bal-role]');
      if (!btn) return;
      e.preventDefault();
      e.stopPropagation();
      const name = btn.dataset.balRole;
      const cands = [...((AL.balanceCands || {}).members || []), ...((AL.balanceCands || {}).coplayers || [])];
      const seed = cands.find((c) => c.name === name) || {};
      const current = (AL.balanceRoles || {})[name] || (seed.weapon === 'rifle' ? 'rifle' : 'sniper');
      AL.balanceRoles = { ...(AL.balanceRoles || {}), [name]: current === 'sniper' ? 'rifle' : 'sniper' };
      renderBalanceCandidates();
      const checked = new Set(balanceNames());
      checked.forEach((n2) => { const el = document.querySelector(`#balance-members input[data-bal-name="${n2}"]`); if (el) el.checked = true; });
    });
    const balanceRun = $('#balance-run');
    if (balanceRun) balanceRun.addEventListener('click', () => runBalance());
    /* v1.5.0 (#14) — 개별 삭제 · 비우기 · 전원 최신화 · 팀 복사 */
    const balBoxEl = $('#balance-members');
    if (balBoxEl) {
      balBoxEl.addEventListener('change', (e) => {
        const cb = e.target.closest('input[data-bal-name]');
        if (!cb) return;
        const set = new Set((AL.balancePicked || []).map((n) => n.toLowerCase()));
        if (cb.checked) set.add(String(cb.dataset.balName).toLowerCase());
        else set.delete(String(cb.dataset.balName).toLowerCase());
        AL.balancePicked = [...set];
        /* 목록을 다시 그리지 않고 행 테두리만 바꾼다 (체크가 풀리지 않게) */
        const row = cb.closest('label');
        if (row) row.style.borderColor = cb.checked ? 'var(--ac22)' : 'var(--line)';
        const live = $$('#balance-members input[data-bal-name]:checked').map((el) => el.dataset.balName);
        const note = $('#balance-note');
        if (note) note.textContent = live.length
          ? `선택 ${live.length}명 · ${live.length % 2 ? '짝수로 맞춰 주세요 (한 명은 제외됩니다)' : `${live.length / 2}:${live.length / 2} 로 나눕니다`}`
          : '입력한 사람만 계산합니다 · 체크한 인원이 0명이면 아무도 넣지 않습니다';
      });
      balBoxEl.addEventListener('click', (e) => {
        const rm = e.target.closest('[data-bal-remove]');
        if (!rm) return;
        e.preventDefault();
        e.stopPropagation();
        const name = String(rm.dataset.balRemove);
        const drop = (list) => (list || []).filter((c) => String(c.name).toLowerCase() !== name.toLowerCase());
        AL.balanceCands = {
          members: drop(AL.balanceCands && AL.balanceCands.members),
          coplayers: drop(AL.balanceCands && AL.balanceCands.coplayers),
        };
        AL.balancePicked = (AL.balancePicked || []).filter((n) => n.toLowerCase() !== name.toLowerCase());
        renderBalanceCandidates();
      });
    }
    const balClear = $('#balance-clear');
    if (balClear) balClear.addEventListener('click', () => {
      AL.balancePicked = [];
      const paste = $('#balance-paste');
      if (paste) paste.value = '';
      renderBalanceCandidates();
      toast('선택을 비웠습니다', true);
    });
    const balRefreshAll = $('#balance-refresh-all');
    if (balRefreshAll) balRefreshAll.addEventListener('click', async () => {
      if (!AL.real) { toast('앱(.exe)에서 전적을 새로 받아옵니다', false); return; }
      const names = (AL.balanceCands && AL.balanceCands.members || []).map((m) => m.name);
      if (!names.length) { toast('순위표에 등록된 멤버가 없습니다', false); return; }
      busy(true, '최근 기록을 새로 받아오는 중…');
      const res = await call('fetch_leaderboard', names, null, 0);
      busy(false);
      if (!res || res.ok === false) return fail(res, '최신화하지 못했습니다');
      const cand = await call('balance_candidates');
      AL.balanceCands = cand || AL.balanceCands;
      renderBalanceCandidates();
      const keep = new Set((AL.balancePicked || []).map((n) => n.toLowerCase()));
      $$('#balance-members input[data-bal-name]').forEach((el) => { el.checked = keep.has(String(el.dataset.balName).toLowerCase()); });
      toast(res.message || '전원 최근 기록을 최신화했습니다', true, 4200);
    });
    /* ==================================================================
     v2.0.7 — 카톡·디코 원클릭 공유 복사 (내전 팀 결과 · 내 전적 요약)
     ================================================================== */
  async function copyShare(text) {
    const body = String(text || '').trim();
    if (!body) return false;
    window.__LAST_COPY = body;
    let okCopy = false;
    try { await navigator.clipboard.writeText(body); okCopy = true; } catch (err) { okCopy = false; }
    if (!okCopy && AL.real) {
      try { const r = await call('copy_text', body); okCopy = !!(r && r.ok); } catch (err) { okCopy = false; }
    }
    if (okCopy) toast('📋 복사했습니다 · 카톡·디코에 붙여넣으세요', true, 4600);
    else toast(body, true, 9000);
    return okCopy;
  }
  AL.copyShare = copyShare;

  function balanceShareText() {
    const res = AL.balanceResult || {};
    const teams = res.teams || {};
    const roleName = { sniper: '스나', rifle: '라플' };
    const block = (team, label) => {
      const rows = (team && team.rows) || (teams[team && team.key] || []);
      if (!rows.length) return `${label} —`;
      const head = team && team.power != null
        ? `${label} · 평균 ${team.power}${team.snipers != null ? ` · 스나 ${team.snipers}명` : ''}`
        : label;
      const people = rows.map((r) => {
        if (typeof r === 'string') return `· ${r}`;
        const role = roleName[r.role] || '';
        const power = r.power != null ? ` ${r.power}` : '';
        return `· ${r.name}${role ? ` (${role})` : ''}${power}`;
      }).join('\n');
      return `${head}\n${people}`;
    };
    const lines = ['⚖️ 내전 팀 밸런스'];
    if (res.a) lines.push(block(res.a, 'A팀'));
    else if (teams.a) lines.push(block({ rows: teams.a }, 'A팀'));
    if (res.b) lines.push(block(res.b, 'B팀'));
    else if (teams.b) lines.push(block({ rows: teams.b }, 'B팀'));
    if (res.verdict || res.note) lines.push(`→ ${[res.verdict, res.note].filter(Boolean).join(' · ')}`);
    lines.push('SA Labs');
    return lines.join('\n\n');
  }

  function barracksShareText() {
    const b = AL.peek || ((AL.state || {}).barracks) || {};
    if (!b || (!b.nickname && !b.stats)) return '';
    const st = b.stats || {};
    const tier = b.tier || {};
    const solo = tier.solo || {};
    const party = tier.party || {};
    const n = (v, d) => (v == null || v === '' || Number.isNaN(Number(v))
      ? '—' : Number(v).toFixed(d || 0));
    const lines = [`🪖 ${b.nickname || '내 전적'} 병영수첩`];
    lines.push(`최근 ${n(st.games)}판 · 승률 ${n(st.win, 1)}% · K/D ${n(st.kd, 1)}% · 평균 딜량 ${n(st.dmg)}`);
    const tiers = [];
    if (solo.name) tiers.push(`솔로 ${solo.name}${solo.rp ? ` (${n(solo.rp)} RP)` : ''}`);
    if (party.name) tiers.push(`파티 ${party.name}${party.rp ? ` (${n(party.rp)} RP)` : ''}`);
    if (tiers.length) lines.push(tiers.join(' · '));
    const weak = ((AL.state || {}).weak_maps || []).slice(0, 3).map((m) => m.map || m.name).filter(Boolean);
    if (weak.length) lines.push(`약점 맵: ${weak.join(', ')}`);
    lines.push('SA Labs');
    return lines.join('\n');
  }

  function bindShare() {
    const brShare = $('#br-share');
    if (brShare) brShare.addEventListener('click', async () => {
      const text = barracksShareText();
      if (!text) { toast('먼저 전적을 불러와 주세요', false); return; }
      await copyShare(text);
    });
    const balShare = $('#balance-share');
    if (balShare) balShare.addEventListener('click', async () => {
      const res = AL.balanceResult;
      if (!res || !(res.a || res.b || res.teams)) { toast('먼저 팀을 짜 주세요', false); return; }
      await copyShare(balanceShareText());
    });
  }

  const balCopy = $('#balance-copy');
    if (balCopy) balCopy.addEventListener('click', async () => {
      const res = AL.balanceResult;
      if (!res || !(res.teams || res.a || res.b)) { toast('먼저 팀을 짜 주세요', false); return; }
      const teams = res.teams || { a: (res.a && res.a.rows) || [], b: (res.b && res.b.rows) || [] };
      const roles = res.roles || {};
      const label = { sniper: '스나', rifle: '라플' };
      const line = (key, name) => {
        const rows = teams[key] || [];
        if (!rows.length) return `[${name}] —`;
        const parts = rows.map((r) => {
          const nm = typeof r === 'string' ? r : (r.name || '');
          const role = typeof r === 'string' ? (roles[nm] || '') : (r.role || roles[nm] || '');
          return label[role] ? `${nm}(${label[role]})` : nm;
        }).filter(Boolean);
        return `[${name}] ${parts.join(' · ')}`;
      };
      const text = `${line('a', 'A팀')} / ${line('b', 'B팀')}`;
      let okCopy = false;
      window.__LAST_COPY = text;
      try { await navigator.clipboard.writeText(text); okCopy = true; } catch (err) { okCopy = false; }
      if (!okCopy && AL.real) {
        const r = await call('copy_text', text);
        okCopy = !!(r && r.ok);
      }
      toast(okCopy ? '팀을 복사했습니다 · 단톡·디스코드에 붙여넣으세요' : text, true, okCopy ? 4200 : 9000);
    });
    const balanceParse = $('#balance-parse');
    if (balanceParse) balanceParse.addEventListener('click', () => {
      const inp = $('#balance-paste');
      const names = String(inp ? inp.value : '').split(/[,，\n\t ]+/).map((s) => s.trim()).filter(Boolean).slice(0, 16);
      if (!names.length) { toast('닉네임을 붙여넣어 주세요', false); return; }
      const cands = AL.balanceCands || (AL.balanceCands = { members: [], coplayers: [] });
      const known = new Set([...(cands.members || []), ...(cands.coplayers || [])].map((c) => c.name));
      names.filter((n) => !known.has(n)).forEach((n) => { cands.coplayers = cands.coplayers || []; cands.coplayers.unshift({ name: n, games: 0, source: 'match' }); });
      renderBalanceCandidates();
      $$('#balance-members input[data-bal-name]').forEach((el) => { el.checked = names.includes(el.dataset.balName); });
      toast(`${names.length}명을 후보에 반영했습니다`, true);
    });
    const duoRankBtn = $('#duo-rank-btn');
    if (duoRankBtn) duoRankBtn.addEventListener('click', () => runDuoRank());
    const duoRun = $('#duo-run');
    if (duoRun) duoRun.addEventListener('click', () => runDuo());
    const duoInput = $('#duo-nick');
    if (duoInput) duoInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); runDuo(); } });
    /* ---------- v1.4.0 · 온보딩 ---------- */
    const onbLogin = $('#onb-login');
    if (onbLogin) onbLogin.addEventListener('click', () => onbCloud(false));
    const onbSignup = $('#onb-signup');
    if (onbSignup) onbSignup.addEventListener('click', () => onbCloud(true));
    const onbLocal = $('#onb-local');
    if (onbLocal) onbLocal.addEventListener('click', () => { onbStep = 1; paintOnb(); });
    const onbNext = $('#onb-next');
    if (onbNext) onbNext.addEventListener('click', () => {
      if (onbStep === 1) { onbStep = 2; paintOnb(); return; }
      finishOnboarding(false);
    });
    const onbPrev = $('#onb-prev');
    if (onbPrev) onbPrev.addEventListener('click', () => { onbStep = Math.max(0, onbStep - 1); paintOnb(); });
    const onbSkip = $('#onb-skip');
    if (onbSkip) onbSkip.addEventListener('click', () => finishOnboarding(true));
    $$('#onb-weapons button').forEach((b) => b.addEventListener('click', () => { onbPick.weapon = b.dataset.onbWeapon; paintOnb(); }));
    $$('#onb-games button').forEach((b) => b.addEventListener('click', () => { onbPick.game = b.dataset.onbGame; paintOnb(); }));

    /* ---------- v1.4.0 · 업데이트 게이트 ---------- */
    const upGo = $('#update-go');
    if (upGo) upGo.addEventListener('click', () => runUpdate());
    const upPage = $('#update-page');
    if (upPage) upPage.addEventListener('click', () => {
      const g = AL.gate || {};
      if (g.url) call('open_external', g.url);
      else toast('릴리스 페이지 주소가 없습니다', false);
    });
    const upLater = $('#update-later');
    if (upLater) upLater.addEventListener('click', () => {
      if ((AL.gate || {}).blocked) { call('close_window'); return; }
      const mask = $('#update-mask');
      if (mask) mask.classList.remove('show');
    });

    /* ---------- v2.2.10 · 업데이트 내역 ---------- */
    const tbVerBtn = $('#tb-ver');
    if (tbVerBtn) tbVerBtn.addEventListener('click', () => openPatchNotes());
    const pnOk = $('#pn-ok');
    if (pnOk) pnOk.addEventListener('click', () => closePatchNotes());

    /* ---------- 모달 닫기 ---------- */
    $$('[data-close]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const id = btn.dataset.close;
        /* v2.2.8 — 로그인 필수 게이트: 로그인 전에는 auth-mask 를 닫지 않는다 */
        if (id === 'auth-mask' && AL.authGate) return;
        const mask = $('#' + id);
        if (mask) mask.classList.remove('show');
        if (id === 'nick-mask') AL.nickLater = true;
        if (id === 'auth-mask') AL.authLater = true;
        if (id === 'patchnotes-mask') markPatchNotesSeen();
        afterMaskClosed(id);
      });
    });
    /* v2.2.8 — 게이트 모달에서 앱을 그대로 끝낼 수 있는 유일한 버튼 */
    const authQuit = $('#auth-quit');
    if (authQuit) authQuit.addEventListener('click', () => {
      if (!AL.real) { toast('앱(.exe)에서 종료합니다', false); return; }
      call('close_window');
    });
    /* ---------- v1.0.1 · 닉네임 연결 팝업 ---------- */
    const nickConnect = $('#nick-connect');
    if (nickConnect) nickConnect.addEventListener('click', submitNickLink);
    const nickLater = $('#nick-later');
    if (nickLater) nickLater.addEventListener('click', () => closeNickLink(true));
    const nickInput = $('#nick-input');
    if (nickInput) nickInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); submitNickLink(); } });
    $$('.mask').forEach((mask) => {
      mask.addEventListener('mousedown', (e) => {
        if (e.target !== mask) return;
        /* v2.2.8 — 바깥을 눌러도 게이트는 닫히지 않는다 */
        if (mask.id === 'auth-mask' && AL.authGate) return;
        mask.classList.remove('show');
        if (mask.id === 'auth-mask') AL.authLater = true;
        if (mask.id === 'patchnotes-mask') markPatchNotesSeen();
        afterMaskClosed(mask.id);
      });
    });
    /* v2.2.8 — ESC 로도 게이트를 닫을 수 없게 한다 */
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape' || !AL.authGate) return;
      const mask = $('#auth-mask');
      if (mask && mask.classList.contains('show')) e.preventDefault();
    });
    $$('#cloud-tabs button').forEach((b) => b.addEventListener('click', () => setCloudMode(b.dataset.tab)));
    const cloudSubmit = $('#cloud-submit');
    if (cloudSubmit) cloudSubmit.addEventListener('click', submitCloud);

    /* ---------- 병영수첩 ---------- */
    const brRefresh = $('#br-refresh');
    if (brRefresh) brRefresh.addEventListener('click', () => { fetchBarracks(); });
    const brExport = $('#br-export');
    if (brExport) brExport.addEventListener('click', () => { if (AL.real) backupNow(); });

    /* ---------- 병영수첩 닉네임 검색 ---------- */
    const searchBtn = $('#br-search-btn');
    if (searchBtn) searchBtn.addEventListener('click', searchUser);
    const searchInput = $('#br-search-input');
    if (searchInput) {
      searchInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); searchUser(); }
      });
    }
    const resultBox = $('#br-search-result');
    if (resultBox) {
      resultBox.addEventListener('click', (e) => {
        const hit = e.target.closest('[data-peek]');
        if (!hit) return;
        openPeek(hit.dataset.nick, hit.dataset.ouid || null);
      });
    }
    const peekBack = $('#br-peek-back');
    if (peekBack) peekBack.addEventListener('click', () => {
      AL.peek = null;
      renderPeek();
      const box = $('#br-search-result');
      if (box) { box.hidden = true; box.innerHTML = ''; }
      toast('내 병영수첩으로 돌아왔습니다', true);
    });
    const peekAdd = $('#br-peek-add');
    if (peekAdd) peekAdd.addEventListener('click', async () => {
      if (!AL.peek) return;
      await AL.addMember(AL.peek.nickname, AL.peek.ouid);
    });

    $$('#br-view-seg button').forEach((b) => {
      b.addEventListener('click', () => {
        $$('#br-view-seg button').forEach((x) => x.classList.toggle('on', x === b));
        AL.view = b.dataset.view;
        const b_ = (AL.peek || (AL.state && AL.state.barracks));
        if (!b_) return;
        if (AL.view === 'matches') renderMatches(b_);
        else renderMaps(b_);
      });
    });

    /* ---------- 순위표 ---------- */
    const lbRefresh = $('#lb-refresh');
    if (lbRefresh) lbRefresh.addEventListener('click', () => { if (AL.real) fetchLeaderboard(); });
    const lbBackup = $('#lb-backup');
    if (lbBackup) lbBackup.addEventListener('click', () => { if (AL.real) backupNow(); });

    /* ---------- 유틸 ---------- */
    AL.utilClick = function (event) {
      if (!AL.real) return;
      const e = event || {};
      const target = e.target || {};
      const closest = (sel) => (target.closest ? target.closest(sel) : null);
      const ap = closest('[data-apply]');
      if (ap) {
        if (ap.dataset.apply === 'alias') toggleAlias();
        else applyNvidia(ap.dataset.apply);
        return;
      }
      if (closest('#nv-restore') || closest('#changes-restore')) return restoreNvidia();
      if (closest('#nv-changes-btn')) return openChanges(LAST_CHANGES || (AL.utils && AL.utils.last_changes));
      if (closest('#accel-switch') || closest('#accel-btn')) return toggleAccel();
      if (closest('#perf-switch')) return togglePerfSwitch();
      if (closest('#bk-save')) return backupNow();
      if (closest('#bk-load')) return restoreBackup();
    };

    /* ---------- 설정 ---------- */
    const settings = $('#settings-mask') || $('#s-settings');
    if (settings) {
      const box = $('#settings-mask') || settings;
      bindSetSpy();
      box.addEventListener('click', async (e) => {
        const tabBtn = e.target.closest('#set-tabs [data-set-tab]');
        if (tabBtn) { setTab(tabBtn.dataset.setTab); return; }
        const target = e.target.closest('button, [data-switch]');
        if (!target) return;

        const actBtn = target.closest('[data-act]');
        if (actBtn) {
          const key = actBtn.dataset.act;
          if (key === 'save-nick' || key === 'save-run') {
            if (!AL.real) return toast('앱(.exe)에서 저장할 수 있습니다', false);
            const patch = collectSettings();
            if (key === 'save-nick' && !patch.nickname) return toast('서든어택 닉네임을 입력해 주세요', false);
            const saved = await call('save_settings', patch);
            if (!saved || !saved.ok) return fail(saved, '저장하지 못했습니다');
            if (saved.state) applyState(saved.state);
            if (key === 'save-nick') { toast('✅ 저장했습니다 · 전적을 불러옵니다', true); return AL.refreshBarracks(); }
            return toast('✅ 저장했습니다', true);
          }
          if (key === 'save-goals') {
            if (!AL.real) return toast('앱(.exe)에서 저장할 수 있습니다', false);
            const goals = {};
            ['win', 'kd', 'dmg', 'rp'].forEach((k) => {
              const el = $('#set-goal-' + k);
              if (el && String(el.value).trim() !== '') goals[k] = Number(el.value);
            });
            const result = await call('save_settings', { goals });
            if (result && result.state) applyState(result.state);
            return toast('🎯 목표를 저장했습니다', true);
          }
          if (key === 'ocr-engine-save') {
            if (!AL.real) return toast('앱(.exe)에서 저장할 수 있습니다', false);
            const el = $('#set-ocr-engine');
            const value = el ? el.value : 'auto';
            const saved = await call('save_settings', { ocr_engine: value });
            if (!saved || !saved.ok) return fail(saved, '엔진 설정을 저장하지 못했습니다');
            if (saved.state) applyState(saved.state);
            return toast('🔤 글자 인식 엔진을 저장했습니다', true);
          }
          if (key === 'f8-save') {
            if (!AL.real) return toast('앱(.exe)에서 저장할 수 있습니다', false);
            const dir = ($('#set-f8-dir') || {}).value || '';
            const r = await call('f8_set_dir', String(dir).trim());
            if (!r || !r.ok) return fail(r, '감시 폴더를 저장하지 못했습니다');
            if (r.state) applyState(r.state);
            return toast(r.message || '감시 폴더를 저장했습니다', true, 4200);
          }
          if (key === 'f8-now') return runF8Scan();
          if (key === 'f8-folder') return openF8Folder();
          if (key === 'f8-default') {
            if (!AL.real) return toast('앱(.exe)에서 바꿀 수 있습니다', false);
            const r = await call('f8_set_dir', '');
            if (r && r.state) applyState(r.state);
            return toast((r && r.message) || '기본 폴더로 되돌렸습니다', !!(r && r.ok), 4200);
          }
          if (key === 'feedback') { openFeedback(); return; }
          if (key === 'auth-open') { openAuth('login'); return; }
          if (key === 'auth-out') {
            if (!AL.real) return toast('앱(.exe)에서 로그아웃합니다', false);
            const r = await call('auth_signout');
            if (r && r.state) applyState(r.state);
            return toast((r && r.message) || '로그아웃했습니다', !!(r && r.ok));
          }
          if (key === 'cloud-push') { if (AL.real) cloudAction('push'); else toast('앱(.exe)에서 올립니다', false); return; }
          if (key === 'cloud-pull') { if (AL.real) cloudAction('pull'); else toast('앱(.exe)에서 내려받습니다', false); return; }
          if (key === 'refresh-now') { AL.refreshBarracks(); return; }
          if (key === 'open-folder') {
            const result = await call('open_data_folder');
            return toast(result && result.ok ? '📂 데이터 폴더를 열었습니다' : ((result && result.message) || '폴더를 열지 못했습니다'), !!(result && result.ok));
          }
          if (key === 'backup') { if (AL.real) backupNow(); else toast('앱(.exe)에서 백업합니다', false); return; }
          if (key === 'restore') { if (AL.real) restoreBackup(); else toast('앱(.exe)에서 복원합니다', false); return; }
          return;
        }
        const toggle = target.closest('[data-switch]');
        if (toggle) {
          const key = toggle.dataset.switch;
          const on = toggle.classList.contains('on');
          if (!AL.real) { toggle.classList.toggle('on', !on); return; }
          const result = await call('save_settings', { [key]: !on });
          toggle.classList.toggle('on', !on);
          toggle.setAttribute('aria-checked', (!on) ? 'true' : 'false');
          if (result && result.state) applyState(result.state);
          const labels = {
            auto_launch: '자동 실행', autosave: '점수 자동 저장', auto_sync: '자동 동기화',
            auto_cloud: '자동 백업', f8_watch_enabled: 'F8 스크린샷 자동 분석',
            ocr_feedback: '선택 재조회 오답 익명 수집'
          };
          toast(`${labels[key] || key} ${!on ? '켜짐' : '꺼짐'}`, true);
          return;
        }

        if (e.target.closest('#set-api-save') || e.target.closest('#set-api-test')) {
          if (!AL.real) return toast('앱(.exe)에서 키를 저장할 수 있습니다', false);
          const patch = collectSettings();
          if (!patch.nickname) return toast('서든어택 닉네임을 입력해 주세요', false);
          const saved = await call('save_settings', patch);
          if (!saved || !saved.ok) return fail(saved, '저장하지 못했습니다');
          if (saved.state) applyState(saved.state);
          if (e.target.closest('#set-api-test')) return fetchBarracks(true);
          return toast('✅ NEXON 설정을 저장했습니다', true);
        }
        if (e.target.closest('#set-run-save')) {
          if (!AL.real) return toast('앱(.exe)에서 저장할 수 있습니다', false);
          const result = await call('save_settings', collectSettings());
          if (result && result.state) applyState(result.state);
          return toast('✅ 실행 설정을 저장했습니다', true);
        }
        if (e.target.closest('#set-open-folder')) {
          const result = await call('open_data_folder');
          return toast(result.ok ? '📂 기록 폴더를 열었습니다' : (result.message || '폴더를 열지 못했습니다'), !!result.ok);
        }
        if (e.target.closest('#set-goal-save')) {
          if (!AL.real) return toast('앱(.exe)에서 저장할 수 있습니다', false);
          const goals = {};
          ['win', 'kd', 'dmg', 'rp'].forEach((k) => {
            const el = $('#set-goal-' + k);
            if (el && String(el.value).trim() !== '') goals[k] = Number(el.value);
          });
          const result = await call('save_settings', { goals });
          if (result && result.state) applyState(result.state);
          return toast('🎯 목표를 저장했습니다', true);
        }
        if (e.target.closest('#set-backup')) { if (AL.real) backupNow(); return; }
        const themeBtn = e.target.closest('[data-theme-key]');
        if (themeBtn) {
          const key = themeBtn.dataset.themeKey;
          applyTheme(key);
          $$('#set-theme button').forEach((b) => b.classList.toggle('on', b === themeBtn));
          syncPill($('#set-theme'));
          if (AL.real) {
            const r = await call('save_settings', { theme: key });
            if (r && r.state) AL.state = r.state;
          }
          return toast(`테마 · ${themeBtn.textContent.trim()}`, true);
        }
        if (e.target.closest('#set-update-check')) { checkUpdate(true); return; }
        if (e.target.closest('#set-tray-hide')) { trayHide(); return; }
        if (e.target.closest('#set-cloud-login')) { openCloudModal('signin'); return; }
        if (e.target.closest('#set-cloud-out')) { if (AL.real) cloudAction('out'); return; }
        if (e.target.closest('#set-cloud-check')) { if (AL.real) cloudAction('check'); return; }
        if (e.target.closest('#set-cloud-push')) { if (AL.real) cloudAction('push'); return; }
        if (e.target.closest('#set-cloud-pull')) { if (AL.real) cloudAction('pull'); return; }
        if (e.target.closest('#set-save') || e.target.closest('#set-apply')) {
          if (!AL.real) return toast('앱(.exe)에서 저장할 수 있습니다', false);
          const result = await call('save_settings', collectSettings());
          if (!result || !result.ok) return fail(result, '저장하지 못했습니다');
          if (result.state) applyState(result.state);
          if (e.target.closest('#set-apply')) {
            toast('✅ 적용했습니다', true);
            renderSettings(AL.state || {});
            return;
          }
          const mask = $('#settings-mask');
          if (mask) mask.classList.remove('show');
          return toast('✅ 설정을 저장했습니다', true);
        }
        if (e.target.closest('#set-revert')) {
          /* 저장된 값으로 화면만 되돌린다 (디스크에는 아무것도 쓰지 않음) */
          renderSettings(AL.state || {});
          const box = $('#set-panes'); if (box) box.scrollTop = 0;
          return toast('저장된 설정으로 되돌렸습니다', true);
        }
        if (e.target.closest('#set-reset-all')) {
          /* 화면의 입력값만 기본값으로 — 저장은 [적용]/[확인] 을 눌러야 반영된다 */
          const d = { nickname: '', f8_watch_dir: '', ocr_engine: 'auto', goals: {},
                      auto_cloud: true, f8_watch_enabled: true, ocr_feedback: true };
          const setVal = (id, v) => { const el = $('#' + id); if (el) el.value = v == null ? '' : v; };
          setVal('set-f8-dir', d.f8_watch_dir);
          ['win', 'kd', 'dmg', 'rp'].forEach((k, i) => setVal('set-goal-' + k, [55, 60, 1400, 4000][i]));
          const ocrSel = $('#set-ocr-engine'); if (ocrSel) ocrSel.value = d.ocr_engine;
          $$('#set-panes [data-switch]').forEach((el) => {
            const on = d[el.dataset.switch] !== undefined ? !!d[el.dataset.switch]
              : el.classList.contains('on');
            el.classList.toggle('on', on);
            el.setAttribute('aria-checked', on ? 'true' : 'false');
          });
          return toast('화면 값을 기본값으로 되돌렸습니다 · [적용] 또는 [확인] 을 눌러 저장하세요', true, 4200);
        }
      });
    }

    /* v2.2.2 — 설정 검색창 실시간 필터 (한 번만 붙인다) */
    const settingsMask = $('#settings-mask');
    if (settingsMask && !settingsMask.dataset.searchBound) {
      settingsMask.dataset.searchBound = '1';
      settingsMask.addEventListener('input', (e) => {
        if (!e.target || e.target.id !== 'set-search') return;
        setFilter(e.target.value);
      });
    }

    /* ---------- index.html 쪽 훅 ---------- */
    AL.onScreen = function (name) {
      if (!AL.state) return;
      /* v2.0.1 — 레일 메뉴는 6개(scout·duo·system 은 한 화면의 탭) */
      if (name === 'scout' || name === 'duo' || name === 'system') name = 'utils';
      if (name === 'barracks') {
        if (AL.peek) { renderPeek(); return; }
        const b = AL.state.barracks;
        if (AL.view === 'matches' && b) renderMatches(b);
        else if (b) renderMaps(b);
      }
      if (name === 'maps') { renderMaps(AL.peek || AL.state.barracks); }
      if (name === 'matchboard') {
        /* v2.1.0 — 처음 열 때만 캐시에서 채운다 (샘플이 아니라 실제 저장된 전적) */
        const mb = window.MatchBoard;
        if (mb) {
          if (AL.real && !mb.data[mb.mode]) AL.loadMatchBoard(mb.mode);
          mb.render();
        }
      }
      if (name === 'leaderboard') { refreshLeaderboardNames(); }
      if (name === 'utils') {
        perfRefresh(false);
        /* v2.0.1 — 탭을 오갈 때마다 API 를 다시 부르지 않는다 (처음 한 번만 최신화) */
        loadRecentOpponents(!AL.recentOpp);
        const left = $('#cmp-left');
        if (left && !left.value) {
          left.value = (AL.state.settings && AL.state.settings.nickname) ||
                       (AL.state.nexon && AL.state.nexon.nickname) || '';
        }
      }
    };
    AL.onSwitch = function () {
      if (!AL.state) return;
      /* v2.0.1 — applySummaryOnly(v1 에임 요약)는 삭제됐다. 화면 값만 다시 그린다. */
      if (typeof drawHome === 'function') drawHome();
      if (AL.peek) renderPeek();
    };

    /* v1.0.1 (#9) — 순위표를 열 때 저장된 ouid 로 현재 닉네임·클랜을 다시 확인한다.
       user/basic 은 30분 캐시라 화면 전환마다 불러도 호출이 거의 늘지 않는다. */
    let lbNameBusy = false;
    async function refreshLeaderboardNames(force) {
      if (!AL.real || lbNameBusy) return;
      const lb = (AL.state && AL.state.leaderboard) || [];
      if (!lb.length) return;
      const stamp = Date.now();
      if (!force && AL.lbNamesAt && stamp - AL.lbNamesAt < 5 * 60 * 1000) return;
      lbNameBusy = true;
      try {
        const res = await call('refresh_leaderboard_names', !!force);
        AL.lbNamesAt = Date.now();
        if (res && res.state) applyState(res.state);
        if (res && (res.renamed || []).length) toast(res.message || '닉네임을 최신화했습니다', true, 4600);
      } catch (err) {
        AL.lbNamesAt = Date.now();
      } finally {
        lbNameBusy = false;
      }
    }
    AL.refreshLeaderboardNames = refreshLeaderboardNames;

    /* v2.1.0 — 매치 보드 데이터 (병영 캐시 → 직전 판 → 대기실 OCR 순서).
       호출 0 으로 캐시만 쓰고, live=true 일 때만 없는 이름을 NEXON API 로 채운다. */
    AL.loadMatchBoard = async function (mode, names, live) {
      const m = mode === 'match10' ? 'match10' : 'lobby';
      if (!AL.real) return null;
      try {
        const res = await call('match_board', m, names || null, !!live);
        if (res && res.ok && typeof AL.showMatchBoard === 'function') {
          AL.showMatchBoard(m, res, res.source || 'live');
          if (names && res.message) toast(res.message, true, 3200);
          return res;
        }
        if (names && res && res.message) fail(res, '매치 보드를 불러오지 못했습니다');
      } catch (err) {
        if (names) toast('매치 보드를 불러오지 못했습니다 · 잠시 후 다시 시도해 주세요', false);
      }
      return null;
    };

    /* v2.2.1 — 매치 보드 '선택 재조회': 체크한 칸만 NEXON 에서 다시 조회한다.
       백엔드(app/api.py mb_requery)가 그 칸만 갈아끼우고 상단/하단 배치는 유지한다. */
    AL.mbRequery = async function (targets) {
      if (!AL.real) return null;
      try {
        const res = await call('mb_requery', targets || []);
        if (res && res.ok && res.board) return res;
        if (res && res.message) toast(res.message, false, 4600);
        return res || null;
      } catch (err) {
        toast('선택 재조회에 실패했습니다 · 잠시 후 다시 시도해 주세요', false, 4200);
        return null;
      }
    };

    /* ==================================================================
       v2.1.0 — F8 스크린샷 분석 (오버레이 대체)
       ================================================================== */
    /* v2.2.9 — 대기실 5인 보드는 먼저 뜨고 맵 패널은 백엔드가 AL.updateMaps 로 뒤에서 채운다.
       basis 가 'pending' 이면 화면은 '맵 불러오는 중'을 그린다. */
    AL.f8MapsPending = function (board) {
      const maps = (board && board.maps) || {};
      return maps.basis === 'pending';
    };
    function f8FeedbackUrl() {
      const f8 = (AL.state && AL.state.f8) || {};
      return f8.feedback_form || 'https://forms.gle/jdzt23cSbTkPZ8Tp7';
    }
    async function runF8Scan() {
      if (!AL.real) return toast('앱(.exe)에서 F8 스크린샷을 분석합니다', false);
      toast('F8 스크린샷을 읽는 중…', true, 2200);
      try {
        const r = await call('f8_scan', '');
        if (r && r.board) {
          if (typeof AL.showF8Board === 'function') AL.showF8Board(r.board);
          return r;
        }
        toast((r && r.message) || '닉네임을 읽지 못했습니다 · 스크린샷이 있는지 확인해 주세요', false, 4600);
        return r;
      } catch (err) {
        toast('스크린샷을 분석하지 못했습니다', false, 4200);
        return null;
      }
    }
    AL.runF8Scan = runF8Scan;

    async function openF8Folder() {
      try {
        const r = await call('f8_open_dir');
        if (r && r.ok) return toast('📂 스크린샷 폴더를 열었습니다', true, 3600);
        toast((r && r.message) || '폴더를 열지 못했습니다', false, 4200);
      } catch (err) { toast('폴더를 열지 못했습니다', false); }
    }
    AL.openF8Folder = openF8Folder;

    function openFeedback() {
      const url = f8FeedbackUrl();
      try { call('open_external', url); } catch (err) { /* 아래 폴백 */ }
      toast('버그 · 기능 건의 폼을 엽니다', true, 3200);
      return url;
    }
    AL.openFeedback = openFeedback;
  AL.openSettings = function () {
      renderSettings(AL.state || { settings: {}, nexon: {}, cloud: {}, meta: {} });
      renderSettingsTray(AL.tray);
      renderUpdate(AL.update);
      if (typeof compactGrayNotes === 'function') compactGrayNotes();
      const mask = $('#settings-mask');
      if (mask) mask.classList.add('show');
      /* v2.2.3 — 열 때는 늘 1페이지 맨 위(서든어택 계정)부터 본다 */
      setActiveNav('api');
      const paneBox = $('#set-panes');
      if (paneBox) { paneBox.scrollTop = 0; paneBox.style.paddingBottom = ''; }
      const srch = $('#set-search');
      if (srch) srch.value = '';
      setFilter('');
      bindSetSpy();
      /* v2.2.2 — 모달이 보인 뒤 테마 pill 위치를 다시 잡는다 (숨은 상태에서 그리면 어긋난다) */
      requestAnimationFrame(() => syncPill($('#set-theme')));
    };
    AL.ackDigest = async function () {
      if (!AL.real) return;
      const result = await call('ack_digest');
      if (result && result.state) applyState(result.state);
      afterMaskClosed('digest-mask');
    };
    AL.hideToTray = async function () {
      if (!AL.real && !hasApi('tray_hide')) return toast('앱(.exe)에서 트레이로 숨길 수 있습니다', false);
      const result = await call('tray_hide');
      toast((result && result.message) || '트레이로 숨겼습니다', true, 5000);
    };
    AL.quitApp = async function () {
      /* v2.2.12 — 부팅이 실패해 AL.real=false 여도 종료는 돼야 한다 (안 닫히는 창 방지) */
      if (!AL.real && !hasApi('close_window')) { toast('미리보기입니다 · 앱은 종료되지 않습니다', true); return; }
      await call('close_window');
    };
    /* v1.5.0 (#23) — 작업표시줄 ✕ · Alt+F4 도 X 버튼과 같은 확인 팝업 */
    AL.confirmClose = function () {
      /* v2.2.12 — 화면(브리지)이 죽었으면 확인창을 띄우지 않고 창을 닫게 둔다.
         여기서 true 를 돌리면 아무 버튼도 듣지 않는 창이 남는다. */
      if (!AL.real || phase === 'failed') return false;
      const mask = $('#close-mask');
      if (mask) { mask.classList.add('show'); return true; }
      return false;
    };
;
;
    AL.addMember = async function (name, ouid) {
      if (!AL.real) return;
      busy(true, `'${name}' 전적을 불러오는 중…`);
      const result = await call('add_leaderboard_member', name, 0, ouid || null);
      busy(false);
      if (!result || !result.ok) return fail(result, `'${name}' 등록 실패`);
      if (result.state) applyState(result.state);
      toast(result.message || `'${name}' 등록 완료 · 전적 동기화됨`, true);
    };
    AL.openBarracks = async function (ouid, name) {
      const target = ouid || ((AL.state && AL.state.barracks) || {}).ouid || '';
      if (!AL.real) {
        toast('앱(.exe)에서 병영수첩 홈페이지를 엽니다', true);
        return;
      }
      const result = await call('open_barracks_page', target || null, name || null);
      toast(result && result.ok
        ? `${name || '내'} 병영수첩을 브라우저에서 엽니다`
        : ((result && result.message) || '병영수첩을 열지 못했습니다'), !!(result && result.ok), 5200);
    };
    AL.openClan = async function (ouid, name) {
      const target = ouid || ((AL.state && AL.state.barracks) || {}).ouid || '';
      if (!AL.real) {
        toast('앱(.exe)에서 클랜 홈페이지를 엽니다', true);
        return;
      }
      const result = await call('open_clan_page', target || null, name || null);
      toast(result && result.ok
        ? `${name || ''} 클랜 홈페이지를 브라우저에서 엽니다`
        : ((result && result.message) || '클랜 페이지를 열지 못했습니다'), !!(result && result.ok), 5200);
    };
    AL.saveMemo = async function (name, text) {
      if (!AL.real) return toast('앱(.exe)에서 메모를 저장합니다', false);
      const result = await call('save_member_memo', name, text);
      if (!result || !result.ok) return fail(result, '메모를 저장하지 못했습니다');
      if (result.state) applyState(result.state);
      if (result.memos) { MEMOS = result.memos; AL.memos = result.memos; }
      if (typeof drawLeaderboard === 'function') drawLeaderboard();
      const mask = $('#memo-mask');
      if (mask) mask.classList.remove('show');
      toast(result.message || '메모를 저장했습니다', true);
    };
    AL.removeMember = async function (name) {
      if (!AL.real) return;
      const result = await call('remove_leaderboard_member', name);
      if (!result || !result.ok) return fail(result, '삭제하지 못했습니다');
      if (result.state) applyState(result.state);
      toast(result.message || `'${name}' 삭제됨`, true);
    };
  }

  /* state 없이 게임/무기만 바뀐 경우: 저장된 state 로 다시 그린다 */

  /* ==================================================================
     부팅
     ------------------------------------------------------------------
     .exe 에서는 두 가지를 반드시 지킨다.
       1) window.pywebview.api 가 늦게 올라와도(콜드 스타트 5~15초) 충분히 기다린다.
       2) bootstrap() → applyState() 로 실제 데이터가 다 그려진 다음에만
          스플래시 100% → 메인창.  끝내 실패하면 샘플(미리보기) 데이터를
          보여 주지 않고 오류·재시도 화면을 띄운다.
     브라우저 미리보기(--serve)에서만 샘플 데이터를 허용한다.
     ================================================================== */
  const DESKTOP = window.__AL_DESKTOP__ === true
    || (location.protocol === 'file:' && !new URLSearchParams(location.search).has('preview'))
    || new URLSearchParams(location.search).get('desktop') === '1';
  /* 로그 경로: 브리지가 살아 있으면 bootstrap 응답의 meta.log_file 로 갱신되고,
     브리지가 죽어 있으면(그때가 바로 오류 화면이 필요한 순간) 기본 안내 문구를 쓴다. */
  const DEFAULT_LOG_HINT = '%APPDATA%\\SA_Aim_Labs\\logs\\app.log';
  let LOG_HINT = window.__AL_LOG__ || DEFAULT_LOG_HINT;
  function setLogHint(path) {
    if (!path) return;
    LOG_HINT = String(path);
    window.__AL_LOG__ = LOG_HINT;
  }
  const bootQuery = new URLSearchParams(location.search);
  const BOOT_TIMEOUT = Math.max(1000, Number(bootQuery.get('boottimeout')) || 15000);
  const BOOTSTRAP_TIMEOUT = Math.max(1500, Number(bootQuery.get('boottimeout')) || 20000);
  const POLL_MS = 50;
  let phase = 'idle';           /* idle | waiting | booting | ready | failed */
  let watchTimer = null;

  function splashSet(value, label) {
    if (window.SPLASH) window.SPLASH.set(value, label);
  }
  /* v2.2.12 — 부팅이 실패하면 제목줄 상태를 '연결 실패 · 다시 시도' 로 바꾸고,
     그 배지를 **누르면 다시 연결**하게 한다.  예전에는 '연결 확인 중' 이 그대로
     남아서 무엇이 막혔는지·무엇을 해야 하는지 알 수 없었다. */
  const PILL_FAIL = '연결 실패 · 다시 시도';
  function setBridgePill(text) {
    const pill = $('#tb-pill');
    const t = $('#tb-pill-text');
    if (t) t.textContent = text;
    if (pill) {
      pill.classList.add('off');
      pill.setAttribute('role', 'button');
      pill.title = '앱 내부 연결이 끊겼습니다 · 누르면 다시 연결합니다';
      pill.style.cursor = 'pointer';
    }
  }
  AL.setBridgePill = setBridgePill;

  /* 실패 배지 → 브리지 다시 기다리기 (watchBridge 는 boot 정의보다 뒤에 있어도
     호출 시점에는 함수 선언이 올라와 있다) */
  function retryBridge() {
    if (phase === 'booting') return;
    phase = 'idle';
    hideBridgeError();
    setBridgePill('다시 연결 중…');
    if (bridgeUp()) boot();
    else watchBridge();
  }
  AL.retryBridge = retryBridge;
  function splashFinish(label) {
    if (!window.SPLASH) return;
    if (label) window.SPLASH.set(100, label);
    window.SPLASH.finish();
  }
  const bridgeUp = () => hasApi('bootstrap');

  /* pywebviewready 가 늦게 오거나 아예 안 와도 50ms 폴링으로 잡아낸다 */
  function watchBridge() {
    if (phase === 'booting' || phase === 'ready') return;
    phase = 'waiting';
    clearTimeout(watchTimer);
    const deadline = Date.now() + BOOT_TIMEOUT;
    const tick = () => {
      if (phase === 'booting' || phase === 'ready') return;
      if (bridgeUp()) { phase = 'idle'; boot(); return; }
      if (Date.now() >= deadline) { onBridgeTimeout(); return; }
      watchTimer = setTimeout(tick, POLL_MS);
    };
    tick();
  }

  function onBridgeTimeout() {
    if (phase === 'ready') return;
    phase = 'failed';
    if (DESKTOP) {
      splashFinish('앱 연결 실패');
      setBridgePill(PILL_FAIL);
      showBridgeError(
        `앱 내부 연결(pywebview 브리지)이 ${Math.round(BOOT_TIMEOUT / 1000)}초 안에 준비되지 않았습니다.`,
        ['Microsoft Edge WebView2 Runtime 이 없다면 아래 주소에서 "Evergreen Bootstrapper"를 설치한 뒤 앱을 다시 실행해 주세요. ' +
         '(https://developer.microsoft.com/microsoft-edge/webview2/)',
         '잠시 뒤 [다시 시도]를 눌러 주세요.', '계속 안 되면 아래 로그 파일을 확인해 주세요.']
      );
    } else {
      splashFinish('미리보기 모드');   /* 브라우저 미리보기에서만 */
    }
  }

  async function boot() {
    if (phase === 'booting' || phase === 'ready') return;
    if (!bridgeUp()) { watchBridge(); return; }
    phase = 'booting';
    AL.real = true;
    if (document.body) document.body.classList.add('desk-app');
    hideBridgeError();
    splashSet(18, '앱 데이터를 불러오는 중…');
    busy(true, '앱 데이터를 불러오는 중…');
    let result = null;
    try {
      result = await Promise.race([
        call('bootstrap'),
        new Promise((resolve) => setTimeout(() => resolve({
          ok: false, timeout: true,
          message: `앱 데이터 응답이 없습니다 (${Math.round(BOOTSTRAP_TIMEOUT / 1000)}초)`
        }), BOOTSTRAP_TIMEOUT))
      ]);
    } catch (err) {
      result = { ok: false, message: prettyError(String((err && err.message) || err)) };
    }
    busy(false);
    if (!result || !result.ok) {
      phase = 'failed';
      AL.real = false;
      if (result && result.log_file) setLogHint(result.log_file);
      const message = prettyError((result && result.message), '앱 데이터를 불러오지 못했습니다');
      if (DESKTOP) {
        splashFinish('앱 데이터를 불러오지 못했습니다');
        setBridgePill(PILL_FAIL);
        showBridgeError(message, ['앱은 실행됐지만 데이터를 불러오지 못했습니다.']);
      } else {
        splashFinish('미리보기 모드');
        toast(message, false);
      }
      return;
    }
    try {
      if (result.state) {
        if (result.state.meta && result.state.meta.log_file) setLogHint(result.state.meta.log_file);
        splashSet(58, '훈련 기록 · 티어 계산 중…');
        applyState(result.state);
        AL.ready = true;
      }
    } catch (err) {
      phase = 'failed';
      AL.real = false;
      splashFinish('화면을 그리지 못했습니다');
      showBridgeError('화면을 그리지 못했습니다 · ' + prettyError(String((err && err.message) || err)), []);
      return;
    }
    splashSet(92, '화면을 그리는 중…');
    /* 데이터가 전부 그려진 다음 프레임에 100% → 메인창 */
    requestAnimationFrame(() => requestAnimationFrame(() => {
      splashSet(100, '준비 완료');
      splashFinish();
      phase = 'ready';
      hideBridgeError();
    }));
    /* 새 버전 배너 — 시작할 때 파이썬이 백그라운드로 확인한 결과를 조용히 받아온다.
       아직 확인 중(pending)이면 몇 번 더 조용히 물어본다. */
    const pollUpdate = (left) => {
      if (!AL.real) return;
      Promise.resolve(checkUpdate(false, true)).then((r) => {
        if (left > 0 && (!r || r.pending)) setTimeout(() => pollUpdate(left - 1), 2500);
      }).catch(() => {});
    };
    setTimeout(() => pollUpdate(2), 1500);

    /* 무거운 확인(DRS 스캔 · 마우스 설정)은 메인창이 뜬 뒤 백그라운드로 —
       여기서 기다리면 스플래시가 82% 에 멈춰 "무응답"처럼 보인다 */
    setTimeout(async () => {
      try {
        const nv = await Promise.race([
          call('get_nvidia_state'),
          new Promise((resolve) => setTimeout(() => resolve(null), 8000))
        ]);
        if (nv && nv.utils) {
          AL.utils = nv.utils;
          renderUtilsState(nv.utils);
          if (nv.state) applyState(nv.state);
        }
      } catch (err) { /* 유틸 상태를 못 읽어도 앱은 정상 동작 */ }
    }, 160);
  }

  /* ------------------------------------------------------------ 시작 오류 화면 */

  function showBridgeError(message, hints) {
    let el = document.getElementById('al-bridge-error');
    if (!el) {
      el = document.createElement('div');
      el.id = 'al-bridge-error';
      el.innerHTML = [
        '<div class="abx-card">',
        '  <div class="abx-tag">SA LABS · 시작 오류</div>',
        '  <h1 class="abx-title">앱 데이터에 연결하지 못했습니다</h1>',
        '  <p class="abx-msg"></p>',
        '  <ul class="abx-hints"></ul>',
        '  <div class="abx-log"><span>로그 파일</span><code></code></div>',
        '  <div class="abx-status" hidden></div>',
        '  <div class="abx-actions">',
        '    <button type="button" class="abx-btn primary" data-abx="retry">다시 시도</button>',
        '    <button type="button" class="abx-btn" data-abx="log">로그 폴더 열기</button>',
        '    <button type="button" class="abx-btn ghost" data-abx="close">앱 종료</button>',
        '  </div>',
        '</div>'
      ].join('\n');
      document.body.appendChild(el);
      el.addEventListener('click', async (ev) => {
        const btn = ev.target && ev.target.closest ? ev.target.closest('[data-abx]') : null;
        if (!btn) return;
        const kind = btn.getAttribute('data-abx');
        if (kind === 'retry') {
          setBridgeErrorStatus('다시 연결하는 중… 최대 ' + Math.round(BOOT_TIMEOUT / 1000) + '초 기다립니다');
          phase = 'idle';
          if (bridgeUp()) boot();
          else watchBridge();
        } else if (kind === 'log') {
          const opened = await call('open_data_folder');
          if (!opened || !opened.ok) {
            setBridgeErrorStatus('로그 파일: ' + LOG_HINT);
          }
        } else if (kind === 'close') {
          const closed = await call('close_window');
          if (!closed || !closed.ok) {
            try { window.close(); } catch (err) { /* ignore */ }
          }
        }
      });
    }
    el.querySelector('.abx-msg').textContent = message || '알 수 없는 오류입니다';
    const list = el.querySelector('.abx-hints');
    list.innerHTML = (hints || []).map((h) => `<li>${esc(h)}</li>`).join('');
    list.hidden = !(hints && hints.length);
    el.querySelector('.abx-log code').textContent = LOG_HINT;
    const status = el.querySelector('.abx-status');
    status.hidden = true;
    status.textContent = '';
    el.hidden = false;
    el.style.display = 'flex';
    return el;
  }

  function setBridgeErrorStatus(text) {
    const el = document.getElementById('al-bridge-error');
    if (!el) return;
    const status = el.querySelector('.abx-status');
    if (!status) return;
    status.textContent = text;
    status.hidden = !text;
  }

  function hideBridgeError() {
    const el = document.getElementById('al-bridge-error');
    if (el) { el.hidden = true; el.style.display = 'none'; }
  }

  /* 미리보기( 브라우저 )가 아니라 .exe 인데 브리지가 없으면 샘플 데이터 대신 오류 안내 */
  function notReady() {
    if (DESKTOP) {
      showBridgeError('앱 데이터가 아직 연결되지 않았습니다.', ['[다시 시도]를 눌러 주세요.']);
      return toast('앱 연결이 준비되지 않았습니다 · [다시 시도]를 눌러 주세요', false);
    }
    return toast('미리보기 화면입니다 · .exe 로 실행하면 전적을 불러옵니다', false);
  }

  /* v2.2.4 — DOMContentLoaded 와 readyState 검사가 둘 다 bind() 를 부르면(defer·캐시
     실행으로 readyState 가 interactive) 토스트·클릭 리스너가 두 번 붙는다. 한 번만. */
  let bindDone = false;
  function bindOnce() {
    if (bindDone) return;
    bindDone = true;
    bind();
  }

  document.addEventListener('DOMContentLoaded', () => {
    bindOnce();
    if (bridgeUp()) boot();
    else watchBridge();
  });
  window.addEventListener('pywebviewready', () => boot());
  if (document.readyState !== 'loading') {
    bindOnce();
    if (bridgeUp()) boot();
    else watchBridge();
  }
})();
