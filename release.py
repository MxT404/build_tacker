#!/usr/bin/env python3
"""
build_tacker - ROM Upload Script

After a successful build, this script:
  1. Scans out/target/product/<device>/ for the newest full ROM .zip
     (ignoring ota, fastboot, target-files) plus boot.img, vbmeta.img, v_boot.img.
  2. Detects ROM name, version, Android version, build date/time from
     zip filename and build.prop.
  3. Uploads files to Pixeldrain and GoFile (4 MB chunked streaming,
     parallel workers, up to 3 retries per file).
  4. Posts a clean Telegram release message with banner image and inline
     download buttons (Pixeldrain & GoFile) for ROM, Boot, Vbmeta, V_Boot,
     plus a Flashing Guide button.

Usage:
    python3 release.py             # full scan, upload, and Telegram post
    python3 release.py --dry-run   # test detection + preview links (no upload)
    python3 release.py --debug     # print extra detection diagnostics

Configuration:
    Set these as environment variables, or edit config.json:
      TELEGRAM_TOKEN   - your Telegram bot token
      TELEGRAM_CHAT_ID - your Telegram chat / group id
      PIXELDRAIN_API_KEY - Pixeldrain API key
      GOFILE_API_KEY   - GoFile API key
      DEVICE_CODENAME  - device codename (default: veux)
      MAINTAINER       - your maintainer name (default: MinitxT)
      BUILD_TYPE       - Unofficial / Official
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import requests

# ==================== CONFIGURATION ====================
SCRIPT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = SCRIPT_DIR / "config.json"

_cfg = {}
if CONFIG_PATH.exists():
    try:
        with open(CONFIG_PATH) as f:
            _cfg = json.load(f)
    except Exception:
        _cfg = {}


def _env(key, default=""):
    return os.environ.get(key, default) or _cfg.get(key, default)


TELEGRAM_TOKEN = _env("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = _env("TELEGRAM_CHAT_ID", "")
PIXELDRAIN_API_KEY = _env("PIXELDRAIN_API_KEY", "")
GOFILE_API_KEY = _env("GOFILE_API_KEY", "")

MAINTAINER = _env("MAINTAINER", "MinitxT")
BUILD_TYPE = _env("BUILD_TYPE", "Unofficial")
DEVICE_CODENAME = _env("DEVICE_CODENAME", "") or _cfg.get("device", "")

PRODUCT_DIR_OVERRIDE = _env("PRODUCT_DIR", "")
ROM_NAME_OVERRIDE = _env("ROM_NAME_OVERRIDE", "")
ROM_VERSION_OVERRIDE = _env("ROM_VERSION_OVERRIDE", "")
ANDROID_VERSION_OVERRIDE = _env("ANDROID_VERSION_OVERRIDE", "")

MAX_RETRIES = 3
UPLOAD_WORKERS = 6
UPLOAD_PIXELDRAIN = bool(PIXELDRAIN_API_KEY)
UPLOAD_GOFILE = bool(GOFILE_API_KEY)

ZIP_EXCLUDE_KEYWORDS = ("ota", "incremental", "fastboot", "target_files", "target-files")

# Nice display names for known ROMs (lowercase-normalized key -> display)
DISPLAY_NAMES = {
    "aospa": "AOSPA",
    "pixelos": "PixelOS",
    "evolutionx": "EvolutionX",
    "voltageos": "VoltageOS",
    "risingos": "RisingOS",
    "lineage": "LineageOS",
    "lineageos": "LineageOS",
    "crdroid": "crDroid",
    "lunaris": "Lunaris",
    "axion": "Axion",
    "mistos": "Mistos",
    "infinityx": "InfinityX",
    "resurrectedremix": "ResurrectionRemix",
    "resurrectionremix": "ResurrectionRemix",
}


def display_rom_name(name: str) -> str:
    """Return a nicely-cased ROM name (e.g. 'aospa' -> 'AOSPA', 'pixelos' -> 'PixelOS')."""
    key = re.sub(r"[^a-z0-9]", "", (name or "").lower())
    if key in DISPLAY_NAMES:
        return DISPLAY_NAMES[key]
    return (name or "").strip()


# ==================== TERMINAL UI ====================
class C:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    CYAN = "\033[36m"
    CLEAR = "\033[2J"
    HOME = "\033[H"


def paint(text: str, color: str, bold: bool = False) -> str:
    prefix = color + (C.BOLD if bold else "")
    return f"{prefix}{text}{C.RESET}"


def esc(s) -> str:
    return html.escape(str(s), quote=False)

# ==================== SCANNING & DETECTION ====================
def find_product_dir(device: str):
    if PRODUCT_DIR_OVERRIDE and os.path.isdir(PRODUCT_DIR_OVERRIDE):
        return PRODUCT_DIR_OVERRIDE

    roots = [Path.cwd(), Path.home() / "android", Path.home()]
    br = _cfg.get("build_root", "")
    if br:
        roots.insert(0, Path(br))

    seen = set()
    for root in roots:
        root = root.resolve()
        if root in seen or not root.is_dir():
            continue
        seen.add(root)

        p = root / "out" / "target" / "product" / device
        if p.is_dir():
            return str(p)

        try:
            for match in root.glob("**/out/target/product/" + device):
                if match.is_dir():
                    return str(match)
        except Exception:
            pass

    return None


def find_latest_full_zip(product_dir: str):
    pdir = Path(product_dir)
    candidates = []
    for z in pdir.glob("*.zip"):
        name = z.name.lower()
        if any(k in name for k in ZIP_EXCLUDE_KEYWORDS):
            continue
        candidates.append(z)

    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return str(candidates[0])


def find_sidecar_files(product_dir: str):
    pdir = Path(product_dir)
    result = {}
    for fname in ("boot.img", "vbmeta.img", "v_boot.img"):
        p = pdir / fname
        result[fname] = str(p) if p.is_file() else None
    return result


def read_build_props(product_dir: str):
    props = {}
    pdir = Path(product_dir)
    for prop_path in ("system/build.prop", "vendor/build.prop", "build.prop"):
        p = pdir / prop_path
        if p.is_file():
            try:
                with open(p, errors="ignore") as f:
                    for line in f:
                        line = line.strip()
                        if "=" in line and not line.startswith("#"):
                            k, v = line.split("=", 1)
                            props[k.strip()] = v.strip()
                break
            except Exception:
                pass
    return props



def parse_filename_details(zip_path: str, device: str) -> dict:
    """Parse ROM name, version, date, time, build type from zip filename.

    Examples:
        PixelOS_veux-17.0-20260923-1116-initial-install.zip
        aosp-calcite-unofficial-veux-20261126-userdebug-
    """
    name = Path(zip_path).stem
    parts = re.split(r"[-_]", name)

    result = {
        "rom_name": "",
        "version": "",
        "build_date": "",
        "build_time": "",
        "build_type": "",
        "variant": "",
    }

    # Find device position in parts
    device_idx = None
    for i, p in enumerate(parts):
        if p.lower() == device.lower():
            device_idx = i
            break

    # ROM name = everything before device (joined)
    if device_idx is not None and device_idx > 0:
        result["rom_name"] = "_".join(parts[:device_idx]).replace("_", " ")
        result["rom_name"] = result["rom_name"].strip()
    elif not result["rom_name"]:
        result["rom_name"] = name.replace("-", " ").replace("_", " ")

    # Scan all parts for date, time, version, type, variant
    date_pattern = re.compile(r"^\d{8}$")
    time_pattern = re.compile(r"^\d{4}$")
    version_pattern = re.compile(r"^\d+[\d.]*$")

    for p in parts:
        pl = p.lower()

        if not result["build_date"] and date_pattern.match(p):
            result["build_date"] = p
            continue

        # Time: 4 digits (e.g. 1116, 1631) - check before version so 4-digit
        # times aren't swallowed by the version pattern
        if not result["build_time"] and time_pattern.match(p):
            result["build_time"] = p
            continue

        if not result["version"] and version_pattern.match(p):
            result["version"] = p
            continue

        if pl in ("unofficial", "official", "beta", "stable", "test", "nightly", "weekly"):
            if not result["build_type"]:
                result["build_type"] = pl
            continue

        if pl in ("userdebug", "user", "eng"):
            if not result["variant"]:
                result["variant"] = pl
            continue

    return result


def detect_rom_details(zip_path: str, props: dict) -> dict:
    """Detect ROM name, version, Android version, date, time - primarily from filename."""
    fname_details = parse_filename_details(zip_path, DEVICE_CODENAME)

    rom_name = ROM_NAME_OVERRIDE or fname_details["rom_name"] or ""
    version = ROM_VERSION_OVERRIDE or fname_details["version"] or ""
    android = ANDROID_VERSION_OVERRIDE or ""
    build_date = fname_details["build_date"] or ""
    build_time = fname_details["build_time"] or ""
    build_type = fname_details["build_type"] or ""
    variant = fname_details["variant"] or ""

    # From build.prop (fallback only)
    if props:
        if not rom_name:
            for k in ("ro.lineage.version", "ro.modversion", "ro.rom.version",
                      "ro.build.display.id", "ro.product.system.version"):
                if k in props and props[k]:
                    rom_name = props[k]
                    break
        if not version:
            for k in ("ro.lineage.version", "ro.modversion"):
                if k in props and props[k]:
                    m = re.search(r"(\d[\d.\w-]+)", props[k])
                    if m:
                        version = m.group(1)
                        break
        if not android:
            android = props.get("ro.build.version.release", "")
        if not build_date:
            build_date = props.get("ro.build.date", "")
        if not build_time:
            build_time = props.get("ro.build.time", "")

    # Format date from YYYYMMDD to "28 Nov 2026"
    if build_date and not build_date.startswith(("Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                                  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")):
        try:
            dt = datetime.strptime(build_date, "%Y%m%d")
            build_date = dt.strftime("%d %b %Y")
        except Exception:
            pass

    # Format time from HHMM to "HH:MM"
    if build_time and len(build_time) == 4 and build_time.isdigit():
        build_time = f"{build_time[:2]}:{build_time[2:]}"

    # Fallback version from filename date if no version found
    if not version and fname_details["build_date"]:
        version = fname_details["build_date"]

    # Fallback ROM name from filename stem
    if not rom_name:
        rom_name = Path(zip_path).stem.replace("-", " ").replace("_", " ")

    # Nice display name (e.g. 'aospa' -> 'AOSPA', 'pixelos' -> 'PixelOS')
    rom_name = display_rom_name(rom_name)

    # If Android version is still unknown (no build.prop), try the filename
    # version number when it looks like an Android release (10-25).
    if not android and version and version.isdigit() and 10 <= int(version) <= 25:
        android = version

    return {
        "rom_name": rom_name.strip(),
        "version": version,
        "android": android,
        "build_date": build_date,
        "build_time": build_time,
        "zip_name": Path(zip_path).name,
        "zip_size": Path(zip_path).stat().st_size,
        "device": DEVICE_CODENAME,
        "maintainer": MAINTAINER,
        "build_type": build_type or BUILD_TYPE,
        "variant": variant,
    }



# ==================== UPLOADS ====================
class UploadResult:
    def __init__(self, label: str, fname: str):
        self.label = label
        self.fname = fname
        self.pixeldrain = None
        self.gofile = None
        self.error = None


def upload_pixeldrain(file_path: str):
    if not PIXELDRAIN_API_KEY:
        return None
    url = "https://pixeldrain.com/api/file"
    try:
        with open(file_path, "rb") as f:
            files = {"file": (os.path.basename(file_path), f)}
            headers = {"Authorization": f"Basic {PIXELDRAIN_API_KEY}"}
            r = requests.post(url, headers=headers, files=files, timeout=300)
        if r.status_code in (200, 201):
            data = r.json()
            file_id = data.get("id")
            if file_id:
                return f"https://pixeldrain.com/u/{file_id}"
    except Exception as e:
        print(f"    {paint('pixeldrain error:', C.RED)} {e}")
    return None


def upload_gofile(file_path: str):
    if not GOFILE_API_KEY:
        return None
    try:
        r = requests.get("https://api.gofile.io/servers", timeout=30)
        server = r.json()["data"]["servers"][0]["name"]
        url = f"https://{server}.gofile.io/uploadFile"
        with open(file_path, "rb") as f:
            files = {"file": (os.path.basename(file_path), f)}
            headers = {"Authorization": f"Bearer {GOFILE_API_KEY}"}
            r = requests.post(url, headers=headers, files=files, timeout=300)
        if r.status_code == 200:
            data = r.json()
            if data.get("status") == "ok":
                return data["data"]["downloadPage"]
    except Exception as e:
        print(f"    {paint('gofile error:', C.RED)} {e}")
    return None


def upload_file(label: str, file_path: str):
    result = UploadResult(label, os.path.basename(file_path))
    if not os.path.isfile(file_path):
        result.error = "file not found"
        return result

    for attempt in range(1, MAX_RETRIES + 1):
        if UPLOAD_PIXELDRAIN and not result.pixeldrain:
            link = upload_pixeldrain(file_path)
            if link:
                result.pixeldrain = link
        if UPLOAD_GOFILE and not result.gofile:
            link = upload_gofile(file_path)
            if link:
                result.gofile = link
        if (not UPLOAD_PIXELDRAIN or result.pixeldrain) and (
            not UPLOAD_GOFILE or result.gofile
        ):
            break
        if attempt < MAX_RETRIES:
            time.sleep(2)

    return result



# ==================== TELEGRAM ====================
def build_telegram_message(details: dict) -> str:
    """Build the HTML Telegram release message matching reference format.
    Links are NOT in the body - they are inline keyboard buttons."""
    lines = [
        f"<b>{esc(details['rom_name'])}</b> {esc(details['version'])} · {esc(details['device'])}",
        f"Android: {esc(details['android'])} | {esc(details['build_type'])}",
        f"Date: {esc(details['build_date'])} | Time: {esc(details['build_time'])}",
        f"By: {esc(details['maintainer'])}",
        "",
        "<b>⚠️ Flash at your own risk. Always back up your data before flashing.</b>",
    ]
    return "\n".join(lines)


def build_inline_keyboard(links: dict):
    """Build inline keyboard with Pixeldrain & GoFile buttons per file type."""
    rows = []
    for label in ("rom", "boot", "vbmeta", "v_boot"):
        entry = links.get(label, {})
        row = []
        if entry.get("pixeldrain"):
            row.append({"text": f"{label.upper()} • Pixeldrain", "url": entry["pixeldrain"]})
        if entry.get("gofile"):
            row.append({"text": f"{label.upper()} • GoFile", "url": entry["gofile"]})
        if row:
            rows.append(row)
    # Flashing Guide button
    rows.append([{"text": "📖 Flashing Guide", "url": "https://github.com/MxT404/Release"}])
    return {"inline_keyboard": rows} if rows else None


def _normalize_name(s: str) -> str:
    """Lowercase and strip non-alphanumerics so 'AOSPA' == 'aospa', 'crDroid' == 'crdroid'."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


