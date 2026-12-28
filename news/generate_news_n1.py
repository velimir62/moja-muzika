
#!/usr/bin/env python3
"""Veljo Radio - N1 hourly news, only new headlines."""

import html
import json
import re
import subprocess
import sys
import tempfile
import time
import hashlib
import xml.etree.ElementTree as ET

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

FEED_URL = "https://rs.n1info.com/feed/"

OUT = Path("news/news.mp3")
INTRO_FILE = Path("news/intro.mp3")
OUTRO_FILE = Path("news/outro.mp3")
STATE_FILE = Path("news/n1_seen.json")

MAX_HEADLINES = 8
MAX_HISTORY = 1000
PAUSE_SECONDS = 0.45

INTRO = "Slušate vijesti na Veljo radiju."
OUTRO = "To su bile vijesti na Veljo radiju. Izvor: N1 Info."


# Cyrillic to Latin
CYR_TO_LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d",
    "ђ": "đ", "е": "e", "ж": "ž", "з": "z", "и": "i",
    "ј": "j", "к": "k", "л": "l", "љ": "lj", "м": "m",
    "н": "n", "њ": "nj", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "ћ": "ć", "у": "u", "ф": "f",
    "х": "h", "ц": "c", "ч": "č", "џ": "dž", "ш": "š",
}


def cyr_to_lat(text):
    result = []
    for ch in text:
        value = CYR_TO_LAT.get(ch.lower())
        if value:
            result.append(value.capitalize() if ch.isupper() else value)
        else:
            result.append(ch)
    return "".join(result)


def clean_text(text):
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = cyr_to_lat(text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)

    if text and not text.endswith((".", "!", "?")):
        text += "."

    return text


# Read RSS
def fetch_feed():
    import urllib.request

    request = urllib.request.Request(
        FEED_URL,
        headers={"User-Agent": "VeljoRadioNews/7.0"},
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def extract_news(raw):
    root = ET.fromstring(raw)

    entries = root.findall(".//item")
    if not entries:
        entries = root.findall(".//{*}entry")

    result = []

    for entry in entries:
        title_node = entry.find("title")
        if title_node is None:
            title_node = entry.find("{*}title")

        if title_node is None:
            continue

        title = "".join(title_node.itertext()).strip()
        if not title:
            continue

        guid = entry.findtext("guid") or entry.findtext("{*}id")

        if not guid:
            link_node = entry.find("link")
            if link_node is None:
                link_node = entry.find("{*}link")

            if link_node is not None:
                guid = link_node.get("href") or link_node.text

        # Stable fallback if RSS has no ID or link
        identity = guid.strip() if guid else hashlib.sha256(
            title.encode("utf-8")
        ).hexdigest()

        result.append({
            "id": identity,
            "title": title,
        })

    if not result:
        raise RuntimeError("N1 RSS ne sadrži nijedan naslov.")

    return result


# Remember already broadcast headlines
def load_seen():
    if not STATE_FILE.exists():
        return []

    data = json.loads(STATE_FILE.read_text(encoding="utf-8"))

    if not isinstance(data, list):
        raise RuntimeError("Neispravan n1_seen.json fajl.")

    return data


def save_seen(seen):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)

    temp = STATE_FILE.with_suffix(".tmp")
    temp.write_text(
        json.dumps(seen[-MAX_HISTORY:], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temp.replace(STATE_FILE)


def get_new_headlines():
    entries = extract_news(fetch_feed())
    seen = load_seen()
    seen_set = set(seen)

    new_entries = [
        entry for entry in entries
        if entry["id"] not in seen_set
    ]

    # RSS is newest first. Keep at most 8 new headlines.
    selected = new_entries[:MAX_HEADLINES]

    return selected, seen


# Date and time
WEEKDAYS = [
    "ponedjeljak", "utorak", "srijedu", "četvrtak",
    "petak", "subotu", "nedjelju",
]

MONTHS = [
    "januara", "februara", "marta", "aprila",
    "maja", "juna", "jula", "avgusta",
    "septembra", "oktobra", "novembra", "decembra",
]


def broadcast_date():
    now = datetime.now(ZoneInfo("Europe/Belgrade"))

    date = (
        f"Danas je {WEEKDAYS[now.weekday()]}, "
        f"{now.day}. {MONTHS[now.month - 1]} "
        f"{now.year}."
    )

    return date


# Audio
def run_ffmpeg(args):
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error",
         "-y", *args],
        check=True,
    )


