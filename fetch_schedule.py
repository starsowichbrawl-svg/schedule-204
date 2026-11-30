"""Загружает расписание группы 204/1 с API университета и обновляет data/*.

Можно запускать вручную:  python fetch_schedule.py
Или автоматически на GitHub Actions каждые 15 минут (см. .github/workflows/update.yml).
"""

import datetime
import json
import pathlib
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
OUT_JSON = ROOT / "data" / "schedule.json"
OUT_JS = ROOT / "data" / "schedule.js"


def base36(number: int) -> str:
    chars = "0123456789abcdefghijklmnopqrstuvwxyz"
    if number == 0:
        return "0"
    result = ""
    while number:
        number, remainder = divmod(number, 36)
        result = chars[remainder] + result
    return result


def academic_range() -> tuple[str, str]:
    today = datetime.date.today()
    if today.month >= 8:
        start = datetime.date(today.year, 8, 1)
        end = datetime.date(today.year + 1, 7, 31)
    else:
        start = datetime.date(today.year - 1, 8, 1)
        end = datetime.date(today.year, 7, 31)
    return start.isoformat(), end.isoformat()


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        sys.exit("Нет файла config.json")
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        sys.exit(f"Не удалось прочитать config.json: {exc}")


def build_url(config: dict) -> tuple[str, str]:
    api_url = str(config.get("apiUrl") or "").strip()
    if not api_url:
        sys.exit("В config.json не указан apiUrl")
    id_group = config.get("idGroup")
    if not id_group:
        sys.exit("В config.json не указан idGroup")

    start = str(config.get("startDate") or "auto")
    end = str(config.get("endDate") or "auto")
    if start == "auto" or end == "auto":
        auto_start, auto_end = academic_range()
        start = auto_start if start == "auto" else start
        end = auto_end if end == "auto" else end

    parsed = urllib.parse.urlsplit(api_url)
    query = urllib.parse.parse_qs(parsed.query)
    query["startDate"] = [start]
    query["endDate"] = [end]
    query["idGroup"] = [str(id_group)]
    url = urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(query, doseq=True), parsed.fragment)
    )
    return url, str(config.get("requestOrigin") or "").strip().rstrip("/")


def make_headers(config: dict, request_origin: str) -> dict:
    now_ms = int(time.time() * 1000)
    headers = {
        "Accept": "application/json",
        "Accept-Language": "ru,en;q=0.9",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "X-Request-Origin": request_origin,
        "X-Timestamp": str(now_ms),
        "X-Request-Id": f"{base36(now_ms)}-{base36(secrets.randbelow(36 ** 8))}",
        "Origin": request_origin,
        "Referer": request_origin + "/",
    }
    extra = config.get("headers")
    if isinstance(extra, dict):
        headers.update({str(k): str(v) for k, v in extra.items()})
    return headers


def fetch_json(url: str, headers: dict):
    last_error = None
    for attempt in range(1, 4):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=60) as response:
                raw = response.read()
            return json.loads(raw.decode("utf-8-sig"))
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            last_error = f"HTTP {exc.code}: {exc.reason}. {body}".strip()
        except Exception as exc:
            last_error = str(exc)
        print(f"Попытка {attempt} не удалась: {last_error}")
        if attempt < 3:
            time.sleep(5)
    sys.exit(f"Не удалось получить расписание: {last_error}")


def sort_lessons(lessons: list) -> list:
    def key(item):
        return (
            str(item.get("dateIn") or ""),
            int(item.get("dayNumber") or 0),
            int(item.get("lessonNumber") or 0),
            str(item.get("timeIn") or ""),
            str(item.get("idSchedule") or ""),
        )

    return sorted(lessons, key=key)


def extract_lessons(data, expected_group) -> list:
    if isinstance(data, dict):
        for key in ("lessons", "data", "result", "items"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list) or not data:
        sys.exit("Ответ API пустой или не похож на список пар — файлы не тронуты")
    if not all(isinstance(item, dict) and item.get("idSchedule") is not None for item in data):
        sys.exit("В ответе API нет idSchedule — файлы не тронуты")
    if not all(item.get("dateIn") and item.get("dateOut") for item in data):
        sys.exit("В ответе API нет дат занятий — файлы не тронуты")

    wrong_group = [item.get("idGroup") for item in data if str(item.get("idGroup")) != str(expected_group)]
    if wrong_group:
        sys.exit(
            f"API вернул чужую группу (idGroup={wrong_group[0]}) — файлы не тронуты"
        )
    return data


def main() -> int:
    config = load_config()
    url, request_origin = build_url(config)
    headers = make_headers(config, request_origin)

    print(f"Запрос: {url}")
    lessons = sort_lessons(extract_lessons(fetch_json(url, headers), config.get("idGroup")))

    old_lessons = []
    if OUT_JSON.exists():
        try:
            old_lessons = sort_lessons(
                json.loads(OUT_JSON.read_text(encoding="utf-8-sig")).get("lessons", [])
            )
        except Exception:
            old_lessons = []

    if old_lessons == lessons:
        print(f"Без изменений: {len(lessons)} пар")
        return 0

    # Защита от неполного ответа API: не затираем нормальное расписание парой занятий.
    if old_lessons and len(lessons) < max(5, int(len(old_lessons) * 0.4)):
        sys.exit(
            f"API вернул подозрительно мало пар ({len(lessons)} вместо {len(old_lessons)}) — "
            "файлы не тронуты"
        )

    updated = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    payload = {"updated": updated, "lessons": lessons}
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(text, encoding="utf-8")
    OUT_JS.write_text("window.SCHEDULE_BASELINE = " + text + ";\n", encoding="utf-8")

    dates_in = sorted(item.get("dateIn", "") for item in lessons)
    dates_out = sorted(item.get("dateOut", "") for item in lessons)
    print(f"Сохранено пар: {len(lessons)}")
    print(f"Период: {dates_in[0]} — {dates_out[-1]}")
    print(f"Обновлено: {updated}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
