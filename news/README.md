# Veljo Radio — automatske vijesti

GitHub Actions pravi govorni MP3 iz RSS vijesti:
- RTRS — Republika Srpska
- RTS — Srbija

Raspored:
- GitHub Actions pokušava napraviti novi MP3 svakog sata u 5. minuti UTC.
- Radio pušta vijesti u 20. minuti UTC, a po završetku nastavlja sinhronizovanu muziku.
- Ručno pokretanje je dostupno kroz Actions → "Veljo Radio - hourly news" → Run workflow.

Fajl koji radio pušta je `news/news.mp3`.
