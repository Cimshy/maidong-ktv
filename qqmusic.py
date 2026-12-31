"""QQ 音乐（登录态）取源模块 —— 供 server.py 调用。

只做三件事：扫码登录拿 cookie、搜索、用你自己的账号权限取播放地址（vkey）。
不破解、不绕过会员/付费：账号能听的才给你听，账号没权的歌会明确报「需要 VIP/无版权」。
"""
import http.cookiejar
import json
import os
import random
import re
import threading
import time
import urllib.parse
import urllib.request
import uuid

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
APPID = '716027609'
DAID = '383'
THIRD_AID = '100497308'

_tlock = threading.Lock()
_qr = {}            # key -> {'qrsig':..., 'ts':...}
_cookie = {}        # name -> value（登录后持久化）
_meta = {}          # mid -> {'name','singer'}
_cookie_path = None


def init(path):
    global _cookie_path
    _cookie_path = path
    try:
        with open(path, 'r', encoding='utf-8') as f:
            d = json.load(f)
        if isinstance(d, dict):
            _cookie.update({str(k): str(v) for k, v in d.items()})
    except Exception:
        pass


def _save():
    if not _cookie_path:
        return
    try:
        os.makedirs(os.path.dirname(_cookie_path), exist_ok=True)
        with open(_cookie_path, 'w', encoding='utf-8') as f:
            json.dump(_cookie, f, ensure_ascii=False)
    except Exception:
        pass


def cookie_header():
    return '; '.join(f'{k}={v}' for k, v in _cookie.items()) or 'uin=0'


def uin():
    v = _cookie.get('uin') or _cookie.get('p_uin') or ''
    v = urllib.parse.unquote(str(v)).lstrip('o').lstrip('0') or '0'
    return v or '0'


def logged_in():
    return bool(_cookie.get('qm_keyst') or _cookie.get('qqmusic_key') or _cookie.get('p_skey'))


def has_musickey():
    """有没有 QQ 音乐自己的会员密钥（qm_keyst / qqmusic_key）。

    扫码登录只给 p_skey（QQ 互联身份），取流只有免费曲；网页版 y.qq.com
    登录后浏览器 cookie 里会带 qm_keyst，用它才能拿到绿钻/付费曲地址。
    """
    return bool(_cookie.get('qm_keyst') or _cookie.get('qqmusic_key'))


_WEB_KEYS = ('qm_keyst', 'qqmusic_key', 'tmeLoginType', 'uin', 'p_uin', 'euin',
             'psrf_musickey_createtime', 'psrf_access_token_expiresAt',
             'login_type', 'psrf_qqopenid', 'qlogin_uid')


def save_web_cookie(raw):
    """把网页版 y.qq.com 的 document.cookie 合并进本地 cookie 表并落盘。"""
    raw = (raw or '').strip()
    if not raw:
        return False
    got = {}
    for part in raw.split(';'):
        part = part.strip()
        if '=' in part:
            k, v = part.split('=', 1)
            got[k.strip()] = v.strip()
    for k in _WEB_KEYS:
        if got.get(k):
            _cookie[k] = got[k]
    if not _cookie.get('uin') and got.get('p_uin'):
        _cookie['uin'] = got['p_uin']
    _PAY.clear()          # 换了登录态（可能刚解锁绿钻），可播判定要重探
    _ENC.update(uin='', enc='', total=0)
    _save()
    return has_musickey()


def _open(jar=None, timeout=12):
    handlers = []
    if jar is not None:
        handlers.append(urllib.request.HTTPCookieProcessor(jar))
    return urllib.request.build_opener(*handlers)


def _req(url, jar=None, data=None, referer='https://y.qq.com/', timeout=12):
    headers = {'User-Agent': UA, 'Referer': referer, 'Accept': '*/*'}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    if jar is None:
        headers['Cookie'] = cookie_header()
    req = urllib.request.Request(url, data=data, headers=headers)
    with _open(jar, timeout).open(req, timeout=timeout) as r:
        return r.read()


def hash33(s):
    e = 0
    for ch in s:
        e = (e << 5) + e + ord(ch)
        e &= 0x7FFFFFFF
    return e & 0x7FFFFFFF


def qr_new():
    """拿登录二维码：返回 (key, png_bytes)。"""
    url = ('https://ssl.ptlogin2.qq.com/ptqrshow'
           f'?appid={APPID}&e=2&l=M&s=3&d=72&v=4&t={random.random()}'
           f'&daid={DAID}&pt_3rd_aid={THIRD_AID}')
    jar = http.cookiejar.CookieJar()
    png = _req(url, jar=jar, referer='https://xui.ptlogin2.qq.com/')
    sig = ''
    for c in jar:
        if c.name == 'qrsig':
            sig = c.value
    key = uuid.uuid4().hex
    with _tlock:
        for k in [k for k, v in _qr.items() if time.time() - v['ts'] > 600]:
            _qr.pop(k, None)
        _qr[key] = {'qrsig': sig, 'ts': time.time()}
    return key, png


