# 开发状态报告 · 网页版对齐（路线 A → 路线 B/D）

生成时间：2026-11-06 · 分支：`feature/rar-cbr-support`（`8b22bb7`）
状态：9 个 commit 已全部推送；**PR #7 已开** → https://github.com/garyliu-seismic/ImageViewer/pull/7
（base `garyliu-seismic:main` @ `879d383` · 6 commits · 27 files · +6578/−444 · mergeable=clean）

---

## 1. 这轮做了什么（一句话）

给网页版 `image-viewer.html` 补齐了桌面版的「看图/漫画」主线（路线 A），并加了本地后端
`web_backend.py`（路线 B/D 第一阶段），使网页版额外支持 **rar/cbr、PDF、磁盘路径打开、
服务端缩略图、与桌面版共享进度**。全量测试 354 项绿。

---

## 2. 文件清单

### 新增
| 文件 | 行数 | 作用 |
|---|---|---|
| `web_backend.py` | 734 | 本地后端：`/api/ping ls archive data thumb pdf pdfpage progress`；只绑 127.0.0.1 + 随机 token + 媒体扩展名白名单 |
| `启动网页版.bat` | 10 | 一键起后端并开浏览器 |
| `tests/test_web_backend.py` | 602 | 后端 36 项（含安全边界、rar 语料、进度隔离） |
| `tests/web_core.test.mjs` | 232 | IVCore 纯逻辑 14 项，期望值取自 `viewer_core.py` / `media_source.py` |
| `tests/web_e2e.mjs` | 955 | **file:// 模式**真 Chrome + CDP，122 项断言 |
| `tests/web_backend_e2e.mjs` | 372 | **后端模式**真 Chrome + 真后端，40 项（rar/cbr/PDF/磁盘路径/共享进度） |
| `tests/web_demo_check.mjs` | 171 | 用真实样本走真人路径，22 项 |
| `tests/make_web_fixtures.py` | 161 | 生成 zip/cbz/zip64/GBK/**手拼 RAR3**/mini PDF 样本 |
| `tests/make_web_demo.py` | 130 | 生成 `网页版测试样本/`（17 页漫画 + cbz + GBK zip + 6000×900 + tif/pdf/rar） |
| `网页版对齐评估.md` | — | 可行性评估 + 两轮落地记录（含实测浏览器约束表） |

### 修改
| 文件 | 变化 | 说明 |
|---|---|---|
| `image-viewer.html` | 807 → 2287 行 | 章节/zip·cbz/双页/日漫/对比/裁白边/纸质/断点续读/跳页/自动翻页/缩放滑块/详情/状态栏/快捷键；后端模式（磁盘路径浏览器、rar/pdf、服务端缩略图、共享进度） |
| `image_viewer.py` | +38 行 | 菜单「文件 → 网页版（本地服务…）」、`open_web_server()`、`_on_close` 里停后端 |
| `media_source.py` | +29 行 | 新增 `is_junk()`，`media_files_in` / `build_zip_chapters` 过滤 `__MACOSX`、`.DS_Store`、`Thumbs.db`（**桌面版也受益**） |
| `tests/test_media_source.py` | +35 行 | 垃圾过滤的回归测试 |
| `ImageViewer.spec` | 1 行 | `hiddenimports` 加 `web_backend` |
| `README.md` / `.gitignore` | — | 网页版小节重写 + 后端用法；忽略生成物（样本目录、预览图） |

---

## 3. 测试怎么跑 / 当前状态

```bash
python tests/make_web_fixtures.py && python tests/make_web_demo.py   # 先出样本（首次）

python -m unittest discover -s tests -q   # 149 OK   桌面版 + 后端
python tests/smoke_test.py                #   7 OK   桌面版 GUI 冒烟（需图形环境）
node --test tests/web_core.test.mjs       #  14 pass 纯逻辑对拍
node tests/web_e2e.mjs                    # 122 pass file:// 模式
node tests/web_demo_check.mjs             #  22 pass 真实样本
node tests/web_backend_e2e.mjs            #  40 pass 后端模式（rar/cbr/PDF/进度）

SHOT=1 node tests/web_e2e.mjs             # 生成 网页版预览.png
SHOT=1 node tests/web_backend_e2e.mjs     # 生成 网页版预览-后端阅读.png / -磁盘路径.png
```
最后一次全量运行：**149 + 7 + 14 + 122 + 22 + 40 = 354 项，全绿，0 失败 0 跳过**。
Node ≥ 21（自带 WebSocket/fetch，无需 npm 安装）；浏览器测试会自动找 Chrome/Edge，可用 `CHROME=` 覆盖。

---

## 4. 关键决策与实测约束（别再重新踩一遍）

在本机 Chrome 156 用 headless + CDP 实测过，不是查资料：

