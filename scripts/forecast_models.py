"""Batch training. Only match dates strictly before prediction time enter the features."""
from collections import defaultdict, deque
from datetime import date
from itertools import groupby
import math
from statistics import mean

import lightgbm as lgb
import numpy as np
from scipy.optimize import minimize

from forecasting import distribution


MIN_GAMES = 5
FEATURES = {
    'home':'Fattore campo', 'elo':'Differenza Elo', 'pace':'Gol medi del campionato',
    'attack':'Gol segnati', 'defence':'Gol concessi dagli avversari',
    'shots':'Tiri in porta', 'allowed':'Tiri in porta concessi dagli avversari',
    'pressure':'Incrocio tra tiri prodotti e concessi', 'xg':'xG prodotti',
    'xga':'xG concessi dagli avversari', 'form':'Punti nelle ultime cinque',
    'opponent_form':'Punti avversari nelle ultime cinque',
    'venue_attack':'Gol sul campo attuale', 'venue_defence':'Gol concessi sul campo avversario',
    'rest':'Giorni dall’ultima gara di campionato',
}


def matches(rows, cutoff, odds):
    pairs = defaultdict(dict)
    for row in rows:
        if row['date'] < cutoff and row.get('venue') in ('home','away'):
            key = (row['league'],row['season'],row['provider'],row['fixture'])
            if row['venue'] in pairs[key]:
                raise ValueError('Duplicate team in fixture')
            pairs[key][row['venue']] = row
    result = []
    seen = set()
    for (league,season,_,_), pair in pairs.items():
        if len(pair) != 2:
            continue
        h, a = pair['home'], pair['away']
        if (h['team'] == a['team'] or h['date'] != a['date']
                or h.get('opponent') != a['team'] or a.get('opponent') != h['team']):
            continue
        key = (league,season,h['date'],h['team'],a['team'])
        goals = [h['stats'].get('goals'),a['stats'].get('goals')]
        if any(type(n) not in (int,float) or not 0 <= n <= 50 or n != int(n) for n in goals):
            continue
        if key in seen:
            raise ValueError('Unreconciled duplicate match')
        seen.add(key)
        result.append(dict(league=league, season=season, date=h['date'], home=h['team'], away=a['team'],
                           goals=goals, stats=[h['stats'],a['stats']], odds=odds.get((*key,*goals),{})))
    return sorted(result,key=lambda g:(g['date'],g['league'],g['home'],g['away']))


def average(games, field):
    values = [g[field] for g in games if g[field] is not None]
    return mean(values) if values else None


class Form:
    """Rolling league-season state. Update once all fixtures of a day have been scored."""
    def __init__(self):
        self.elo = defaultdict(lambda: 1500.0)
        self.recent = defaultdict(lambda: deque(maxlen=10))
        self.count = defaultdict(int)
        self.observed = defaultdict(int)
        self.sums = defaultdict(float)
        self.total_goals = 0
        self.games = 0

    def record(self, game):
        home, away = game['home'], game['away']
        h, a = game['goals']
        expected = 1/(1+10**((self.elo[away]-self.elo[home]-60)/400))
        change = 20 * ((1 if h>a else 0.5 if h==a else 0)-expected)
        self.elo[home] += change
        self.elo[away] -= change
        self.total_goals += h+a
        self.games += 1
        for i,club in enumerate((home,away)):
            gf, ga = game['goals'][i], game['goals'][1-i]
            own, other = game['stats'][i],game['stats'][1-i]
            self.count[club] += 1
            self.recent[club].append(dict(date=game['date'],home=i==0,goals=gf,conceded=ga,
                points=3 if gf>ga else 1 if gf==ga else 0, shots=own.get('shots-on-target'),
                allowed=other.get('shots-on-target'), xg=own.get('xg'), xga=other.get('xg')))
            for key in ('goals', 'shots', 'xg'):
                value = self.recent[club][-1][key]
                if value is not None:
                    self.observed[key] += 1
                    self.sums[key] += value

    def patterns(self, team, opponent):
        """Only highlight two-sided differences with coverage on both sides."""
        attack, defence = self.recent[team], self.recent[opponent]
        result = {}
        for key, against in [('shots','allowed'), ('goals','conceded'), ('xg','xga')]:
            count = self.observed[key]
            baseline = self.sums[key] / count if count else None
            samples = [sum(row[field] is not None for row in rows)
                       for rows,field in ((attack,key),(defence,against))]
            signal = None
            if count >= 30 and min(samples) >= MIN_GAMES:
                # Compare at display precision to avoid highlighting rounded ties.
                a, b, ref = (round(value,2) for value in
                             (average(attack,key), average(defence,against), baseline))
                if min(a,b) > ref:
                    signal = 'above'
                elif max(a,b) < ref:
                    signal = 'below'
            result[key] = dict(samples=samples, baseline=baseline, observed=count, signal=signal)
        return result

    def features(self, game):
        home, away = game['home'], game['away']
        if min(self.count[home],self.count[away]) < MIN_GAMES:
            return None
        rows = []
        for team,opponent in [(home,away),(away,home)]:
            own, rival = list(self.recent[team]),list(self.recent[opponent])
            shots, allowed = average(own,'shots'),average(rival,'allowed')
            at_home = team == home
            rest = (date.fromisoformat(game['date'])-date.fromisoformat(own[-1]['date'])).days
            rows.append(dict(home=int(at_home), elo=self.elo[team]-self.elo[opponent],
                pace=self.total_goals / self.games, attack=average(own,'goals'),
                defence=average(rival,'conceded'), shots=shots, allowed=allowed,
                pressure=shots*allowed if None not in (shots,allowed) else None,
                xg=average(own,'xg'), xga=average(rival,'xga'), form=average(own[-5:],'points'),
                opponent_form=average(rival[-5:],'points'),
                venue_attack=average([r for r in own if r['home']==at_home],'goals'),
                venue_defence=average([r for r in rival if r['home']!=at_home],'conceded'),
                rest=rest))
        return rows