def qr_poll(key):
    """返回 {'status': 'wait'|'scanned'|'expired'|'ok', 'name': 昵称}"""
    with _tlock:
        s = _qr.get(key)
    if not s:
        return {'status': 'expired'}
    tok = hash33(s['qrsig'])
    url = ('https://ssl.ptlogin2.qq.com/ptqrlogin'
           '?u1=' + urllib.parse.quote('https://graph.qq.com/oauth2.0/login_jump', safe='')
           + f'&ptqrtoken={tok}&ptredirect=0&h=1&t=1&g=1&from_ui=1&ptlang=2052'
           f'&action=0-0-{int(time.time() * 1000)}&js_ver=201011&js_type=1&login_sig='
           f'&pt_uistyle=40&aid={APPID}&daid={DAID}&pt_3rd_aid={THIRD_AID}&has_onekey=1')
    jar = http.cookiejar.CookieJar()
    try:
        req = urllib.request.Request(url, headers={
            'User-Agent': UA,
            'Referer': ('https://xui.ptlogin2.qq.com/cgi-bin/xlogin?appid=%s&daid=%s'
                        '&pt_3rd_aid=%s&s_url=https%%3A%%2F%%2Fy.qq.com%%2F'
                        % (APPID, DAID, THIRD_AID)),
            'Cookie': 'qrsig=' + s['qrsig'],          # 轮询必须带 qrsig，否则 403
        })
        with urllib.request.urlopen(req, timeout=5) as r:
            body = r.read().decode('utf-8', 'replace')
    except Exception as e:
        return {'status': 'wait', 'detail': str(e)}
    m = re.search(r"ptuiCB\('(\d+)','\d+','([^']*)','\d+','([^']*)'", body)
    if not m:
        return {'status': 'wait', 'detail': body[:80]}
    code, redirect, msg = m.group(1), m.group(2), m.group(3)
    if code == '0':
        # 跟着回调地址走一遍，把 uin / qm_keyst 等 cookie 收下来
        try:
            _req(redirect, jar=jar, referer='https://y.qq.com/')
        except Exception:
            pass
        got = {c.name: c.value for c in jar}
        if got:
            with _tlock:
                _cookie.update(got)
                _save()
                _qr.pop(key, None)
        if not logged_in():
            return {'status': 'wait', 'detail': '登录回调没拿到播放凭证，稍后重试'}
        return {'status': 'ok', 'name': msg}
    if code == '65':
        return {'status': 'expired'}
    if code == '67':
        return {'status': 'scanned', 'name': msg}
    return {'status': 'wait'}


def logout():
    with _tlock:
        _cookie.clear()
        _save()


def search(word, limit=20):
    """搜索：smartbox 建议接口（不依赖登录）。返回 [{mid,name,singer,album}]"""
    q = urllib.parse.urlencode({'format': 'json', 'key': word, 'g_tk': '5381'})
    try:
        d = json.loads(_req('https://c.y.qq.com/splcloud/fcgi-bin/smartbox_new.fcg?' + q,
                            referer='https://y.qq.com/n/ryqq/search').decode('utf-8', 'replace'))
    except Exception:
        return []
    songs = ((d.get('data') or {}).get('song') or {}).get('itemlist') or []
    out = []
    for s in songs[:limit]:
        mid = s.get('mid') or ''
        if not mid:
            continue
        name = s.get('name') or ''
        singer = s.get('singer') or ''
        album = s.get('album') or ''
        out.append({'mid': mid, 'name': name, 'singer': singer, 'album': album})
        _meta[mid] = {'name': name, 'singer': singer}
    return out


def meta(mid):
    return _meta.get(mid) or {}


_ENC = {'uin': '', 'enc': '', 'total': 0}


def _comm(full=True):
    u = uin()
    comm = {'ct': 19, 'cv': 0, 'uin': int(u or 0), 'format': 'json'}
    key = _cookie.get('qm_keyst') or _cookie.get('qqmusic_key') or ''
    if full and key:
        comm.update({'qq': int(u or 0), 'authst': key,
                     'tmeLoginType': '1' if key.startswith('W_X_') else '2'})
    return comm


