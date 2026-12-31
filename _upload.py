import base64, json, os, subprocess, urllib.request, urllib.error

REPO = 'Cimshy/maidong-ktv'
ROOT = r'C:\Users\29674\Doubao\chats\2026-12-27\new-chat\maidong-ktv-github'
TOKEN = subprocess.run(['gh', 'auth', 'token'], capture_output=True, text=True).stdout.strip()
API = 'https://api.github.com'


def call(method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API + path, data=data, method=method)
    req.add_header('Authorization', 'Bearer ' + TOKEN)
    req.add_header('Accept', 'application/vnd.github+json')
    req.add_header('Content-Type', 'application/json')
    req.add_header('User-Agent', 'maidong-uploader')
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        raise SystemExit(f'{method} {path} -> {e.code} {e.read()[:300]!r}')


files = []
for dirpath, dirnames, filenames in os.walk(ROOT):
    dirnames[:] = [d for d in dirnames if d != '.git']
    for fn in filenames:
        full = os.path.join(dirpath, fn)
        rel = os.path.relpath(full, ROOT).replace('\\', '/')
        files.append((rel, full))
files.sort()
print('文件数', len(files))

# 空仓库不能直接建 blob，先放一个占位文件拿到初始 commit，再基于它提交完整树
try:
    call('GET', f'/repos/{REPO}/commits/main')
    parent = call('GET', f'/repos/{REPO}/git/ref/heads/main')['object']['sha']
except SystemExit:
    init = call('PUT', f'/repos/{REPO}/contents/README.md',
                {'message': 'init', 'content': base64.b64encode(b'# maidong-ktv\n').decode()})
    parent = init['commit']['sha']
print('parent', parent[:8])

tree = []
for rel, full in files:
    blob = call('POST', f'/repos/{REPO}/git/blobs',
                {'content': base64.b64encode(open(full, 'rb').read()).decode(),
                 'encoding': 'base64'})
    tree.append({'path': rel, 'mode': '100644', 'type': 'blob', 'sha': blob['sha']})
    print('  blob', rel, blob['sha'][:8])

t = call('POST', f'/repos/{REPO}/git/trees', {'tree': tree})
c = call('POST', f'/repos/{REPO}/git/commits',
         {'message': '麦动 KTV 电脑版 v2.20：KTV 歌词 + 原唱 MV + QQ 音乐取源 + 便携打包',
          'tree': t['sha'], 'parents': [parent]})
print('commit', c['sha'])
try:
    call('POST', f'/repos/{REPO}/git/refs', {'ref': 'refs/heads/main', 'sha': c['sha']})
    print('ref created: main')
except SystemExit as e:
    if '422' in str(e):
        call('PATCH', f'/repos/{REPO}/git/refs/heads/main', {'sha': c['sha'], 'force': True})
        print('ref updated: main')
    else:
        raise
