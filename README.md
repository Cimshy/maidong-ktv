# 麦动 KTV（电脑版）

把手机 KTV App 的曲库和玩法搬到 Windows 桌面上的一套自用 KTV：本地服务（纯 Python 标准库）+ WebView2 前端窗口 + ffmpeg 实时转封装，双击即用，自带 KTV 歌词、原唱 MV、QQ 音乐账号取源、手机扫码点歌。

> 本项目仅用于个人在家练歌/自娱，所有音源都走你本人登录的账号，请勿用于任何商业用途或二次分发音乐内容。

## 直接下载（Windows 便携版）

到 [Releases](https://github.com/Cimshy/maidong-ktv/releases/latest) 下载 `maidong-ktv_v2.20_portable_win64.zip`（约 272MB），解压后双击 `麦动KTV.exe` 即可，**不需要装 Python 或任何依赖**。

- 解压后 `麦动KTV.exe`、`bin\`、`data\` 必须放在同一层目录，不要只拷 exe
- 首次运行若提示缺少「Microsoft Edge WebView2 运行时」，点确定自动安装（Win10 21H2 之后 / Win11 一般自带）
- 7788 端口被占用会自动换端口；QQ 音乐登录态属于本机数据，换电脑后重新扫码登录一次

## 功能

- **曲库检索**：本地 SQLite 曲库（可选），支持按歌名/歌手搜索、分类、常唱、收藏
- **点歌与队列**：右侧面板点歌入队、「已点」抽屉支持搜索过滤与单条删除、唱完自动接下一首
- **播放**：ffmpeg 边下边转封装成 fragmented mp4，`<video>` 直接播放，进度/暂停/切歌/重唱/调音/伴唱切换
- **KTV 歌词**：LRC 解析后按时间擦亮（黄→青渐变），一左一右两行错开（当前句靠左、下一句靠右），自动过滤「词：/曲：/编曲：」等非演唱行
- **原唱 MV / 演唱会画面**：取 QQ 音乐绑定的 MV，静音叠在音频流上层，`timeupdate` 里做 ±0.7s 对齐
- **QQ 音乐取源**：扫码登录 / 网页版 y.qq.com 登录（拿 `qm_keyst`，绿钻会员曲也能取地址），「我喜欢」整单同步进已点
- **评分 / 音准线**：麦克风实时音高检测，跟歌词算音高打分
- **扫码点歌**：局域网内手机扫码进点歌页，真二维码由服务端生成 PNG 返回
- **便携**：单文件 exe，端口被占用自动避让，缺 WebView2 运行时自动引导安装

## 目录结构

```
app.py         桌面入口：起本地服务 + 开 WebView2 窗口 + 标题栏主题色 + 网页版登录窗口
server.py      本地 HTTP 服务：曲库检索、取歌地址、/stream 转封装、歌词、MV、二维码、点赞队列
qqmusic.py     QQ 音乐：扫码登录、cookie 持久化、取 vkey、歌词/MV 接口、我喜欢（encrypt_uin 分页）
web/           前端（无框架，原生 JS）
  index.html
  app.css
  app.js
  icons/
使用说明.txt    给使用者看的拷贝/登录/常见问题
```

## 运行（源码方式）

```bash
pip install pywebview segno
# ffmpeg.exe / ffprobe.exe 放到 bin/ 下（Windows 版静态构建）
python app.py
```

默认服务地址 `http://127.0.0.1:7788`，可用环境变量 `MAIDONG_PORT` 覆盖端口。

## 打包成单文件 exe

```bash
pyinstaller --noconfirm --clean --onefile --windowed --name "麦动KTV" ^
  --icon maidong.ico --add-data "web;web" ^
  --collect-all webview --collect-all clr_loader --collect-all pythonnet ^
  --hidden-import webview.platforms.edgechromium --hidden-import segno app.py
```

打包后把 `dist\麦动KTV.exe` 与 `bin\`（ffmpeg、ffprobe）、`data\`（曲库/缓存）放在同一目录即可分发。

## 数据与隐私

- 登录态、曲库、缓存全部放在程序目录下的 `data/`，**不在仓库里**（见 `.gitignore`）
- 换机器后重新扫码登录一次 QQ 音乐即可，`data/qq_cookie.json` 不会随代码分发
- 不收集任何上报数据，服务默认只监听 `127.0.0.1`（需要手机点歌时在 `config.json` 里打开 `lan`）

## 已知限制

- QQ 官方 MV 片源自带居中硬字幕，会和底部歌词并存，可用播放页右下「词」「MV」开关取舍
- 会员曲能否取到地址取决于账号权限与版权，取不到的会在队列里标「会员」并自动跳过
- 仅支持 Windows（依赖 WebView2 运行时）

## License

个人自用项目，未做开源授权声明；如需引用请先联系作者。
