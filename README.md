# Remote job eligibility pilot (Lebanon)

This is the first practical step of my final-year project, *Finding Work Without Leaving: A Location-Aware Job Intelligence System for Tech Graduates, with Lebanon as a Case Study* (BEng Computer Systems Engineering, Queen Mary University of London).

Remote job boards say a job is "remote", but many remote jobs are only open to people in certain countries or time zones. This pilot measures how big that problem is for a graduate in Lebanon. It:

1. collects current postings from two public job APIs, Remotive and Himalayas;
2. keeps tech roles and removes duplicates (the same title and company on both boards);
3. labels each posting **open**, **closed** or **unclear** for someone in Lebanon, using simple rules that always record the evidence they used;
4. writes a summary table, a chart, a log of the run, and a random sample of 50 decisions to check by hand.

It is the rule-based baseline for the project's eligibility engine. Later versions add a trained classifier that can also say "unclear" when it is not sure (a reject option).

## Running it

You need Python 3.9 or newer. Nothing else has to be installed. To also get the chart, run `pip install matplotlib` first.

Open a terminal in this folder and run:

```
python pilot_eligibility.py
```

(On Windows, `py pilot_eligibility.py` also works. On a Mac, you may need `python3`.)

It takes about a minute. Remotive is called once and Himalayas about 25 times, with a pause between calls. Downloads are saved for the day in `data/raw/`, so running it again the same day does not call the APIs again. Use `--refresh` to force a new download.

Other options:

| Option | What it does |
|---|---|
| `--all-jobs` | keep every category, not just tech roles |
| `--max-himalayas 300` | fetch fewer (or more) Himalayas jobs; the default is 500 |
| `--sample 30` | put 30 postings in the spot-check file instead of 50 |
| `--score FILE` | score a spot-check file after you have labelled it (see below) |

## What you get

Results that are safe to share go into `results/`:

| File | Contents |
|---|---|
| `summary_<date>.md` | counts and percentages per source and decision, ready to quote |
| `pilot_<date>.png` | stacked bar chart of open, closed and unclear (needs matplotlib) |
| `run_log_<date>.txt` | what was fetched and when, and any errors |
| `spot_check_<date>_score.md` | how often the rules agreed with the hand check (after `--score`) |

The job data itself stays in `data/`, which is not shared:

| File | Contents |
|---|---|
| `data/raw/` | the day's downloads from both APIs |
| `data/pilot_<date>.csv` | every posting with its decision, reason and evidence |
| `data/spot_check_<date>.csv` | a random sample of 50 decisions to check by hand |

## Checking the rules by hand

The summary only shows what the rules decided. To find out how often they are right:

1. Open `data/spot_check_<date>.csv` in Excel or Google Sheets.
2. For each row, open the `url`, read the advert, and type **open**, **closed** or **unclear** in the `your_label` column. Judge it as a person in Lebanon would, and do not look at the rules' `decision` first. You can label fewer than 50; only labelled rows are scored.
3. Save it as a CSV again (in Excel, choose *CSV UTF-8*).
4. Run:

```
python pilot_eligibility.py --score data/spot_check_<date>.csv
```

This prints and saves (as `results/spot_check_<date>_score.md`):

- how often the rules agreed with you, with a 95% confidence interval;
- a table of what the rules said against what you said;
- how often the rules gave a firm answer (coverage), and how often they were right when they did.

## How the rules decide

The rules are checked in this order. The first one that applies wins.

| Posting says | Decision |
|---|---|
| worldwide, anywhere, global (Himalayas: no location listed) | open |
| Lebanon, or a region that includes it (EMEA, MENA, Middle East) | open |
| …but a time-zone range that leaves out UTC+2 and UTC+3 | closed |
| …but the advert text says "authorised to work in the US", "must be based in the UK" and similar | unclear |
| only countries or regions that do not include Lebanon (USA, Europe, LATAM…) | closed |
| …but a time-zone range that does include UTC+2 or UTC+3 | unclear |
| no place, only a time-zone range | open if it covers UTC+2 or UTC+3, otherwise closed |
| "Asia" (usually means Asia-Pacific) | unclear |
| anything else, or nothing | unclear |

Lebanon is UTC+2 in winter and UTC+3 in summer. A single named time zone such as "CET" counts as that zone ±3 hours (change this with `--tz-window`). To try another country, add it to `PROFILES` at the top of the script and run with `--country`.

## Limits

- The rules only read the location fields and look for a few phrases in the advert. Restrictions written in other ways are missed, which is why the hand check matters.
- The tech filter uses each board's own category, and the job title when there is no category. It is approximate.
- Remotive shows jobs 24 hours late, and its public API returned only 12 postings on 14 December 2026, so Himalayas supplies almost all of the sample. The pilot reads only the newest 500 Himalayas jobs. It is a snapshot of one day, not the whole market.

## Tests

```
python -m unittest test_pilot.py
```

The tests check the rules on typical location texts from both boards.

## Data sources and terms

Job data comes from the public APIs of [Remotive](https://remotive.com) and [Himalayas](https://himalayas.app). Remotive asks for no more than four calls a day, so this script calls it once and keeps the download for the day.

The `data/` folder (the raw downloads and the per-job files) is kept out of this repository (see `.gitignore`), because the job data belongs to the boards. Only the code and the `results/` folder (summaries, chart and log) are shared.

The pilot uses only public job adverts. It collects no personal data and involves no human participants.

## AI use

This code was generated with Claude (Anthropic) and run by me. This is declared in the Generative AI statement of my progress report.
