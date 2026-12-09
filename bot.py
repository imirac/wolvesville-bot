import json
import os
import random
import time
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
CLAN_CHAT_ENDPOINT = os.getenv("CLAN_CHAT_ENDPOINT", "").strip()
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "60"))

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
    with open("bot.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "known_members": {},           # playerId -> {"username": ..., "xp": ...}
        "weekly_baseline_xp": {},      # playerId -> xp (haftalık başlangıç/önceki kayıt)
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
    log(f"[KLAN MESAJI] -> {text}")
    if CLAN_CHAT_ENDPOINT:
        try:
            r = requests.post(
                CLAN_CHAT_ENDPOINT,
                headers=HEADERS,
                json={"clanId": CLAN_ID, "message": text},
                timeout=15,
            )
            log(f"[CHAT ENDPOINT] HTTP {r.status_code}")
        except Exception as e:
            log(f"[CHAT ENDPOINT HATA] {e}")


def get_members_detailed() -> list:
    data = api_get(f"/clans/{CLAN_ID}/members/detailed")
    return data if isinstance(data, list) else []


def get_active_quest_signature() -> tuple[str | None, str]:
    try:
        quest_data = api_get(f"/clans/{CLAN_ID}/quests/active")
    except Exception:
        try:
            q_all = api_get(f"/clans/{CLAN_ID}/quests")
            quest_data = q_all.get("activeQuest") or q_all.get("currentQuest") or q_all
        except Exception:
            return None, ""

    if not quest_data or not isinstance(quest_data, dict):
        return None, ""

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
        return None, ""

    signature = f"{quest_id}:{tier}"
    ozet = f"{title}" + (f" (Aşama/Tier: {tier})" if tier != "" else "")
    return signature, ozet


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


def format_top10_xp(members: list, state: dict | None = None) -> str:
    if state is not None:
        ranked = calculate_weekly_gains(state, members)[:10]
        lines = ["🏆 Haftalık En Çok XP Kasan İlk 10 Üye:"]
        for idx, item in enumerate(ranked, start=1):
            lines.append(
                f"{idx}. {item['username']} — +{item['gained_xp']:,} XP".replace(",", ".")
            )
        return "\n".join(lines)

    sorted_members = sorted(
        members,
        key=lambda m: m.get("xp", 0) or 0,
        reverse=True,
    )[:10]

    lines = ["🏆 En Yüksek XP'ye Sahip İlk 10 Üye:"]
    for idx, m in enumerate(sorted_members, start=1):
        username = m.get("username", "Bilinmeyen")
        xp = int(m.get("xp", 0) or 0)
        lines.append(f"{idx}. {username} — {xp:,} XP".replace(",", "."))
    return "\n".join(lines)


def check_sunday_20_top_xp(state: dict, members: list, now: datetime) -> None:
    # Haftanın günleri: Pazartesi=0 ... Cumartesi=5, Pazar=6
    if now.weekday() != 6:
        return

    today_str = now.strftime("%Y-%m-%d")
    current_hhmm = now.strftime("%H:%M")

    if state.get("last_sunday_top_xp_date") == today_str:
        return

    if current_hhmm >= "20:00":
        ranked = calculate_weekly_gains(state, members)[:10]
        if ranked:
            winner = ranked[0]
            top_lines = [
                f"👑 Bu haftanın en çok XP kasan üyesi: **{winner['username']}** (+{winner['gained_xp']:,} XP)!".replace(",", "."),
                "",
                "📊 Haftalık İlk 10:",
            ]
            for idx, item in enumerate(ranked, start=1):
                top_lines.append(
                    f"{idx}. {item['username']} — +{item['gained_xp']:,} XP".replace(",", ".")
                )
            send_clan_message("\n".join(top_lines))

            # Yeni hafta başlangıcı için baz XP'yi güncelleyip Pazar kaydını işle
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
                f"🎉 Hoş geldin {uname}! Precious Coffee ailesine katıldığın için mutluyuz."
            )

    state["known_members"] = current_map
    save_state(state)


def check_new_quest_stage(state: dict) -> None:
    sig, ozet = get_active_quest_signature()
    if not sig:
        return

    prev_sig = state.get("last_quest_signature")
    if prev_sig is None:
        state["last_quest_signature"] = sig
        save_state(state)
        log(f"Mevcut görev aşaması kaydedildi: {ozet}")
        return

    if sig != prev_sig:
        state["last_quest_signature"] = sig
        save_state(state)
        send_clan_message(
            f"⚔️ Klan görevinin yeni aşaması başladı: {ozet}! Katkılarınız için şimdiden teşekkürler."
        )


def run_once(state: dict, print_top10: bool = False) -> None:
    now = datetime.now()
    members = get_members_detailed()
    if members:
        check_new_members(state, members)
        check_sunday_20_top_xp(state, members, now)
        if print_top10:
            log("\n" + format_top10_xp(members, state))

    check_new_quest_stage(state)
    check_scheduled_greetings(state, now)


def main() -> None:
    if not API_KEY or not CLAN_ID:
        raise RuntimeError("WOLVESVILLE_API_KEY ve WOLVESVILLE_CLAN_ID .env dosyasında tanımlı olmalı.")

    log(f"Bot başlatıldı | Klan ID: {CLAN_ID} | Yöneticiler: {', '.join(ADMIN_USERNAMES)}")
    state = load_state()

    run_once(state, print_top10=True)

    while True:
        time.sleep(POLL_SECONDS)
        try:
            run_once(state, print_top10=False)
        except Exception as e:
            log(f"[DÖNGÜ HATASI] {e}")


if __name__ == "__main__":
    main()