| 事实 | 影响 |
|---|---|
| `file://` 是 secure context，`showDirectoryPicker` 可用（需用户手势） | 手动选目录 OK；**自动恢复上次目录不行** |
| `file://` 下 `fetch('兄弟文件')` = **Failed to fetch** | 不能加载外部 .js/.wasm/模型 → 依赖只能内联或走后端 |
| `file://` 下 IndexedDB `open()` 不 resolve | 存不了目录句柄 → 纯浏览器模式进度靠 localStorage |
| `localStorage` 在 file:// 可用 | 断点续读、UI 偏好、最近路径都存这 |
| `DecompressionStream('deflate-raw')` 可用 | **zip/cbz 零依赖纯 JS 解压** |
| `Worker(blobURL)` 可用 | 重活可以丢 Worker（目前没用到，裁边用降采样扫描已够快） |
| `playbackRate` 上限 **16**（17 抛异常） | 网页版做视频时倍速不如 VLC 的 60× |
| `canPlayType`：h264/mkv(h264+aac)/webm/vp9/flac/mp3/aac = probably；**ac3/avi/wmv/flv/mp2t/hevc = 空** | 视频格式覆盖不到 VLC 的一半 |
| Chrome **不解 TIFF / HEIC** | 网页版明确提示「用桌面版」，别当 bug 报 |
| CDP `DOM.setFileInputFiles` **拒绝** `webkitdirectory` 输入框（files.length=0） | 目录选择器路径改用假 `FileSystemDirectoryHandle` / 假 FileList 测（见 `web_e2e.mjs` [16]/[20]） |
| 无 UDP 组播 / 无监听端口 / 不能起进程 | DLNA 投屏、AList 管理、SSDP 只能留在桌面版 |

其它设计取舍：

- **进度 key 统一正斜杠绝对路径**（后端模式）→ 和桌面版 `filedialog` 返回形式一致，两边进度真互通。
- 纯浏览器模式的 key = `书名 + 页数 + 相对路径采样 hash`（**故意不含文件大小**：FSA 选型是惰性的，size 未知，用 size 会让同一本书两种入口 key 不一致）。
- 后端 `CONFIG_PATH` 支持 `IV_CONFIG` 环境变量覆盖 —— 测试用它指到临时文件，**绝不写用户真实 `image_viewer.json`**。
- 换页时 `fit_mode == custom` 复位成 `window`、双击 = `custom→window / 否则 actual`：这两条是**故意照抄桌面版**（哪怕看着别扭），不是 bug。
- 裁白边用亮度 `0.299R+0.587G+0.114B` 比 240，和 Pillow `convert("L")` 一致（米色纸底 #f7f4ec 因此能被正确裁掉）。
- PDF 渲染 `scale=2`，等于桌面版 `_render_pdf_page(scale=2.0)`。
- `.cbr` 测试样本是**纯 Python 手拼的合法 RAR3（stored）**，`rarfile` 和 7-Zip 都能解；真实压缩 RAR 用 `rarfile` 语料（RAR3 solid / RAR5 / 子目录）覆盖。

---

## 5. 本轮测试抓出并修掉的 bug（共 11 个）

网页版侧：
1. `scanDir` 递归只走到**第一个**子目录就停 → 后面的章节全丢
2. `decidePair` 某些分支不解码当前页 → 单页显示时 `<img>` 是 0×0（看不见图）
3. `closeBook` 立即 revoke objectURL → 打断正在加载的图
4. 缩略图用全尺寸 `<img>` → 几百页内存爆（改 IntersectionObserver + 小 canvas + objectURL LRU 上限 8）
5. `Intl.Collator` 按拼音排中文（第二章 < 第一章）→ 改成码位排，和 Python `natural_key` 对拍
6. 裁白边按「任一通道」判白 → 改亮度
7. 图片被工具栏/缩略图条/状态栏盖住 → `#viewport` 按 UI 实际高度缩进（隐藏 UI / 全屏时归零）
8. 工具栏溢出出滚动条 → 缩文案、窄屏隐滑块、跳页改成点页码
9. 后端模式：`ARCHIVE_EXTS` 不含 rar/cbr；`classify` 只看扩展名误杀 PDF 页；`makePage` 丢 `spath` 导致服务端缩略图没用上；`markBackendUi` 依赖进度往返；路径弹窗打开后不收起

桌面版/共享侧（**这些是老 bug，现在两版一起修了**）：
10. `__MACOSX/._x.png`、`.DS_Store`、`Thumbs.db` 会被当成一页/一个假章节
11. 压缩包内非图片条目不进 `skipped`，「跳过了什么」在详情里看不到

---

## 6. 还没做（按性价比排序 · 2026-11-06 更新）

> 手机访问 & VLC 已在第 10 节落地，不在待办里了。

1. **网盘前端 UI**（后端已就绪）：`/api/remote/config|ls|data|thumb|local|disconnect` 全部实现，
   `tests/fake_webdav.py` 带动 10 项测试；只差前端入口（凭据弹窗 + 目录浏览，可复用 🖧 路径浏览器组件）。
   **下一步首选这里** —— 纯前端，后端零改动。
2. **网页版视频播放器**：`/api/data` 已支持 Range，`<video src="/api/data?path=x.mp4">` 理论上直接能播；
   要补格式探测提示、倍速上限 16×、seek 缩略图。**手机看视频已可用 VLC + `/api/m3u` 绕过，优先级下调。**
3. **tif / heic**：浏览器不解；后端有 Pillow 但只用来出缩略图。可加一个 `/api/pageimg`（像 `/api/pdfpage`
   那样渲染成 PNG，约 20 行），网页版就能看 tif。
