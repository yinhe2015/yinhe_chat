# 银河聊天 Python SDK

使用 Python 3.11+，可独立于 Flask 服务安装。SDK 与现有网页使用相同的 P-256、AES-GCM 和消息格式。已有的聊天服务器无需改动。

## 快速体验

在项目根目录的虚拟环境中安装。若本机尚未启动聊天服务，请先按 [README](README.md) 启动。

```sh
source .venv/bin/activate
python -m pip install -e .
export YINHE_SERVER=http://127.0.0.1:5001
yinhe-chat -u 小助手 register
yinhe-chat -u 小助手 echo
```

首次注册时设置测试密码，启动时再输入同一密码。用网页上的**另一个账号**给「小助手」发消息即可收到自动回复。按 Ctrl+C 退出。若在另一台电脑运行 SDK，请把服务器地址换成对应局域网地址。普通安装可用 `python -m pip install .`，只会安装 SDK 及其依赖。

**为机器人单独注册账号。** 每个账号只能有一把当前公钥。SDK 登录时检查已发布公钥，若本地没有对应私钥则抛出 `KeyConflict`。请不要用浏览器登录机器人账号，网页会覆盖公钥。密钥默认按服务器地址和用户名保存在 `~/.yinhe-chat/keys/`，请固定协议、主机名和端口。文件为未加密 PEM，在 POSIX 系统以 0600 权限新建，请妥善保管和备份。不要把私钥放到静态资源目录。

## 交互聊天

```sh
yinhe-chat -u 小助手 users
yinhe-chat -u 小助手 send alice "你好"
yinhe-chat -u 小助手 chat alice
```

聊天中直接输入文本并回车即可发送。终端会显示所有来信，发送对象只随 `/to 用户名` 切换。`/users` 列出用户，`/file 文件路径` 发送文件，`/get 消息ID 保存路径` 下载本次会话收到的文件，不覆盖已有文件。`/quit` 退出。命令行参数会保留在终端历史中，敏感内容不要通过 send 参数传入。

所有命令也可以用 `python -m yinhe_chat` 运行。全局参数 `-s`、`-u` 和 `--key-dir` 必须放在子命令前，分别对应 `YINHE_SERVER`、`YINHE_USER` 和 `YINHE_KEY_DIR`。无人值守时可用环境变量 `YINHE_PASSWORD` 提供密码。

## Python 收发消息与文件

```python
from getpass import getpass
from pathlib import Path
from yinhe_chat import Client

with Client("http://127.0.0.1:5001") as chat:
    password = getpass("聊天账号密码：")
    # 若尚未注册，仅首次调用 chat.register("小助手", password)
    chat.login("小助手", password)
    print(chat.users())
    message_id = chat.send_message("alice", "来自 Python 的消息")
    # chat.send_file("alice", "报告.pdf")
    for msg in chat.poll():
        if msg.type == "text":
            print(msg.sender, msg.text)
        elif msg.type == "file":
            # 使用本地指定的文件名，不信任发送方提供的路径
            with Path(f"收到-{msg.id}.bin").open("xb") as out:
                out.write(chat.download_file(msg))
        else:
            print(msg.id, msg.error)
```

- `register` 和 `login` 返回用户 ID，注册后需首次登录才能发布公钥。接收方也需先登录过。登录令牌只保存在内存。退出 with 块会尝试登出并关闭连接，可显式调用 `logout()` 检查撤销错误。
- `send_message` 和 `send_file` 返回消息 ID。文件请求总大小含表单和认证标签需小于等于 20 MiB。`download_file(msg)` 验证并解密后返回 bytes。
- `poll()` 一次取回所有待处理消息，`listen(interval=3, stop=event)` 返回持续轮询的迭代器。消息有 `id`、`sender`、`created_at`（Unix 秒）、`type`，以及对应的 `text`、`filename`、`file_id` 或 `error`。文件消息对象含解密密钥，避免序列化到日志。
- ChatError 的子类包括 APIError（带 status_code）、NetworkError 和 KeyConflict。轮询器对网络异常、429 和服务端错误退避重试。发送超时后是否成功未知，SDK 不自动重发。

## 自定义机器人

```python
import os
from yinhe_chat import Client, Message

def reply(msg: Message) -> str | None:
    if msg.text == "/ping":
        return "pong"
    return None

with Client(os.environ["YINHE_SERVER"]) as chat:
    chat.login(os.environ["YINHE_USER"], os.environ["YINHE_PASSWORD"])
    chat.run_bot(reply, interval=1)
```

也可以运行 [examples/bot.py](examples/bot.py)，支持 /ping、/time 和 /help。回调逐条执行，返回字符串时自动加密回复原发送者，返回 None 时跳过。机器人只处理文本，会跳过本 SDK 标记为 automated 的自动回复，降低机器人循环对话的风险。自定义发送可传 `automated=True`。该标记由客户端设置，不能用作身份凭据。

`run_bot` 和 `listen` 都接受 `threading.Event` 作为 stop 参数，调用 `event.set()` 会在当前批次结束后停止。可传 `on_error=函数` 接收 (msg, exception)，默认记录失败消息 ID 和异常类型，然后继续。需要处理文件或自定义收件逻辑时请直接使用 `for msg in chat.listen(): ...`。

## AI 机器人

使用提供 Chat Completions 兼容接口的模型服务。以下地址和模型名为示例，请替换成你运行的服务配置。程序在 base_url 后拼接 `/chat/completions`，需要鉴权时通过 `YINHE_AI_KEY` 提供 Bearer 密钥。

```sh
yinhe-chat -u 小助手 ai --base-url http://127.0.0.1:11434/v1 --model qwen3:8b --allow alice --allow bob
```

在网页中给「小助手」发送 `/ai 请用三句话解释局域网`。继续提问仍需带 `/ai`。发送 `/ai reset` 只清除自己在机器人进程内的历史。未授权账号、普通文本和附件不会发给模型。也可以直接使用 Python 配置。

```python
import os
from yinhe_chat import AIResponder, Client

ai = AIResponder(
    base_url="http://127.0.0.1:11434/v1",
    model="qwen3:8b",
    api_key=os.getenv("YINHE_AI_KEY"),
    allowed_users={"alice", "bob"},
    history_turns=6,
    system_prompt="你是局域网技术助手，请用中文简短回答。",
)
with Client(os.environ["YINHE_SERVER"]) as chat:
    chat.login(os.environ["YINHE_USER"], os.environ["YINHE_PASSWORD"])
    chat.run_bot(ai)
```

每位用户默认在内存中保留最近 6 轮成功对话，设置 history_turns=0 可禁用历史。每个机器人账号应使用独立 AIResponder 实例。机器人是解密端点，**模型服务将收到明文问题和该用户保留的上下文**。请告知使用者并选择可信服务。SDK 不执行模型输出，也不将聊天令牌发送给模型。

## 局限与测试

原服务使用 HTTP，密码和令牌可被窃听，公钥未经身份验证，仅用于可信局域网。服务端在拉取时即标记投递，进程中断、解密失败或回调失败都可能导致消息无法再次取回。一个账号只运行一个收件程序，避免并行运行网页、chat 和机器人。回调为同步执行，较慢的模型调用会延迟后续回复。

在项目根目录安装 `python -m pip install -r requirements.txt -e .` 后运行 `python -m unittest discover -v`。测试使用临时数据库与模拟模型服务。浏览器互通测试需本机 Chrome 和 Python 的 playwright 包，运行 `python -m tests.sdk_browser`。
