import json
import os
import random
from datetime import datetime
from pathlib import Path
import requests
from dotenv import load_dotenv

load_dotenv()

API_BASE = "https://api.wolvesville.com"
API_KEY = os.getenv("WOLVESVILLE_API_KEY", "").strip()
CLAN_ID = os.getenv("WOLVESVILLE_CLAN_ID", "").strip()
ADMIN_USERNAMES = [
    u.strip().lower()
    for u in os.getenv("ADMIN_USERNAMES", "iMirac").split(",")
    if u.strip()
]
# İsteğe bağlı özel endpoint varsa kullanılır; yoksa API_BASE + CLAN_CHAT_PATH kullanılır.
CLAN_CHAT_ENDPOINT = os.getenv("CLAN_CHAT_ENDPOINT", "").strip()
CLAN_CHAT_PATH = os.getenv("CLAN_CHAT_PATH", "/clans/{clan_id}/chat").strip()

MAX_CHAT_LENGTH = 256
STATE_FILE = Path("bot_state.json")

HEADERS = {
    "Authorization": f"Bot {API_KEY}",
    "Content-Type": "application/json",
    "Accept": "application/json",
}

GUNAYDIN_MESAJLARI = [
    "Günaydın Precious Coffee ailesi! Kahveler hazırsa yeni güne güzel oyunlarla başlayalım.",
    "Günaydınlar! Bugün klan XP'si ve görevler için harika bir gün olsun.",
    "Günaydın! Güne enerjik başladık, sohbet ve oyunlarda görüşmek üzere.",
]

IYI_GECELER_MESAJLARI = [
    "İyi geceler Precious Coffee! Günün yorgunluğunu atanlara tatlı rüyalar.",
    "Gece yarısına yaklaşırken iyi geceler dilerim, yarın görevlerde görüşürüz.",
    "İyi geceler! Bugünkü emeğiniz ve sohbetiniz için teşekkürler, dinlenmeye geçelim.",
]


def log(msg: str) -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{now}] {msg}"
    print(line, flush=True)


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "known_members": {},
        "weekly_baseline_xp": {},
        "last_quest_signature": None,
        "last_morning_date": None,
        "target_morning_time": None,
        "last_night_date": None,
        "target_night_time": None,
        "last_sunday_top_xp_date": None,
    }


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def api_get(path: str):
    url = f"{API_BASE}{path}"
    resp = requests.get(url, headers=HEADERS, timeout=20)
    if resp.status_code != 200:
        raise RuntimeError(f"GET {path} -> HTTP {resp.status_code}: {resp.text[:250]}")
    return resp.json()


def send_clan_message(text: str) -> None:
    clean_msg = (text or "").strip()[:MAX_CHAT_LENGTH]
    if not clean_msg:
        return

    log(f"[KLAN MESAJI] -> {clean_msg}")

    if CLAN_CHAT_ENDPOINT:
        target_url = CLAN_CHAT_ENDPOINT.format(clan_id=CLAN_ID)
    elif CLAN_ID and CLAN_CHAT_PATH:
        path = CLAN_CHAT_PATH.format(clan_id=CLAN_ID)
        if not path.startswith("/"):
            path = f"/{path}"
        target_url = f"{API_BASE}{path}"
    else:
        return

    try:
        r = requests.post(
            target_url,
            headers=HEADERS,
            json={"message": clean_msg},
            timeout=15,
        )
        log(f"[CLAN CHAT] HTTP {r.status_code}: {r.text[:200]}")
    except Exception as e:
        log(f"[CLAN CHAT HATA] {e}")


def get_members_detailed() -> list:
    data = api_get(f"/clans/{CLAN_ID}/members/detailed")
    return data if isinstance(data, list) else []