4. **字幕**：`/api/caption/*` 复用 `caption_engine.py`（浏览器出 PCM → 后端识别 → 回文字轨）。依赖视频先做。
5. **投屏**：`/api/cast` 复用 `dlna_cast.LocalMediaServer`（已绑 `0.0.0.0` + Range，是最接近现成的一步）。
6. **Jellyfin/Emby + AList**：后端目前只有 WebDAV（`grep jellyfin\|alist web_backend.py` = 0）。
7. **exe 打包验证**：`web_backend` 已进 `hiddenimports`，但没跑过 PyInstaller 验证；
   且 `image_viewer.py` **没有** `--serve` 命令行入口（`web_backend.py` 文档里那句
   `python image_viewer.py --serve` 是错的），`启动网页版.bat` 依赖 PATH 里有 python。
   要做：加 `--serve/--serve-lan` → bat 回退到 exe → 跑一次 PyInstaller。约 40 分钟。
8. 小尾巴：上传目录 `%TEMP%\iv-uploads` 只增不删；拖拽开 rar 的路径没有 e2e 覆盖（只测了 `#zipInput`）；
   网页版没有「最近打开」。

---

## 7. 提交记录（3 个 commit）

改动跨 3 个关注点，按下面拆成 3 个 commit（已执行，分支 `feature/rar-cbr-support`）：

```bash
git add .gitattributes media_source.py tests/test_media_source.py
git commit -m "fix: 过滤 __MACOSX/.DS_Store/Thumbs.db，不再变成假章节（桌面版+网页版共用逻辑）"

git add web_backend.py 启动网页版.bat ImageViewer.spec image_viewer.py \
        tests/test_web_backend.py tests/make_web_fixtures.py tests/fixtures
git commit -m "feat: 新增本地后端 web_backend.py（rar/cbr・PDF・磁盘路径・服务端缩略图・共享进度）"

git add image-viewer.html tests/web_core.test.mjs tests/web_e2e.mjs tests/web_backend_e2e.mjs \
        tests/web_demo_check.mjs tests/make_web_demo.py README.md .gitignore 网页版对齐评估.md STATUS.md
git commit -m "feat(网页版): 对齐桌面版看图主线 + 后端模式解锁 rar/cbr 与 PDF"

git push origin feature/rar-cbr-support
```
注意：`网页版测试样本/`、`网页版预览*.png` 是生成物（已进 `.gitignore`）。
`tests/fixtures/` 只有 18KB 但**入库**了 —— `web_backend_e2e.mjs` 没有 `sample.cbr` 会直接报错，
入库后 `node tests/*.mjs` 在新克隆上开箱可跑（不跑 Python 生成脚本也行）。
`.gitattributes` 把 fixtures 标成 `-text`：`sample.pdf` 里是绝对字节偏移的 xref 表，
被 `core.autocrlf=true` 换成 CRLF 会损坏（PyMuPDF 能自愈，别的解析器不一定）。

---

## 8. 5 分钟验收清单（下次接手先跑这个）

```bash
python tests/make_web_fixtures.py && python tests/make_web_demo.py
python -m unittest discover -s tests -q          # 期望 149 OK
node tests/web_backend_e2e.mjs                   # 期望 40 通过 0 失败
python web_backend.py                            # 浏览器自动打开
```
打开后手点：
- 工具栏应有 **🖧 磁盘路径**；状态栏右侧写「本地后端已连接：rar/cbr、PDF…」
- 磁盘路径 → 粘 `tests\fixtures\sample.cbr` → 应出 4 页 / 3 章节，能翻页、双页、`C` 去边
- 磁盘路径 → 粘 `tests\fixtures\sample.pdf` → 3 页，尺寸是 600×800 的 2 倍（1200×1600）
- 读到第 3 页 → 打开**桌面版** → 同一本 cbr 的进度应出现在 `image_viewer.json`（key 是正斜杠绝对路径）
- 关掉 `python web_backend.py`（Ctrl+C）→ 桌面版菜单里再点「网页版」应能重新起（端口会变）

---

## 9. 后续补丁（第 3 个 commit 之后）

**补丁 A · 网页版 rar/cbr 入口补齐**（用户实测「rar 还是不支持」后定位）

问题不在后端：运行中的后端 `/api/ping` 报 `rar: true`，`/api/archive?path=xxx.cbr`
能正常列出条目。是入口只有「🖧 磁盘路径」一条 —— `📦 压缩包` 按钮/拖拽走的是纯 JS zip 解析，
而后端 `/api/upload` 虽然早就写了，前端从没调用过。

- `image-viewer.html`：新增 `uploadFile / canServeFile / openViaBackend`；
  `📦` 按钮、`🖼 图片`（单选）、拖拽三条路径在 `BE.on && caps.rar/pdf` 时先上传再按路径打开；
  `file://` 模式行为不变（提示「需要本地后端」）；`accept` 在后端模式下放宽到 `.rar/.cbr/.pdf`
- 文案：开始页/帮助表格里「PDF、rar·cbr 请用桌面版」已过期，改成「需连本地后端」
- 测试：`web_backend_e2e.mjs` +5（[8] 真实 .cbr 走 `#zipInput` → 上传 → 4 页/3 章/渲染 OK/accept）；
  `web_e2e.mjs` +3（[21b] file:// 下选 .cbr 必须明确提示，不静默失败）
- 顺手修掉 `web_backend_e2e.mjs` [1] 的偶发假阴性（等 `has-backend` 再断言）