def duration(path):
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "csv=p=0", str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(result.stdout.strip())


def synthesize(text, output):
    from gtts import gTTS

    last_error = None

    for attempt in range(3):
        try:
            try:
                speech = gTTS(text=text, lang="sr", slow=False)
                speech.save(str(output))
            except Exception:
                speech = gTTS(text=text, lang="hr", slow=False)
                speech.save(str(output))

            if output.exists() and output.stat().st_size > 1200:
                return

            raise RuntimeError("TTS je napravio prazan snimak.")

        except Exception as exc:
            last_error = exc
            print(f"TTS pokušaj {attempt + 1}: {exc}")
            time.sleep(2 * (attempt + 1))

    raise RuntimeError(f"TTS nije uspio: {last_error}")


def to_wav(source, target):
    run_ffmpeg([
        "-i", str(source),
        "-ar", "48000",
        "-ac", "1",
        "-c:a", "pcm_s16le",
        str(target),
    ])


def create_bulletin(headlines):
    OUT.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=OUT.parent) as temp:
        work = Path(temp)
        parts = []

        intro = work / "intro.wav"

        if INTRO_FILE.exists():
            to_wav(INTRO_FILE, intro)
        else:
            synthesize(INTRO, work / "intro.mp3")
            to_wav(work / "intro.mp3", intro)

        parts.append(intro)

        texts = [
            broadcast_date(),
            "Vijesti sa portala N1 Info.",
        ]

        texts.extend(clean_text(item["title"]) for item in headlines)

        texts.append(
            "To su bile vijesti na Veljo radiju. Izvor: N1 Info."
        )

        for index, text in enumerate(texts):
            mp3 = work / f"part-{index:03d}.mp3"
            wav = work / f"part-{index:03d}.wav"

            synthesize(text, mp3)
            to_wav(mp3, wav)
            parts.append(wav)

            print(f"OK: {text}")

        outro = work / "outro.wav"

        if OUTRO_FILE.exists():
            to_wav(OUTRO_FILE, outro)
        else:
            synthesize(OUTRO, work / "outro.mp3")
            to_wav(work / "outro.mp3", outro)

        parts.append(outro)

        silence = work / "silence.wav"

        run_ffmpeg([
            "-f", "lavfi",
            "-i", "anullsrc=r=48000:cl=mono",
            "-t", str(PAUSE_SECONDS),
            "-c:a", "pcm_s16le",
            str(silence),
        ])

        lines = []

        for part in parts:
            lines.append(f"file '{part.name}'")
            lines.append("file 'silence.wav'")

        lines.pop()

        playlist = work / "playlist.txt"
        playlist.write_text("\n".join(lines) + "\n", encoding="utf-8")

        final = work / "final.mp3"

        run_ffmpeg([
            "-f", "concat",
            "-safe", "0",
            "-i", str(playlist),
            "-ar", "48000",
            "-ac", "1",
            "-codec:a", "libmp3lame",
            "-b:a", "128k",
            str(final),
        ])

        if duration(final) < 15:
            raise RuntimeError("Završni MP3 je prekratak.")

        # Replace old bulletin only after successful generation
        temporary_output = OUT.with_suffix(".new.mp3")
        temporary_output.write_bytes(final.read_bytes())
        temporary_output.replace(OUT)

    print(f"Uspješno napravljeno: {OUT}")


def main():
    print("Veljo Radio - N1 News")
    print("Provjeravam nove vijesti...")

    headlines, seen = get_new_headlines()

    if not headlines:
        print("Nema novih N1 vijesti. Postojeći MP3 ostaje nepromijenjen.")
        return

    print(f"Pronađeno novih naslova: {len(headlines)}")

    # Generate audio first. Never mark stories as broadcast before success.
    create_bulletin(headlines)

    updated_seen = seen + [item["id"] for item in headlines]
    save_seen(updated_seen)

    print("Emitovani naslovi sačuvani.")
    print("Veljo Radio - završeno!")


if __name__ == "__main__":
    main()
