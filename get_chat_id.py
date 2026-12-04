import os
import requests

token = os.environ["TELEGRAM_BOT_TOKEN"]

url = f"https://api.telegram.org/bot{token}/getUpdates"
response = requests.get(url)
data = response.json()

for update in data.get("result", []):
    message = update.get("message", {})
    chat = message.get("chat", {})
    if chat.get("type") == "private":
        print("TON CHAT ID :", chat.get("id"))