def features_by_date(games):
    states = defaultdict(Form)
    for _,day in groupby(games,key=lambda g:g['date']):
        batch = list(day)
        for g in batch:
            g['features'] = states[g['league'],g['season']].features(g)
        for g in batch:
            states[g['league'],g['season']].record(g)
    return states


def fit_dc(games, cutoff):
    """Time-weighted Dixon-Coles likelihood with shrinkage for short seasons."""
    clubs = sorted({g[s] for g in games for s in ('home','away')})
    indices = {name:i for i,name in enumerate(clubs)}
    n = len(clubs)
    h = np.array([indices[g['home']] for g in games])
    a = np.array([indices[g['away']] for g in games])
    x,y = np.array([g['goals'] for g in games]).T
    day = date.fromisoformat(cutoff)
    weights = np.array([0.5**((day-date.fromisoformat(g['date'])).days/90) for g in games])

    def loss(params):
        base, advantage, rho = params[:3]
        attack, defence = params[3:3+n],params[3+n:]
        log_h = base + advantage + attack[h] + defence[a]
        log_a = base + attack[a] + defence[h]
        lh, la = np.exp(log_h), np.exp(log_a)
        tau = np.select([(x==0)&(y==0), (x==0)&(y==1), (x==1)&(y==0), (x==1)&(y==1)],
                        [1-lh*la*rho, 1+lh*rho, 1+la*rho, 1-rho],default=1.)
        likelihood = x*log_h - lh + y*log_a - la + np.log(np.maximum(tau,1e-10))
        penalty = 5*np.sum(params[3:]**2) + 10*rho**2 + 2*(advantage-0.18)**2
        return penalty - weights @ likelihood

    bounds = [(-1.,1.),(-0.5,0.8),(-0.20,0.20)] + [(-1.,1.)]*(2*n)
    fit = minimize(loss, np.r_[0.2,0.18,0.,np.zeros(2*n)],method='L-BFGS-B',bounds=bounds)
    if not fit.success or not np.isfinite(fit.fun):
        raise ValueError('Dixon-Coles optimization failed')
    base, advantage, rho = fit.x[:3]
    attack, defence = fit.x[3:3+n],fit.x[3+n:]

    def predict(game):
        i,j = indices[game['home']],indices[game['away']]
        return [math.exp(base+advantage+attack[i]+defence[j]),
                math.exp(base+attack[j]+defence[i]),float(rho)]
    return predict


def matrix(features):
    return np.array([[r[key] for key in FEATURES] for r in features],dtype=float)


def fit_ml(games):
    eligible = [g for g in games if g['features']]
    if len(eligible)<100:
        return None
    inputs = matrix([r for g in eligible for r in g['features']])
    goals = np.array([v for g in eligible for v in g['goals']],dtype=float)
    dataset = lgb.Dataset(inputs,label=goals,feature_name=list(FEATURES))
    return lgb.train(dict(objective='poisson',learning_rate=0.045,num_leaves=7,
                          min_data_in_leaf=35,lambda_l2=5,verbosity=-1,seed=42,
                          deterministic=True,force_col_wise=True,num_threads=1),
                     dataset,num_boost_round=65)


def predict_ml(model, features):
    inputs = matrix(features)
    rates = model.predict(inputs,num_threads=1).tolist()
    # TreeSHAP scores are additive on the log-rate scale for Poisson regression.
    contributions = model.predict(inputs,pred_contrib=True,num_threads=1)
    explanations = []
    for row,values in zip(features,contributions):
        factors = [dict(label=label, value=row[key], effect=float(effect))
                   for (key,label),effect in zip(FEATURES.items(),values[:-1]) if effect]
        explanations.append(sorted(factors,key=lambda r:abs(r['effect']),reverse=True)[:4])
    return rates, explanations


def validate(games):
    """Expanding chronological folds. Current match prices only score the benchmark."""
    days = sorted({g['date'] for g in games})
    blocks = np.array_split(days[len(days)//2:],4)
    for block in blocks:
        if not len(block):
            continue
        train = [g for g in games if g['date']<block[0]]
        model = fit_ml(train)
        if model is None:
            continue
        fits, known = {}, {}
        for g in games:
            if not (block[0]<=g['date']<=block[-1]) or not g['features']:
                continue
            key = g['league'],g['season']
            if key not in fits:
                previous = [r for r in train if (r['league'],r['season'])==key]
                fits[key] = fit_dc(previous,str(block[0])) if len(previous)>=30 else None
                known[key] = {r[side] for r in previous for side in ('home','away')}
            if not fits[key] or not {g['home'],g['away']}.issubset(known[key]):
                continue
            rates = model.predict(matrix(g['features']),num_threads=1)
            g['test'] = dict(dc=distribution(*fits[key](g))['over'],ml=distribution(*rates)['over'])
            prices = g['odds'].get('pre',{}).get('total')
            if prices:
                over,under = prices
                g['test']['market'] = under/(over+under)


def validation_summary(games):
    tested = [g for g in games if g.get('test')]
    with_market = [g for g in tested if 'market' in g['test']]
    sample = with_market or tested
    if not sample:
        return None
    keys = ['dc','ml','market'] if with_market else ['dc','ml']
    scores = {key:mean((g['test'][key]-(sum(g['goals'])>2))**2 for g in sample) for key in keys}
    return dict(count=len(sample), start=sample[0]['date'], end=sample[-1]['date'], scores=scores)