def _diss_page(disstid, begin, num=100, userinfo=1):
    body = {'comm': _comm(),
            'req': {'module': 'music.srfDissInfo.DissInfo', 'method': 'CgiGetDiss',
                    'param': {'disstid': disstid, 'dirid': 201, 'tag': 1,
                              'song_begin': begin, 'song_num': num,
                              'userinfo': userinfo, 'utf8': 1}}}
    d = (_musicu(body).get('req') or {}).get('data') or {}
    return d


def enc_uin(force=False):
    """音乐账号 id（encrypt_uin）。新版「我喜欢」的 disstid 是这个，不是 QQ 号。

    用 QQ 号当 disstid 时服务端只会返回一份 2021 年的公开旧快照（几十首），
    必须换成 encrypt_uin 才能拿到账号真实的完整「我喜欢」。
    """
    u = uin()
    if not force and _ENC['enc'] and _ENC['uin'] == u:
        return _ENC['enc']
    try:
        d = _diss_page(int(u or 0), 0, 1)
    except Exception:
        return ''
    di = d.get('dirinfo') or {}
    enc = str(di.get('encrypt_uin') or '')
    _ENC.update(uin=u, enc=enc, total=int(di.get('songnum') or 0))
    return enc


def liked(limit=None, page=100, progress=None):
    """「我喜欢」全量歌单（需要登录态）。返回 [{mid,name,singer,album}]"""
    if not logged_in():
        return []
    disstid = enc_uin() or int(uin() or 0)
    out, seen = [], set()
    begin, total = 0, None
    for _ in range(60):                      # 硬上限 6000 首，防死循环
        try:
            d = _diss_page(disstid, begin, page)
        except Exception:
            break
        lst = d.get('songlist') or []
        if total is None:
            total = int(d.get('total_song_num') or 0)
        for s in lst:
            mid = s.get('mid') or s.get('songmid') or ''
            if not mid or mid in seen:
                continue
            seen.add(mid)
            name = s.get('name') or s.get('songname') or ''
            singer = '/'.join(x.get('name') or '' for x in (s.get('singer') or []) if x.get('name'))
            alb = (s.get('album') or {}).get('mid') or ''
            out.append({'mid': mid, 'name': name, 'singer': singer, 'album': alb})
            _meta[mid] = {'name': name, 'singer': singer}
        begin += len(lst)
        if progress:
            try:
                progress(begin, total)
            except Exception:
                pass
        if not lst or len(lst) < page or (total and begin >= total):
            break
    if limit:
        out = out[:int(limit)]
    if total:
        _ENC.update(uin=uin(), enc=str(disstid), total=int(total))
    return out


_PAY = {}          # mid -> True/False（能否直接播，落盘缓存，避免每次同步都重探几百首）


def _pay_path():
    if not _cookie_path:
        return ''
    return os.path.join(os.path.dirname(_cookie_path), 'qq_pay.json')


def _pay_load():
    p = _pay_path()
    if not p or _PAY:
        return
    try:
        with open(p, 'r', encoding='utf-8') as f:
            d = json.load(f)
        if isinstance(d, dict):
            _PAY.update({str(k): bool(v) for k, v in d.items()})
    except Exception:
        pass


def _pay_save():
    p = _pay_path()
    if not p:
        return
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(_PAY, f)
    except Exception:
        pass


def playable_mids(mids):
    """批量判断哪些 mid 现在能取到播放地址（一次请求问 40 首，省往返）。

    判定口径与 play_url 一致：同样的 comm（带 qm_keyst 时按会员权限），
    同样问 320k/128k 两个档；有任意一档拿到 purl 就算能播。
    结果落盘缓存（qq_pay.json），全量 400+ 首同步时不用每回都重探。
    """
    out = set()
    mids = [m for m in mids if m]
    _pay_load()
    todo = [m for m in mids if m not in _PAY]
    for m in mids:
        if _PAY.get(m):
            out.add(m)
    u = uin()
    comm = {'uin': int(u or 0), 'format': 'json', 'ct': 19, 'cv': 0}
    key = _cookie.get('qm_keyst') or _cookie.get('qqmusic_key') or ''
    if key:
        comm.update({'qq': int(u or 0), 'authst': key,
                     'tmeLoginType': '1' if key.startswith('W_X_') else '2'})
    for i in range(0, len(todo), 40):
        chunk = todo[i:i + 40]
        files, fmap = [], {}
        for m in chunk:
            for pre, ext in (('C400', '.m4a'), ('M500', '.mp3')):
                fn = f'{pre}{m}{m}{ext}'
                files.append(fn)
                fmap[fn] = m
        body = {'req_0': {'module': 'music.vkey.GetVkey', 'method': 'UrlGetVkey', 'param': {
            'filename': files, 'guid': _guid(), 'songmid': [m for m in chunk for _ in range(2)],
            'songtype': [0] * len(files), 'uin': u, 'loginflag': 1, 'platform': '20'}},
            'comm': dict(comm)}
        got = set()
        try:
            j = _musicu(body)
        except Exception:
            continue
        infos = ((j.get('req_0') or {}).get('data') or {}).get('midurlinfo') or []
        for k, it in enumerate(infos):
            if (it or {}).get('purl'):
                fn = (it or {}).get('filename') or (files[k] if k < len(files) else '')
                if fn in fmap:
                    got.add(fmap[fn])
                    out.add(fmap[fn])
        for m in chunk:
            _PAY[m] = m in got
    if todo:
        _pay_save()
    return {m for m in mids if m in out}


