# TripFinder

Enter a budget and a trip type. TripFinder finds destinations, prices real flights and hotels,
ranks the trips by value, and emails you an Excel plan, a one-page PDF and charts.

Advanced Analytics group project: Carter Koshar (Tasks 1-3) and Will (Tasks 4-6). Task 7 is shared.

## Files

| File | What it is |
|---|---|
| `TripFinder.ipynb` | The program. One section per task, in the same order and with the same step numbers as the proposal. Run every cell top to bottom. |
| `watch.py` | Task 7 daily price check. A separate script because the scheduler runs it on its own. |
| `Trip Plan Template.xlsx` | Excel template Will built for Task 6. |
| `Trip Summary Form.pdf` | Fillable one-page PDF form for Task 6. |
| `config.json` | SerpApi key and Gmail address (kept off GitHub). |
| `gmail_password.txt` | Gmail app password (kept off GitHub). |
| `cache/` | Saved API responses (created on the first run). |
| `Trips/<run folder>/` | Everything one run produces (created on each run). |
| `price_history.csv`, `watch_list.csv` | Built up over time by the program. |
| `_old_version/` | The earlier multi-file `.py` version and its sample-data test run. Not used. Delete it once the notebook is working for both of you. |

**Hand-off contract.** Tasks 1 to 3 write `trip_settings.json`, `candidates.csv`, `hotels.csv` and
`flights_all.csv` to the run folder. Tasks 4 to 7 read only those files.

## Setup

1. Get a free SerpApi key at serpapi.com (250 searches a month; one full run uses about 16).
2. Fill in `config.json`:
   ```json
   { "serpapi_key": "YOUR_KEY", "gmail_address": "you@gmail.com" }
   ```
3. Put your Gmail **app password** in `gmail_password.txt`, as in class.
4. Open `TripFinder.ipynb` with the course virtual environment and run all cells.

API responses are saved in `cache/` for 24 hours, so rerunning the same search uses no API calls.
**Presentation backup:** if `config.json` has no API key, the notebook uses the saved responses in
`cache/` no matter how old they are, so the demo works offline once you've done one real run.

## Price watch (Task 7)

At the end of the notebook you can pick one of the top 3 trips and set a target price.
To check those trips every morning at 7:00 a.m. on a Mac, run `crontab -e` and add this line:

```
0 7 * * * cd "/full/path/to/TripFinder" && /full/path/to/.venv/bin/python watch.py >> watch_log.txt 2>&1
```

On Windows, use Task Scheduler to run the same command daily.

## Changes from the proposal

These came from checking the SerpApi docs and testing:

- **Explore has no `end_date`.** The end date is the start date plus the user's nights.
- **Explore's `hotel_price` is not documented.** We treat it as a nightly rate, use 0 when it's
  missing, and Task 3 replaces it with real Google Hotels prices anyway.
- **Hotel results have no `link` field.** We build a Google Travel search link for the hotel.
- **The 4.0-star filter** is `rating=8` in the Google Hotels API.
- **Explore only searches the next 6 months.** Task 1 now rejects months further out.
- **The regression adds destination dummy variables** (like the `male` and `smoke` dummies in
  Data Analysis Part 6). Without them, short routes such as Miami always looked "underpriced"
  just because they're short. Now each flight is compared to flights on the same route.
- **Excel input order** is B3 budget, B4 trip type, B5 month, B6 nights, B7 home airport and
  B8 travelers, so the formula `=J12/$B$8` divides by travelers.
- **The PDF has four finding fields** (`Finding1` to `Finding4`), one finding per line, because a
  single PDF field doesn't wrap text.
- **`watch.py` never shows pop-ups**, because it runs unattended. It prints to `watch_log.txt`.

- **Google Flights prices are the total for all travelers.** Checked on the first live run: one
  adult DEN to LAX was $118 and two adults were $236. Task 3 divides by travelers to get the
  per-person price.
- **Destinations stay in Google's order.** Explore lists the best matches for the trip type first.
  Sorting by price (the original Step 9b) let cheap cities that don't fit the trip type win.
- **Vacation rentals and hostels are skipped** in Task 3. A rental with 8 reviews and a 5.0 rating
  isn't a fair comparison with hotels.
- **Hotel searches are cached by destination, not airport,** because two destinations can share an
  airport (Miami and Fort Lauderdale both use MIA).
