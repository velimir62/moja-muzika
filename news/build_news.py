#!/usr/bin/env python3
"""Build a Serbian-only news bulletin: headline clips, with clean silent gaps."""
import asyncio
import html
import re
import subprocess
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
            "No fresh headlines could be read; existing news.mp3 is left untouched. "
            + "; ".join(errors)
        )

    # No intro, no regional announcements, no outro. Each headline is synthesized
    # independently so a TTS glitch cannot contaminate the middle/end of one long utterance.
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT.parent) as work:
        workdir = Path(work)
        clips = []
        for index, (_region, title) in enumerate(unique, start=1):
            clip = workdir / f"headline-{index:02d}.mp3"
            asyncio.run(make_speech(title.rstrip(".!? ") + ".", clip))
            if not clip.exists() or clip.stat().st_size < 2000:
                raise RuntimeError(f"TTS nije napravio ispravan snimak naslova {index}; stari MP3 ostaje.")
            clips.append(clip)

        silence = workdir / "silence.mp3"
        run_ffmpeg([
            "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
            "-t", "0.7", "-codec:a", "libmp3lame", "-q:a", "9", str(silence)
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
        if not temp_output.exists() or temp_output.stat().st_size < 5000:
            raise RuntimeError("Završni MP3 nije ispravan; stari fajl ostaje.")
        temp_copy = OUT.with_suffix(".new.mp3")
        temp_copy.write_bytes(temp_output.read_bytes())
        temp_copy.replace(OUT)

    print(f"Created {OUT} ({OUT.stat().st_size} bytes) with {len(unique)} separate Serbian headline clips.")
    for region, title in unique:
        print(f"- [{region}] {title}")


if __name__ == "__main__":
    main()
