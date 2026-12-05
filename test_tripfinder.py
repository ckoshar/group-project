"""Offline tests. Every route, price and recipient here is synthetic test data."""

import datetime as dt
import json
import os
import smtplib
import subprocess
import sys
import unittest
from pathlib import Path
from email.message import EmailMessage
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ['MPLBACKEND'] = 'Agg'

import openpyxl
import pandas as pd
import pypdf
import requests

from tripfinder import costs, flight_options, hotel_options, room_plan, round_trip_quote, search, smtp_send
from watch import add_watch, check_watches


ROOT = Path(__file__).resolve().parent
START = dt.date.today() + dt.timedelta(days=35)
END = START + dt.timedelta(days=3)
ROUTE = {'destination': 'Test Beach', 'country': 'Test Country', 'airport_code': 'TST',
         'home_airport': 'DEN', 'start_date': START.isoformat(), 'end_date': END.isoformat()}
TEST_GPS = {'latitude': 32.7, 'longitude': -117.2}


def flight_sample(price=120, stops=0, duration=150, code='QA1'):
    leg = {'airline': 'Synthetic Air', 'flight_number': code,
           'departure_airport': {'id': 'DEN', 'time': f'{START} 08:00'},
           'arrival_airport': {'id': 'TST', 'time': f'{START} 10:30'}}
    return {'price': price, 'total_duration': duration, 'flights': [leg] * (stops + 1),
            'departure_token': f'test-token-{code}'}


def hotel_sample(price=90, token='synthetic-token', rating=4.5):
    return {'type': 'hotel', 'name': 'Synthetic Hotel', 'property_token': token, 'overall_rating': rating,
            'rate_per_night': {'extracted_lowest': price}, 'gps_coordinates': TEST_GPS,
            'amenities': ['Beach access']}


def load_notebook(directory, *, run=False):
    namespace = {}
    cells = json.loads((ROOT / 'TripFinder.ipynb').read_text(encoding='utf8'))['cells']
    for cell in cells:
        if cell['cell_type'] != 'code' or (not run and 'tripfinder-run' in cell['metadata'].get('tags', [])):
            continue
        source = ''.join(cell['source'])
        exec(compile(source, f"TripFinder cell {cell['id']}", 'exec'), namespace)
        namespace['directory'] = str(directory) + os.sep
    return namespace


