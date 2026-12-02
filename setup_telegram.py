"""Interactive private-chat setup. Tokens go straight to GitHub secrets via stdin."""

import getpass
import subprocess

import requests

REPO = "anilkumarkmys/breakoutscanner"


def call(token: str, method: str) -> dict:
    try:
        response = requests.post(f"https://api.telegram.org/bot{token}/{method}", timeout=20)
        body = response.json()
        if response.status_code != 200 or not body.get("ok"):
            raise ValueError("Telegram rejected the request. Check your bot token and webhook configuration.")
        return body
    except requests.RequestException:
        raise ValueError("Could not reach Telegram. Check your connection.") from None


def main() -> None:
    print("Create a bot using @BotFather /newbot, then paste the token at the hidden prompt.")
    token = getpass.getpass("Bot token (hidden): ").strip()
    if not token:
        raise ValueError("A bot token is required.")
    bot = call(token, "getMe")["result"]
    print(f"Open https://t.me/{bot['username']} in Telegram and press Start.")
    input("Press Enter after you have pressed Start in that bot's private chat: ")
    updates = call(token, "getUpdates")["result"]
    chats = {}
    for update in updates:
        chat = (update.get("message") or {}).get("chat") or {}
        if chat.get("type") == "private":
            chats[str(chat["id"])] = chat.get("first_name", "Private chat")
    if not chats:
        raise ValueError("No private chat found. Send /start to the bot and run setup again.")
    options = list(chats)
    for index, chat in enumerate(options, 1):
        print(f"{index}. {chats[chat]}")
    choice = int(input("Select your private chat number: "))
    if not 1 <= choice <= len(options):
        raise ValueError("Invalid chat selection.")
    for name, value in (("TELEGRAM_BOT_TOKEN", token), ("TELEGRAM_CHAT_ID", options[choice - 1])):
        result = subprocess.run(
            ["gh", "secret", "set", name, "--repo", REPO],
            input=value, text=True, capture_output=True,
        )
        if result.returncode:
            raise ValueError(f"GitHub could not save {name}. Sign into gh with repository access and rerun setup.")
    print("Private Telegram alerts configured. The next eligible market-hours scan can send up to five new F&O signals.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError):
        print("Setup incomplete. Check your token, send /start, verify gh login, and rerun setup.")
        raise SystemExit(1)
