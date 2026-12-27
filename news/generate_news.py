#!/usr/bin/env python3
"""Veljo Radio - automatske vijesti (zamjena za news/generate_news.py).

Sta je ispravljeno u odnosu na staru verziju:
  * datum je u ispravnom padezu ("dvadeset sedmog decembra dvije hiljade
    dvadeset seste godine", a ne "prvi januar ... godine");
  * najava je uvijek "Slusate vijesti na Veljo radiju.", odjava
    "To su bile vijesti na Veljo radiju.";
  * svaka recenica se sintetise ZASEBNO (jedan edge-tts poziv po recenici),
    svaki isjecak se provjeri (trajanje + glasnoca) i po potrebi ponovi;
  * dijelovi se spajaju najprostijim concat putem, bez audio filtera;
  * tih ili prekratak fajl se NE moze objaviti - stari news.mp3 ostaje.
"""
import html
import os
import re
import subprocess
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

FEEDS = [
    ("Република Српска — РТРС", "https://www.rtrs.tv/vijesti/rss.php"),
    ("Србија — РТС", "https://www.rts.rs/vesti/rss.html"),
]
VOICE = os.environ.get("NEWS_VOICE", "sr-RS-NicholasNeural")
OUT = Path("news/news.mp3")
MAX_PER_FEED = 4

INTRO = "Slušate vijesti na Veljo radiju."
OUTRO = "To su bile vijesti na Veljo radiju."
PAUSE_SECONDS = 0.45
MIN_MAX_VOLUME_DB = -20.0


def clean(value):
    value = html.unescape(value or "")
    value = re.sub(r"<!\[CDATA\[|\]\]>", "", value)
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"&[a-zA-Z#0-9]+;", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def tag_text(node, names):
    for name in names:
        found = node.find(name)
        if found is not None and found.text:
            return clean(found.text)
    return ""


def read_feed(label, url):
    request = urllib.request.Request(url, headers={"User-Agent": "VeljoRadioNews/2.0"})
    with urllib.request.urlopen(request, timeout=25) as response:
        root = ET.fromstring(response.read())
    items = root.findall(".//item")
    if not items:
        items = root.findall(".//{*}entry")
    stories = []
    for item in items:
        title = tag_text(item, ["title", "{*}title"])
        summary = tag_text(item, ["description", "summary", "{*}summary", "{*}description"])
        if title:
            stories.append((title, summary))
        if len(stories) >= MAX_PER_FEED:
            break
    if not stories:
        raise RuntimeError(f"Nema vijesti u izvoru: {label}")
    return label, stories


WEEKDAYS = ["ponedjeljak", "utorak", "srijedu", "četvrtak", "petak", "subotu", "nedjelju"]
ORDINALS = {
    1: "prvog", 2: "drugog", 3: "trećeg", 4: "četvrtog", 5: "petog",
    6: "šestog", 7: "sedmog", 8: "osmog", 9: "devetog", 10: "desetog",
    11: "jedanaestog", 12: "dvanaestog", 13: "trinaestog", 14: "četrnaestog",
    15: "petnaestog", 16: "šesnaestog", 17: "sedamnaestog", 18: "osamnaestog",
    19: "devetnaestog", 20: "dvadesetog", 21: "dvadeset prvog",
    22: "dvadeset drugog", 23: "dvadeset trećeg", 24: "dvadeset četvrtog",
    25: "dvadeset petog", 26: "dvadeset šestog", 27: "dvadeset sedmog",
    28: "dvadeset osmog", 29: "dvadeset devetog", 30: "tridesetog",
    31: "trideset prvog",
}
MONTHS = ["januara", "februara", "marta", "aprila", "maja", "juna",
          "jula", "avgusta", "septembra", "oktobra", "novembra", "decembra"]
YEAR_WORDS = {
    2024: "dvije hiljade dvadeset četvrte",
    2025: "dvije hiljade dvadeset pete",
    2026: "dvije hiljade dvadeset šeste",
    2027: "dvije hiljade dvadeset sedme",
    2028: "dvije hiljade dvadeset osme",
    2029: "dvije hiljade dvadeset devete",
    2030: "dvije hiljade tridesete",
}


