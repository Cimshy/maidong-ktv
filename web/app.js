const $ = (id) => document.getElementById(id);
const video = $('video');

const state = {
  tab: 'hot',
  lang: '',
  queue: [],          // {tid,name,singer}
  cur: null,          // 当前歌曲
  track: 1,           // 0=原唱 1=伴唱
  base: 0,            // 当前流起点（秒）
  duration: 0,
  pending: null,      // 正在取歌的 tid
  singerView: '',
  muted: false,
  dl: new Set(),        // 已下载到本地的 tid
  qFilter: '',          // 已点队列的搜索词
  qqSynced: false,      // 本次是否已经自动同步过「我喜欢」
};

/* ───────── 工具 ───────── */
const fmt = (s) => {
  s = Math.max(0, Math.floor(s || 0));
  const m = Math.floor(s / 60), x = s % 60;
  return `${String(m).padStart(2, '0')}:${String(x).padStart(2, '0')}`;
};

let toastTimer;
function toast(msg, ms = 2600) {
  const t = $('toast');
  t.textContent = msg;
  t.classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('on'), ms);
}

/* v2.7 取歌失败常驻提示 */
function showNote(title, sub) {
  $('snTitle').textContent = title;
  $('snSub').textContent = sub || '';
  $('snote').classList.add('on');
}

function hideNote() {
  $('snote').classList.remove('on');
}

async function api(path, params = {}) {
  const u = new URL(path, location.origin);
  Object.entries(params).forEach(([k, v]) => v !== '' && v !== null && v !== undefined && u.searchParams.set(k, v));
  const r = await fetch(u);
  return r.json();
}

/* ───────── 列表渲染 ───────── */
function renderSongs(items, emptyText = '没有找到结果') {
  const list = $('list');
  if (!items.length) {
    list.innerHTML = `<div class="empty">${emptyText}</div>`;
    return;
  }
  list.innerHTML = items.map((s, i) => `
    <div class="row ${state.cur && state.cur.tid === String(s.tid) ? 'cur' : ''}" data-tid="${s.tid}" data-name="${esc(s.name)}" data-singer="${esc(s.singer)}">
      <div class="idx">${i + 1}</div>
      <div class="n">
        <div class="nm">${esc(s.name)}</div>
        <div class="sg">${esc(s.singer || '未知歌手')}</div>
      </div>
      ${s.lang ? `<div class="lg">${esc(s.lang)}</div>` : ''}
      <button class="fav ${isFav(s.tid) ? 'on' : ''}" title="收藏">♥</button>
      <button class="add" title="点歌">+</button>
    </div>`).join('');
  list.querySelectorAll('.row').forEach((row) => {
    row.querySelector('.fav').addEventListener('click', (e) => {
      e.stopPropagation();
      toggleFav({ tid: row.dataset.tid, name: row.dataset.name, singer: row.dataset.singer });
      e.target.classList.toggle('on', isFav(row.dataset.tid));
    });
    row.addEventListener('click', () => {
      addToQueue({
        tid: row.dataset.tid,
        name: row.dataset.name,
        singer: row.dataset.singer,
      });
    });
  });
}

/* ───────── 收藏 / 常唱（本地存储） ───────── */
const LS_FAV = 'maidong.fav';
const LS_REC = 'maidong.recent';

function readLS(k, def) {
  try { return JSON.parse(localStorage.getItem(k)) || def; } catch (e) { return def; }
}
function writeLS(k, v) {
  try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {}
}

function isFav(tid) {
  return readLS(LS_FAV, []).some((x) => String(x.tid) === String(tid));
}

function toggleFav(song) {
  const arr = readLS(LS_FAV, []);
  const i = arr.findIndex((x) => String(x.tid) === String(song.tid));
  if (i >= 0) { arr.splice(i, 1); toast(`已取消收藏：${song.name}`); }
  else { arr.unshift(song); toast(`已收藏：${song.name}`); }
  writeLS(LS_FAV, arr.slice(0, 300));
}

function pushRecent(song) {
  const arr = readLS(LS_REC, []);
  const i = arr.findIndex((x) => String(x.tid) === String(song.tid));
  if (i >= 0) arr.splice(i, 1);
  arr.unshift({ tid: song.tid, name: song.name, singer: song.singer || '' });
  writeLS(LS_REC, arr.slice(0, 100));
}

function renderRecent() {
  const arr = readLS(LS_REC, []);
  $('panelTitle').textContent = '常唱';
  $('panelHint').textContent = arr.length ? `${arr.length} 首` : '';
  if (!arr.length) {
    $('list').innerHTML = '<div class="empty">还没唱过<br>点一首开唱，这里会自动记录</div>';
    return;
  }
  renderSongs(arr, '还没唱过');
}

function renderFav() {
  const arr = readLS(LS_FAV, []);
  $('panelTitle').textContent = '收藏';
  $('panelHint').textContent = arr.length ? `${arr.length} 首` : '';
  if (!arr.length) {
    $('list').innerHTML = '<div class="empty">还没有收藏<br>列表里点 ♥ 就收进来</div>';
    return;
  }
  renderSongs(arr, '还没有收藏');
}

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

/* ───────── 队列 ───────── */
function warm(tid) {
  // v2.7：点歌就往后台丢一次预取址 + 预探测，真开唱时后端已命中缓存
  if (!tid || String(tid).startsWith('qq:')) return;
  fetch(`/api/warm?tid=${encodeURIComponent(tid)}`).catch(() => {});
}

function addToQueue(song) {
  state.queue.push(song);
  warm(song.tid);
  updateCount();
  flyToQueue(flySrc, song);                 // 点歌 → 飞向「已点」
  if (state.tab === 'queue') renderQueue();
  if (!state.cur) {
    next();
  } else {
    toast(`已点：${song.name}`);
  }
}

function updateCount() {
  $('qCount').textContent = state.queue.length;
}

/* ───────── v2.6 点歌飞入「已点」：从点的那一行沿弧线飞到左上角已点按钮 ───────── */
let flySrc = null;
document.addEventListener('click', (e) => {
  const row = e.target.closest && e.target.closest('.row[data-tid],.row[data-name]');
  flySrc = row || null;                       // 记住「你点的是哪一行」
}, true);

function queueBtn() { return $('btnQueue'); }

function popQueueBtn() {
  const b = queueBtn();
  if (!b) return;
  b.classList.remove('pop');
  void b.offsetWidth;                         // 强制重排，动画能连着放
  b.classList.add('pop');
  setTimeout(() => b.classList.remove('pop'), 470);
}

function flyToQueue(src, song) {
  if (!src || !src.getBoundingClientRect) return;
  if (window.matchMedia && matchMedia('(prefers-reduced-motion:reduce)').matches) return;
  const tgt = queueBtn();
  if (!tgt) return;
  const a = src.getBoundingClientRect(), b = tgt.getBoundingClientRect();
  if (!a.width || !b.width) return;
  const sx = a.left + a.width * .62, sy = a.top + a.height / 2;      // 从这一行的右侧起飞
  const ex = b.left + b.width / 2, ey = b.top + b.height / 2;        // 落到「已点」按钮中心
  const el = document.createElement('div');
  el.className = 'flyer';
  el.textContent = '♪ ' + (song && song.name ? song.name : '已点');
  el.style.left = sx + 'px';
  el.style.top = sy + 'px';
  document.body.appendChild(el);
  const cx = (sx + ex) / 2 + (ex - sx) * .10;                        // 控制点：往上拱一下，走弧线
  const cy = Math.max(24, (sy + ey) / 2 - 60);
  const t0 = performance.now(), D = 850;
  const frame = (t) => {
    const p = Math.min(1, (t - t0) / D);
    const k = p < .5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;  // easeInOutQuad
    const x = (1 - k) * (1 - k) * sx + 2 * (1 - k) * k * cx + k * k * ex;
    const y = (1 - k) * (1 - k) * sy + 2 * (1 - k) * k * cy + k * k * ey;
    el.style.transform = 'translate(-50%,-50%) translate(' + (x - sx).toFixed(1) + 'px,' + (y - sy).toFixed(1) + 'px) scale(' + (1 - 0.3 * k).toFixed(3) + ')';
    el.style.opacity = p > .82 ? (1 - (p - .82) / .18).toFixed(3) : '1';
    if (p < 1) requestAnimationFrame(frame);
    else { el.remove(); popQueueBtn(); }                            // 到点：按钮弹一下
  };
  requestAnimationFrame(frame);
}

function renderQueue() {
  const list = $('list');
  const q = (state.qFilter || '').trim().toLowerCase();
  $('panelTitle').textContent = '已点队列';
  const matched = state.queue
    .map((s, i) => ({ s, i }))
    .filter(({ s }) => !q
      || String(s.name || '').toLowerCase().includes(q)
      || String(s.singer || '').toLowerCase().includes(q));
  $('panelHint').textContent = state.queue.length
    ? (q ? `${matched.length} / ${state.queue.length} 首` : `${state.queue.length} 首`)
    : '';
  if (!state.queue.length) {
    list.innerHTML = '<div class="empty">还没有点歌<br>去「热门」「分类」「歌手」里挑一首</div>';
    return;
  }
  if (!matched.length) {
    list.innerHTML = `<div class="qnomatch">没有匹配「${esc(q)}」的已点歌曲</div>`;
    return;
  }
  list.innerHTML = matched.map(({ s, i }) => `
    <div class="row" data-i="${i}">
      <div class="idx">${i + 1}</div>
      <div class="n">
        <div class="nm">${esc(s.name)}${s.pay ? ' <span class="lg vip">会员</span>' : ''}</div>
        <div class="sg">${esc(s.singer || '')}</div>
      </div>
      <button class="add" title="置顶">↑</button>
      <button class="del" title="删除这一条">✕</button>
    </div>`).join('');
  list.querySelectorAll('.row').forEach((row) => {
    row.querySelector('.add').addEventListener('click', (e) => {
      e.stopPropagation();
      const i = +row.dataset.i;
      const [x] = state.queue.splice(i, 1);
      state.queue.unshift(x);
      renderQueue();
    });
    row.querySelector('.del').addEventListener('click', (e) => {
      e.stopPropagation();
      const i = +row.dataset.i;
      const [x] = state.queue.splice(i, 1);
      updateCount();
      renderQueue();                            // 删完顺手把序号重排
      toast(x && x.name ? `已删除：${x.name}` : '已删除');
    });
    row.addEventListener('dblclick', () => {
      const i = +row.dataset.i;
      const [x] = state.queue.splice(i, 1);
      play(x);
    });
  });
}

