# 小潮Team 手账雷达 · Python 后端

把 Workbuddy 上的静态手账页，升级成 **前端 + 本地 Python 后端** 的实时版本：

- 7 位成员的开播状态：一次请求批量查询，前端每 60 秒自动刷新；
- 7 位成员的最新投稿：每人取最近 4 条，进入「视频」Tab 自动更新；
- 页面由 Flask 直接提供，页面和接口同源，不再依赖 CORS 代理；
- 后端连不上时，页面会保留 HTML 里的快照数据，不会白屏。

## 目录结构

```
radar-backend/
├─ app.py              # Flask 主程序（直播 + 投稿 + 资讯雷达接口）
├─ team-radar.html     # 手账雷达页面（已改成请求本地接口）
├─ team_members.json   # 7 位成员的 UID / 直播间号，增删人改这里
├─ config.json         # 基础配置（端口、缓存）
├─ config.local.json   # 可选：本机 Cookie 等私密配置（已 gitignore）
├─ requirements.txt    # 依赖
├─ demo.html           # 之前的资讯雷达演示页（/demo）
├─ start_backend.bat   # 双击启动（使用 .venv）
├─ setup_env.bat       # 重建 .venv 并安装依赖
├─ check_env.py        # 解释器/依赖自检（PyCharm 里先运行）
├─ .venv/              # 项目虚拟环境（Flask / requests 已装）
└─ README.md
```

## 一、本地运行

### 1. 解释器与依赖（PyCharm 用户先看这里）

项目里已经有 `.venv` 虚拟环境，Flask / requests 已经装好。  
PyCharm 右下角的解释器如果显示的是系统 Python，请改成项目 venv：

```text
File → Settings → Project: radar-backend → Python Interpreter
→ Add Interpreter → Add Local Interpreter → Existing
→ 选择 radar-backend\.venv\Scripts\python.exe
```

设置正确后，PyCharm 底部的 Terminal 前面会出现 `(.venv)`。  
先在 PyCharm 里右键运行 `check_env.py`，看到 `OK：当前使用的是项目 .venv` 再启动 `app.py`。

如果环境被删了、想从零重建，双击 `setup_env.bat`，它会执行：

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

> 注意：不要直接在 PyCharm 的 Terminal 里敲 `pip install`。那可能装到系统 Python（你看到的 92 个全局包就是系统环境），项目 venv 里仍然没有 Flask。  
> 一定要用 `.venv\Scripts\python.exe -m pip ...`，或者先激活 venv。

### 2. 启动

```powershell
.\.venv\Scripts\python.exe app.py
```

或者直接双击 `start_backend.bat`（它已经改成调用 `.venv` 里的 Python）。

看到下面这段就成功了：

```
========================================================
 小潮Team 手账雷达 · 后端服务
 页面地址：http://127.0.0.1:5000/
 开播状态：http://127.0.0.1:5000/api/live_status
 最新投稿：http://127.0.0.1:5000/api/latest_videos
 接口清单：http://127.0.0.1:5000/api
 按 Ctrl+C 停止服务
========================================================
```

### 3. 打开页面

浏览器访问：

```text
http://127.0.0.1:5000/
```

**不要再打开 Workbuddy 的链接**：那个页面在云端，浏览器安全策略不允许它访问你电脑上的 `127.0.0.1`。现在这个地址由 Flask 直接提供，页面和接口同源，才能实时更新。

## 二、接口说明

### `GET /api/live_status`

批量查询 7 位成员的开播状态。返回示例：

```json
{
  "ok": true,
  "updated_at": "2026-12-02 22:10:00",
  "live_count": 0,
  "items": [
    {
      "key": "xiaochao",
      "name": "小潮院长",
      "mid": 5970160,
      "room": 941330,
      "live_status": 0,
      "live": false,
      "title": "小潮院长（真人VS AI人）猜价王直播！",
      "online": 0,
      "area": "生活杂谈",
      "cover": "https://i0.hdslb.com/...",
      "face": "https://i1.hdslb.com/...",
      "url": "https://live.bilibili.com/941330"
    }
  ],
  "errors": {}
}
```

