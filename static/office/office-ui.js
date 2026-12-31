/*
 * Hermes 오피스 탭 — 화면 (t_e1d811b2 초안)
 *
 * 사용법:
 *   var office = HermesOffice.mount(document.getElementById('office-panel'), {
 *     endpoint: '/api/tasks',          // [가정] 기존 읽기 API 경로. 총괄이 실제 값으로 바꿔야 함
 *     assetBase: '/static/office/'      // office-icons/ 가 들어 있는 곳
 *   });
 *   office.start();   // 탭을 열 때
 *   office.stop();    // 탭을 떠날 때
 *
 * 원칙
 *   - 읽기 전용. GET 요청만 보내고, 작업 시작·중지·재시도 버튼은 없다.
 *   - 같은 출처의 상대 경로만 호출한다. 외부 이미지·외부 API를 부르지 않는다.
 *   - 모든 텍스트는 textContent로 넣는다. HTML 문자열을 삽입하지 않는다.
 *   - 임의 데이터를 만들지 않는다. 보드 응답이 없으면 모두 '연결 미확인'.
 *   - prefers-reduced-motion이면 모든 움직임을 정지 그림으로 바꾼다.
 */
(function (root) {
  'use strict';
  var Core = root.HermesOfficeCore;
  var Sprites = root.HermesOfficeSprites;
  var Cast = root.HermesOfficeCast || null; // 없으면 Hermes 외 좌석도 기존 그림으로 대체
  var ASSET_VERSION = '20261223-room1';
  if (!Core || !Sprites) {
    throw new Error('office-core.js와 office-sprites.js를 먼저 불러와야 합니다');
  }

  var ROUTE_MARK = { yes: '✓', no: '✗', na: '–' };
  var ROUTE_NAME = { doc: '문서', phone: '휴대폰', server: '서버' };

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function clear(n) {
    while (n.firstChild) n.removeChild(n.firstChild);
  }

  function mount(container, opts) {
    opts = opts || {};
    if (!container) throw new Error('mount 대상이 없습니다');
    var endpoint = Core.isSafeEndpoint(opts.endpoint) ? opts.endpoint : null;
    var assetBase = typeof opts.assetBase === 'string' && Core.isSafeEndpoint(opts.assetBase) ? opts.assetBase : '/static/office/';
    if (assetBase.charAt(assetBase.length - 1) !== '/') assetBase += '/';
    var pollMs = Math.max(5000, Number(opts.pollMs) || 15000);
    var naiveZone = opts.naiveZone === 'KST' ? 'KST' : 'UTC';
    var th = Object.assign({}, Core.DEFAULT_THRESHOLDS, opts.thresholds || {});
    var nowFn = typeof opts.now === 'function' ? opts.now : function () { return Date.now(); };
    var fetchFn = typeof opts.fetch === 'function' ? opts.fetch : (root.fetch ? root.fetch.bind(root) : null);

    // 캐릭터 시트·로고도 같은 출처의 assetBase 아래에서만 읽는다.
    if (Cast) Cast.configure({ castBaseUrl: assetBase + 'cast/', logoBaseUrl: assetBase + 'office-icons/' });

    var mq = root.matchMedia ? root.matchMedia('(prefers-reduced-motion: reduce)') : null;
    var reduced = !!(mq && mq.matches);

    var state = {
      board: { ok: false, tasks: [] },
      fetchedAt: null,
      lastOkAt: null,
      error: endpoint ? null : '읽기 API 경로가 설정되지 않음',
      views: [],
      prev: {},
      filter: null,
      icons: Core.sanitizeIconManifest(null),
      frame: 0,
      timer: null,
      animTimer: null,
      running: false,
      openId: null,
      lastFocus: null
    };

    // ---------- 뼈대 ----------
    clear(container);
    var root_ = el('section', 'ho-office');
    root_.setAttribute('aria-label', '에이전트 사무실');

    var head = el('header', 'ho-head');
    head.appendChild(el('h2', 'ho-title', '에이전트 사무실'));
    var chips = el('div', 'ho-chips');
    chips.setAttribute('role', 'group');
    chips.setAttribute('aria-label', '상태별 인원');
    head.appendChild(chips);
    var updated = el('p', 'ho-updated', '최종 갱신 확인 안 됨');
    updated.setAttribute('aria-live', 'polite');
    head.appendChild(updated);
    head.appendChild(el('p', 'ho-readonly', '읽기 전용 · 문서의 착수는 보드에 기록될 때만 표시'));
    root_.appendChild(head);

    // 한 방: 뒷벽(창문·블라인드·책장·시계·커피 코너·화분) 아래로 바닥이 이어지고, 책상 줄 사이에 통로가 있다.
    var room = el('div', 'ho-room');
    var wall = el('div', 'ho-wall');
    wall.setAttribute('aria-hidden', 'true');
    function deco(cls, kids) {
      var n = el('span', 'ho-deco ' + cls);
      (kids || []).forEach(function (k) { n.appendChild(el('span', 'ho-deco-part ' + k)); });
      wall.appendChild(n);
    }
    deco('ho-bookcase', ['ho-books ho-books--a', 'ho-books ho-books--b', 'ho-books ho-books--c']);
    deco('ho-window', ['ho-glow', 'ho-blinds', 'ho-mullion']);
    deco('ho-clock', ['ho-hand ho-hand--h', 'ho-hand ho-hand--m']);
    deco('ho-window ho-window--2', ['ho-glow', 'ho-blinds', 'ho-mullion']);
    deco('ho-coffee', ['ho-cup', 'ho-pot']);
    deco('ho-plant', ['ho-leaf ho-leaf--l', 'ho-leaf ho-leaf--r', 'ho-pot-base']);
    room.appendChild(wall);
    room.appendChild(el('div', 'ho-baseboard'));

    var grid = el('div', 'ho-grid');
    room.appendChild(grid);
    root_.appendChild(room);

    var detail = el('div', 'ho-detail');
    detail.hidden = true;
    detail.setAttribute('role', 'dialog');
    detail.setAttribute('aria-modal', 'false');
    detail.setAttribute('aria-labelledby', 'ho-detail-title');
    root_.appendChild(detail);

    container.appendChild(root_);

    // ---------- 좌석 ----------
    var seats = {};
    function makeSeat(id, label, isHermes) {
      var btn = el('button', 'ho-seat' + (isHermes ? ' ho-seat--hermes' : ''));
      btn.type = 'button';
      btn.setAttribute('data-agent', id);
      var bubble = el('span', 'ho-bubble');
      bubble.setAttribute('aria-hidden', 'true');
      var avatar = el('span', 'ho-avatar');
      var canvas = null;
      var cast = null;
      if (isHermes || !Cast) {
        // Hermes 총괄석(또는 cast 모듈 없음)은 기존 32×32 그림을 유지한다.
        canvas = el('canvas', 'ho-sprite');
        canvas.width = 32;
        canvas.height = 32;
        canvas.setAttribute('aria-hidden', 'true');
        avatar.appendChild(canvas);
      } else {
        // logo: null → 매니페스트 확인 전에는 로고 없음. 확인 후 setLogo로 붙인다.
        cast = Cast.mount(avatar, id, { logo: null });
      }
      var status = el('span', 'ho-status');
      var extra = el('span', 'ho-extra');
      var plate = el('span', 'ho-plate');
      var name = el('span', 'ho-name', label);
      plate.appendChild(name);
      btn.appendChild(bubble);
      btn.appendChild(avatar);
      btn.appendChild(status);
      btn.appendChild(extra);
      btn.appendChild(plate);
      btn.addEventListener('click', function () { openDetail(id, btn); });
      grid.appendChild(btn);
      seats[id] = { btn: btn, avatar: avatar, cast: cast, bubble: bubble, canvas: canvas, ctx: canvas ? canvas.getContext('2d') : null, status: status, extra: extra, plate: plate, name: name, label: label };
    }
    Core.AGENTS.forEach(function (a, i) {
      if (i === 4) makeSeat('hermes', 'Hermes 총괄', true);
      makeSeat(a.id, a.label, false);
    });

    // 매니페스트에서 검증된 아이콘만 책상 모니터 로고로 쓴다. 머리 위·명패에는 붙이지 않는다.
    function setIcon(id) {
      var s = seats[id];
      if (id === 'hermes' || !s.cast) return;
      s.cast.setLogo(state.icons[id] || null); // 파일명만 넘긴다(경로는 Cast.configure의 logoBaseUrl)
    }

    function loadIcons() {
      if (!fetchFn) return Promise.resolve();
      return fetchFn(assetBase + 'office-icons/manifest.json?v=' + ASSET_VERSION, { credentials: 'same-origin', cache: 'no-store' })
        .then(function (r) { return r.ok ? r.json() : null; })
        .catch(function () { return null; })
        .then(function (m) {
          state.icons = Core.sanitizeIconManifest(m);
          Object.keys(seats).forEach(setIcon);
        });
    }

    function renderSeat(view) {
      var s = seats[view.agentId];
      var st = view.state;
      s.btn.setAttribute('data-state', st);
      s.bubble.textContent = Core.STATE_GLYPH[st];
      s.status.textContent = Core.STATE_GLYPH[st] + ' ' + Core.STATE_LABEL[st] +
        (view.badges.indexOf('보드 미반영') >= 0 ? ' · 보드 미반영' : '');
      s.extra.textContent = view.extraCount > 0 ? '외 ' + view.extraCount + '건' : '';
      s.btn.setAttribute('aria-label', s.label + ', ' + Core.STATE_LABEL[st] +
        (view.task && view.task.title ? ', 작업 ' + view.task.title : '') + '. 눌러서 자세히 보기');
      s.btn.classList.toggle('ho-dim', !!state.filter && state.filter !== st);

      // 판정은 office-core 그대로. 캐릭터는 판정된 상태 문자열만 받고, working일 때만 cast가 타이핑한다.
      if (s.cast) s.cast.update(st);
      else if (s.ctx) Sprites.drawSeat(s.ctx, view.agentId, st, 0);
      state.prev[view.agentId] = st;
    }

    function renderHermes() {
      var h = Core.hermesView(state.board, state.fetchedAt, state.error);
      var s = seats.hermes;
      var st = h.ok ? 'rest' : 'unknown';
      s.btn.setAttribute('data-state', h.ok ? 'hermes-ok' : 'unknown');
      s.bubble.textContent = h.ok ? '✓' : '?';
      s.status.textContent = h.ok ? '보드 연결됨' : '보드 응답 없음';
      s.extra.textContent = h.ok ? '작업 ' + h.totalTasks + '건' : '';
      s.btn.setAttribute('aria-label', 'Hermes 총괄, ' + s.status.textContent + '. 눌러서 자세히 보기');
      s.btn.classList.toggle('ho-dim', !!state.filter);
      Sprites.drawSeat(s.ctx, 'hermes', h.ok ? 'idle' : st, 0);
    }

    function findView(id) {
      for (var i = 0; i < state.views.length; i++) if (state.views[i].agentId === id) return state.views[i];
      return null;
    }

    function renderChips() {
      clear(chips);
      var counts = Core.summarize(state.views);
      Core.PRIORITY.forEach(function (st) {
        if (!counts[st]) return;
        var b = el('button', 'ho-chip ho-chip--' + st, Core.STATE_LABEL[st] + ' ' + counts[st]);
        b.type = 'button';
        b.setAttribute('aria-pressed', state.filter === st ? 'true' : 'false');
        b.addEventListener('click', function () {
          state.filter = state.filter === st ? null : st;
          renderAll();
        });
        chips.appendChild(b);
      });
    }

    function renderUpdated() {
      var now = nowFn();
      if (state.board.ok) {
        updated.textContent = '최종 갱신 ' + Core.formatKST(state.fetchedAt);
      } else if (state.lastOkAt) {
        updated.textContent = '보드 응답 없음 · 마지막 성공 ' + Core.formatKST(state.lastOkAt) + ' (' + Core.formatRelative(state.lastOkAt, now) + ')';
      } else {
        updated.textContent = '보드 응답 없음' + (state.error ? ' · ' + state.error : '');
      }
    }

    function renderAll() {
      state.views = Core.judgeAll(state.board, nowFn(), th);
      state.views.forEach(renderSeat);
      renderHermes();
      renderChips();
      renderUpdated();
      if (state.openId && !detail.contains(document.activeElement)) fillDetail(state.openId);
      syncAnimation();
    }

    // ---------- 상세 카드 ----------
    function row(dl, k, v) {
      dl.appendChild(el('dt', null, k));
      dl.appendChild(el('dd', null, v));
    }

    function fillDetail(id) {
      clear(detail);
      var now = nowFn();
      var title = el('h3', 'ho-detail-title');
      title.id = 'ho-detail-title';
      var dl = el('dl', 'ho-detail-list');

      if (id === 'hermes') {
        var h = Core.hermesView(state.board, state.fetchedAt, state.error);
        title.textContent = 'Hermes 총괄 · ' + (h.ok ? '보드 연결됨' : '보드 응답 없음');
        row(dl, '최종 조회', state.fetchedAt ? Core.formatKST(state.fetchedAt) + ' (' + Core.formatRelative(state.fetchedAt, now) + ')' : '확인 안 됨');
        row(dl, '마지막 성공', state.lastOkAt ? Core.formatKST(state.lastOkAt) : '확인 안 됨');
        row(dl, '보드 작업 수', h.totalTasks === null ? '확인 안 됨' : String(h.totalTasks));
        row(dl, '좌석 밖 담당자', h.otherAssignees.length ? h.otherAssignees.map(function (o) { return o.assignee + ' ' + o.count + '건'; }).join(', ') : '없음');
        if (h.error) row(dl, '오류', h.error);
      } else {
        var v = findView(id);
        var s = seats[id];
        if (!v) return;
        title.textContent = s.label + ' · ' + Core.STATE_GLYPH[v.state] + ' ' + Core.STATE_LABEL[v.state];
        if (v.lastKnown) row(dl, '마지막 확인 상태', Core.STATE_LABEL[v.lastKnown]);
        if (v.task) {
          row(dl, '작업', (v.task.title || '제목 확인 안 됨') + (v.task.id ? ' (' + v.task.id + ')' : ''));
          row(dl, '보드 상태값', v.task.statusRaw || '확인 안 됨');
        } else {
          row(dl, '작업', '보드에 없음');
        }
        row(dl, '경로', ['doc', 'server'].map(function (k) { return ROUTE_NAME[k] + ' ' + ROUTE_MARK[v.routes[k]]; }).join(' · '));
        row(dl, '근거', v.reason || '확인 안 됨');
        row(dl, '최종 확인', v.lastConfirmedAt ? Core.formatKST(v.lastConfirmedAt) + ' (' + Core.formatRelative(v.lastConfirmedAt, now) + ')' : '확인 안 됨');
        row(dl, '결과', v.task && v.task.id && typeof opts.taskDetail === 'function' ? '불러오는 중…' : '확인 안 됨');
        if (v.task && v.task.id && typeof opts.taskDetail === 'function') {
          var result = dl.lastElementChild;
          var taskId = v.task.id;
          if (!state.detailLoad || state.detailLoad.id !== taskId) {
            state.detailLoad = {id: taskId, promise: opts.taskDetail(taskId).then(function (data) {
              return Core.safeExcerpt(data.task && data.task.result) || '기록 없음';
            }).catch(function () { return '결과를 조회하지 못함'; })};
          }
          state.detailLoad.promise.then(function (text) { result.textContent = text; });
        }
        if (v.badges.length) row(dl, '표시', v.badges.join(', '));
        if (v.extraCount) row(dl, '다른 작업', '외 ' + v.extraCount + '건');
      }
      var close = el('button', 'ho-close', '닫기');
      close.type = 'button';
      close.addEventListener('click', closeDetail);
      detail.appendChild(title);
      detail.appendChild(dl);
      detail.appendChild(close);
    }

    function openDetail(id, from) {
      state.openId = id;
      state.lastFocus = from || null;
      fillDetail(id);
      detail.hidden = false;
      var c = detail.querySelector('.ho-close');
      if (c) c.focus();
    }

    function closeDetail() {
      state.openId = null;
      state.detailLoad = null;
      detail.hidden = true;
      if (state.lastFocus && state.lastFocus.focus) state.lastFocus.focus();
    }

    root_.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && state.openId) closeDetail();
    });

    // ---------- 움직임 ----------
    // 타이핑 타이머는 office-cast.js가 갖는다(실제 working 좌석만, 0.3초, 숨은 탭·움직임 줄이기에서 정지).
    // 여기서는 CSS 쪽 정지 표시만 맞춘다.
    function syncAnimation() {
      root_.classList.toggle('ho-reduced', reduced);
    }
    if (mq) {
      var onMq = function () { reduced = mq.matches; renderAll(); };
      if (mq.addEventListener) mq.addEventListener('change', onMq);
      else if (mq.addListener) mq.addListener(onMq);
    }

    // ---------- 조회 ----------
    function refresh() {
      if (!endpoint || !fetchFn) {
        state.board = { ok: false, tasks: [] };
        state.fetchedAt = nowFn();
        renderAll();
        return Promise.resolve();
      }
      return fetchFn(endpoint, { method: 'GET', credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } })
        .then(function (r) {
          if (!r.ok) throw new Error('HTTP ' + r.status);
          return r.json();
        })
        .then(function (raw) {
          state.board = { ok: true, tasks: Core.normalizeBoard(raw, { naiveZone: naiveZone }) };
          state.error = null;
          state.fetchedAt = nowFn();
          state.lastOkAt = state.fetchedAt;
        })
        .catch(function (err) {
          state.board = { ok: false, tasks: [] };
          state.error = err && err.message ? err.message : '조회 실패';
          state.fetchedAt = nowFn();
        })
        .then(renderAll);
    }

    function loop() {
      if (!state.running) return;
      var p = (root.document && root.document.hidden) ? Promise.resolve() : refresh();
      p.then(function () {
        if (state.running) state.timer = setTimeout(loop, pollMs);
      });
    }

    function onVisible() {
      if (state.running && root.document && !root.document.hidden) {
        clearTimeout(state.timer);
        loop();
      }
    }
    if (root.document) root.document.addEventListener('visibilitychange', onVisible);

    renderAll();
    loadIcons();

    return {
      start: function () {
        if (state.running) return;
        state.running = true;
        loop();
      },
      stop: function () {
        state.running = false;
        clearTimeout(state.timer);
        state.timer = null;
        syncAnimation();
      },
      refresh: refresh,
      destroy: function () {
        this.stop();
        Object.keys(seats).forEach(function (k) { if (seats[k].cast) seats[k].cast.destroy(); });
        if (root.document) root.document.removeEventListener('visibilitychange', onVisible);
        if (mq && mq.removeEventListener) mq.removeEventListener('change', onMq);
        else if (mq && mq.removeListener) mq.removeListener(onMq);
        clear(container);
      },
      _state: state // 테스트·디버그용(읽기만)
    };
  }

  root.HermesOffice = { mount: mount };
})(typeof self !== 'undefined' ? self : this);
