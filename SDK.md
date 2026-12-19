# 银河聊天 Python SDK

`yinhe_chat` 是一个同步 Python 客户端库，支持 Python 3.11+。它负责会话、密钥管理、加密收发和消息监听。应用自行决定如何处理消息，以及何时回复。

## 安装

在项目根目录执行 `python -m pip install .`。也可以从 GitHub 直接安装最新版本。

```sh
python -m pip install git+https://github.com/yinhe2015/yinhe_chat.git
```

客户端只依赖 httpx 和 cryptography。服务端启动方式见 [README](https://github.com/yinhe2015/yinhe_chat#readme)。以下示例假定服务运行在本机 5001 端口，账号密码由应用传入。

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

`ChatError` 的子类包括 `APIError`（带 `status_code`）、`NetworkError` 和 `KeyConflict`。遇到公钥冲突时，请恢复原私钥或改用独立账号。

- 一个账号只能有一把当前公钥。网页登录可能覆盖 SDK 公钥，请分开使用账号。私钥默认按服务器地址和用户名保存在 `~/.yinhe-chat/keys/`。请固定地址和端口，备份未加密的 PEM 文件，并限制访问权限。
- 服务端在拉取时即标记投递。每个账号只运行一个收件程序。进程中断或解密失败后无法再次拉取已投递的消息。
- 聊天服务使用 HTTP，密码和令牌可被窃听，公钥未经身份验证，仅用于可信局域网。请使用临时密码。

## 开发测试

在项目根目录运行 `python -m pip install -r requirements.txt -e .`，再执行 `python -m unittest discover -v`。浏览器互通测试需本机 Chrome 和 Python 的 playwright 包，运行 `python -m tests.sdk_browser`。
