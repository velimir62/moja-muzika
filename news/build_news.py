#!/usr/bin/env python3
"""Build a Serbian-language hourly news bulletin with a natural neural voice."""
import asyncio
import html
import re
import tempfile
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


def clean(value):
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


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


async def make_speech(text, destination):
    import edge_tts
    communicate = edge_tts.Communicate(
        text=text, voice=VOICE, rate=SPEAKING_RATE, pitch=PITCH
    )
    await communicate.save(str(destination))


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
            "No fresh headlines could be read; existing news.mp3 is left untouched. "
            + "; ".join(errors)
        )

    # Speak only clean headlines. Group by region so the announcer does not
    # repeat transition phrases before every single headline. Avoid ellipses:
    # they can cause awkward inserted sounds/pauses in neural speech.
    lines = ["Veljo Radio. Slijedi pregled vijesti."]
    for region in ("Republike Srpske", "Srbije"):
        regional_titles = [title for item_region, title in unique if item_region == region]
        if not regional_titles:
            continue
        lines.append(f"Vijesti iz {region}.")
        lines.extend(f"{title}." for title in regional_titles)
    lines.append("To je bio pregled vijesti. Nastavljamo sa muzikom.")

    speech_text = " ".join(lines)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".mp3", dir=OUT.parent, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        asyncio.run(make_speech(speech_text, temp_path))
        if not temp_path.exists() or temp_path.stat().st_size < 5000:
            raise RuntimeError("Neuralni TTS nije napravio ispravan MP3; stari fajl nije promijenjen.")
        temp_path.replace(OUT)
    finally:
        if temp_path.exists():
            temp_path.unlink()

    print(f"Created {OUT} ({OUT.stat().st_size} bytes) with {len(unique)} headlines using {VOICE}.")
    for region, title in unique:
        print(f"- [{region}] {title}")


if __name__ == "__main__":
    main()
