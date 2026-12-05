# TripFinder

TripFinder discovers destinations, estimates airfare and hotel costs, ranks packages within a party budget, and builds an Excel plan and one-page PDF. Gmail delivery and daily price watch are optional.

Advanced Analytics final group project. Carter Koshar owns Tasks 1–3, Will owns Tasks 4–6, and Task 7 is shared.

Run the notebook's step cells from top to bottom. The presentation deck is saved as TripFinder Presentation.pptx.

## Setup on Windows and Mac

Use the Python virtual environment provided for the course. It already contains or was set up with the course copy of analyticskit. Open a terminal in the project directory and substitute that environment's actual path in the commands below. Install missing public dependencies with requirements.txt using that same interpreter. If the analyticskit import fails, use the course's installation materials for the course copy. The notebook uses its input dialogs, PDF form filler and email attachment helper.

**Windows PowerShell**

~~~powershell
git clone https://github.com/ckoshar/group-project.git
Set-Location group-project
$tripPython = 'C:\path\to\course-venv\Scripts\python.exe'
& $tripPython -m pip install -r requirements.txt
& $tripPython -c "import sys, tkinter, analyticskit; print(sys.executable)"
if (-not (Test-Path config.json)) { Copy-Item config.example.json config.json }
~~~

If config.json already exists, skip the copy command. Open TripFinder.ipynb in VS Code or the course's notebook interface and select the same course Python interpreter as the kernel.

**Mac Terminal**

~~~sh
git clone https://github.com/ckoshar/group-project.git
cd group-project
trip_python="/full/path/to/course-venv/bin/python"
"$trip_python" -m pip install -r requirements.txt
"$trip_python" -c "import sys, tkinter, analyticskit; print(sys.executable)"
cp -n config.example.json config.json
~~~

Use the course's desktop Python installation with Tk support for the analyticskit dialogs. Run the notebook from the project directory so it can find both templates. Confirm the kernel path with import sys followed by print(sys.executable).

## Local credentials and execution

1. Open the ignored local config.json. If it is empty, copy in the JSON structure from config.example.json. Enter the real key as the serpapi_key value, save, and restart the notebook kernel. The configuration cell prints whether a key is configured. Task 2 reports whether SerpApi accepted it.
2. For optional email, set `gmail_address` and put that account's Gmail app password in `gmail_password.txt` in the project directory. Gmail app passwords require 2-Step Verification and may be restricted by the account administrator. Keep both credential files local and keep `config.example.json` as placeholders. [Google account instructions](https://support.google.com/accounts/answer/185833).
3. Run the notebook top to bottom. Enter the **total budget for everyone**, a travel month, nights and the adult traveler count. Enter a recipient only when you want the notebook to attempt delivery.
4. Find `Trip Plan.xlsx`, `Trip Plan.pdf`, `email_body.txt` and available charts in the new `Trips/` run folder. Task 6 saves the reports before contacting Gmail and names the failed stage in its output. SMTP 250 means Gmail accepted the message for delivery.
5. To register a price watch, enter a recipient in Task 1 and select an eligible recommendation in Task 7. Enter a positive target below the original package estimate for the whole party. Eligibility requires identifiable outbound and return flights and a hotel property.

Tasks 1–3 save trip_settings.json, candidates.csv, hotels.csv and flights_all.csv in each run folder. Tasks 4–7 consume those files and write ranked_trips.csv, analysis_results.json and the reports. Start a fresh run to use the revised hand-off schemas. The watcher uses watch_list_v2.csv and price_history_v2.csv. Legacy CSVs lack the itinerary identifiers needed for comparison, so add legacy watches again through the notebook.

### Offline classroom rehearsal

Complete a live rehearsal first using the exact origin, trip type, month, total budget, nights and party size planned for class. Note the inputs and retain the ignored cache directory. Close the notebook kernel, blank only serpapi_key in your local config, and repeat those inputs while the cached travel dates are still in the future. With a key, the local cache lasts 24 hours. With a blank key, matching cache entries can be reused after 24 hours. Cached results are historical search quotes and never create new dated price-history observations. Leave the recipient blank for an offline run.

Task 2 reports configuration errors, HTTP/API failures, unexpected responses and the count removed by each local filter. It checks the airfare-capped search first and can retry once without the cap. Task 4 applies the full trip budget using the flight and hotel quotes. The notebook still builds a summary when there are no complete or affordable packages. If PDF filling reports a repaired cross-reference in the provided template, check that the generated form opens and displays its populated fields. If Gmail fails, check the local address and app password, account restrictions, and network access to smtp.gmail.com port 465. Open the workbook in Excel to recalculate the editable formulas.

The Explore shortlist keeps Google's destination order after validation and deduplication. Its interest code is a discovery hint. A beach package also needs a hotel that reports beach access. The hotel cache includes the destination, country, dates, room occupancy and any amenity filter. TripFinder checks hotel coordinates against the Explore destination center within 35 km, which allows nearby municipalities in the same travel area. The notebook and watcher both exclude properties marked as vacation rentals and names containing "hostel".

New cache entries retain the coordinates and beach-access evidence used for validation. Older entries can lack those fields. Run a fresh rehearsal while connected before relying on a cache for an offline demonstration.

## Price definitions and live verification

All values are USD. Package estimates cover flights and accommodation only. Activities, ground transportation, food and other expenses are excluded. Ski-resort proximity is unverified. Cost per person divides the package total by travelers. Remaining budget is the party budget minus the package total. The workbook's flight_price column is per person. Its flight_total and hotel_total columns are party totals. The hotel price_per_night column is the average per room per night across the modeled rooms. The watch threshold is a party total.

