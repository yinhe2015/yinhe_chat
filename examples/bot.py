"""Run with YINHE_USER and YINHE_PASSWORD set for a dedicated SDK account."""
import os
from datetime import datetime

from yinhe_chat import Client, Message


def reply(message: Message) -> str | None:
    match message.text.strip():
        case "/ping":
            return "pong"
        case "/time":
            return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
        case "/help":
            return "支持 /ping 和 /time"
        case _:
            return None


if __name__ == "__main__":
    with Client(os.getenv("YINHE_SERVER", "http://127.0.0.1:5001"),
                key_dir=os.getenv("YINHE_KEY_DIR")) as client:
        client.login(os.environ["YINHE_USER"], os.environ["YINHE_PASSWORD"])
        client.run_bot(reply, interval=1)
