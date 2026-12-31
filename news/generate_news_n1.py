#!/usr/bin/env python3
"""Build a short Serbian-language hourly news bulletin for Veljo Radio (N1 Info)."""

import hashlib
import html
import json
import re
import subprocess
import tempfile
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

FEED_URL = "https://n1info.rs/feed/"
OUT = Path("news/news.mp3")
STATE_FILE = Path("news/n1_seen.json")
INTRO_FILE = Path("news/intro.mp3")
OUTRO_FILE = Path("news/outro.mp3")

MAX_HEADLINES = 8
MAX_HISTORY = 400
PAUSE_SECONDS = 0.35

INTRO = "Slušate vijesti na Veljo radiju."
OUTRO = "To su bile vijesti na Veljo radiju. Izvor: N1 Info."

WEEKDAYS = [
    "ponedjeljak", "utorak", "srijedu", "četvrtak",
    "petak", "subotu", "nedjelju",
]

MONTHS = [
    "januara", "februara", "marta", "aprila",
    "maja", "juna", "jula", "avgusta",
    "septembra", "oktobra", "novembra", "decembra",
]
# Uz broj: "1. januara" -> "prvog januara" (genitiv, muški rod)
MONTHS_SET = set(MONTHS)


# Skraćenice: pišu se slovo po slovo (razdvojeno razmacima da ih glas
# izgovori kao slova, a ne kao jednu nerazumljivu riječ).
ABBREVIATIONS = {
    "MUP": "M U P",
    "SAD": "S A D",
    "EU": "E U",
    "UN": "U N",
    "SNSD": "S N S D",
    "SNS": "S N S",
    "SDA": "S D A",
    "HDZ": "H D Z",
    "DSS": "D S S",
    "SDP": "S D P",
    "UKP": "U K P",
    "GSP": "G S P",
    "BIA": "B I A",
    "VBA": "V B A",
    "SZO": "S Z O",
    "MMF": "M M F",
    "EPS": "E P S",
    "RTS": "R T S",
    "RTRS": "R T R S",
    "FBI": "F B I",
    "CIA": "C I A",
    "BBC": "B B C",
    "CNN": "C N N",
    "SBB": "S B B",
    "NIS": "N I S",
    "N1": "N jedan",
    "BiH": "Bosna i Hercegovina",
    "FBiH": "Federacija Bosne i Hercegovine",
    "RS": "Republika Srpska",
    "RH": "Republika Hrvatska",
    "CG": "Crna Gora",
    "SFRJ": "S F R J",
    "JNA": "J N A",
    "KFOR": "Kfor",
    "EUprava": "E uprava",
}

# Strana imena i nazivi kako ih srpski glas pravilno čita.
FOREIGN_NAMES = {
    "Trump": "Tramp",
    "Biden": "Bajden",
    "Zelensky": "Zelenski",
    "Zelenskyy": "Zelenski",
    "Macron": "Makron",
    "Scholz": "Šolc",
    "Starmer": "Starmer",
    "Netanyahu": "Netanjahu",
    "Hezbollah": "Hezbolah",
    "Hamas": "Hamas",
    "Musk": "Mask",
    "Xi Jinping": "Si Đinping",
    "Venezuela": "Venecuela",
    "Maduro": "Maduro",
    "Kremlin": "Kremlj",
    "White House": "Bijela kuća",
    "Pentagon": "Pentagon",
    "NATO": "Nato",
    "UNESCO": "Unesko",
    "UNICEF": "Unicef",
    "FIFA": "Fifa",
    "UEFA": "Uefa",
    "OSCE": "OEBS",
    "COVID": "Kovid",
    "NASA": "Nasa",
    "OPEC": "Opek",
}

# Skraćenice koje SE izgovaraju kao riječ - ne razdvajati na slova.
READ_AS_WORD = {
    "NATO", "UNESCO", "UNICEF", "FIFA", "UEFA", "OEBS", "OSCE",
    "NASA", "OPEC", "COVID", "AIDS", "SIM", "VIP", "DHL", "IBM",
    "IKEA", "LEGO", "SBB", "KFOR", "EBRD", "ETIHAD",
}

_ACRONYM_RE = re.compile(r"\u0410?([A-Z\u010c\u0106\u0160\u0110\u017d]{2,5})(?![\w\u010c\u0106\u0160\u0110\u017d\u010d\u0107\u0161\u0111\u017e])")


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


