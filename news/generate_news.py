#!/usr/bin/env python3
"""Build a short Serbian-language hourly news bulletin for Veljo Radio."""
import html
import os
import re
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

FEEDS = [
    ("Република Српска — РТРС", "https://www.rtrs.tv/vijesti/rss.php"),
    ("Србија — РТС", "https://www.rts.rs/vesti/rss.html"),
]
VOICE = "sr-RS-NicholasNeural"
OUT = Path("news/news.mp3")
MAX_PER_FEED = 4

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
    request = urllib.request.Request(url, headers={"User-Agent": "VeljoRadioNews/1.0"})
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

def serbian_news_date():
    now = datetime.now(ZoneInfo("Europe/Belgrade"))
    weekdays = ["ponedjeljak", "utorak", "srijedu", "četvrtak", "petak", "subotu", "nedjelju"]
    ordinals = {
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
    months = ["januara", "februara", "marta", "aprila", "maja", "juna",
              "jula", "avgusta", "septembra", "oktobra", "novembra", "decembra"]
    year_words = {
        2026: "dvije hiljade dvadeset šeste",
        2027: "dvije hiljade dvadeset sedme",
        2028: "dvije hiljade dvadeset osme",
        2029: "dvije hiljade dvadeset devete",
        2030: "dvije hiljade tridesete",
    }
    year = year_words.get(now.year, str(now.year))
    return (
        f"Veljo vijesti za {weekdays[now.weekday()]}, "
        f"{ordinals[now.day]} {months[now.month - 1]} {year} godine."
    )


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

    lines = [
        serbian_news_date(),
        " ",
    ]
    for label, stories in sections:
        lines.append(label + ".")
        for number, (title, summary) in enumerate(stories, 1):
            lines.append(f"Vijest {number}. {title}.")
            if summary:
                lines.append(summary[:550].rstrip(".") + ".")
        lines.append(" ")
    if errors:
        lines.append("Napomena: jedan izvor vijesti trenutno nije dostupan.")
    lines.append("Slušali ste vijesti na Veljo radiju.")
    text = " ".join(lines)
    subprocess.run(
        ["edge-tts", "--voice", VOICE, "--text", text, "--write-media", str(OUT)],
        check=True,
    )
    if not OUT.exists() or OUT.stat().st_size < 10000:
        raise RuntimeError("Generisani MP3 nije ispravan ili je premalen.")
    print(f"Uspješno napravljene vijesti: {OUT} ({OUT.stat().st_size} bajtova)")

if __name__ == "__main__":
    main()