/* ───────── 播放 ───────── */
async function play(song, startAt = 0) {
  if (song && song.pay) {                       // 「我喜欢」里会员/无版权的曲子：直接说清楚，不空转
    toast(`「${song.name}」是会员专享或无版权，暂时取不到地址`);
    return;
  }
  state.pending = song.tid;
  hideNote();
  ktvReset('');                                // v2.16：换歌先把上一首的歌词/MV 清掉
  mvLoad(null);
  $('nowName').textContent = song.name;
  $('nowSinger').textContent = song.singer || '';
  $('banner').classList.add('on');
  $('idle').style.display = 'none';
  $('loading').classList.add('on');
  document.body.classList.add('playing');

  let info;
  try {
    info = await api('/api/prepare', { tid: song.tid });
  } catch (e) {
    info = { ok: false, error: '本地服务无响应' };
  }
  if (state.pending !== song.tid) return;      // 已被更新的点歌覆盖
  state.pending = null;                        // v2.13：取歌完成就清锁，否则播完接下一首会被挡住
  if (!info.ok) {
    $('loading').classList.remove('on');
    const msg = info.error || '取歌失败，已跳过';
    toast(msg);
    if (/到期|授权/.test(msg)) {
      // 源授权到期是「全都取不到」的全局问题：留一张常驻提示，不再逐首跳歌刷屏
      showNote('歌曲源授权到期', msg + '。可重启光猫更换公网 IP 后重试，'
        + '或先把想唱的歌下载到本地再唱。');
    } else {
      setTimeout(next, 900);
    }
    return;
  }
  hideNote();

  state.cur = { ...song, ...info.song };
  state.endedGuard = false;
  $('nowName').textContent = state.cur.name;
  $('nowSinger').textContent = state.cur.singer || '';
  pushRecent(state.cur);
  updatePoster(state.cur);
  ktvLoad(state.cur);                          // v2.16：歌词 + 原唱 MV（异步，不挡播放）
  mvLoad(state.cur);
  if (state.tab === 'queue') renderQueue();
  state.duration = info.duration || 0;
  state.base = startAt;
  loadStream(startAt);
  $('tDur').textContent = state.duration ? fmt(state.duration) : '--:--';
  // 顺着队列把下一首也预热，连续唱不断档
  const nxt = state.queue.find((s) => !state.cur || s.tid !== state.cur.tid);
  if (nxt) warm(nxt.tid);
}

/* 后端 8s 内没探出时长时，用 <video> 自己的元数据把进度条补齐 */
video.addEventListener('loadedmetadata', () => {
  if (state.duration > 0) return;
  const d = video.duration;
  if (isFinite(d) && d > 1) {
    state.duration = d;
    $('tDur').textContent = fmt(d);
    updateProgress();
  }
});

function loadStream(startAt) {
  const { cur, track } = state;
  if (!cur) return;
  state.base = startAt;
  const u = `/stream?tid=${cur.tid}&track=${track}&ss=${startAt || 0}`;
  video.src = u;
  video.load();
  tryPlay();
  if (score.on) { scoreReset(); scoreStartRef(); }   // 评分：参考原唱轨跟着同一起点重开
  $('loading').classList.add('on');
}

/* WebView2/浏览器 自动播放策略：无用户手势时 play() 会被拒，给一个「点击继续」的兜底 */
let needTap = false;
function tryPlay() {
  const p = video.play();
  if (p && p.catch) {
    p.catch(() => {
      if (!needTap) {
        needTap = true;
        document.body.classList.add('needtap');
      }
    });
  }
}
document.addEventListener('click', () => {
  if (!needTap) return;
  needTap = false;
  document.body.classList.remove('needtap');
  video.play().catch(() => {});
}, true);

video.addEventListener('loadeddata', () => {
  $('loading').classList.remove('on');
  setPlayBtn(true);
});
video.addEventListener('playing', () => {
  $('loading').classList.remove('on');
  setPlayBtn(true);
  setMusicFx(true);                // 海报位音乐符 + 卡片内音符弹跳
});
video.addEventListener('pause', () => {
  setPlayBtn(false);
  setMusicFx(false);
});
video.addEventListener('waiting', () => $('loading').classList.add('on'));
video.addEventListener('timeupdate', updateProgress);
video.addEventListener('ended', () => next());
video.addEventListener('error', () => {
  if (!state.cur) return;
  $('loading').classList.remove('on');
  toast('播放中断，跳到下一首');
  setTimeout(next, 600);
});

function updateProgress() {
  const p = state.duration ? Math.min(1, (state.base + video.currentTime) / state.duration) : 0;
  $('barFill').style.width = (p * 100) + '%';
  $('tCur').textContent = fmt(state.base + (video.currentTime || 0));
  mvSync();                                  // v2.16 MV 画面跟着音频轨走
  if (!video.paused && video.currentTime > 0.3) $('loading').classList.remove('on');
  // v2.13 兜底：极少数流不会触发 ended（服务端流比声明时长短/长都会这样），到点也自动接下一首
  if (state.duration > 0 && !state.endedGuard
      && state.base + video.currentTime >= state.duration - 0.4) {
    state.endedGuard = true;
    setTimeout(() => { state.endedGuard = false; next(); }, 900);
  }
}

/* ───────── v2.16 歌词（KTV 逐字擦亮）+ 原唱 MV ───────── */
const ktv = { on: true, key: '', lines: [], i: -1, offset: 0.15, raf: 0, tip: '' };
const mvBox = { on: true, url: '', vid: '' };

/* LRC → [{t, end, txt}]；同一时间戳的多行（原文+翻译）合并成一句 */
function lrcParse(text) {
  const tmp = [];
  (text || '').split(/\r?\n/).forEach((raw) => {
    const tags = raw.match(/\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]/g);
    if (!tags) return;
    const body = raw.replace(/\[[^\]]*\]/g, '').trim();
    tags.forEach((tag) => {
      const m = tag.match(/\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]/);
      if (!m) return;
      const frac = m[3] ? parseFloat('0.' + m[3]) : 0;
      tmp.push({ t: (+m[1]) * 60 + (+m[2]) + frac, txt: body });
    });
  });
  tmp.sort((a, b) => a.t - b.t);
  const out = [];
  tmp.forEach((l) => {
    const last = out[out.length - 1];
    if (last && Math.abs(last.t - l.t) < 0.06) {
      if (l.txt && !last.txt.includes(l.txt)) last.txt = (last.txt ? last.txt + ' ' : '') + l.txt;
    } else {
      out.push({ t: l.t, txt: l.txt });
    }
  });
  const res = out.filter((l) => l.txt && !isLrcMeta(l.txt));
  res.forEach((l, i) => {
    l.end = i + 1 < res.length ? res[i + 1].t : l.t + 8;
    if (l.end - l.t < 0.3) l.end = l.t + 0.3;
  });
  return res;
}

/* 歌词头部的「词：/曲：/编曲：/制作人：」和「歌名 - 歌手」不唱，KTV 里也不显示 */
function isLrcMeta(txt) {
  const t = (txt || '').trim();
  if (!t) return true;
  if (/^(作词|作曲|词|曲|编曲|编配|制作人|制作|监制|录音|混音|母带|和声|配唱|吉他|贝斯|鼓|弦乐|键盘|发行|出品|统筹|企划|OP|SP|原唱|演唱|口琴|小提琴|大提琴|钢琴)\s*[:：]/.test(t)) return true;
  if (/^[\s\S]{0,30}$/.test(t) && /\s[-–—]\s/.test(t) && !/[，。？！,?!]/.test(t)) return true;
  return false;
}

function ktvPaint(prev, cur, next) {
  $('ktvPrev').textContent = prev || '';
  $('ktvNext').textContent = next || '';
  $('ktvCurBase').textContent = cur || '';
  $('ktvCurFill').textContent = cur || '';
  $('ktvCur').style.visibility = cur ? 'visible' : 'hidden';
  $('ktvCurFill').style.clipPath = 'inset(0 100% 0 0)';
}

function ktvReset(tip) {
  ktv.key = '';
  ktv.lines = [];
  ktv.i = -1;
  ktvPaint('', tip || '', '');
}

async function ktvLoad(song) {
  if (!song) return;
  if (ktv.key === song.tid) return;
  ktv.key = song.tid;
  ktv.lines = [];
  ktv.i = -1;
  ktvPaint('', '♪ 正在找歌词…', '');
  let d = null;
  try {
    d = await api('/api/lyrics', { tid: song.tid, name: song.name, singer: song.singer || '' });
  } catch (e) { d = null; }
  if (state.cur && state.cur.tid !== song.tid) return;
  if (!d || !d.ok) { ktvPaint('', '', ''); return; }
  ktv.lines = lrcParse(d.lrc);
  ktv.i = -1;
  ktvTick(true);
}

function ktvTick(force) {
  if (!ktv.on || !ktv.lines.length || !state.cur) return;
  const t = state.base + (video.currentTime || 0) + ktv.offset;
  let i = ktv.i;
  const need = force || i < 0 || t < ktv.lines[i].t - 0.12
    || (i + 1 < ktv.lines.length && t >= ktv.lines[i + 1].t);
  if (need) {
    i = -1;
    for (let k = 0; k < ktv.lines.length; k++) {
      if (t >= ktv.lines[k].t) i = k; else break;
    }
  }
  if (i !== ktv.i || force || need) {
    ktv.i = i;
    const cur = i >= 0 ? ktv.lines[i] : null;
    if (!cur) {                                  // 前奏还没到第一句：先把第一句以「下一句」预告出来
      ktvPaint('', '', ktv.lines[0] ? ktv.lines[0].txt : '');
    } else {
      ktvPaint(i > 0 ? ktv.lines[i - 1].txt : '',
        cur.txt,
        i + 1 < ktv.lines.length ? ktv.lines[i + 1].txt : '');
    }
  }
  const cur = i >= 0 ? ktv.lines[i] : null;
  if (cur) {
    const p = Math.min(1, Math.max(0, (t - cur.t) / (cur.end - cur.t)));
    $('ktvCurFill').style.clipPath = `inset(0 ${((1 - p) * 100).toFixed(2)}% 0 0)`;
  }
}

