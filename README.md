# 银河聊天 v0.1

仅用于可信局域网测试。Flask 同时提供网页和 API，SQLite 数据在 chat.db，密文文件在 uploads/。两者首次运行自动创建。

## 启动

使用 Python 3.11+ 和 SQLite 3.38+。在本目录执行以下命令。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
flask --app app run --host=0.0.0.0 --port=5000
```

若 5000 被 macOS 控制中心等程序占用，改用以下命令。

```sh
.venv/bin/flask --app app run --host=0.0.0.0 --port=5001
```

两台设备连接同一局域网，在浏览器打开终端显示的 http://服务器局域网IP:端口 。手机无法访问时检查防火墙入站权限和 Wi-Fi 设备隔离。按 Ctrl+C 停止服务。

## Python SDK

在项目根目录执行 `python -m pip install .`，然后在 Python 应用中使用 `from yinhe_chat import Client`。客户端提供注册登录、用户列表、加密文本与文件收发、单次拉取和持续监听。消息处理和回复由调用方实现。

详见 [SDK 使用指南](SDK.md)。

## 同账号多端登录

多台电脑的浏览器和 Python SDK 可以直接使用同一账号密码登录。每台设备独立保存私钥，其他人发来的文本和文件会分别投递给所有已登记设备。登出只撤销当前令牌，离线期间的消息会保留到原设备重新登录。新设备从登记后开始接收消息，不补发历史，也不会同步自己在其他端发出的内容。

- 同一浏览器配置下的同源标签页共享密钥和登录状态。使用相同服务器地址、账号和密钥目录的 SDK 实例也共享收件队列。同机运行多个独立收件程序时，分别指定不同的 `key_dir`。
- 升级时先备份 chat.db，运行 `python -m pip install -r requirements.txt` 并重启服务，刷新各网页并更新所有 SDK。新版使用 /api/devices，旧客户端需同步升级。首次启动自动迁移有效公钥和待投递消息。无效公钥保留在旧表中，服务端会记录警告，相关用户需重新登录登记设备。升级前已被覆盖的密钥无法通过迁移恢复。

## 双端验收

1. 分别填写不同用户名和临时密码，点击“注册新账号”自动登录。双方都应至少登录一次以发布公钥。联系人每 3 秒同步一次，列出其他已注册账号，不表示实时在线。
2. 点击联系人，输入文本后按 Enter 发送，Shift+Enter 换行。手机上方联系人栏可横滑。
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
- HTTP 会暴露密码和 Bearer token，网络攻击者也能替换网页脚本或公钥。没有公钥身份验证、前向保密、速率限制或专门的 CSRF 防护。长期私钥泄露可导致历史密文被解密。不要使用真实密码或敏感资料。
- 私钥和登录凭证保存在 localStorage，XSS 可读取。令牌在登出时撤销，无自动过期。登出保留私钥。换浏览器、换访问地址或清空站点数据会产生新设备，原设备的离线消息仍需原私钥读取。当前没有移除设备功能，停用的设备仍会累积密文。
- 按设计，拉取时即标记已投递，网络中断或解密失败不会自动重发。会话内容只在当前页面内存中展示，刷新后没有历史回放。避免同账号多标签页同时轮询。文件上传和密钥消息为两次请求，后一步失败可能留下未关联文件。数据库与上传目录不会自动清理。

## 自动化测试

仅测试后端时运行 `python -m unittest tests.test_api -v`。安装 SDK 后运行 `python -m unittest discover -v` 测试全部接口和 SDK。浏览器集成测试需要 Node、Chrome 和 npm ci。先在一个终端运行 python -m tests.browser_server 启动临时数据库服务，再在另一个终端运行以下命令，将 IP 改为本机局域网地址，端口保持 5019。每次重测需重启临时服务。

```sh
node tests/browser.cjs http://192.168.1.100:5019
```

测试用两个隔离的 Chrome 会话分别访问回环地址和局域网地址，检查双向文本、离线重登以及 10 MiB 随机文件的字节一致性。

安装 Chrome 和 Python Playwright 后，运行 `python -m tests.sdk_browser` 验证两个独立浏览器会话和 SDK 同账号收发、文件解密及独立登出。
