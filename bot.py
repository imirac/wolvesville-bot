import datetime
import json
import os
import random
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("WOLVESVILLE_API_KEY", "").strip()
CLAN_ID = os.getenv("WOLVESVILLE_CLAN_ID", "").strip()
ADMIN_USERNAMES_RAW = os.getenv("ADMIN_USERNAMES", "iMirac")
ADMIN_USERNAMES = {
    name.strip().lower()
    for name in ADMIN_USERNAMES_RAW.split(",")
    if name.strip()
}

STATE_FILE = "bot_state.json"
MAX_CHAT_LENGTH = 256
MAX_ANNOUNCEMENT_LENGTH = 1000
TZ = ZoneInfo("Europe/Istanbul")

BASE_URL = "https://api.wolvesville.com"
CLAN_CHAT_PATH = os.getenv("CLAN_CHAT_PATH", "/clans/{clanId}/chat").strip()
CLAN_ANNOUNCEMENTS_PATH = os.getenv(
    "CLAN_ANNOUNCEMENTS_PATH", "/clans/{clanId}/announcements"
).strip()

GUNAYDIN_MESAJLARI = [
    "Günaydın Precious Coffee! ☀ Kahveler hazırsa yeni güne güzel oyunlarla başlayalım.",
    "Günaydın! 😊 Güne enerjik başladık, sohbet ve oyunlarda görüşmek üzere.",
    "Günaydınlar! Bugün görevler için harika bir gün olsun. 🎯",
    "Kahveler taze, gün başlıyor! ☕ Günaydın Precious Coffee."
]

IYI_GECELER_MESAJLARI = [
    "İyi geceler, Precious Coffee! 🌙 Günün yorgunluğunu atma zamanı, tatlı rüyalar.",
    "Gece yarısına yaklaşırken iyi geceler dilerim, yarın görevlerde görüşürüz. 🤠",
    "İyi geceler! Bugünkü emeğiniz ve sohbetiniz için teşekkürler, dinlenme zamanı. 😴",
    "Geceye başlarken iyi geceler dilerim, Precious Coffee! 😊 Uyumayan baykuşlara da iyi oyunlar. 🦉"
]


def log(msg: str) -> None:
    now_str = datetime.datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now_str}] {msg}", flush=True)


def _clean_xp_map(raw_map: Any) -> Dict[str, int]:
    cleaned: Dict[str, int] = {}
    if isinstance(raw_map, dict):
        for pid, xp_val in raw_map.items():
            if isinstance(pid, str) and pid.strip():
                try:
                    cleaned[pid.strip()] = int(xp_val)
                except (TypeError, ValueError):
                    continue
    return cleaned


def load_state() -> Dict[str, Any]:
    default_state: Dict[str, Any] = {
        "initialized": False,
        "known_members": [],
        "last_quest_signature": None,
        "last_active_quest_id": None,
        "last_completed_quest_signature": None,
        "last_started_quest_signature": None,
        "last_announced_stage_signature": None,
        "last_finished_quest_id": None,
        "stage_baseline_xp": {},
        "quest_baseline_xp": {},
        "target_date": None,
        "target_morning_time": None,
        "target_night_time": None,
        "last_morning_date": None,
        "last_night_date": None,
        "last_weekly_xp_key": None,
        "weekly_baseline_xp": {},
        "last_monthly_xp_key": None,
        "monthly_baseline_xp": {},
    }
    if not os.path.exists(STATE_FILE):
        return default_state
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for k, v in default_state.items():
                data.setdefault(k, v)
            return data
    except Exception as exc:
        log(f"Durum dosyasi okunamadi, varsayilan durum kullaniliyor: {type(exc).__name__}")
    return default_state