function ktvLoop() {
  ktvTick(false);
  ktv.raf = requestAnimationFrame(ktvLoop);
}

async function mvLoad(song) {
  const mv = $('mv');
  mv.pause();
  mv.removeAttribute('src');
  mv.load();                                   // 清干净，否则会留着上一首 MV 的最后一帧
  mv.classList.remove('on');
  mvBox.url = '';
  mvBox.vid = '';
  if (!song || !mvBox.on) return;
  let d = null;
  try {
    d = await api('/api/mv', { tid: song.tid, name: song.name, singer: song.singer || '' });
  } catch (e) { d = null; }
  if (state.cur && state.cur.tid !== song.tid) return;
  if (!d || !d.ok || !d.url) return;
  mvBox.url = d.url;
  mvBox.vid = d.vid || '';
  mv.src = d.url;
  mv.muted = true;
  try { mv.currentTime = video.currentTime || 0; } catch (e) {}
  mv.classList.add('on');
  mv.play().catch(() => {});
}

function mvSync() {
  if (!mvBox.url || !mvBox.on) return;
  const mv = $('mv');
  if (video.paused || video.readyState < 2 || !video.currentTime) {   // 音频还没真的出声，MV 先别抢跑
    if (!mv.paused) mv.pause();
    return;
  }
  const t = video.currentTime || 0;
  if (Math.abs((mv.currentTime || 0) - t) > 0.7) {
    try { mv.currentTime = t; } catch (e) {}
  }
  if (video.paused && !mv.paused) mv.pause();
  else if (!video.paused && mv.paused) mv.play().catch(() => {});
}

$('btnLyric').addEventListener('click', () => {
  ktv.on = !ktv.on;
  $('btnLyric').classList.toggle('on', ktv.on);
  $('ktv').classList.toggle('off', !ktv.on);
  if (ktv.on) ktvTick(true);
});
$('btnMv').addEventListener('click', () => {
  mvBox.on = !mvBox.on;
  $('btnMv').classList.toggle('on', mvBox.on);
  if (!mvBox.on) {
    $('mv').classList.remove('on');
    $('mv').pause();
  } else if (mvBox.url) {
    $('mv').classList.add('on');
    mvSync();
  } else if (state.cur) {
    mvLoad(state.cur);
  }
});
ktvLoop();

function setPlayBtn(playing) {
  $('btnPlay').textContent = playing ? '⏸ 暂停' : '▶ 播放';
}

async function next() {
  if (state.pending) return;
  if (Date.now() - (state.lastNext || 0) < 1200) return;   // 防重复：ended 与时长兜底可能同时触发
  state.lastNext = Date.now();
  let song = state.queue.shift();
  let skipped = 0;                    // v2.11：会员/无版权曲取不到地址，顺序播放时直接跳过
  while (song && song.pay) { skipped += 1; song = state.queue.shift(); }
  if (skipped) toast(`已自动跳过 ${skipped} 首会员 / 无版权曲（账号没权限取地址）`);
  updateCount();
  if (state.tab === 'queue') renderQueue();
  if (!song) {
    state.cur = null;
    setMusicFx(false);
    document.body.classList.remove('playing');
    video.pause();
    video.removeAttribute('src');
    video.load();
    if (score.on) { try { score.ref?.pause(); } catch (e) {} scoreReset(); }
    ktvReset('');
    mvLoad(null);
    $('banner').classList.remove('on');
    $('idle').style.display = 'flex';
    $('barFill').style.width = '0';
    $('tCur').textContent = '00:00';
    $('tDur').textContent = '00:00';
    return;
  }
  play(song);
}

function seekTo(sec) {
  if (!state.cur) return;
  sec = Math.max(0, Math.min(state.duration ? state.duration - 1 : sec, sec));
  loadStream(sec);
  if (mvBox.url) { try { $('mv').currentTime = sec; } catch (e) {} }
  ktv.i = -1;
  ktvTick(true);
}

/* ───────── 控件绑定 ───────── */
$('btnPlay').addEventListener('click', () => {
  if (!state.cur) { toast('先点一首歌'); return; }
  if (video.paused) video.play().catch(() => {}); else video.pause();
});

$('btnNext').addEventListener('click', () => {
  if (!state.cur && !state.queue.length) { toast('队列是空的'); return; }
  state.pending = null;
  next();
});

$('btnReplay').addEventListener('click', () => {
  if (!state.cur) { toast('还没在放歌'); return; }
  loadStream(0);
});

$('btnTrack').addEventListener('click', () => {
  if (state.cur && String(state.cur.tid).startsWith('qq:')) {
    toast('QQ 音乐只有单轨，没有伴唱');
    return;
  }
  state.track = state.track === 1 ? 0 : 1;
  const label = state.track === 1 ? '伴唱' : '原唱';
  $('btnTrack').textContent = label;
  $('btnTrack').classList.toggle('on', state.track === 0);
  toast('已切换到' + label);
  if (state.cur) {
    const pos = state.base + (video.currentTime || 0);
    loadStream(pos);
  }
});

$('bar').addEventListener('click', (e) => {
  if (!state.duration) return;
  const r = e.currentTarget.getBoundingClientRect();
  seekTo(((e.clientX - r.left) / r.width) * state.duration);
});

$('vol').addEventListener('input', (e) => {
  video.volume = e.target.value / 100;
  video.muted = false;
  state.muted = false;
  $('btnMute').textContent = video.volume === 0 ? '🔇' : '🔊';
});

$('btnMute').addEventListener('click', () => {
  video.muted = !video.muted;
  $('btnMute').textContent = video.muted ? '🔇' : '🔊';
});

$('btnFull').addEventListener('click', () => toggleFull());
$('screen').addEventListener('dblclick', () => toggleFull());

function toggleFull() {
  document.body.classList.toggle('fs');
  if (document.body.classList.contains('fs')) {
    document.documentElement.requestFullscreen?.().catch(() => {});
  } else {
    document.exitFullscreen?.().catch(() => {});
  }
}
document.addEventListener('fullscreenchange', () => {
  document.body.classList.toggle('fs', !!document.fullscreenElement);
});

/* 全屏空闲 3 秒隐藏鼠标（KTV 观感） */
let idleTimer;
function wakeCursor() {
  document.body.classList.remove('nocursor');
  clearTimeout(idleTimer);
  idleTimer = setTimeout(() => {
    if (document.body.classList.contains('fs')) document.body.classList.add('nocursor');
  }, 3000);
}
['mousemove', 'mousedown', 'keydown', 'touchstart'].forEach((ev) => document.addEventListener(ev, wakeCursor, { passive: true }));
wakeCursor();

/* ───────── 麦克风跟唱（K歌联动） ───────── */
const mic = { on: false, stream: null, ctx: null, gain: null, src: null };

async function toggleMic() {
  if (mic.on) {
    mic.stream?.getTracks().forEach((t) => t.stop());
    try { mic.ctx?.close(); } catch (e) {}
    mic.on = false;
    $('btnMic').classList.remove('on');
    $('micVol').classList.remove('on');
    toast('麦克风已关闭');
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    });
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = ctx.createMediaStreamSource(stream);
    const gain = ctx.createGain();
    gain.gain.value = ($('micVol').value || 70) / 100;
    src.connect(gain).connect(ctx.destination);
    Object.assign(mic, { on: true, stream, ctx, gain, src });
    $('btnMic').classList.add('on');
    $('micVol').classList.add('on');
    toast('麦克风已接入 · 戴耳机或用外接音箱，别对着同一只喇叭唱');
  } catch (e) {
    toast('拿不到麦克风：' + (e.message || '检查系统麦克风权限'));
  }
}

if ($('btnMic')) {
  $('btnMic').addEventListener('click', toggleMic);
  $('micVol').addEventListener('input', (e) => {
    if (mic.gain) mic.gain.gain.value = e.target.value / 100;
  });
}

/* ───────── 搜索 ───────── */
let searchTimer;
$('q').addEventListener('input', (e) => {
  const v = e.target.value.trim();
  document.querySelector('.search').classList.toggle('has', !!v);
  clearTimeout(searchTimer);
  if (!v) { switchTab('hot'); return; }
  const parentTab = state.tab;
  searchTimer = setTimeout(() => {
    navPush(() => switchTab(parentTab, true, true));   // 搜完能退回搜索前的页
    doSearch(v);
  }, 260);
});

$('qClear').addEventListener('click', () => {
  $('q').value = '';
  document.querySelector('.search').classList.remove('has');
  switchTab('hot');
  $('q').focus();
});

async function doSearch(q) {
  const seq = state.seq;
  $('panelTitle').textContent = `搜索「${q}」`;
  $('panelHint').textContent = '';
  const data = await api('/api/search', { q, lang: state.lang, limit: 80 });
  if (seq !== state.seq) return;
  renderSongs(data.songs || [], '没有搜到，换个关键词试试');
  $('panelHint').textContent = `${(data.songs || []).length} 首`;
}

/* ───────── 返回上一级（v2.5）───────── */
const nav = { stack: [] };                        // 每一层存一份「怎么把上一级重新画出来」

function navPush(render) {
  if (nav.stack.length > 8) nav.stack.shift();
  nav.stack.push(render);
  navUpdate();
}
function navClear() { nav.stack.length = 0; navUpdate(); }
function navUpdate() {
  const b = $('panelBack');
  if (!b) return;
  const deep = nav.stack.length > 0;
  b.classList.toggle('deep', deep);
  b.title = deep ? '返回上一级' : '收起列表';
}
function navBack() {
  const render = nav.stack.pop();
  navUpdate();
  if (!render) { $('drawer').classList.remove('on'); return; }   // 已在最外层：收起列表
  render();
}

/* ───────── 标签页 ───────── */
function openDrawer() { $('drawer').classList.add('on'); }

