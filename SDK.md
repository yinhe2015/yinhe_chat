# 银河聊天 Python SDK

`yinhe_chat` 是一个同步 Python 客户端库，支持 Python 3.11+。它负责会话、密钥管理、加密收发和消息监听。应用自行决定如何处理消息，以及何时回复。

## 安装

在项目根目录执行 `python -m pip install .`。也可以从 GitHub 直接安装最新版本。

```sh
python -m pip install git+https://github.com/yinhe2015/yinhe_chat.git
```

客户端只依赖 httpx 和 cryptography。服务端启动和 Nginx 配置见 [README](https://github.com/yinhe2015/yinhe_chat#readme)。以下示例使用本机测试地址，账号密码由应用传入。连接公网服务时，将 `server` 改为实际的 HTTPS 地址，例如 `https://chat.example.com`，无需添加 `/api`。

## 注册、登录和发送

```python
from yinhe_chat import Client

server = "http://127.0.0.1:5001"

def send_text(username: str, password: str, receiver: str, text: str) -> int:
    with Client(server) as chat:
        # 仅首次注册时调用 chat.register(username, password)
        chat.login(username, password)
        return chat.send_message(receiver, text)
```

- `Client(server, key_dir=None, timeout=30)` 创建客户端，超时单位为秒。每个账号使用独立实例。
- `register(username, password)` 和 `login(username, password)` 返回用户 ID。首次登录发布公钥，收发双方都需至少登录过一次。
- `users()` 返回所有已注册用户名，包括当前账号。可通过 `chat.username` 获取当前用户名。
- `send_message(receiver, text)` 和 `send_file(receiver, path)` 返回消息 ID。路径可以是字符串或 `pathlib.Path`。文件上传请求含表单和认证标签总计不超过 20 MiB。
- 登录令牌只保存在内存中。退出 with 块会尝试登出并关闭连接。也可显式调用 `logout()` 检查令牌撤销是否成功，最后调用 `close()` 释放连接。

## 账号管理（0.4.0 起）

先使用 `login()` 登录。以下方法成功时返回 `None`。改名和改密码会撤销其他会话，当前客户端可以继续收发消息。

```python
with Client(server) as chat:
    chat.login(username, password)
    chat.rename(new_username="星河", current_password=password)
    print(chat.username)  # 星河
    chat.change_password(current_password=password, new_password=new_password)
```

- `rename(new_username, current_password)` 更改登录名。用户名重复时返回 HTTP 409。保留原服务器地址和密钥目录，改名后可继续接收原设备的离线消息。
- `change_password(current_password, new_password)` 要求新密码非空，且与原密码不同。
- `delete_account(current_password, *, confirm=True)` 永久注销账号。省略确认参数或传入非 `True` 的值时在本地抛出 `ValueError`。成功后清空客户端会话，删除服务器上该账号、设备及与其相关的全部消息和文件。SDK 保留本地 PEM 文件。仅退出登录请使用 `logout()`。

当前密码错误会抛出 `APIError`（403），会话仍然有效。收到 401 时 SDK 清空会话，可重新调用 `login()`。其他设备上的旧版 SDK 请在改名前升级至 0.4.0 或更高版本。

## 多端同步与两个固定会话（0.5.0 起）

`send_message()` 和 `send_file()` 会同步给本账号的其他已登记设备。默认 `poll()` 和 `listen()` 只返回收到的私聊，避免机器人回复自己。需要显示其他设备的已发消息时，使用 `poll(include_sent=True)` 或 `listen(include_sent=True)`。用 `msg.peer` 选择联系人，`msg.outgoing` 判断是否为自己发出。

文件传输助手使用 `assistant`，仅自己的账号可访问。共享消息使用 `shared`，所有已登录用户均可访问，包括后来注册的用户。这两个会话的密钥由服务器管理，记录可跨设备重复读取，与私聊收件队列分开。

```python
with Client(server) as chat:
    chat.login(username, password)
    chat.send_space_message("assistant", "待办事项")
    chat.send_space_file("assistant", "notes.txt")
    for msg in chat.space_history("assistant"):
        if msg.type == "file":
            data = chat.download_file(msg)
    chat.send_space_message("shared", "大家好！")
    # 每个会话分别保存最后处理的消息 ID，首次读取从 0 开始
    for msg in chat.space_history("shared", after=0):
        print(msg.id, msg.sender, msg.type)
```

`send_space_message(space, text)` 和 `send_space_file(space, path)` 返回消息 ID。`space_history(space, after=0)` 返回按 ID 递增的 `Message` 列表，只包含大于 `after` 的记录。`msg.space` 为会话名，私聊时为 `None`。

## 拉取和监听

`poll()` 一次返回所有待收消息，类型为 `list[Message]`。需要持续收件时，用 `listen(interval=3, stop=None)` 迭代消息，间隔单位为秒。以下示例将每条消息交给应用提供的函数，只有应用明确返回文本时才发送回复。

```python
from collections.abc import Callable
from threading import Event
from yinhe_chat import Client, Message

def receive(chat: Client, handle: Callable[[Message], str | None], stop: Event):
    for msg in chat.listen(interval=1, stop=stop):
        reply = handle(msg)
        if reply is not None:
            chat.send_message(msg.sender, reply)
```

传入已登录的客户端。在其他线程调用 `stop.set()`，监听器会在当前批次处理完后退出。应用应自行处理单条消息的业务异常，避免中断剩余消息。网络异常、HTTP 429 和服务端错误会触发轮询退避重试。发送超时后投递结果未知，SDK 不自动重发。

### 消息字段

每条消息都有 `id`、`sender`、`created_at`（Unix 秒）和 `type`。

| type | 相关字段 | 用法 |
| --- | --- | --- |
| `text` | `text` | 已解密的字符串 |
| `file` | `filename`、`file_id` | 用 `chat.download_file(msg)` 验证并解密，返回 bytes |
| `error` | `error` | 单条消息的公钥读取、解密或格式校验失败原因 |

保存文件时由本地应用指定路径。文件消息含解密密钥，避免将完整对象序列化到日志。

```python
from pathlib import Path
from yinhe_chat import Client, Message

def save_attachment(chat: Client, msg: Message, directory: Path):
    if msg.type == "file":
        data = chat.download_file(msg)
        with (directory / f"received-{msg.id}.bin").open("xb") as output:
            output.write(data)
```

## 异常与密钥

`ChatError` 的子类包括 `APIError`（带 `status_code`）、`NetworkError` 和 `KeyConflict`。本地 PEM 损坏或格式不符时会抛出 `KeyConflict`，请恢复备份。

- 网页和多个 SDK 可同时登录同一账号。各设备独立接收登记后发给该账号的文本和文件，消息 ID 一致。登出不影响其他设备，重新登录可收取本设备的离线消息。发送设备不会收到自己的重复副本。
- 私钥默认按服务器地址和账号标识保存在 `~/.yinhe-chat/keys/`。备份未加密的 PEM 并限制访问权限。同机运行多个独立监听程序时，可分别使用 `Client(server, key_dir="./bot-a")` 和 `Client(server, key_dir="./bot-b")`。共享私钥的实例会竞争同一队列。多个独立机器人都可能回复同一条消息，按需用消息 ID 去重。
- 私聊按设备在拉取时标记投递。进程中断或解密失败后无法再次拉取该设备已投递的消息。切换到空密钥目录会登记新设备，无法接收旧设备的积压消息。升级时请同步更新服务端、网页与 SDK。
- HTTP 仅用于 localhost 或可信局域网测试，请使用临时密码。公网连接请直接使用 HTTPS，避免首次请求明文发送密码或令牌。应用尚未验证聊天双方的公钥身份。

## 开发测试

在项目根目录运行 `python -m pip install -r requirements.txt -e .`，再执行 `python -m unittest discover -v`。浏览器互通测试需本机 Chrome 和 Python 的 playwright 包，运行 `python -m tests.sdk_browser`。