class PricingTests(unittest.TestCase):
    def test_one_two_four_travelers_and_mixed_occupancy(self):
        adults = []

        def fetch(params):
            adults.append(params['adults'])
            if params['engine'] == 'google_hotels':
                return {'properties': [hotel_sample(60 if params['adults'] == 1 else 90)]}, True
            return {'best_flights': [flight_sample(120)]}, True

        for people, expected_rooms, expected_hotel in [(1, 1, 180), (2, 1, 270),
                                                      (3, 2, 450), (4, 2, 540)]:
            with self.subTest(people=people):
                rooms = sum(room_plan(people).values())
                hotel = hotel_options(ROUTE, people, fetch)[0]
                flight = flight_options(ROUTE, people, 'per_person', fetch)[0]
                totals = costs(flight['flight_total'], hotel['price_per_night'], people, 3, rooms, 1500)
                self.assertEqual(rooms, expected_rooms)
                self.assertEqual(totals['hotel_total'], expected_hotel)
                self.assertEqual(totals['flight_total'], people * 120)
                self.assertAlmostEqual(totals['cost_per_person'], round((people * 120 + expected_hotel) / people, 2))
                self.assertEqual(totals['budget_left'], 1500 - people * 120 - expected_hotel)
                self.assertEqual(adults[-1], people)
        self.assertEqual(flight_options(ROUTE, 4, 'single_adult', fetch)[0]['flight_total'], 480)
        self.assertEqual(adults[-1], 1)
        self.assertEqual(flight_options(ROUTE, 4, 'party', fetch)[0]['price_pp'], 30)

    def test_missing_fields_and_duplicate_observations(self):
        flights = {'best_flights': [None, {}, {'price': 20}, flight_sample(), flight_sample()]}
        self.assertEqual(len(flight_options(ROUTE, 2, 'party', lambda _: (flights, True))), 1)
        hotels = {'properties': [{}, {'name': 'Bad', 'rate_per_night': None},
                                 hotel_sample(rating=None), hotel_sample(95)]}
        options = hotel_options(ROUTE, 2, lambda _: (hotels, True))
        self.assertEqual(len(options), 1)
        self.assertIsNone(options[0]['overall_rating'])
        self.assertEqual(options[0]['price_per_night'], 90)
        self.assertEqual(hotel_options(ROUTE, 3, lambda p: (hotels if p['adults'] == 2 else {}, True)), [])

    def test_hotel_stay_total_takes_precedence_over_rounded_nightly_rate(self):
        sample = {**hotel_sample(90), 'total_rate': {'extracted_lowest': 266,
                                                    'extracted_after_taxes_fees': 269}}
        hotel = hotel_options(ROUTE, 4, lambda _: ({'properties': [sample]}, True))[0]
        self.assertEqual(costs(300, hotel['price_per_night'], 4, 3, 2)['hotel_total'], 538)

    @patch('tripfinder.requests.get')
    def test_hotel_types_are_filtered_live_and_from_cache(self, get):
        get.return_value.json.return_value = {'properties': [
            hotel_sample(),
            {**hotel_sample(15, 'rental'), 'type': 'vacation rental'},
            {**hotel_sample(20, 'hostel'), 'name': 'Synthetic HOSTEL'},
        ]}
        with TemporaryDirectory() as tmp:
            live = hotel_options(ROUTE, 1, lambda params: search(params, 'synthetic-key', tmp))
            cached = hotel_options(ROUTE, 1, lambda params: search(params, '', tmp))
        get.assert_called_once()
        for results in (live, cached):
            self.assertEqual([hotel['hotel_id'] for hotel in results], ['synthetic-token'])

    @patch('tripfinder.requests.get')
    def test_verified_beach_search_rejects_out_of_area_and_unverified_properties(self, get):
        properties = [hotel_sample(),
                      {**hotel_sample(10, 'wrong-city'), 'gps_coordinates': {'latitude': 44.9, 'longitude': -93.3}},
                      {**hotel_sample(11, 'unknown-location'), 'gps_coordinates': {}},
                      {**hotel_sample(12, 'downtown'), 'amenities': ['Pool']},
                      {**hotel_sample(13, 'no-access'), 'excluded_amenities': ['No beach access']}]
        get.return_value.json.return_value = {'properties': properties}
        trip = {**ROUTE, 'destination_latitude': TEST_GPS['latitude'],
                'destination_longitude': TEST_GPS['longitude']}
        with TemporaryDirectory() as tmp:
            for key in ('synthetic-key', ''):
                results = hotel_options(trip, 1, lambda params: search(params, key, tmp),
                                        verify_location=True, require_beach=True)
                self.assertEqual([hotel['hotel_id'] for hotel in results], ['synthetic-token'])
                self.assertTrue(results[0]['location_verified'])
                self.assertEqual(results[0]['hotel_distance_km'], 0)
        get.assert_called_once()
        self.assertEqual(get.call_args.kwargs['params']['amenities'], 11)

    @patch('tripfinder.requests.get')
    def test_cache_reuse_and_separation(self, get):
        with TemporaryDirectory() as tmp:
            get.return_value.json.return_value = {'best_flights': [flight_sample()]}
            params = {'engine': 'google_flights', 'outbound_date': '2027-01-01',
                      'return_date': '2027-01-04', 'adults': 2}
            context = {'travel_year': 2027, 'budget': 1000, 'nights': 3, 'travelers': 2}
            self.assertTrue(search(params, 'synthetic-key', tmp, context)[1])
            self.assertFalse(search(params, '', tmp, context)[1])
            self.assertEqual(get.call_count, 1)
            for key, value in [('travel_year', 2028), ('budget', 1400), ('nights', 4), ('travelers', 4)]:
                self.assertTrue(search(params, 'synthetic-key', tmp, {**context, key: value})[1])
            for key, value in [('adults', 4), ('return_date', '2027-01-05')]:
                self.assertTrue(search({**params, key: value}, 'synthetic-key', tmp, context)[1])
            self.assertEqual(get.call_count, 7)
            self.assertEqual(get.call_args.kwargs['timeout'], (5, 30))
            for path in (Path(tmp) / 'cache').glob('*.json'):
                self.assertNotIn('synthetic-key', path.read_text())

    @patch('tripfinder.requests.get')
    def test_failed_or_empty_responses_are_not_cached(self, get):
        with TemporaryDirectory() as tmp:
            params = {'engine': 'google_hotels'}
            for payload in (None, {'error': 'test key'}, {'properties': []}, {'properties': [{}]},
                            {'search_metadata': {'status': 'Error'}, 'properties': [hotel_sample()]}):
                get.return_value.json.return_value = payload
                self.assertEqual(search(params, 'synthetic-key', tmp), ({}, False))
            get.return_value.json.side_effect = ValueError('bad JSON')
            self.assertEqual(search(params, 'synthetic-key', tmp), ({}, False))
            get.return_value.raise_for_status.side_effect = requests.HTTPError('test HTTP failure')
            self.assertEqual(search(params, 'synthetic-key', tmp), ({}, False))
            get.side_effect = requests.Timeout('test')
            self.assertEqual(search(params, 'synthetic-key', tmp), ({}, False))
            self.assertFalse((Path(tmp) / 'cache').exists())


class NotebookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nb = load_notebook(ROOT)
        cls.serpapi_fetch = staticmethod(cls.nb['get_serpapi'])

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.folder = str(self.path) + os.sep
        for name in ('Trip Plan Template.xlsx', 'Trip Summary Form.pdf'):
            (self.path / name).write_bytes((ROOT / name).read_bytes())
        self.nb['directory'] = self.folder
        self.nb['get_serpapi'] = Mock(side_effect=self.fetch)
        self.settings = {'run_folder': self.folder, 'budget': 900, 'nights': 3, 'travelers': 2,
                         'trip_type': 'beach', 'home_airport': 'DEN', 'travel_year': START.year,
                         'month': START.month, 'month_name': START.strftime('%B'), 'run_id': 'TEST',
                         'interest': '/m/test', 'max_flight_price': 270, 'travel_duration': 1,
                         'flight_basis': 'party', 'email': 'test@example.invalid'}
        self.write_settings()

    def write_settings(self):
        (self.path / 'trip_settings.json').write_text(json.dumps(self.settings))

    def fetch(self, params, _, **_options):
        if params['engine'] == 'google_travel_explore':
            row = {'name': ROUTE['destination'], 'country': ROUTE['country'],
                   'destination_airport': {'code': 'TST'}, 'start_date': ROUTE['start_date'],
                   'flight_price': 75, 'gps_coordinates': TEST_GPS, 'destination_id': '/m/synthetic'}
            return {'destinations': [row, row, {**row, 'destination_airport': None}]}, True
        if params['engine'] == 'google_hotels':
            return {'properties': [hotel_sample(rating=None)]}, True
        code = 'QA2' if params.get('departure_token') else 'QA1'
        return {'best_flights': [flight_sample(160, code=code)]}, True

    def run_to_rank(self):
        self.nb['discover_destinations'](self.settings)
        self.nb['collect_prices'](self.settings)
        return self.nb['rank_trips'](self.folder)

    def test_ranking_and_reports_with_one_recommendation_and_missing_email_credentials(self):
        ranked = self.run_to_rank()
        self.assertEqual(len(ranked), 1)
        self.assertEqual(ranked.iloc[0]['total_cost'], 430)
        self.assertEqual(ranked.iloc[0]['value_score'], 85)
        with patch.object(self.nb['plt'], 'show'), patch('tripfinder.smtplib.SMTP_SSL') as smtp:
            results = self.nb['analyze_trips'](self.folder)
            self.assertIn('OLS skipped', results['findings'][0])
            self.assertFalse(self.nb['deliver_plan'](self.folder, show=False))
            smtp.assert_not_called()

        workbook = openpyxl.load_workbook(self.path / 'Trip Plan.xlsx')
        summary = workbook['Summary']
        self.assertEqual(workbook.calculation.calcMode, 'auto')
        self.assertTrue(workbook.calculation.fullCalcOnLoad)
        self.assertTrue(workbook.calculation.forceFullCalc)
        self.assertIn('Flights and accommodation only', summary['A16'].value)
        self.assertEqual([summary[f'{col}12'].value for col in 'HIJKL'],
                         [160, 270, '=H12+I12', '=$B$3-J12', '=J12/$B$8'])
        self.assertIsNone(summary['J13'].value)
        self.assertEqual(summary['G12'].value, 'Unavailable')
        options = workbook['All Options']
        self.assertEqual(options['K2'].value, 80)
        self.assertEqual(options['AC2'].value, 'Party search quote')
        self.assertEqual(len(workbook['Charts']._images), 2)

        fields = pypdf.PdfReader(self.path / 'Trip Plan.pdf').get_fields()
        self.assertIn('ground transportation, food and other expenses', fields['Finding4']['/V'])
        self.assertIn('Test Beach', fields['Dest1']['/V'])
        self.assertIn('Party search quote', fields['Dates1']['/V'])
        self.assertIn('$430', fields['Total1']['/V'])
        self.assertIn('No additional', fields['Dest2']['/V'])
        self.assertNotIn('nan', (self.path / 'email_body.txt').read_text().lower())
        self.assertFalse((self.path / 'price_trend.png').exists())
        history = pd.read_csv(self.path / 'price_history_v2.csv')
        self.assertEqual(history.iloc[0]['total_cost'], 430)

    def test_empty_api_no_hotels_and_over_budget(self):
        self.nb['get_serpapi'].side_effect = lambda *_, **_options: ({}, False)
        self.assertTrue(self.run_to_rank().empty)
        self.nb['get_serpapi'].side_effect = lambda p, s, **options: (
            ({}, False) if p['engine'] == 'google_hotels' else self.fetch(p, s, **options))
        self.assertTrue(self.run_to_rank().empty)
        self.nb['get_serpapi'].side_effect = self.fetch
        self.settings['budget'] = 200
        self.write_settings()
        self.assertTrue(self.run_to_rank().empty)
        self.nb['analyze_trips'](self.folder)
        self.nb['deliver_plan'](self.folder, send=False, show=False)
        self.assertTrue((self.path / 'Trip Plan.pdf').is_file())

    @patch('tripfinder.requests.get')
    def test_explore_missing_key_uses_only_cache(self, get):
        with patch.dict(self.nb, get_serpapi=self.serpapi_fetch, serpapi_key=''), patch('builtins.print') as log:
            self.assertTrue(self.nb['discover_destinations'](self.settings).empty)
        get.assert_not_called()
        output = str(log.call_args_list)
        self.assertIn('No SerpApi key loaded from config.json', output)
        self.assertIn('Checking the local cache for the query without the airfare cap', output)

    @patch('tripfinder.requests.get')
    def test_explore_quota_and_schema_errors_skip_uncapped_request(self, get):
        for status, payload, expected in (
            (429, {'error': 'Out of searches for synthetic-key'}, 'Explore API failure'),
            (200, {'flights': []}, 'Explore parsing failure'),
        ):
            with self.subTest(status=status):
                response = requests.Response()
                response.status_code = status
                response._content = json.dumps(payload).encode()
                get.reset_mock()
                get.return_value = response
                with (
                    patch.dict(self.nb, get_serpapi=self.serpapi_fetch, serpapi_key='synthetic-key'),
                    patch('builtins.print') as log,
                ):
                    self.assertTrue(self.nb['discover_destinations'](self.settings).empty)
                get.assert_called_once()
                output = str(log.call_args_list)
                self.assertIn(f'Explore HTTP status: {status}', output)
                self.assertIn(expected, output)
                self.assertNotIn('synthetic-key', output)

    @patch('tripfinder.requests.get')
    def test_explore_empty_capped_query_retries_and_counts_filtering(self, get):
        row = self.fetch({'engine': 'google_travel_explore'}, self.settings)[0]['destinations'][0]
        row['flight_price'] = self.settings['max_flight_price'] + 1
        wrong_month = (START.replace(day=1) - dt.timedelta(days=1)).isoformat()
        responses = [
            {'search_metadata': {'status': 'Success'},
             'error': "Google hasn't returned any results for this query."},
            {'destinations': [row, row, None, {**row, 'start_date': 'bad date'},
                              {**row, 'destination_airport': None},
                              {**row, 'start_date': wrong_month}, {**row, 'flight_price': None}]},
        ]
        response = get.return_value
        response.status_code = 200
        response.json.side_effect = responses
        with (
            patch.dict(self.nb, get_serpapi=self.serpapi_fetch, serpapi_key='synthetic-key'),
            patch('builtins.print') as log,
        ):
            df = self.nb['discover_destinations'](self.settings)
        self.assertEqual(len(df), 1)
        self.assertEqual(df.iloc[0]['explore_flight_price'], row['flight_price'])
        capped, uncapped = [call.kwargs['params'] for call in get.call_args_list]
        self.assertEqual(capped.pop('max_price'), self.settings['max_flight_price'])
        self.assertEqual(capped, uncapped)
        output = str(log.call_args_list)
        self.assertIn('Explore destinations received: 7', output)
        for reason in ('non-object entries', 'invalid start date', 'outside requested month',
                       'missing airport, name or country', 'missing or invalid airfare', 'duplicate itinerary'):
            self.assertIn(f'{reason}=1', output)
        self.assertIn('1 of 1 eligible itineraries exceed', output)

        get.reset_mock()
        with patch.dict(self.nb, get_serpapi=self.serpapi_fetch, serpapi_key=''), patch('builtins.print') as log:
            cached = self.nb['discover_destinations'](self.settings)
        get.assert_not_called()
        pd.testing.assert_frame_equal(df, cached)
        self.assertIn('Explore used a matching local cache entry', str(log.call_args_list))

    def test_explore_keeps_provider_order_before_shortlisting(self):
        first = self.fetch({'engine': 'google_travel_explore'}, self.settings)[0]['destinations'][0]
        first['flight_price'] = 200
        cheaper = {**first, 'name': 'Cheaper Beach', 'flight_price': 50}
        self.nb['get_serpapi'].return_value = ({'destinations': [first, cheaper]}, True)
        self.nb['get_serpapi'].side_effect = None
        ranked = self.nb['discover_destinations'](self.settings)
        self.assertEqual(ranked['destination'].tolist(), [first['name'], cheaper['name']])

    def test_all_notebook_cells_run_in_order_with_api_and_then_cache(self):
        config_path = self.path / 'config.json'
        config_path.write_text(json.dumps({'serpapi_key': 'synthetic-key'}), encoding='utf-8')
        trip_inputs = {'Airport': 'DEN', 'Budget': '900', 'Trip Type': 'beach',
                       'Month': START.strftime('%B'), 'Nights': '3', 'Travelers': '2',
                       'Email (optional)': 'test@example.invalid'}
        watch_inputs = {'Rank': '1', 'Target (USD)': '100'}

        def response(_url, *, params, timeout):
            payload, _ = self.fetch(params, self.settings)
            result = requests.Response()
            result.status_code = 200
            result._content = json.dumps(payload).encode()
            return result

        with (
            patch('tripfinder_form.trip_input_form', return_value=trip_inputs) as form,
            patch('analyticskit.input_form', return_value=watch_inputs) as watch_form,
            patch('analyticskit.show_message') as message,
            patch('tkinter.Tk') as tk_root,
            patch('tripfinder.requests.get', side_effect=response) as api,
            patch('tripfinder.smtplib.SMTP_SSL') as smtp,
            patch('matplotlib.pyplot.show'),
            patch('os.startfile', create=True),
            patch('subprocess.run'),
        ):
            tk_root.return_value.winfo_fpixels.return_value = 144
            completed = load_notebook(self.path, run=True)
            self.assertEqual(form.call_args.args[1], list(trip_inputs))
            self.assertEqual(watch_form.call_count, 1)
            message.assert_any_call('TripFinder',
                                    'Trip plan saved. Email skipped. The Gmail sender is missing from config.json.',
                                    width=520)
            history_path = self.path / 'price_history_v2.csv'
            history_before = history_path.read_bytes()

            config_path.write_text('{}', encoding='utf-8')
            api.reset_mock()
            offline = load_notebook(self.path, run=True)
            api.assert_not_called()
            self.assertEqual(history_path.read_bytes(), history_before)
        smtp.assert_not_called()
        run_path = Path(completed['run_folder'])
        self.assertEqual(completed['ranked'].iloc[0]['total_cost'], 590)
        self.assertEqual(offline['ranked'].iloc[0]['total_cost'], 590)
        self.assertTrue((run_path / 'email_body.txt').is_file())
        workbook = openpyxl.load_workbook(run_path / 'Trip Plan.xlsx')
        self.assertEqual(workbook['Summary']['J12'].value, '=H12+I12')
        workbook.close()
        fields = pypdf.PdfReader(run_path / 'Trip Plan.pdf').get_fields()
        self.assertIn('Test Beach', fields['Dest1']['/V'])
        self.assertEqual(pd.read_csv(self.path / 'watch_list_v2.csv').iloc[0]['target'], 100)

    def test_similar_destination_names_do_not_cross_join_hotels(self):
        self.run_to_rank()
        candidates = pd.read_csv(self.path / 'candidates.csv')
        hotels = pd.read_csv(self.path / 'hotels.csv')
        other_candidate = {**candidates.iloc[0], 'airport_code': 'TSB'}
        other_hotel = {**hotels.iloc[0], 'airport_code': 'TSB', 'hotel_name': 'A Different Hotel',
                       'hotel_id': 'different-token', 'price_per_night': 100}
        pd.concat([candidates, pd.DataFrame([other_candidate, other_candidate])]).to_csv(
            self.path / 'candidates.csv', index=False)
        pd.concat([hotels, pd.DataFrame([other_hotel, other_hotel])]).to_csv(
            self.path / 'hotels.csv', index=False)
        ranked = self.nb['rank_trips'](self.folder).set_index('airport_code')
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked.loc['TSB', 'hotel_name'], 'A Different Hotel')
        self.assertEqual(ranked.loc['TST', 'hotel_name'], 'Synthetic Hotel')
        self.assertTrue(ranked['value_score'].between(0, 100).all())

    def test_beach_ranking_excludes_cheaper_unverified_hotels(self):
        self.run_to_rank()
        path = self.path / 'hotels.csv'
        verified = pd.read_csv(path).iloc[0].to_dict()
        unrelated = {**verified, 'hotel_id': 'other-city', 'hotel_name': 'Other City',
                     'price_per_night': 5, 'overall_rating': 5, 'location_verified': False}
        no_beach = {**verified, 'hotel_id': 'city-hotel', 'hotel_name': 'City Hotel',
                    'price_per_night': 10, 'overall_rating': 5, 'beach_evidence': ''}
        pd.DataFrame([unrelated, no_beach, verified]).to_csv(path, index=False)
        ranked = self.nb['rank_trips'](self.folder)
        self.assertEqual(ranked['hotel_id'].tolist(), [verified['hotel_id']])

    def test_full_rank_and_small_regression(self):
        self.run_to_rank()
        flights = pd.read_csv(self.path / 'flights_all.csv')
        template = flights.iloc[0].to_dict()
        observations = []
        for index, (stops, duration, price) in enumerate(
                [(0, 95, 160), (0, 165, 180), (1, 180, 219),
                 (1, 195, 202), (1, 245, 288), (2, 220, 315), (2, 270, 330)]):
            observations.append({**template, 'flight_id': f'synthetic-{index}', 'stops': stops,
                                 'duration_min': duration, 'price_pp': price})
        with patch.object(self.nb['plt'], 'show'):
            pd.DataFrame(observations).to_csv(self.path / 'flights_all.csv', index=False)
            result = self.nb['analyze_trips'](self.folder)
            self.assertIn('adjusted association', result['findings'][0])
            regression = result['regression']
            self.assertEqual(regression['n_observations'], 7)
            self.assertEqual(set(regression['coefficients']), {'const', 'stops', 'duration_hrs'})
            for finding, column in zip(result['findings'], ('stops', 'duration_hrs')):
                estimate = regression['coefficients'][column]
                significant = estimate['p_value'] < 0.05
                self.assertEqual(estimate['significant_at_5_percent'], significant)
                self.assertIn('Significant at 5%' if significant else 'Not significant at 5%', finding)
            self.assertTrue((self.path / 'regression_chart.png').is_file())
            for row in observations:
                row['duration_min'] = 100 + 50 * row['stops']
            pd.DataFrame(observations).to_csv(self.path / 'flights_all.csv', index=False)
            result = self.nb['analyze_trips'](self.folder)
            self.assertIn('linearly dependent', result['findings'][0])
            self.assertFalse((self.path / 'regression_chart.png').exists())
        score = self.nb['scale'](pd.Series([1, float('nan'), 3]), False)
        self.assertEqual(list(score), [1, 0.5, 0])

    def test_two_recommendations_long_fields_history_and_failed_smtp(self):
        ranked = self.run_to_rank()
        original = ranked.iloc[0].to_dict()
        name = 'Wide Waterfront Hotel ' * 15
        second = {**original, 'rank': 2, 'airport_code': 'TSB',
                  'destination': 'Test Beach ' + 'Waterfront ' * 18, 'hotel_name': name}
        pd.DataFrame([original, second]).to_csv(self.path / 'ranked_trips.csv', index=False)
        path = self.path / 'price_history_v2.csv'
        current = pd.read_csv(path).iloc[0].to_dict()
        earlier = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        wrong = [{**current, 'searched_on': earlier, key: value} for key, value in [
            ('home_airport', 'SFO'), ('airport_code', 'TSB'), ('return_id', 'different-flight'),
            ('end_date', '2025-01-01'), ('travelers', 4), ('rooms', 2), ('hotel_id', 'another-hotel'),
        ]]
        with patch.object(self.nb['plt'], 'show'):
            pd.DataFrame([current, *wrong]).to_csv(path, index=False)
            self.nb['analyze_trips'](self.folder)
            self.assertFalse((self.path / 'price_trend.png').exists())
            pd.DataFrame([current, *wrong, {**current, 'searched_on': earlier}]).to_csv(path, index=False)
            self.nb['analyze_trips'](self.folder)
            self.assertTrue((self.path / 'price_trend.png').exists())
        (self.path / 'gmail_password.txt').write_text('synthetic-test-password')
        (self.path / 'config.json').write_text(json.dumps({'gmail_address': 'sender@example.invalid'}))
        with patch('tripfinder.smtplib.SMTP_SSL', side_effect=OSError('offline')) as smtp:
            self.assertFalse(self.nb['deliver_plan'](self.folder, show=False))
            smtp.assert_called_once()
        workbook = openpyxl.load_workbook(self.path / 'Trip Plan.xlsx')
        self.assertEqual(workbook['Summary']['J13'].value, '=H13+I13')
        self.assertIsNone(workbook['Summary']['J14'].value)
        pdf = pypdf.PdfReader(self.path / 'Trip Plan.pdf', strict=True)
        self.assertEqual(len(pdf.pages), 1)
        self.assertIn('estimated flights and hotel costs', pdf.pages[0].extract_text())
        fields = pdf.get_fields()
        self.assertTrue(fields['Hotel2']['/V'].startswith(name))
        self.assertEqual(fields['Dest2']['/V'], '#2 ' + second['destination'] + ', Test Country')
        widget = next(ref.get_object() for ref in pdf.pages[0]['/Annots'] if ref.get_object().get('/T') == 'Hotel2')
        appearance = widget['/AP']['/N'].get_data()
        self.assertIn(b'W n', appearance)
        self.assertIn(b'/Helv 8 Tf', appearance)
        self.assertIn(b'85> Tj', appearance)
        self.assertIn('No additional', fields['Dest3']['/V'])
        self.assertTrue((self.path / 'email_body.txt').is_file())


    def test_pdf_failure_keeps_draft_and_prevents_smtp(self):
        self.run_to_rank()
        with patch.object(self.nb['plt'], 'show'):
            self.nb['analyze_trips'](self.folder)
        with (
            patch.dict(self.nb, build_pdf=Mock(side_effect=OSError('synthetic PDF failure'))),
            patch('tripfinder.smtplib.SMTP_SSL') as smtp,
            patch('builtins.print') as log,
        ):
            self.assertFalse(self.nb['deliver_plan'](self.folder, show=False))
        smtp.assert_not_called()
        self.assertTrue((self.path / 'Trip Plan.xlsx').is_file())
        self.assertTrue((self.path / 'email_body.txt').is_file())
        self.assertIn('OSError). synthetic PDF failure', str(log.call_args_list))