/* v2.11 已点队列的搜索过滤：静态 input，不随列表重绘，输入时不掉焦点 */
$('qFilterInput').addEventListener('input', () => {
  state.qFilter = $('qFilterInput').value;
  if (state.tab === 'queue') renderQueue();
});
$('qFilterInput').addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { $('qFilterInput').value = ''; state.qFilter = ''; renderQueue(); }
});
$('qFilterClear').addEventListener('click', () => {
  $('qFilterInput').value = '';
  state.qFilter = '';
  if (state.tab === 'queue') renderQueue();
  $('qFilterInput').focus();
});

function switchTab(tab, showDrawer = true, keepNav = false) {
  if (!keepNav) navClear();                       // 点底部/右侧入口 = 回到第一级
  state.tab = tab;
  state.seq = (state.seq || 0) + 1;      // 并发保护：切页后丢弃旧请求的结果
  document.querySelectorAll('.tabbtn').forEach((b) => b.classList.toggle('on', b.dataset.tab === tab));
  $('panelFoot').innerHTML = '';
  $('tuneBox').classList.remove('on');
  $('drawer').classList.toggle('on', showDrawer);
  $('qFilter').hidden = tab !== 'queue';        // 搜索框只在「已点队列」出现
  if (tab === 'hot') loadHot();
  if (tab === 'name') renderNameTab();
  if (tab === 'lang') renderLangs();
  if (tab === 'online') renderOnline();
  if (tab === 'singer') loadSingers();
  if (tab === 'queue') renderQueue();
  if (tab === 'recent') renderRecent();
  if (tab === 'fav') renderFav();
}

document.querySelectorAll('.tabbtn').forEach((b) => {
  b.addEventListener('click', () => {
    if (b.dataset.tab === 'name') { $('q').focus(); }
    $('q').value = '';
    document.querySelector('.search').classList.remove('has');
    switchTab(b.dataset.tab);
  });
});

/* 歌名：按字母点歌（等同于拼音首字母检索） */
function renderNameTab() {
  $('panelTitle').textContent = '歌名点歌';
  $('panelHint').textContent = '点字母，或用顶部搜索';
  const AZ = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('');
  $('list').innerHTML = `<div class="chips">${AZ.map((c) => `<button data-az="${c}">${c}</button>`).join('')}</div>
    <div class="empty">按歌名的拼音首字母选，或直接搜歌名 / 歌手</div>`;
  $('list').querySelectorAll('[data-az]').forEach((b) => {
    b.addEventListener('click', () => {
      $('list').querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b));
      $('q').value = b.dataset.az.toLowerCase();
      navPush(() => switchTab('name', true, true));
      doSearch($('q').value);
    });
  });
}

async function loadHot() {
  const seq = state.seq;
  $('panelTitle').textContent = '热门点唱';
  $('panelHint').textContent = '按热度排序';
  $('list').innerHTML = '<div class="empty">加载中…</div>';
  const data = await api('/api/hot', { limit: 60, lang: state.lang });
  if (seq !== state.seq) return;
  renderSongs(data.songs || []);
  $('panelHint').textContent = state.lang ? state.lang : '按热度排序';
}

const LANGS = ['全部', '国语', '粤语', '闽南语', '英语', '日语', '韩语', '其它'];

function langChipsHtml() {
  return `<div class="chips">${LANGS.map((l) => {
    const v = l === '全部' ? '' : l;
    const on = (state.lang || '') === v ? 'on' : '';
    return `<button data-lang="${v}" class="${on}">${l}</button>`;
  }).join('')}</div>`;
}

function bindChips() {
  $('list').querySelectorAll('.chips button').forEach((b) => {
    b.addEventListener('click', () => {
      state.lang = b.dataset.lang;
      $('list').querySelectorAll('.chips button').forEach((x) => x.classList.toggle('on', x === b));
      if (state.lang) { navPush(() => { state.lang = ''; renderLangs(); }); loadLangList(); }
      else {
        $('list').querySelectorAll('.row, .empty').forEach((n) => n.remove());
        $('list').insertAdjacentHTML('beforeend', '<div class="empty">加载中…</div>');
        loadPlaylists();
      }
    });
  });
}

async function renderLangs() {
  $('panelTitle').textContent = '分类歌单';
  $('panelHint').textContent = '';
  $('list').innerHTML = langChipsHtml() + '<div class="empty">加载中…</div>';
  bindChips();
  if (state.lang) await loadLangList();
  else await loadPlaylists();
}

async function loadPlaylists() {
  const seq = state.seq;
  $('panelTitle').textContent = '分类歌单';
  $('panelHint').textContent = '';
  const data = await api('/api/lists', { limit: 40 });
  if (seq !== state.seq) return;
  const items = data.lists || [];
  $('list').querySelectorAll('.row, .empty').forEach((n) => n.remove());
  const box = document.createElement('div');
  box.innerHTML = items.map((p) => `
    <div class="row" data-pid="${esc(p.id)}">
      <div class="idx">♪</div>
      <div class="n"><div class="nm">${esc(p.name)}</div><div class="sg">${p.count} 首</div></div>
      <button class="add">›</button>
    </div>`).join('') || '<div class="empty">暂无歌单</div>';
  $('list').appendChild(box);
  box.querySelectorAll('.row').forEach((row) => {
    row.addEventListener('click', async () => {
      const s2 = state.seq;
      navPush(() => { state.lang = ''; renderLangs(); });
      $('list').querySelectorAll('.row, .empty').forEach((n) => n.remove());
      $('list').insertAdjacentHTML('beforeend', '<div class="empty">加载中…</div>');
      const d = await api('/api/list', { id: row.dataset.pid, limit: 300 });
      if (s2 !== state.seq) return;
      $('panelTitle').textContent = row.querySelector('.nm').textContent;
      $('list').querySelectorAll('.empty').forEach((n) => n.remove());
      renderSongs(d.songs || []);
      $('panelHint').textContent = `${(d.songs || []).length} 首`;
    });
  });
  $('panelHint').textContent = `${items.length} 个歌单`;
}

async function loadLangList() {
  const seq = state.seq;
  $('panelTitle').textContent = (state.lang || '全部') + ' · 热门';
  $('list').querySelectorAll('.row, .empty').forEach((n) => n.remove());
  $('list').insertAdjacentHTML('beforeend', '<div class="empty">加载中…</div>');
  const data = await api('/api/hot', { limit: 100, lang: state.lang });
  if (seq !== state.seq) return;
  $('list').querySelectorAll('.empty').forEach((n) => n.remove());
  const box = document.createElement('div');
  box.innerHTML = (data.songs || []).map((s, i) => `
    <div class="row" data-tid="${s.tid}" data-name="${esc(s.name)}" data-singer="${esc(s.singer)}">
      <div class="idx">${i + 1}</div>
      <div class="n"><div class="nm">${esc(s.name)}</div><div class="sg">${esc(s.singer || '')}</div></div>
      <button class="add">+</button>
    </div>`).join('') || '<div class="empty">该语种暂无曲目</div>';
  $('list').appendChild(box);
  box.querySelectorAll('.row').forEach((row) => row.addEventListener('click', () => addToQueue({
    tid: row.dataset.tid, name: row.dataset.name, singer: row.dataset.singer,
  })));
  $('panelHint').textContent = `${(data.songs || []).length} 首`;
}

/* ───────── 网络歌单（网易云公开榜单） ───────── */
async function renderOnline() {
  const seq = state.seq;
  $('panelTitle').textContent = '网络歌单';
  $('panelHint').textContent = '实时榜单 · 需联网';
  $('list').innerHTML = `
    <div class="chips" id="olChips"><div class="empty" style="padding:6px 2px">加载中…</div></div>
    <div class="olbox"><input id="olId" placeholder="粘贴网易云歌单 ID / 链接" spellcheck="false"><button id="olGo">拉取</button></div>
    <div class="dlbar"><button id="olDl" class="ghost">⬇ 已下载到本地（${state.dl.size}）</button></div>
    <div class="empty">选一个榜单，或粘贴歌单 ID；点 ⤓ 可把歌存到本地</div>`;
  $('olDl').addEventListener('click', () => { navPush(() => renderOnline()); openDownloads(); });
  const data = await api('/api/online_lists');
  if (seq !== state.seq) return;
  const chips = $('olChips');
  chips.innerHTML = (data.lists || []).map((l) =>
    `<button data-pid="${esc(l.id)}">${esc(l.name)}</button>`).join('');
  chips.querySelectorAll('button').forEach((b) => b.addEventListener('click', () => {
    navPush(() => renderOnline());
    openOnline(b.dataset.pid);
  }));
  $('olGo').addEventListener('click', () => {
    const v = ($('olId').value || '').trim();
    const m = v.match(/(\d{4,})/);
    if (!m) { toast('粘贴歌单 ID 或链接'); return; }
    navPush(() => renderOnline());
    openOnline(m[1]);
  });
  $('olId').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('olGo').click(); });
  if (state.autoOnline) {
    const pid = state.autoOnline;
    state.autoOnline = null;
    navPush(() => renderOnline());
    openOnline(pid);
  }
}