**补丁 B · 修上一轮遗留的红灯**（提交时 `tests/test_web_backend.py` 里那张 WebDAV 测试表）

- `http_get` 返回三元组，新测试却按二元组解包（6 处）
- 测试类里 `cls.p1/cls.cbz/...` 被 `FixtureCase.setUp` 的同名实例属性遮住（拿到的是路径字符串），
  改名 `FIX_*`
- `remote_source.list_dir_strict(media_only=False)` 用了没 import 的 `ARCHIVE_EXTS/PDF_EXTS` → NameError；
  同时 `other`（txt/exe）不该进列表
- `web_backend._api`：本地扩展名白名单误伤了网盘路径（`/dav` 是目录，没有扩展名）→ 只对
  `LOCAL_PATH_ROUTES` 生效
- `tests/fake_webdav.py` PROPFIND 的 href 拼接少了个 `/`（`/dav漫画`）
- 测试里 URL 已含 `%E6` 这类转义，再拿 `%` 拼 `size=` 会报 `not enough arguments`

全量：**159 + 7 + 14 + 125 + 22 + 45 = 372 项，全绿**。

---

## 10. 补丁 C · 手机访问 + VLC（局域网）

目标：手机/平板同 Wi-Fi 能用网页版；视频交给 VLC（绕开浏览器 codec 与 16× 倍速上限）。

- `web_backend.serve(..., lan=True)` 绑 `0.0.0.0`，新增 `lan_ip()`；`capabilities()` 多返回 `lan / lan_url`
- CLI `--lan` + `启动网页版(局域网).bat`；桌面版菜单新增「网页版（局域网，手机可访问）...」
- 启动时打印局域网 URL + token + 二维码（`pip install qrcode`；终端用 ASCII `##` 画，
  PNG 另存 `%TEMP%\iv-web-qr.png` 并自动弹出，避免 GBK 控制台把 █ 打成崩）
- 新接口 `GET /api/m3u?path=<目录|单文件|压缩包>&t=<token>` → 标准 `#EXTM3U`，
  条目 URL 用请求的 `Host` 拼绝对地址（手机访问时就是局域网 IP），压缩包条目走 `entry=` 参数；
  只收 image/video/audio（PDF 页是给浏览器的，不进 VLC）
- 前端：`I` 详情多一行「手机 / VLC 播放列表」（点一下复制，含 `execCommand` 兜底 —— 局域网 http 不是 secure context）；
  状态栏显示「局域网 192.168.x.x:PORT」
- 修一个真 bug：`print("⚠ …")` 在 GBK 控制台上 `UnicodeEncodeError` 直接让后端退出 → 统一走 `_safe_print()`

验证：`163 + 7 + 14 + 125 + 22 + 52 = 383 项全绿`；实测 `--lan` 下从 `192.168.1.75:18999`
能打开页面、`/api/ping` 报 `lan=true`、`/api/m3u` 里每条 URL 都是该 IP 且能取到图。

---

## 11. 交接（下次从这里开始）

**仓库状态**

```bash
分支 feature/rar-cbr-support @ 8b22bb7，工作区干净，与 origin 同步
PR #7 open / mergeable=clean → https://github.com/garyliu-seismic/ImageViewer/pull/7
```

**跑测试**（Node ≥ 21，Chrome/Edge 自动找；缺样本先跑两个 make_ 脚本）

```bash
python tests/make_web_fixtures.py && python tests/make_web_demo.py
python -m unittest discover -s tests -q          # 163 OK
python tests/smoke_test.py                       #   7 OK（需图形环境）
node --test tests/web_core.test.mjs              #  14 pass
node tests/web_e2e.mjs                           # 125 pass（file://）
node tests/web_demo_check.mjs                    #  22 pass（真实样本）
node tests/web_backend_e2e.mjs                   #  52 pass（后端模式，含上传 / m3u）
# 合计 383
```

**常用启动**

```bash
python web_backend.py                 # 仅本机（127.0.0.1，随机端口）
python web_backend.py --lan           # 局域网：手机/VLC 可访问，终端出二维码
双击 启动网页版.bat / 启动网页版(局域网).bat
桌面版菜单：文件 → 网页版（本地服务…）/ 网页版（局域网，手机可访问）…
```

**已经踩过的坑（别再踩）**

- Windows 控制台是 GBK：`print` 里不能有 emoji / `█`，否则 `UnicodeEncodeError` 直接把后端打挂 → 用 `_safe_print()`
- `core.autocrlf=true` + 无 `.gitattributes` 会把 `tests/fixtures/sample.pdf` 的 xref 偏移换行改坏
- 本机多网卡（WSL `172.24.x`、WireGuard `10.0.0.2`、WLAN `192.168.1.x`）：`lan_ip()` 一般取对，但开全隧道 VPN 后要手动拼 URL
- `tests/fixtures/` 已入库（18KB），但 `网页版测试样本/`、`网页版预览*.png`、`web_backend.log/.pid` 都在 gitignore 里


---

## 12. 视频播放 Phase 1（`feature/iv-video`，2026-11-13）