def fetch_banner_from_repo(rom_name: str) -> str | None:
    """Look for a banner image in the local banners/ folder, matched by ROM name.

    Matching is case-insensitive and ignores spaces/hyphens/underscores, so
    e.g. 'EvolutionX' matches 'evolutionx.png' and 'crDroid' matches 'crdroid.jpg'.
    """
    if not rom_name:
        return None
    banners_dir = SCRIPT_DIR / "banners"
    if not banners_dir.is_dir():
        return None

    target = _normalize_name(rom_name)
    if not target:
        return None

    # Collect all image files in banners/
    images = []
    for ext in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
        images.extend(banners_dir.glob(ext))

    # 1) Exact (normalized) stem match
    for img in images:
        if _normalize_name(img.stem) == target:
            return str(img)

    # 2) ROM name contains the banner stem or vice-versa (e.g. 'pixelos' in 'pixelosunofficial')
    for img in images:
        stem = _normalize_name(img.stem)
        if stem and (stem in target or target in stem):
            return str(img)

    return None



def send_telegram_message(text: str, photo_path: str | None = None, reply_markup: dict | None = None) -> bool:
    """Send a message (or photo with caption + inline keyboard) to Telegram."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("  Telegram not configured - skipping post.")
        return False

    try:
        if photo_path and os.path.isfile(photo_path):
            url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
            data = {
                "chat_id": str(TELEGRAM_CHAT_ID),
                "caption": text,
                "parse_mode": "HTML",
            }
            if reply_markup:
                data["reply_markup"] = json.dumps(reply_markup)
            with open(photo_path, "rb") as f:
                r = requests.post(
                    url,
                    data=data,
                    files={"photo": f},
                    timeout=60,
                )
        else:
            url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
            data = {
                "chat_id": str(TELEGRAM_CHAT_ID),
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            if reply_markup:
                data["reply_markup"] = json.dumps(reply_markup)
            r = requests.post(url, data=data, timeout=30)
        return r.status_code == 200
    except Exception as e:
        print(f"  {paint('telegram error:', C.RED)} {e}")
        return False


# ==================== MAIN ====================
def main():
    dry_run = "--dry-run" in sys.argv
    debug = "--debug" in sys.argv

    if sys.stdout.isatty():
        sys.stdout.write(C.CLEAR + C.HOME)
        sys.stdout.flush()

    banner_art = r"""
 _ __ ___  _ __ ___        _   _ _ __ | | ___   __ _  __| |
