import copy
from datetime import datetime, timezone
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from dashboard_test_client import dashboard_client

import csv_stats
import forecasting
import upcoming
import webapp


def sample_report():
    league = dict(league='Test',season='2026/2027')
    game = dict(date='2026-12-13',kickoff='2026-12-13T16:00:00+00:00',
                home='Alpha',away='Beta',dc=[1.6,1.1,-.05],ml=[1.45,0.98])
    entry = dict(**league,clubs={'Alpha':{},'Beta':{}},latest='2026-12-07',fixtures=[game],
                 validation=None,history=[])
    return dict(revision=1,forecast=dict(revision=1,leagues=[entry],trained='2026-12-13',
                                         cutoff='2026-12-13',samples=100))


class ForecastTests(unittest.TestCase):
    def test_grid_includes_tail_and_corrected_margins(self):
        for home,away,rho in [(1.4,1.1,-.09),(4.1,3.8,.18),(.3,.4,.1)]:
            p = forecasting.distribution(home,away,rho)
            grid = p['grid']
            self.assertAlmostEqual(sum(map(sum,grid)),1)
            self.assertTrue(all(v>=0 for r in grid for v in r))
            self.assertAlmostEqual(sum(p['result']),1)
            independent = forecasting.score_grid(home,away)
            for i in range(7):
                self.assertAlmostEqual(sum(grid[i]),sum(independent[i]))
                self.assertAlmostEqual(sum(r[i] for r in grid),sum(r[i] for r in independent))
            self.assertAlmostEqual(p['over'],forecasting.distribution(home,away)['over'])
        # Two large scores in the tail do not necessarily mean a draw.
        p = forecasting.distribution(6,6)
        self.assertAlmostEqual(p['result'][0],p['result'][2])
        self.assertLess(p['result'][1],p['grid'][6][6])

    def test_complete_prices_only_and_closing_separate(self):
        result = csv_stats.market_prices({'AvgH':'2.2','AvgD':'3.2','AvgA':'1.8','Avg>2.5':'NaN',
            'Avg<2.5':'1.4','AvgC>2.5':'2.1','AvgC<2.5':'1.8','AvgCH':'2'})
        self.assertEqual(result,{'pre':{'1x2':[2.2,3.2,1.8]},'close':{'total':[2.1,1.8]}})

    def test_away_team_and_kickoff_preserve_cache(self):
        state = sample_report()
        original = copy.deepcopy(state)
        before = datetime(2026,12,13,15,tzinfo=timezone.utc)
        result = forecasting.report(team='Beta',state=state,now=before)
        self.assertEqual(result['match']['home'],'Alpha')
        self.assertEqual(result['match']['ml']['rates'],[1.45,.98])
        self.assertIsNone(forecasting.report(team='Beta',state=state,now=before.replace(hour=16))['match'])
        self.assertEqual(state,original)

    def test_reconciled_calendar_replaces_old_dates_and_preserves_other_leagues(self):
        fresh = dict(league='A',season='S',home='A',away='B',date='2026-12-20',id='1')
        old = dict(fresh,date='2026-12-25')
        other = dict(fresh,league='B')
        calendar = {'from':'2026-12-13','until':'2026-12-23','fixtures':[fresh]}
        self.assertEqual(upcoming.reconcile([old,other],calendar),[fresh,other])

    def test_api_uses_saved_forecast_and_premium_gate(self):
        state = sample_report()
        state['forecast']['leagues'][0]['fixtures'][0].update(date='2099-12-31',kickoff=None)
        with (dashboard_client(webapp.app) as client, patch.dict(os.environ,FOOTBALL_STORAGE='supabase',FOOTBALL_PREMIUM_MODE='open'),
              patch.object(webapp.cloud_store.FORECASTS,'get',return_value=state),
              patch('urllib.request.urlopen',side_effect=AssertionError('Network access'))):
            route = '/api/premium/forecasting'
            self.assertEqual(client.get('/premium/forecasting').status_code,200)
            self.assertEqual(client.get(route+'?team=Beta').json()['match']['away'],'Beta')
            self.assertEqual(client.get(route+'?team=XYZ').status_code,400)
            os.environ['FOOTBALL_PREMIUM_MODE']='disabled'
            self.assertEqual(client.get(route).status_code,403)


@unittest.skipUnless(importlib.util.find_spec('lightgbm'),'Install requirements-forecast.txt for batch tests')
class TrainingTests(unittest.TestCase):
    def test_patterns_require_coverage_and_compare_with_season(self):
        import forecast_models as models
        form = models.Form()
        for i in range(10):
            form.record(dict(home='A',away='B',date='2026-10-01',goals=[2,0],
                             stats=[{'shots-on-target':8, 'xg':2 if i<4 else None},
                                    {'shots-on-target':0, 'xg':0}]))
            form.record(dict(home='C',away='D',date='2026-10-01',goals=[1,1],
                             stats=[{'shots-on-target':4,'xg':1}]*2))
        patterns = form.patterns('A','B')
        self.assertEqual(patterns['shots'],dict(samples=[10,10],baseline=4,observed=40,signal='above'))
        self.assertEqual(form.patterns('B','A')['shots']['signal'],'below')
        self.assertIsNone(form.patterns('A','C')['goals']['signal'])
        self.assertIsNone(patterns['xg']['signal'])
        self.assertEqual(patterns['xg']['samples'],[4,4])

    def test_features_use_only_earlier_days(self):
        import forecast_models as models
        games = [dict(league='Test',season='S',home='A',away='B',date=f'2026-11-{n:02}',
                      goals=[1,0],stats=[{},{}]) for n in range(1,8)]
        games[-1]['date'] = games[-2]['date']
        games[-2]['goals'] = [0,7]
        states = models.features_by_date(games)
        self.assertIsNone(games[4]['features'])
        self.assertEqual(games[-1]['features'],games[-2]['features'])
        self.assertEqual(games[-1]['features'][0]['attack'],1)
        self.assertIsNone(games[-1]['features'][0]['xg'])
        self.assertAlmostEqual(sum(states['Test','S'].elo.values()),3000)

    def test_training_is_independent_of_odds_and_future_outcomes(self):
        import forecast_models as models
        from datetime import date,timedelta
        games = [dict(league='L',season='S',date=(date(2025,1,1)+timedelta(days=i)).isoformat(),
                      home='A',away='B',goals=[i%3,i%2],stats=[{},{}],odds={}) for i in range(225)]
        models.features_by_date(games)
        models.validate(games)
        baseline = games[-1]['test'].copy()
        games[-1]['goals'] = [8,2]
        games[-1]['odds'] = {'pre':{'total':[3,2]},'close':{'total':[1.1,8]}}
        models.features_by_date(games)
        models.validate(games)
        self.assertEqual(games[-1]['test'],dict(baseline,market=.4))
        self.assertEqual(models.validation_summary(games)['count'],1)

    def test_no_write_on_identical_data_and_reject_concurrent_change(self):
        import build_forecast
        state = sample_report()
        bundle = dict(state['forecast'])
        bundle.pop('revision')
        conn = Mock()
        self.assertEqual(build_forecast.publish(conn,bundle,state),state['forecast'])
        conn.execute.assert_not_called()
        conn.execute.return_value.fetchone.return_value = None
        with self.assertRaises(RuntimeError):
            build_forecast.publish(conn,bundle,dict(revision=2))
