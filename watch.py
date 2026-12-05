# =============================================================================
# watch.py - Task 7: Price Watch (Shared: Carter Koshar and Will)
# =============================================================================
# Runs every morning at 7:00 a.m. For each trip on watch_list.csv (added at the
# end of TripFinder.ipynb) it re-checks flight and hotel prices, adds them to
# price_history.csv, and emails an alert when the total drops below the target.
#
# This is a .py file (not part of the notebook) because the scheduler runs it on
# its own. It never shows pop-ups, because nobody is at the computer; it prints
# to watch_log.txt instead.
#
# Schedule on Mac: run  crontab -e  and add this line:
#   0 7 * * * cd "/full/path/to/TripFinder" && /full/path/to/.venv/bin/python watch.py >> watch_log.txt 2>&1
# On Windows, use Task Scheduler to run the same command daily at 7:00 a.m.
# =============================================================================

import os
import json
import math
import datetime as dt
import requests
import smtplib
from email.message import EmailMessage

import pandas as pd

# Folder that holds watch.py, config.json, watch_list.csv and price_history.csv
directory = os.getcwd() + '/'

print(f'\n===== TripFinder price watch: {dt.datetime.now():%Y-%m-%d %H:%M} =====')

# Load the SerpApi key and Gmail address from config.json
with open(directory + 'config.json') as f:
    config = json.load(f)
serpapi_key = config['serpapi_key'].strip()
gmail_address = config['gmail_address'].strip()


# Same API call as get_serpapi() in Task 2, but with no cache: we always want today's price
def get_serpapi(params):
    params['api_key'] = serpapi_key
    try:
        response = requests.get('https://serpapi.com/search', params=params)
    except:
        print('  Could not reach SerpApi.')
        return None
    if response.status_code != 200:
        print('  API error:', response.text[:300])
        return None
    return response.json()


# Same Gmail steps as send_email() in Task 6
def send_email(to_address, subject, body):
    gmail_password = open(directory + 'gmail_password.txt').read().strip()
    message = EmailMessage()
    message['From'] = gmail_address
    message['To'] = to_address
    message['Subject'] = subject
    message.set_content(body)
    mail_server = smtplib.SMTP_SSL('smtp.gmail.com')
    mail_server.login(gmail_address, gmail_password)
    mail_server.send_message(message)
    mail_server.quit()


# ---------------- Carter: re-check prices on a schedule ----------------

# Step 4: Read watch_list.csv
if os.path.exists(directory + 'watch_list.csv') == False:
    print('No watch_list.csv yet. Add a trip at the end of TripFinder.ipynb.')
    raise SystemExit
watch_list = pd.read_csv(directory + 'watch_list.csv')
today = dt.date.today().isoformat()

for index, trip in watch_list.iterrows():

    # Step 5: Skip trips that already sent an alert or whose start date has passed
    if trip['alerted'] == True or trip['start_date'] < today:
        continue

    print(f"Checking {trip['destination']} ({trip['start_date']} to {trip['end_date']})...")
    travelers = int(trip['travelers'])
    nights = int(trip['nights'])

    # 5a. Google Flights (round trip)
    flights = get_serpapi({
        'engine': 'google_flights',
        'departure_id': trip['home_airport'],
        'arrival_id': trip['airport_code'],
        'outbound_date': trip['start_date'],
        'return_date': trip['end_date'],
        'type': 1,
        'adults': travelers,
        'currency': 'USD'
    })

    # 5b. Google Hotels (4.0 stars and up)
    hotels = get_serpapi({
        'engine': 'google_hotels',
        'q': f"{trip['destination']}, {trip['country']} hotels",
        'check_in_date': trip['start_date'],
        'check_out_date': trip['end_date'],
        'adults': travelers,
        'currency': 'USD',
        'rating': 8
    })

    if flights is None or hotels is None:
        print('  API call failed. Will try again tomorrow.')
        continue

    # Cheapest round-trip flight (the price is the total for all travelers)
    flight_total = None
    for option in flights.get('best_flights', []) + flights.get('other_flights', []):
        if option.get('price') is not None:
            if flight_total is None or option['price'] < flight_total:
                flight_total = option['price']

    # Nightly price of every hotel that has one; use the same hotel as the plan if it is still listed
    hotel_prices = []
    same_hotel_price = None
    for hotel in hotels.get('properties', []):
        price = hotel.get('rate_per_night', {}).get('extracted_lowest')
        # Same rule as Task 3: skip vacation rentals and hostels
        if price is None or hotel.get('type') != 'hotel' or 'hostel' in hotel.get('name', '').lower():
            continue
        hotel_prices.append(price)
        if hotel.get('name') == trip['hotel_name']:
            same_hotel_price = price

    if flight_total is None or len(hotel_prices) == 0:
        print('  No prices today. Will try again tomorrow.')
        continue

    # If the planned hotel is gone, use the cheapest hotel instead
    if same_hotel_price is None:
        same_hotel_price = min(hotel_prices)

    # Step 6: Recalculate the total with the same formulas as Task 4 ...
    rooms = math.ceil(travelers / 2)
    hotel_total = same_hotel_price * nights * rooms
    new_total = flight_total + hotel_total
    print(f"  New total ${new_total:,.0f} (was ${trip['original_total']:,.0f}, target ${trip['target']:,.0f})")

    # ... and append it to price_history.csv (same est_total formula as Task 3, so the trend chart lines up)
    median_night = pd.Series(hotel_prices[:5]).median()
    history = pd.DataFrame([{
        'run_id': trip['run_id'],
        'destination': trip['destination'],
        'start_date': trip['start_date'],
        'end_date': trip['end_date'],
        'flight_price': round(flight_total / travelers, 2),
        'hotel_median_price_night': median_night,
        'est_total': round(flight_total + median_night * nights, 2),
        'searched_on': today
    }])
    history.to_csv(directory + 'price_history.csv', mode='a', header=False, index=False)

    # ---------------- Will: send the alert ----------------

    # Step 8: Compare the new total to the target
    if new_total < trip['target']:

        # Step 9: Email the old price, new price, savings and booking links
        flights_link = (f"https://www.google.com/travel/flights?q=Flights+from+{trip['home_airport']}"
                        f"+to+{trip['airport_code']}+on+{trip['start_date']}+through+{trip['end_date']}")
        hotel_link = 'https://www.google.com/travel/search?q=' + f"{trip['hotel_name']} {trip['destination']}".replace(' ', '+')

        subject = f"Price drop: {trip['destination']} is now ${new_total:,.0f}"
        body = f"""Good news!

Your watched trip to {trip['destination']} ({trip['start_date']} to {trip['end_date']})
dropped below your ${trip['target']:,.0f} target.

  Old price:  ${trip['original_total']:,.0f}
  New price:  ${new_total:,.0f}   (flights ${flight_total:,.0f} + hotel ${hotel_total:,.0f})
  You save:   ${trip['original_total'] - new_total:,.0f}

Book the flights:  {flights_link}
Book the hotel:    {hotel_link}

- TripFinder price watch
"""
        try:
            send_email(trip['email'], subject, body)
            print('  Price drop! Alert emailed to', trip['email'])

            # Step 10: Mark the trip as alerted so it doesn't email again tomorrow
            watch_list.loc[index, 'alerted'] = True
        except Exception as e:
            print('  Price drop found, but the email failed:', e)

# Save the updated watch list
watch_list.to_csv(directory + 'watch_list.csv', index=False)
print('Done.')
