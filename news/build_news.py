#!/usr/bin/env python3
"""Build a short Serbian bulletin from RTS and RTRS headlines.

Each sentence is synthesized separately (and retried if the clip is bad),
then the parts are joined with a short pause. This avoids the broken audio
that edge-tts produced when the whole bulletin went into a single request.
"""
import asyncio
import datetime as dt
import html
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from zoneinfo import ZoneInfo

FEEDS = [
    ("Srbije", "https://www.rts.rs/vesti/rss.html", 4),
    ("Republike Srpske", "https://www.rtrs.tv/vijesti/rss.php", 4),
]
OUT = Path("news/news.mp3")
MAX_ITEMS = 6
VOICE = os.environ.get("NEWS_VOICE", "sr-RS-SophieNeural")
SPEAKING_RATE = "-5%"
PITCH = "-2Hz"

INTRO_TEXT = "Slušate vijesti na Veljo radiju."
OUTRO_TEXT = "To su bile vijesti na Veljo radiju."
PAUSE_SECONDS = 0.45

WEATHER_PLACES = [
    ("Beogradu", 44.7866, 20.4489),
    ("Banjaluci", 44.7722, 17.1910),
]

WEATHER_CODES = {
    0: "vedro", 1: "pretežno vedro", 2: "djelimično oblačno",
    3: "oblačno", 45: "magla", 48: "magla",
    51: "slaba rosulja", 53: "rosulja", 55: "jača rosulja",
    56: "ledena rosulja", 57: "ledena rosulja",
    61: "slaba kiša", 63: "kiša", 65: "obilna kiša",
    66: "ledena kiša", 67: "obilna ledena kiša",
    71: "slab snijeg", 73: "snijeg", 75: "obilan snijeg",
    77: "snježna zrna", 80: "kratkotrajni pljuskovi",
    81: "pljuskovi", 82: "jaki pljuskovi",
    85: "snježni pljuskovi", 86: "jaki snježni pljuskovi",
    95: "grmljavina", 96: "grmljavina uz grad", 99: "jaka grmljavina uz grad",
}
DAY_NAMES = ["ponedjeljak", "utorak", "srijedu", "četvrtak", "petak", "subotu", "nedjelju"]

MONTH_NAMES = [
    "januara", "februara", "marta", "aprila", "maja", "juna",
    "jula", "avgusta", "septembra", "oktobra", "novembra", "decembra",
]
DAY_ORDINALS = {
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
YEAR_ENDINGS = {
    0: "", 1: "prve", 2: "druge", 3: "treće", 4: "četvrte",
    5: "pete", 6: "šeste", 7: "sedme", 8: "osme", 9: "devete",
    10: "desete", 11: "jedanaeste", 12: "dvanaeste", 13: "trinaeste",
    14: "četrnaeste", 15: "petnaeste", 16: "šesnaeste",
    17: "sedamnaeste", 18: "osamnaeste", 19: "devetnaeste",
    20: "dvadesete", 21: "dvadeset prve", 22: "dvadeset druge",
    23: "dvadeset treće", 24: "dvadeset četvrte", 25: "dvadeset pete",
    26: "dvadeset šeste", 27: "dvadeset sedme", 28: "dvadeset osme",
    29: "dvadeset devete", 30: "tridesete", 31: "trideset prve",
}


def bulletin_intro():
    # Short, simple Serbian opening; no date or numbers for the voice to misread.
    return INTRO_TEXT


def clean(value):
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"[\u200b-\u200f\ufeff]", "", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip(" \t\r\n-–—|")


def read_feed(region, url, limit):
    request = urllib.request.Request(url, headers={"User-Agent": "VeljoRadioNews/1.0"})
    with urllib.request.urlopen(request, timeout=25) as response:
        root = ET.fromstring(response.read())
    items = root.findall("./channel/item")
    if not items:
        items = root.findall(".//{http://www.w3.org/2005/Atom}entry")
    result = []
    for item in items:
        title = clean(item.findtext("title") or item.findtext("{http://www.w3.org/2005/Atom}title"))
        summary = clean(
            item.findtext("description")
            or item.findtext("summary")
            or item.findtext("{http://www.w3.org/2005/Atom}summary")
        )
        if title:
            if summary and summary.casefold() != title.casefold():
                summary = summary[:420].rsplit(" ", 1)[0]
                story = f"{title}. {summary}"
            else:
                story = title
            result.append((region, story))
        if len(result) >= limit:
            break
    return result


def weather_forecast():
    parts = ["Vremenska prognoza za Srbiju i Republiku Srpsku."]
    for place, latitude, longitude in WEATHER_PLACES:
        params = urllib.parse.urlencode({
            "latitude": latitude,
            "longitude": longitude,
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,wind_speed_10m_max",
            "forecast_days": 2,
            "timezone": "Europe/Belgrade",
        })
        url = "https://api.open-meteo.com/v1/forecast?" + params
        request = urllib.request.Request(url, headers={"User-Agent": "VeljoRadioNews/1.0"})
        data = None
        last_error = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=25) as response:
                    data = json.loads(response.read().decode("utf-8"))
                break
            except Exception as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(3 * (attempt + 1))
        if data is None:
            print(f"Weather unavailable for {place}: {last_error}")
            continue
        daily = data["daily"]
        if not daily.get("time") or len(daily["time"]) < 2:
            raise RuntimeError(f"Nema potpune vremenske prognoze za {place}.")
        for index in range(2):
            date = dt.date.fromisoformat(daily["time"][index])
            day = "danas" if index == 0 else "sutra"
            code = int(daily["weather_code"][index])
            condition = WEATHER_CODES.get(code, "promjenljivo")
            low = round(daily["temperature_2m_min"][index])
            high = round(daily["temperature_2m_max"][index])
            rain = daily["precipitation_probability_max"][index]
            wind = round(daily["wind_speed_10m_max"][index])
            sentence = (
                f"U {place} {day}, u {DAY_NAMES[date.weekday()]}, očekuje se {condition}, "
                f"najniža temperatura {low}, a najviša {high} stepeni."
            )
            if rain is not None:
                sentence += f" Vjerovatnoća padavina je {round(rain)} posto."
            sentence += f" Najveća brzina vjetra oko {wind} kilometara na čas."
            parts.append(sentence)
    if len(parts) == 1:
        parts.append("Vremenska prognoza trenutno nije dostupna zbog privremenog prekida izvora podataka.")
    return " ".join(parts)


