import copy
from datetime import datetime, timezone
import sys
from pathlib import Path
import unittest
import tempfile
import os
import time
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from sync_diff import changed_fixtures, checked_today
from scheduled_sync import ALLOWED, Store, retry_delay, download, completed_today, coverage, write_summary
from urllib.error import HTTPError


class IncrementalTests(unittest.TestCase):
    def test_announced_maintenance_expires_but_unknown_html_stays_blocked(self):
        for body, key in [(b'<title>Understat.com</title>We will come back soon', 'cooldown:understat'),
                          (b'<html>Access denied</html>', 'blocked:understat')]:
            with self.subTest(key=key):
                store = Store(Mock())
                store.fetch = Mock(return_value=body)
                store.set = Mock()
                with self.assertRaises(RuntimeError):
                    store.understat('getLeagueData/La_liga/2099', 'league-La_liga-2099.json', True)
                self.assertEqual(store.set.call_args.args[0], key)
                store.fetch.assert_called_once()

    def test_daily_cache_expires_before_next_scheduled_morning(self):
        now = datetime(2026,12,4,6,15,tzinfo=timezone.utc)
        yesterday = datetime(2026,12,3,14,30,tzinfo=timezone.utc).timestamp()
        self.assertFalse(checked_today(yesterday, now))
        self.assertTrue(checked_today(now.timestamp()-3600, now))
        for value in (None, '', 0, float('nan'), now.timestamp()+1):
            self.assertFalse(checked_today(value, now))

    def test_next_morning_refreshes_csv_after_manual_afternoon_run(self):
        import scheduled_sync as sync
        now = datetime(2026,12,4,6,15,tzinfo=timezone.utc)
        yesterday = datetime(2026,12,3,14,30,tzinfo=timezone.utc).timestamp()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); (root/'data/raw').mkdir(parents=True)
            path=root/'data/raw/I1_2026-27.csv'
            path.write_bytes(b'old response'); os.utime(path,(yesterday,yesterday))
            store=Mock(); store.get.return_value=yesterday
            store.fetch.return_value=b'Div,Date,HomeTeam,AwayTeam,FTHG,FTAG\nI1,03/12/2026,A,B,1,0\n'
            with patch.object(sync,'ROOT',root),patch.object(sync,'utcnow',return_value=now):
                sync.download_csv(store,2026,'I1')
            store.fetch.assert_called_once()
            store.persist.assert_called_once_with(path)

    def test_missing_standings_key_is_an_explicit_failure(self):
        from fetch_org_standings import download
        with patch.dict(os.environ, {'FOOTBALL_DATA_ORG':''}):
            with self.assertRaises(ValueError):
                download(Mock(),Path('.'),datetime.now(timezone.utc))

    def test_blocked_archive_and_failed_csv_do_not_stop_other_sources(self):
        store = Mock()
        with patch('scheduled_sync.download_archive', side_effect=RuntimeError('acquisition blocked')), \
             patch('scheduled_sync.download_csv', side_effect=[ValueError(),None,None,None,None,None]) as csv, \
             patch('scheduled_sync.download_sportmonks') as sport:
            failures = download(store, 2026)
        self.assertEqual(len(failures), 2)
        self.assertEqual(csv.call_count, 6)
        sport.assert_called_once_with(store)

    def test_partial_run_imports_but_does_not_mark_full_success(self):
        import scheduled_sync as sync
        from contextlib import ExitStack
        conn = Mock()
        conn.info.host = 'example.com'
        conn.info.port = 5432
        conn.execute.return_value.fetchone.return_value = (True,)
        connection = Mock()
        connection.__enter__ = Mock(return_value=conn)
        connection.__exit__ = Mock(return_value=False)
        store = Mock()
        store.calls = {}
        with ExitStack() as stack:
            stack.enter_context(patch.object(sys, 'argv', ['scheduled_sync.py']))
            for name, value in {'connect':Mock(return_value=connection),'Store':Mock(return_value=store),
                'load_config':Mock(),'download':Mock(return_value=[dict(stage='catalogue',reason='blocked')]),
                'download_standings':Mock(),'download_availability':Mock(return_value={'status':'cached'}),
                'local_snapshot':Mock(return_value={}), 'coverage':Mock(return_value={}),
                'import_snapshot':Mock(return_value={'updated':True,'changed_fixtures':2}),
                'write_summary':Mock()}.items():
                stack.enter_context(patch.object(sync,name,value))
            stack.enter_context(patch('fetch_org_standings.download'))
            stack.enter_context(patch.object(sync.fetch_provider,'load_env'))
            self.assertEqual(sync.main(),1)
            sync.import_snapshot.assert_called_once()
        self.assertFalse(any(c.args[0]=='last_success' for c in store.set.call_args_list))
        self.assertEqual(store.set.call_args.args[1]['status'],'partial')

    def test_backup_guard_only_accepts_today_success_marker(self):
        now = datetime(2026,10,13,8,tzinfo=timezone.utc)
        self.assertTrue(completed_today('2026-10-13T05:30:00+00:00', now))
        for value in (None, '', 'invalid', '2026-10-13T05:30:00',
                      '2026-10-12T05:30:00+00:00', '2026-10-13T09:30:00+00:00'):
            self.assertFalse(completed_today(value, now))

    def test_summary_lists_partial_coverage_and_omits_internal_label(self):
        base = dict(provider='p',fixture='1',league='League',season='S',date='2026-10-12',stats={})
        snapshot = dict(players=[],teams=[{**base,'id':1,'team':'A','name':'A'},
                                         {**base,'id':2,'team':'B','name':'B','stats':{'shots-on-target':0}}],warnings=[])
        data = coverage(snapshot)
        self.assertEqual(data['leagues'][0]['shots_on_target'], 1)
        self.assertIsNone(data['leagues'][0]['latest_player_match'])
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)/'summary.md'
            with patch.dict(os.environ, {'GITHUB_STEP_SUMMARY':str(target)}):
                write_summary(dict(status='success',coverage=data,requests={'understat':2}))
            text = target.read_text(encoding='utf-8')
            self.assertIn('1/2', text)
            self.assertNotIn('understat', text.lower())

    def snapshot(self):
        return {'players':[{'provider':'p','fixture':1,'id':4,'fetched_at':'old','stats':{'goals':0}}],
                'teams':[{'provider':'p','fixture':1,'id':2,'fetched_at':'old','stats':{'goals':1}}]}

    def test_timestamp_and_order_are_not_changes(self):
        old=self.snapshot();new=copy.deepcopy(old)
        for row in new['players']+new['teams']: row['fetched_at']='new'
        self.assertEqual(changed_fixtures(new,old['players'],old['teams']),set())

    def test_correction_removal_and_new_fixture(self):
        old=self.snapshot();new=copy.deepcopy(old)
        new['players'][0]['stats']['goals']=1
        self.assertEqual(changed_fixtures(new,old['players'],old['teams']),{('p','1')})
        new['players']=[]
        self.assertEqual(changed_fixtures(new,old['players'],old['teams']),{('p','1')})
        new=copy.deepcopy(old);new['teams'][0]['fixture']=2
        self.assertIn(('p','2'),changed_fixtures(new,old['players'],old['teams']))

    def test_subset_does_not_delete_other_fixtures(self):
        old=self.snapshot();extra={**old['teams'][0],'fixture':99}
        self.assertEqual(changed_fixtures(old,old['players'],old['teams']+[extra]),set())

    def test_untrusted_cache_paths_rejected(self):
        for path in ['../../.env','data/providers/understat/../../.env','data/providers/sportmonks/cache/token.json']:
            self.assertIsNone(ALLOWED.fullmatch(path))
        self.assertIsNotNone(ALLOWED.fullmatch('data/providers/understat/match-123.json'))
        from fetch_understat import LEAGUES
        for league in LEAGUES:
            with self.subTest(league=league):
                self.assertIsNotNone(ALLOWED.fullmatch(f'data/providers/understat/league-{league}-2026.json'))
        self.assertIsNone(ALLOWED.fullmatch('data/providers/understat/league-Unknown-2026.json'))

    def test_retry_after_seconds_and_date(self):
        now=datetime(2026,10,11,tzinfo=timezone.utc)
        self.assertEqual(retry_delay('7200',now),7200)
        self.assertEqual(retry_delay('Sun, 11 Oct 2026 02:00:00 GMT',now),7200)
        self.assertEqual(retry_delay(None,now),21600)

    def test_rate_limit_stops_and_persists_cooldown(self):
        store=Store(Mock());store.reserve=Mock();store.set=Mock()
        error=HTTPError('https://example.com',429,'limited',{'Retry-After':'7200'},None)
        with patch('scheduled_sync.archive.read_response',side_effect=error) as call:
            with self.assertRaises(RuntimeError):store.fetch('understat','https://example.com')
        call.assert_called_once();store.reserve.assert_called_once_with('understat')
        self.assertEqual(store.set.call_args.args[0],'cooldown:understat')

    def test_exhausted_budget_never_calls_provider(self):
        store=Store(Mock());store.get=Mock(return_value=0)
        store.conn.execute.return_value.fetchone.return_value=None
        with patch('scheduled_sync.archive.read_response') as call:
            with self.assertRaises(RuntimeError):store.fetch('understat','https://example.com')
        call.assert_not_called()

    def test_persistent_block_never_calls_provider(self):
        store=Store(Mock());store.get=Mock(return_value=True)
        with patch('scheduled_sync.archive.read_response') as call:
            with self.assertRaisesRegex(RuntimeError,'manual review'):
                store.fetch('understat','https://example.com')
        call.assert_not_called();store.conn.execute.assert_not_called()

    def test_forbidden_sets_persistent_block(self):
        store=Store(Mock());store.reserve=Mock();store.set=Mock()
        error=HTTPError('https://example.com',403,'forbidden',{},None)
        with patch('scheduled_sync.archive.read_response',side_effect=error):
            with self.assertRaises(RuntimeError):store.fetch('understat','https://example.com')
        store.set.assert_any_call('blocked:understat',True)

    def test_html_challenge_never_replaces_cache(self):
        with tempfile.TemporaryDirectory() as directory, patch('scheduled_sync.ROOT',Path(directory)):
            store=Store(Mock());store.fetch=Mock(return_value=b'<html>Challenge</html>');store.set=Mock();store.persist=Mock()
            with self.assertRaisesRegex(RuntimeError,'manual review'):
                store.understat('getMatchData/1','match-1.json',True)
            store.set.assert_called_once_with('blocked:understat',True)
            store.persist.assert_not_called()

    def test_portugal_csv_normalizes_team_metrics(self):
        import csv_stats
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'P1_2026-27.csv'
            path.write_text('Div,Date,HomeTeam,AwayTeam,FTHG,FTAG,HTHG,HTAG,HS,AS\nP1,01/10/2026,Home,Away,2,1,1,0,12,8\n')
            self.assertEqual(csv_stats.files(Path(directory)),[path])
            rows,warnings=csv_stats.load_rows([path])
            self.assertEqual(warnings,[])
            self.assertEqual(rows[0]['league'],'Primeira Liga')
            self.assertEqual(rows[0]['stats']['shots-total'],12)
            self.assertIsNone(rows[0]['stats']['shots-on-target'])
            self.assertIsNotNone(ALLOWED.fullmatch('data/raw/P1_2026-27.csv'))

    def test_recent_checks_skip_unchanged_csv_and_sportmonks(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'data/raw').mkdir(parents=True)
            for code in ('I1','E0','SP1','D1','F1','P1'):
                path=root/f'data/raw/{code}_2026-27.csv'
                path.write_text('cached');os.utime(path,(1,1))
            store=Mock();store.get.return_value=time.time()
            with patch('scheduled_sync.ROOT',root),patch('scheduled_sync.LEAGUES',()),patch.dict(os.environ,{'SPORTMONKS_TOKEN':'test'}):
                download(store,2026)
            store.fetch.assert_not_called()


if __name__=='__main__':unittest.main()
