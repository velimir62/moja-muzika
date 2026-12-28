#!/usr/bin/env python3
"""Veljo Radio - vijesti s N1 Info (legalna verzija).

LEGALNE OSNOVE (bitno):
  * Citamo JAVNO dostupan RSS feed (https://rs.n1info.com/feed/) - RSS je
    namijenjen preslušavanju/dijeljenju naslova, to je standardna upotreba.
  * Iz feeda uzimamo SAMO NASLOVE (headline) - naslovi su kratki tekstovi
    (u pravilu manje od 20 rijeci) i ne predstavljaju bit clanka.
  * NE citamo i NE izgovaram tekstove clanaka, leadove ni sazetke.
  * Uz svaki buletin ide JASNA atribucija: "Izvor: N1 Info."
  * Upotreba je NEKOMERCIJALNA: radio bez reklama i sponzora.
  * Ako ikada dodaje tekst clanaka, prvo pribavi dozvolu N1 / United Group.

RAD:
  * RSS -> naslovi -> cirilica/latinica ciscenje -> brojevi u rijeci ->
    gTTS (srpski) -> ffmpeg spajanje u news/news.mp3.
  * Kompatibilno sa postojecim workflow-om: izlaz je news/news.mp3,
    intro.mp3 i outro.mp3 se koriste ako postoje.
  * Pokretanje: python news/generate_news_n1.py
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

FEED_URL = "https://rs.n1info.com/feed/"
FEED_LABEL = "N1 Info"
ATTRIBUTION = "Izvor: N1 Info."
MAX_HEADLINES = 8

OUT = Path("news/news.mp3")
INTRO_FILE = Path("news/intro.mp3")
OUTRO_FILE = Path("news/outro.mp3")

INTRO = "Slušate vijesti na Veljo radiju."
OUTRO = "To su bile vijesti na Veljo radiju. Izvor: N1 Info."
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


# ---------------- cirilica -> latinica ----------------
CYR_TO_LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "ђ": "đ", "е": "e",
    "ж": "ž", "з": "z", "и": "i", "ј": "j", "к": "k", "л": "l", "љ": "lj",
    "м": "m", "н": "n", "њ": "nj", "о": "o", "п": "p", "р": "r", "с": "s",
    "т": "t", "ћ": "ć", "у": "u", "ф": "f", "х": "h", "ц": "c", "ч": "č",
    "џ": "dž", "ш": "š",
    "ѓ": "đ", "ќ": "ć", "ѕ": "dz", "й": "j", "ъ": "a", "ы": "i",
    "э": "e", "ю": "ju", "я": "ja", "щ": "šč",
}


def cyr_to_lat(text):
    out = []
    for ch in text:
        low = ch.lower()
        if low in CYR_TO_LAT:
            lat = CYR_TO_LAT[low]
            out.append(lat.capitalize() if ch.isupper() else lat)
        else:
            out.append(ch)
    return "".join(out)


# ---------------- brojevi 1000+ u rijeci ----------------
SMALL_UNITS = ["nula", "jedan", "dva", "tri", "četiri", "pet", "šest",
               "sedam", "osam", "devet"]
SMALL_TEENS = ["deset", "jedanaest", "dvanaest", "trinaest", "četrnaest",
               "petnaest", "šesnaest", "sedamnaest", "osamnaest", "devetnaest"]
SMALL_TENS = ["", "", "dvadeset", "trideset", "četrdeset", "pedeset",
              "šezdeset", "sedamdeset", "osamdeset", "devedeset"]
SMALL_HUNDREDS = ["", "sto", "dvjesto", "tristo", "četristo", "petsto",
                  "šesto", "sedamsto", "osamsto", "devetsto"]
FEMININE = {"jedan": "jedna", "dva": "dvije"}


def _small(n, feminine=False):
    words = []
    hundreds, rest = divmod(n, 100)
    if hundreds:
        words.append(SMALL_HUNDREDS[hundreds])
    if 10 <= rest < 20:
        words.append(SMALL_TEENS[rest - 10])
    elif rest >= 20:
        tens, units = divmod(rest, 10)
        words.append(SMALL_TENS[tens])
        if units:
            words.append(SMALL_UNITS[units])
    elif 0 < rest < 10:
        words.append(SMALL_UNITS[rest])
    if feminine:
        words = [FEMININE.get(w, w) for w in words]
    return " ".join(words)


def big_number_to_words(n):
    if n < 1000 or n >= 1_000_000_000:
        return str(n)
    parts = []
    millions, rest = divmod(n, 1_000_000)
    if millions:
        parts.append("milion" if millions == 1 else _small(millions) + " miliona")
    thousands, units = divmod(rest, 1000)
    if thousands:
        if thousands == 1:
            parts.append("hiljada")
        elif thousands in (2, 3, 4):
            parts.append(_small(thousands, feminine=True) + " hiljade")
        else:
            parts.append(_small(thousands, feminine=True) + " hiljada")
    if units:
        parts.append(_small(units))
    return " ".join(parts)


_NUMBER_RE = re.compile(r"(?<![\d:])(\d{1,3}(?:\.\d{3})+)(?![\d:])")


def numbers_to_words(text):
    return _NUMBER_RE.sub(
        lambda m: big_number_to_words(int(m.group(1).replace(".", ""))), text
    )


# ---------------- vrijeme emitovanja ----------------
HOUR_WORDS = [
    "nula", "jedan", "dva", "tri", "četiri", "pet", "šest", "sedam",
    "osam", "devet", "deset", "jedanaest", "dvanaest", "trinaest",
    "četrnaest", "petnaest", "šesnaest", "sedamnaest", "osamnaest",
    "devetnaest", "dvadeset", "dvadeset jedan", "dvadeset dva",
    "dvadeset tri",
]


def broadcast_time_phrase(now):
    hour = now.hour
    if hour == 0:
        return "Tačno je ponoć."
    if hour % 10 == 1 and hour % 100 != 11:
        unit = "sat"
    elif hour % 10 in (2, 3, 4) and hour % 100 not in (12, 13, 14):
        unit = "sata"
    else:
        unit = "sati"
    return f"Tačno je {HOUR_WORDS[hour]} {unit}."


# ---------------- ciscenje teksta ----------------
def normalize_headline(text):
    """Cisti naslov za izgovor. Sadrzaj naslova se NE mijenja."""
    text = cyr_to_lat(html.unescape(text or ""))
    text = re.sub(r"<!\[CDATA\[|\]\]>", "", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("„", "").replace("“", "").replace("”", "").replace('"', "")
    text = re.sub(r"&[a-zA-Z#0-9]+;", " ", text)
    text = re.sub(r"\.{2,}", ".", text)
    text = re.sub(r"[-–—]{2,}", " ", text)
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    text = re.sub(r"\s+", " ", text)
    text = numbers_to_words(text)
    text = text.strip()
    if text and not text.endswith((".", "!", "?")):
        text += "."
    return text


# ---------------- RSS ----------------
def fetch_feed(url):
    request = urllib.request.Request(
        url, headers={"User-Agent": "VeljoRadioNews/6.0"}
    )
    with urllib.request.urlopen(request, timeout=25) as response:
        return response.read()


def extract_headlines(raw):
    """Iz RSS/Atom feeda izvlaci SAMO naslove (bez tekstova clanaka)."""
    root = ET.fromstring(raw)
    items = root.findall(".//item")
    if not items:
        items = root.findall(".//{*}entry")

    headlines = []
    for item in items:
        node = item.find("title")
        if node is None:
            node = item.find("{*}title")
        title = node.text if node is not None and node.text else ""
        title = re.sub(r"<!\[CDATA\[|\]\]>", "", title).strip()
        if title:
            headlines.append(title)
        if len(headlines) >= MAX_HEADLINES:
            break
    return headlines


def read_headlines():
    raw = fetch_feed(FEED_URL)

    # 1. uredni XML citac
    try:
        headlines = extract_headlines(raw)
        if headlines:
            return headlines
    except ET.ParseError as exc:
        print(f"XML citac pao ({exc}) - koristim rezervno citanje...")

    # 2. rezerva: naslovi iz sirovog teksta feeda
    text = raw.decode("utf-8", "ignore")
    titles = re.findall(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
    skip = ("rss", "feed", "n1", "vesti", "sajt")
    headlines = []
    for t in titles:
        t = re.sub(r"<!\[CDATA\[|\]\]>", "", t).strip()
        if t and len(t) > 15 and not any(s in t.lower() for s in skip):
            headlines.append(t)
        if len(headlines) >= MAX_HEADLINES:
            break
    if not headlines:
        raise RuntimeError("Nema naslova u izvoru: " + FEED_URL)
    return headlines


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
    datum = (
        f"Danas je {WEEKDAYS[now.weekday()]}, "
        f"{ORDINALS[now.day]} {MONTHS[now.month - 1]} {year} godine."
    )
    return datum + " " + broadcast_time_phrase(now)


# ---------------- ffmpeg ----------------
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


def to_wav(source, wav):
    run_ffmpeg(["-i", str(source), "-ar", "48000", "-ac", "1",
                "-c:a", "pcm_s16le", str(wav)])


# ---------------- TTS ----------------
GTTS_CODE = (
    "import sys\n"
    "from gtts import gTTS\n"
    "text, out = sys.argv[1], sys.argv[2]\n"
    "try:\n"
    "    gTTS(text=text, lang='sr', slow=False).save(out)\n"
    "except Exception:\n"
    "    gTTS(text=text, lang='hr', slow=False).save(out)\n"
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
    raise RuntimeError(f"TTS ne moze napraviti isjecak ({last_error}): {text[:60]}")


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    ensure_gtts()

    headlines = read_headlines()
    items = [f"Vijesti sa portala {FEED_LABEL}."]
    items += [normalize_headline(h) for h in headlines]
    items.append(ATTRIBUTION)
    datum = serbian_news_date()

    with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
        workdir = Path(tmp)

        parts = []
        if INTRO_FILE.exists():
            print(f"Najava: koristim postojeci fajl {INTRO_FILE}")
            wav = workdir / "intro.wav"
            to_wav(INTRO_FILE, wav)
        else:
            print("Najava: nema intro.mp3 - sintetizujem...")
            wav = workdir / "intro.wav"
            synth_to_wav(INTRO, wav, len(INTRO))
        parts.append(wav)

        wav_datum = workdir / "datum.wav"
        synth_to_wav(datum, wav_datum, len(datum))
        parts.append(wav_datum)

        for index, text in enumerate(items):
            wav = workdir / f"part-{index:03d}.wav"
            synth_to_wav(text, wav, len(text))
            parts.append(wav)
            print(f"OK dio {index}: {text[:70]}")

        if OUTRO_FILE.exists():
            print(f"Odjava: koristim postojeci fajl {OUTRO_FILE}")
            wav = workdir / "outro.wav"
            to_wav(OUTRO_FILE, wav)
        else:
            print("Odjava: nema outro.mp3 - sintetizujem...")
            wav = workdir / "outro.wav"
            synth_to_wav(OUTRO, wav, len(OUTRO))
        parts.append(wav)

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
