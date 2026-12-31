"""麦动 KTV 电脑版 —— 本地服务端
纯标准库实现：曲库检索(SQLite) + 取歌地址(HTTP 签名) + ffmpeg 实时转封装播放
"""
import base64
import hashlib
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import qqmusic

def _default_base():
    """exe 打包后：数据目录取 exe 所在目录；源码运行：取 server.py 所在目录。"""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


BASE = os.environ.get('MAIDONG_BASE') or _default_base()
WEB = os.environ.get('MAIDONG_WEB') or os.path.join(BASE, 'web')
DB_PATH = os.path.join(BASE, 'data', 'search.db')
FFMPEG = os.path.join(BASE, 'bin', 'ffmpeg.exe')
FFPROBE = os.path.join(BASE, 'bin', 'ffprobe.exe')
PORT = int(os.environ.get('MAIDONG_PORT', '7788') or 7788)
BIND = '127.0.0.1'   # 需要手机局域网连进来时，config.json 里写 {"lan": true}

APP_ID = 'd4eeacc6cec3434fbc8c41608a3056a0'
APP_KEY = '024210cba40d4385a93e6c2d3249bfb5'
SDK_KEY = '19042303a8374f67ae3fe1e25c97936f'
VN = '4.100.5.11121504'
VER = '4'
HOST = 'http://zk.ktv1.top:6677'
RESOLUTION = '720'
VERSION = '2.20'

CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0

# QQ 音乐登录态（扫码一次，cookie 存 data/qq_cookie.json）
qqmusic.init(os.path.join(BASE, 'data', 'qq_cookie.json'))
QQ_COVER_DIR = os.path.join(BASE, 'data', 'qq_cover')


def md5(s):
    return hashlib.md5(s.encode('utf-8')).hexdigest()


