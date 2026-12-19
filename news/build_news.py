#!/usr/bin/env python3
"""Build a short Serbian-language hourly news bulletin as news/news.mp3."""
import asyncio
import html
import os
import re
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

FEEDS = [
    ("Republika Srpska", "https://www.rtrs.tv/vijesti/rss.php", 4),
    ("Srbija", "https://www.rts.rs/vesti/rss.html", 4),
]
OUT = Path("news/news.mp3")
VOICE = "sr-RS-NicholasNeural"
MAX_ITEMS = 7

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
        desc = clean(item.findtext("description") or item.findtext("{http://www.w3.org/2005/Atom}summary"))
        if title:
            result.append((region, title, desc[:380]))
        if len(result) >= limit:
            break
    return result

async def main():
    from edge_tts import Communicate

    news = []
    errors = []
    for region, url, limit in FEEDS:
        try:
            news.extend(read_feed(region, url, limit))
        except Exception as exc:
            errors.append(f"{region}: {exc}")

    # Remove duplicate headlines while preserving source order.
    seen = set()
    unique = []
    for region, title, desc in news:
        key = re.sub(r"\W+", "", title.casefold())
        if key not in seen:
            seen.add(key)
            unique.append((region, title, desc))
    unique = unique[:MAX_ITEMS]

    if not unique:
        raise RuntimeError("No fresh headlines could be read; existing news.mp3 is left untouched. " + "; ".join(errors))

    lines = ["Veljo Radio. Pregled najnovijih vijesti iz Republike Srpske i Srbije."]
    for region, title, desc in unique:
        lines.append(f"Vijesti iz {region}. {title}.")
        if desc and desc.casefold() not in title.casefold():
            lines.append(desc)
    lines.append("To je bio pregled vijesti na Veljo Radiju. Nastavljamo sa muzikom.")

    text = " ".join(lines)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".mp3", dir=OUT.parent, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        await Communicate(text, VOICE, rate="-8%", volume="+0%").save(str(temp_path))
        if not temp_path.exists() or temp_path.stat().st_size < 5000:
            raise RuntimeError("TTS nije napravio ispravan MP3; stari fajl nije promijenjen.")
        temp_path.replace(OUT)
    finally:
        if temp_path.exists():
            temp_path.unlink()
    print(f"Created {OUT} ({OUT.stat().st_size} bytes) with {len(unique)} headlines.")
    for region, title, _ in unique:
        print(f"- [{region}] {title}")

if __name__ == "__main__":
    asyncio.run(main())
\n# Workflow validation trigger.\n