**做了什么**
- 后端 `/api/data` 改成流式 + 真 HTTP Range：无 Range 回 200；`Range: bytes=a-b / a- / -N` 回 206 + `Content-Range`；
  越界 / 非法回 416 + `Content-Range: bytes */size`；永远带 `Accept-Ranges: bytes`。不再把整段读进内存。
  视频 Content-Type 显式映射（mp4/m4v/webm/ogv/mov/mkv/avi…，`VIDEO_MIME`）。`?range=bytes=a-b` 旧写法仍兼容。
- `media_source.VIDEO_EXTS` 补上 `.ogv`（桌面版也受益）。仍然只能读白名单扩展名，token 校验不变。
- 新接口 `/api/subtitle?path=<视频>`（列同主名旁挂字幕 .srt/.vtt/.ass/.ssa）、`&name=` 取字节（只能取列出来的纯文件名，防穿越）。
- 新接口 `/api/videoresume`（GET/PUT）：续播点写桌面版同一个 `_video_resume_`（key = 规范化绝对路径，值 = 毫秒，开头 / 结尾 3 秒不记），没有新建存储。
- 前端：全屏播放层 `#vplayer`（`<video controls playsinline>`）：倍速、画中画（浏览器支持才显示）、上一个 / 下一个（同目录视频当播放列表）、
  字幕下拉 / 载入本地字幕 / 字幕大小；`canPlayType` 判断 + `error` 事件给中文提示（"仍然尝试播放"可绕过 canPlayType 误判）。
- 入口：后端「按磁盘路径打开」里点视频文件；路径框输入视频路径；打开只含视频的目录；拖放 / 「图片/视频」按钮选本地视频（blob URL，不上传后端，可同时选字幕）。
- 字幕转换在 `IVCore`（纯函数，Node 可测）：`srtToVtt`（BOM / CRLF / 逗号→点 / 补 3 位毫秒 / 去 `<font>` `{\an8}`）、`assToVtt`（只取 Dialogue 文本）、
  `decodeSubtitle`（UTF-8 / UTF-16 BOM → 严格 UTF-8 → GBK 回退）。

**测试**：`python -m unittest tests.test_web_backend`（新增 `TestVideoServing` 14 项）、`node --test tests/web_core.test.mjs`（新增 5 项）、
`node tests/web_video_e2e.mjs`（真 Chrome + 真后端，19 项；样本 webm 由页面 MediaRecorder 现录，无需 ffmpeg）。

**刻意没做（后续阶段）**
- 服务端 ffmpeg 转码 / remux（VM 太小，明确不做）；不支持的编码（HEVC / AC3 / avi / wmv…）只提示，不转。
- mkv 内嵌字幕 / 多音轨切换；ASR 字幕（caption_engine）和翻译字幕（translation_engine）。
- 纯静态 /iv/ 页面（无本地后端）里 WebDAV 书架的视频：`<video src>` 带不了 Basic 头，仍未支持（后端模式已用中转解决，见上）。
- 纯浏览器（file://）模式的续播点（没有落盘处）；音频文件仍提示"需桌面版"。
- 没在真实手机 / Safari 上测过；`::cue` 字号百分比在不同浏览器表现略有差异。

