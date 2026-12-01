# build_tacker — Telegram ROM build tracker

Yeh ek Telegram bot hai jo aapke ROM build ko track karta hai. Aapke dost ke `tiraq-official/rom_bot` jaisa, lekin aapki device ke liye customize.

## Ye bot kya karta hai

1. **Auto device codename detect karta hai** — jab aap `rb` se build start karte ho, to ye apne aap pata kar leta hai ki kaunsa device build ho raha hai (TARGET_PRODUCT / TARGET_DEVICE / command-line codename / out/ folder se). Har ROM switch karne par config.json edit karne ki zaroorat nahi.
2. **Sirf build process + progress bar % dikhata hai** — build chalne par ek live card aata hai jisme progress bar, %, actions X/Y, elapsed time aur ETA hota hai. Wahi message edit hota rehta hai (duplicate messages nahi aate).
3. **Fail hua to sirf "Build Failed"** — agar build fail ho to bot sirf "❌ Build Failed" bhejta hai. Koi error log, koi log file share nahi ki jaati.

## Files

| File | Kaam |
|------|------|
| `rombot.py` | Main Telegram bot daemon |
| `config.json` | Bot token, chat_id aur settings |
| `detect_rom.py` | ROM aur device codename auto-detect karta hai source tree se |
| `rb` | Shell build wrapper (source karein apne build shell mein) |

## Setup

### 1. Telegram bot banayein
- @BotFather se jaiye, `/newbot` bhejein, bot ka naam aur username dein.
- Bot token mil jayega — use `config.json` mein `bot_token` ke liye daalein.

### 2. Chat id nikallein
- Apne bot ko Telegram par message bhejein (`/start`).
- Run karein: `python3 rombot.py --getid`
- Aapka chat id print hoga — use `config.json` mein `chat_id` ke liye daalein.

### 3. Dependencies
```
pip install requests
```

### 4. Build shell mein `rb` load karein
Apne ROM source tree ki build shell mein:
```
. build/envsetup.sh
source /path/to/build_tacker/rb
```
Ab build karein:
```
rb brunch fogos -j16
```
(ya `rb ax -br`, `rb mka bacon` — jo bhi aapke ROM ka command ho)

### 5. Bot chalayein
```
python3 rombot.py
```
Ye background mein rahega aur build log watch karega. Systemd service ke liye aap `rombot.service` (reference se) bana sakte hain.

## Kaise kaam karta hai (device codename)

`rb` wrapper har build se pehle `detect_rom.py --write config.json` chalaata hai, jo:
- `TARGET_PRODUCT` / `TARGET_DEVICE` env variable se codename leta hai, ya
- build command mein diye gaye codename ko check karta hai, ya
- `out/target/product/<codename>/` folder se pata karta hai

Detected device/rom `config.json` mein save ho jaata hai aur bot usi ko dikhata hai. Toh aapko har device ke liye config change karne ki zaroorat nahi.

## Failure behavior (zaroori)

Agar build fail hota hai to bot sirf ye bhejta hai:
```
❌ Build Failed — My Custom ROM on fogos
⌛ After: X minutes, Y seconds
Exit code: 1
```
Koi error log aur koi file share nahi hoti (jaa ki aapne kaha: "log nhi share kre").

## Commands (bot mein)
- `/status` — current build status
- `/last` — last build ka result
- `/id` — apna chat id dikhata hai