async def make_speech(text, destination):
    import edge_tts
    communicate = edge_tts.Communicate(
        text=text, voice=VOICE, rate=SPEAKING_RATE, pitch=PITCH
    )
    await communicate.save(str(destination))


def run_ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def duration_of(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(result.stdout.strip())


def synthesize_item(text, workdir, index):
    """Synthesize one sentence; retry if the clip is empty or suspiciously short."""
    mp3 = workdir / f"part-{index:03d}.mp3"
    wav = workdir / f"part-{index:03d}.wav"
    # Rough lower bound for spoken Serbian: ~0.012 s per character, at least 0.5 s.
    minimum = max(0.5, 0.012 * len(text))
    for attempt in range(1, 4):
        try:
            mp3.unlink(missing_ok=True)
            asyncio.run(make_speech(text, mp3))
            if mp3.exists() and mp3.stat().st_size > 1200 and duration_of(mp3) >= minimum:
                run_ffmpeg(["-i", str(mp3), "-ar", "48000", "-ac", "1",
                            "-c:a", "pcm_s16le", str(wav)])
                return wav
            print(f"Pokušaj {attempt}: snimak za dio {index} je prekratak ili prazan.")
        except Exception as exc:
            print(f"Pokušaj {attempt} nije uspio za dio {index}: {exc}")
        time.sleep(2 * attempt)
    raise RuntimeError(f"TTS nije napravio ispravan snimak za dio {index}: {text[:70]}")


def main():
    news = []
    errors = []
    for region, url, limit in FEEDS:
        try:
            news.extend(read_feed(region, url, limit))
        except Exception as exc:
            errors.append(f"{region}: {exc}")

    seen = set()
    unique = []
    for region, title in news:
        key = re.sub(r"\W+", "", title.casefold())
        if key not in seen:
            seen.add(key)
            unique.append((region, title))
    unique = unique[:MAX_ITEMS]

    if not unique:
        raise RuntimeError(
            "Nema novih naslova; postojeći news.mp3 ostaje nepromijenjen. "
            + "; ".join(errors)
        )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT.parent) as work:
        workdir = Path(work)

        # Jedna recenica = jedan TTS poziv. Kratki pozivi ne pucaju na spojevima
        # i svaki dio se moze provjeriti i ponoviti prije spajanja.
        spoken_items = [bulletin_intro()]
        last_region = None
        for region, story in unique:
            if region != last_region:
                spoken_items.append(f"Vijesti iz {region}.")
                last_region = region
            spoken_items.append(story.rstrip(".!? ") + ".")
        spoken_items.append(OUTRO_TEXT)

        temp_output = workdir / "news-final.mp3"
        silence = workdir / "pauza.wav"
        run_ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
                    "-t", str(PAUSE_SECONDS), "-c:a", "pcm_s16le", str(silence)])

        parts = []
        for index, item in enumerate(spoken_items):
            parts.append(synthesize_item(item, workdir, index))
            print(f"OK dio {index}: {item[:60]}")

        concat_list = workdir / "lista.txt"
        lines = []
        for wav in parts:
            lines.append(f"file '{wav.name}'")
            lines.append(f"file '{silence.name}'")
        concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")

        run_ffmpeg([
            "-f", "concat", "-safe", "0", "-i", str(concat_list),
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11,"
                   "afade=t=in:d=0.25,areverse,afade=t=out:d=0.4,areverse",
            "-ar", "48000", "-ac", "1", "-vn",
            "-codec:a", "libmp3lame", "-b:a", "128k",
            str(temp_output),
        ])

        if not temp_output.exists() or temp_output.stat().st_size < 8000:
            raise RuntimeError("Završni MP3 nije ispravan; stari fajl ostaje.")
        if duration_of(temp_output) < 15:
            raise RuntimeError("Završni MP3 je sumnjivo kratak; stari fajl ostaje.")

        temp_copy = OUT.with_suffix(".new.mp3")
        temp_copy.write_bytes(temp_output.read_bytes())
        temp_copy.replace(OUT)

    print(f"Created {OUT} ({OUT.stat().st_size} bytes): {len(unique)} Serbian headlines from RTS and RTRS.")
    for region, title in unique:
        print(f"- [{region}] {title}")


if __name__ == "__main__":
    main()
