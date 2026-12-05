"""Shared pricing, SerpApi and CSV helpers for the notebook and price watch."""

import datetime as dt
import hashlib
import json
import math
import re
import smtplib
import ssl
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote_plus

import pandas as pd
import requests

RESULT_KEYS = {
    'google_travel_explore': ('destinations',),
    'google_flights': ('best_flights', 'other_flights'),
    'google_hotels': ('properties',),
}
ITINERARY = ['destination', 'country', 'airport_code', 'start_date', 'end_date']
HISTORY_KEY = ['home_airport', *ITINERARY, 'travelers', 'rooms', 'nights',
               'hotel_id', 'flight_basis', 'flight_id', 'return_id']
HISTORY_COLUMNS = [*HISTORY_KEY, 'searched_on', 'flight_price', 'flight_total',
                   'price_per_night', 'hotel_total', 'total_cost', 'cost_per_person']
WATCH_KEY = [*HISTORY_KEY, 'email']
WATCH_COLUMNS = [*WATCH_KEY, 'run_id', 'hotel_name', 'original_total', 'target', 'alerted']
WATCH_SEARCH_COLUMNS = [*WATCH_COLUMNS, 'trip_type']
MAX_HOTEL_DISTANCE_KM = 35


@contextmanager
def file_lock(directory, filename):
    path = Path(directory) / filename
    try:
        with path.open('x'):
            pass
    except FileExistsError:
        yield False
        return
    try:
        yield True
    finally:
        path.unlink(missing_ok=True)


def read_json(path):
    try:
        result = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def load_config(directory):
    return read_json(Path(directory) / 'config.json')


def setting(config, key):
    value = config.get(key)
    value = value.strip() if isinstance(value, str) else ''
    return '' if value.startswith('YOUR_') else value


def number(value, minimum=0):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value >= minimum else None


def records(data, key):
    values = data.get(key) if isinstance(data, dict) else None
    return [item for item in values if isinstance(item, dict)] if isinstance(values, list) else []


