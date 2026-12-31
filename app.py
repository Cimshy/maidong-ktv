"""麦动 KTV 电脑版 —— 桌面程序入口（exe）
把本地服务与 KTV 窗口合成一个进程：双击即启动，关窗口即退出。
打包：pyinstaller --onefile --windowed --name 麦动KTV app.py
"""
import os
import sys
import threading
import time
import urllib.parse
import urllib.request

APP_NAME = '麦动 KTV'
PORT = int(os.environ.get('MAIDONG_PORT', '7788') or 7788)
URL = f'http://127.0.0.1:{PORT}/'


def app_dir():
    """exe 所在目录（放 data/bin/config.json）；源码运行时为本文件目录。"""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def res_dir():
    """打包进 exe 的只读资源目录（web 前端）。"""
    return getattr(sys, '_MEIPASS', app_dir())


base = app_dir()
os.environ['MAIDONG_BASE'] = base
os.environ['MAIDONG_WEB'] = os.path.join(res_dir(), 'web')
sys.path.insert(0, res_dir())

# WebView2：允许无手势自动播放（上一首放完自动接下一首需要）
os.environ.setdefault('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS',
                      '--autoplay-policy=no-user-gesture-required')

import webview  # noqa: E402


def ping(timeout=1.0):
    try:
        with urllib.request.urlopen(URL + 'api/ping', timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


# v2.20 便携版：目标电脑上 7788 可能被别的程序占着，自动往后找一个空闲端口
def _port_free(p):
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(('127.0.0.1', p))
        return True
    except OSError:
        return False
    finally:
        s.close()


def pick_port():
    """7788 空闲就用 7788；被占用且不是本程序，就从 7789 往后找。"""
    global PORT, URL
    if ping() or _port_free(PORT):
        return
    for p in range(PORT + 1, PORT + 30):
        if _port_free(p):
            PORT = p
            URL = f'http://127.0.0.1:{p}/'
            os.environ['MAIDONG_PORT'] = str(p)
            return


# v2.20 便携版：目标电脑没装 WebView2 运行时的话，pywebview 根本起不来，先检测+引导安装
def webview2_installed():
    try:
        import winreg
    except Exception:
        return True
    guid = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
    paths = (r'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\\' + guid,
             r'SOFTWARE\Microsoft\EdgeUpdate\Clients\\' + guid)
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for sub in paths:
            try:
                with winreg.OpenKey(root, sub) as k:
                    pv = winreg.QueryValueEx(k, 'pv')[0]
                if pv and pv != '0.0.0.0':
                    return True
            except Exception:
                pass
    return os.path.isdir(r'C:\Program Files (x86)\Microsoft\EdgeWebView\Application')


def ensure_webview2():
    """没装就把 bin 目录里带的安装器跑一遍（需要管理员权限时会弹 UAC）。"""
    if webview2_installed():
        return True
    setup = os.path.join(base, 'bin', 'MicrosoftEdgeWebview2Setup.exe')
    import ctypes
    msg = ('本机缺少「Microsoft Edge WebView2 运行时」，麦动 KTV 的界面靠它渲染。\n\n'
           '点「确定」立即安装（需要联网/管理员权限时请允许），装好后重新打开麦动 KTV。\n'
           '也可手动下载：https://go.microsoft.com/fwlink/p/?LinkId=2124703')
    MB_YESNO = 0x04
    if not os.path.isfile(setup):
        ctypes.windll.user32.MessageBoxW(None, msg, '麦动 KTV', 0x40)
        return False
    if ctypes.windll.user32.MessageBoxW(None, msg, '麦动 KTV', MB_YESNO) != 6:
        return False
    try:
        import subprocess
        subprocess.run([setup, '/silent', '/install'], timeout=300)
    except Exception:
        pass
    ok = webview2_installed()
    if not ok:
        ctypes.windll.user32.MessageBoxW(
            None, 'WebView2 运行时仍不可用，请手动安装后重试。', '麦动 KTV', 0x30)
    return ok


def run_server():
    import server
    server.main()


def start_url():
    """支持 麦动KTV.exe --play 7300616 / --tab online / --online 3778678"""
    args = sys.argv[1:]
    q = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ('--play', '--tid') and i + 1 < len(args):
            q.append('tid=' + args[i + 1]); i += 2; continue
        if a == '--tab' and i + 1 < len(args):
            q.append('tab=' + args[i + 1]); i += 2; continue
        if a == '--online' and i + 1 < len(args):
            q.append('online=' + args[i + 1]); i += 2; continue
        if a.startswith('http'):
            return a
        i += 1
    return URL + ('?' + '&'.join(q) if q else '')


def theme_caption(win):
    """把 Windows 标题栏从白色改成与界面一致的紫色（Win11 DWM 属性）。"""
    log = []
    try:
        form = getattr(win, 'native', None)
        if form is None:
            return
        hwnd = int(form.Handle.ToInt64())
        log.append(f'hwnd={hwnd}')
    except Exception as e:
        log.append(f'no-native {e!r}')
        hwnd = None
    if hwnd:
        try:
            import ctypes

            def rgb(r, g, b):          # DWM 用 COLORREF：0x00BBGGRR
                return (b << 16) | (g << 8) | r

            dwm = ctypes.windll.dwmapi
            for attr, val in (
                    (20, 1),                       # DWMWA_USE_IMMERSIVE_DARK_MODE
                    (35, rgb(88, 26, 150)),        # DWMWA_CAPTION_COLOR 主紫
                    (36, rgb(255, 255, 255)),      # DWMWA_TEXT_COLOR 标题文字
                    (34, rgb(134, 60, 210)),       # DWMWA_BORDER_COLOR 边框提亮
            ):
                v = ctypes.c_int(val)
                hr = dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), attr,
                                               ctypes.byref(v), ctypes.sizeof(v))
                log.append(f'attr{attr}:hr={hr}')
        except Exception as e:
            log.append(f'dwm {e!r}')
    if os.environ.get('MAIDONG_LOG'):
        try:
            with open(os.path.join(base, 'theme_log.txt'), 'w', encoding='utf-8') as f:
                f.write('\n'.join(log) + '\n')
        except Exception:
            pass


