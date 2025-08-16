import os, json
from pathlib import Path
import requests

SLACK_KEYFILE_DEFAULT = r"D:\slack.json"  # 기본 경로
# ↑ 필요 시 환경변수로 덮어쓰기 가능 (SLACK_KEYFILE)

def load_slack_token():
    keyfile = os.environ.get("SLACK_KEYFILE", SLACK_KEYFILE_DEFAULT)
    p = Path(keyfile)
    if not p.exists():
        raise FileNotFoundError(f"Slack token file not found: {p}")
    with p.open("r", encoding="utf-8") as f:
        data = json.load(f)
    token = (data.get("bot_token") or "").strip()
    if not token:
        raise ValueError("Invalid slack.json: 'bot_token' missing/empty")
    return token

class MyMsg:
    def __init__(self):
        self.token = load_slack_token()

    def send_msg(self, msg=""):
        response = requests.post(
            "https://slack.com/api/chat.postMessage",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/x-www-form-urlencoded"
            },
            data={
                "channel": "#coin_auto_trading",
                "text": msg
            }
        )
        print(response)
        return response