async function openOnline(pid) {
  const seq = state.seq;
  $('panelTitle').textContent = '正在拉取…';
  $('panelHint').textContent = '';
  $('list').querySelectorAll('.row, .empty, .chips, .olbox').forEach((n) => n.style.display = 'none');
  $('list').insertAdjacentHTML('beforeend', '<div class="empty">正在从网易云拉取歌单…</div>');
  let d;
  try {
    d = await api('/api/online', { id: pid, limit: 200 });
  } catch (e) {
    d = { ok: false, error: '网络不可用' };
  }
  if (seq !== state.seq) return;
  $('list').innerHTML = '';
  if (!d.ok) {
    $('panelTitle').textContent = '网络歌单';
    $('list').innerHTML = `<div class="empty">${esc(d.error || '拉取失败')}</div>`;
    return;
  }
  $('panelTitle').textContent = d.name || '网络歌单';
  $('panelHint').textContent = `可点 ${d.hit}/${d.songs.length} 首`;
  $('list').innerHTML = d.songs.map((s, i) => `
    <div class="row ${s.matched ? '' : 'off'}" ${s.matched ? `data-tid="${s.tid}" data-name="${esc(s.name)}" data-singer="${esc(s.singer)}"` : ''}>
      <div class="idx">${i + 1}</div>
      <div class="n">
        <div class="nm">${esc(s.online_name)}</div>
        <div class="sg">${esc(s.online_singer || '')}${s.match === 'same-name' ? ' · 同名版本' : ''}${s.matched ? '' : ' · 曲库暂无'}</div>
      </div>
      ${s.matched ? `<button class="dl ${state.dl.has(String(s.tid)) ? 'done' : ''}" title="${state.dl.has(String(s.tid)) ? '已在本地' : '下载到本地'}">${state.dl.has(String(s.tid)) ? '✓' : '⤓'}</button>` : ''}
      ${s.matched ? '<button class="add">+</button>' : ''}
    </div>`).join('') || '<div class="empty">歌单是空的</div>';
  $('list').querySelectorAll('.row[data-tid]').forEach((row) => row.addEventListener('click', () => addToQueue({
    tid: row.dataset.tid, name: row.dataset.name, singer: row.dataset.singer,
  })));
  $('list').querySelectorAll('.row[data-tid] .dl').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      startDownload(btn.closest('.row').dataset.tid, btn);
    });
  });
  // 批量下载本歌单可点歌曲
  const matched = d.songs.filter((s) => s.matched && !state.dl.has(String(s.tid)));
  $('panelFoot').innerHTML = '';
  if (matched.length) {
    const b = document.createElement('button');
    b.className = 'tp';
    b.textContent = `⬇ 本歌单可以唱的都下到本地（${matched.length} 首）`;
    b.addEventListener('click', async () => {
      b.disabled = true;
      toast(`开始批量下载 ${matched.length} 首，可以边唱边下`);
      for (const s of matched) {
        await downloadWait(s.tid);
      }
      b.disabled = false;
      b.textContent = '✓ 本歌单已下载完成';
      toast('本歌单下载完成');
      if (state.dl.size) openOnline(pid);
    });
    $('panelFoot').appendChild(b);
  }
}

/* ───────── 网络歌单：下载到本地 ───────── */
async function loadDownloads() {
  try {
    const d = await api('/api/downloads');
    state.dl = new Set((d.songs || []).map((s) => String(s.tid)));
  } catch (e) {}
  return state.dl;
}

async function downloadWait(tid) {
  const r = await api('/api/download', { tid });
  if (!r.ok || r.state === 'error') { toast(`下载失败：${r.error || '取歌源不可用'}`); return false; }
  if (r.state === 'done') { state.dl.add(String(tid)); return true; }
  for (let i = 0; i < 900; i++) {
    await new Promise((res) => setTimeout(res, 800));
    let st;
    try { st = await api('/api/download_state', { tid }); } catch (e) { continue; }
    if (st.state === 'done') { state.dl.add(String(tid)); return true; }
    if (st.state === 'error') { toast(`下载失败：${st.error || '源端中断'}`); return false; }
  }
  return false;
}

async function startDownload(tid, btn) {
  if (state.dl.has(String(tid))) { toast('这首已经下载到本地了'); return; }
  if (btn) { btn.classList.add('busy'); btn.textContent = '…'; }
  const ok = await downloadWait(tid);
  if (btn) {
    btn.classList.remove('busy');
    btn.classList.toggle('done', ok);
    btn.textContent = ok ? '✓' : '⤓';
    btn.title = ok ? '已在本地' : '下载到本地';
  }
  const song = state.cur;
  toast(ok ? '已存到本地 data\\downloads，以后断网也能唱' : '下载没成功，换一首或稍后再试');
  if (ok && song) loadDownloads();
}

async function openDownloads() {
  state.seq = (state.seq || 0) + 1;
  $('panelTitle').textContent = '已下载到本地';
  $('panelHint').textContent = '断网也能唱';
  $('list').innerHTML = '<div class="empty">读取中…</div>';
  const d = await api('/api/downloads');
  const songs = d.songs || [];
  state.dl = new Set(songs.map((s) => String(s.tid)));
  if (!songs.length) {
    $('list').innerHTML = '<div class="empty">还没有下载的歌，去「网络」页把歌单下下来</div>';
    return;
  }
  const mb = (n) => (n / 1048576).toFixed(1) + ' MB';
  $('list').innerHTML = songs.map((s, i) => `
    <div class="row" data-tid="${s.tid}" data-name="${esc(s.name)}" data-singer="${esc(s.singer || '')}">
      <div class="idx">${i + 1}</div>
      <div class="n"><div class="nm">${esc(s.name)}</div>
        <div class="sg">${esc(s.singer || '未知歌手')} · ${mb(s.size)}</div></div>
      <div class="lg">本地</div>
      <button class="add">+</button>
    </div>`).join('');
  $('list').querySelectorAll('.row').forEach((row) => row.addEventListener('click', () => addToQueue({
    tid: row.dataset.tid, name: row.dataset.name, singer: row.dataset.singer,
  })));
  $('panelHint').textContent = `${songs.length} 首 · ${mb(songs.reduce((a, b) => a + b.size, 0))}`;
}

async function loadSingers() {
  const seq = state.seq;
  $('panelTitle').textContent = '歌手';
  $('panelHint').textContent = '歌曲数量最多的歌手';
  $('list').innerHTML = '<div class="empty">加载中…</div>';
  const data = await api('/api/singer');
  if (seq !== state.seq) return;
  const items = data.singers || [];
  $('list').innerHTML = items.map((s) => `
    <div class="row" data-name="${esc(s.name)}">
      <div class="idx">♪</div>
      <div class="n"><div class="nm">${esc(s.name)}</div><div class="sg">${s.count} 首</div></div>
      <button class="add">›</button>
    </div>`).join('');
  $('list').querySelectorAll('.row').forEach((row) => {
    row.addEventListener('click', async () => {
      const name = row.dataset.name;
      navPush(() => loadSingers());
      $('panelTitle').textContent = name;
      $('list').innerHTML = '<div class="empty">加载中…</div>';
      const d = await api('/api/singer', { name });
      renderSongs(d.songs || []);
      $('panelHint').textContent = `${(d.songs || []).length} 首`;
    });
  });
}

/* ───────── 键盘 ───────── */
document.addEventListener('keydown', (e) => {
  if (e.target.tagName === 'INPUT') return;
  if (e.key === 'Escape') {                       // Esc = 返回上一级
    if ($('modal').classList.contains('on')) { $('modal').classList.remove('on'); return; }
    if ($('drawer').classList.contains('on')) { navBack(); return; }
    if ($('tuneBox').classList.contains('on')) { $('tuneBox').classList.remove('on'); return; }
    if (typeof score !== 'undefined' && score.on) scoreStop();
    return;
  }
  if (e.code === 'Space') { e.preventDefault(); $('btnPlay').click(); }
  if (e.code === 'ArrowRight' && state.cur) seekTo(state.base + video.currentTime + 10);
  if (e.code === 'ArrowLeft' && state.cur) seekTo(state.base + video.currentTime - 10);
  if (e.code === 'KeyN') $('btnNext').click();
});

/* ───────── 启动 ───────── */
$('btnTrack').textContent = '伴唱';
$('btnTrack').classList.remove('on');

/* 右侧海报位：显示当前歌曲 */
function updatePoster(song) {
  if (!song) return;
  $('posterTitle').textContent = song.name || '';
  $('posterSub').textContent = song.singer || '麦动 KTV';
}

/* 海报位「有人在唱」状态：控制音乐符跳不跳（暂停/停播就停，悬停时另由 CSS 唤起） */
function setPosterPlaying(on) {
  const p = $('poster');
  if (p) p.classList.toggle('playing', !!on);
}

/* ===== v2.4 卡片内「音符弹跳」：播放时音符在 3 张大卡 + 4 个底块的边框里弹跳，撞边即回弹；
   越接近歌曲结束，音符整体越透明直至完全消失（最后 18 秒渐隐，开头 1.4 秒淡入） ===== */
const bounce = { ready:false, on:false, raf:0, last:0, items:[] };
const BN_GLYPH = ['♪', '♫', '♬', '♩'];
const BN_FADE_IN = 1.4, BN_FADE_OUT = 18;

function bounceInit() {
  if (bounce.ready) return;
  if (window.matchMedia && matchMedia('(prefers-reduced-motion:reduce)').matches) return;
  const hosts = [...document.querySelectorAll('.tile,.btile')];
  hosts.forEach((host, hi) => {
    const box = document.createElement('div');
    box.className = 'bnotes';
    const n = host.classList.contains('tile') ? 5 : 4;
    for (let i = 0; i < n; i++) {
      const s = document.createElement('span');
      s.textContent = BN_GLYPH[(i + hi) % BN_GLYPH.length];
      box.appendChild(s);
      bounce.items.push({
        host, el: s,
        x: 0, y: 0, placed: false,
        vx: (Math.random() < .5 ? -1 : 1) * (30 + Math.random() * 40),
        vy: (Math.random() < .5 ? -1 : 1) * (26 + Math.random() * 34),
        sz: 2.2 + Math.random() * 1.3,
        rot: Math.random() * 22 - 11,
        spin: (Math.random() < .5 ? -1 : 1) * (9 + Math.random() * 13)
      });
      s.style.fontSize = (2.2 + Math.random() * 1.3) + 'vh';
    }
    host.appendChild(box);
  });
  bounce.ready = true;
}

/* 刚开始淡入 + 结尾前渐隐，返回 0~1 */
function bounceFade() {
  const d = video.duration, c = video.currentTime;
  if (!isFinite(d) || d <= 0) return 1;
  const fin = Math.max(0, Math.min(1, c / BN_FADE_IN));
  const fout = Math.max(0, Math.min(1, (d - c) / BN_FADE_OUT));
  return Math.min(fin, fout);
}

