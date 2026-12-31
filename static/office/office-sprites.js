/*
 * Hermes 오피스 탭 — 32×32 픽셀 캐릭터 (t_e1d811b2 초안)
 *
 * 모두 이 파일에서 사각형으로 새로 그린 캐릭터다. 외부 이미지·기존 캐릭터·회사 로고를 쓰지 않는다.
 * 앱 아이콘 로드 시 opts.noHead로 픽셀 머리를 생략한다. 실패 시 기본 머리를 표시한다.
 *
 * drawSeat(ctx, id, state, frame)
 *   state: unknown | help | working | queued | done | rest
 *   frame: 0..3 (working일 때만 바뀐다. 나머지 상태는 frame을 무시하고 정지 그림)
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.HermesOfficeSprites = factory();
  }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var SKIN = '#f1c9a5';
  var SKIN_SHADE = '#d9a982';
  var HAIR = '#4a3426';
  var INK = '#2b211c';
  var CHAIR = '#6b4a2f';
  var CHAIR_DARK = '#523822';
  var DESK = '#a0703f';
  var DESK_TOP = '#c58b4f';
  var DESK_EDGE = '#7e5530';
  var PAPER = '#f6efe0';

  // 색 + 실루엣(머리 장식) + 소품 세 가지를 다르게 한다.
  var LOOKS = {
    claude:        { top: '#c2603d', topShade: '#9e4a2e', head: 'glasses' },
    codex:         { top: '#2f5d46', topShade: '#244a37', head: 'hood' },
    free:          { top: '#7a6a58', topShade: '#5f5244', head: 'beanie', hat: '#d4a017' },
    pickle:        { top: '#f0ead8', topShade: '#d8d0b8', head: 'plain', apron: '#9ccc4a' },
    muse:          { top: '#6e5a8a', topShade: '#574770', head: 'beret', hat: '#b39ddb' },
    'claude-duet': { top: '#2c3e70', top2: '#ff7f6b', topShade: '#1f2d52', head: 'headset' },
    gemini:        { top: '#e9e4da', topShade: '#cfc8ba', head: 'plain', scarf: '#87ceeb' },
    bird:          { top: '#d9a441', topShade: '#b9862c', head: 'bird' },
    hermes:        { top: '#b8862b', topShade: '#946b20', head: 'wingcap' }
  };

  function px(ctx, x, y, w, h, c) {
    ctx.fillStyle = c;
    ctx.fillRect(x, y, w, h);
  }

  function chair(ctx) {
    px(ctx, 9, 9, 14, 14, CHAIR);
    px(ctx, 9, 9, 14, 1, CHAIR_DARK);
    px(ctx, 8, 22, 16, 2, CHAIR_DARK);
  }

  function desk(ctx) {
    px(ctx, 0, 24, 32, 1, DESK_EDGE);
    px(ctx, 0, 25, 32, 2, DESK_TOP);
    px(ctx, 0, 27, 32, 5, DESK);
    px(ctx, 0, 31, 32, 1, DESK_EDGE);
  }

  function torso(ctx, look, lean) {
    var y = 16 - lean;
    if (look.top2) {
      px(ctx, 10, y, 6, 9, look.top);
      px(ctx, 16, y, 6, 9, look.top2);
    } else {
      px(ctx, 10, y, 12, 9, look.top);
    }
    px(ctx, 10, y + 8, 12, 1, look.topShade);
    if (look.apron) {
      px(ctx, 12, y + 1, 8, 8, look.apron);
      px(ctx, 15, y, 2, 1, look.apron);
    }
    if (look.scarf) {
      px(ctx, 11, y, 10, 2, look.scarf);
      px(ctx, 18, y + 2, 2, 4, look.scarf);
    }
    if (look.head === 'hood') px(ctx, 14, y + 2, 4, 3, look.topShade);
  }

  function head(ctx, look, lean, eyesClosed) {
    var y = 7 - lean;
    if (look.head === 'bird') {
      // 사람 대신 작은 새 모양
      px(ctx, 11, y, 10, 9, '#c98f35');
      px(ctx, 12, y + 4, 8, 5, '#f3dca0');
      px(ctx, 21, y + 4, 2, 2, '#e8742a');
      if (eyesClosed) { px(ctx, 13, y + 3, 2, 1, INK); px(ctx, 18, y + 3, 2, 1, INK); }
      else { px(ctx, 13, y + 2, 2, 2, INK); px(ctx, 18, y + 2, 2, 2, INK); }
      // 깃털 모자
      px(ctx, 11, y - 2, 10, 2, '#3c6e8f');
      px(ctx, 19, y - 6, 2, 4, '#e2473b');
      px(ctx, 20, y - 7, 1, 2, '#e2473b');
      return;
    }
    px(ctx, 12, y, 8, 8, SKIN);
    px(ctx, 12, y + 7, 8, 1, SKIN_SHADE);
    // 머리카락
    px(ctx, 12, y, 8, 2, HAIR);
    px(ctx, 12, y + 2, 1, 2, HAIR);
    px(ctx, 19, y + 2, 1, 2, HAIR);
    // 눈
    if (eyesClosed) {
      px(ctx, 14, y + 4, 1, 1, INK); px(ctx, 17, y + 4, 1, 1, INK);
    } else {
      px(ctx, 14, y + 3, 1, 2, INK); px(ctx, 17, y + 3, 1, 2, INK);
    }
    switch (look.head) {
      case 'glasses':
        px(ctx, 13, y + 3, 3, 1, INK); px(ctx, 16, y + 3, 3, 1, INK);
        px(ctx, 13, y + 5, 3, 1, INK); px(ctx, 16, y + 5, 3, 1, INK);
        break;
      case 'hood':
        px(ctx, 11, y - 1, 10, 2, look.top);
        px(ctx, 11, y, 1, 8, look.top); px(ctx, 20, y, 1, 8, look.top);
        break;
      case 'beanie':
        px(ctx, 11, y - 2, 10, 3, look.hat);
        px(ctx, 11, y + 1, 10, 1, '#b3860f');
        px(ctx, 15, y - 3, 2, 1, look.hat);
        break;
      case 'beret':
        px(ctx, 10, y - 1, 11, 2, look.hat);
        px(ctx, 12, y - 2, 6, 1, look.hat);
        px(ctx, 15, y - 3, 1, 1, look.hat);
        break;
      case 'headset':
        px(ctx, 11, y - 1, 10, 1, '#333333');
        px(ctx, 10, y + 2, 2, 4, '#2c3e70');
        px(ctx, 20, y + 2, 2, 4, '#ff7f6b');
        break;
      case 'wingcap':
        px(ctx, 11, y - 2, 10, 3, '#d9b24a');
        px(ctx, 8, y - 3, 3, 1, '#ffffff'); px(ctx, 7, y - 2, 4, 1, '#ffffff');
        px(ctx, 21, y - 3, 3, 1, '#ffffff'); px(ctx, 21, y - 2, 4, 1, '#ffffff');
        break;
      default:
        break;
    }
  }

  // 팔: pose = 'desk' | 'type0' | 'type1' | 'raise' | 'stretch' | 'rest'
  function arms(ctx, look, pose, lean) {
    var c = look.top;
    var c2 = look.top2 || look.top;
    var y = 17 - lean;
    if (pose === 'stretch') {
      px(ctx, 8, y - 10, 2, 10, c); px(ctx, 22, y - 10, 2, 10, c2);
      px(ctx, 8, y - 12, 2, 2, SKIN); px(ctx, 22, y - 12, 2, 2, SKIN);
      return;
    }
    if (pose === 'raise') {
      px(ctx, 8, y, 2, 6, c);
      px(ctx, 22, y - 9, 2, 9, c2);
      px(ctx, 22, y - 11, 2, 2, SKIN);
      return;
    }
    if (pose === 'rest') {
      px(ctx, 8, y + 1, 2, 7, c); px(ctx, 22, y + 1, 2, 7, c2);
      return;
    }
    var lOff = pose === 'type1' ? 1 : 0;
    var rOff = pose === 'type0' ? 1 : 0;
    px(ctx, 8, y, 2, 7, c); px(ctx, 22, y, 2, 7, c2);
    px(ctx, 9, 23 - lOff, 3, 2, SKIN);
    px(ctx, 20, 23 - rOff, 3, 2, SKIN);
  }

  // 책상 위 소품. active일 때만 움직이는 부분을 frame으로 바꾼다.
  function prop(ctx, id, active, frame, state) {
    var f = active ? frame : 0;
    switch (id) {
      case 'claude':
        px(ctx, 2, 22, 7, 3, PAPER); px(ctx, 2, 21, 7, 1, '#ddd3bd');
        px(ctx, 12, 24, 8, 1, PAPER);
        if (active) px(ctx, 13 + (f % 4) * 1, 23, 1, 1, INK); // 펜 끝
        if (active && f % 2) px(ctx, 3, 20, 5, 1, PAPER);    // 원고 넘김
        break;
      case 'codex':
        px(ctx, 0, 15, 8, 7, '#222831'); px(ctx, 24, 15, 8, 7, '#222831');
        px(ctx, 3, 22, 2, 2, '#444'); px(ctx, 27, 22, 2, 2, '#444');
        for (var i = 0; i < 3; i++) {
          var row = active ? (i + f) % 3 : i;
          px(ctx, 1, 16 + row * 2, 4 + (i % 2) * 2, 1, '#5fd38d');
          px(ctx, 25, 16 + row * 2, 3 + ((i + 1) % 2) * 3, 1, '#5fd38d');
        }
        break;
      case 'free':
        px(ctx, 11, 21, 10, 4, '#555b66'); px(ctx, 12, 22, 8, 2, active ? '#9fc6ff' : '#3b414b');
        break;
      case 'pickle':
        px(ctx, 1, 18, 5, 7, '#cfe8c0'); px(ctx, 1, 17, 5, 1, '#8a6a3a'); px(ctx, 2, 20, 3, 4, '#7fb04a');
        px(ctx, 24, 22, 7, 3, '#e8c36a');
        if (active && f % 2) px(ctx, 25, 21, 5, 1, PAPER);
        break;
      case 'muse':
        px(ctx, 25, 12, 1, 13, '#7a5230'); px(ctx, 30, 12, 1, 13, '#7a5230');
        px(ctx, 24, 12, 8, 8, PAPER);
        var fill = active ? (f + 1) : 1;
        var colors = ['#e2735a', '#f2c14e', '#7fb3d5', '#9b7fc7'];
        for (var k = 0; k < fill; k++) px(ctx, 25 + (k % 2) * 3, 13 + Math.floor(k / 2) * 3, 3, 3, colors[k]);
        break;
      case 'claude-duet':
        px(ctx, 3, 21, 6, 4, '#3a3a3a'); px(ctx, 4, 22, 4, 2, active ? '#ffb3a7' : '#555');
        break;
      case 'gemini':
        px(ctx, 24, 23, 6, 2, '#666'); px(ctx, 25, 16, 4, 7, '#222');
        px(ctx, 26, 17, 2, 5, active ? '#bfe6ff' : '#333');
        if (active) px(ctx, 26 + (f % 2), 21, 1, 1, SKIN);
        break;
      case 'bird':
        px(ctx, 1, 22, 10, 3, '#efe2b8'); px(ctx, 3, 23, 5, 1, '#6aa36f'); px(ctx, 7, 22, 1, 2, '#d0574a');
        px(ctx, 24, 22, 3, 3, '#333'); px(ctx, 28, 22, 3, 3, '#333');
        break;
      case 'hermes':
        // 총괄석: 서류함과 도장
        px(ctx, 1, 19, 8, 6, '#8b5e34'); px(ctx, 2, 20, 6, 1, PAPER); px(ctx, 2, 22, 6, 1, PAPER);
        px(ctx, 24, 21, 4, 4, '#a33b2e'); px(ctx, 25, 19, 2, 2, '#5a3a22');
        break;
      default:
        break;
    }
    // 상태 공통 소품
    if (state === 'queued') {
      // 뜯지 않은 편지
      px(ctx, 12, 22, 8, 5, PAPER); px(ctx, 12, 22, 8, 1, '#c9b48a');
      px(ctx, 13, 23, 1, 1, '#c9b48a'); px(ctx, 18, 23, 1, 1, '#c9b48a');
      px(ctx, 14, 24, 4, 1, '#c9b48a'); px(ctx, 15, 25, 2, 1, '#b5443a');
    } else if (state === 'done') {
      px(ctx, 12, 23, 8, 4, PAPER); px(ctx, 17, 24, 2, 2, '#b5443a');
    } else if (state === 'help') {
      px(ctx, 12, 23, 8, 4, PAPER); px(ctx, 13, 24, 5, 1, '#d23c2e');
    } else if (state === 'rest') {
      px(ctx, 26, 21, 3, 4, '#f4f1ea'); px(ctx, 29, 22, 1, 2, '#f4f1ea');
    }
  }

  function drawSeat(ctx, id, state, frame, opts) {
    var look = LOOKS[id] || LOOKS.claude;
    ctx.clearRect(0, 0, 32, 32);
    var lean = state === 'rest' ? -1 : 0; // 휴식: 등받이에 기댐
    var pose;
    if (state === 'working') pose = frame % 2 ? 'type1' : 'type0';
    else if (state === 'help') pose = 'raise';
    else if (state === 'done') pose = frame === 1 ? 'stretch' : 'desk';
    else if (state === 'rest') pose = 'rest';
    else pose = 'desk';

    chair(ctx);
    torso(ctx, look, lean);
    if (!(opts && opts.noHead)) head(ctx, look, lean, state === 'rest');
    arms(ctx, look, pose, lean);
    desk(ctx);
    prop(ctx, id, state === 'working', frame || 0, state);
  }

  return { drawSeat: drawSeat, LOOKS: LOOKS };
});
