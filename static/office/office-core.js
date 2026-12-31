/*
 * Hermes 오피스 탭 — 상태 판정 코어 (t_e1d811b2 초안)
 *
 * DOM 없이 동작하는 순수 함수만 둔다. 브라우저에서는 window.HermesOfficeCore,
 * Node 테스트에서는 require()로 쓴다.
 *
 * [가정] 운영본 tasks.py의 읽기 API 응답 형식을 확인하지 못했다(작업 폴더 밖이라 읽기 불가).
 *        FIELD_CANDIDATES의 필드 이름 후보와 STATUS_MAP의 상태값은 추정이며,
 *        총괄 검토 때 실제 응답에 맞춰 이 두 표만 고치면 된다.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.HermesOfficeCore = factory();
  }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  // 좌석 순서 = 화면 순서. 상태가 바뀌어도 자리를 옮기지 않는다.
  var AGENTS = [
    { id: 'claude', label: 'Claude' },
    { id: 'codex', label: 'Codex' },
    { id: 'free', label: 'Free' },
    { id: 'pickle', label: 'Pickle' },
    { id: 'muse', label: 'Muse' },
    { id: 'claude-duet', label: 'Claude Duet' },
    { id: 'gemini', label: 'Gemini' },
    { id: 'bird', label: 'BIRD' }
  ];
  var AGENT_IDS = AGENTS.map(function (a) { return a.id; });

  var S = {
    UNKNOWN: 'unknown',
    HELP: 'help',
    WORKING: 'working',
    QUEUED: 'queued',
    DONE: 'done',
    REST: 'rest'
  };
  // 높은 것이 앞. 작업이 여러 개면 가장 높은 상태 하나만 보여 준다.
  var PRIORITY = [S.UNKNOWN, S.HELP, S.WORKING, S.QUEUED, S.DONE, S.REST];

  var STATE_LABEL = {
    unknown: '활동 미확인',
    help: '도움 필요',
    working: '실제 작업 중',
    queued: '착수 대기',
    done: '완료',
    rest: '휴식'
  };
  var STATE_GLYPH = {
    unknown: '?',
    help: '!',
    working: '●',
    queued: '✉',
    done: '✓',
    rest: '☕'
  };

  // [가정] 시안 t_f037ba9d의 제안값. 사용자 결정 전까지 기본값으로만 쓴다.
  var DEFAULT_THRESHOLDS = {
    heartbeatFreshMs: 2 * 60 * 1000,        // 하트비트가 이 안이면 작업 중
    connectionMs: 10 * 60 * 1000,           // 마지막 신호가 이보다 오래되면 연결 미확인
    doneToRestMs: 30 * 60 * 1000,           // 완료 표시 유지 시간
    runningNoHeartbeatMaxMs: 60 * 60 * 1000 // 하트비트 필드가 아예 없을 때 착수 기록만으로 인정하는 최대 시간
  };

  // [가정] 필드 이름 후보. 앞에 있는 것부터 찾는다.
  var FIELD_CANDIDATES = {
    id: ['id', 'task_id'],
    title: ['title', 'name'],
    assignee: ['assignee', 'agent', 'lane', 'owner'],
    status: ['status', 'state'],
    claimedAt: ['claimed_at', 'started_at', 'run_started_at'],
    heartbeatAt: ['heartbeat_at', 'last_heartbeat', 'runner_heartbeat_at'],
    updatedAt: ['updated_at', 'modified_at'],
    createdAt: ['created_at'],
    completedAt: ['completed_at', 'finished_at', 'done_at'],
    result: ['result', 'output', 'summary'],
    needsDecision: ['needs_user_decision', 'awaiting_user', 'needs_decision'],
    runnerError: ['runner_error', 'error'],
    deliveredVia: ['delivered_via', 'channel', 'route'],
    phoneReplyAt: ['phone_reply_at']
  };

  // [가정] 상태값 분류. 표에 없는 값은 '연결 미확인'으로 두고 그 값을 그대로 근거에 적는다.
  var STATUS_MAP = {
    running: 'running', in_progress: 'running', claimed: 'running',
    done: 'done', completed: 'done', finished: 'done',
    review: 'help', scheduled: 'queued',
    blocked: 'help', error: 'help', failed: 'help', crashed: 'help',
    todo: 'queued', ready: 'queued', queued: 'queued', triage: 'queued',
    assigned: 'queued', pending: 'queued', backlog: 'queued'
  };

  function pick(obj, names) {
    for (var i = 0; i < names.length; i++) {
      if (Object.prototype.hasOwnProperty.call(obj, names[i]) &&
          obj[names[i]] !== null && obj[names[i]] !== undefined && obj[names[i]] !== '') {
        return obj[names[i]];
      }
    }
    return null;
  }

  function hasAnyField(obj, names) {
    for (var i = 0; i < names.length; i++) {
      if (Object.prototype.hasOwnProperty.call(obj, names[i])) return true;
    }
    return false;
  }

  /**
   * 시각을 ms(UTC epoch)로 바꾼다. 실패하면 null.
   * 시간대 표기가 없는 문자열은 naiveZone('UTC' 또는 'KST')으로 해석한다.
   * [가정] 기본은 UTC. 보드 목록이 06:51, 문서가 15:51로 적힌 기록이 있어 섞여 있을 수 있다.
   */
  function parseTime(v, naiveZone) {
    if (v === null || v === undefined || v === '') return null;
    if (typeof v === 'number' && isFinite(v)) {
      return v < 1e12 ? Math.round(v * 1000) : Math.round(v);
    }
    if (typeof v !== 'string') return null;
    var s = v.trim();
    if (/^\d+(\.\d+)?$/.test(s)) return parseTime(Number(s), naiveZone);
    var m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(\.\d+)?)?\s*(Z|[+-]\d{2}:?\d{2})?$/.exec(s);
    if (!m) return null;
    var tz = m[8];
    if (!tz) tz = naiveZone === 'KST' ? '+09:00' : 'Z';
    if (/^[+-]\d{4}$/.test(tz)) tz = tz.slice(0, 3) + ':' + tz.slice(3);
    var iso = m[1] + '-' + m[2] + '-' + m[3] + 'T' + m[4] + ':' + m[5] + ':' + (m[6] || '00') + (m[7] || '') + tz;
    var t = Date.parse(iso);
    return isNaN(t) ? null : t;
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  /** 2026-12-23 15:52:10 KST 형식. Intl에 기대지 않고 +9시간으로 계산한다(KST는 서머타임 없음). */
  function formatKST(ms) {
    if (ms === null || ms === undefined || !isFinite(ms)) return '확인 안 됨';
    var d = new Date(ms + 9 * 3600 * 1000);
    return d.getUTCFullYear() + '-' + pad2(d.getUTCMonth() + 1) + '-' + pad2(d.getUTCDate()) + ' ' +
      pad2(d.getUTCHours()) + ':' + pad2(d.getUTCMinutes()) + ':' + pad2(d.getUTCSeconds()) + ' KST';
  }

  function formatRelative(ms, now) {
    if (ms === null || ms === undefined || !isFinite(ms)) return '';
    var diff = now - ms;
    if (diff < 0) return '미래 시각(시계 차이 의심)';
    var sec = Math.floor(diff / 1000);
    if (sec < 60) return '방금';
    var min = Math.floor(sec / 60);
    if (min < 60) return min + '분 전';
    var hr = Math.floor(min / 60);
    if (hr < 48) return hr + '시간 전';
    return Math.floor(hr / 24) + '일 전';
  }

  function normalizeAssignee(v) {
    if (typeof v !== 'string') return null;
    var s = v.trim().toLowerCase().replace(/_/g, '-');
    return s || null;
  }

  function toBool(v) {
    if (v === true) return true;
    if (typeof v === 'string') return /^(true|yes|1)$/i.test(v.trim());
    if (typeof v === 'number') return v !== 0;
    return false;
  }

  // 화면에 결과를 보여 줄 때 인증정보처럼 보이는 문자열과 이메일·전화번호를 가린다.
  var SECRET_PATTERNS = [
    /\bsk-[A-Za-z0-9_-]{10,}/g,
    /\bgh[pousr]_[A-Za-z0-9]{20,}/g,
    /\bxox[abpr]-[A-Za-z0-9-]{10,}/g,
    /\bAKIA[0-9A-Z]{16}\b/g,
    /\bBearer\s+[A-Za-z0-9._~+\/-]{10,}=*/gi,
    /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g,
    /\b01[016789]-?\d{3,4}-?\d{4}\b/g
  ];
  var RESULT_MAX = 280;

  function safeExcerpt(v) {
    if (typeof v !== 'string') return null;
    var s = v.replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g, '').trim();
    if (!s) return null;
    for (var i = 0; i < SECRET_PATTERNS.length; i++) {
      s = s.replace(SECRET_PATTERNS[i], '[가림]');
    }
    if (s.length > RESULT_MAX) s = s.slice(0, RESULT_MAX) + '…';
    return s;
  }

  /** 읽기 API 응답에서 작업 배열을 꺼낸다. 알 수 없는 형식이면 예외. */
  function extractTaskArray(raw) {
    if (Array.isArray(raw)) return raw;
    if (raw && typeof raw === 'object') {
      var keys = ['tasks', 'items', 'data', 'results'];
      for (var i = 0; i < keys.length; i++) {
        if (Array.isArray(raw[keys[i]])) return raw[keys[i]];
      }
    }
    throw new Error('읽기 API 응답 형식을 알 수 없음');
  }

  function normalizeTask(t, opts) {
    var zone = (opts && opts.naiveZone) || 'UTC';
    if (!t || typeof t !== 'object') return null;
    var F = FIELD_CANDIDATES;
    var statusRaw = pick(t, F.status);
    return {
      id: pick(t, F.id) !== null ? String(pick(t, F.id)) : null,
      title: pick(t, F.title) !== null ? String(pick(t, F.title)) : null,
      assignee: normalizeAssignee(pick(t, F.assignee)),
      statusRaw: statusRaw !== null ? String(statusRaw) : null,
      category: statusRaw !== null ? (STATUS_MAP[String(statusRaw).trim().toLowerCase()] || 'unrecognized') : 'unrecognized',
      claimedAt: parseTime(pick(t, F.claimedAt), zone),
      heartbeatAt: parseTime(pick(t, F.heartbeatAt), zone),
      hasHeartbeatField: hasAnyField(t, F.heartbeatAt),
      updatedAt: parseTime(pick(t, F.updatedAt), zone),
      createdAt: parseTime(pick(t, F.createdAt), zone),
      completedAt: parseTime(pick(t, F.completedAt), zone),
      result: safeExcerpt(pick(t, F.result)),
      needsDecision: toBool(pick(t, F.needsDecision)),
      runnerError: pick(t, F.runnerError) !== null && pick(t, F.runnerError) !== false,
      deliveredVia: typeof pick(t, F.deliveredVia) === 'string' ? String(pick(t, F.deliveredVia)).toLowerCase() : null,
      phoneReplyAt: parseTime(pick(t, F.phoneReplyAt), zone)
    };
  }

  function normalizeBoard(raw, opts) {
    var arr = extractTaskArray(raw);
    var out = [];
    for (var i = 0; i < arr.length; i++) {
      var n = normalizeTask(arr[i], opts);
      if (n) out.push(n);
    }
    return out;
  }

  function maxTime() {
    var best = null;
    for (var i = 0; i < arguments.length; i++) {
      var v = arguments[i];
      if (v !== null && v !== undefined && isFinite(v) && (best === null || v > best)) best = v;
    }
    return best;
  }

  function lastServerSignal(task) {
    return maxTime(task.heartbeatAt, task.updatedAt, task.completedAt, task.claimedAt, task.createdAt);
  }

  function minutesAgo(ms, now) {
    return Math.max(0, Math.floor((now - ms) / 60000));
  }

  /**
   * 작업 하나의 상태를 판정한다.
   * 반환: { state, reason, lastKnown, badges[], letter, signalAt }
   */
  function judgeTask(task, now, th) {
    th = th || DEFAULT_THRESHOLDS;
    var r = { state: S.UNKNOWN, reason: '', lastKnown: null, badges: [], letter: false, signalAt: lastServerSignal(task) };

    if (task.category === 'unrecognized') {
      r.reason = task.statusRaw === null ? '상태값 없음' : '알 수 없는 상태값: ' + task.statusRaw;
      return r;
    }

    // 도움 필요: 보드 오류·차단, 사용자 결정 대기, 러너 비정상 종료
    if (task.category === 'help' || task.runnerError || (task.needsDecision && task.category !== 'done')) {
      r.state = S.HELP;
      if (task.category === 'help') r.reason = '보드 상태 ' + task.statusRaw;
      else if (task.runnerError) r.reason = '러너 오류 기록';
      else r.reason = '사용자 결정 대기';
      return r;
    }
    if (task.category === 'done' && task.needsDecision) {
      // 완료됐지만 결과에 사용자 결정이 남아 있음
      r.state = S.HELP;
      r.reason = '완료 · 사용자 결정 대기';
      return r;
    }

    if (task.category === 'running') {
      if (task.claimedAt === null) {
        // 착수 근거가 없으면 타이핑하지 않는다.
        r.state = S.QUEUED;
        r.letter = true;
        r.reason = '보드는 ' + task.statusRaw + '이지만 착수 기록 없음';
        return r;
      }
      if (task.heartbeatAt !== null) {
        if (now - task.heartbeatAt <= th.heartbeatFreshMs) {
          r.state = S.WORKING;
          r.reason = '하트비트 ' + formatRelative(task.heartbeatAt, now);
        } else {
          r.state = S.UNKNOWN;
          r.lastKnown = S.WORKING;
          r.reason = '보드는 작업 중이나 하트비트 ' + minutesAgo(task.heartbeatAt, now) + '분 전';
        }
        return r;
      }
      if (task.hasHeartbeatField) {
        // 필드는 있는데 값이 비어 있음 → 러너가 한 번도 보고하지 않음
        r.state = S.UNKNOWN;
        r.lastKnown = S.WORKING;
        r.reason = '착수 기록은 있으나 하트비트 기록 없음';
        return r;
      }
      // 보드에 하트비트 필드 자체가 없음 → 착수 기록 기준(약한 근거)
      if (now - task.claimedAt <= th.runningNoHeartbeatMaxMs) {
        r.state = S.WORKING;
        r.badges.push('하트비트 없음 · 착수 기록 기준');
        r.reason = '착수 ' + formatRelative(task.claimedAt, now);
      } else {
        r.state = S.UNKNOWN;
        r.lastKnown = S.WORKING;
        r.reason = '착수 ' + minutesAgo(task.claimedAt, now) + '분 전, 이후 신호 없음';
      }
      return r;
    }

    if (task.category === 'queued') {
      if (task.phoneReplyAt !== null) {
        // 휴대폰 경로는 최대 '완료 · 보드 미반영'까지만
        r.state = S.DONE;
        r.badges.push('보드 미반영');
        r.reason = '휴대폰 답변 ' + formatRelative(task.phoneReplyAt, now) + ', 보드는 ' + task.statusRaw;
        r.signalAt = maxTime(r.signalAt, task.phoneReplyAt);
        return r;
      }
      r.state = S.QUEUED;
      r.letter = true;
      r.reason = (task.deliveredVia === 'doc' || task.deliveredVia === 'document' ? '문서로 전달됨, ' : '') + '착수 기록 없음';
      return r;
    }

    // done
    r.state = S.DONE;
    r.reason = '보드 완료' + (task.completedAt !== null ? ' ' + formatRelative(task.completedAt, now) : '');
    return r;
  }

  function priorityIndex(state) {
    var i = PRIORITY.indexOf(state);
    return i < 0 ? 0 : i;
  }

  function routesFor(task, boardOk) {
    return {
      doc: task && (task.deliveredVia === 'doc' || task.deliveredVia === 'document') ? 'yes' : 'na',
      phone: task && task.phoneReplyAt !== null ? 'yes' : 'na',
      server: !boardOk ? 'no' : (task ? 'yes' : 'no')
    };
  }

  function taskSummary(task) {
    if (!task) return null;
    return {
      id: task.id,
      title: task.title,
      statusRaw: task.statusRaw,
      result: task.result
    };
  }

  /**
   * 에이전트 한 명의 좌석 표시를 만든다.
   * board: { ok: boolean, tasks: normalizedTask[] }
   */
  function judgeAgent(agentId, board, now, th) {
    th = th || DEFAULT_THRESHOLDS;
    var base = {
      agentId: agentId,
      state: S.UNKNOWN,
      reason: '',
      lastKnown: null,
      badges: [],
      letter: false,
      task: null,
      extraCount: 0,
      lastConfirmedAt: null,
      routes: routesFor(null, board && board.ok)
    };
    if (!board || !board.ok) {
      base.reason = '보드 응답 없음';
      return base;
    }
    var mine = board.tasks.filter(function (t) { return t.assignee === agentId; });
    if (mine.length === 0) {
      base.reason = '보드에 이 에이전트의 작업 기록 없음';
      return base;
    }

    var judged = mine.map(function (t) { return { task: t, j: judgeTask(t, now, th) }; });
    var lastSignal = maxTime.apply(null, judged.map(function (x) { return x.j.signalAt; }));
    base.lastConfirmedAt = lastSignal;

    var active = judged.filter(function (x) { return x.j.state !== S.DONE && x.j.state !== S.REST; });
    var chosen;
    if (active.length > 0) {
      active.sort(function (a, b) {
        var d = priorityIndex(a.j.state) - priorityIndex(b.j.state);
        if (d !== 0) return d;
        return (b.j.signalAt || 0) - (a.j.signalAt || 0);
      });
      chosen = active[0];
      base.extraCount = active.length - 1;
    } else {
      // 모두 완료(보드 미반영 포함). 가장 최근 것을 본다.
      judged.sort(function (a, b) {
        return (maxTime(b.task.completedAt, b.j.signalAt) || 0) - (maxTime(a.task.completedAt, a.j.signalAt) || 0);
      });
      chosen = judged[0];
      var doneAt = maxTime(chosen.task.completedAt, chosen.task.phoneReplyAt);
      if (doneAt !== null && now - doneAt <= th.doneToRestMs) {
        // 완료 기록 자체가 보드로 확인된 사실이므로 유지 시간 동안은 완료로 둔다.
        base.state = S.DONE;
        base.reason = chosen.j.reason;
        base.badges = chosen.j.badges.slice();
      } else if (lastSignal !== null && now - lastSignal <= th.connectionMs) {
        base.state = S.REST;
        base.reason = '진행 작업 없음, 연결 ' + formatRelative(lastSignal, now);
      } else {
        base.state = S.UNKNOWN;
        base.lastKnown = S.DONE;
        base.reason = '마지막 완료 이후 ' + (lastSignal !== null ? minutesAgo(lastSignal, now) + '분' : '') + ' 신호 없음';
      }
      base.task = taskSummary(chosen.task);
      base.routes = routesFor(chosen.task, true);
      return base;
    }

    base.state = chosen.j.state;
    base.reason = chosen.j.reason;
    base.lastKnown = chosen.j.lastKnown;
    base.badges = chosen.j.badges.slice();
    base.letter = chosen.j.letter;
    base.task = taskSummary(chosen.task);
    base.routes = routesFor(chosen.task, true);
    return base;
  }

  function judgeAll(board, now, th) {
    return AGENTS.map(function (a) { return judgeAgent(a.id, board, now, th); });
  }

  function summarize(views) {
    var c = { unknown: 0, help: 0, working: 0, queued: 0, done: 0, rest: 0 };
    views.forEach(function (v) { c[v.state] = (c[v.state] || 0) + 1; });
    return c;
  }

  /** 중앙 Hermes 총괄석 표시. 보드 응답 자체가 Hermes의 신호다. */
  function hermesView(board, fetchedAt, errorText) {
    var others = {};
    if (board && board.ok) {
      board.tasks.forEach(function (t) {
        if (t.assignee && AGENT_IDS.indexOf(t.assignee) < 0) others[t.assignee] = (others[t.assignee] || 0) + 1;
      });
    }
    return {
      ok: !!(board && board.ok),
      fetchedAt: fetchedAt,
      error: errorText ? String(errorText).slice(0, 120) : null,
      totalTasks: board && board.ok ? board.tasks.length : null,
      otherAssignees: Object.keys(others).sort().map(function (k) { return { assignee: k, count: others[k] }; })
    };
  }

  /**
   * 아이콘 목록을 검증한다. 로컬 파일 이름만 허용하고 외부 URL·경로 이동은 버린다.
   * verified가 true인 항목만 아이콘을 쓰고, 나머지는 이름으로 표시한다.
   */
  function sanitizeIconManifest(manifest) {
    var out = {};
    AGENT_IDS.concat(['hermes']).forEach(function (id) { out[id] = null; });
    if (!manifest || typeof manifest !== 'object' || !manifest.icons || typeof manifest.icons !== 'object') return out;
    Object.keys(out).forEach(function (id) {
      var e = manifest.icons[id];
      if (!e || e.verified !== true || typeof e.file !== 'string') return;
      if (!/^[a-z0-9][a-z0-9-]{0,40}\.(png|webp)$/.test(e.file)) return;
      out[id] = e.file;
    });
    return out;
  }

  /** 같은 출처의 상대 경로만 허용(외부 호출 금지). */
  function isSafeEndpoint(p) {
    return typeof p === 'string' && /^\/[A-Za-z0-9_\-\/.?=&%]*$/.test(p) && p.indexOf('//') < 0 && p.indexOf('..') < 0;
  }

  return {
    AGENTS: AGENTS,
    AGENT_IDS: AGENT_IDS,
    STATES: S,
    PRIORITY: PRIORITY,
    STATE_LABEL: STATE_LABEL,
    STATE_GLYPH: STATE_GLYPH,
    DEFAULT_THRESHOLDS: DEFAULT_THRESHOLDS,
    FIELD_CANDIDATES: FIELD_CANDIDATES,
    STATUS_MAP: STATUS_MAP,
    parseTime: parseTime,
    formatKST: formatKST,
    formatRelative: formatRelative,
    safeExcerpt: safeExcerpt,
    extractTaskArray: extractTaskArray,
    normalizeTask: normalizeTask,
    normalizeBoard: normalizeBoard,
    judgeTask: judgeTask,
    judgeAgent: judgeAgent,
    judgeAll: judgeAll,
    summarize: summarize,
    hermesView: hermesView,
    sanitizeIconManifest: sanitizeIconManifest,
    isSafeEndpoint: isSafeEndpoint
  };
});
