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
     drizzle: "rosulja",
    95: "grmljavina", 96: "grmljavina uz grad", 99: "jaka grmljavina uz grad",
}
DAY_NAMES = ["ponedjeljak", "utorak", "srijeda", "četvrtak", "petak", "subota", "nedjelja"]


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
        with urllib.request.urlopen(request, timeout=25) as response:
            data = json.loads(response.read().decode("utf-8"))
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
        clips = []
        spoken_items = [title.rstrip(".!? ") + "." for _region, title in unique]
        spoken_items.append(forecast_text)

        for index, spoken_text in enumerate(spoken_items, start=1):
            clip = workdir / f"part-{index:02d}.mp3"
            asyncio.run(make_speech(spoken_text, clip))
            if not clip.exists() or clip.stat().st_size < 2000:
                raise RuntimeError(
                    f"TTS nije napravio ispravan dio biltena {index}; stari MP3 ostaje."
                )
            clips.append(clip)

        silence = workdir / "silence.mp3"
        run_ffmpeg([
            "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
            "-t", "0.9", "-codec:a", "libmp3lame", "-q:a", "9", str(silence)
        ])

        concat_list = workdir / "concat.txt"
        entries = []
        for clip in clips:
            entries.append(f"file '{clip.as_posix()}'")
            entries.append(f"file '{silence.as_posix()}'")
        concat_list.write_text("\n".join(entries) + "\n", encoding="utf-8")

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