def _musicu(body):
    data = json.dumps(body, ensure_ascii=False).encode('utf-8')
    raw = _req('https://u.y.qq.com/cgi-bin/musicu.fcg', data=data)
    return json.loads(raw.decode('utf-8', 'replace'))


def _guid():
    return ''.join(random.choice('0123456789abcdef') for _ in range(32))


# 播放品质优先级（越靠前越好，最高到 320k，避免 flac 大文件拖慢直播流）
_QUA = [('M800', '.mp3'), ('C600', '.m4a'), ('O600', '.ogg'), ('C400', '.m4a'),
        ('M500', '.mp3'), ('O400', '.ogg'), ('C200', '.m4a'),
        ('F000', '.flac'), ('O801', '.ogg'), ('O800', '.ogg')]


def play_url(mid):
    """取播放地址（官方 music.vkey.GetVkey / UrlGetVkey）。

    有 QQ 音乐 musickey（qm_keyst）时按会员/已购权限取高品质；
    没有 musickey 时按匿名权限来，免费歌能拿到 128–320k，付费歌返回 novip。
    返回 (url, err)：err = '' 成功 / 'novip' 无权限 / 'login' 未登录 / 'net' 网络错
    """
    u = uin()
    files = [f'{pre}{mid}{mid}{ext}' for pre, ext in _QUA]
    comm = {'uin': int(u or 0), 'format': 'json', 'ct': 19, 'cv': 0}
    key = _cookie.get('qm_keyst') or _cookie.get('qqmusic_key') or ''
    if key:
        comm.update({'qq': int(u or 0), 'authst': key,
                     'tmeLoginType': '1' if key.startswith('W_X_') else '2'})
    body = {
        'req_0': {'module': 'music.vkey.GetVkey', 'method': 'UrlGetVkey', 'param': {
            'filename': files, 'guid': _guid(), 'songmid': [mid] * len(files),
            'songtype': [0] * len(files), 'uin': u, 'loginflag': 1, 'platform': '20'}},
        'comm': comm,
    }
    try:
        j = _musicu(body)
    except Exception:
        return '', 'net'
    d = (j.get('req_0') or {}).get('data') or {}
    infos = d.get('midurlinfo') or []
    sip = d.get('sip') or []
    for it in infos:                      # 已按优先级排队，取第一个有 purl 的
        purl = (it or {}).get('purl') or ''
        if purl:
            base = sip[0] if sip else 'https://isure.stream.qqmusic.qq.com/'
            if not base.endswith('/'):
                base += '/'
            return base + purl, ''
    if not logged_in():
        return '', 'login'
    return '', 'novip'


_DETAIL = {}


def detail(mid):
    """歌曲详情：名字/歌手/专辑 mid（封面必须用专辑 mid，不能用歌曲 mid）。"""
    d = _DETAIL.get(mid)
    if d is not None:
        return d
    out = {'name': '', 'singer': '', 'album_mid': ''}
    try:
        j = _musicu({'req_0': {'module': 'music.pf_song_detail_svr',
                               'method': 'get_song_detail_yqq',
                               'param': {'song_mid': mid}},
                     'comm': {'uin': 0, 'format': 'json', 'ct': 24, 'cv': 0}})
        ti = ((j.get('req_0') or {}).get('data') or {}).get('track_info') or {}
        if ti.get('mid') or ti.get('name'):
            out['name'] = ti.get('name') or ti.get('title') or ''
            out['singer'] = '/'.join(s.get('name') or '' for s in (ti.get('singer') or [])
                                     if s.get('name'))
            out['album_mid'] = ((ti.get('album') or {}).get('mid') or '')
            if out['name']:
                _meta[mid] = {'name': out['name'], 'singer': out['singer']}
    except Exception:
        pass
    _DETAIL[mid] = out
    return out