def room_plan(travelers):
    # Quote each room occupancy separately. Example: 3 adults means one double and one single.
    return {adults: count for adults, count in ((2, travelers // 2), (1, travelers % 2)) if count}


def costs(flight_total, nightly, travelers, nights, rooms, budget=None):
    flight_total = round(flight_total, 2)
    hotel_total = round(nightly * nights * rooms, 2)
    total = round(flight_total + hotel_total, 2)
    return {'flight_total': flight_total, 'hotel_total': hotel_total, 'total_cost': total,
            'cost_per_person': round(total / travelers, 2),
            'budget_left': round(budget - total, 2) if budget is not None else None}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def cache_path(directory, params, context):
    public = {key: value for key, value in params.items() if key != 'api_key'}
    return Path(directory) / 'cache' / (fingerprint([2, public, context]) + '.json')


def write_atomic(path, write):
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        write(temp)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def usable(data, engine):
    if not isinstance(data, dict) or data.get('error'):
        return False
    metadata = data.get('search_metadata')
    if isinstance(metadata, dict) and metadata.get('status', 'Success') != 'Success':
        return False
    for result_key in RESULT_KEYS.get(engine, ()):
        for row in records(data, result_key):
            if engine == 'google_flights' and number(row.get('price'), 0.01) and records(row, 'flights'):
                return True
            if engine == 'google_travel_explore' and number(row.get('flight_price'), 0.01):
                airport = row.get('destination_airport')
                if isinstance(airport, dict) and airport.get('code') and row.get('start_date'):
                    return True
            if engine == 'google_hotels' and is_hotel(row):
                if hotel_rate(row, 'total_rate') is not None or hotel_rate(row, 'rate_per_night') is not None:
                    return True
    return False


def hotel_rate(hotel, key):
    rate = hotel.get(key)
    if not isinstance(rate, dict):
        return None
    return number(rate.get('extracted_after_taxes_fees'), 0.01) or number(
        rate.get('extracted_lowest'), 0.01)


def is_hotel(property_row):
    name = property_row.get('name')
    # Older sanitized cache entries omitted the property type.
    return (isinstance(name, str) and bool(name.strip()) and 'hostel' not in name.casefold()
            and property_row.get('type') in (None, 'hotel'))


def coordinates(row):
    gps = row.get('gps_coordinates')
    if not isinstance(gps, dict):
        return None
    try:
        lat, lon = float(gps['latitude']), float(gps['longitude'])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if -90 <= lat <= 90 and -180 <= lon <= 180:
        return lat, lon
    return None


def distance_km(first, second):
    lat1, lon1 = map(math.radians, first)
    lat2, lon2 = map(math.radians, second)
    a = (math.sin((lat2 - lat1) / 2)**2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2)**2)
    return 6371 * 2 * math.asin(min(1, math.sqrt(a)))


def beach_access(hotel):
    def labels(field):
        values = hotel.get(field)
        return {v.strip().casefold() for v in values if isinstance(v, str)} if isinstance(values, list) else set()

    return ('no beach access' not in labels('excluded_amenities')
            and bool(labels('amenities') & {'beach access', 'beachfront'}))


def explore_response_status(data, key, http_error):
    if not isinstance(data, dict):
        return ('api_error', 'The server returned no JSON error message.') if http_error else (
            'parsing_error', 'Expected a JSON object.')

    metadata = data.get('search_metadata')
    status = metadata.get('status') if isinstance(metadata, dict) else None
    error = data.get('error')
    if isinstance(error, str) and error:
        message = re.sub(r'(?i)(api_key\s*=\s*)[^&\s]+', r'\1[redacted]', error)
        for secret in sorted({key, quote_plus(key)} - {''}, key=len, reverse=True):
            message = message.replace(secret, '[redacted]')
        message = ' '.join(message.split())[:500]
        # SerpApi uses a top-level error even for successful searches with no results.
        if not http_error and status == 'Success' and 'hasn\'t returned any results' in error.lower():
            return 'empty', message
        return 'api_error', message
    if http_error or error or status not in (None, 'Success'):
        return 'api_error', 'SerpApi did not provide a readable error message.'
    if not isinstance(data.get('destinations'), list):
        return 'parsing_error', 'Expected a destinations list in the Explore response.'
    if not data['destinations']:
        return 'empty', 'Explore returned an empty destinations list.'
    return 'results', ''


def search(params, key, directory=None, context=None, *, diagnostics=None):
    params = {name: value for name, value in params.items() if name != 'api_key'}
    engine = params['engine']
    explore_diagnostics = engine == 'google_travel_explore' and diagnostics is not None
    geographic_results = engine in ('google_travel_explore', 'google_hotels')
    if directory is not None:
        path = cache_path(directory, params, context)
        try:
            if not key or time.time() - path.stat().st_mtime < 86400:
                saved = read_json(path)
                if usable(saved, engine) and (not key or not geographic_results or saved.get('_geographic_fields')):
                    if explore_diagnostics:
                        diagnostics.update(source='local cache', outcome='results')
                    return saved, False
        except OSError:
            pass
    if not key:
        if explore_diagnostics:
            diagnostics.update(outcome='missing_key',
                               message='No SerpApi key loaded from config.json and no usable matching local cache.')
        return {}, False
    try:
        response = requests.get('https://serpapi.com/search.json',
                                params={**params, 'api_key': key}, timeout=(5, 30))
    except requests.RequestException as error:
        if explore_diagnostics:
            diagnostics.update(outcome='api_error', message=f'Request failed ({type(error).__name__}).')
        else:
            print(f'{engine}: request failed. Check connectivity, API key and quota.')
        return {}, False
    http_error = False
    try:
        response.raise_for_status()
    except requests.HTTPError:
        http_error = True
    try:
        data = response.json()
    except ValueError:
        data = None
    if explore_diagnostics:
        outcome, message = explore_response_status(data, key, http_error)
        diagnostics.update(source='SerpApi', http_status=response.status_code,
                           outcome=outcome, message=message)
        if outcome != 'results':
            return {}, False
    elif http_error or data is None:
        print(f'{engine}: request failed. Check connectivity, API key and quota.')
        return {}, False
    if not explore_diagnostics and not usable(data, engine):
        print(f'{engine}: no usable results.')
        return {}, False

    # Cache only the result lists. Strip embedded request URLs, and omit external links.
    allowed = {
        'google_travel_explore': ('destination_id', 'name', 'country', 'destination_airport', 'start_date',
                                  'flight_price', 'airline', 'number_of_stops', 'flight_duration'),
        'google_flights': ('price', 'total_duration', 'flights', 'departure_token'),
        'google_hotels': ('type', 'name', 'property_token', 'rate_per_night', 'total_rate',
                          'overall_rating', 'reviews'),
    }
    clean = {'_geographic_fields': True} if geographic_results else {}
    for result_key in RESULT_KEYS[engine]:
        clean[result_key] = []
        rows = data[result_key] if explore_diagnostics else records(data, result_key)
        for row in rows:
            if not isinstance(row, dict):
                # Preserve the filter count without saving unexpected response data.
                clean[result_key].append(None)
                continue
            item = {name: row[name] for name in allowed[engine] if name in row}
            if geographic_results:
                point = coordinates(row)
                if point is not None:
                    item['gps_coordinates'] = dict(zip(('latitude', 'longitude'), point))
            if engine == 'google_hotels' and beach_access(row):
                item['amenities'] = ['Beach access']
            if engine == 'google_flights':
                item['flights'] = [
                    {field: leg.get(field) for field in
                     ('airline', 'flight_number', 'departure_airport', 'arrival_airport')}
                    for leg in records(row, 'flights')
                ]
            clean[result_key].append(item)
    if not usable(clean, engine):
        # Task 2 can count unusable rows even when the response cannot be cached.
        return (clean if explore_diagnostics else {}), False
    if directory is not None:
        try:
            path.parent.mkdir(exist_ok=True)
            write_atomic(path, lambda temp: temp.write_text(json.dumps(clean), encoding='utf-8'))
        except OSError:
            print('Could not save the local API cache.')
    return clean, True


def flight_basis(config):
    mode = setting(config, 'flight_price_basis')
    return mode if mode in ('party', 'per_person') else 'single_adult'


def flight_label(source):
    return {'party': 'Party search quote', 'per_person': 'Party search quote',
            'single_adult': 'One-adult estimate', 'explore': 'Explore estimate'}.get(
                source, 'Flight source unavailable')


def flight_options(trip, travelers, basis, fetch, departure_token=None):
    params = {
        'engine': 'google_flights', 'departure_id': trip['home_airport'],
        'arrival_id': trip['airport_code'], 'outbound_date': trip['start_date'],
        'return_date': trip['end_date'], 'type': 1,
        'adults': 1 if basis == 'single_adult' else travelers,
        'currency': 'USD', 'hl': 'en', 'gl': 'us', 'no_cache': 'true',
    }
    if departure_token:
        params['departure_token'] = departure_token
    data, fresh = fetch(params)
    options = {}
    for option in records(data, 'best_flights') + records(data, 'other_flights'):
        raw = number(option.get('price'), 0.01)
        legs = records(option, 'flights')
        if raw is None or not legs:
            continue
        segments = []
        for leg in legs:
            airports = [leg.get(name) or {} for name in ('departure_airport', 'arrival_airport')]
            segments.append([leg.get('flight_number'), *[
                [airport.get('id'), airport.get('time')] if isinstance(airport, dict) else []
                for airport in airports
            ]])
        identifiable = all(segment[0] and all(len(a) == 2 and all(a) for a in segment[1:])
                           for segment in segments)
        duration = number(option.get('total_duration'), 1)
        flight_id = fingerprint(segments) if identifiable else ''
        total = raw if basis == 'party' else raw * travelers
        item = {'flight_id': flight_id, 'airline': legs[0].get('airline'),
                'stops': len(legs) - 1, 'duration_min': duration,
                'flight_total': total, 'price_pp': total / travelers,
                'flight_basis': basis, 'flight_fresh': fresh,
                'departure_token': option.get('departure_token')}
        key = flight_id or fingerprint([segments, item['airline'], duration, total])
        if key not in options or total < options[key]['flight_total']:
            options[key] = item
    return sorted(options.values(), key=lambda item: item['flight_total'])


def round_trip_quote(trip, travelers, basis, fetch, outbound, return_id=None):
    token = outbound.get('departure_token')
    if not outbound['flight_id'] or not isinstance(token, str) or not token:
        return None
    returns = flight_options(trip, travelers, basis, fetch, token)
    for option in returns:
        if not option['flight_id'] or (return_id and option['flight_id'] != return_id):
            continue
        return {**outbound, 'return_id': option['flight_id'],
                'flight_total': option['flight_total'], 'price_pp': option['price_pp'],
                'flight_fresh': outbound['flight_fresh'] and option['flight_fresh']}
    return None


def hotel_search_params(trip, adults, *, require_beach=False):
    params = {
        'engine': 'google_hotels', 'q': f"{trip['destination']}, {trip['country']} hotels",
        'check_in_date': trip['start_date'], 'check_out_date': trip['end_date'],
        'adults': adults, 'children': 0, 'currency': 'USD', 'rating': 8,
        'hl': 'en', 'gl': 'us', 'no_cache': 'true',
    }
    if require_beach:
        params['amenities'] = 11
    return params


def hotel_options(trip, travelers, fetch, *, verify_location=False, require_beach=False):
    occupancy = room_plan(travelers)
    nights = (dt.date.fromisoformat(trip['end_date']) - dt.date.fromisoformat(trip['start_date'])).days
    if nights < 1:
        return []
    center = coordinates({'gps_coordinates': {'latitude': trip.get('destination_latitude'),
                                              'longitude': trip.get('destination_longitude')}})
    if verify_location and center is None:
        return []
    matches = {}
    for index, (adults, count) in enumerate(occupancy.items()):
        data, fresh = fetch(hotel_search_params(trip, adults, require_beach=require_beach))
        rates = {}
        for hotel in records(data, 'properties'):
            if not is_hotel(hotel):
                continue
            point = coordinates(hotel)
            distance = distance_km(center, point) if center is not None and point is not None else None
            if verify_location and (distance is None or distance > MAX_HOTEL_DISTANCE_KM):
                continue
            access = beach_access(hotel)
            if require_beach and not access:
                continue
            stay = hotel_rate(hotel, 'total_rate')
            price = stay / nights if stay is not None else hotel_rate(hotel, 'rate_per_night')
            if price is None:
                continue
            name = hotel['name']
            token = hotel.get('property_token')
            token = token.strip() if isinstance(token, str) else ''
            key = token or name.strip().casefold()
            if key not in rates or price < rates[key]['price']:
                rates[key] = dict(hotel, price=price, hotel_id=token, distance=distance, access=access)
        if index == 0:
            matches = {key: {'hotel_id': row['hotel_id'], 'hotel_name': row['name'],
                             'overall_rating': number(row.get('overall_rating'), 1),
                             'reviews': number(row.get('reviews')), 'nightly_sum': row['price'] * count,
                             'hotel_fresh': fresh, 'hotel_distance_km': row['distance'],
                             'location_verified': verify_location,
                             'beach_evidence': 'Hotel lists beach access' if row['access'] else '',
                             'link': 'https://www.google.com/travel/search?q=' + quote_plus(
                                 f"{row['name']} {trip['destination']} {trip['country']}")}
                       for key, row in rates.items()}
        else:
            matches = {key: item for key, item in matches.items() if key in rates and item['hotel_id']}
            for key, item in matches.items():
                item['nightly_sum'] += rates[key]['price'] * count
                item['hotel_fresh'] = item['hotel_fresh'] and fresh
    for item in matches.values():
        item['price_per_night'] = item.pop('nightly_sum') / sum(occupancy.values())
        if item['overall_rating'] is not None and item['overall_rating'] > 5:
            item['overall_rating'] = None
    return list(matches.values())


def read_csv(path, columns):
    try:
        data = pd.read_csv(path)
    except (OSError, ValueError):
        return pd.DataFrame(columns=columns)
    return data if set(columns).issubset(data.columns) else pd.DataFrame(columns=columns)


def same_rows(data, row, keys):
    matches = pd.Series(True, index=data.index)
    for key in keys:
        matches &= data[key].astype(str).eq(str(row[key]))
    return matches


def save_history(directory, rows):
    if not rows:
        return
    # Versioned filename keeps legacy, incomparable observations intact.
    path = Path(directory) / 'price_history_v2.csv'
    with file_lock(directory, 'price_history.lock') as acquired:
        if not acquired:
            print('Price history is busy. This observation was skipped.')
            return
        history = read_csv(path, HISTORY_COLUMNS)
        history = pd.concat([history, pd.DataFrame(rows)], ignore_index=True)
        history = history.drop_duplicates(HISTORY_KEY + ['searched_on'], keep='last')
        write_atomic(path, lambda temp: history[HISTORY_COLUMNS].to_csv(temp, index=False))


def history_row(trip):
    return {**{key: trip[key] for key in HISTORY_KEY},
            'searched_on': dt.date.today().isoformat(),
            **{key: trip[key] for key in HISTORY_COLUMNS[len(HISTORY_KEY) + 1:]}}


def email_detail(detail, *secrets):
    if isinstance(detail, bytes):
        detail = detail.decode('utf-8', errors='replace')
    detail = str(detail)
    for secret in secrets:
        if secret:
            detail = detail.replace(secret, '[redacted]')
    detail = re.sub(r'[^\s<>"]+@[^\s<>"]+', '[address]', detail)
    return ' '.join(detail.split())[:350]


def smtp_send(directory, config, message, *, diagnostics=None):
    def report(detail, accepted=False):
        if diagnostics is not None:
            diagnostics['message'] = detail
        print(detail)
        return accepted

    address = setting(config, 'gmail_address')
    if not address:
        return report('Email skipped. The Gmail sender is missing from config.json.')
    if not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+', address):
        return report('Email skipped. The configured sender address is invalid.')
    try:
        saved_password = (Path(directory) / 'gmail_password.txt').read_text(encoding='utf-8-sig').strip()
    except FileNotFoundError:
        return report('Email skipped. gmail_password.txt is missing.')
    except (OSError, UnicodeError) as error:
        return report(f'Email skipped. Could not read gmail_password.txt ({type(error).__name__}).')
    password = ''.join(saved_password.split())
    if not password or password.startswith('YOUR_'):
        return report('Email skipped. gmail_password.txt has no app password configured.')
    message['From'] = address
    server = None
    stage = 'connection'
    try:
        server = smtplib.SMTP_SSL('smtp.gmail.com', timeout=20, context=ssl.create_default_context())
        stage = 'authentication'
        server.login(address, password)
        stage = 'submission'
        refused = server.send_message(message)
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)
        # send_message returns successfully only after SMTP 250 for DATA.
        return report('Gmail accepted the message (SMTP 250).', accepted=True)
    except smtplib.SMTPRecipientsRefused as error:
        code, reply = next(iter(error.recipients.values()))
        return report(f'Gmail refused the recipient (SMTP {code}). '
                      f'{email_detail(reply, saved_password, password)}')
    except smtplib.SMTPResponseException as error:
        return report(f'Gmail {stage} failed (SMTP {error.smtp_code}). '
                      f'{email_detail(error.smtp_error, saved_password, password)}')
    except (OSError, smtplib.SMTPException, ValueError) as error:
        detail = email_detail(error, saved_password, password)
        return report(f'Gmail {stage} failed ({type(error).__name__}). {detail}')
    finally:
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
