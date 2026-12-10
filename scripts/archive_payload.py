"""Network boundary for the match archive. Persist only fields used by analytics."""
from datetime import datetime
import html
import json
import re
import unicodedata
from urllib.request import build_opener, HTTPRedirectHandler
import zlib

BASE = 'https://understat.com/'
LEAGUES = ('Serie_A', 'EPL', 'La_liga', 'Bundesliga', 'Ligue_1')
LIMIT = 4 * 1024 * 1024


class InvalidFeed(ValueError):
    pass


def require(condition):
    if not condition:
        raise InvalidFeed('Unexpected sports feed content')


def filename(route):
    parts = route.split('/')
    if len(parts) == 2 and parts[0] == 'getMatchData' and re.fullmatch('[0-9]{1,12}', parts[1]):
        return 'match-' + parts[1] + '.json'
    if (len(parts) == 3 and parts[0] == 'getLeagueData' and parts[1] in LEAGUES
            and re.fullmatch('20[0-9]{2}', parts[2])):
        return f'league-{parts[1]}-{parts[2]}.json'
    raise InvalidFeed('Unexpected archive route')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise InvalidFeed('Unexpected archive redirect')


def read_response(request):
    url = request.full_url
    require(url.startswith(BASE))
    filename(url[len(BASE):])
    with build_opener(NoRedirect()).open(request, timeout=30) as response:
        require(response.status == 200 and response.geturl() == url)
        mime = response.headers.get_content_type()
        require(mime in ('application/json', 'text/json', 'text/html'))
        raw = response.read(LIMIT + 1)
    require(len(raw) <= LIMIT)
    if raw.startswith(b'\x1f\x8b'):
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            raw = decoder.decompress(raw, LIMIT + 1)
        except zlib.error as exc:
            raise InvalidFeed('Invalid gzip') from exc
        require(len(raw) <= LIMIT and decoder.eof and not decoder.unused_data)
    if mime == 'text/html':
        require(raw.lstrip().startswith(b'<') and maintenance_notice(raw))
        # Forward just the status marker. The parser never receives the HTML body.
        return b'<title>Understat.com</title>We will come back soon'
    return raw


def maintenance_notice(raw):
    page = raw.lower()
    return b'<title>understat.com</title>' in page and b'we will come back soon' in page


def number(value, *, optional=False, integer=False):
    if optional and value is None:
        return None
    pattern = r'[0-9]{1,12}' if integer else r'[0-9]{1,8}(?:\.[0-9]{1,24})?'
    require(type(value) in (str, int, float) and re.fullmatch(pattern, str(value)))
    return value


def name(value):
    require(isinstance(value, str) and 0 < len(value) <= 120)
    require(all(c.isalnum() or unicodedata.category(c).startswith('M') or c in " .-’'()&"
                for c in html.unescape(value)))
    return value


def fixture(m):
    require(type(m['isResult']) is bool)
    stamp = m['datetime']
    datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S')
    result = dict(id=number(m['id'], integer=True), isResult=m['isResult'], datetime=stamp)
    for side in ('h', 'a'):
        result[side] = dict(id=number(m[side]['id'], integer=True), title=name(m[side]['title']))
    for field in ('goals', 'xG'):
        result[field] = {s: number(m[field][s], optional=True, integer=field == 'goals') for s in ('h', 'a')}
    return result


def player(p):
    row = {k: number(p[k], integer=True) for k in ('team_id', 'player_id')}
    require(p['position'] in ('GK','DL','DC','DR','DML','DMC','DMR','ML','MC','MR',
                              'AML','AMC','AMR','FWL','FW','FWR','Sub'))
    row.update(player=name(p['player']), position=p['position'])
    for k in ('goals','own_goals','shots','time','yellow_card','key_passes','assists'):
        row[k] = number(p.get(k), optional=True, integer=True)
    for k in ('xG','xA','xGChain','xGBuildup'):
        row[k] = number(p.get(k), optional=True)
    return row


def shot(s, match_id):
    require(str(number(s['match_id'], integer=True)) == match_id)
    require(s['result'] in ('Goal','OwnGoal','SavedShot','ShotOnPost','BlockedShot','MissedShots'))
    require(s['situation'] in ('OpenPlay','FromCorner','SetPiece','DirectFreekick','Penalty'))
    return dict(player_id=number(s['player_id'], integer=True), match_id=s['match_id'],
                result=s['result'], situation=s['situation'], xG=number(s.get('xG'), optional=True))


def sports_data(raw, route):
    filename(route)
    require(len(raw) <= LIMIT)
    try:
        data = json.loads(raw.decode('utf-8'))
        if route.startswith('getLeagueData/'):
            dates = data['dates']
            require(isinstance(dates, list) and 0 < len(dates) <= 1000)
            return {'dates': [fixture(m) for m in dates]}
        result = {'rosters': {}, 'shots': {}}
        for field in result:
            require(set(data[field]) == {'h','a'})
        for side in ('h','a'):
            roster = data['rosters'][side]
            shots = data['shots'][side]
            require(isinstance(roster, dict) and 1 <= len(roster) <= 60)
            require(isinstance(shots, list) and len(shots) <= 200)
            result['rosters'][side] = {number(k, integer=True): player(p) for k,p in roster.items()}
            result['shots'][side] = [shot(s, route.split('/')[1]) for s in shots]
        return result
    except (ValueError, KeyError, TypeError, RecursionError, AttributeError) as exc:
        raise InvalidFeed('Invalid sports feed; previous cache retained') from exc
