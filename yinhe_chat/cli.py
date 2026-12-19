import argparse
import os
import sys
from getpass import getpass
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic

from .ai import AIResponder
from .client import Client, Message
from .errors import ChatError


def visible(text: str) -> str:
    """Escape control characters from other users before showing them in a terminal."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def chat(client: Client, peer: str) -> None:
    lines: Queue[str] = Queue()
    files: dict[int, Message] = {}

    def read_input():
        for line in sys.stdin:
            lines.put(line.rstrip("\n"))
        lines.put("/quit")

    print("当前联系人", visible(peer), "｜/users  /to 用户名  /file 路径  /get 消息ID 保存路径  /quit")
    Thread(target=read_input, daemon=True).start()
    next_poll = 0.0
    while True:
        if monotonic() >= next_poll:
            for msg in client.poll():
                body = msg.text or msg.error
                if msg.type == "file":
                    files[msg.id] = msg
                    body = f"[文件 #{msg.id}] {msg.filename}"
                print(f"{visible(msg.sender)} > {visible(body)}")
            next_poll = monotonic() + 2
        try:
            line = lines.get(timeout=max(0, next_poll - monotonic())).strip()
        except Empty:
            continue
        cmd, _, arg = line.partition(" ")
        try:
            if cmd == "/quit":
                return
            if cmd == "/users":
                print(", ".join(map(visible, client.users())))
            elif cmd == "/to" and arg:
                peer = arg.strip()
                print("当前联系人", visible(peer))
            elif cmd == "/file":
                client.send_file(peer, Path(arg).expanduser())
            elif cmd == "/get":
                number, target = arg.split(maxsplit=1)
                msg = files.get(int(number))
                if msg is None:
                    print("找不到该文件消息")
                    continue
                data = client.download_file(msg)
                with Path(target).expanduser().open("xb") as stream:
                    stream.write(data)
                print("文件已保存")
            elif line:
                client.send_message(peer, line)
        except (ChatError, OSError, ValueError) as exc:
            print(visible(str(exc)), file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="银河聊天命令行客户端")
    parser.add_argument("-s", "--server", default=os.getenv("YINHE_SERVER", "http://127.0.0.1:5001"))
    parser.add_argument("-u", "--user", default=os.getenv("YINHE_USER"), required=not os.getenv("YINHE_USER"))
    parser.add_argument("--key-dir", default=os.getenv("YINHE_KEY_DIR"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("register", help="注册并初始化密钥")
    commands.add_parser("users", help="列出用户")
    send = commands.add_parser("send", help="发送一条消息")
    send.add_argument("peer")
    send.add_argument("text")
    commands.add_parser("chat", help="交互聊天").add_argument("peer")
    commands.add_parser("echo", help="自动回复收到的文本")
    ai = commands.add_parser("ai", help="启动 AI 机器人")
    ai.add_argument("--base-url", required=True, help="模型接口根地址，包含 /v1")
    ai.add_argument("--model", required=True)
    ai.add_argument("--allow", action="append", required=True, help="允许提问的账号，可重复指定")
    args = parser.parse_args()

    try:
        password = os.getenv("YINHE_PASSWORD") or getpass("聊天账号密码：")
        with Client(args.server, key_dir=args.key_dir) as client:
            if args.command == "register":
                client.register(args.user, password)
            client.login(args.user, password)
            if args.command == "register":
                print("注册成功，已发布公钥")
            elif args.command == "users":
                print("\n".join(map(visible, client.users())))
            elif args.command == "send":
                print("已发送，消息 ID", client.send_message(args.peer, args.text))
            elif args.command == "chat":
                chat(client, args.peer)
            elif args.command == "echo":
                print("自动回复已启动，按 Ctrl+C 停止")
                client.run_bot(lambda msg: "收到：" + msg.text)
            elif args.command == "ai":
                responder = AIResponder(base_url=args.base_url, model=args.model,
                                        api_key=os.getenv("YINHE_AI_KEY"), allowed_users=args.allow)
                print("AI 机器人已启动，使用 /ai 提问，按 Ctrl+C 停止")
                def report(msg: Message, exc: Exception) -> None:
                    reason = visible(str(exc)) if isinstance(exc, ChatError) else type(exc).__name__
                    print(f"消息 {msg.id} 处理失败，{reason}", file=sys.stderr)

                client.run_bot(responder, on_error=report)
    except KeyboardInterrupt:
        return 130
    except (ChatError, OSError, ValueError, EOFError) as exc:
        print(visible(str(exc)), file=sys.stderr)
        return 1
    return 0