**Flights.** The Flights API documents the adults input and examples contain numeric price fields. The examples do not establish the price unit for multiple adults. The default searches one adult and scales the returned quote for the party. It labels this a one-adult estimate. Explore is also searched for one adult and its fallback remains an indicative estimate for different search dates or trip lengths. Google Flights outbound results can be provisional. The notebook follows the lowest listed outbound option's departure_token and uses the lowest returned price for that selected outbound and return. Even a selected itinerary quote requires a checkout availability check. OLS uses outbound-stage Google Flights quotes per traveler and measures outbound stops and duration. Potential deals are sample observations at least 15% below the fitted price. [Google Flights API](https://serpapi.com/google-flights-api), [Flights results and samples](https://serpapi.com/google-flights-results), [Google Travel Explore API](https://serpapi.com/google-travel-explore-api).

On Carter's first live DEN–LAX check, the one-adult fare was $118 and the two-adult fare was $236. The default remains a labeled one-adult estimate until the fare basis is confirmed against checkout. To verify it, pin the same future outbound and return flight numbers, dates, cabin, currency and locale. Compare searches for one and two adults with the matching checkout totals and per-traveler breakdown. Set flight_price_basis to party if the returned unit matches the cart total, or per_person if it matches the per-traveler figure.

**Hotels.** Google Hotels accepts adults and children and exposes both nightly and stay rates. The search documents an adult occupancy input and provides no hotel room-count parameter. TripFinder asks separately for one or two adults per room as required. It pairs adults into double rooms and adds one single room for an odd traveler count. For mixed occupancy it matches both searches by property token. It prefers the quoted stay total for each room, or multiplies the nightly quote by nights when the stay total is missing. It uses the after-tax-and-fee field when present. Multiple rooms at a given rate, room type, taxes and fees still need checkout verification. [Google Hotels API](https://serpapi.com/google-hotels-api), [Hotel property results and samples](https://serpapi.com/google-hotels-properties).

To validate hotel occupancy live, run adults=1 and adults=2 for the same dates, property, currency and locale. Compare rate_per_night.extracted_lowest and total_rate to the same room and rate plan at checkout. Then confirm the real price and inventory for a two-room, four-adult booking. A room can have the same or a different nightly quote depending on occupancy and provider.

## Daily price watch at 7:00 a.m.

The watcher uses live requests and matches the selected outbound and return flights, exact property, dates, occupancy and flight price basis. It skips unavailable options. It checks for a total strictly below the target and records an alert only after Gmail accepts the message. The history chart requires at least two observation dates for the same itinerary and room plan.

### Windows Task Scheduler

Use the actual course environment path printed by `sys.executable`. Replace the example project path `C:\Projects\group-project` below with the absolute path to your clone.

1. Open **Task Scheduler** and choose **Create Task**. Name it **TripFinder Price Watch**. Use the Windows account that can read the project and course environment and write to the project directory. Leave **Run with highest privileges** unchecked. For unattended runs, select **Run whether user is logged on or not**, leave **Do not store password** unchecked, and provide the Windows account password when prompted. The task needs network access to SerpApi (HTTPS port 443) and Gmail (SMTP port 465).
2. Under **Triggers → New**, choose **On a schedule → Daily**, set **Start** to the next applicable day at **7:00:00 AM**, set **Recur every** to **1 day**, and leave the trigger enabled. This uses the computer's local time.
3. Under **Actions → New**, choose **Start a program**. Fill in these three fields.

   | Field | Value |
   | --- | --- |
   | Program/script | Full path to the course environment's python.exe, for example C:\path\to\course-venv\Scripts\python.exe |
   | Add arguments | "C:\Projects\group-project\watch.py" |
   | Start in | C:\Projects\group-project |

4. Under **Settings**, select **Run task as soon as possible after a scheduled start is missed**. For the already-running rule choose **Do not start a new instance**. Review **Conditions** for AC power and whether this computer should wake to run the task.
5. Before registering a real watch, save the scheduled task and choose **Run** once with no `watch_list_v2.csv` present. Confirm **Last Run Result** is `0x0` and `watch_log.txt` ends with `No current watch list` and `Alerts accepted: 0`. This smoke test uses no API credits and sends no mail. Inspect the log again after the first scheduled run with a real watch. [Microsoft action settings](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtaskaction), [Microsoft instance settings](https://learn.microsoft.com/en-us/windows/win32/taskschd/taskschedulerschema-multipleinstancespolicy-settingstype-element).

### Mac cron

Run crontab -e and add the following entry with your actual environment and project paths. The Mac must be awake at the scheduled time.

~~~cron
0 7 * * * "/full/path/to/course-venv/bin/python" "/full/path/to/group-project/watch.py"
~~~

The script writes watch_log.txt next to itself. If a process was forcibly stopped and left a watch_list.lock or price_history.lock, confirm no TripFinder process is active before removing that lock. After an interruption during SMTP submission, check the Gmail sent folder before retrying the watch. SMTP acceptance and the local status write are separate operations.

## Offline tests

Run the following from the project directory using the same interpreter as the notebook. The suite uses synthetic routes, fares, hotels and recipients, with mocked APIs and email operations.

~~~powershell
& $tripPython -m unittest -v test_tripfinder
~~~

~~~sh
"$trip_python" -m unittest -v test_tripfinder
~~~
