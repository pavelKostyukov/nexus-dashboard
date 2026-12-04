#!/usr/bin/env python3
"""Импорт истории чатов (conversations.json) в компактные JSON для дашборда.

Что делает:
  1. Собирает и распаковывает 7z-тома (conversations.json.7z.001, .002, ...).
  2. Потоково читает conversations.json (300+ МБ не грузятся в память целиком).
  3. Раскладывает диалоги по сферам: finance, health, goals, other.
  4. Пишет маленькие JSON-файлы (дата, заголовок, ключевые факты) в data/life/.

Поддерживаются экспорты ChatGPT (поле "mapping") и Claude ("chat_messages").
Нужен только Python 3.9+. Для распаковки: утилита 7z / 7za / 7zz
(p7zip) или пакет py7zr (`pip install py7zr`).

Пример:
  python3 scripts/import_chats.py chat-export/conversations.json.7z.001
  python3 scripts/import_chats.py chat-export/conversations.json --since 2024-01-01
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Iterator

AREAS = ("finance", "health", "goals", "other")

# Корни слов (рус/англ). Совпадение ищется по началу слова, регистр не важен.
KEYWORDS: dict[str, list[str]] = {
    "finance": [
        "деньг", "финанс", "бюджет", "доход", "расход", "зарплат", "кредит",
        "ипотек", "долг", "инвест", "иис", "etf", "акци", "облигац", "дивиденд",
        "брокер", "вклад", "депозит", "налог", "ндфл", "вычет", "пенси", "капитал",
        "накоплен", "сбережен", "рубл", "руб", "доллар", "евро", "банк",
        "кэшбэк", "маржа", "выручк", "прибыл", "озон", "ozon", "wildberries",
        "недвижим", "квартир", "жк", "аренд", "цен", "стоимост", "оплат", "платеж", "платёж",
        "money", "budget", "income", "salary", "loan", "mortgage", "debt",
        "invest", "stock", "bond", "dividend", "tax", "savings", "portfolio",
        "revenue", "profit", "price", "rent",
    ],
    "health": [
        "здоров", "врач", "доктор", "болез", "болит", "боль", "симптом", "анализ",
        "давлен", "пульс", "сердц", "сон", "сна", "спать", "бессонн", "апноэ",
        "храп", "сипап", "cpap", "вес", "похуд", "диет", "питан", "калори",
        "белок", "витамин", "лекарств", "таблет", "препарат", "дозировк",
        "терапевт", "кардиолог", "невролог", "стоматолог", "зуб", "мрт", "узи",
        "кровь", "крови", "холестерин", "сахар", "диабет", "трениров", "спорт", "зал",
        "бег", "шаг", "стресс", "тревог", "депресс", "психолог", "больниц",
        "health", "doctor", "sleep", "apnea", "weight", "diet", "workout",
        "exercise", "symptom", "medication", "blood", "pressure",
    ],
    "goals": [
        "цель", "цели", "целе", "целям", "план", "мечт", "стратег", "приоритет", "привычк", "дисциплин",
        "мотивац", "продуктивн", "результат", "достиж", "прогресс", "дедлайн",
        "задач", "проект", "запуст", "бизнес", "стартап", "карьер", "навык",
        "обучен", "учеб", "книг", "канал", "youtube", "ютуб", "блог",
        "год", "квартал", "месяц", "недел", "roadmap", "okr", "kpi",
        "goal", "plan", "habit", "dream", "milestone", "deadline", "career",
        "launch", "strategy", "learn",
    ],
}

# Минимальный «вес», чтобы диалог не ушёл в other.
MIN_SCORE = 2

WORD_RE = re.compile(r"[0-9a-zа-яё]+", re.IGNORECASE)
SENT_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+|\n+")
NUMBER_RE = re.compile(r"\d")

# Маскирование персональных данных в фактах.
REDACT_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[номер]"),
    (re.compile(r"(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}"), "[телефон]"),
    (re.compile(r"\+\d[\d\s()-]{8,}\d"), "[телефон]"),
    (re.compile(r"\b(?:sk|pk|ghp|gho|xox[abp])[-_][A-Za-z0-9_-]{10,}"), "[ключ]"),
]


# --------------------------------------------------------------------------- #
# 1. Распаковка
# --------------------------------------------------------------------------- #

def find_volumes(first: Path) -> list[Path]:
    """Возвращает все тома по первому (.7z.001 -> .001, .002, ...)."""
    m = re.match(r"^(.*)\.(\d{3})$", first.name)
    if not m:
        return [first]
    base = m.group(1)
    vols = sorted(first.parent.glob(f"{glob_escape(base)}.[0-9][0-9][0-9]"))
    nums = [int(v.name[-3:]) for v in vols]
    expected = list(range(nums[0], nums[0] + len(nums))) if nums else []
    if nums != expected:
        missing = sorted(set(range(nums[0], nums[-1] + 1)) - set(nums))
        raise SystemExit(f"Не хватает томов: {', '.join(f'{n:03d}' for n in missing)}")
    return vols


def glob_escape(s: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", s)


def extract_archive(first: Path, workdir: Path) -> Path:
    """Распаковывает (многотомный) 7z и возвращает путь к conversations.json."""
    vols = find_volumes(first)
    print(f"Архив: {len(vols)} том(ов), {sum(v.stat().st_size for v in vols) / 1e6:.1f} МБ", file=sys.stderr)
    out = workdir / "extracted"
    out.mkdir(parents=True, exist_ok=True)

    seven = next((shutil.which(b) for b in ("7z", "7zz", "7za") if shutil.which(b)), None)
    if seven:
        # 7z сам находит соседние тома .002, .003 ...
        subprocess.run([seven, "x", "-y", f"-o{out}", str(vols[0])], check=True,
                       stdout=subprocess.DEVNULL)
    else:
        try:
            import py7zr  # type: ignore
        except ImportError:
            raise SystemExit("Нужен 7z (apt install p7zip-full / brew install p7zip) "
                             "или py7zr (pip install py7zr).")
        archive = vols[0]
        if len(vols) > 1:
            archive = workdir / "joined.7z"
            print("Склеиваю тома…", file=sys.stderr)
            with archive.open("wb") as dst:
                for v in vols:
                    with v.open("rb") as src:
                        shutil.copyfileobj(src, dst, 16 * 1024 * 1024)
        with py7zr.SevenZipFile(archive, "r") as z:
            z.extractall(path=out)
        if archive != vols[0]:
            archive.unlink()

    found = sorted(out.rglob("conversations.json")) or sorted(out.rglob("*.json"))
    if not found:
        raise SystemExit("В архиве нет conversations.json")
    return found[0]


# --------------------------------------------------------------------------- #
# 2. Потоковый парсер JSON-массива
# --------------------------------------------------------------------------- #

def iter_json_array(path: Path, chunk_size: int = 4 * 1024 * 1024) -> Iterator[dict]:
    """Отдаёт элементы верхнеуровневого массива по одному, не читая файл целиком."""
    dec = json.JSONDecoder()
    buf = ""
    pos = 0
    started = False
    eof = False
    with path.open("r", encoding="utf-8-sig") as f:
        while True:
            # пропускаем пробелы, '[' и ','
            while True:
                while pos < len(buf) and buf[pos] in " \t\r\n,":
                    pos += 1
                if pos < len(buf) and not started:
                    if buf[pos] != "[":
                        raise ValueError("Ожидался JSON-массив в начале файла")
                    started = True
                    pos += 1
                    continue
                break
            if pos < len(buf) and buf[pos] == "]":
                return
            if pos >= len(buf) or not started:
                if eof:
                    return
                chunk = f.read(chunk_size)
                buf, pos = buf[pos:] + chunk, 0
                eof = not chunk
                continue
            try:
                obj, end = dec.raw_decode(buf, pos)
            except json.JSONDecodeError:
                if eof:
                    raise
                chunk = f.read(chunk_size)
                buf, pos = buf[pos:] + chunk, 0
                eof = not chunk
                continue
            pos = end
            if pos > chunk_size:  # не держим в памяти уже разобранное
                buf, pos = buf[pos:], 0
            if isinstance(obj, dict):
                yield obj


# --------------------------------------------------------------------------- #
# 3. Нормализация форматов ChatGPT / Claude
# --------------------------------------------------------------------------- #

def to_iso(value) -> str | None:
    if value is None or value == "":
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value), tz=timezone.utc).date().isoformat()
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date().isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def _text_from_parts(parts) -> str:
    out = []
    for p in parts or []:
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict) and isinstance(p.get("text"), str):
            out.append(p["text"])
    return "\n".join(out)


def normalize(conv: dict) -> dict:
    """-> {id, title, created, updated, user: [str], n_messages}"""
    user_msgs: list[str] = []
    n = 0
    if isinstance(conv.get("mapping"), dict):  # ChatGPT
        nodes = [v.get("message") for v in conv["mapping"].values() if isinstance(v, dict)]
        nodes = [m for m in nodes if isinstance(m, dict)]
        nodes.sort(key=lambda m: m.get("create_time") or 0)
        for m in nodes:
            role = (m.get("author") or {}).get("role")
            content = m.get("content") or {}
            text = _text_from_parts(content.get("parts")) or content.get("text") or ""
            if role in ("user", "assistant") and text.strip():
                n += 1
                if role == "user":
                    user_msgs.append(text)
        return {
            "id": conv.get("id") or conv.get("conversation_id"),
            "title": conv.get("title") or "",
            "created": to_iso(conv.get("create_time")),
            "updated": to_iso(conv.get("update_time")),
            "user": user_msgs,
            "n_messages": n,
        }
    # Claude
    for m in conv.get("chat_messages") or []:
        if not isinstance(m, dict):
            continue
        text = m.get("text") or _text_from_parts(m.get("content"))
        if not text or not text.strip():
            continue
        n += 1
        if m.get("sender") in ("human", "user"):
            user_msgs.append(text)
    return {
        "id": conv.get("uuid") or conv.get("id"),
        "title": conv.get("name") or conv.get("title") or "",
        "created": to_iso(conv.get("created_at")),
        "updated": to_iso(conv.get("updated_at")),
        "user": user_msgs,
        "n_messages": n,
    }


# --------------------------------------------------------------------------- #
# 4. Классификация и извлечение фактов
# --------------------------------------------------------------------------- #

def _build_matchers() -> dict[str, tuple[str, ...]]:
    return {a: tuple(k.lower() for k in kws) for a, kws in KEYWORDS.items()}


MATCHERS = _build_matchers()


@lru_cache(maxsize=200_000)
def area_of_word(w: str) -> tuple[tuple[str, str], ...]:
    """Для слова -> ((сфера, корень), ...). Кешируется: словарь чатов невелик."""
    found = []
    for area, stems in MATCHERS.items():
        for s in stems:
            # короткие корни (<=3) — только целым словом, иначе много ложных совпадений
            if (len(s) <= 3 and w == s) or (len(s) > 3 and w.startswith(s)):
                found.append((area, s))
                break
    return tuple(found)


def match_words(text: str) -> dict[str, Counter]:
    hits: dict[str, Counter] = {a: Counter() for a in MATCHERS}
    for w in WORD_RE.findall(text.lower()):
        for area, s in area_of_word(w):
            hits[area][s] += 1
    return hits


def classify(title: str, user_text: str) -> tuple[str, dict[str, int], dict[str, Counter]]:
    hits_title = match_words(title)
    hits_body = match_words(user_text)
    scores = {a: 3 * sum(hits_title[a].values()) + sum(hits_body[a].values()) for a in MATCHERS}
    best = max(scores, key=scores.get)
    area = best if scores[best] >= MIN_SCORE else "other"
    merged = {a: hits_title[a] + hits_body[a] for a in MATCHERS}
    return area, scores, merged


def redact(s: str) -> str:
    for rx, repl in REDACT_PATTERNS:
        s = rx.sub(repl, s)
    return s


def extract_facts(user_msgs: list[str], area: str, max_facts: int, max_len: int) -> list[str]:
    scored: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    order = 0
    for msg in user_msgs:
        if "```" in msg:  # код не является «фактом»
            msg = re.sub(r"```.*?```", " ", msg, flags=re.S)
        for sent in SENT_SPLIT_RE.split(msg):
            sent = " ".join(sent.split())
            if len(sent) < 15:
                continue
            words = WORD_RE.findall(sent.lower())
            kw = sum(1 for w in words for a, _ in area_of_word(w) if a == area)
            has_num = bool(NUMBER_RE.search(sent))
            score = 2 * kw + (1 if has_num else 0)
            if area == "other":
                score = 1 + (1 if has_num else 0)
            if score < 1:
                continue
            key = sent.lower()[:80]
            if key in seen:
                continue
            seen.add(key)
            if len(sent) > max_len:
                sent = sent[: max_len - 1].rstrip() + "…"
            scored.append((score, order, redact(sent)))
            order += 1
    scored.sort(key=lambda t: (-t[0], t[1]))
    top = sorted(scored[:max_facts], key=lambda t: t[1])  # в хронологическом порядке
    return [t[2] for t in top]


# --------------------------------------------------------------------------- #
# 5. Main
# --------------------------------------------------------------------------- #

def run(src: Path, out_dir: Path, since: str | None, max_facts: int, max_len: int,
        max_items: int, include_other_facts: bool) -> dict:
    items: dict[str, list[dict]] = defaultdict(list)
    by_month: dict[str, Counter] = defaultdict(Counter)
    total = 0
    for conv in iter_json_array(src):
        c = normalize(conv)
        date = c["created"] or c["updated"]
        if since and date and date < since:
            continue
        total += 1
        user_text = "\n".join(c["user"])
        area, scores, hits = classify(c["title"], user_text)
        if area == "other" and not include_other_facts:
            facts = []
        else:
            facts = extract_facts(c["user"], area, max_facts, max_len)
        tags = [s for s, _ in hits[area].most_common(5)] if area != "other" else []
        items[area].append({
            "id": c["id"],
            "date": date,
            "updated": c["updated"],
            "title": redact(c["title"])[:max_len],
            "messages": c["n_messages"],
            "score": scores.get(area, 0),
            "tags": tags,
            "facts": facts,
        })
        if date:
            by_month[date[:7]][area] += 1
        if total % 500 == 0:
            print(f"  …{total} диалогов", file=sys.stderr)

    out_dir.mkdir(parents=True, exist_ok=True)
    generated = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    index = {"generated_at": generated, "total": total, "areas": {}, "by_month": {}}
    for area in AREAS:
        rows = sorted(items.get(area, []), key=lambda r: r["date"] or "", reverse=True)
        truncated = len(rows) > max_items > 0
        if truncated:
            rows = rows[:max_items]
        payload = {"area": area, "generated_at": generated, "count": len(rows),
                   "truncated": truncated, "items": rows}
        path = out_dir / f"{area}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        index["areas"][area] = {"file": path.name, "count": len(items.get(area, [])),
                                "bytes": path.stat().st_size}
    index["by_month"] = {m: dict(by_month[m]) for m in sorted(by_month)}
    (out_dir / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    return index


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", type=Path,
                    help="conversations.json, .7z или первый том .7z.001")
    ap.add_argument("--out", type=Path, default=Path("data/life"),
                    help="куда писать JSON (по умолчанию data/life)")
    ap.add_argument("--since", help="брать диалоги начиная с даты YYYY-MM-DD")
    ap.add_argument("--max-facts", type=int, default=3, help="фактов на диалог (3)")
    ap.add_argument("--max-len", type=int, default=160, help="макс. длина факта в символах (160)")
    ap.add_argument("--max-items", type=int, default=0,
                    help="макс. диалогов на сферу, 0 = без лимита")
    ap.add_argument("--other-facts", action="store_true",
                    help="извлекать факты и для сферы other (по умолчанию только заголовки)")
    ap.add_argument("--keep-extracted", action="store_true",
                    help="не удалять распакованный conversations.json (кладётся рядом с архивом)")
    args = ap.parse_args(argv)

    src = args.input
    if not src.exists():
        raise SystemExit(f"Файл не найден: {src}")

    tmp = None
    try:
        if src.suffix == ".json":
            json_path = src
        else:
            if args.keep_extracted:
                work = src.parent
            else:
                tmp = tempfile.TemporaryDirectory(prefix="chat-import-")
                work = Path(tmp.name)
            json_path = extract_archive(src, work)
        print(f"Читаю {json_path} ({json_path.stat().st_size / 1e6:.1f} МБ)…", file=sys.stderr)
        index = run(json_path, args.out, args.since, args.max_facts, args.max_len,
                    args.max_items, args.other_facts)
    finally:
        if tmp:
            tmp.cleanup()

    print(f"Готово: {index['total']} диалогов -> {args.out}/", file=sys.stderr)
    for area, meta in index["areas"].items():
        print(f"  {area:8} {meta['count']:6} диалогов  {meta['bytes'] / 1024:8.1f} КБ", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
