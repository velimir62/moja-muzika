#!/usr/bin/env python3
"""Veljo Radio - automatske vijesti.

Promjene:
  * BROJEVI se prevode u srpske rijeci PRIJE TTS-a (nema vise "tisucu"
    umjesto "hiljadu" ni cifara-za-cifarom);
  * gTTS prvo pokusava lang='sr' (srpski), padne li - lang='hr';
  * najava/odjava: koristi news/intro.mp3 i news/outro.mp3 ako postoje
    (tvoj snimak), inace sintetiza;
  * sve ostalo isto kao u radnoj verziji.
"""
import html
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


# ---------------- brojevi na srpskom ----------------
UNITS = ["nula", "jedan", "dva", "tri", "četiri", "pet", "šest", "sedam", "osam", "devet"]
TEENS = ["deset", "jedanaest", "dvanaest", "trinaest", "četrnaest",
         "petnaest", "šesnaest", "sedamnaest", "osamnaest", "devetnaest"]
TENS = ["", "", "dvadeset", "trideset", "četrdeset", "pedeset",
        "šezdeset", "sedamdeset", "osamdeset", "devedeset"]
HUNDREDS = ["", "sto", "dvesta", "trista", "četristo", "petsto",
            "šesto", "sedamsto", "osamsto", "devetsto"]


def _below_thousand(n, feminine=False):
    words = []
    hundreds, rest = divmod(n, 100)
    if hundreds:
        words.append(HUNDREDS[hundreds])
    if 10 <= rest < 20:
        words.append(TEENS[rest - 10])
    elif rest >= 20:
        tens, units = divmod(rest, 10)
        words.append(TENS[tens])
        if units:
            words.append(UNITS[units])
    elif 0 < rest < 10:
        words.append(UNITS[rest])
    if feminine:
        words = ["jedna" if w == "jedan" else ("dve" if w == "dva" else w) for w in words]
    return " ".join(words)


def num_to_words(n):
    if n < 0 or n >= 1_000_000_000:
        return str(n)
    if n == 0:
        return "nula"
    parts = []
    millions, rest = divmod(n, 1_000_000)
    if millions:
        parts.append("milion" if millions == 1 else _below_thousand(millions) + " miliona")
    thousands, units = divmod(rest, 1000)
    if thousands:
        if thousands == 1:
            parts.append("hiljada")
        elif thousands in (2, 3, 4):
            parts.append(_below_thousand(thousands, feminine=True) + " hiljade")
        else:
            parts.append(_below_thousand(thousands, feminine=True) + " hiljada")
    if units:
        parts.append(_below_thousand(units))
    return " ".join(parts)


_NUMBER_RE = re.compile(r"(?<![\d:])(\d{1,3}(?:\.\d{3})+|\d{1,9})(?![\d:%])")


def numbers_to_words(text):
    def repl(match):
        raw = match.group(1)
        value = int(raw.replace(".", ""))
        return num_to_words(value)

    text = _NUMBER_RE.sub(repl, text)
    text = text.replace("%", " posto")
    return text


# ---------------- RSS ----------------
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


# ---------------- ffmpeg pomoćne ----------------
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


def build_story_items(sections, errors):
    items = []
    for label, stories in sections:
        items.append(f"Vijesti iz {label}.")
        for title, summary in stories:
            items.append(unique_story(title, summary))
    if errors:
        items.append("Napomena: jedan izvor vijesti trenutno nije dostupan.")
    return items


# ---------------- TTS ----------------
GTTS_CODE = (
    "import sys\n"
    "from gtts import gTTS\n"
    "text, out = sys.argv[1], sys.argv[2]\n"
    "try:\n"
    "    tts = gTTS(text=text, lang='sr', slow=False)\n"
    "    tts.save(out)\n"
    "except Exception:\n"
    "    tts = gTTS(text=text, lang='hr', slow=False)\n"
    "    tts.save(out)\n"
)


def synth_to_wav(text, wav, hint_len):
    mp3 = wav.with_suffix(".tts.mp3")
    minimum = max(0.5, 0.012 * hint_len)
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
    run_ffmpeg(["-i", str(source), "-ar", "48000", "-ac", "1",
                "-c:a", "pcm_s16le", str(wav)])


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    ensure_gtts()

    sections = []
    errors = []
    for label, url in FEEDS:
        try:
            sections.append(read_feed(label, url))
        except Exception as exc:
            errors.append(f"{label}: {exc}")
    if not sections:
        raise RuntimeError("Nijedan izvor vijesti nije dostupan: " + "; ".join(errors))

    story_items = [numbers_to_words(item)
                   for item in build_story_items(sections, errors)]
    datum = numbers_to_words(serbian_news_date())

    with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
        workdir = Path(tmp)

        # ---- najava (tvoj snimak ima prednost) ----
        parts = []
        if INTRO_FILE.exists():
            print(f"Najava: koristim postojeci fajl {INTRO_FILE}")
            wav = workdir / "intro.wav"
            to_wav(INTRO_FILE, wav)
            parts.append(wav)
        else:
            print("Najava: nema intro.mp3 - sintetizujem...")
            wav = workdir / "intro.wav"
            synth_to_wav(numbers_to_words(INTRO), wav, len(INTRO))
            parts.append(wav)

        # datum uvijek sintetizujemo (mijenja se svaki dan)
        wav_datum = workdir / "datum.wav"
        synth_to_wav(datum, wav_datum, len(datum))
        parts.append(wav_datum)

        # ---- vijesti ----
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
            print("Odjava: nema outro.mp3 - sintetizujem...")
            wav = workdir / "outro.wav"
            synth_to_wav(numbers_to_words(OUTRO), wav, len(OUTRO))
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
