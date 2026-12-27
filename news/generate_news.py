#!/usr/bin/env python3
"""Veljo Radio - automatske vijesti.

NAJAVA I ODJAVA:
  1) Ako postoje news/intro.mp3 i news/outro.mp3 (snimak vlasnika radija),
     koriste se oni kakvi jesu - TTS ih nikad ne dira. 100% pouzdano.
  2) Ako ne postoje, sintetisu se preko gTTS (lang=hr).
VIJESTI: naslovi i sazetci iz RTS-a i RTRS-a, kao i do sada (radili su ispravno).
"""
import html
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

FEEDS = [
    ("Republike Srpske", "https://www.rtrs.tv/vijesti/rss.php"),
    ("Srbije", "https://www.rts.rs/vesti/rss.html"),
]
OUT = Path("news/news.mp3")
INTRO_FILE = Path("news/intro.mp3")
OUTRO_FILE = Path("news/outro.mp3")
MAX_PER_FEED = 4

INTRO = "Slušate vijesti na Veljo radiju."
OUTRO = "To su bile vijesti na Veljo radiju."
PAUSE_SECONDS = 0.45
MIN_MAX_VOLUME_DB = -20.0


def ensure_gtts():
    try:
        import gtts  # noqa: F401
    except ImportError:
        print("gtts nije instaliran - instaliram sam...")
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "gtts"],
            check=True,
        )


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


def unique_story(title, summary):
    if not summary:
        return sentence(title)
    summary = summary.strip()
    if summary.casefold() == title.casefold():
        return sentence(title)
    if summary.casefold().startswith(title.casefold()):
        rest = summary[len(title):].strip(" .,:;-")
        if len(rest) < 20:
            return sentence(title)
    return sentence(title) + " " + sentence(summary[:550])


def build_items(sections, errors):
    """Vijesti koje se sintetisu (bez najave i odjave - one su posebno)."""
    items = []
    for label, stories in sections:
        items.append(f"Vijesti iz {label}.")
        for title, summary in stories:
            items.append(unique_story(title, summary))
        items.append(serbian_news_date() if not items else "")
    # datum ide samo jednom, odmah nakon najave - vratimo ga na pocetak:
    return [item for item in items if item]


GTTS_CODE = "import sys; from gtts import gTTS; gTTS(text=sys.argv[1], lang='hr', slow=False).save(sys.argv[2])"


def synth_to_wav(text, wav, minimum_hint_len):
    """gTTS -> provjera -> WAV 48 kHz mono."""
    mp3 = wav.with_suffix(".tts.mp3")
    minimum = max(0.5, 0.012 * minimum_hint_len)
    last_error = "nepoznato"
    for attempt in range(1, 4):
        try:
            mp3.unlink(missing_ok=True)
            subprocess.run(
                [sys.executable, "-c", GTTS_CODE, text, str(mp3)],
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
                    return
            print(f"  pokusaj {attempt}: {last_error}")
        except Exception as exc:
            last_error = str(exc)
            print(f"  pokusaj {attempt}: {last_error}")
        time.sleep(2 * attempt)
    raise RuntimeError(f"TTS ne moze napraviti isjecek ({last_error}): {text[:60]}")


def to_wav(source, wav):
    """Bilo koji audio fajl -> WAV 48 kHz mono (za intro/outro od vlasnika)."""
    run_ffmpeg(["-i", str(source), "-ar", "48000", "-ac", "1",
                "-c:a", "pcm_s16le", str(wav)])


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

    story_items = []
    first_section = True
    for label, stories in sections:
        story_items.append(f"Vijesti iz {label}.")
        for title, summary in stories:
            story_items.append(unique_story(title, summary))
    if errors:
        story_items.insert(len(sections[0][1]) + 2,
                           "Napomena: jedan izvor vijesti trenutno nije dostupan.")

    with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
        workdir = Path(tmp)

        # ---- najava (tvoj snimak ima prednost) ----
        intro_parts = []
        if INTRO_FILE.exists():
            print(f"Najava: koristim postojeci fajl {INTRO_FILE}")
            wav = workdir / "intro.wav"
            to_wav(INTRO_FILE, wav)
            intro_parts.append(wav)
            # datum ide kao TTS odmah poslije najave
            wav_datum = workdir / "datum.wav"
            print("Datum: sintetizujem (gTTS)...")
            synth_to_wav(serbian_news_date(), wav_datum, len(serbian_news_date()))
            intro_parts.append(wav_datum)
        else:
            ensure_gtts()
            print("Najava: nema intro.mp3 - sintetizujem (gTTS)...")
            wav_intro = workdir / "intro.wav"
            synth_to_wav(INTRO, wav_intro, len(INTRO))
            intro_parts.append(wav_intro)
            wav_datum = workdir / "datum.wav"
            synth_to_wav(serbian_news_date(), wav_datum, len(serbian_news_date()))
            intro_parts.append(wav_datum)

        # ---- vijesti ----
        parts = list(intro_parts)
        for index, text in enumerate(story_items):
            wav = workdir / f"part-{index:03d}.wav"
            synth_to_wav(text, wav, len(text))
            parts.append(wav)
            print(f"OK dio {index}: {text[:70]}")

        # ---- odjava ----
        if OUTRO_FILE.exists():
            print(f"Odjava: koristim postojeci fajl {OUTRO_FILE}")
            wav = workdir / "outro.wav"
            to_wav(OUTRO_FILE, wav)
        else:
            print("Odjava: nema outro.mp3 - sintetizujem (gTTS)...")
            wav = workdir / "outro.wav"
            synth_to_wav(OUTRO, wav, len(OUTRO))
        parts.append(wav)

        # ---- pauze i spajanje ----
        silence = workdir / "pauza.wav"
        run_ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
                    "-t", str(PAUSE_SECONDS), "-c:a", "pcm_s16le", str(silence)])

        lines = []
        for wav in parts:
            lines.append(f"file '{wav.name}'")
            lines.append(f"file '{silence.name}'")
        lines.pop()
        lista = workdir / "lista.txt"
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
