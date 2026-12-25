#!/usr/bin/env python3
"""Build Serbian news headlines followed by a mandatory weather forecast."""
import asyncio
import datetime as dt
import html
import json
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from zoneinfo import ZoneInfo

FEEDS = [
    ("Republike Srpske", "https://www.rtrs.tv/vijesti/rss.php", 4),
    ("Srbije", "https://www.rts.rs/vesti/rss.html", 4),
]
OUT = Path("news/news.mp3")
MAX_ITEMS = 7
VOICE = "sr-RS-NicholasNeural"
SPEAKING_RATE = "-5%"
PITCH = "-2Hz"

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
    today = dt.datetime.now(ZoneInfo("Europe/Belgrade")).date()
    year_remainder = today.year - 2000
    if not 0 <= year_remainder <= 31:
        raise RuntimeError(f"Godina {today.year} nije podržana za izgovor datuma.")
    year_words = "dvije hiljade"
    if year_remainder:
        year_words += " " + YEAR_ENDINGS[year_remainder]
    return (
        f"Veljo vijesti za {DAY_NAMES[today.weekday()]}, "
        f"{DAY_ORDINALS[today.day]} {MONTH_NAMES[today.month - 1]} "
        f"{year_words} godine."
    )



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
        if title:
            result.append((region, title))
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
                    import time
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

    # Forecast is required: if weather data or its speech clip fails, do not
    # publish an incomplete bulletin and keep the previous MP3 intact.
    forecast_text = weather_forecast()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT.parent) as work:
        workdir = Path(work)
        # Synthesize each Serbian sentence in its own request so a faulty
        # TTS chunk cannot insert a foreign-language fragment mid-bulletin.
        spoken_items = [bulletin_intro()]
        spoken_items.extend(
            title.rstrip(".!? ") + "." for _region, title in unique
        )
        spoken_items.append(forecast_text)
        spoken_items.append("Slušali ste vijesti na Veljo radiju.")

        concat_list = workdir / "concat.txt"
        clip_paths = []
        for index, sentence in enumerate(spoken_items):
            clip = workdir / f"part-{index:02d}.mp3"
            asyncio.run(make_speech(sentence, clip))
            if not clip.exists() or clip.stat().st_size < 1500:
                raise RuntimeError(
                    f"TTS nije napravio ispravan dio vijesti broj {index + 1}."
                )
            clip_paths.append(clip)

        concat_lines = [f"file '{clip.as_posix()}'" for clip in clip_paths]
        concat_list.write_text(chr(10).join(concat_lines) + chr(10), encoding="utf-8")
        temp_output = workdir / "news-final.mp3"
        run_ffmpeg([
            "-f", "concat", "-safe", "0", "-i", str(concat_list),
            "-vn", "-codec:a", "libmp3lame", "-b:a", "128k",
            str(temp_output)
        ])
        if not temp_output.exists() or temp_output.stat().st_size < 8000:
            raise RuntimeError("Završni MP3 nije ispravan; stari fajl ostaje.")
        temp_copy = OUT.with_suffix(".new.mp3")
        temp_copy.write_bytes(temp_output.read_bytes())
        temp_copy.replace(OUT)

    print(f"Created {OUT} ({OUT.stat().st_size} bytes): {len(unique)} headlines + weather forecast.")
    for region, title in unique:
        print(f"- [{region}] {title}")
    print(f"- WEATHER: {forecast_text}")


if __name__ == "__main__":
    main()
