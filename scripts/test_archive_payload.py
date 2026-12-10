import copy
import gzip
import io
import json
from email.message import Message
from urllib.request import Request
from unittest import TestCase
from unittest.mock import patch

import archive_payload as feed


class Response(io.BytesIO):
    status = 200

    def __init__(self, content, mime):
        super().__init__(content)
        self.headers = Message()
        self.headers['Content-Type'] = mime

    def geturl(self):
        return feed.BASE + 'getMatchData/1'


class ArchiveBoundaryTests(TestCase):
    def read(self, raw, mime='application/json'):
        with patch.object(feed, 'build_opener') as opener:
            opener.return_value.open.return_value = Response(raw, mime)
            return feed.read_response(Request(feed.BASE + 'getMatchData/1'))

    def test_limit_applies_before_and_after_decompression(self):
        with patch.object(feed, 'LIMIT', 100):
            self.assertEqual(self.read(gzip.compress(b'{}')), b'{}')
            for raw in (b' ' * 101, gzip.compress(b' ' * 101)):
                with self.assertRaises(feed.InvalidFeed):
                    self.read(raw)

    def test_wrong_mime_and_foreign_host_rejected(self):
        with self.assertRaises(feed.InvalidFeed):
            self.read(b'{}', 'application/octet-stream')
        with patch.object(feed, 'build_opener') as opener:
            with self.assertRaises(feed.InvalidFeed):
                feed.read_response(Request('https://example.org/getMatchData/1'))
            opener.assert_not_called()
        with self.assertRaises(feed.InvalidFeed):
            feed.NoRedirect().redirect_request(None, None, 302, '', {}, 'https://example.org/')

    def test_minimal_fields_only(self):
        p = dict(player_id='2', team_id='3', player='A. Smith', position='GK', unused='discard')
        rows = {'h': {'10':p}, 'a': {'20':{**p,'team_id':'4','player_id':'5'}}}
        data = dict(rosters=rows, shots={'h':[], 'a':[]}, tmpl='discard')
        clean = feed.sports_data(json.dumps(data).encode(), 'getMatchData/1')
        self.assertEqual(set(clean), {'rosters','shots'})
        self.assertNotIn('unused', clean['rosters']['h']['10'])
        for key, value in [('player','<unrelated>'), ('time',{'unexpected': 1}), ('player_id','x')]:
            invalid = copy.deepcopy(data)
            invalid['rosters']['h']['10'][key] = value
            with self.assertRaises(feed.InvalidFeed):
                feed.sports_data(json.dumps(invalid).encode(), 'getMatchData/1')