class EmailTests(unittest.TestCase):
    @patch('tripfinder.smtplib.SMTP_SSL')
    def test_gmail_normalizes_password_and_reports_acceptance_or_response(self, connect):
        sender = 'sender@example.invalid'
        grouped = 'abcd efgh ijkl mnop'
        plain = grouped.replace(' ', '')
        diagnostics = {}
        server = connect.return_value
        with TemporaryDirectory() as tmp:
            (Path(tmp) / 'gmail_password.txt').write_text(grouped)
            message = EmailMessage()
            message['To'] = 'recipient@example.invalid'
            message.set_content('Synthetic test message')
            server.send_message.return_value = {}
            self.assertTrue(smtp_send(tmp, {'gmail_address': sender}, message, diagnostics=diagnostics))
            server.login.assert_called_once_with(sender, plain)
            self.assertIn('SMTP 250', diagnostics['message'])

            del message['From']
            server.login.side_effect = smtplib.SMTPAuthenticationError(
                535, f'Rejected for {sender} using {grouped} or {plain}'.encode())
            self.assertFalse(smtp_send(tmp, {'gmail_address': sender}, message, diagnostics=diagnostics))
            self.assertIn('SMTP 535', diagnostics['message'])
            for secret in (sender, grouped, plain):
                self.assertNotIn(secret, diagnostics['message'])