def cover(mid):
    album = detail(mid).get('album_mid') or mid
    return f'https://y.gtimg.cn/music/photo_new/T002R300x300M000{album}.jpg'


# ───────── v2.16 歌词（KTV 逐句/逐字用）与 MV ─────────

_LYRIC = {}
_MVINFO = {}


def _lyric_dir():
    if not _cookie_path:
        return ''
    return os.path.join(os.path.dirname(_cookie_path), 'lyrics')


def lyric(mid):
    """QQ 音乐官方歌词（LRC 原文）。返回 {'lrc','trans'}；没有歌词返回空串。"""
    if not mid:
        return {'lrc': '', 'trans': ''}
    c = _LYRIC.get(mid)
    if c is not None:
        return c
    p = os.path.join(_lyric_dir(), mid + '.json') if _lyric_dir() else ''
    if p:
        try:
            with open(p, 'r', encoding='utf-8') as f:
                d = json.load(f)
            if isinstance(d, dict):
                _LYRIC[mid] = d
                return d
        except Exception:
            pass
    out = {'lrc': '', 'trans': ''}
    url = ('https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg?songmid=' + mid +
           '&format=json&nobase64=1&g_tk=5381&loginUin=0&hostUin=0'
           '&platform=yqq.json&needNewCode=0')
    try:
        d = json.loads(_req(url, referer='https://y.qq.com/portal/player.html')
                       .decode('utf-8', 'replace'))
        out['lrc'] = d.get('lyric') or ''
        out['trans'] = d.get('trans') or ''
    except Exception:
        pass
    if out['lrc'] and p:
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w', encoding='utf-8') as f:
                json.dump(out, f, ensure_ascii=False)
        except Exception:
            pass
    _LYRIC[mid] = out
    return out


def mv_vid(mid):
    """这首歌在 QQ 音乐里挂的官方 MV 的 vid（没有就返回空串）。"""
    if not mid:
        return ''
    info = _MVINFO.get(mid)
    if info is not None:
        return info.get('vid') or ''
    vid = ''
    try:
        j = _musicu({'req_0': {'module': 'music.pf_song_detail_svr',
                               'method': 'get_song_detail_yqq',
                               'param': {'song_mid': mid}},
                     'comm': {'uin': 0, 'format': 'json', 'ct': 24, 'cv': 0}})
        ti = ((j.get('req_0') or {}).get('data') or {}).get('track_info') or {}
        vid = str(((ti.get('mv') or {}).get('vid')) or '')
        nm = ti.get('name') or ''
        if not vid and nm:                 # 没有绑定 MV：按歌名+歌手搜一支，优先 live/演唱会版
            vid = _search_mv_vid(nm, '/'.join(s.get('name') or '' for s in (ti.get('singer') or [])))
    except Exception:
        vid = ''
    _MVINFO[mid] = {'vid': vid}
    return vid


def _search_mv_vid(name, singer):
    for q in ((name + ' ' + singer).strip(), name):
        try:
            j = _musicu({'comm': {'ct': 24, 'cv': 0, 'uin': int(uin() or 0), 'format': 'json'},
                         'req': {'module': 'music.search.SearchCgiService',
                                 'method': 'DoSearchForQQMusicDesktop',
                                 'param': {'num_per_page': 10, 'page_num': 1,
                                           'query': q, 'search_type': 3}}})
            lst = (((j.get('req') or {}).get('data') or {}).get('body') or {}).get('mv', {}).get('list') or []
            for it in lst:
                v = (it.get('vid') or it.get('mv_id') or '')
                if v:
                    return str(v)
        except Exception:
            continue
    return ''


def mv_url(vid):
    """把 MV 的 vid 换成可直接给 <video> 播的 mp4 地址（腾讯 mv 源）。"""
    if not vid:
        return ''
    for defn in ('shd', 'hd', 'sd'):
        try:
            raw = _req('https://h5vv.video.qq.com/getinfo?vids=' + vid +
                       '&platform=101001&charge=0&otype=json&defn=' + defn +
                       '&defnpayver=0&ehost=https%3A%2F%2Fy.qq.com',
                       referer='https://y.qq.com/').decode('utf-8', 'replace')
            d, _ = json.JSONDecoder().raw_decode(raw[raw.index('{'):])
            vi = ((d.get('vl') or {}).get('vi') or [{}])[0]
            host = ((((vi.get('ul') or {}).get('ui') or [{}])[0].get('url')) or '')
            fn = vi.get('fn') or ''
            key = vi.get('fvkey') or ''
            if host and fn and key:
                return host + fn + '?vkey=' + key
        except Exception:
            continue
    return ''
