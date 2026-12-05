# =============================================================================
# watch.py - Task 7: Price Watch (Shared: Carter Koshar and Will)
# =============================================================================
# Run daily at 7:00 a.m. with the course Python environment (see README.md).
# Files are resolved relative to this script, including when started by a scheduler.

import datetime as dt
from contextlib import redirect_stdout
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote_plus

import pandas as pd

from tripfinder import (
    WATCH_COLUMNS, WATCH_KEY, WATCH_SEARCH_COLUMNS, costs, file_lock, flight_label, flight_options, history_row,
    hotel_options, load_config, number, read_csv, room_plan, round_trip_quote, same_rows,
    save_history, search, setting, smtp_send, write_atomic,
)

DIRECTORY = Path(__file__).resolve().parent


def add_watch(directory, row):
    path = Path(directory) / 'watch_list_v2.csv'
    with file_lock(directory, 'watch_list.lock') as acquired:
        if not acquired:
            return 'Price watch is busy. Retry after the current check finishes.'
        current = read_csv(path, WATCH_COLUMNS)
        if same_rows(current, row, WATCH_KEY).any():
            return 'This trip is already on the watch list for this email address.'
        updated = pd.concat([current, pd.DataFrame([row])], ignore_index=True)
        write_atomic(path, lambda temp: updated.reindex(columns=WATCH_SEARCH_COLUMNS).to_csv(temp, index=False))
    return f"Watching {row['destination']} below ${row['target']:,.2f}."


def send_alert(directory, config, trip, prices):
    # Step 9 (Will): Email the quote, savings and search links.
    total = prices['total_cost']
    message = EmailMessage()
    message['To'] = trip['email']
    message['Subject'] = f"Price watch: {trip['destination']} quote ${total:,.2f}"
    route = f"Flights from {trip['home_airport']} to {trip['airport_code']}"
    dates = f"{trip['start_date']} through {trip['end_date']}"
    flights = 'https://www.google.com/travel/flights?q=' + quote_plus(f'{route} {dates}')
    hotel = 'https://www.google.com/travel/search?q=' + quote_plus(
        f"{trip['hotel_name']} {trip['destination']} {trip['country']}")
    message.set_content(
        f"{trip['destination']} ({dates}) is below your ${trip['target']:,.2f} target.\n"
        f"Original estimate: ${trip['original_total']:,.2f}\n"
        f"New estimate: ${total:,.2f} (flights ${prices['flight_total']:,.2f}, "
        f"hotel ${prices['hotel_total']:,.2f})\n"
        f"Difference: ${trip['original_total'] - total:,.2f}\n"
        f"Flight basis: {flight_label(trip['flight_basis'])}. Verify final prices and availability.\n"
        f"Flights: {flights}\nHotel: {hotel}\n"
    )
    return smtp_send(directory, config, message)


def check_watches(directory=DIRECTORY, fetch=None, notify=send_alert):
    directory = Path(directory)
    config = load_config(directory)
    api_key = setting(config, 'serpapi_key')
    path = directory / 'watch_list_v2.csv'
    if not path.is_file():
        print('No current watch list. Add a trip at the end of TripFinder.ipynb.')
        return 0
    if fetch is None:
        if not api_key:
            print('Price watch skipped: no SerpApi key in config.json.')
            return 0

        def fetch(params):
            return search(params, api_key)

    with file_lock(directory, 'watch_list.lock') as acquired:
        if not acquired:
            print('Another price-watch operation is active.')
            return 0
        # Steps 4-5 (Carter): Load pending, future watches.
        trips = read_csv(path, WATCH_COLUMNS)
        if trips.empty:
            print('No valid watch entries.')
            return 0
        trips['email'] = trips['email'].astype('string').str.strip().str.casefold()
        trips['alerted'] = trips['alerted'].astype(str).str.casefold().isin(('true', '1'))
        trips = trips.sort_values('alerted', ascending=False, kind='stable').drop_duplicates(WATCH_KEY)
        today = dt.date.today()
        sent = 0
        for index, trip in trips.iterrows():
            try:
                start = dt.date.fromisoformat(trip['start_date'])
                end = dt.date.fromisoformat(trip['end_date'])
                travelers, rooms, nights = (int(trip[key]) for key in ('travelers', 'rooms', 'nights'))
            except (TypeError, ValueError, OverflowError):
                continue
            if (trip['alerted'] or start < today or not 1 <= travelers <= 6
                    or nights < 1 or nights != (end - start).days
                    or rooms != sum(room_plan(travelers).values())):
                continue
            if any(pd.isna(trip[key]) for key in WATCH_KEY):
                continue
            if trip['flight_basis'] not in ('single_adult', 'party', 'per_person'):
                continue
            target = number(trip['target'], 0.01)
            original = number(trip['original_total'], 0.01)
            if target is None or original is None or target >= original:
                continue

            # Steps 5a-b: Recheck both sets of flight segments and the hotel property.
            flights = flight_options(trip, travelers, trip['flight_basis'], fetch)
            flight = next((row for row in flights if row['flight_id'] == trip['flight_id']
                           and row['flight_fresh']), None)
            if flight is None:
                print('Watched flight option unavailable today.')
                continue
            flight = round_trip_quote(trip, travelers, trip['flight_basis'], fetch,
                                      flight, trip['return_id'])
            if flight is None or not flight['flight_fresh']:
                print('Watched return option unavailable today.')
                continue
            hotels = hotel_options(trip, travelers, fetch, require_beach=trip.get('trip_type') == 'beach')
            hotel = next((row for row in hotels if row['hotel_id'] == trip['hotel_id']
                          and row['hotel_fresh']), None)
            if hotel is None:
                print('Watched hotel unavailable today.')
                continue

            # Step 6: Use the notebook's pricing and history definitions.
            prices = costs(flight['flight_total'], hotel['price_per_night'], travelers, nights, rooms)
            save_history(directory, [history_row({
                **trip, **prices, 'flight_price': flight['price_pp'],
                'price_per_night': hotel['price_per_night'],
            })])

            # Steps 8-10 (Will): Alert strictly below target. Persist success immediately.
            if prices['total_cost'] < target:
                if notify(directory, config, trip, prices):
                    trips.loc[index, 'alerted'] = True
                    write_atomic(path, lambda temp: trips.reindex(columns=WATCH_SEARCH_COLUMNS).to_csv(temp, index=False))
                    sent += 1
        return sent


if __name__ == '__main__':
    with (DIRECTORY / 'watch_log.txt').open('a', encoding='utf-8') as log, redirect_stdout(log):
        print(f'\n===== TripFinder price watch: {dt.datetime.now():%Y-%m-%d %H:%M} =====')
        print(f'Alerts accepted: {check_watches()}')