class WatchTests(unittest.TestCase):
    def test_scheduler_entry_point_resolves_its_own_directory(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / 'with spaces'
            scripts.mkdir()
            for name in ('watch.py', 'tripfinder.py'):
                (scripts / name).write_bytes((ROOT / name).read_bytes())
            subprocess.run([sys.executable, str(scripts / 'watch.py')], cwd=root, check=True)
            self.assertIn('No current watch list', (scripts / 'watch_log.txt').read_text())
            self.assertFalse((root / 'watch_log.txt').exists())

    def test_threshold_matching_and_prevent_duplicate_alerts(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            quote = {'flight': 130, 'hotel_id': 'synthetic-token', 'return_code': 'QA2'}

            def fetch(params):
                if params['engine'] == 'google_flights':
                    code = quote['return_code'] if params.get('departure_token') else 'QA1'
                    return {'best_flights': [flight_sample(quote['flight'], code=code)]}, True
                return {'properties': [hotel_sample(90, quote['hotel_id'])]}, True

            outbound = flight_options(ROUTE, 2, 'party', fetch)[0]
            flight = round_trip_quote(ROUTE, 2, 'party', fetch, outbound)
            row = {**ROUTE, 'run_id': 'TEST', 'travelers': 2, 'rooms': 1, 'nights': 3,
                   'flight_basis': 'party', 'flight_id': flight['flight_id'],
                   'return_id': flight['return_id'],
                   'hotel_id': 'synthetic-token', 'hotel_name': 'Synthetic Hotel',
                   'original_total': 550, 'target': 400, 'alerted': False,
                   'email': 'test@example.invalid'}
            self.assertEqual(check_watches(directory), 0)
            add_watch(directory, row)
            add_watch(directory, {**row, 'run_id': 'NEW-RUN'})
            self.assertEqual(len(pd.read_csv(directory / 'watch_list_v2.csv')), 1)
            notify = Mock(side_effect=[False, True])
            self.assertEqual(check_watches(directory, fetch, notify), 0)
            notify.assert_not_called()  # Equal to the threshold.
            quote['flight'] = 120
            quote['return_code'] = 'QA3'
            self.assertEqual(check_watches(directory, fetch, notify), 0)
            notify.assert_not_called()
            quote['return_code'] = 'QA2'
            quote['hotel_id'] = 'wrong-hotel'
            self.assertEqual(check_watches(directory, fetch, notify), 0)
            notify.assert_not_called()
            quote['hotel_id'] = 'synthetic-token'
            self.assertEqual(check_watches(directory, fetch, notify), 0)
            self.assertEqual(check_watches(directory, fetch, notify), 1)
            self.assertEqual(check_watches(directory, fetch, notify), 0)
            self.assertEqual(notify.call_count, 2)
            history = pd.read_csv(directory / 'price_history_v2.csv')
            self.assertEqual(len(history), 1)
            self.assertEqual(history.iloc[0]['total_cost'], 390)


if __name__ == '__main__':
    unittest.main()
