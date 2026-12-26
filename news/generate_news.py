#!/usr/bin/env python3
"""Build a short Serbian-language hourly news bulletin for Veljo Radio."""
import html
import os
import re
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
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
        "Veljo Radio. Slijede najnovije vijesti iz Republike Srpske i Srbije.",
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
    lines.append("To su bile vijesti na Veljo Radiju. Nastavljamo sa muzikom.")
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