`live_status`：`1` 表示直播中，`0` 表示未开播，`-1` 表示这次没拿到状态。  
支持 `?refresh=1` 跳过 30 秒缓存。

### `GET /api/latest_videos?limit=4`

批量获取 7 位成员的最新投稿。返回示例：

```json
{
  "ok": true,
  "updated_at": "2026-12-02 22:10:05",
  "limit": 4,
  "items": [
    {
      "key": "xiaochao",
      "name": "小潮院长",
      "mid": 5970160,
      "videos": [
        {
          "bvid": "BV1ZVxf6ZENs",
          "title": "你在瞎说什么东西啊……",
          "cover": "https://i2.hdslb.com/...",
          "pubdate": 1793871000,
          "play": 8320422,
          "duration": "27:14"
        }
      ]
    }
  ],
  "errors": {}
}
```

- `limit` 默认 4，范围 1~10；
- `pubdate` 是 Unix 秒级时间戳，前端已经按 `MM-DD` 渲染；
- 每位成员单独缓存 10 分钟，`?refresh=1` 强制刷新；
- 某一位失败只会让他的 `videos` 为空，不影响其他人。

### 其他接口

| 接口 | 用途 |
| --- | --- |
| `/api/health` | 健康检查，返回 `{ok:true}` |
| `/api` | 接口清单 |
| `/api/news` | 今日热点（资讯雷达用） |
| `/api/night_read` | 夜读推荐（资讯雷达用） |
| `/api/bilibili` | 旧版 B 站最新视频（资讯雷达用） |
| `/demo` | 资讯雷达演示页 |

## 三、页面改了哪些地方

原始 HTML 里是用 5 个公共 CORS 代理逐个查直播间，视频则是写死的快照。现在改成：

1. **开播状态改为批量接口**：一次 `GET /api/live_status` 拿 7 个人，不再发 7 个跨域请求；
2. **保留 60 秒自动轮询**：页面在后台标签时暂停，切回来立即查一次；
3. **视频 Tab 改为请求 `/api/latest_videos?limit=4`**：每次打开视频 Tab 都会拉最新数据，渲染最新的视频卡片；
4. **去掉 allorigins / codetabs / corsproxy 等代理**：页面由 Flask 同源提供，不再需要；
5. **加失败兜底**：后端没启动时，页面保留 HTML 里的快照，状态条提示「后端未连接」，不会白屏。

关键前端代码就是这两段：

```js
// 开播状态
const live = await fetch("/api/live_status").then(r => r.json());

// 最新投稿
const videos = await fetch("/api/latest_videos?limit=4").then(r => r.json());
```

如果你以后把页面单独部署到 Vercel，需要把 `API_BASE` 改成你的后端域名：

```js
var API_BASE = "https://你的后端域名";
```

## 四、增删成员

编辑 `team_members.json`：

```json
[
  { "key": "xiaochao", "name": "小潮院长", "mid": 5970160, "room": 941330 }
]
```

- `mid`：B 站空间地址 `space.bilibili.com/` 后面的数字；
- `room`：直播间地址 `live.bilibili.com/` 后面的数字；
- `key`：前端用来配色的标识，保持唯一即可。

改完重启 `python app.py`。

> 注意：页面首次渲染用的是 HTML 里的 `seed-data`（名字、角色、微博、粉丝数），后端只负责更新开播和投稿。**新增成员**时，除了 `team_members.json`，还要在 `team-radar.html` 的 `seed-data` 里补一份资料，否则页面不会出现这个人的卡片；只是换直播间/换 UID 则只改 `team_members.json` 即可。

## 五、B站接口说明

- **直播状态**：`api.live.bilibili.com/room/v1/Room/get_status_info_by_uids`，支持一次传多个 UID，不需要 WBI 签名；失败时自动逐个直播间兜底。
- **最新投稿**：优先用 Android 客户端投稿接口 `app.bilibili.com/x/v2/space/archive`（appkey 签名，风控最松）；如果失败，再走网页 WBI 签名接口和动态列表兜底。
- 请求频率很低：开播 60 秒一次，投稿 10 分钟缓存一次，正常不会触发风控。