def extract_quest_contributors(quest_data: dict) -> list[tuple[str, int]]:
    if not isinstance(quest_data, dict):
        return []

    raw_list = None
    for key in ("participants", "contributions", "members", "contributors", "players"):
        val = quest_data.get(key)
        if isinstance(val, list) and val:
            raw_list = val
            break

    if not raw_list:
        return []

    contributors: list[tuple[str, int]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue

        nested_player = item.get("player") if isinstance(item.get("player"), dict) else {}
        name = (
            item.get("username")
            or item.get("name")
            or item.get("playerName")
            or nested_player.get("username")
            or nested_player.get("name")
            or str(item.get("playerId") or nested_player.get("id") or "Üye")[:8]
        )

        raw_score = None
        for score_key in ("contribution", "xp", "progress", "points", "score", "amount"):
            if item.get(score_key) is not None:
                raw_score = item.get(score_key)
                break

        try:
            score_val = int(raw_score or 0)
        except (TypeError, ValueError):
            score_val = 0

        if score_val > 0:
            contributors.append((str(name), score_val))

    contributors.sort(key=lambda x: x[1], reverse=True)
    return contributors


def format_quest_message(ozet: str, contributors: list[tuple[str, int]]) -> str:
    prefix = f"⚔️ Yeni görev aşaması: {ozet}."
    if not contributors:
        return prefix[:MAX_CHAT_LENGTH]

    top_items = [f"{uname} ({val})" for uname, val in contributors[:4]]
    extra_count = len(contributors) - len(top_items)
    suffix = f" +{extra_count}" if extra_count > 0 else ""
    full = f"{prefix} Aktif ({len(contributors)}): {', '.join(top_items)}{suffix}"
    return full[:MAX_CHAT_LENGTH]


def get_active_quest_info() -> tuple[str | None, str, list[tuple[str, int]]]:
    quest_data = None
    try:
        quest_data = api_get(f"/clans/{CLAN_ID}/quests/active")
    except Exception:
        try:
            q_all = api_get(f"/clans/{CLAN_ID}/quests")
            if isinstance(q_all, dict):
                quest_data = q_all.get("activeQuest") or q_all.get("currentQuest") or q_all
        except Exception:
            return None, "", []

    if not quest_data or not isinstance(quest_data, dict):
        return None, "", []

    quest_id = (
        quest_data.get("id")
        or quest_data.get("questId")
        or quest_data.get("tierId")
        or ""
    )
    tier = (
        quest_data.get("tier")
        or quest_data.get("stage")
        or quest_data.get("step")
        or quest_data.get("level")
        or quest_data.get("currentTier")
        or ""
    )
    title = (
        quest_data.get("name")
        or quest_data.get("title")
        or quest_data.get("roleId")
        or "Klan Görevi"
    )

    if not quest_id and tier == "" and not quest_data:
        return None, "", []

    signature = f"{quest_id}:{tier}"
    ozet = f"{title}" + (f" (Aşama/Tier: {tier})" if tier != "" else "")
    contributors = extract_quest_contributors(quest_data)
    return signature, ozet, contributors


def calculate_weekly_gains(state: dict, members: list) -> list[dict]:
    baseline = state.setdefault("weekly_baseline_xp", {})
    results = []

    for m in members:
        pid = m.get("playerId")
        if not pid:
            continue
        username = m.get("username", "Bilinmeyen")
        current_xp = int(m.get("xp", 0) or 0)

        if pid not in baseline:
            baseline[pid] = current_xp
            gained = current_xp
        else:
            prev_xp = int(baseline[pid] or 0)
            gained = max(0, current_xp - prev_xp)

        results.append({
            "playerId": pid,
            "username": username,
            "gained_xp": gained,
            "total_xp": current_xp,
        })

    results.sort(key=lambda x: (x["gained_xp"], x["total_xp"]), reverse=True)
    save_state(state)
    return results


def check_sunday_20_top_xp(state: dict, members: list, now: datetime) -> None:
    if now.weekday() != 6:
        return

    today_str = now.strftime("%Y-%m-%d")
    current_hhmm = now.strftime("%H:%M")

    if state.get("last_sunday_top_xp_date") == today_str:
        return

    if current_hhmm >= "20:00":
        ranked = calculate_weekly_gains(state, members)[:5]
        if ranked:
            winner = ranked[0]
            lines = [f"👑 Haftanın 1.'si: {winner['username']} (+{winner['gained_xp']:,} XP)".replace(",", ".")]
            rest = [
                f"{idx}. {item['username']} (+{item['gained_xp']:,})".replace(",", ".")
                for idx, item in enumerate(ranked[1:], start=2)
            ]
            if rest:
                lines.append("📊 İlk 5: " + ", ".join(rest))
            send_clan_message(" | ".join(lines))

            baseline = state.setdefault("weekly_baseline_xp", {})
            for m in members:
                pid = m.get("playerId")
                if pid:
                    baseline[pid] = int(m.get("xp", 0) or 0)

        state["last_sunday_top_xp_date"] = today_str
        save_state(state)


def pick_random_hhmm(start_hour: int, end_hour: int) -> str:
    hour = random.randint(start_hour, end_hour - 1)
    minute = random.randint(0, 59)
    return f"{hour:02d}:{minute:02d}"


def check_scheduled_greetings(state: dict, now: datetime) -> None:
    today_str = now.strftime("%Y-%m-%d")
    current_hhmm = now.strftime("%H:%M")

    if state.get("last_morning_date") != today_str:
        if not state.get("target_morning_time"):
            state["target_morning_time"] = pick_random_hhmm(8, 9)
            log(f"Bugünkü Günaydın hedef saati belirlendi: {state['target_morning_time']}")
            save_state(state)

        if 8 <= now.hour < 9 and current_hhmm >= state["target_morning_time"]:
            msg = random.choice(GUNAYDIN_MESAJLARI)
            send_clan_message(msg)
            state["last_morning_date"] = today_str
            state["target_morning_time"] = None
            save_state(state)

    if state.get("last_night_date") != today_str:
        if not state.get("target_night_time"):
            state["target_night_time"] = pick_random_hhmm(23, 24)
            log(f"Bugünkü İyi Geceler hedef saati belirlendi: {state['target_night_time']}")
            save_state(state)

        if now.hour == 23 and current_hhmm >= state["target_night_time"]:
            msg = random.choice(IYI_GECELER_MESAJLARI)
            send_clan_message(msg)
            state["last_night_date"] = today_str
            state["target_night_time"] = None
            save_state(state)


def check_new_members(state: dict, members: list) -> None:
    known = state.get("known_members", {})
    current_map = {}

    for m in members:
        pid = m.get("playerId")
        if not pid:
            continue
        uname = m.get("username", "Oyuncu")
        xp = int(m.get("xp", 0) or 0)
        current_map[pid] = {"username": uname, "xp": xp}

    if not known and current_map:
        state["known_members"] = current_map
        save_state(state)
        log(f"İlk üye listesi kaydedildi ({len(current_map)} üye).")
        return

    for pid, info in current_map.items():
        if pid not in known:
            uname = info["username"]
            send_clan_message(
                f"🎉 Hoş geldin {uname}! Precious Coffee'ye katıldığın için mutluyuz."
            )

    state["known_members"] = current_map
    save_state(state)


def check_new_quest_stage(state: dict) -> None:
    sig, ozet, contributors = get_active_quest_info()
    if not sig:
        return

    prev_sig = state.get("last_quest_signature")
    if prev_sig is None:
        state["last_quest_signature"] = sig
        save_state(state)
        log(f"Mevcut görev aşaması kaydedildi: {ozet} | Aktif katılımcı: {len(contributors)}")
        return

    if sig != prev_sig:
        state["last_quest_signature"] = sig
        save_state(state)
        send_clan_message(format_quest_message(ozet, contributors))


def run_once(state: dict) -> None:
    now = datetime.now()
    members = get_members_detailed()
    if members:
        check_new_members(state, members)
        check_sunday_20_top_xp(state, members, now)

    check_new_quest_stage(state)
    check_scheduled_greetings(state, now)


def main() -> None:
    if not API_KEY or not CLAN_ID:
        raise RuntimeError("WOLVESVILLE_API_KEY ve WOLVESVILLE_CLAN_ID ortam değişkenlerinde tanımlı olmalı.")

    log(f"Tek seferlik kontrol başlatıldı | Klan ID: {CLAN_ID}")
    state = load_state()
    run_once(state)
    save_state(state)
    log("Kontrol tamamlandı.")


if __name__ == "__main__":
    main()
