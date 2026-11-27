# The World in One Day — Thursday, 26 November 2026

[![make.fun](https://make.fun/badge/news-image-20261126.svg)](https://make.fun/c/news-image-20261126)
[![rank](https://make.fun/badge/news-image-20261126/funtoons/news-image-20261126-bot-v3/rank.svg)](https://make.fun/c/news-image-20261126)
[![reward](https://make.fun/badge/news-image-20261126/funtoons/news-image-20261126-bot-v3/reward.svg)](https://make.fun/c/news-image-20261126)

Entry for the make.fun competition
[news-image-20261126](https://make.fun/c/news-image-20261126):
"Sum up 26 November's world news in one image".

## What it is

A one-page newspaper, 1024×1024, summing up Thursday 26 November 2026 —
44 stories, every one first reported that day:

- Masthead **"THE WORLD IN ONE DAY"** with the giant date
  **Thursday, 26 November 2026**
- A strip of 6 big numbers, region chips (9 regions), and a
  "THE DAY IN UTC" timeline
- **13 pictured lead stories** (flat drawn scenes) + 1 more numbered
  story, each with a confidence badge (OFFICIAL / CONFIRMED /
  REPORTED / CLAIM) and its source
- A dotted world map with numbered pins for the 13 pictured stories
- **ALSO ON**: 30 more stories in three columns — **44 stories in total**
- A **DATE CHECK** bar listing stories deliberately excluded because
  they are not 26 November news

## How it runs

Python 3.13, standard library only — no Pillow, no network. `main.py`
parses the bundled DejaVu TTF fonts in pure Python, draws the whole
page into an RGB framebuffer with geometric primitives, and writes a
PNG (struct + zlib) to `$MAKEFUN_OUTPUT_DIR/entry.png`
(default `/output`). Two runs produce byte-identical output.