function bounceStep(t) {
  const dt = Math.min(.05, (t - (bounce.last || t)) / 1000);
  bounce.last = t;
  const op = bounceFade();
  bounce.items.forEach(o => {
    const W = o.host.clientWidth, H = o.host.clientHeight;
    if (!W || !H) return;
    const ew = o.el.offsetWidth || 20, eh = o.el.offsetHeight || 20;
    if (!o.placed) {                       // 首次随机撒点
      o.x = Math.random() * Math.max(1, W - ew);
      o.y = Math.random() * Math.max(1, H - eh);
      o.placed = true;
    }
    o.x += o.vx * dt;
    o.y += o.vy * dt;
    if (o.x <= 0) { o.x = 0; o.vx = Math.abs(o.vx); }                       // 撞左边框回弹
    if (o.x + ew >= W) { o.x = W - ew; o.vx = -Math.abs(o.vx); }             // 撞右边框回弹
    if (o.y <= 0) { o.y = 0; o.vy = Math.abs(o.vy); }                        // 撞上边框回弹
    if (o.y + eh >= H) { o.y = H - eh; o.vy = -Math.abs(o.vy); }             // 撞下边框回弹
    o.rot += o.spin * dt * .5;
    o.el.style.transform = 'translate3d(' + o.x.toFixed(1) + 'px,' + o.y.toFixed(1) + 'px,0) rotate(' + o.rot.toFixed(1) + 'deg)';
  });
  document.querySelectorAll('.bnotes').forEach(b => { b.style.opacity = op.toFixed(3); });
  const pn = $('pnotes');                                  // 海报位的音符也随歌尾一起淡掉
  if (pn) pn.style.opacity = op.toFixed(3);
}

function bounceLoop(t) {
  if (!bounce.on) return;
  bounceStep(t);
  bounce.raf = requestAnimationFrame(bounceLoop);
}

function bounceStart() {
  bounceInit();
  if (!bounce.ready) return;
  if (bounce.on) return;
  bounce.on = true;
  bounce.last = 0;
  document.querySelectorAll('.bnotes').forEach(b => b.classList.add('on'));
  bounce.raf = requestAnimationFrame(bounceLoop);
}

function bounceStop() {
  bounce.on = false;
  if (bounce.raf) cancelAnimationFrame(bounce.raf);
  bounce.raf = 0;
  document.querySelectorAll('.bnotes').forEach(b => {
    b.classList.remove('on');
    b.style.opacity = '0';
  });
}
/* 播放状态统一一处驱动海报位动效 + 卡片内音符弹跳 */
function setMusicFx(on) {
  setPosterPlaying(on);
  if (on) bounceStart(); else bounceStop();
}

/* 顶栏 / 底栏新增按钮 */
$('panelBack')?.addEventListener('click', navBack);
$('drawerClose').addEventListener('click', () => { navClear(); $('drawer').classList.remove('on'); });
$('tuneBack')?.addEventListener('click', () => $('tuneBox').classList.remove('on'));
$('modalBack')?.addEventListener('click', () => $('modal').classList.remove('on'));
$('scoreBack')?.addEventListener('click', () => { scoreStop(); toast('评分已关闭'); });

$('btnTune').addEventListener('click', () => $('tuneBox').classList.toggle('on'));

$('btnGuess').addEventListener('click', async () => {
  const d = await api('/api/hot', { limit: 60, lang: state.lang });
  const arr = d.songs || [];
  if (!arr.length) { toast('没拿到推荐，检查网络'); return; }
  const s = arr[Math.floor(Math.random() * arr.length)];
  addToQueue({ tid: s.tid, name: s.name, singer: s.singer });
  toast(`猜你想唱：${s.name} - ${s.singer || ''}`);
});

let localIP = '';
async function myIP() {
  if (localIP) return localIP;
  try {
    const r = await fetch('/api/lan');
    const d = await r.json();
    localIP = d.ip || '';
  } catch (e) {}
  return localIP || '本机IP';
}

$('btnQr').addEventListener('click', async () => {
  document.querySelector('.modal-in').classList.remove('wide');
  $('modalTitle').textContent = '手机扫码点歌';
  const ip = await myIP();
  const url = `http://${ip}:7788`;
  $('modalBody').innerHTML = '<div class="qrwrap">'
    + `<img id="qrImg" alt="扫码点歌二维码" src="/api/qr?data=${encodeURIComponent(url)}&scale=7">`
    + `<div class="qraddr">手机连同一个 Wi-Fi，扫上面二维码<br>或直接打开 <b>${esc(url)}</b></div>`
    + '</div><div>扫进去就是同一套界面：搜歌、点歌，电脑这边立刻入队。</div>'
    + '<div style="margin-top:8px;color:rgba(255,255,255,.55)">若手机打不开，先在 <b>pc\\config.json</b> 写 <b>{ "lan": true }</b> 重启本程序（要对局域网开放）。</div>';
  $('modal').classList.add('on');
  const img = $('qrImg');
  if (img) {
    img.addEventListener('error', () => {
      img.replaceWith(Object.assign(document.createElement('div'), {
        className: 'empty', textContent: '二维码图片生成失败，请直接输入上面的地址',
      }));
    });
  }
});

$('btnSet').addEventListener('click', () => {
  document.querySelector('.modal-in').classList.remove('wide');
  $('modalTitle').textContent = '设置 / 快捷键';
  $('modalBody').innerHTML = `
    <div>空格 播放/暂停 &nbsp;·&nbsp; N 切歌 &nbsp;·&nbsp; ← → 前后 10 秒</div>
    <div>双击画面 全屏 &nbsp;·&nbsp; Esc 退出全屏 &nbsp;·&nbsp; 全屏 3 秒不动自动隐鼠标</div>
    <div>命令行：<b>麦动KTV.exe --play 7300616</b> 直接点播</div>
    <div>手机点歌：见「扫码点歌」，需在 config.json 开 lan</div>
    <div>原唱/伴唱：顶栏「伴唱」实时切音轨，不用重新加载</div>`;
  $('modal').classList.add('on');
});

/* ───────── v2.8 QQ 音乐（扫码登录后用自己的账号权限取源） ───────── */
let qqTimer = null;
let qqKey = null;

function qqStopPoll() {
  qqKey = null;
  if (qqTimer) { clearTimeout(qqTimer); qqTimer = null; }
}

function qqRenderState(login, uin, key) {
  const st = $('qqState');
  if (!st) return;
  st.innerHTML = login
    ? '<b>已登录</b> QQ 音乐' + (uin && uin !== '0' ? `（uin ${esc(uin)}）` : '')
      + (key ? ' · <b style="color:#86efac">会员权限已解锁</b>' : '')
      + ' · 搜歌后点 ＋ 入队' + (key ? '' : '，免费曲可直接播')
    : '<b>未登录</b> · 用手机 QQ 扫左侧二维码（不登录也能点免费曲，登录后权限更全）';
}

async function qqSearch() {
  const w = ($('qqWord').value || '').trim();
  if (!w) { toast('先输入歌名或歌手'); return; }
  const box = $('qqList');
  box.innerHTML = '<div class="empty">搜索中…</div>';
  const d = await api('/api/qq/search', { w });
  const arr = d.songs || [];
  if (!arr.length) {
    box.innerHTML = '<div class="empty">没搜到，换个关键词<br>（QQ 音乐这里是 10 条联想结果）</div>';
    return;
  }
  box.innerHTML = arr.map((s, i) => `
    <div class="row" data-i="${i}">
      <div class="idx">${i + 1}</div>
      <div class="n"><div class="nm">${esc(s.name)}</div><div class="sg">${esc(s.singer || '')}</div></div>
      <button class="add" title="点歌">＋</button>
    </div>`).join('');
  box.querySelectorAll('.row').forEach((row) => {
    row.querySelector('.add').addEventListener('click', (e) => {
      e.stopPropagation();
      const s = arr[+row.dataset.i];
      addToQueue({ tid: s.tid, name: s.name, singer: s.singer, qq: true });
      toast(`已点（QQ音乐）：${s.name}`);
    });
  });
}

/* v2.11 把账号「我喜欢」整个同步进已点队列（按 tid 去重，不重复添加） */
async function qqSyncLiked(silent) {
  const btn = $('qqSync');
  if (btn) { btn.disabled = true; btn.textContent = '同步中…'; }
  let d;
  try { d = await api('/api/qq/liked', { limit: 0 }); } catch (e) { d = { ok: false, error: '本地服务无响应' }; }
  if (btn) { btn.disabled = false; btn.textContent = '同步我喜欢'; }
  if (!d.ok) { if (!silent) toast(d.error || '同步「我喜欢」失败'); return; }
  const have = new Set(state.queue.map((s) => s.tid));
  const payMap = {};
  (d.songs || []).forEach((s) => { payMap[s.tid] = !!s.pay; });
  let added = 0;
  (d.songs || []).forEach((s) => {
    if (have.has(s.tid)) return;
    have.add(s.tid);
    state.queue.push({ tid: s.tid, name: s.name, singer: s.singer, qq: true, pay: !!s.pay });
    added += 1;
  });
  state.queue.forEach((s) => {                 // 解锁会员曲后，队列里旧条目的 pay 标记跟着刷新
    if (s.tid in payMap) s.pay = payMap[s.tid];
  });
  updateCount();
  if (state.tab === 'queue') renderQueue();
  const total = d.total || 0;
  const acc = d.account_total || total;
  const ok = d.playable || 0;
  const tail = ok < total ? `，其中 ${ok} 首当前能直接播` : '';
  const miss = acc > total ? `（账号共 ${acc} 首，${acc - total} 首已下架取不到）` : '';
  toast(added
    ? `已同步「我喜欢」：新增 ${added} 首（共 ${total} 首${tail}）${miss}`
    : `「我喜欢」已在队列里了（共 ${total} 首${tail}）${miss}`);
  if (!state.cur && added) {
    const idx = state.queue.findIndex((s) => !s.pay);   // 从能播的那首开始唱，其余留在队列
    if (idx >= 0) {
      const [x] = state.queue.splice(idx, 1);
      updateCount();
      if (state.tab === 'queue') renderQueue();
      play(x);
    }
  }
}

/* v2.11：网页版登录解锁会员曲（拿 qm_keyst），窗口由 exe 侧打开，这里只发指令并等回填 */
async function qqUnlock() {
  const btn = $('qqUnlock');
  if (btn) { btn.disabled = true; btn.textContent = '等待登录…'; }
  const d = await api('/api/qq/weblogin');
  if (!d.ok) {
    if (btn) { btn.disabled = false; btn.textContent = '解锁会员曲'; }
    toast(d.error || '网页登录窗口打开失败');
    return;
  }
  toast('已弹出 y.qq.com 登录窗口，登录后自动回填');
  let t0 = Date.now();
  const tick = async () => {
    if (Date.now() - t0 > 210000) {
      if (btn) { btn.disabled = false; btn.textContent = '解锁会员曲'; }
      return;
    }
    const me = await api('/api/qq/me');
    if (me.key) { qqRefreshKey(true); return; }
    setTimeout(tick, 3000);
  };
  setTimeout(tick, 4000);
}

