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

## ROM Upload Script (`release.py`)

After a successful build, run `python3 release.py` to upload and share your ROM:

**Features:**
- Scans `out/target/product/<device>/` for the newest full ROM `.zip` (skips OTA, fastboot, target-files)
- Finds `boot.img`, `vbmeta.img`, `v_boot.img` if present
- **Auto-detects ROM name, device codename, version, build date/time, and build type from the zip filename** (e.g. `PixelOS_veux-17.0-20260923-1116-initial-install.zip`)
- Falls back to `build.prop` if filename parsing doesn't find something
- Uploads to Pixeldrain and GoFile (with API keys, 3 retries per file)
- Posts to Telegram with banner image and inline download buttons matching this format:

```
Lunaris 3.13 · veux
Android: 16 | Unofficial
Date: 28 Nov 2026 | Time: 16:31
By: MinitxT

⚠️ Flash at your own risk. Always back up your data before flashing.

[ROM • Pixeldrain] [ROM • GoFile]
[Boot • Pixeldrain] [Boot • GoFile]
[VBMETA • Pixeldrain] [VBMETA • GoFile]
[V_BOOT • Pixeldrain] [V_BOOT • GoFile]
[📖 Flashing Guide]
```

**Usage:**
```bash
python3 release.py             # full upload + Telegram post
python3 release.py --dry-run   # test detection (no upload)
python3 release.py --debug     # extra diagnostics
```

**Configuration** (environment variables or `config.json`):
- `TELEGRAM_TOKEN` / `TELEGRAM_CHAT_ID` — already set
- `PIXELDRAIN_API_KEY` — for Pixeldrain uploads
- `GOFILE_API_KEY` — for GoFile uploads
- `DEVICE_CODENAME` — set to `veux` in config.json (auto-detected from source tree)
- `MAINTAINER` — always `MinitxT`
- `BUILD_TYPE` — auto-detected from filename

**Banner image:** Place a `banner.png` (or .jpg) in `out/target/product/<device>/` to show as the release poster. If no local banner is found, the bot looks in the `banners/` folder (which includes banner images from tiraq-official/banner_repo) matched by ROM name.

## Commands (in the bot)
- `/status` — current build status
- `/last` — result of the last build
- `/id` — shows your chat ID