def serbian_news_date():
    now = datetime.now(ZoneInfo("Europe/Belgrade"))
    year = YEAR_WORDS.get(now.year, str(now.year))
    return (
        f"Danas je {WEEKDAYS[now.weekday()]}, "
        f"{ORDINALS[now.day]} {MONTHS[now.month - 1]} {year} godine."
    )


def run_ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def duration_of(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(result.stdout.strip())


def max_volume_db(path):
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
         "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    match = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", result.stderr)
    return float(match.group(1)) if match else -99.0


def sentence(text):
    text = text.strip()
    if text and not text.endswith((".", "!", "?")):
        text += "."
    return text


def build_items(sections, errors):
    items = [INTRO, serbian_news_date()]
    for label, stories in sections:
        items.append(sentence(label))
        for title, summary in stories:
            items.append(sentence(title))
            if summary and summary.casefold() != title.casefold():
                items.append(sentence(summary[:550].strip()))
    if errors:
        items.append("Napomena: jedan izvor vijesti trenutno nije dostupan.")
    items.append(OUTRO)
    return [item for item in items if item]


def make_part(text, index, workdir):
    mp3 = workdir / f"part-{index:03d}.mp3"
    wav = workdir / f"part-{index:03d}.wav"
    minimum = max(0.5, 0.012 * len(text))
    last_error = "nepoznato"
    for attempt in range(1, 4):
        try:
            mp3.unlink(missing_ok=True)
            subprocess.run(
                ["edge-tts", "--voice", VOICE, "--text", text,
                 "--write-media", str(mp3)],
                check=True, capture_output=True, text=True,
            )
            if not mp3.exists() or mp3.stat().st_size <= 1200:
                last_error = "prazan snimak"
            elif duration_of(mp3) < minimum:
                last_error = f"prekratak ({duration_of(mp3):.2f}s)"
            else:
                volume = max_volume_db(mp3)
                if volume < MIN_MAX_VOLUME_DB:
                    last_error = f"tih ({volume} dB)"
                else:
                    run_ffmpeg(["-i", str(mp3), "-ar", "48000", "-ac", "1",
                                "-c:a", "pcm_s16le", str(wav)])
                    return wav
            print(f"dio {index}, pokusaj {attempt}: {last_error}")
        except Exception as exc:
            last_error = str(exc)
            print(f"dio {index}, pokusaj {attempt}: {last_error}")
        time.sleep(2 * attempt)
    raise RuntimeError(f"TTS ne moze napraviti dio {index} ({last_error}): {text[:60]}")


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    sections = []
    errors = []
    for label, url in FEEDS:
        try:
            sections.append(read_feed(label, url))
        except Exception as exc:
            errors.append(f"{label}: {exc}")
    if not sections:
        raise RuntimeError("Nijedan izvor vijesti nije dostupan: " + "; ".join(errors))

    items = build_items(sections, errors)
    print(f"Broj dijelova za sintezu: {len(items)}")

    with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
        workdir = Path(tmp)

        silence = workdir / "pauza.wav"
        run_ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
                    "-t", str(PAUSE_SECONDS), "-c:a", "pcm_s16le", str(silence)])

        parts = []
        for index, text in enumerate(items):
            parts.append(make_part(text, index, workdir))
            print(f"OK dio {index}: {text[:70]}")

        lista = workdir / "lista.txt"
        lines = []
        for wav in parts:
            lines.append(f"file '{wav.name}'")
            lines.append(f"file '{silence.name}'")
        lines.pop()
        lista.write_text("\n".join(lines) + "\n", encoding="utf-8")

        final = workdir / "news-final.mp3"
        run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lista),
                    "-ar", "48000", "-ac", "1",
                    "-codec:a", "libmp3lame", "-b:a", "128k", str(final)])

        duration = duration_of(final)
        volume = max_volume_db(final)
        print(f"trajanje: {duration:.1f}s, max_volume: {volume} dB")
        if duration < 15:
            raise RuntimeError("Zavrsni MP3 je sumnjivo kratak; stari fajl ostaje.")
        if volume < MIN_MAX_VOLUME_DB:
            raise RuntimeError("Zavrsni MP3 je tih; stari fajl ostaje.")

        temp_copy = OUT.with_suffix(".new.mp3")
        temp_copy.write_bytes(final.read_bytes())
        temp_copy.replace(OUT)

    print(f"Uspjesno napravljene vijesti: {OUT} ({OUT.stat().st_size} bajtova)")


if __name__ == "__main__":
    main()