async function qqRefreshKey(ok) {
  const btn = $('qqUnlock');
  if (btn) { btn.disabled = false; btn.textContent = '解锁会员曲'; }
  const me = await api('/api/qq/me');
  qqRenderState(me.login, me.uin, me.key);
  if (ok) {
    toast('会员曲权限已解锁，正在刷新「我喜欢」');
    state.qqSynced = false;
    await qqSyncLiked(true);
  }
}

async function qqRefreshQr() {  const img = $('qqQr');
  if (!img) return;
  const d = await api('/api/qq/qr');
  if (!d.ok) { toast(d.error || '二维码获取失败'); return; }
  img.src = d.img;
  qqStopPoll();
  const key = d.key;
  qqKey = key;
  /* 串行轮询：一次响应回来再发下一次。
     不能 setInterval 并发发，否则 6 个长连接占满浏览器同域连接池，
     期间发出的搜索请求会一直排队（表现为“搜索中…”卡死）。 */
  const tick = async () => {
    if (qqKey !== key) return;
    let s;
    try { s = await api('/api/qq/poll', { key }); } catch (e) { s = null; }
    if (qqKey !== key) return;
    if (s && s.status === 'ok') {
      qqStopPoll();
      qqRenderState(true, s.name || '');
      toast('QQ 音乐登录成功' + (s.name ? '：' + s.name : ''));
      $('qqQrWrap')?.classList.add('done');
      state.qqSynced = true;
      qqSyncLiked(true);              // 登录成功 → 自动把「我喜欢」拉进已点队列
      return;
    }
    if (s && s.status === 'expired') {
      qqStopPoll();
      const tip = $('qqScanTip');
      if (tip) tip.textContent = '二维码已过期，点「换一张」重新扫';
      return;
    }
    qqTimer = setTimeout(tick, 1600);
  };
  qqTimer = setTimeout(tick, 1200);
}

async function openQQ() {
  $('modalTitle').textContent = 'QQ 音乐';
  document.querySelector('.modal-in').classList.add('wide');
  $('modalBody').innerHTML = `
    <div class="qqwrap">
      <div class="qqside" id="qqQrWrap">
        <img id="qqQr" class="qqqr" alt="QQ 音乐登录二维码">
        <div class="qqscan" id="qqScanTip">手机 QQ 扫一扫登录</div>
        <button id="qqRefresh" class="tp qqrefresh">换一张</button>
      </div>
      <div class="qqmain">
        <div class="qqstate" id="qqState">检查登录状态…</div>
        <div class="qqsearch">
          <input id="qqWord" placeholder="搜歌名 / 歌手（QQ 音乐联想）" autocomplete="off">
          <button id="qqGo" class="tp">搜索</button>
          <button id="qqSync" class="tp">同步我喜欢</button>
          <button id="qqUnlock" class="tp">解锁会员曲</button>
          <button id="qqOut" class="tp">退出登录</button>
        </div>
        <div class="qqlist" id="qqList"><div class="empty">登录后可点歌；部分歌需要会员，账号没权的会直接提示</div></div>
        <div class="qqtip">扫码登录只拿到 QQ 互联身份（免费曲可播）；点「解锁会员曲」会弹出 y.qq.com 网页登录窗口，登录后自动回填 QQ 音乐密钥，账号的绿钻权限就能用上（实测同一账号可播曲数 3 → 56）。只用自己的账号权限取流，不做破解/绕过付费。QQ 音乐是纯音频（无 MV、无伴唱轨）。</div>
      </div>
    </div>`;
  $('modal').classList.add('on');

  const me = await api('/api/qq/me');
  qqRenderState(me.login, me.uin, me.key);
  if (me.login && !state.qqSynced) {      // 已经登录过：进面板时补一次「我喜欢」
    state.qqSynced = true;
    qqSyncLiked(true);
  }
  await qqRefreshQr();

  $('qqRefresh').addEventListener('click', qqRefreshQr);
  $('qqGo').addEventListener('click', qqSearch);
  $('qqSync').addEventListener('click', () => qqSyncLiked(false));
  $('qqUnlock').addEventListener('click', qqUnlock);
  $('qqWord').addEventListener('keydown', (e) => { if (e.key === 'Enter') qqSearch(); });
  $('qqOut').addEventListener('click', async () => {
    await api('/api/qq/logout');
    state.qqSynced = false;
    qqRenderState(false, '');
    toast('已退出 QQ 音乐');
  });
}

$('btnQQ').addEventListener('click', openQQ);

$('modalClose').addEventListener('click', () => {
  qqStopPoll();
  document.querySelector('.modal-in').classList.remove('wide');
  $('modal').classList.remove('on');
});
$('modal').addEventListener('click', (e) => {
  if (e.target.id !== 'modal') return;
  qqStopPoll();
  document.querySelector('.modal-in').classList.remove('wide');
  $('modal').classList.remove('on');
});

$('btnExit').addEventListener('click', () => {
  if (state.cur) { video.pause(); }
  window.close();
  setTimeout(() => toast('直接关窗口即可退出'), 400);
});

switchTab('hot', false);
loadDownloads();       // 先记下本地已下载的歌，网络歌单里好标 ✓

// 支持 ?tid=<编号>（或 ?play=<编号>）直接点播；?tab=hot|lang|singer|queue 指定页签
(function bootPlay() {
  const p = new URLSearchParams(location.search);
  const online = p.get('online');
  if (online) state.autoOnline = online;
  const tab = p.get('tab') || (online ? 'online' : '');
  if (tab && ['hot', 'name', 'lang', 'online', 'singer', 'queue', 'recent', 'fav'].includes(tab)) switchTab(tab);
  const tid = p.get('tid') || p.get('play');
  if (tid) addToQueue({ tid, name: p.get('name') || tid, singer: p.get('singer') || '' });
})();

/* ═══════════════ v2.2 评分 / 音准线（跟着原唱算音高打分） ═══════════════
   原理：参考音高 = 原唱音轨(track=0)经 /audio 只取音频，走 WebAudio 静音分析；
        你的音高 = 麦克风 analyser；两者都做自相关基频估计。
        偏差 cents = 1200*log2(f你/f原唱)，|cents|<=50 记一次命中。
        每 8 秒一段算命中率→段分，整首按帧数加权→总分，S/A/B/C 分级。
        说明：曲库没有 LRC 歌词时间轴，所以按「段落」而不是逐句打分。 */
const score = {
  on: false,
  ctx: null,
  ref: null, refSrc: null, anRef: null, muteGain: null,
  anMic: null, ownMic: null,
  raf: 0, frame: 0,
  hist: [],                 // {t, ref, me, dev}
  seg: { start: 0, hit: 0, voiced: 0 },
  segs: [],
  refBuf: null, micBuf: null,
  lastDev: null,
  tipMic: false,
};

const SC_SEG_SEC = 8;      // 每段时长
const SC_TOL = 50;         // 命中容差 ±50 cents
const SC_WIN = 12;         // 曲线显示最近 12 秒

function scCtx() {
  if (!score.ctx) score.ctx = new (window.AudioContext || window.webkitAudioContext)();
  if (score.ctx.state === 'suspended') score.ctx.resume().catch(() => {});
  return score.ctx;
}

function scAnalyser(ctx) {
  const an = ctx.createAnalyser();
  an.fftSize = 2048;
  an.smoothingTimeConstant = 0;
  return an;
}

/* 自相关基频（70–1000Hz），返回 Hz 或 null */
function scPitch(an, buf) {
  if (!an) return null;
  if (!buf || buf.length !== an.fftSize) buf = new Float32Array(an.fftSize);
  an.getFloatTimeDomainData(buf);
  return scPitchCore(buf, (score.ctx && score.ctx.sampleRate) || 44100);
}

/* 核心：对一段样本做归一化自相关，估基频（取第一个强峰，避免八度误判） */
function scPitchCore(buf, sr) {
  const N = buf.length;
  let rms = 0;
  for (let i = 0; i < N; i++) rms += buf[i] * buf[i];
  rms = Math.sqrt(rms / N);
  if (rms < 0.006) return null;                 // 静音/没人唱
  const minLag = Math.max(2, Math.floor(sr / 1000));
  const maxLag = Math.min(N - 2, Math.floor(sr / 70));
  const vals = [];
  let maxv = 0;
  for (let lag = minLag; lag <= maxLag; lag += 2) {   // 粗搜，步长 2 省算力
    let s = 0, e1 = 0, e2 = 0;
    for (let i = 0; i < N - lag; i += 2) {
      const a = buf[i], b = buf[i + lag];
      s += a * b; e1 += a * a; e2 += b * b;
    }
    const d = Math.sqrt(e1 * e2);
    const v = d > 0 ? s / d : 0;
    vals.push(v);
    if (v > maxv) maxv = v;
  }
  if (maxv < 0.62) return null;                  // 相关性太低视为噪声
  // 取「第一个达到最大值 88% 的峰」= 基频，防止落到 2T/3T 上变成低八度
  let best = -1;
  for (let k = 0; k < vals.length; k++) {
    if (vals[k] >= maxv * 0.88) {
      best = minLag + k * 2;
      break;
    }
  }
  if (best < 0) return null;
  // ±2 样本精搜 + 抛物线插值，误差压到几 cents
  let fine = best, fv = -1, fb = [];
  for (let lag = best - 2; lag <= best + 2; lag++) {
    if (lag < minLag || lag > maxLag) { fb.push(0); continue; }
    let s = 0, e1 = 0, e2 = 0;
    for (let i = 0; i < N - lag; i++) {
      const a = buf[i], b = buf[i + lag];
      s += a * b; e1 += a * a; e2 += b * b;
    }
    const d = Math.sqrt(e1 * e2);
    const v = d > 0 ? s / d : 0;
    fb.push(v);
    if (v > fv) { fv = v; fine = lag; }
  }
  const i = fine - (best - 2);
  let sub = fine;
  if (i > 0 && i < fb.length - 1) {
    const a = fb[i - 1], b = fb[i], c = fb[i + 1];
    const den = a - 2 * b + c;
    if (den !== 0) {
      const off = 0.5 * (a - c) / den;
      if (Math.abs(off) <= 1) sub = fine + off;
    }
  }
  if (sub <= 0) return null;
  const hz = sr / sub;
  return hz > 20 && hz < 1200 ? hz : null;
}

