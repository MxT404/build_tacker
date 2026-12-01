# build_tacker — Telegram ROM build tracker

This is a Telegram bot that tracks your ROM builds. Like your friend's `tiraq-official/rom_bot`, but customized for your device.

## What this bot does

1. **Auto-detects device codename** — when you start a build with `rb`, it automatically figures out which device is being built (from TARGET_PRODUCT / TARGET_DEVICE / command-line codename / out/ folder). You don't need to edit config.json every time you switch ROMs.
2. **Shows only build process + progress bar %** — while the build runs, a live card appears with progress bar, %, actions X/Y, elapsed time, and ETA. The same message is edited in place (no duplicate messages).
3. **On failure, only "Build Failed"** — if the build fails, the bot sends only "❌ Build Failed". No error log and no log file is shared.

## Files

| File | Purpose |
|------|---------|
| `rombot.py` | Main Telegram bot daemon |
| `config.json` | Bot token, chat_id, and settings |
| `detect_rom.py` | Auto-detects ROM name and device codename from source tree |
| `rb` | Shell build wrapper (source it in your build shell) |

## Setup

### 1. Create a Telegram bot
- Message @BotFather, send `/newbot`, and give your bot a name and username.
- You'll get a bot token — paste it into `config.json` as `bot_token`.

### 2. Get your chat ID
- Send a message to your bot on Telegram (`/start`).
- Run: `python3 rombot.py --getid`
- Your chat ID will be printed — paste it into `config.json` as `chat_id`.

### 3. Dependencies
```
pip install requests
```

### 4. Load `rb` in your build shell
In your ROM source tree's build shell:
```
. build/envsetup.sh
source /path/to/build_tacker/rb
```
Then build:
```
rb brunch <device-codename> -j16
```
(or `rb ax -br`, `rb mka bacon` — whatever your ROM's build command is)

### 5. Run the bot
```
python3 rombot.py
```
It stays in the background watching the build log. For a systemd service, you can create `rombot.service` (based on the reference).

## How it works (device codename)

The `rb` wrapper runs `detect_rom.py --write config.json` before each build, which:
- takes the codename from the `TARGET_PRODUCT` / `TARGET_DEVICE` environment variable, or
- checks the codename given in the build command, or
- detects it from the `out/target/product/<codename>/` folder

The detected device/ROM is saved to `config.json` and shown by the bot. So you don't need to change config for every device.

## Failure behavior (important)

If the build fails, the bot sends only this:
```
❌ Build Failed — <ROM> on <device>
⌛ After: X minutes, Y seconds
Exit code: 1
```
No error log and no file is shared (as you requested: "don't share logs").

## Commands (in the bot)
- `/status` — current build status
- `/last` — result of the last build
- `/id` — shows your chat ID
- `/credit` — bot credits (created by saptak)

