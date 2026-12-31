# 银河聊天 v0.4

银河聊天支持加密文字和文件收发。Flask 同时提供网页和 API，首次启动会在项目目录创建 SQLite 数据库 `chat.db` 和密文文件目录 `uploads/`。

- **本机或局域网测试**可直接运行 Flask 开发服务器，通过 localhost 或可信局域网地址访问。
- **正式公网部署**使用 Nginx 提供 HTTPS，反向代理到本机的 Gunicorn。双方可从不同网络访问同一个 HTTPS 域名。

## 安装

需要 Python 3.11+ 和 SQLite 3.38+。在项目根目录执行以下命令。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## 测试运行

以下启动方式任选一种。按 Ctrl+C 停止服务。若端口被占用，可将命令和访问地址中的 `5001` 同时换成其他空闲端口。

### 本机测试（localhost）

```sh
flask --app app run --host=127.0.0.1 --port=5001
```

在本机打开 <http://localhost:5001>。要模拟两个人聊天，可分别用普通窗口和隐私窗口登录不同账号。

### 可信局域网测试

```sh
flask --app app run --host=0.0.0.0 --port=5001
```

假设运行 Flask 的电脑在局域网中的 IP 是 `192.168.1.100`，其他设备就打开 `http://192.168.1.100:5001`。`0.0.0.0` 是监听地址，手机上的 `localhost` 指向手机自身。连接失败时检查防火墙入站权限和 Wi-Fi 设备隔离。

HTTP 会明文传输密码和令牌，测试请用临时密码和非敏感数据。不要把 Flask 开发服务器暴露到公网。

## 正式公网部署（Nginx 反向代理 + HTTPS）

以下以 Linux 单机部署为例。将 `chat.example.com` 解析到服务器，安装 Nginx，为域名申请受信任的 TLS 证书并配置自动续期。网站对外只需开放 TCP 80 和 443 端口。

### 1. 启动应用