const scHz = (h) => (h && h > 20 ? 69 + 12 * Math.log2(h / 440) : null);   // MIDI 半音（小数）

async function scoreEnable() {
  scCtx();
  if (!score.ref) {
    const a = document.createElement('audio');
    a.preload = 'auto';
    score.ref = a;
    score.refSrc = score.ctx.createMediaElementSource(a);
    score.anRef = scAnalyser(score.ctx);
    score.refBuf = new Float32Array(score.anRef.fftSize);
    score.muteGain = score.ctx.createGain();
    score.muteGain.gain.value = 0;
    score.refSrc.connect(score.anRef);
    score.anRef.connect(score.muteGain);
    score.muteGain.connect(score.ctx.destination);   // 音量 0，只为让节点走通
  }
  if (!score.anMic) {
    if (mic.on && mic.src) {
      const an = scAnalyser(mic.ctx);
      mic.src.connect(an);
      score.anMic = an;
      score.micBuf = new Float32Array(an.fftSize);
    } else {
      try {
        const st = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
        });
        score.ownMic = st;
        const an = scAnalyser(score.ctx);
        score.ctx.createMediaStreamSource(st).connect(an);   // 不接 destination：不监听不啸叫
        score.anMic = an;
        score.micBuf = new Float32Array(an.fftSize);
      } catch (e) {
        score.anMic = null;
        score.tipMic = true;
        toast('没检测到麦克风，只显示原唱音准线：' + (e.message || e.name || ''));
      }
    }
  }
  scoreReset();
  scoreStartRef();
  score.on = true;
  $('btnScore').classList.add('on');
  $('scoreBox').classList.add('on');
  $('scoreTip').textContent = score.anMic ? '跟着原唱唱，绿点压在白线上就准' : '无麦克风：仅显示原唱音准线';
  scoreLoop();
}

function scoreStartRef() {
  if (!score.on || !score.ref) return;
  if (!state.cur) { score.ref.removeAttribute('src'); return; }
  const ss = state.base + (video.currentTime || 0);
  score.ref.src = `/audio?tid=${state.cur.tid}&track=0&ss=${ss.toFixed(2)}`;
  score.ref.play().catch(() => {});
}

function scoreStop() {
  score.on = false;
  cancelAnimationFrame(score.raf);
  score.raf = 0;
  if (score.ref) { try { score.ref.pause(); } catch (e) {} }
  if (score.ownMic) { score.ownMic.getTracks().forEach((t) => t.stop()); score.ownMic = null; }
  if (score.anMic) { try { score.anMic.disconnect(); } catch (e) {} score.anMic = null; }
  $('btnScore')?.classList.remove('on');
  $('scoreBox')?.classList.remove('on');
}

function scoreReset() {
  score.hist = [];
  score.segs = [];
  score.seg = { start: state.base + (video.currentTime || 0), hit: 0, voiced: 0 };
  score.lastDev = null;
  if ($('scoreNow')) $('scoreNow').textContent = '—';
  if ($('scoreTotal')) $('scoreTotal').textContent = '—';
  if ($('scoreGrade')) { $('scoreGrade').textContent = '—'; $('scoreGrade').className = 'sc-grade'; }
}

function scGradeOf(p) {
  if (p >= 92) return ['S', 'gS'];
  if (p >= 80) return ['A', 'gA'];
  if (p >= 65) return ['B', 'gB'];
  if (p >= 45) return ['C', 'gC'];
  return ['D', 'gC'];
}

function scoreLoop() {
  score.raf = requestAnimationFrame(scoreLoop);
  score.frame++;
  if (score.frame % 4) return;              // ~15Hz 采样，够画也够算
  // 参考轨跟随播放器：暂停就暂停、被自动播放策略拦了就一直重试、跑偏了就对齐
  if (score.ref && state.cur) {
    if (video.paused) {
      if (!score.ref.paused) { try { score.ref.pause(); } catch (e) {} }
    } else {
      if (score.ref.paused) score.ref.play().catch(() => {});
      const drift = score.ref.currentTime - video.currentTime;
      if (Math.abs(drift) > 1.2) { try { score.ref.currentTime = video.currentTime; } catch (e) {} }
    }
  }
  const t = state.base + (video.currentTime || 0);
  const fRef = scPitch(score.anRef, score.refBuf);
  const fMe = scPitch(score.anMic, score.micBuf);
  const mRef = scHz(fRef), mMe = scHz(fMe);
  let dev = (mRef != null && mMe != null) ? Math.round((mMe - mRef) * 100) : null;
  // 差得超过半八度就折回去（男声唱女歌、八度误判都不算跑调）
  if (dev != null && Math.abs(dev) > 600) dev -= 1200 * Math.round(dev / 1200);
  score.lastDev = dev;
  score.hist.push({ t, ref: mRef, me: mMe, dev });
  while (score.hist.length && t - score.hist[0].t > SC_WIN + 4) score.hist.shift();

  if (dev != null) {
    score.seg.voiced++;
    if (Math.abs(dev) <= SC_TOL) score.seg.hit++;
  }
  if (t - score.seg.start >= SC_SEG_SEC && score.seg.voiced > 8) {
    const p = Math.round(100 * score.seg.hit / score.seg.voiced);
    score.segs.push(p);
    score.seg = { start: t, hit: 0, voiced: 0 };
    const all = score.segs;
    const total = Math.round(all.reduce((a, b) => a + b, 0) / all.length);
    const [g, cls] = scGradeOf(total);
    $('scoreTotal').textContent = total + ' 分';
    $('scoreGrade').textContent = g;
    $('scoreGrade').className = 'sc-grade ' + cls;
  }
  // 当前段实时分
  const liveP = score.seg.voiced > 4 ? Math.round(100 * score.seg.hit / score.seg.voiced) : null;
  $('scoreNow').textContent = liveP == null ? '—' : String(liveP);
  scoreDraw(t);
}

function scoreDraw(t) {
  const cv = $('pitchCanvas');
  if (!cv) return;
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.clientHeight;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
  }
  const c = cv.getContext('2d');
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.clearRect(0, 0, w, h);

  const pts = score.hist.filter((p) => p.t >= t - SC_WIN);
  const shows = pts.filter((p) => p.ref != null);
  const mePts = pts.filter((p) => p.me != null);
  const refs = shows.map((p) => p.ref).concat(mePts.map((p) => p.me));
  let mid = 60;
  if (refs.length) {
    refs.sort((a, b) => a - b);
    mid = refs[Math.floor(refs.length / 2)];
  }
  const half = 6;                                        // 上下各 6 个半音
  const y = (m) => h - ((m - (mid - half)) / (2 * half)) * h;
  const x = (tt) => ((tt - (t - SC_WIN)) / SC_WIN) * w;

  // 半音网格
  c.lineWidth = 1;
  for (let k = -half; k <= half; k++) {
    const yy = y(mid + k);
    c.strokeStyle = k === 0 ? 'rgba(255,255,255,.28)' : 'rgba(255,255,255,.07)';
    c.beginPath(); c.moveTo(0, yy); c.lineTo(w, yy); c.stroke();
  }

  // 原唱音高（白线）
  c.lineWidth = 5; c.lineJoin = 'round'; c.strokeStyle = 'rgba(255,255,255,.62)';
  c.beginPath();
  let started = false;
  shows.forEach((p) => {
    if (!started) { c.moveTo(x(p.t), y(p.ref)); started = true; }
    else c.lineTo(x(p.t), y(p.ref));
  });
  c.stroke();

  // 你的音高（青绿）；按偏差染色
  mePts.forEach((p) => {
    const ok = p.dev != null && Math.abs(p.dev) <= SC_TOL;
    c.fillStyle = ok ? 'rgba(74,222,128,.98)' : 'rgba(251,146,60,.95)';
    c.beginPath();
    c.arc(x(p.t), y(p.me), ok ? 3.2 : 2.6, 0, Math.PI * 2);
    c.fill();
  });

  // 最新一个点高亮
  const last = mePts[mePts.length - 1];
  if (last) {
    const ok = last.dev != null && Math.abs(last.dev) <= SC_TOL;
    c.fillStyle = ok ? '#4ade80' : '#fb923c';
    c.shadowColor = c.fillStyle; c.shadowBlur = 14;
    c.beginPath(); c.arc(x(last.t), y(last.me), 5.5, 0, Math.PI * 2); c.fill();
    c.shadowBlur = 0;
  }

  if (!score.anMic) {
    c.fillStyle = 'rgba(255,255,255,.5)';
    c.font = '12px "Microsoft YaHei UI",sans-serif';
    c.fillText('无麦克风：只显示原唱音准线', 10, 18);
  }
}

$('btnScore')?.addEventListener('click', async () => {
  if (score.on) { scoreStop(); toast('评分已关闭'); return; }
  if (!state.cur) { toast('先点一首歌再开评分'); return; }
  await scoreEnable();
  toast('评分已开启 · 跟着原唱唱');
});

/* 便于自检：无麦克风时也能看曲线是否画出来 */
window.__scoreDemo = (n = 120) => {
  const t0 = state.base + (video.currentTime || 0);
  score.hist = [];
  for (let i = 0; i < n; i++) {
    const ref = 60 + 3 * Math.sin(i / 9);
    const me = ref + 0.35 * Math.sin(i / 4) + (Math.random() - 0.5) * 0.4;
    score.hist.push({ t: t0 - (n - i) * 0.1, ref, me, dev: Math.round((me - ref) * 100) });
  }
  $('scoreBox').classList.add('on');
  score.segs = [86, 92, 74];
  $('scoreTotal').textContent = '84 分';
  $('scoreNow').textContent = '88';
  $('scoreGrade').textContent = 'A';
  $('scoreGrade').className = 'sc-grade gA';
  scoreDraw(t0);
  return 'demo ok';
};