def web_cookie_login(main_win_holder):
    """v2.11：打开网页版 y.qq.com 登录窗口，等 cookie 里出现 qm_keyst，
    就把它交给本地服务存下来（这样才能拿到绿钻/付费曲的播放地址）。

    扫码登录给的是 QQ 互联 p_skey，官方取流只放免费曲；网页版登录才会拿到
    QQ 音乐自己的 qm_keyst，实测同一账号「我喜欢」可播曲数 3 → 56。
    """
    try:
        w = webview.create_window('QQ 音乐网页登录（登录后自动回填，无需关闭）',
                                  'https://y.qq.com/', width=1160, height=800)
    except Exception:
        return

    def watch():
        t0 = time.time()
        saved = False
        while time.time() - t0 < 240:
            time.sleep(2)
            try:
                ck = w.evaluate_js('document.cookie') or ''
            except Exception:
                ck = ''
            if 'qm_keyst=' in ck or 'qqmusic_key=' in ck:
                try:
                    q = urllib.parse.quote(ck, safe='')
                    urllib.request.urlopen(
                        f'http://127.0.0.1:{PORT}/api/qq/webcookie?ck=' + q, timeout=10).read()
                    saved = True
                except Exception:
                    pass
                break
        try:
            w.destroy()
        except Exception:
            pass
        win = main_win_holder.get('win')
        if win is not None:
            try:
                js = ("try{if(window.qqRefreshKey)qqRefreshKey(%s);}catch(e){}"
                      % ('true' if saved else 'false'))
                win.evaluate_js(js)
            except Exception:
                pass

    threading.Thread(target=watch, daemon=True).start()