# Brojevi u rijeci (ijekavica), sa rodom

_NUM_WORD = {
    1: ("jedan", "jedna", "jedno"),
    2: ("dva", "dvije", "dva"),
    3: ("tri", "tri", "tri"),
    4: ("četiri", "četiri", "četiri"),
    5: ("pet", "pet", "pet"),
    6: ("šest", "šest", "šest"),
    7: ("sedam", "sedam", "sedam"),
    8: ("osam", "osam", "osam"),
    9: ("devet", "devet", "devet"),
    10: ("deset", "deset", "deset"),
    11: ("jedanaest", "jedanaest", "jedanaest"),
    12: ("dvanaest", "dvanaest", "dvanaest"),
    13: ("trinaest", "trinaest", "trinaest"),
    14: ("četrnaest", "četrnaest", "četrnaest"),
    15: ("petnaest", "petnaest", "petnaest"),
    16: ("šesnaest", "šesnaest", "šesnaest"),
    17: ("sedamnaest", "sedamnaest", "sedamnaest"),
    18: ("osamnaest", "osamnaest", "osamnaest"),
    19: ("devetnaest", "devetnaest", "devetnaest"),
    20: ("dvadeset", "dvadeset", "dvadeset"),
    30: ("trideset", "trideset", "trideset"),
    40: ("četrdeset", "četrdeset", "četrdeset"),
    50: ("pedeset", "pedeset", "pedeset"),
    60: ("šezdeset", "šezdeset", "šezdeset"),
    70: ("sedamdeset", "sedamdeset", "sedamdeset"),
    80: ("osamdeset", "osamdeset", "osamdeset"),
    90: ("devedeset", "devedeset", "devedeset"),
    100: ("sto", "sto", "sto"),
    200: ("dvjesto", "dvjesto", "dvjesto"),
    300: ("tristo", "tristo", "tristo"),
    400: ("četiristo", "četiristo", "četiristo"),
    500: ("petsto", "petsto", "petsto"),
    600: ("šeststo", "šeststo", "šeststo"),
    700: ("sedamsto", "sedamsto", "sedamsto"),
    800: ("osamsto", "osamsto", "osamsto"),
    900: ("devetsto", "devetsto", "devetsto"),
}
_GENDER_INDEX = {"m": 0, "f": 1, "n": 2}
_ORD_STEM = {
    1: "prv", 2: "drug", 3: "treć", 4: "četvrt", 5: "pet", 6: "šest",
    7: "sedm", 8: "osm", 9: "devet", 10: "deset", 11: "jedanaest",
    12: "dvanaest", 13: "trinaest", 14: "četrnaest", 15: "petnaest",
    16: "šesnaest", 17: "sedamnaest", 18: "osamnaest", 19: "devetnaest",
    20: "dvadeset", 30: "trideset", 40: "četrdeset", 50: "pedeset",
    60: "šezdeset", 70: "sedamdeset", 80: "osamdeset", 90: "devedeset",
}