def save_state(state: Dict[str, Any]) -> None:
    clean_members: List[str] = []
    for m in state.get("known_members", []):
        if isinstance(m, str) and m.strip():
            clean_members.append(m.strip())
    state["known_members"] = list(dict.fromkeys(clean_members))

    state["weekly_baseline_xp"] = _clean_xp_map(state.get("weekly_baseline_xp", {}))
    state["monthly_baseline_xp"] = _clean_xp_map(state.get("monthly_baseline_xp", {}))

    clean_stage_baseline: Dict[str, Dict[str, int]] = {}
    raw_stage_baseline = state.get("stage_baseline_xp", {})
    if isinstance(raw_stage_baseline, dict):
        for sig_key, player_map in raw_stage_baseline.items():
            if isinstance(sig_key, str) and sig_key.strip() and isinstance(player_map, dict):
                clean_stage_baseline[sig_key.strip()] = _clean_xp_map(player_map)
    state["stage_baseline_xp"] = clean_stage_baseline

    clean_quest_baseline: Dict[str, Dict[str, int]] = {}
    raw_quest_baseline = state.get("quest_baseline_xp", {})
    if isinstance(raw_quest_baseline, dict):
        for qid, player_map in raw_quest_baseline.items():
            if isinstance(qid, str) and qid.strip() and isinstance(player_map, dict):
                clean_quest_baseline[qid.strip()] = _clean_xp_map(player_map)
    state["quest_baseline_xp"] = clean_quest_baseline

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def api_headers() -> Dict[str, str]:
    return {
        "Authorization": f"Bot {API_KEY}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def build_clan_url(default_path: str, env_path: str) -> str:
    clean_clan_id = (CLAN_ID or "").strip().strip("/")
    raw_path = (env_path or "").strip() or default_path
    resolved_path = (
        raw_path.replace("{clan_id}", clean_clan_id)
        .replace("{clanId}", clean_clan_id)
        .strip()
    )
    if not resolved_path or resolved_path == "/":
        resolved_path = (
            default_path.replace("{clan_id}", clean_clan_id)
            .replace("{clanId}", clean_clan_id)
            .strip()
        )
    if not resolved_path.startswith("/"):
        resolved_path = "/" + resolved_path
    return f"{BASE_URL.rstrip('/')}{resolved_path}"


def api_get(path: str) -> Any:
    clean_path = path if path.startswith("/") else "/" + path
    url = f"{BASE_URL.rstrip('/')}{clean_path}"
    for attempt in range(3):
        try:
            resp = requests.get(url, headers=api_headers(), timeout=20)
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", "2"))
                time.sleep(min(max(retry_after, 1.0), 10.0))
                continue
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            if attempt == 2:
                raise RuntimeError(f"GET istegi basarisiz ({path}): {type(exc).__name__}") from exc
            time.sleep(1.5 * (attempt + 1))
    return None


def format_multiline_text(message: str, max_len: int) -> str:
    raw = (message or "").replace("\\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.split("\n")]
    clean_msg = "\n".join(line for line in lines if line).strip()
    if not clean_msg:
        return ""
    if len(clean_msg) > max_len:
        clean_msg = clean_msg[: max_len - 1].rstrip() + "…"
    return clean_msg


def split_chat_chunks(message: str, max_len: int = MAX_CHAT_LENGTH) -> List[str]:
    raw = (message or "").replace("\\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.split("\n")]
    lines = [line for line in lines if line]
    if not lines:
        return []

    chunks: List[str] = []
    current = ""

    for line in lines:
        if len(line) > max_len:
            if current:
                chunks.append(current)
                current = ""
            remaining = line
            while len(remaining) > max_len:
                cut = remaining.rfind(" ", 0, max_len)
                if cut <= 0:
                    cut = max_len
                part = remaining[:cut].strip()
                if part:
                    chunks.append(part)
                remaining = remaining[cut:].strip()
            current = remaining
            continue

        candidate = f"{current}\n{line}" if current else line
        if len(candidate) <= max_len:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = line

    if current:
        chunks.append(current)
    return chunks


def post_clan_json(tag: str, url: str, message: str, max_len: int) -> bool:
    if not API_KEY or not CLAN_ID:
        raise RuntimeError("WOLVESVILLE_API_KEY ve WOLVESVILLE_CLAN_ID ayarlanmis olmali.")

    clean_msg = format_multiline_text(message, max_len)
    if not clean_msg:
        return False

    payload = {"message": clean_msg}
    log(f"[{tag}] Uzunluk={len(clean_msg)} | URL={url}")

    for attempt in range(3):
        try:
            resp = requests.post(url, headers=api_headers(), json=payload, timeout=20)
            log(f"[{tag}] HTTP {resp.status_code}")
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", "2"))
                time.sleep(min(max(retry_after, 1.0), 10.0))
                continue
            if 200 <= resp.status_code < 300:
                return True
            if attempt == 2:
                return False
        except Exception as exc:
            log(f"[{tag}] Hata: {type(exc).__name__}")
            if attempt == 2:
                return False
        time.sleep(1.5 * (attempt + 1))
    return False


def send_clan_message(message: str) -> bool:
    url = build_clan_url("/clans/{clanId}/chat", CLAN_CHAT_PATH)
    chunks = split_chat_chunks(message, MAX_CHAT_LENGTH)
    if not chunks:
        return False

    all_ok = True
    for idx, chunk in enumerate(chunks):
        ok = post_clan_json(f"CLAN CHAT {idx + 1}/{len(chunks)}", url, chunk, MAX_CHAT_LENGTH)
        if not ok:
            all_ok = False
        if idx < len(chunks) - 1:
            time.sleep(0.8)
    return all_ok


def send_clan_announcement(message: str) -> bool:
    url = build_clan_url("/clans/{clanId}/announcements", CLAN_ANNOUNCEMENTS_PATH)
    return post_clan_json(
        "CLAN ANNOUNCEMENT", url, message, MAX_ANNOUNCEMENT_LENGTH
    )


def extract_member_id(member: Dict[str, Any]) -> str:
    for key in ("playerId", "id", "userId"):
        val = member.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    user_obj = member.get("user")
    if isinstance(user_obj, dict):
        for key in ("id", "playerId"):
            val = user_obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def extract_member_name(member: Dict[str, Any]) -> str:
    for key in ("username", "name", "displayName"):
        val = member.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    user_obj = member.get("user")
    if isinstance(user_obj, dict):
        for key in ("username", "name"):
            val = user_obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return "Üye"


def extract_member_xp(member: Dict[str, Any]) -> int:
    for key in ("xp", "totalXp", "clanXp", "contributionXp", "score"):
        val = member.get(key)
        if isinstance(val, (int, float)):
            return int(val)
    return 0


def get_clan_members() -> List[Dict[str, Any]]:
    clean_clan_id = (CLAN_ID or "").strip().strip("/")
    data = api_get(f"/clans/{clean_clan_id}/members")
    if isinstance(data, list):
        return [m for m in data if isinstance(m, dict)]
    if isinstance(data, dict):
        for key in ("members", "data", "items"):
            if isinstance(data.get(key), list):
                return [m for m in data[key] if isinstance(m, dict)]
    return []


def get_active_quest() -> Optional[Dict[str, Any]]:
    clean_clan_id = (CLAN_ID or "").strip().strip("/")
    for path in (f"/clans/{clean_clan_id}/quests/active", f"/clans/{clean_clan_id}/quest"):
        try:
            data = api_get(path)
            if isinstance(data, dict) and data:
                return data
        except Exception:
            continue
    return None


def extract_quest_inner(quest: Dict[str, Any]) -> Dict[str, Any]:
    inner = quest.get("quest")
    return inner if isinstance(inner, dict) else {}


def extract_quest_id(quest: Dict[str, Any]) -> str:
    inner = extract_quest_inner(quest)
    for obj in (inner, quest):
        for key in ("id", "questId"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def extract_quest_title(quest: Dict[str, Any]) -> str:
    inner = extract_quest_inner(quest)
    for obj in (quest, inner):
        for key in ("title", "name", "promoTitle"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return "Klan Görevi"


def extract_quest_tier(quest: Dict[str, Any]) -> str:
    inner = extract_quest_inner(quest)
    for obj in (quest, inner):
        for key in ("tier", "stage", "currentStage", "level"):
            val = obj.get(key)
            if val is not None and str(val).strip() != "":
                try:
                    return str(int(val) + 1)
                except (TypeError, ValueError):
                    return str(val).strip()
    return ""


def extract_total_quest_tiers(quest: Dict[str, Any]) -> Optional[int]:
    inner = extract_quest_inner(quest)
    for obj in (quest, inner):
        for key in ("totalTiers", "maxTier", "tierCount", "totalStages", "maxStage", "stageCount"):
            val = obj.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and int(val) > 0:
                return int(val)
        tiers_list = obj.get("tiers") or obj.get("stages")
        if isinstance(tiers_list, list) and len(tiers_list) > 0:
            return len(tiers_list)
    return None


def build_quest_signature(quest: Dict[str, Any]) -> str:
    return f"{extract_quest_id(quest)}:{extract_quest_tier(quest)}:{extract_quest_title(quest)}"


def is_quest_stage_finished(quest: Dict[str, Any]) -> bool:
    if quest.get("tierFinished") is True:
        return True
    for key in ("isCompleted", "completed", "finished", "isFinished"):
        if quest.get(key) is True:
            return True
    status_val = str(quest.get("status") or quest.get("state") or "").strip().lower()
    if status_val in {"completed", "finished", "ended", "done", "claimable", "reward"}:
        return True
    cur_xp = quest.get("xp")
    target_xp = quest.get("xpForReward")
    if isinstance(cur_xp, (int, float)) and isinstance(target_xp, (int, float)) and target_xp > 0:
        if cur_xp >= target_xp:
            return True
    progress = quest.get("progress")
    target = quest.get("target") or quest.get("goal") or quest.get("requiredPoints")
    if isinstance(progress, (int, float)) and isinstance(target, (int, float)) and target > 0:
        if progress >= target:
            return True
    return False


def is_entire_quest_finished(quest: Dict[str, Any]) -> bool:
    for key in (
        "questFinished",
        "allTiersFinished",
        "isQuestCompleted",
        "questCompleted",
        "allCompleted",
        "completedAllTiers",
    ):
        if quest.get(key) is True:
            return True
    status_val = str(quest.get("status") or quest.get("state") or "").strip().lower()
    if status_val in {"quest_completed", "all_completed", "finished_all", "completed_all"}:
        return True
    total_tiers = extract_total_quest_tiers(quest)
    tier_str = extract_quest_tier(quest)
    if total_tiers is not None and tier_str.isdigit() and is_quest_stage_finished(quest):
        if int(tier_str) >= total_tiers:
            return True
    return False


def is_stage_xp_farming_active(
    quest: Dict[str, Any], members_by_id: Dict[str, Dict[str, Any]]
) -> bool:
    status_val = str(quest.get("status") or quest.get("state") or "").strip().lower()
    if status_val in {"cooldown", "waiting", "break", "pending", "inactive", "not_started"}:
        return False

    cur_xp = quest.get("xp")
    if isinstance(cur_xp, (int, float)) and cur_xp > 0:
        return True

    progress = quest.get("progress")
    if isinstance(progress, (int, float)) and progress > 0:
        return True

    contributors = extract_quest_contributors_raw(quest, members_by_id)
    if any(pts > 0 for _, _, pts in contributors):
        return True

    if extract_quest_tier(quest) == "1" and status_val in {"active", "started", "in_progress", "open", ""}:
        return True

    return False


def extract_quest_contributors_raw(
    quest: Dict[str, Any],
    members_by_id: Dict[str, Dict[str, Any]],
) -> List[Tuple[str, str, int]]:
    raw_list = None
    for key in ("participants", "contributors", "members", "progressList", "scores"):
        if isinstance(quest.get(key), list):
            raw_list = quest[key]
            break

    results: List[Tuple[str, str, int]] = []
    if isinstance(raw_list, list):
        for idx, item in enumerate(raw_list):
            if not isinstance(item, dict):
                continue
            pid = extract_member_id(item)
            name = extract_member_name(item)
            if name == "Üye" and pid in members_by_id:
                name = extract_member_name(members_by_id[pid])
            pts = 0
            for k in ("xp", "points", "score", "contribution", "progress", "amount"):
                if isinstance(item.get(k), (int, float)):
                    pts = int(item[k])
                    break
            key_id = pid if pid else f"{name}#{idx}"
            results.append((key_id, name, pts))
    return results


def build_stage1_participants_lines(
    quest: Dict[str, Any], members: List[Dict[str, Any]]
) -> List[str]:
    members_by_id = {extract_member_id(m): m for m in members if extract_member_id(m)}
    raw_items = extract_quest_contributors_raw(quest, members_by_id)

    names: List[str] = []
    for _, name, _ in raw_items:
        if name and name != "Üye" and name not in names:
            names.append(name)

    if not names and members:
        for m in members:
            name = extract_member_name(m)
            if name and name != "Üye" and name not in names:
                names.append(name)

    return [f"- {n}" for n in names]


def snapshot_stage_baseline(
    state: Dict[str, Any], quest: Dict[str, Any], sig: str, members: List[Dict[str, Any]]
) -> None:
    stage_baselines = state.setdefault("stage_baseline_xp", {})
    if not isinstance(stage_baselines, dict):
        stage_baselines = {}
        state["stage_baseline_xp"] = stage_baselines
    members_by_id = {extract_member_id(m): m for m in members if extract_member_id(m)}
    raw_items = extract_quest_contributors_raw(quest, members_by_id)
    stage_baselines[sig] = {key_id: int(pts) for key_id, _, pts in raw_items}


def ensure_quest_baseline(
    state: Dict[str, Any], quest: Dict[str, Any], quest_id: str, members: List[Dict[str, Any]]
) -> None:
    if not quest_id:
        return
    quest_baselines = state.setdefault("quest_baseline_xp", {})
    if not isinstance(quest_baselines, dict):
        quest_baselines = {}
        state["quest_baseline_xp"] = quest_baselines
    if quest_id in quest_baselines and isinstance(quest_baselines[quest_id], dict):
        return
    members_by_id = {extract_member_id(m): m for m in members if extract_member_id(m)}
    raw_items = extract_quest_contributors_raw(quest, members_by_id)
    quest_baselines[quest_id] = {key_id: int(pts) for key_id, _, pts in raw_items}


def extract_stage_all_lines(
    state: Dict[str, Any], quest: Dict[str, Any], sig: str, members: List[Dict[str, Any]]
) -> List[str]:
    members_by_id = {extract_member_id(m): m for m in members if extract_member_id(m)}
    raw_items = extract_quest_contributors_raw(quest, members_by_id)
    stage_baselines = state.get("stage_baseline_xp", {})
    baseline_map = stage_baselines.get(sig, {}) if isinstance(stage_baselines, dict) else {}
    if not isinstance(baseline_map, dict):
        baseline_map = {}

    stage_gains: List[Tuple[str, int]] = []
    fallback_totals: List[Tuple[str, int]] = []
    for key_id, name, pts in raw_items:
        diff = max(0, int(pts) - int(baseline_map.get(key_id, 0)))
        if diff > 0:
            stage_gains.append((name, diff))
        if int(pts) > 0:
            fallback_totals.append((name, int(pts)))

    ranked = stage_gains if stage_gains else fallback_totals
    ranked.sort(key=lambda x: x[1], reverse=True)
    return [f"{idx}. {name} ({pts} XP)" for idx, (name, pts) in enumerate(ranked, start=1)]


def build_quest_all_lines(
    quest: Dict[str, Any],
    members: List[Dict[str, Any]],
    state: Optional[Dict[str, Any]] = None,
    quest_id: Optional[str] = None,
) -> List[str]:
    members_by_id = {extract_member_id(m): m for m in members if extract_member_id(m)}
    raw_items = extract_quest_contributors_raw(quest, members_by_id) if quest else []

    q_baselines = state.get("quest_baseline_xp", {}) if isinstance(state, dict) else {}
    q_base = q_baselines.get(quest_id, {}) if (quest_id and isinstance(q_baselines, dict)) else {}
    if not isinstance(q_base, dict):
        q_base = {}

    quest_gains: List[Tuple[str, int]] = []
    fallback_totals: List[Tuple[str, int]] = []
    for key_id, name, pts in raw_items:
        pts_int = int(pts)
        if q_base:
            diff = max(0, pts_int - int(q_base.get(key_id, 0)))
            if diff > 0:
                quest_gains.append((name, diff))
        if pts_int > 0:
            fallback_totals.append((name, pts_int))

    ranked = quest_gains if quest_gains else fallback_totals
    ranked.sort(key=lambda x: x[1], reverse=True)

    if not ranked and isinstance(state, dict):
        stage_baselines = state.get("stage_baseline_xp", {})
        if isinstance(stage_baselines, dict) and stage_baselines:
            prefix = f"{quest_id}:" if quest_id else ""
            matching_keys = [k for k in stage_baselines.keys() if not prefix or k.startswith(prefix)]
            target_keys = matching_keys if matching_keys else list(stage_baselines.keys())
            merged: Dict[str, int] = {}
            for k in target_keys:
                pmap = stage_baselines.get(k, {})
                if isinstance(pmap, dict):
                    for pid, pts in pmap.items():
                        if isinstance(pts, (int, float)) and int(pts) > merged.get(pid, 0):
                            merged[pid] = int(pts)
            fallback = [
                (extract_member_name(members_by_id.get(pid, {})), pts)
                for pid, pts in merged.items()
                if pts > 0
            ]
            fallback.sort(key=lambda x: x[1], reverse=True)
            ranked = fallback

    return [f"{idx}. {name} ({pts} XP)" for idx, (name, pts) in enumerate(ranked, start=1)]


def ensure_daily_targets(state: Dict[str, Any], now: datetime.datetime) -> None:
    today_str = now.strftime("%Y-%m-%d")
    if state.get("target_date") != today_str:
        m_hour = random.randint(8, 9)
        m_min = random.randint(0, 59)
        n_hour = random.randint(22, 23)
        n_min = random.randint(0, 59)
        state["target_date"] = today_str
        state["target_morning_time"] = f"{m_hour:02d}:{m_min:02d}"
        state["target_night_time"] = f"{n_hour:02d}:{n_min:02d}"
        log(
            f"Gunluk hedef saatler belirlendi: Sabah={state['target_morning_time']}, Gece={state['target_night_time']}"
        )


def check_new_members(state: Dict[str, Any], members: List[Dict[str, Any]], initialized: bool) -> None:
    current_ids = [pid for pid in (extract_member_id(m) for m in members) if pid]
    known_set = set(state.get("known_members", []))

    if not initialized:
        state["known_members"] = current_ids
        return

    new_members = [m for m in members if extract_member_id(m) and extract_member_id(m) not in known_set]
    for m in new_members:
        name = extract_member_name(m)
        send_clan_message(f"🎉 Hoş geldin {name}! Precious Coffee'ye katıldığın için mutluyuz.")

    state["known_members"] = list(dict.fromkeys(list(known_set) + current_ids))


def _send_all_quest_finished_message(
    state: Dict[str, Any],
    quest: Optional[Dict[str, Any]],
    quest_id: str,
    sig: str,
    members: List[Dict[str, Any]],
) -> None:
    state["last_finished_quest_id"] = quest_id
    if sig:
        state["last_completed_quest_signature"] = sig
    lines = build_quest_all_lines(quest or {}, members, state, quest_id)
    if lines:
        msg_all_done = (
            "🏆 Klan görevi bitti ve emeği geçen herkese teşekkürler! Görev boyunca XP kasanlar:\n"
            + "\n".join(lines)
        )
    else:
        msg_all_done = "🏆 Klan görevi bitti! Emeği geçen herkese teşekkürler."
    send_clan_message(msg_all_done)


def check_new_quest_stage(state: Dict[str, Any], members: List[Dict[str, Any]], initialized: bool) -> None:
    quest = get_active_quest()
    prev_active_quest_id = state.get("last_active_quest_id")
    prev_finished_quest = state.get("last_finished_quest_id")
    prev_sig = state.get("last_quest_signature")

    if not quest:
        log("[QUEST] Aktif gorev verisi donmedi (None).")
        fallback_qid = prev_active_quest_id or (
            prev_sig.split(":", 1)[0] if isinstance(prev_sig, str) and ":" in prev_sig else None
        )
        if initialized and fallback_qid and prev_finished_quest != fallback_qid:
            _send_all_quest_finished_message(state, None, fallback_qid, prev_sig or "", members)
        return

    sig = build_quest_signature(quest)
    if not sig.strip(":"):
        log(f"[QUEST] Imza bos olustu. Keys={list(quest.keys())}")
        return

    quest_id = extract_quest_id(quest) or sig
    finished_now = is_quest_stage_finished(quest)
    all_finished_now = is_entire_quest_finished(quest)
    members_by_id = {extract_member_id(m): m for m in members if extract_member_id(m)}
    xp_active_now = is_stage_xp_farming_active(quest, members_by_id)

    prev_completed = state.get("last_completed_quest_signature")
    prev_started = state.get("last_started_quest_signature") or state.get("last_quest_signature")
    prev_announced_stage = state.get("last_announced_stage_signature")

    stage_baselines = state.setdefault("stage_baseline_xp", {})
    if not isinstance(stage_baselines, dict):
        stage_baselines = {}
        state["stage_baseline_xp"] = stage_baselines

    log(
        f"[QUEST] init={initialized} | sig={sig} | qid={quest_id} | finished={finished_now} "
        f"| all_finished={all_finished_now} | xp_active={xp_active_now} | start_prev={prev_started} "
        f"| ann_prev={prev_announced_stage} | comp_prev={prev_completed} | fin_prev={prev_finished_quest}"
    )

    if not initialized:
        state["last_active_quest_id"] = quest_id
        state["last_started_quest_signature"] = sig
        state["last_quest_signature"] = sig
        if xp_active_now and not finished_now and not all_finished_now:
            state["last_announced_stage_signature"] = sig
        snapshot_stage_baseline(state, quest, sig, members)
        ensure_quest_baseline(state, quest, quest_id, members)
        if finished_now:
            state["last_completed_quest_signature"] = sig
        if all_finished_now:
            state["last_finished_quest_id"] = quest_id
        return

    is_newly_purchased_quest = bool(prev_active_quest_id and prev_active_quest_id != quest_id)

    if is_newly_purchased_quest:
        if prev_finished_quest != prev_active_quest_id:
            _send_all_quest_finished_message(state, None, prev_active_quest_id, prev_sig or "", members)
        state["last_completed_quest_signature"] = None
        state["last_started_quest_signature"] = None
        state["last_announced_stage_signature"] = None
        prev_completed = None
        prev_started = None
        prev_announced_stage = None

    state["last_active_quest_id"] = quest_id
    ensure_quest_baseline(state, quest, quest_id, members)

    stage = extract_quest_tier(quest)
    stage_part = f" (Aşama {stage})" if stage else ""

    if all_finished_now and prev_finished_quest != quest_id:
        _send_all_quest_finished_message(state, quest, quest_id, sig, members)
        return

    if finished_now and prev_completed != sig:
        baseline_sig = prev_started if (prev_started and prev_started in stage_baselines) else sig
        stage_lines = extract_stage_all_lines(state, quest, baseline_sig, members)

        state["last_completed_quest_signature"] = sig
        if sig not in stage_baselines:
            snapshot_stage_baseline(state, quest, sig, members)

        prev_stage = ""
        if isinstance(prev_started, str) and ":" in prev_started:
            parts = prev_started.split(":")
            if len(parts) >= 2 and parts[1].isdigit():
                prev_stage = parts[1]

        done_stage = stage
        if prev_started and prev_started != sig:
            if prev_stage:
                done_stage = prev_stage
            elif stage.isdigit() and int(stage) > 1:
                done_stage = str(int(stage) - 1)

        done_stage_part = f" (Aşama {done_stage})" if done_stage else ""

        if stage_lines:
            msg_done = (
                f"⚔️ Görev aşaması bitti!{done_stage_part} Bu aşamada XP kasanlar:\n"
                + "\n".join(stage_lines)
            )
        else:
            msg_done = f"⚔️ Görev aşaması bitti!{done_stage_part}"
        send_clan_message(msg_done)
        return

    if not finished_now and not all_finished_now and xp_active_now and prev_announced_stage != sig:
        state["last_started_quest_signature"] = sig
        state["last_quest_signature"] = sig
        state["last_announced_stage_signature"] = sig
        snapshot_stage_baseline(state, quest, sig, members)

        if stage == "1" and (is_newly_purchased_quest or prev_started is None):
            participant_lines = build_stage1_participants_lines(quest, members)
            if participant_lines:
                msg_start = (
                    f"🚀 Yeni görev aşaması başladı!{stage_part}\nKatılanlar:\n"
                    + "\n".join(participant_lines)
                )
            else:
                msg_start = f"🚀 Yeni görev aşaması başladı!{stage_part}"
            send_clan_message(msg_start)
        else:
            send_clan_message(f"🚀 Yeni görev aşaması başladı!{stage_part}")


def check_scheduled_greetings(state: Dict[str, Any], now: datetime.datetime) -> None:
    ensure_daily_targets(state, now)
    today_str = now.strftime("%Y-%m-%d")
    current_hhmm = now.strftime("%H:%M")

    target_morning = state.get("target_morning_time")
    if (
        now.hour in (8, 9)
        and isinstance(target_morning, str)
        and current_hhmm >= target_morning
        and state.get("last_morning_date") != today_str
    ):
        if send_clan_message(random.choice(GUNAYDIN_MESAJLARI)):
            state["last_morning_date"] = today_str

    target_night = state.get("target_night_time")
    if (
        now.hour in (22, 23)
        and isinstance(target_night, str)
        and current_hhmm >= target_night
        and state.get("last_night_date") != today_str
    ):
        if send_clan_message(random.choice(IYI_GECELER_MESAJLARI)):
            state["last_night_date"] = today_str


def check_sunday_20_top_xp(
    state: Dict[str, Any], members: List[Dict[str, Any]], now: datetime.datetime, initialized: bool
) -> None:
    current_xp_map = {extract_member_id(m): extract_member_xp(m) for m in members if extract_member_id(m)}
    name_map = {extract_member_id(m): extract_member_name(m) for m in members if extract_member_id(m)}

    baseline = state.get("weekly_baseline_xp")
    if not isinstance(baseline, dict) or not baseline:
        state["weekly_baseline_xp"] = current_xp_map
        return
    if not initialized:
        return

    week_key = now.strftime("%Y-W%W")
    if now.weekday() == 6 and now.hour >= 20 and state.get("last_weekly_xp_key") != week_key:
        gains = sorted(
            [
                (name_map.get(pid, "Üye"), max(0, cur_xp - int(baseline.get(pid, cur_xp))))
                for pid, cur_xp in current_xp_map.items()
            ],
            key=lambda x: x[1],
            reverse=True,
        )
        if gains:
            leader_name, leader_xp = gains[0]
            top10_lines = [f"{idx}. {n} ({x} XP)" for idx, (n, x) in enumerate(gains[:10], start=1)]
            msg = f"🏆 Haftalık XP 1.'si {leader_name} ({leader_xp} XP)!\n" + "\n".join(top10_lines)
            if send_clan_message(msg):
                state["last_weekly_xp_key"] = week_key
                state["weekly_baseline_xp"] = current_xp_map


def check_monthly_30_20_top_xp(
    state: Dict[str, Any], members: List[Dict[str, Any]], now: datetime.datetime, initialized: bool
) -> None:
    current_xp_map = {extract_member_id(m): extract_member_xp(m) for m in members if extract_member_id(m)}
    name_map = {extract_member_id(m): extract_member_name(m) for m in members if extract_member_id(m)}

    baseline = state.get("monthly_baseline_xp")
    if not isinstance(baseline, dict) or not baseline:
        state["monthly_baseline_xp"] = current_xp_map
        return
    if not initialized:
        return

    is_last_day_of_month = (now + datetime.timedelta(days=1)).day == 1
    month_key = now.strftime("%Y-%m")
    if is_last_day_of_month and now.hour >= 20 and state.get("last_monthly_xp_key") != month_key:
        gains = sorted(
            [
                (name_map.get(pid, "Üye"), max(0, cur_xp - int(baseline.get(pid, cur_xp))))
                for pid, cur_xp in current_xp_map.items()
            ],
            key=lambda x: x[1],
            reverse=True,
        )
        if gains:
            leader_name, leader_xp = gains[0]
            top10_lines = [f"{idx}. {n} ({x} XP)" for idx, (n, x) in enumerate(gains[:10], start=1)]
            msg = f"🏅 Aylık XP 1.'si {leader_name} ({leader_xp} XP)!\n" + "\n".join(top10_lines)
            if send_clan_message(msg):
                state["last_monthly_xp_key"] = month_key
                state["monthly_baseline_xp"] = current_xp_map


def run_once() -> None:
    if not API_KEY or not CLAN_ID:
        raise RuntimeError("WOLVESVILLE_API_KEY ve WOLVESVILLE_CLAN_ID ayarlanmis olmali.")

    now = datetime.datetime.now(TZ)
    state = load_state()
    initialized = bool(state.get("initialized", False))

    members = get_clan_members()
    check_new_members(state, members, initialized)
    check_new_quest_stage(state, members, initialized)
    check_scheduled_greetings(state, now)
    check_sunday_20_top_xp(state, members, now, initialized)
    check_monthly_30_20_top_xp(state, members, now, initialized)

    if not initialized:
        state["initialized"] = True
        log("Ilk kurulum durumu kaydedildi.")

    save_state(state)
    log("Dongu tamamlandi.")


if __name__ == "__main__":
    env_announcement = os.getenv("ANNOUNCEMENT_MESSAGE", "").strip()
    env_say = os.getenv("SAY_MESSAGE", "").strip()

    if len(sys.argv) > 1 and sys.argv[1] == "--announce":
        custom_ann = " ".join(sys.argv[2:]).strip()
        if custom_ann:
            send_clan_announcement(custom_ann)
        else:
            log('Kullanim: python bot.py --announce "Duyuru metni"')
    elif len(sys.argv) > 1 and sys.argv[1] == "--say":
        custom_msg = " ".join(sys.argv[2:]).strip()
        if custom_msg:
            send_clan_message(custom_msg)
        else:
            log('Kullanim: python bot.py --say "Mesaj metni"')
    elif env_announcement or env_say:
        if env_announcement:
            send_clan_announcement(env_announcement)
        if env_say:
            send_clan_message(env_say)
    else:
        run_once()