**补充（云端视频）**：后端模式下「磁盘路径」窗口新增「☁ 云端」开关，浏览后端已配置的 WebDAV（凭据与桌面版共用 `_webdav_`），
点视频即播，同目录视频成列表，同主名字幕自动挂。字节经 `/api/remote/data` 流式中转（Range 透传、416 透传、按扩展名纠正 video/* 类型），
Basic 凭据只在后端 -> 网盘一段使用，不下发、不转发 WWW-Authenticate。`/api/data` 的 `Cache-Control: max-age=60` 现在只加在视频上，图片行为不变。
云端暂只开放视频（图 / 压缩包仍用书架）；云端视频没有续播点（续播接口只认本机路径）。

**补充（云端账号表单 + AList 兼容）**
- 后端模式下「☁ 云端」未配置时弹出账号表单（地址 / 用户名 / 密码，type=password）；⚙ 可随时改；「断开并忘记」清掉后端保存的账号。
  连接走 `POST /api/remote/config`（后端先连一次自检，成功才保存），页面不显示、不保存密码。AList 地址形如 `http://主机:5244/dav`（要带 /dav）。
- 中转兼容 AList：跟随 302 到网盘 CDN，但跨主机重定向时丢掉 Authorization（`remote_source._SafeRedirect`，桌面版流代理同受益），Range 照常带给 CDN；
  上游忽略 Range（回 200）时中转按总长自行切片回 206（最多替它跳过 256MB，超了给出明确错误）；没有 Content-Length 的上游按流转发并以关连接结束，`Accept-Ranges: none`。
- PROPFIND：目录 href 带尾斜杠、绝对 URL href、中文、`/dav` 前缀都有测试（`TestAListLikeRelay`）；字幕类文件在网页版后端列表里标为 `subtitle`。
- 没有真实 AList 验证过；只用假 WebDAV + 假 CDN 模拟。

**补充（起始页入口）**：起始页的全屏层（z-index 50）盖住了顶部工具栏（z-index 40），所以后端模式下「🖧 磁盘路径」「☁ 云端」在没打开内容前点不到（原有问题）。
起始页按钮行新增这两个按钮（仅后端模式显示）；「☁ 云端」未配置账号时直接弹出账号表单。e2e 用 `elementFromPoint` 断言按钮没被遮挡。

**补充（云端视频打磨，feature/iv-cloud-video-polish）**
- 云端续播：`/api/videoresume` 新增 `remote=<云端路径>`（GET / PUT），写同一个 `_video_resume_`，key = `dav:<host:port>/<解码后的路径>`
  （host 取后端已保存的 WebDAV 地址，不含账号密码 / query；`..` 解析掉；以 `dav:` 开头，与本机 key 不会相撞）。ms / length 范围校验（0 ~ 10 天，拒绝布尔 / 非数字），
  路径长度和控制字符校验，必须是视频扩展名；`_video_resume_` 最多 5000 条（丢最旧的）。前端保存时机与本机视频完全相同。
- 云端 / 本机字幕：按语言后缀起人话标签（简体中文 / 繁體中文 / English / 中英双语…），默认简体 > 繁体 > 同名无后缀 > 第一条；可切换 / 关闭；
  每个视频记住自己选的字幕（本浏览器 localStorage `iv.video.sub.v1`，不进后端）。云端字幕走中转取字节，前端 `IVCore.decodeSubtitle`（UTF-8 / UTF-16 BOM → 严格 UTF-8 → GBK）解码；
  字幕上限 4MB（中转直接 413，本机接口同样限制），错误信息显示后端给的原因。
- 账号表单：http:// + 非内网地址（内网 = 10.x / 172.16-31.x / 192.168.x / 169.254.x / localhost / 127.x / *.local / 单段主机名 / IPv6 本地）时显示明文传输警告，要再点一次「仍然连接」；改地址即重置（`IVCore.plainHttpRisk`）。
- 体检脚本 `c:	mplist_check.py`（仓库外，只用标准库）：从环境变量读账号，内网地址强制直连，检查 PROPFIND / 视频 Range（不跟随与跟随重定向）/ 后缀 Range / 同名字幕。
- 字幕偏好、续播点都只在后端模式；纯静态 /iv/ 页面仍无云端视频。


---

## 媒体刮削引擎（第 1 步，分支 `feature/iv-scrape-engine`）

**基线**：已 rebase 到最新 `origin/main`（cloud-video-polish #25 与内网直连 #26 已合并，本分支不再依赖其它未合并分支）。未推送、未开 PR、未部署。

- 设计文档：`docs/scrape-design.md`（流水线 / 数据模型 / 缓存与 TTL / pin / 接口 / 隐私与署名 / 第 2、3 步计划 / 待 Owner 确认的问题）。
- 引擎：`scrape.py`（文件名解析、TMDB 客户端、sqlite 缓存、pin、needs_review、后台扫描任务）；`web_backend.py` 加了 `/api/scrape/{status,item,match,pin,image,purge,scan,job}`。
- 令牌只读环境变量 `TMDB_TOKEN`；`TMDB_API_BASE` / `TMDB_IMAGE_BASE` 可指向自己信任的网关（校验 https / 内网 http，无账号密码）。缓存目录 `IV_SCRAPE_DIR`（缺省 `<配置目录>/scrape_cache`），缓存 150 天过期。
- 测试：`tests/test_scrape_parser.py`（表驱动解析）、`tests/test_scrape.py`（客户端 / 缓存 / TTL / pin / 令牌不泄露 / 端点，对 `tests/fake_tmdb.py`）。
- 体检脚本（仓库外）：`c:\tmp\tmdb_check.py`。
- **没有对真实 TMDB 验证过**；没有 UI；署名（TMDB logo + 声明）要在第 2 步 UI 里补，发布前必须有。

### 第 2 步：海报墙 UI（同分支，仅后端模式）
- `image-viewer.html`：磁盘路径窗口里「列表 / 海报墙」切换；海报网格（w342、懒加载、占位、待确认 / 未匹配 / 📌 徽标）、排序（名称 / 年份 / 评分）、筛选、剧集合并成一张卡；详情页（中英双语标题、简介、背景图、分集列表、继续观看 / 已看）；「修正匹配」对话框（TMDB 搜索 → 锁定 / 取消锁定）；「刮削当前目录」（仅当前层，进度 + 取消）；状态行 + 清缓存；未配置令牌的中文设置说明；帮助页与海报墙脚注的 TMDB 署名 + 官方 logo。
- 后端新增 `peek` / `search` / `cancel`；列表读取全程不联网。设计与已知解析缺口见 `docs/scrape-design.md` §12-13。
- 测试：`tests/web_scrape_e2e.mjs`（33 项，真 Chrome + 真后端 + 假 TMDB）；`tests/test_scrape.py` 50 项。截图用 `SHOT_DIR=... node tests/web_scrape_e2e.mjs`。
- 没有对真实 TMDB 经 UI 验证、没有真实 AList / 手机验证。

### 第 2 步追加（同分支）
- **内网直连修复（独立提交 `80cde17`，排在本分支所有提交之前，可单独 cherry-pick）**：shell 里设了 `HTTP_PROXY/HTTPS_PROXY` 而 `NO_PROXY` 没列 192.168.* 时，访问局域网 AList 会被送去代理而超时。新增 `netutil.py`：内网 / 回环 / 链路本地 / `.local` / 单段主机名一律直连，公网照旧走代理（逐请求判断，重定向后的新主机重新判断）；WebDAV、`/api/remote/*`、DLNA、TTS 转发、caption 接口都改用它。`tests/test_netutil.py` 11 项含「死代理 + 内网成功 / 对照组原生 urllib 失败 / 公网仍走代理」。TMDB 客户端改用它的是单独的后续提交（`b32c88b`）。
- **已看状态**：新配置 key `_video_watched_`（`watched_store.py`，桌面 + 网页共用；`_video_resume_` 格式不变）。网页端有标记 / 手动开关 / 剧集「全部已看才算已看完」；桌面端写入（`image_viewer.py` 两处）但界面暂不显示，GUI 跑不了、只测了纯逻辑。
- **播放后回到原视图**、**分季目录按 TMDB id 合并成一张剧集卡**（含「含子目录」开关）、解析器支持 `Episode 05`。
- 测试：`tests/test_watched.py`（13）、`tests/test_netutil.py`（11）、`tests/web_scrape_e2e.mjs` 扩到 44 项。
- **后续修正（同分支）**：「忽略（不是影视）」忽略记录（不联网、purge 不清、普通文件卡）；≤ 2 汉字标题只靠外语别名命中时不自动接受；TMDB 缺某一季时降级而不是 404 失败（1 小时负缓存）；剧集年份只做软提示；解析器：`S06E01` 跟在 `第六季` 后、站点水印、`HD1080P`、`Episode 05`；分集按钮改成明确动作（标为已看 / 取消已看）。详见 `docs/scrape-design.md` §15。
- **视频加载 / 缓冲状态**：播放层（`#vplayer`）新增转圈：设置 src 起显示「加载中…」，3 秒后带「已等待 N 秒」，直到 `canplay` / `playing`；播放中 `waiting` / `stalled` 显示「缓冲中…」。慢不是错：只有 `error` 事件才报错；45 秒还没有元数据只给中性提示「加载较慢或格式不受浏览器支持（如 HEVC / AC3 / DTS）…」（转圈继续、不中止、给「仍然尝试播放」）。`canPlayType` 预检不再拦 mkv（回 '' 也试，`IVCore.videoShouldTry`）；avi / wmv 等仍先拦并给「仍然尝试」。本机后端文件、云端中转、blob 都走同一个 `vpSetSrc`。测试：`tests/web_video_loading_e2e.mjs`（11 项，含故意拖慢首字节的 Range 服务器）、`web_core` 的 `videoShouldTry`。没有真实 MKV（索引在文件尾）/ AList 验证。

### ffmpeg 辅助：无声提示 / 编码信息 / 实时转码 / 内嵌字幕 / 用 VLC 打开（仅本地后端，可选）
- **起因**：云盘里的 mkv 有画面没声音——几乎一定是 AC3 / E-AC3 / DTS / TrueHD 音轨，Chrome 解不了。
- **提示**：真正在播（currentTime 在走、没静音、音量 > 0）满 3 秒后 `video.webkitAudioDecodedByteCount === 0`（Firefox 看 `mozHasAudio`）就出一条非阻塞提示，按钮「用 VLC 打开」（`POST /api/open-external`，仅 Windows、仅本机页面；云端文件交给 VLC 的是后端自己的回环 URL，不含账号密码）和「转成可播放音轨（ffmpeg）」。默片（探测到没有音轨）不提示。**没有 ffmpeg 时提示照常出现，只是没有转码按钮。**
- **安装**：`winget install Gyan.FFmpeg`（或 `FFMPEG_PATH` 指向 ffmpeg.exe）。发现顺序：`FFMPEG_PATH` > PATH > `%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\**\bin` > 常见目录。**PATH 只对新开的终端生效：装完要关掉并重启后端。** 后端标签里会显示 `ffmpeg ✓ <版本>` 或安装提示；`/api/ping` 的 `ffmpeg` 字段带 `available / version / encoders`。`IV_NO_FFMPEG=1` 可强制当作没装。
- **探测** `GET|POST /api/media/probe {path|remote}`：ffprobe（`-probesize 16M`，40 秒超时）→ 容器 / 视频 / 音轨 / 字幕流 + 每条流的浏览器支持判断 + 推荐动作 `direct | remux | transcode_audio | transcode_video | unsupported`；结果缓存 30 分钟。播放器标题栏显示编码信息（如 `MKV · H264 1920×1080 · AC3 5.1 · 1:42:03`，浏览器解不了的标琥珀色）。
- **转码流** `GET /api/media/stream?path|remote&audio=&start=&mode=auto|remux|audio|video&stereo=`：后端按固定模板拼 argv（无 shell，客户端只能选音轨序号 / 起点秒数 / 模式 / 是否立体声），输出 fragmented MP4 到 stdout 管道（`frag_keyframe+empty_moov+default_base_moof`），无临时文件；浏览器断开即杀进程，同时最多 2 个（`IV_FFMPEG_MAX`），超限回 503；服务关闭时统一清理；Windows 用 `taskkill /T` 杀进程树。视频浏览器解不了（HEVC / 10bit…）时用最好的 H.264 编码器（探测到并实测可用的 `h264_nvenc` / `h264_qsv` / `h264_amf`，否则 `libx264 -preset veryfast -crf 23`），并给出「较耗 CPU / 显卡」的提示。
- **转码流里的进度条**：fMP4 流没有真实时长，播放器改用自绘控制条（总长来自探测）：拖动 / ←→ 键 = 以新的 `start` 重启转码流；续播点、已看都按原文件 key + 偏移换算记录；可切音轨、立体声混音、「退出转码」回到直接播放。
- **云端输入**：不把凭据交给子进程。后端为每次探测 / 转码签发一次性回环 URL `http://127.0.0.1:PORT/api/media/in/<随机串>`（只对这一个文件有效、进程结束 / 到期即作废、只认回环地址），ffmpeg 通过它 Range 读取，再由后端用已保存的 WebDAV 账号去网盘取字节；argv 里没有账号密码，也没有后端 token（有测试对照）。
- **内嵌字幕** `GET /api/media/subtitle?...&stream=&start=`：文字字幕（subrip / ass / mov_text / webvtt）用 ffmpeg 转 WebVTT，出现在原来的字幕下拉里（「内嵌 #n …」），转码流按起点偏移对时；图形字幕（PGS / DVD）列为不支持。
- **已知限制**：云端文件首次出画面要等 ffmpeg 通过中转读索引（mkv 索引在文件尾时更慢，有 120 秒首字节超时）；拖动 = 重启转码流（几秒延迟，关键帧精度）；提取内嵌字幕要读完整个文件（云端大文件慢，首次后缓存 30 分钟）；HEVC 实时转码耗 CPU（硬件编码器可用时走硬件）；**静态 `/iv/` 页面没有后端，不支持**；「用 VLC 打开」仅 Windows。
- **测试**：`tests/test_ffmpeg_tools.py`（32，真 ffmpeg + 纯逻辑 + argv 校验）、`tests/test_media_endpoints.py`（18，真 ffmpeg + 假 WebDAV：探测 / 转码 / 起点 / 断开杀进程 / 并发上限 / 参数注入 / 字幕 / nonce / VLC / 凭据不进 argv / 没装 ffmpeg 时 501）、`tests/web_video_ffmpeg_e2e.mjs`（15，真 Chrome）。没装 ffmpeg 时这些测试带原因跳过。

## PDF 朗读双语翻译（qwen / deepseek 可选，分支 `feature/iv-ai-subtitles-jellyfin` 工作区）
- **功能**：网页版 PDF「AI 朗读」开启双语翻译后，每句朗读时上方浮出对照面板（原文 + 译文）。翻译服务走在线服务器，本地 `web_backend.py` 只做中转（`/translate/v1/*` → `TTS_BASE`），和 TTS/OCR 同一条链路、同一个用户令牌。
- **翻译服务** `deploy/server/translate/server.py`（`pyreader-translate`，127.0.0.1:8092）：`POST /translate/v1/tr` `{text, provider, target}`。provider 可选 `qwen`（DashScope compatible-mode，默认 `qwen-plus`，`enable_thinking=false`）或 `deepseek`（`deepseek-chat`）；target 可选 `auto/zh/en`（auto：CJK 占比 > 0.3 → en，否则 zh）。服务端固定 system prompt（只输出译文、OCR 错字按上下文纠正、专有名词通行译法）、sha256 令牌 → 用户表、按用户日/月配额、令牌桶限流、并发信号量、LRU 文本缓存（`TR_CACHE_MAX_ENTRIES`，默认 8192）、5xx 重试一次、拒翻检测（422）。`GET /translate/v1/usage` 看配额。
- **部署材料**：`deploy/server/translate/{env.example,tokens.example.json,pyreader-translate.service}`、`deploy/server/Caddyfile.tr.snippet`（`/translate/*` → 8092，64KB 上限）、`deploy/server/README.md` 部署清单。
- **前端** `image-viewer.html`：朗读设置弹窗新增「🌐 双语翻译」区（启用勾选 + provider 下拉 + 目标语言下拉，存 `localStorage iv.tts.v1`）；`#trPanel` 对照面板（原文行 + 译文行，可手动关闭）；浏览器端 LRU（`TR_CACHE_MAX=600`）+ 在途请求去重；翻译失败/未启用不影响朗读本身；file:// 静态页不走翻译（无后端中转）。启用翻译要求已配置在线令牌（和 TTS 同一个）。
- **后端** `web_backend.py`：`_RELAYS` 增加 `translate` 路由（`tr`/`usage`，64KB，60s 超时），`do_GET`/`_write` 前缀放行。
- **测试**：`deploy/server/tests/test_translate_server.py` 28 项（假上游：鉴权/校验/缓存键含 provider+target/配额/限流/重试/拒翻/usage）；`tests/test_web_backend.py` 增 translate 中转 1 项（全量 376 项绿）；`tests/web_core.test.mjs` 103 项、`web_backend_e2e.mjs` 53 项、`web_demo_check.mjs` 22 项全绿；`web_e2e.mjs` 597/1——唯一失败项「连上本地后端（BE.on）：同一本书的按钮消失」是**工作区里未提交的书架 WebDAV 改动**（`davAvailable()` 去掉了 `!BE.on` 条件）与旧 e2e 期望冲突所致，与翻译功能无关（把该行改回 HEAD 版本后 598/0 全绿）。
- **未做**：未在真机上用真实 qwen/deepseek key 冒烟；`deploy/server` 部署清单还没在 VM 上执行；桌面版（image_viewer.py）朗读暂无翻译（PDF 朗读本来就是网页版独有）。