def _cardinal(n, gender="m"):
    if n == 0:
        return "nula"
    if n < 100:
        if n in _NUM_WORD:
            return _NUM_WORD[n][_GENDER_INDEX[gender]]
        tens, unit = n // 10 * 10, n % 10
        return _NUM_WORD[tens][0] + " " + _NUM_WORD[unit][_GENDER_INDEX[gender]]
    if n < 1000:
        head = _NUM_WORD[n // 100 * 100][0]
        rest = n % 100
        return head if rest == 0 else head + " " + _cardinal(rest, gender)
    if n < 1000000:
        thousands, rest = n // 1000, n % 1000
        if thousands == 1:
            head = "hiljadu"
        else:
            last = thousands % 100
            if 2 <= last % 10 <= 4 and not 12 <= last <= 14:
                head = _cardinal(thousands, "f") + " hiljade"
            else:
                head = _cardinal(thousands, "f") + " hiljada"
        return head if rest == 0 else head + " " + _cardinal(rest, gender)
    millions, rest = n // 1000000, n % 1000000
    head = "milion" if millions == 1 else _cardinal(millions, "m") + " miliona"
    return head if rest == 0 else head + " " + _cardinal(rest, gender)


def _ordinal(n, ending="i"):
    if n in _ORD_STEM:
        stem = _ORD_STEM[n]
    elif n < 100:
        return _ORD_STEM[n // 10 * 10] + " " + _ordinal(n % 10, ending)
    else:
        return str(n)
    if stem.endswith("ć"):
        ending = {"og": "eg", "om": "em", "o": "e"}.get(ending, ending)
    return stem + ending


def expand_abbreviations(text):
    # Tačne zamjene iz rječnika (razmak oko ključa, da se ne dira riječ sredine).
    for key, value in ABBREVIATIONS.items():
        pattern = r"(?<!\w)" + re.escape(key) + r"(?!\w)"
        text = re.sub(pattern, value, text)

    # Strana imena i nazivi.
    for key, value in FOREIGN_NAMES.items():
        pattern = r"(?<!\w)" + re.escape(key) + r"(?!\w)"
        text = re.sub(pattern, value, text)

    # Nepoznate skraćenice (2-5 velikih slova) - izgovori ih kao slova.
    def spell_acronym(match):
        token = match.group(1)
        if token in READ_AS_WORD:
            return token
        return " ".join(token)

    return _ACRONYM_RE.sub(spell_acronym, text)


_TIME_RE = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")


def time_to_words(text):
    def replace(match):
        hours, minutes = int(match.group(1)), int(match.group(2))
        if hours > 23 or minutes > 59:
            return match.group(0)

        hour_part = ""
        if hours:
            hour_word = _cardinal(hours, "m")
            if hours == 1:
                hour_part = hour_word + " sat"
            elif 2 <= hours % 10 <= 4 and not 12 <= hours % 100 <= 14:
                hour_part = hour_word + " sata"
            else:
                hour_part = hour_word + " sati"

        min_part = ""
        if minutes:
            min_word = _cardinal(minutes, "m")
            min_part = min_word + (" minut" if minutes == 1 else " minuta")

        if hours and minutes:
            return "u " + hour_part + " i " + min_part
        if hours:
            return "u " + hour_part
        if minutes:
            return "u " + min_part + " poslije ponoći"
        return "u ponoć"

    return _TIME_RE.sub(replace, text)


_NUMBER_RE = re.compile(
    r"(?<![A-Za-zČĆŠĐŽčćšđž\d.,:])"
    r"(\d{1,3}(?:\.\d{3})+|\d+)"
    r"(\.?)(\s*)([A-Za-zČĆŠĐŽčćšđž]*)"
)


def numbers_to_words(text):
    def replace(match):
        number, dot, space, following = match.groups()
        rest = match.string[match.end(0):]
        # Ne diraj vrijeme (00:01), decimale (15.9; 3,5) ni dijelove većih brojeva.
        if rest[:1] == ":":
            return match.group(0)
        if rest[:1] == "," and rest[1:2].isdigit():
            return match.group(0)
        if rest[:1] == "." and rest[1:2].isdigit():
            return match.group(0)
        if rest[:1].isdigit():
            return match.group(0)
        digits = number.replace(".", "")
        if not digits.isdigit():
            return match.group(0)
        value = int(digits)
        if value > 9999999:
            return match.group(0)

        word = following.lower()
        if word in MONTHS_SET:
            gender = "m"     # "1. januara" -> "prvog januara"
        elif word.endswith("a"):
            gender = "f"     # "21. žrtva" -> "dvadeset prva žrtva"
        elif word.endswith(("o", "e")):
            gender = "n"
        else:
            gender = "m"

        if 2000 <= value <= 2099:
            tail = value - 2000
            spoken = "dvije hiljade" + (
                "" if tail == 0 else " " + _ordinal(tail, "e")
            )
        elif dot and 1 <= value <= 31:
            if word in MONTHS_SET:
                spoken = _ordinal(value, "og")
            else:
                spoken = _ordinal(value, {"m": "i", "f": "a", "n": "o"}[gender])
        else:
            spoken = _cardinal(value, gender)
        return spoken + space + following

    return _NUMBER_RE.sub(replace, text)


def broadcast_date():
    now = datetime.now(ZoneInfo("Europe/Belgrade"))
    day = _ordinal(now.day, "og")
    month = MONTHS[now.month - 1]
    year = now.year
    if 2000 <= year <= 2099:
        tail = year - 2000
        year_words = "dvije hiljade" + (
            "" if tail == 0 else " " + _ordinal(tail, "e")
        )
    else:
        year_words = str(year)
    return (
        f"Danas je {WEEKDAYS[now.weekday()]}, "
        f"{day} {month} {year_words} godine."
    )


# Engleski naslovi (N1 ih ponekad ubaci) ne mogu se čitati srpskim glasom.
_EN_STOPWORDS = {
    "the", "and", "of", "to", "in", "on", "for", "with", "new", "says",
    "say", "after", "over", "from", "by", "at", "is", "are", "was", "were",
    "will", "has", "have", "its", "his", "her", "their", "not", "but",
    "deal", "sign", "signed", "year", "years", "this", "that", "as",
}


def looks_english(text):
    words = re.findall(r"[A-Za-z']+", text.casefold())
    if not words:
        return False
    hits = sum(1 for w in words if w in _EN_STOPWORDS)
    return hits >= 2


def clean_text(text):
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"#\w+", " ", text)
    # Slova iz feeda su često razložena (c + akcenat umjesto ć) - sastavi ih.
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"[\u0300-\u036f]", "", text)
    text = cyr_to_lat(text)
    text = expand_abbreviations(text)
    text = time_to_words(text)
    text = numbers_to_words(text)
    text = re.sub(r"\[[^\]]*\]", " ", text)
    text = re.sub(r"\((?:video|foto|foto/video)\)", " ", text, flags=re.I)
    text = text.replace("\u201c", " ").replace("\u201d", " ")
    text = text.replace("\u201e", " ").replace("\u201f", " ")
    text = text.replace('"', " ").replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace(" - ", ", ")
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    if text and not text.endswith((".", "!", "?")):
        text += "."
    return text