完成上面的安装后，在项目根目录使用普通用户运行 [Gunicorn](https://flask.palletsprojects.com/en/stable/deploying/gunicorn/)。该用户需要能写入数据库和上传目录。

```sh
python -m pip install gunicorn
gunicorn --bind 127.0.0.1:8000 --workers 1 --threads 4 'app:create_app()'
```

正式运行时用 systemd 等管理该进程，工作目录设为项目根目录，启动命令使用虚拟环境中 `.venv/bin/gunicorn` 的绝对路径。保持后端仅监听本机回环地址。

### 2. 配置 Nginx

将以下配置放入 Nginx 的 `http` 块所加载的站点文件，例如 `/etc/nginx/conf.d/yinhe-chat.conf`。替换所有示例域名和[证书路径](https://nginx.org/en/docs/http/configuring_https_servers.html)。网页、静态资源和 `/api/` 共用站点根路径，上传请求上限与 Flask 一致。

```nginx
server {
    listen 80;
    server_name chat.example.com;
    return 301 https://chat.example.com$request_uri;
}

server {
    listen 443 ssl;
    server_name chat.example.com;

    ssl_certificate     /etc/letsencrypt/live/chat.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/chat.example.com/privkey.pem;
    client_max_body_size 20m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

### 3. 检查并启用

确保 Nginx 正在运行，检查配置通过后再重载。

```sh
sudo nginx -t && sudo systemctl reload nginx
curl -I http://chat.example.com/
curl -I https://chat.example.com/
```

HTTP 应返回 `301` 并跳转到 HTTPS，HTTPS 首页应返回 `200`。浏览器和 Python SDK 都直接使用 `https://chat.example.com`。可用手机移动网络和电脑分别登录，按下文“双端验收”检查消息和文件收发。

**上线前注意**：当前版本允许公开注册，缺少请求限速和自动清理机制。建议先限制访问范围，配置注册和登录限速，监控磁盘用量，并定期备份 `chat.db` 和 `uploads/`。HTTPS 保护客户端到 Nginx 的连接，应用本身的限制见下文“加密和限制”。

## Python SDK

在项目根目录执行 `python -m pip install .`，然后在 Python 应用中使用 `from yinhe_chat import Client`。客户端提供注册登录、用户列表、加密文本与文件收发、单次拉取和持续监听。消息处理和回复由调用方实现。

详见 [SDK 使用指南](SDK.md)。

## 会话与可见范围

手机竖屏时点顶部会话名称，选择文件传输助手、共享消息或联系人。手机横屏和电脑端直接在左侧栏切换。两个固定会话都支持文字和文件。

| 会话 | 谁能查看 | 刷新或换设备 |
| --- | --- | --- |
| 文件传输助手 | 仅登录同一账号的用户 | 保留历史，新设备登录后也能下载文件 |
| 共享消息 | 全部已登录用户，包括以后注册的用户 | 保留历史，并显示每条消息的发送者 |
| 联系人私聊 | 双方已登记的设备 | 新消息同步到双方设备，新登记的设备不补发之前的私聊 |

助手和共享消息由服务器按账号权限分发会话密钥，客户端加密文本和文件。服务器持有这两个会话的密钥，数据库备份也包含密钥。私聊仍使用设备间端到端加密。共享消息请勿发送隐私资料。

## 账号设置

手机端点击聊天页左下角的“设置”，可查看当前账号、登出或管理账号。电脑端在右上角选择“账号设置”或“登出”。以下三项操作需要当前密码。

- **改名**会更改登录用户名，联系人列表会在下次同步时更新。账号 ID、已登记设备和离线消息保持不变。旧名可以被其他人注册，发送消息前请确认联系人。
- **改密码**需要输入并确认新密码。改名和改密码都保留当前会话，其他会话下次访问时需要重新登录。
- **注销账号**需要额外勾选确认。注销会撤销全部会话，永久删除在线数据库中的账号、设备、公钥、双方收发的相关消息及对应附件。当前网页也会删除本机该账号的私钥。此操作无法清除其他设备的本地密钥、已下载的副本或既有备份。重新注册同名账号无法恢复原数据。只想退出当前设备时请点击“登出”。

升级到此版本前备份数据库和附件，重启后刷新所有网页，Python SDK 升级到 0.5.0 或更高版本。服务首次启动时自动迁移旧账号，保留升级前的用户名作为本地密钥定位信息。新账号按账号 ID 定位密钥。请在原浏览器、原站点地址或原 SDK 密钥目录登录。

## 同账号多端登录

多台电脑的浏览器和 Python SDK 可以直接使用同一账号密码登录。每台设备独立保存私钥，发出的私聊文本和文件会分别加密给对方所有设备和自己的其他设备。自己的其他设备会在原联系人下看到已发气泡，发送端不会重复显示。登出只撤销当前令牌，离线期间的消息会保留到原设备重新登录。升级前发出的私聊无法补同步。所有发送端都应刷新到网页 v0.4 或更新至 SDK 0.5.0。

- 同一浏览器配置下的同源标签页共享密钥和登录状态。使用相同服务器地址、账号和密钥目录的 SDK 实例也共享收件队列。同机运行多个独立收件程序时，分别指定不同的 `key_dir`。
- 升级时先备份 chat.db，运行 `python -m pip install -r requirements.txt` 并重启服务，刷新各网页并更新所有 SDK。新版使用 /api/devices，旧客户端需同步升级。首次启动自动迁移有效公钥和待投递消息。无效公钥保留在旧表中，服务端会记录警告，相关用户需重新登录登记设备。升级前已被覆盖的密钥无法通过迁移恢复。

## 双端验收

1. 分别填写不同用户名和临时密码，点击“注册新账号”自动登录。双方都应至少登录一次以发布公钥。联系人每 3 秒同步一次，列出其他已注册账号，不表示实时在线。
2. 点击联系人，输入文本后按 Enter 发送，Shift+Enter 换行。手机竖屏点顶部会话名称切换联系人，横屏点左栏切换。
3. B 登出，A 发送文本。B 在原浏览器原地址登录，确认离线文本出现。
4. A 点击“文件”，选中后即发送。B 点击文件名在本地解密下载。可用 shasum -a 256 对比原件与下载件。整个 multipart 请求上限为 20 MiB，需给认证标签和表单留出空间。
5. 用 sqlite3 chat.db 检查以下查询。密码记录应为 48 字节，消息和 IV 为 Base64 编码的加密数据。

```sql
SELECT username, length(password_hash) FROM users;
SELECT id, ciphertext, iv, delivered FROM messages;
```

## 加密和限制

- 普通局域网 HTTP 通常无法使用 [SubtleCrypto](https://developer.mozilla.org/en-US/docs/Web/API/Crypto/subtle)。代码优先使用 WebCrypto，缺少 subtle 时动态加载随项目提供的 Noble 库，随机数来自 crypto.getRandomValues。运行时无需 Node 或外网。重新构建兼容库可执行 npm ci 和 npm run build。
- 两条路径均使用 P-256 ECDH 和 AES-256-GCM，每次生成随机 12 字节 IV。文本以 JSON 封装后加密，文件使用独立随机密钥，密钥、IV 和文件 ID 放入加密消息。服务器可见用户名、通信关系、时间、文件名和大小。
- HTTP 会暴露密码和 Bearer token，网络攻击者也能替换网页脚本或公钥。应用本身没有公钥身份验证、前向保密、速率限制或专门的 CSRF 防护，建议在反向代理为登录、注册和账号管理接口配置限速。长期私钥泄露可导致历史密文被解密。不要使用真实密码或敏感资料。
- 私钥和登录凭证保存在 localStorage，XSS 可读取。令牌在登出时撤销，无自动过期。登出保留私钥。换浏览器、换访问地址或清空站点数据会产生新设备，原设备的离线消息仍需原私钥读取。当前没有移除设备功能，停用的设备仍会累积密文。
- 私聊在拉取时即标记已投递，网络中断或解密失败不会自动重发。私聊内容只在当前页面内存中展示，刷新后没有历史回放。助手和共享消息按消息 ID 分页读取，重复查看不消耗消息。避免同账号多标签页同时轮询。文件上传和密钥消息为两次请求，后一步失败可能留下未关联文件。数据库与上传目录不会自动清理。

## 自动化测试

仅测试后端时运行 `python -m unittest tests.test_api -v`。安装 SDK 后运行 `python -m unittest discover -v` 测试全部接口和 SDK。浏览器集成测试需要 Node、Chrome 和 npm ci。先在一个终端运行 python -m tests.browser_server 启动临时数据库服务，再在另一个终端运行以下命令，将 IP 改为本机局域网地址，端口保持 5019。每次重测需重启临时服务。

```sh
node tests/browser.cjs http://192.168.1.100:5019
```

测试用两个隔离的 Chrome 会话分别访问回环地址和局域网地址，检查双向文本、离线重登以及 10 MiB 随机文件的字节一致性。

安装 Chrome 和 Python Playwright 后，运行 `python -m tests.sdk_browser` 验证两个独立浏览器会话和 SDK 同账号收发、已发消息同步、文件传输助手、共享消息及独立登出。

运行 `python -m tests.account_browser` 可在临时数据库中验证改名、改密、注销、离线消息和联系人同步。