def lan_ip():
    """本机在局域网里的 IPv4（用于手机点歌地址）。"""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(('223.5.5.5', 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return '127.0.0.1'


def device_id():
    """设备号 = 本机网卡 MAC 的 12 位十六进制（与 App 端取 MAC 的规则一致）。
    可用同目录 config.json 的 {"device_id": "xxxx"} 覆盖。"""
    cfg = os.path.join(BASE, 'config.json')
    if os.path.isfile(cfg):
        try:
            with open(cfg, 'r', encoding='utf-8') as f:
                v = str(json.load(f).get('device_id') or '').strip().lower()
            if re.fullmatch(r'[0-9a-f]{12,16}', v):
                return v
        except Exception:
            pass
    mac = uuid.getnode()
    if (mac >> 40) % 2 == 0:            # 去掉组播位，保证是正常单播 MAC
        return '%012x' % mac
    return 'ae60e9547958'               # 兜底：App 内置常量设备号


# ─────────────────────────── 取歌地址 ───────────────────────────
# 与 App 原生兜底通道一致的参数：固定 SN，多源并行，成功源自动前置
SN = '2d7bb4a7d7f8'
SOURCES = ['http://zk.ktv1.top:6677', 'http://w345.my', 'http://mm.kk456.top',
           'http://w.w345.my', 'http://desktok.top', 'http://z.w345.my', 'http://b.sktv.top']
NATIVE_VER, NATIVE_VN = '2.0', '4.1.3.03281430'


def _config():
    p = os.path.join(BASE, 'config.json')
    if os.path.isfile(p):
        try:
            with open(p, 'r', encoding='utf-8') as f:
                return json.load(f) or {}
        except Exception:
            return {}
    return {}


def _build_opener():
    """config.json 里写 {"proxy": "http://127.0.0.1:7897"} 就把取址请求走代理：
    歌曲源授权按出口 IP 计，换出口 IP 才能恢复试用（官方 FAQ 的换 IP 办法）。"""
    proxy = str(_config().get('proxy') or '').strip()
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({'http': proxy, 'https': proxy}))
    return urllib.request.build_opener()


_OPEN = _build_opener()


class SongSource:
    """取歌地址。

    v2.7 起改成「并行抢答」：所有源同时问，谁先给出可用地址就用谁；单次请求超时压到
    3.5s，总预算 6s。旧版是串行 7 源 × 12s × 2 轮，一首歌最坏要等几分钟。
    另外地址拿到后立刻做一次 Range 实测，404/空文件（源端 poiso 地址）当场判死，
    不再让前端白等到 45s 的 ffprobe 超时。
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.dev = device_id()
        self.order = list(SOURCES)
        self.tokens = {}     # host -> (token, ts)
        self.urls = {}       # tid -> (url, expire_ts)
        self.lic = {}        # host -> {'end': str, 'ordertype': int, 'ts': float}
        self.last_fail = ''  # 最近一次失败原因（给前端提示用）
        self.opener = _OPEN

    # ── 基础请求 ──
    def _get(self, url, timeout=3.5):
        req = urllib.request.Request(url, headers={
            'Accept': '*/*',
            'User-Agent': 'okhttp/3.12.0',
        })
        with self.opener.open(req, timeout=timeout) as r:
            return r.read().decode('utf-8', 'replace')

    @staticmethod
    def _json(body):
        i = body.find('{')
        try:
            return json.loads(body[i:]) if i >= 0 else {}
        except Exception:
            return {}

    def _token(self, host, timeout=3.5):
        hit = self.tokens.get(host)
        if hit and time.time() - hit[1] < 1500:
            return hit[0]
        ts = int(time.time())
        q = (f'appid={APP_ID}&mac={self.dev}_{SN}&sn={SN}'
             f'&time={ts}&ver={VER}&vn={VN}')
        try:
            data = self._json(self._get(f'{host}/i.php?{q}&sign={md5(q + APP_KEY)}', timeout))
        except Exception:
            return None
        # i.php 里带着这套源的授权信息：end_date 过期 / ordertype=0 就只会返回占位地址
        try:
            if data.get('end_date'):
                self.lic[host] = {
                    'end': str(data.get('end_date')),
                    'ordertype': int(data.get('ordertype') or 0),
                    'ts': time.time(),
                }
        except Exception:
            pass
        tok = data.get('token') if data.get('code') == 200 else None
        if tok:
            self.tokens[host] = (tok, time.time())
        return tok

    def _ask(self, host, tid, timeout=3.5):
        token = self._token(host, timeout)
        if not token:
            return ''
        ts = int(time.time())
        q = (f'appid={APP_ID}&device={self.dev}_{SN}&ish265=0&ls=1&musicno={tid}'
             f'&resolution={RESOLUTION}&sn={SN}&time={ts}&token={token}')
        try:
            data = self._json(self._get(f'{host}/music/do.php?{q}&sign={md5(q + SDK_KEY)}', timeout))
        except Exception:
            return ''
        if data.get('code') != 200:
            return ''
        return str(data.get('data') or '')

    @staticmethod
    def url_ok(url, timeout=3.0):
        """真地址能读出 mpegts 数据；源端给的风控占位地址一律 404，这里当场判死。"""
        if not url.startswith('http'):
            return False
        try:
            req = urllib.request.Request(url, headers={
                'Accept': '*/*',
                'User-Agent': 'okhttp/3.12.0',
                'Range': 'bytes=0-131071',
            })
            with _OPEN.open(req, timeout=timeout) as r:
                if r.status not in (200, 206):
                    return False
                head = r.read(65536)
            return len(head) > 2000            # 空文件/纯 404 页面不算
        except Exception:
            return False

    @staticmethod
    def _looks_real(url, tid):
        """真实地址文件名带歌曲编号；演示/占位地址的文件名与编号无关。"""
        if not url.startswith('http'):
            return False
        return tid in os.path.basename(urllib.parse.urlparse(url).path)

    def _promote(self, host):
        with self.lock:
            if host in self.order:
                self.order.remove(host)
                self.order.insert(0, host)

    # ── 主入口 ──
    def get_url(self, tid, budget=6.0):
        with self.lock:
            hit = self.urls.get(tid)
            if hit and hit[1] > time.time():
                return hit[0]
            hosts = list(self.order)
            # 刚确认过授权到期：别再白跑 6 秒，直接秒回明确原因；
            # 120s 后重新试探，这样用户重启光猫换 IP 后能自动恢复。
            ends = [k['end'] for k in self.lic.values() if k.get('end')]
            if ends:
                newest = max((k for k in self.lic.values() if k.get('end')),
                             key=lambda k: k['ts'])
                try:
                    expired = time.mktime(time.strptime(newest['end'], '%Y-%m-%d %H:%M:%S')) < time.time()
                except Exception:
                    expired = False
                if expired and time.time() - newest['ts'] < 120:
                    self.last_fail = self._fail_reason()
                    return None

        good = {}
        done = threading.Event()

        def work(host):
            try:
                url = self._ask(host, tid)
                if not url:
                    return
                if not self.url_ok(url):
                    return
                real = self._looks_real(url, tid)
                with self.lock:
                    good[host] = (url, real)
                if real:
                    done.set()
            except Exception:
                pass

        for h in hosts:
            threading.Thread(target=work, args=(h,), daemon=True).start()

        t_end = time.time() + budget
        while time.time() < t_end and not done.is_set():
            time.sleep(0.05)
            with self.lock:
                if any(r for _, r in good.values()):
                    break

        with self.lock:
            reals = [(h, u) for h, (u, r) in good.items() if r]
            if reals:
                host, url = reals[0]
            else:
                self.last_fail = self._fail_reason()
                return None
        self._promote(host)
        with self.lock:
            self.urls[tid] = (url, time.time() + 1200)
            self.last_fail = ''
        return url

    def _fail_reason(self):
        ends = []
        for k in self.lic.values():
            if k.get('end'):
                ends.append(k['end'])
        if ends:
            latest = max(ends)
            try:
                expired = time.mktime(time.strptime(latest, '%Y-%m-%d %H:%M:%S')) < time.time()
            except Exception:
                expired = False
            if expired:
                return f'歌曲源试用授权已于 {latest[:10]} 到期（与公网 IP 绑定），现在只返回占位地址'
        return '全部歌曲源都没给回可用地址，稍后重试或换一首'

    def fail_reason(self):
        return self.last_fail or self._fail_reason()

    def warm(self, tid):
        """点歌时就后台预取址 + 预探测，真正开唱时直接命中缓存。"""
        try:
            if str(tid).startswith('qq:'):
                mid = tid[3:]
                url, err = qqmusic.play_url(mid)
                if url:
                    probe_media(tid, url, timeout=8)
                return
            if is_local(tid):
                probe_media(tid, local_path(tid), timeout=25)
                return
            url = self.get_url(tid)
            if url:
                probe_media(tid, url, timeout=8)
        except Exception:
            pass



SOURCE = SongSource()

_media_cache = {}
_dur_lock = threading.Lock()


def probe_media(tid, url, timeout=8):
    """返回 (时长秒, 音轨数)。音轨数 2 表示含原唱/伴唱双轨。

    远程地址用 8s 预算：拿不到时长就返回 0，由前端用 <video> 的 metadata 补，
    不能为了一个时长把点歌卡住十几秒。
    """
    with _dur_lock:
        if tid in _media_cache:
            return _media_cache[tid]
    dur, na = 0.0, 1
    try:
        out = subprocess.run(
            [FFPROBE, '-v', 'error', '-show_entries', 'format=duration',
             '-show_entries', 'stream=codec_type', '-of', 'json', url],
            capture_output=True, text=True, timeout=timeout,
            creationflags=CREATE_NO_WINDOW)
        j = json.loads(out.stdout or '{}')
        dur = float((j.get('format') or {}).get('duration') or 0)
        na = sum(1 for s in j.get('streams') or [] if s.get('codec_type') == 'audio') or 1
    except Exception:
        pass
    if dur > 1:
        with _dur_lock:
            _media_cache[tid] = (dur, na)
    return dur, na


# ─────────────────────────── 曲库 ───────────────────────────
_con = None
_con_lock = threading.Lock()


def db():
    """全局单连接 + 大页缓存：曲库 118MB，全表 LIKE 也能走内存，避免每连接冷缓存。"""
    global _con
    if _con is None:
        with _con_lock:
            if _con is None:
                con = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True,
                                      check_same_thread=False)
                con.row_factory = sqlite3.Row
                con.execute('PRAGMA cache_size=-98304')     # 96MB 页缓存
                con.execute('PRAGMA mmap_size=536870912')   # 512MB mmap
                con.execute('PRAGMA query_only=ON')
                _con = con
    return _con


_query_lock = threading.Lock()


LANGS = ['国语', '粤语', '闽南语', '英语', '日语', '韩语', '其它']


def rows(cur):
    out = []
    for r in cur:
        keys = r.keys()
        out.append({'tid': r['tid'], 'name': r['name'], 'singer': r['singer'] or '',
                    'lang': r['lang'] if 'lang' in keys else '',
                    'hot': r['hot'] if 'hot' in keys else 0})
    return out


def _ascii(s):
    return bool(s) and all(ord(c) < 128 for c in s)


def search(q, lang=None, limit=60):
    """歌名/歌手/拼音/首字母混合搜索。
    先用可走索引的前缀查询保证响应速度，命中太少时才做一次全表包含扫描。"""
    con = db()
    cur = con.cursor()
    lang_sql = ' and lang = ?' if lang else ''
    args_tail = (lang,) if lang else ()
    q = (q or '').strip()
    if not q:
        return []
    low = q.lower()
    scan = 300
    cands = {}                    # (tid,singer) -> [score, row]

    def put(rows_, score):
        for r in rows_:
            k = (r['tid'], r['singer'])
            hit = cands.get(k)
            if hit is None or hit[0] < score:
                cands[k] = [score, r]

    def sel(where, args, score):
        put(rows(cur.execute(
            f"select tid,name,singer,lang,hot from s where {where}{lang_sql} "
            f"order by hot desc limit ?", tuple(args) + args_tail + (scan,))), score)

    # 前缀走索引（BINARY 区间比较，避免 LIKE 用不上索引而全表扫描）
    def sel_pre(col, prefix, score):
        sel(f'{col} >= ? and {col} < ?', (prefix, prefix + '\uffff'), score)

    # 索引快路径
    sel('name = ?', (q,), 110)
    sel_pre('name', q, 85)
    sel('singer = ?', (q,), 105)
    sel_pre('singer', q, 75)
    if _ascii(low):
        sel_pre('py', low, 42)
        sel_pre('cap', low, 36)
        names = [r['name'] for r in cur.execute(
            "select name from sg where cap = ? or full = ? "
            "or (cap >= ? and cap < ?) or (full >= ? and full < ?) "
            "order by hot desc limit 30",
            (low, low, low, low + '\uffff', low, low + '\uffff'))]
        if names:
            ph = ','.join('?' * len(names))
            sel(f'singer in ({ph})', tuple(names), 72)

    # 命中太少时才做一次包含匹配（单次全表扫描）
    if len(cands) < 5 and len(q) >= 2:
        put(rows(cur.execute(
            f"select tid,name,singer,lang,hot from s where (name like ? or singer like ?){lang_sql} "
            f"order by hot desc limit ?",
            (f'%{q}%', f'%{q}%') + args_tail + (scan,))), 54)

    out = []
    for score, r in cands.values():
        nm, sg = (r['name'] or ''), (r['singer'] or '')
        s = score
        if nm == q:
            s += 40
        if sg == q:
            s += 35
        out.append((s, r['hot'] or 0, r))
    out.sort(key=lambda x: (-x[0], -x[1]))
    return [r for _, _, r in out[:limit]]


def hot(limit=40, lang=None):
    """热门榜：优先用曲库自带的「云音乐热歌榜」，没有则按热度分兜底。"""
    con = db()
    if not lang:
        row = con.execute("select pid from pl where name like '%热歌榜%' order by hot desc limit 1").fetchone()
        if row:
            items = rows(con.execute(
                "select s.tid,s.name,s.singer,s.lang,s.hot from pls p join s on s.tid = p.tid "
                "where p.pid = ? order by p.ord limit ?", (row['pid'], limit)))
            if len(items) >= min(limit, 10):
                return items
    sql = "select tid,name,singer,lang,hot from s where 1=1"
    args = []
    if lang:
        sql += " and lang = ?"
        args.append(lang)
    sql += " order by hot desc limit ?"
    args.append(max(limit * 20, 400))
    out, per = [], {}
    for r in rows(con.execute(sql, args)):
        k = r['singer'] or r['name']
        if per.get(k, 0) >= 2:
            continue
        per[k] = per.get(k, 0) + 1
        out.append(r)
        if len(out) >= limit:
            break
    return out


def playlists(limit=60):
    con = db()
    return [{'id': r['pid'], 'name': r['name'], 'count': r['cnt']}
            for r in con.execute(
                "select pid,name,cnt from pl where cnt > 20 order by hot desc limit ?", (limit,))]


def playlist_songs(pid, limit=200):
    con = db()
    return rows(con.execute(
        "select s.tid,s.name,s.singer,s.lang,s.hot from pls p join s on s.tid = p.tid "
        "where p.pid = ? order by p.ord limit ?", (pid, limit)))


# ─────────────────── 在线歌单（网易云音乐公开榜单） ───────────────────
ONLINE_PRESETS = [
    ('3778678', '云音乐热歌榜'),
    ('19723756', '飙升榜'),
    ('3779629', '新歌榜'),
    ('2884035', '原创榜'),
]
ONLINE_DIR = os.path.join(BASE, 'data', 'online_cache')
DOWN_DIR = os.path.join(BASE, 'data', 'downloads')   # 网络歌单下载到本地的缓存
UA_WEB = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
          '(KHTML, like Gecko) Chrome/120.0 Safari/537.36')
_online_lock = threading.Lock()
_dl_lock = threading.Lock()
_dl_task = {}      # tid -> {'state': running|done|error, 'got': bytes, 'total': bytes, 'error': str}


def _safe_tid(tid):
    return re.sub(r'[^0-9A-Za-z_-]', '', str(tid)) or 'x'


def local_path(tid):
    return os.path.join(DOWN_DIR, _safe_tid(tid) + '.ts')


def is_local(tid):
    p = local_path(tid)
    try:
        return os.path.isfile(p) and os.path.getsize(p) > 1024 * 200
    except Exception:
        return False


def local_list():
    os.makedirs(DOWN_DIR, exist_ok=True)
    out = []
    for name in os.listdir(DOWN_DIR):
        if not name.endswith('.ts'):
            continue
        p = os.path.join(DOWN_DIR, name)
        try:
            sz = os.path.getsize(p)
        except Exception:
            continue
        if sz < 1024 * 200:
            continue
        tid = name[:-3]
        meta = song_meta(tid) or {}
        out.append({'tid': tid, 'name': meta.get('name') or tid,
                    'singer': meta.get('singer') or '', 'size': sz,
                    'mtime': int(os.path.getmtime(p))})
    out.sort(key=lambda x: -x['mtime'])
    return out


def download_start(tid):
    """后台把这首歌的 mpegts 整首拉到 data/downloads/<tid>.ts（含双音轨）。"""
    tid = str(tid)
    with _dl_lock:
        st = _dl_task.get(tid)
        if st and st.get('state') == 'running':
            return {'ok': True, 'tid': tid, 'state': 'running', 'got': st.get('got', 0),
                    'total': st.get('total', 0), 'msg': '已在下载中'}
        if is_local(tid):
            return {'ok': True, 'tid': tid, 'state': 'done', 'size': os.path.getsize(local_path(tid)),
                    'msg': '本地已有'}
        _dl_task[tid] = {'state': 'running', 'got': 0, 'total': 0, 'error': ''}

    def run():
        tmp = local_path(tid) + '.part'
        try:
            url = SOURCE.get_url(tid)
            if not url:
                raise RuntimeError('取不到真实地址，换一首或稍后重试')
            os.makedirs(DOWN_DIR, exist_ok=True)
            req = urllib.request.Request(url, headers={'User-Agent': UA_WEB})
            with urllib.request.urlopen(req, timeout=25) as r, open(tmp, 'wb') as f:
                total = int(r.headers.get('Content-Length') or 0)
                with _dl_lock:
                    _dl_task[tid]['total'] = total
                got = 0
                while True:
                    chunk = r.read(262144)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    with _dl_lock:
                        _dl_task[tid]['got'] = got
            if os.path.getsize(tmp) < 1024 * 200:
                raise RuntimeError('源端只给了一小段，下载失败')
            os.replace(tmp, local_path(tid))
            with _dl_lock:
                _dl_task[tid] = {'state': 'done', 'got': os.path.getsize(local_path(tid)),
                                 'total': os.path.getsize(local_path(tid)), 'error': ''}
        except Exception as e:  # noqa
            try:
                if os.path.isfile(tmp):
                    os.remove(tmp)
            except Exception:
                pass
            with _dl_lock:
                _dl_task[tid] = {'state': 'error', 'got': 0, 'total': 0, 'error': str(e)}

    threading.Thread(target=run, daemon=True).start()
    return {'ok': True, 'tid': tid, 'state': 'running', 'got': 0, 'total': 0, 'msg': '开始下载'}


def download_state(tid):
    tid = str(tid)
    with _dl_lock:
        st = dict(_dl_task.get(tid) or {})
    if is_local(tid):
        sz = os.path.getsize(local_path(tid))
        return {'ok': True, 'tid': tid, 'state': 'done', 'got': sz, 'total': sz}
    if not st:
        return {'ok': True, 'tid': tid, 'state': 'none', 'got': 0, 'total': 0}
    st['ok'] = True
    return st


def qr_png(data, scale=6):
    """生成二维码 PNG（纯 Python segno，不依赖 Pillow）。"""
    import io
    import segno
    qr = segno.make(data, error='m')
    buf = io.BytesIO()
    qr.save(buf, kind='png', scale=scale, border=2,
            dark='#20102f', light='#ffffff',
            finder_dark='#20102f', quiet_zone='#ffffff')
    return buf.getvalue()


def _norm_name(s):
    s = (s or '').strip().lower()
    s = re.sub(r'[\(（\[【].*?[\)）\]】]', '', s)
    return re.sub(r'[\s\.\-_、,，·\'"“”]', '', s)


def online_fetch(pid, ttl=1800):
    """拉取网易云歌单（公开榜单接口），本地缓存 30 分钟。"""
    os.makedirs(ONLINE_DIR, exist_ok=True)
    safe = re.sub(r'[^0-9A-Za-z_-]', '', str(pid)) or 'x'
    cache = os.path.join(ONLINE_DIR, f'{safe}.json')
    if os.path.isfile(cache) and time.time() - os.path.getmtime(cache) < ttl:
        try:
            with open(cache, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    req = urllib.request.Request(
        f'https://music.163.com/api/playlist/detail?id={urllib.parse.quote(str(pid))}',
        headers={'User-Agent': UA_WEB, 'Referer': 'https://music.163.com/'})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode('utf-8', 'replace'))
    pl = data.get('result') or {}
    tracks = []
    for t in pl.get('tracks') or []:
        ars = '/'.join(x.get('name') for x in (t.get('ar') or t.get('artists') or []) if x.get('name'))
        tracks.append({'name': t.get('name') or '', 'singer': ars})
    out = {'id': str(pid), 'name': pl.get('name') or str(pid), 'tracks': tracks,
           'total': pl.get('trackCount') or len(tracks), 'fetched': int(time.time())}
    try:
        with open(cache, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False)
    except Exception:
        pass
    return out


def _match_local(name, singer):
    """把在线歌单里的一首歌映射到本地曲库，返回 (行, 匹配质量)。"""
    con = db()
    if not name:
        return None, 'none'
    want = _norm_name(name)
    cand = rows(con.execute(
        "select tid,name,singer,lang,hot from s where name = ? order by hot desc limit 40", (name,)))
    if not cand:   # 去掉括号/空格后再比一次（区间查询走索引）
        cand = [c for c in rows(con.execute(
            "select tid,name,singer,lang,hot from s where name >= ? and name < ? "
            "order by hot desc limit 60", (name, name + '\uffff')))
            if _norm_name(c['name']) == want]
    if not cand:
        return None, 'none'
    a = _norm_name((singer or '').split('/')[0])
    if a:
        for c in cand:
            if _norm_name(c['singer']).startswith(a[:4]):
                return c, 'exact'
    return cand[0], 'same-name'


def online_songs(pid, limit=200):
    with _online_lock:
        pl = online_fetch(pid)
    songs = []
    for t in pl['tracks'][:max(limit, 50)]:
        c, q = _match_local(t['name'], t['singer'])
        songs.append({
            'tid': c['tid'] if c else '',
            'name': (c['name'] if c else t['name']),
            'singer': (c['singer'] if c else t['singer']),
            'online_name': t['name'], 'online_singer': t['singer'],
            'matched': bool(c), 'match': q,
        })
    hit = sum(1 for s in songs if s['matched'])
    return {'name': pl['name'], 'total': pl['total'], 'updated': pl['fetched'],
            'hit': hit, 'songs': songs[:limit]}


def by_singer(name, limit=80):
    con = db()
    return rows(con.execute(
        "select tid,name,singer,lang,hot from s where singer like ? order by hot desc limit ?",
        (f'%{name}%', limit)))


def singer_list(limit=60):
    con = db()
    out = []
    for r in con.execute(
            "select singer, count(*) c from s where singer <> '' "
            "and singer not like '%/%' group by singer order by c desc limit ?", (limit,)):
        out.append({'name': r['singer'], 'count': r['c']})
    return out


def song_meta(tid):
    con = db()
    r = con.execute("select tid,name,singer,lang,hot from s where tid = ?", (tid,)).fetchone()
    return dict(r) if r else None


# ── v2.16 歌词 / MV：本地曲库的歌没有 songmid，就按「歌名+歌手」去 QQ 曲库对一首 ──
_MID_CACHE = {}


def resolve_mid(tid, name='', singer=''):
    if tid and str(tid).startswith('qq:'):
        return str(tid)[3:]
    key = (name or '', (singer or '').split('/')[0])
    if key in _MID_CACHE:
        return _MID_CACHE[key]
    mid = ''
    try:
        nm = _norm_name(name or '')
        for w in ((name or '') + ' ' + (singer or '')).strip(), name or '':
            if not w.strip():
                continue
            for it in qqmusic.search(w, 8):
                if not it.get('mid'):
                    continue
                if not nm or _norm_name(it.get('name') or '') == nm \
                        or nm in _norm_name(it.get('name') or ''):
                    mid = it['mid']
                    break
            if mid:
                break
    except Exception:
        mid = ''
    _MID_CACHE[key] = mid
    return mid


# ─────────────────────────── HTTP ───────────────────────────
MIME = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
        '.js': 'application/javascript; charset=utf-8', '.png': 'image/png',
        '.svg': 'image/svg+xml', '.ico': 'image/x-icon', '.woff2': 'font/woff2'}


def qq_cover_file(mid):
    """QQ 歌曲封面（300×300），播放时当作画面用。失败返回 ''。"""
    try:
        os.makedirs(QQ_COVER_DIR, exist_ok=True)
        p = os.path.join(QQ_COVER_DIR, mid + '.jpg')
        if os.path.isfile(p) and os.path.getsize(p) > 1024:
            return p
        req = urllib.request.Request(qqmusic.cover(mid), headers={'User-Agent': qqmusic.UA})
        with urllib.request.urlopen(req, timeout=6) as r:
            data = r.read()
        if len(data) > 1024:
            with open(p, 'wb') as f:
                f.write(data)
            return p
    except Exception:
        pass
    return ''


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _static(self, path):
        if path in ('/', ''):
            path = '/index.html'
        full = os.path.normpath(os.path.join(WEB, path.lstrip('/')))
        if not full.startswith(WEB) or not os.path.isfile(full):
            self.send_error(404)
            return
        ext = os.path.splitext(full)[1].lower()
        with open(full, 'rb') as f:
            data = f.read()
        self.send_response(200)
        self.send_header('Content-Type', MIME.get(ext, 'application/octet-stream'))
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        g = lambda k, d='': (q.get(k) or [d])[0]
        path = u.path

        try:
            if path == '/api/ping':
                self._send_json({'ok': True, 'app': 'maidong-ktv-pc', 'version': VERSION,
                                 'device': SOURCE.dev})
            elif path == '/api/lan':
                self._send_json({'ip': lan_ip(), 'port': PORT})
            elif path == '/api/search':
                with _query_lock:
                    items = search(g('q'), g('lang') or None, int(g('limit', '60') or 60))
                self._send_json({'songs': items})
            elif path == '/api/hot':
                with _query_lock:
                    items = hot(int(g('limit', '40') or 40), g('lang') or None)
                self._send_json({'songs': items})
            elif path == '/api/singer':
                name = g('name')
                with _query_lock:
                    payload = {'songs': by_singer(name)} if name else {'singers': singer_list()}
                self._send_json(payload)
            elif path == '/api/lists':
                with _query_lock:
                    payload = {'lists': playlists(int(g('limit', '60') or 60))}
                self._send_json(payload)
            elif path == '/api/list':
                pid = g('id')
                with _query_lock:
                    payload = {'songs': playlist_songs(pid, int(g('limit', '200') or 200))}
                self._send_json(payload)
            elif path == '/api/online_lists':                self._send_json({'lists': [{'id': i, 'name': n} for i, n in ONLINE_PRESETS]})
            elif path == '/api/online':
                pid = g('id') or ONLINE_PRESETS[0][0]
                try:
                    with _query_lock:
                        payload = online_songs(pid, int(g('limit', '200') or 200))
                    payload['ok'] = True
                except Exception as e:  # 网络不通 / 歌单 ID 不存在
                    payload = {'ok': False, 'error': f'在线歌单拉取失败：{e}'}
                self._send_json(payload)
            elif path == '/api/qr':
                try:
                    png = qr_png(g('data') or f'http://{lan_ip()}:{PORT}', int(g('scale', '6') or 6))
                except Exception as e:  # noqa
                    self._send_json({'ok': False, 'error': f'二维码生成失败：{e}'})
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'image/png')
                self.send_header('Content-Length', str(len(png)))
                self.send_header('Cache-Control', 'max-age=60')
                self.end_headers()
                self.wfile.write(png)
            elif path == '/api/downloads':
                self._send_json({'songs': local_list(), 'dir': DOWN_DIR})
            elif path == '/api/download':
                self._send_json(download_start(g('tid')))
            elif path == '/api/download_state':
                self._send_json(download_state(g('tid')))
            elif path == '/api/warm':
                tid = g('tid')
                threading.Thread(target=SOURCE.warm, args=(tid,), daemon=True).start()
                self._send_json({'ok': True, 'queued': tid})
            elif path == '/api/qq/qr':
                try:
                    key, png = qqmusic.qr_new()
                    self._send_json({'ok': True, 'key': key,
                                     'img': 'data:image/png;base64,' + base64.b64encode(png).decode()})
                except Exception as e:
                    self._send_json({'ok': False, 'error': '取二维码失败：' + str(e)[:80]})
            elif path == '/api/qq/poll':
                self._send_json(dict({'ok': True}, **qqmusic.qr_poll(g('key'))))
            elif path == '/api/qq/me':
                self._send_json({'ok': True, 'login': qqmusic.logged_in(), 'uin': qqmusic.uin(),
                                 'key': qqmusic.has_musickey()})
            elif path == '/api/qq/weblogin':
                hook = globals().get('QQ_WEBLOGIN')
                if not callable(hook):
                    self._send_json({'ok': False, 'error': '当前不是 exe 版，网页登录窗口不可用'})
                else:
                    threading.Thread(target=hook, daemon=True).start()
                    self._send_json({'ok': True})
            elif path == '/api/qq/webcookie':
                ck = g('ck') or ''
                if not ck and self.command == 'POST':
                    try:
                        ck = self.rfile.read(int(self.headers.get('Content-Length') or 0)).decode('utf-8', 'replace')
                    except Exception:
                        ck = ''
                ok = qqmusic.save_web_cookie(urllib.parse.unquote(ck))
                self._send_json({'ok': True, 'key': ok, 'uin': qqmusic.uin()})
            elif path == '/api/qq/logout':
                qqmusic.logout()
                self._send_json({'ok': True})
            elif path == '/api/qq/search':
                word = (g('w') or '').strip()
                if not word:
                    self._send_json({'ok': True, 'songs': []})
                    return
                try:
                    lst = qqmusic.search(word, int(g('limit', '20') or 20))
                except Exception as e:
                    self._send_json({'ok': False, 'error': str(e)[:80]})
                    return
                songs = [{'tid': 'qq:' + s['mid'], 'mid': s['mid'], 'name': s['name'],
                          'singer': s['singer'], 'album': s.get('album', ''), 'qq': True}
                         for s in lst]
                self._send_json({'ok': True, 'login': qqmusic.logged_in(), 'songs': songs})
            elif path == '/api/qq/liked':
                if not qqmusic.logged_in():
                    self._send_json({'ok': False, 'error': '还没登录 QQ 音乐', 'songs': []})
                    return
                try:
                    lim = int(g('limit', '0') or 0)
                except Exception:
                    lim = 0
                try:
                    lst = qqmusic.liked(lim or None)
                except Exception as e:
                    self._send_json({'ok': False, 'error': '读取「我喜欢」失败：' + str(e)[:80], 'songs': []})
                    return
                try:
                    playable = qqmusic.playable_mids([s['mid'] for s in lst])
                except Exception:
                    playable = set()
                songs = [{'tid': 'qq:' + s['mid'], 'mid': s['mid'], 'name': s['name'],
                          'singer': s['singer'], 'qq': True,
                          'playable': s['mid'] in playable,
                          'pay': bool(playable) and s['mid'] not in playable}
                         for s in lst]
                self._send_json({'ok': True, 'total': len(songs),
                                 'account_total': int(getattr(qqmusic, '_ENC', {}).get('total') or 0),
                                 'playable': sum(1 for s in songs if s['playable']),
                                 'songs': songs})
            elif path == '/api/lyrics':
                tid = g('tid')
                nm, sg = g('name'), g('singer')
                if not nm and tid:
                    m = song_meta(tid)
                    if m:
                        nm, sg = m.get('name') or '', m.get('singer') or ''
                mid = resolve_mid(tid, nm, sg)
                if not mid:
                    self._send_json({'ok': False, 'error': '这首没找到歌词', 'lrc': ''})
                    return
                d = qqmusic.lyric(mid)
                if not (d.get('lrc') or '').strip():
                    self._send_json({'ok': False, 'error': '这首没找到歌词', 'mid': mid, 'lrc': ''})
                    return
                self._send_json({'ok': True, 'mid': mid, 'lrc': d.get('lrc') or '',
                                 'trans': d.get('trans') or ''})
            elif path == '/api/mv':
                tid = g('tid')
                nm, sg = g('name'), g('singer')
                if not nm and tid:
                    m = song_meta(tid)
                    if m:
                        nm, sg = m.get('name') or '', m.get('singer') or ''
                mid = resolve_mid(tid, nm, sg)
                vid = qqmusic.mv_vid(mid) if mid else ''
                if not vid:
                    self._send_json({'ok': False, 'error': '这首没有找到 MV', 'mid': mid})
                    return
                u = qqmusic.mv_url(vid)
                if not u:
                    self._send_json({'ok': False, 'error': 'MV 取流失败', 'vid': vid})
                    return
                self._send_json({'ok': True, 'url': u, 'vid': vid, 'mid': mid})
            elif path == '/api/prepare':
                tid = g('tid')
                if tid.startswith('qq:'):
                    mid = tid[3:]
                    url, err = qqmusic.play_url(mid)
                    if err == 'novip':
                        msg = ('这首歌你的账号没有播放权限（会员专享或无版权），换首免费歌'
                               if qqmusic.logged_in() else
                               '这首歌需要登录才能播：点顶栏「QQ音乐」扫码登录后再点，或换首免费歌')
                        self._send_json({'ok': False, 'error': msg})
                        return
                    if err or not url:
                        self._send_json({'ok': False, 'error': 'QQ 音乐取流失败（%s），稍后重试' % (err or 'empty')})
                        return
                    m = qqmusic.meta(mid) or qqmusic.detail(mid)
                    dur, na = probe_media(tid, url, timeout=8)
                    song = {'tid': tid}
                    if m.get('name'):
                        song['name'] = m['name']
                    if m.get('singer'):
                        song['singer'] = m['singer']
                    self._send_json({'ok': True, 'qq': True, 'song': song,
                                     'duration': dur, 'local': False, 'audio_tracks': 1,
                                     'track': 0, 'error': ''})
                    return
                with _query_lock:
                    meta = song_meta(tid)
                if not meta:
                    self._send_json({'ok': False, 'error': '曲库中找不到这首歌'})
                    return
                if is_local(tid):
                    dur, na = probe_media(tid, local_path(tid), timeout=25)
                    if dur <= 1:
                        self._send_json({'ok': False, 'error': '本地文件读不出时长，可能下载不完整'})
                        return
                    self._send_json({'ok': True, 'song': meta, 'duration': dur, 'local': True,
                                     'audio_tracks': na, 'track': 1 if na > 1 else 0, 'error': ''})
                    return
                url = SOURCE.get_url(tid)
                if not url:
                    self._send_json({'ok': False, 'error': SOURCE.fail_reason()})
                    return
                # 时长探测只给 8s 预算：探测失败也照常返回，前端用 <video> 元数据补时长，
                # 不再为了一个时长把「正在取歌」卡住。
                dur, na = probe_media(tid, url, timeout=8)
                self._send_json({'ok': True, 'song': meta, 'duration': dur, 'local': False,
                                 'audio_tracks': na, 'track': 1 if na > 1 else 0, 'error': ''})
            elif path == '/stream':
                self._stream(g('tid'), int(g('track', '0') or 0), float(g('ss', '0') or 0))
            elif path == '/audio':
                self._audio(g('tid'), int(g('track', '0') or 0), float(g('ss', '0') or 0))
            else:
                self._static(path)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa
            try:
                self._send_json({'ok': False, 'error': str(e)})
            except Exception:
                pass

    def _stream(self, tid, track, ss):
        if tid.startswith('qq:'):
            return self._stream_qq(tid[3:], ss)
        # 已下载到本地的歌优先读本地文件，源站挂了也能唱
        src = local_path(tid) if is_local(tid) else None
        if not src:
            src = SOURCE.get_url(tid)
        if not src:
            self.send_error(503, 'source-unavailable')
            return
        aidx = 1 if track == 1 else 0
        cmd = [FFMPEG, '-nostdin', '-loglevel', 'error']
        if ss > 0.2:
            cmd += ['-ss', f'{ss:.2f}']
        # 源是 mpegts(h264+mp2)；浏览器不支持 mp2 音频，视频流拷贝、音频转 AAC
        cmd += ['-i', src, '-map', '0:v:0', '-map', f'0:a:{aidx}',
                '-c:v', 'copy', '-c:a', 'aac', '-b:a', '160k', '-ac', '2',
                '-avoid_negative_ts', 'make_zero',
                '-movflags', 'frag_keyframe+empty_moov+default_base_moof',
                '-f', 'mp4', 'pipe:1']
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=CREATE_NO_WINDOW, bufsize=0)
        self.send_response(200)
        self.send_header('Content-Type', 'video/mp4')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.stdout.close()
            except Exception:
                pass

    def _audio(self, tid, track, ss):
        """只取一条音轨（原唱 track0 / 伴唱 track1）转 AAC，给评分做参考音高。"""
        if tid.startswith('qq:'):
            return self._audio_qq(tid[3:], ss)
        src = local_path(tid) if is_local(tid) else None
        if not src:
            src = SOURCE.get_url(tid)
        if not src:
            self.send_error(503, 'source-unavailable')
            return
        aidx = 1 if track == 1 else 0
        cmd = [FFMPEG, '-nostdin', '-loglevel', 'error']
        if ss > 0.2:
            cmd += ['-ss', f'{ss:.2f}']
        cmd += ['-i', src, '-vn', '-map', f'0:a:{aidx}',
                '-c:a', 'aac', '-b:a', '96k', '-ac', '1',
                '-avoid_negative_ts', 'make_zero',
                '-movflags', 'frag_keyframe+empty_moov+default_base_moof',
                '-f', 'mp4', 'pipe:1']
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=CREATE_NO_WINDOW, bufsize=0)
        self.send_response(200)
        self.send_header('Content-Type', 'audio/mp4')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                chunk = proc.stdout.read(32768)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.stdout.close()
            except Exception:
                pass


    # ── QQ 音乐：音频 + 封面当画面（没有 MV 也有一块能看的画面） ──
    def _qq_src(self, mid):
        url, err = qqmusic.play_url(mid)
        if err and not url:
            return '', err
        return url, ''

    def _stream_qq(self, mid, ss):
        src, err = self._qq_src(mid)
        if not src:
            self.send_error(503, 'qq-' + (err or 'no-url'))
            return
        cover = qq_cover_file(mid)
        cmd = [FFMPEG, '-nostdin', '-loglevel', 'error']
        if ss > 0.2:
            cmd += ['-ss', f'{ss:.2f}']
        cmd += ['-i', src]
        if cover:
            # 封面按比例居中，两侧用同一张图放大模糊做底，避免大片黑边
            cmd += ['-loop', '1', '-i', cover]
            cmd += ['-filter_complex',
                    '[1:v]scale=1280:720:force_original_aspect_ratio=increase,'
                    'crop=1280:720,gblur=sigma=26[bg];'
                    '[1:v]scale=1280:720:force_original_aspect_ratio=decrease[fg];'
                    '[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]',
                    '-map', '[v]', '-map', '0:a:0',
                    '-c:v', 'libx264', '-preset', 'ultrafast', '-tune', 'stillimage',
                    '-r', '8', '-g', '8', '-pix_fmt', 'yuv420p']
        else:
            cmd += ['-f', 'lavfi', '-i', 'color=c=0x14081c:s=1280x720:r=8']
            cmd += ['-map', '1:v', '-map', '0:a:0',
                    '-c:v', 'libx264', '-preset', 'ultrafast', '-tune', 'stillimage']
        cmd += ['-c:a', 'aac', '-b:a', '160k', '-ac', '2', '-shortest',
                '-avoid_negative_ts', 'make_zero',
                '-movflags', 'frag_keyframe+empty_moov+default_base_moof',
                '-f', 'mp4', 'pipe:1']
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=CREATE_NO_WINDOW, bufsize=0)
        self.send_response(200)
        self.send_header('Content-Type', 'video/mp4')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.stdout.close()
            except Exception:
                pass

    def _audio_qq(self, mid, ss):
        src, err = self._qq_src(mid)
        if not src:
            self.send_error(503, 'qq-' + (err or 'no-url'))
            return
        cmd = [FFMPEG, '-nostdin', '-loglevel', 'error']
        if ss > 0.2:
            cmd += ['-ss', f'{ss:.2f}']
        cmd += ['-i', src, '-vn', '-map', '0:a:0',
                '-c:a', 'aac', '-b:a', '96k', '-ac', '1',
                '-avoid_negative_ts', 'make_zero',
                '-movflags', 'frag_keyframe+empty_moov+default_base_moof',
                '-f', 'mp4', 'pipe:1']
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=CREATE_NO_WINDOW, bufsize=0)
        self.send_response(200)
        self.send_header('Content-Type', 'audio/mp4')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                chunk = proc.stdout.read(32768)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.stdout.close()
            except Exception:
                pass


def main():
    if not os.path.isfile(DB_PATH):
        print('缺少曲库文件:', DB_PATH)
        sys.exit(1)
    bind = BIND
    cfg = os.path.join(BASE, 'config.json')
    if os.path.isfile(cfg):
        try:
            with open(cfg, 'r', encoding='utf-8') as f:
                if json.load(f).get('lan'):
                    bind = '0.0.0.0'
        except Exception:
            pass
    try:
        srv = ThreadingHTTPServer((bind, PORT), Handler)
    except OSError:
        print('服务已在运行')
        return
    srv.daemon_threads = True
    print(f'麦动KTV 电脑版已启动: http://127.0.0.1:{PORT}')
    srv.serve_forever()


if __name__ == '__main__':
    main()