def main():
    if not ensure_webview2():
        return
    pick_port()

    # 便携版：数据目录可能没跟着拷过来，先把结构补齐（能跑起来，只是缺的内容为空/不可用）
    for d in ('data', os.path.join('data', 'lyrics'), os.path.join('data', 'qq_cover'),
              os.path.join('data', 'downloads'), os.path.join('data', 'online_cache'), 'bin'):
        try:
            os.makedirs(os.path.join(base, d), exist_ok=True)
        except Exception:
            pass

    missing = []
    if not os.path.isfile(os.path.join(base, 'bin', 'ffmpeg.exe')):
        missing.append('bin\\ffmpeg.exe（转封装用）')
    if not os.path.isfile(os.path.join(base, 'data', 'search.db')):
        missing.append('data\\search.db（曲库检索库）')
    if missing:
        webview.create_window('启动失败', html=(
            '<body style="background:#0b0614;color:#f3e8ff;font-family:Segoe UI,Microsoft YaHei;'
            'padding:40px;line-height:2"><h2>缺少文件，无法启动</h2>'
            '<p>请把整个 <b>麦动KTV</b> 文件夹一起拷贝，不要只拷 exe。缺少：</p><ul>'
            + ''.join(f'<li>{m}</li>' for m in missing) +
            '</ul><p>当前目录：' + base + '</p></body>'),
            width=680, height=360)
        webview.start()
        return

    if not ping():
        threading.Thread(target=run_server, daemon=True).start()
        deadline = time.time() + 25
        while time.time() < deadline and not ping():
            time.sleep(0.3)

    win = webview.create_window(
        APP_NAME, start_url(),
        width=1500, height=940, min_size=(1100, 680),
        background_color='#0B0614', text_select=False, confirm_close=False,
    )

    holder = {'win': win}
    try:                                   # 让服务端能开「网页登录」窗口
        import server as _srv
        _srv.QQ_WEBLOGIN = lambda: web_cookie_login(holder)
    except Exception:
        pass

    def on_start():
        time.sleep(0.6)
        try:
            win.maximize()
        except Exception:
            pass
        theme_caption(win)
        if os.environ.get('MAIDONG_EVAL'):
            def ev():
                time.sleep(8)
                try:
                    win.evaluate_js(os.environ['MAIDONG_EVAL'])
                except Exception:
                    pass
            threading.Thread(target=ev, daemon=True).start()
        if os.environ.get('MAIDONG_PROBE'):
            def probe(tag):
                js = ("(function(){var v=document.getElementById('video');"
                      "if(!window.__micTried){window.__micTried=1;window.__mic='pending';"
                      "navigator.mediaDevices.getUserMedia({audio:true}).then(function(s){"
                      "window.__mic='ok';s.getTracks().forEach(function(t){t.stop()})})"
                      ".catch(function(e){window.__mic='err:'+e.name});}"
                      "return JSON.stringify({tag:'" + tag + "',err:v.error&&v.error.code,"
                      "rs:v.readyState,ns:v.networkState,paused:v.paused,cur:v.currentTime,"
                      "dur:v.duration,needtap:document.body.classList.contains('needtap'),"
                      "fs:document.body.classList.contains('fs'),"
                      "full:!!document.fullscreenElement,mic:window.__mic});})()")
                try:
                    out = win.evaluate_js(js)
                    with open(os.path.join(base, 'probe.txt'), 'a', encoding='utf-8') as f:
                        f.write(str(out) + '\n')
                except Exception as e:
                    with open(os.path.join(base, 'probe.txt'), 'a', encoding='utf-8') as f:
                        f.write('ERR ' + repr(e) + '\n')
            def loop():
                for i in range(1, 7):
                    time.sleep(4)
                    probe(f't{i * 4}s')
            threading.Thread(target=loop, daemon=True).start()

    # private_mode=False：WebView2 用常驻配置目录，网页登录一次记一辈子（下次自动回填密钥）
    webview.start(on_start, debug=False, private_mode=False)


if __name__ == '__main__':
    main()
