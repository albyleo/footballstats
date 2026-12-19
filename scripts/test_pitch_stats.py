import copy
from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import pitch_stats
import provider_stats
import premium_stats
import sync_pitchapi
from check_coverage import coverage


def fixture(day):
    base = dict(league='La Liga',season='2026/2027',date=day)
    sheet = dict(**base,fixture='m_'+day,home='Real Madrid',away='Betis',teams=[],players=[])
    rows = []
    for venue,goals,opponent in [('home',2,'away'),('away',0,'home')]:
        name = sheet[venue]
        rows.append(dict(**base,provider='football-data.co.uk',team=name,name=name,fixture='csv:'+day,
                         id=name,venue=venue,league_id='csv:SP1',opponent=sheet[opponent],
                         stats={'goals':goals,'corners':0},fetched_at=day,starters=[]))
        sheet['teams'].append(dict(id=name,venue=venue,stats={'goals':goals,'corners':1,'xg':1.3}))
        for i in range(11):
            sheet['players'].append(dict(player_id=venue+str(i),name=name+str(i),team_id=name,
                                         minutes=90,starter=True,stats={'goals':0,'fouls':None}))
    sheet['players'][0].update(player_id='p_217YMB',name='Kylian Mbappé')
    return rows,sheet


class PitchTests(unittest.TestCase):
    def test_confirmed_early_fixture_is_replaced_by_csv_without_duplication(self):
        rows,sheet = fixture('2026-12-19')
        sheet.update(early=dict(code='SP1',ht=[1,0]),acquired_at='2026-12-19T18:00:00Z')
        sheet['teams'][0]['stats']['shots-on-target'] = 7
        self.assertEqual(pitch_stats.merge([],[],[sheet]),([],[]))
        earlier,_ = fixture('2026-10-10')
        earlier[0]['venue'],earlier[1]['venue'] = 'away','home'
        snap = dict(players=[],teams=earlier,warnings=[],catalog={},sync=None,pitch_reports=[sheet])
        ps,ts,_ = premium_stats.observations(snap)
        self.assertEqual((len(ps),len(ts)),(22,4))
        self.assertEqual(ts[-1]['stats']['shots-on-target-conceded'],7)
        self.assertEqual(ts[-1]['stats']['first-half-goals-conceded'],1)
        self.assertEqual(next(coverage(snap))['covered'],1)
        self.assertEqual(len(provider_stats.report('teams','goals',snapshot=snap)['rows']),2)
        snap['teams'] = rows
        ps,ts,_ = premium_stats.observations(snap)
        self.assertEqual((len(ps),len(ts)),(22,2))
        self.assertEqual(ts[0]['provider'],'football-data.co.uk')
        self.assertEqual(ts[0]['stats']['corners'],0)
        self.assertEqual(ts[0]['stats']['shots-on-target'],7)
        rows[0]['stats']['goals'] = 4
        ps,ts,_ = premium_stats.observations(snap)
        self.assertEqual((len(ps),len(ts)),(0,2))
        self.assertEqual(ts[0]['stats']['goals'],4)

    def test_incomplete_early_sheet_never_creates_a_result(self):
        rows,sheet = fixture('2026-12-19')
        sheet.update(early=dict(code='SP1',ht=[None,None]),acquired_at=sheet['date'])
        sheet['players'].pop()
        rows = [dict(r,date='2026-10-10',opponent='Other') for r in rows]
        self.assertEqual(pitch_stats.merge([],rows,[sheet]),([],rows))

    def test_recent_results_need_correct_date_teams_and_finished_status(self):
        teams,_ = fixture('2026-10-10')
        now = datetime(2026,12,19,17,tzinfo=timezone.utc)
        row = dict(id=45,competition={'code':'PD'},season={'startDate':'2026-08-03'},
                   utcDate='2026-12-19T12:30:00Z',status='FINISHED',
                   homeTeam={'shortName':'Real Madrid'},awayTeam={'shortName':'Real Betis'},
                   score=dict(fullTime=dict(home=2,away=0),halfTime=dict(home=3,away=0)))
        data = dict(resultSet={'count':1},matches=[row])
        item, = sync_pitchapi.recent_results(data,teams,now,2026)
        self.assertEqual(item['early']['ht'],[None,None])
        self.assertTrue(item['early']['score_verified'])
        for status in ('POSTPONED','IN_PLAY','SUSPENDED'):
            row['status']=status
            self.assertEqual(sync_pitchapi.recent_results(data,teams,now,2026),[])
        row['status']='TIMED'
        item, = sync_pitchapi.recent_results(data,teams,now,2026)
        self.assertFalse(item['early']['score_verified'])
        m=dict(id='m_1',date='2026-12-19',time_utc=row['utcDate'],status='finished',
               home_team=dict(id='h'),away_team=dict(id='a'),score_home=2,score_away=0)
        listing=dict(date=m['date'],matches=[dict(m,league={'id':'L'})])
        self.assertTrue(sync_pitchapi.confirmed_today(listing,m,'L'))
        for change in (dict(status='ongoing'),dict(score_home=1),dict(home_team={'id':'a'})):
            listing['matches']=[dict(m,league={'id':'L'},**change)]
            self.assertFalse(sync_pitchapi.confirmed_today(listing,m,'L'))

    def test_two_sources_one_profile_and_one_fixture(self):
        old,first = fixture('2026-10-10')
        new,second = fixture('2026-11-10')
        player = dict(old[0],name='Kylian Mbappe-Lottin',id='old:9',minutes=85,
                      starter=True,stats={'goals':2})
        first['players'][0]['stats']['fouls'] = 1
        snapshot = dict(players=[player],teams=old+new,catalog={},warnings=[],sync=None,
                        pitch_reports=[first,second,second])
        original = copy.deepcopy(snapshot)
        entry, = provider_stats.report('players','goals',search='Kylian',snapshot=snapshot)['rows']
        self.assertEqual((entry['matches'],entry['starts'],entry['total'],entry['club_games_with_players']),(2,2,2,2))
        detail = premium_stats.report('players','La Liga',entity=entry['entity_id'],metric='fouls',snapshot=snapshot)
        self.assertEqual([r['value'] for r in detail['primary']['series']],[1,None])
        club, = provider_stats.report('teams','corners',team='Real Madrid',snapshot=snapshot)['rows']
        self.assertEqual((club['matches'],club['total'],club['coverage']['xg']),(2,0,2))
        self.assertEqual(snapshot,original)

    def test_score_conflict_rejects_entire_sheet(self):
        rows,sheet = fixture('2026-11-10')
        sheet['teams'][1]['stats']['goals'] = 2
        self.assertEqual(pitch_stats.merge([],rows,[sheet]),([],rows))

    def test_missing_minutes_preserve_confirmed_start_but_exclude_from_per90(self):
        old,first = fixture('2026-10-01')
        new,second = fixture('2026-10-07')
        first['players'][0]['stats']['goals'] = 1
        second['players'][0]['stats']['goals'] = 2
        second['players'][0]['minutes'] = None
        snap = dict(players=[],teams=old+new,warnings=[],catalog={},sync=None,pitch_reports=[first,second])
        row, = provider_stats.report('players','goals',search='Kylian',snapshot=snap)['rows']
        self.assertEqual((row['matches'],row['starts'],row['total'],row['minutes_covered'],row['per90']),(2,2,3,1,1))
        report = premium_stats.report('players','La Liga',entity=row['entity_id'],metric='goals',basis='per90',snapshot=snap)
        self.assertEqual([item['value'] for item in report['primary']['series']],[1,None])

    def test_date_or_venue_conflict_does_not_duplicate_a_game(self):
        rows,sheet = fixture('2026-11-10')
        for date,reverse in [('2026-11-09',False),('2026-11-10',True)]:
            earlier = [dict(r,provider='understat',fixture='old',date=date) for r in rows]
            if reverse:
                earlier[0]['venue'],earlier[1]['venue'] = 'away','home'
            snap = dict(players=[],teams=rows+earlier,warnings=[],pitch_reports=[sheet])
            players,teams,warnings = premium_stats.observations(snap)
            self.assertEqual((len(players),len(teams)),(22,2))
            self.assertTrue(warnings)

    def test_variant_requires_two_matching_dates_and_minutes(self):
        old,first = fixture('2026-10-01')
        other,second = fixture('2026-10-07')
        new,third = fixture('2026-10-14')
        for sheet in (first,second,third):
            sheet['players'][1]['name'] = 'Alex Example'
        players = [dict(r,name='Alexander Example',id='legacy',minutes=89,starter=True)
                   for r in (old[0],other[0])]
        rows = old+other+new
        for reports,expected in [([first,third],'home1'),([first,second,third],'legacy')]:
            result,_ = pitch_stats.merge(players,rows,reports)
            self.assertEqual(next(p['id'] for p in result if p.get('source_fixture')==third['fixture']
                                  and p['pitch_id']=='home1'),expected)

    def test_ambiguous_names_keep_separate_identifiers(self):
        rows,sheet = fixture('2026-11-10')
        players = [dict(rows[0],date='2026-09-01',id=i,name='Kylian Mbappe-Lottin',minutes=90) for i in [1,2]]
        enriched,_ = pitch_stats.merge(players,rows,[sheet])
        self.assertEqual(enriched[2]['id'],'p_217YMB')

    def test_only_complete_sides_count_in_post_import_audit(self):
        rows,sheet = fixture('2026-11-10')
        snapshot = dict(players=[],teams=rows,warnings=[],pitch_reports=[sheet])
        self.assertEqual(next(coverage(snapshot))['covered'],1)
        sheet['players'].pop()
        self.assertEqual(next(coverage(snapshot))['covered'],0)

    def test_file_cache_consumes_no_additional_requests(self):
        with tempfile.TemporaryDirectory() as root, patch.object(sync_pitchapi,'CACHE',Path(root)), \
                patch.object(sync_pitchapi.pitch,'get',return_value={'ok':True}) as request:
            store = Mock(last_request=0)
            for _ in range(2):
                self.assertEqual(sync_pitchapi.get_json(store,'matches/m_1/stats','m_1-stats.json','test-key'),{'ok':True})
            request.assert_called_once()
            store.reserve.assert_called_once_with('pitchapi')