# Audio

def run_ffmpeg(args):
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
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
    for lang in ("sr", "hr"):
        try:
            tts = gTTS(text=text, lang=lang, slow=False)
            tts.save(str(output))
            if output.exists() and output.stat().st_size > 800:
                print(f"TTS ({lang}): {text}")
                return
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            print(f"TTS ({lang}) nije uspio: {exc}")
    raise RuntimeError(f"TTS nije napravio snimak: {last_error}")


def to_wav(source, output):
    run_ffmpeg([
        "-i", str(source),
        "-ar", "48000", "-ac", "1",
        "-c:a", "pcm_s16le",
        str(output),
    ])


# Read RSS

def fetch_feed():
    request = urllib.request.Request(
        FEED_URL,
        headers={"User-Agent": "VeljoRadioNews/7.3"},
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

        identity = guid.strip() if guid else hashlib.sha256(
            title.encode("utf-8")
        ).hexdigest()
        result.append({"id": identity, "title": title})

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

    new_entries = []
    skipped = []
    for entry in entries:
        if entry["id"] in seen_set:
            continue
        if looks_english(entry["title"]):
            skipped.append(entry)
            continue
        new_entries.append(entry)
        if len(new_entries) >= MAX_HEADLINES:
            break

    for entry in skipped:
        print(f"Preskačem (engleski): {entry['title']}")
    return new_entries, seen, skipped


def main():
    headlines, seen, skipped = get_new_headlines()

    if not headlines:
        # Nema novih vijesti: postojeći news.mp3 ostaje nepromijenjen.
        print("Nema novih vijesti; news.mp3 ostaje.")
        save_seen(seen + [item["id"] for item in skipped])
        return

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

        for index, text in enumerate(texts):
            mp3 = work / f"part-{index:03d}.mp3"
            wav = work / f"part-{index:03d}.wav"
            synthesize(text, mp3)
            to_wav(mp3, wav)
            parts.append(wav)

        # Odjava ide SAMO kao outro (dolje) - ne i u listi texts.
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
            raise RuntimeError("Vijesti su prekratke; stari news.mp3 ostaje.")

        if not final.exists() or final.stat().st_size < 20000:
            raise RuntimeError("Završni MP3 nije ispravan; stari news.mp3 ostaje.")

        temp_copy = OUT.with_suffix(".new.mp3")
        temp_copy.write_bytes(final.read_bytes())
        temp_copy.replace(OUT)

    save_seen(seen + [item["id"] for item in headlines]
              + [item["id"] for item in skipped])
    print(f"Uspješno napravljene vijesti: {OUT} ({OUT.stat().st_size} bajtova)")
    for item in headlines:
        print(f"- {clean_text(item['title'])}")


if __name__ == "__main__":
    main()