如果哪天投稿接口返回 `412` / `-352`，推荐在项目根目录新建 `config.local.json`（已加入 `.gitignore`，不会被提交）：

```json
{ "bilibili_cookie": "SESSDATA=...; bili_jct=...; DedeUserID=..." }
```

或者设置环境变量 `BILI_COOKIE`。**不要写进 `config.json`**，避免推送到 GitHub 时泄露。

## 六、GitHub + 部署（推荐顺序）

**先放 GitHub，再部署。** 部署平台需要从 GitHub 拉代码；以后改了代码只要 push，平台会自动重新部署。不要把 `.venv` 传上去（`.gitignore` 已经忽略它）。

### 1. 推到 GitHub

先在 GitHub 网页上新建一个空仓库（不要勾选 README），然后在项目目录执行：

```powershell
cd "C:\Users\Lenovo\Desktop\AI训练营\工作台\radar-backend"
git init
git add .
git commit -m "feat: 小潮Team 手账雷达"
git branch -M main
git remote add origin https://github.com/你的用户名/team-radar.git
git push -u origin main
```

如果 `git commit` 提示没有配置用户名：

```powershell
git config user.name "你的名字"
git config user.email "你的GitHub邮箱"
```

推送前可以检查一下：`git status` 里不应该出现 `.venv`、`config.local.json`、`__pycache__`。

### 2. 部署到 Render

1. Render → New → Web Service → 连接刚推上去的 GitHub 仓库；
2. Language 选 Python；
3. Build Command：`pip install -r requirements.txt`；
4. Start Command：`gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 8 --timeout 60`；
5. 部署完直接访问 Render 给的域名，不需要单独部署前端。

`app.py` 已经支持 `PORT` 环境变量，Render 会自动注入。`requirements.txt` 里的 `gunicorn` 带平台条件，Windows 本地不会安装它。

> **云服务器注意**：B 站对机房 IP 可能比家庭宽带更容易风控。部署后先打开：
>
> - `https://你的域名/api/live_status`
> - `https://你的域名/api/latest_videos`
>
> 如果 `ok:false` 或出现 `412` / `-352`，在 Render 的 Environment 里加 `BILI_COOKIE`（浏览器 Cookie），不要写进代码。还是不行的话，就保留本地运行，用 Cloudflare Tunnel / ngrok 临时分享；或者把后端放到家里的常开设备上。
>
> Render 免费实例长时间没人访问会休眠，第一次打开会慢十几秒，这是正常的。

> 不建议把页面放 Vercel、后端放 Render 的分离方案：那样又要处理跨域和 API 地址，当前同源方案最省事。

## 七、常见问题

**Q：页面打开显示「后端未连接」？**  
确认 `python app.py` 还在运行，地址是 `http://127.0.0.1:5000/`，不是 Workbuddy 的链接。

**Q：页面有数据但不更新？**  
开播状态 60 秒轮询一次；视频 Tab 每次打开会拉一次。也可以点「立即检测」强制刷新开播状态。

**Q：端口 5000 被占用？**  
改 `config.json` 的 `port` 为 `5001`，重启后访问 `http://127.0.0.1:5001/`。

**Q：投稿接口 412 / -352？**  
打开 B 站并登录 → F12 → Application → Cookies → `https://www.bilibili.com`，复制 `SESSDATA`、`bili_jct`、`DedeUserID`，新建 `config.local.json`（不要改 `config.json`）：

```json
{ "bilibili_cookie": "SESSDATA=...; bili_jct=...; DedeUserID=..." }
```

重启服务。这个文件已在 `.gitignore` 里，不会上传 GitHub。

**Q：`pip` 不是内部或外部命令？**  
用 `python -m pip install -r requirements.txt`。

**Q：终端中文乱码？**  
PowerShell 先执行 `chcp 65001`。

## 八、数据来源

- B 站公开接口（直播状态、投稿列表、用户信息）；
- 页面内的快照数据来自 Workbuddy 版本，仅作为后端不可用时的兜底；
- 本项目仅供个人学习自用，请勿高频采集或商用。