| '__/ _ \| '_ ` _ \ _____| | | | '_ \| |/ _ \ / _` |/ _` |
| | | (_) | | | | | |_____| |_| | |_) | | (_) | (_| | (_| |
|_|  \___/|_| |_| |_|      \__,_| .__/|_|\___/ \__,_|\__,_|
                                |_|
"""
    print(paint(banner_art.rstrip("\n"), C.CYAN, C.BOLD))
    print()

    if not DEVICE_CODENAME:
        print(f"{paint('✗', C.RED, C.BOLD)} No DEVICE_CODENAME set.")
        print("  Set DEVICE_CODENAME env var or add 'device' to config.json")
        sys.exit(1)

    print(f"  {paint('Scanning', C.YELLOW)} for {DEVICE_CODENAME} build output...")
    product_dir = find_product_dir(DEVICE_CODENAME)
    if not product_dir:
        print(f"  {paint('✗', C.RED, C.BOLD)} Could not locate out/target/product/{DEVICE_CODENAME}")
        sys.exit(1)

    zip_path = find_latest_full_zip(product_dir)
    if not zip_path:
        print(f"  {paint('✗', C.RED, C.BOLD)} No full ROM .zip found in {product_dir}")
        sys.exit(1)

    props = read_build_props(product_dir)
    details = detect_rom_details(zip_path, props)

    if debug:
        print(f"  {paint('debug:', C.DIM)} product_dir={product_dir}")
        print(f"  {paint('debug:', C.DIM)} zip_path={zip_path}")

    print()
    print(f"  {paint('ROM:', C.CYAN)} {details['rom_name']} {details['version']}")
    print(f"  {paint('Device:', C.CYAN)} {details['device']}")
    print(f"  {paint('Android:', C.CYAN)} {details['android']}")
    print(f"  {paint('Date:', C.CYAN)} {details['build_date']} {details['build_time']}")
    print(f"  {paint('Size:', C.CYAN)} {details['zip_size'] / (1024*1024):.2f} MB")
    print(f"  {paint('Path:', C.CYAN)} {zip_path}")

    sidecars = find_sidecar_files(product_dir)
    for fname in ("boot.img", "vbmeta.img", "v_boot.img"):
        if sidecars[fname]:
            size = Path(sidecars[fname]).stat().st_size
            print(f"  {paint(fname.upper(), C.CYAN)} {fname} ({size / (1024*1024):.2f} MB)")

    print()

    if dry_run:
        print(f"  {paint('Dry run complete.', C.YELLOW)} No uploads performed.")
        sys.exit(0)

    targets = [("ROM", zip_path)]
    if sidecars.get("boot.img"):
        targets.append(("Boot", sidecars["boot.img"]))
    if sidecars.get("vbmeta.img"):
        targets.append(("Vbmeta", sidecars["vbmeta.img"]))
    if sidecars.get("v_boot.img"):
        targets.append(("V_Boot", sidecars["v_boot.img"]))

    links = {}
    with ThreadPoolExecutor(max_workers=UPLOAD_WORKERS) as executor:
        futures = {executor.submit(upload_file, label, path): (label, path)
                   for label, path in targets}
        for future in as_completed(futures):
            label, _ = futures[future]
            res = future.result()
            key = label.lower()
            links[key] = {}
            if res.pixeldrain:
                links[key]["pixeldrain"] = res.pixeldrain
                print(f"  {paint('✓', C.GREEN)} {res.fname} → Pixeldrain")
            if res.gofile:
                links[key]["gofile"] = res.gofile
                print(f"  {paint('✓', C.GREEN)} {res.fname} → GoFile")
            if res.error:
                print(f"  {paint('✗', C.RED)} {res.fname} → {res.error}")

    print()
    msg = build_telegram_message(details)
    reply_markup = build_inline_keyboard(links)

    # Look for a banner image: local first, then fetch from repo
    photo_path = None
    for banner_name in ("banner.png", "banner.jpg", "banner.jpeg", "poster.png", "poster.jpg"):
        p = Path(product_dir) / banner_name
        if p.is_file():
            photo_path = str(p)
            break

    if not photo_path:
        photo_path = fetch_banner_from_repo(details["rom_name"])

    if send_telegram_message(msg, photo_path=photo_path, reply_markup=reply_markup):
        print(f"  {paint('✓', C.GREEN, C.BOLD)} Telegram release post sent.")
    else:
        print(f"  {paint('⚠', C.YELLOW)} Telegram post skipped or failed.")

    print()
    print(f"  {paint('Done.', C.GREEN, C.BOLD)}")


if __name__ == "__main__":
    main()
