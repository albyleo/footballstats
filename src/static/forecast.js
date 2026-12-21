'use strict';

const $ = id => document.getElementById(id);
const number = (x, digits=2) => x == null ? '—' : x.toLocaleString('it-IT', {
  minimumFractionDigits: digits, maximumFractionDigits: digits
});
const percent = x => number(100*x, 1) + '%';
const day = value => value ? value.slice(0,10).split('-').reverse().join('.') : '—';
const params = new URLSearchParams(location.search);
const names = {dc:'Dixon-Coles', ml:'LightGBM', market:'Mercato'};
const fields = ['league','season','team'];
const pageSize = 10;
let report, controller;
let model = params.get('model') === 'ml' ? 'ml' : 'dc';
let page = 0;
let selected = [[1,3],[0,2]];

function node(tag, content, style) {
  const item = document.createElement(tag);
  if (content != null) item.textContent = content;
  if (style) item.className = style;
  return item;
}

function profileURL(club) {
  if (!club) return '/premium';
  return '/premium?' + new URLSearchParams({kind:'teams', league:report.league,
    season:report.season, entity:club.entity, metric:'goals'});
}

function writeURL() {
  const query = new URLSearchParams({league:report.league, season:report.season, team:report.team, model});
  history.replaceState(null, '', location.pathname + '?' + query + location.hash);
}

function renderMatch() {
  const match = report.match;
  const available = Boolean(match?.dc);
  $('empty').hidden = available;
  $('estimates').hidden = $('model').hidden = !available;
  document.querySelector('.tabs a[href="#patterns"]').hidden = !available;
  if (!available) {
    const heading = match ? match.home+' – '+match.away+' · '+day(match.date) : report.team;
    const message = match ? 'Servono almeno 30 risultati di campionato e cinque precedenti per ciascuna squadra.'
      : 'Nessuna prossima gara disponibile nel calendario dei 35 giorni successivi al calcolo.';
    $('empty').replaceChildren(node('h2',heading),node('p',message),node('p',
      'Elo '+number(report.profile.elo,0)+' · '+report.profile.played+' gare · Ultimo risultato '+day(report.latest)));
    writeURL();
    return;
  }
  if (!match.ml) model = 'dc';
  const date = new Date(match.kickoff || match.date+'T12:00:00Z');
  const format = {weekday:'short',day:'numeric',month:'short',timeZone:'Europe/Rome'};
  const time = match.kickoff ? date.toLocaleTimeString('it-IT',{timeZone:'Europe/Rome',hour:'2-digit',minute:'2-digit'}) : '';
  $('game-time').textContent = report.league+'  /  '+date.toLocaleDateString('it-IT',format)+(time?' · '+time+' IT':'');
  $('game-note').textContent = 'Risultati al '+day(report.latest)+'  ·  Calendario del '+day(match.fetched_at);
  ['home','away'].forEach((side,i) => {
    const club = match.clubs[i];
    $(side).href = profileURL(club);
    $(side).replaceChildren(node('span', i?'Trasferta':'Casa','side-label'),node('i',null,'kit'),
      node('strong',match[side]),node('small','Elo '+number(club.elo,0)+' · '+club.played+' gare'));
  });
  renderPatterns(match);
  renderModel();
}

function renderModel() {
  const prediction = report.match[model];
  for (const button of $('model').children) {
    button.setAttribute('aria-pressed',String(button.dataset.model===model));
    button.disabled = !report.match[button.dataset.model];
  }
  $('chosen').textContent = names[model];
  $('rates').replaceChildren(node('span',number(prediction.rates[0])),node('i','–'),node('span',number(prediction.rates[1])));
  const labels = node('div',null,'outcome-labels');
  const bar = node('div',null,'bars');
  prediction.result.forEach((value,i) => {
    const item = node('div');
    item.append(node('small',['1 · Casa','X · Pari','2 · Ospiti'][i]),
      node('strong',percent(value),['home-tone','','away-tone'][i]));
    labels.append(item);
    const segment = node('span');
    segment.style.flexGrow = value;
    bar.append(segment);
  });
  $('outcomes').replaceChildren(labels,bar);
  const totals = node('div',null,'dual');
  for (const [label,p] of [['Over 2,5 gol',prediction.over],['Entrambe a segno',prediction.both]]) {
    const item = node('div');
    item.append(node('small',label),node('strong',percent(p)));
    totals.append(item);
  }
  $('totals').replaceChildren(totals);
  $('range-controls').replaceChildren(...['home','away'].map((side,i) => {
    const item = node('div',null,side);
    const row = node('div',null,'range-head');
    const label = node('label',report.match[side]);
    const select = node('select');
    select.id = label.htmlFor = 'range-'+side;
    for (let low=0;low<=5;low++) {
      for (let high=low+1;high<=6;high++) {
        const text = high===6 ? low+'+ gol' : low+'–'+high+' gol';
        select.add(new Option(text,[low,high].join(',')));
      }
    }
    select.value = selected[i].join(',');
    select.onchange = () => {
      selected[i] = select.value.split(',').map(Number);
      renderRanges();
    };
    const output = node('output');
    output.id = 'prob-'+i;
    output.setAttribute('for',select.id);
    row.append(label,select,output);
    const track = node('div',null,'track');
    const fill = node('span');
    fill.id = 'fill-'+i;
    track.append(fill);
    item.append(row,track);
    return item;
  }));
  renderRanges();
  writeURL();
}

function renderRanges() {
  const match = report.match;
  const grid = match[model].grid;
  const bin = i => i===6?'6+':String(i);
  const inside = (i,value) => value>=selected[i][0] && value<=selected[i][1];
  let joint = 0;
  const chances = [0,0];
  const peak = Math.max(...grid.flat());
  const cells = [node('span')];
  $('horizontal').textContent = 'Gol '+match.away;
  $('vertical').textContent = 'Gol '+match.home;
  $('heat').setAttribute('aria-label','Gol di '+match.home+' per riga e di '+match.away+' per colonna');
  grid.forEach((_,i) => cells.push(node('span',bin(i))));
  grid.forEach((row,i) => {
    cells.push(node('span',bin(i)));
    row.forEach((p,j) => {
      if (inside(0,i)) chances[0]+=p;
      if (inside(1,j)) chances[1]+=p;
      const active = inside(0,i) && inside(1,j);
      if (active) joint+=p;
      const label = bin(i)+' – '+bin(j)+'  ·  '+(p>0 && p<0.0001?'< 0,01%':number(100*p,2)+'%');
      const cell = node('button',p<0.0005?'<0,1':number(100*p,1),active?'in-range':'');
      const ratio = Math.sqrt(p/peak);
      cell.style.backgroundColor = 'color-mix(in srgb, var(--lime) '+Math.round(ratio*95)+'%, #20291d)';
      cell.style.color = ratio>0.43?'#10170b':'#eef4e7';
      cell.title = label;
      cell.setAttribute('aria-label',label);
      cell.onfocus = cell.onclick = cell.onpointerenter = () => $('point').textContent = label;
      cells.push(cell);
    });
  });
  $('heat').replaceChildren(...cells);
  $('point').textContent = 'Valori in % · Seleziona una cella per il risultato';
  chances.forEach((p,i) => {
    $('prob-'+i).textContent = percent(p);
    $('fill-'+i).style.width = 100*p+'%';
  });
  const combined = node('div',null,'combined');
  const text = node('div');
  text.append(node('span','Entrambi gli intervalli','joint-label'),node('small','Probabilità congiunta'));
  combined.append(text,node('strong',percent(joint)));
  $('joint').replaceChildren(combined);
}

function renderPatterns(match) {
  $('duels').replaceChildren();
  $('factors').replaceChildren();
  match.features.forEach((features,i) => {
    const side = i?'away':'home';
    const column = node('div',null,side);
    column.append(node('p',match[side]+'  →  '+match[i?'home':'away'],'club-title'));
    for (const [label,own,against] of [['Tiri in porta','shots','allowed'],['Gol','attack','defence'],['xG','xg','xga']]) {
      const row = node('div',null,'stat-pair');
      const info = match.patterns?.[i]?.[own==='attack'?'goals':own];
      const metric = node('span',label);
      if (info?.baseline != null) {
        const reference = node('small','Media lega '+number(info.baseline));
        reference.title = info.observed+' osservazioni di squadra nella stagione';
        metric.append(reference);
      }
      const value = (key,index) => {
        const item = node('strong',number(features[key]));
        if (info) item.append(node('small',info.samples[index]+' gare'));
        return item;
      };
      row.append(metric,value(own,0),node('small','vs'),value(against,1));
      column.append(row);
      if (info?.signal) {
        const text = info.signal==='above' ? 'Entrambi sopra la media' : 'Entrambi sotto la media';
        column.append(node('p',text,'pattern-note '+info.signal));
      }
    }
    $('duels').append(column);
    const card = node('div',null,side);
    card.append(node('p',match[side],'club-title'));
    if (!match.factors) card.append(node('p','Campione insufficiente per LightGBM.','help'));
    for (const f of match.factors?.[i] || []) {
      const row = node('div',null,'factor');
      const effect = 100*Math.expm1(f.effect);
      row.append(node('span',f.label),node('strong',(effect>0?'+':'')+number(effect,1)+'%',effect<0?'negative':''));
      card.append(row);
    }
    $('factors').append(card);
  });
}

function renderValidation() {
  const test = report.validation;
  $('training').textContent = 'Calcolo del '+day(report.trained)+' sui dati precedenti al '+day(report.cutoff)+
    '. Dixon-Coles usa '+report.history.length+' partite di questo campionato. LightGBM usa '+report.samples+
    ' partite con almeno cinque precedenti per squadra, raccolte tra i campionati in archivio.';
  if (!test) {
    $('scores').replaceChildren(node('p','Gare insufficienti per il test cronologico.','help'));
    return;
  }
  const grid = node('div',null,'test-grid');
  for (const [key,label] of Object.entries(names)) {
    const item = node('div');
    item.append(node('small',label),node('strong',number(test.scores[key],4)));
    grid.append(item);
  }
  $('scores').replaceChildren(grid,node('p','Brier score su '+test.count+' partite dal '+day(test.start)+' al '+
    day(test.end)+'. Un valore più basso indica un errore medio minore.'+
    (test.scores.market==null?' Quote di confronto assenti.':''),'help'));
}

function historyRows() {
  return report.history.filter(g => $('scope').value==='league'||[g.home,g.away].includes(report.team));
}

function fillTable(table, games) {
  table.replaceChildren();
  const header = table.createTHead().insertRow();
  for (const title of ['Data','Partita','Risultato','1','X','2','Over 2,5','Under 2,5']) header.append(node('th',title));
  const body = table.createTBody();
  for (const game of games) {
    const odds = game.odds[$('snapshot').value] || {};
    const values = [day(game.date),game.home+' – '+game.away,game.goals.join(' – '),
      ...(odds['1x2']||[null,null,null]),...(odds.total||[null,null])];
    const row = body.insertRow();
    for (const value of values) {
      const cell = row.insertCell();
      cell.textContent = typeof value==='string'?value:number(value);
      cell.dataset.excel = JSON.stringify(value);
    }
  }
}

function renderHistory() {
  const games = historyRows();
  const priced = games.filter(g=>g.odds[$('snapshot').value]).length;
  $('odds-info').textContent = 'Quote medie di mercato disponibili per '+priced+' di '+games.length+' partite concluse.';
  fillTable($('odds'),games.slice(page*pageSize,(page+1)*pageSize));
  $('page').textContent = (page+1)+' / '+Math.ceil(games.length/pageSize);
  $('prev').disabled = page===0;
  $('next').disabled = (page+1)*pageSize>=games.length;
}

async function load(query) {
  controller?.abort();
  controller = new AbortController();
  const {signal} = controller;
  $('report').hidden = $('reset').hidden = true;
  $('status').hidden = false;
  $('status').textContent = 'Caricamento delle previsioni…';
  try {
    const response = await window.myComboFetch('/api/premium/forecasting?'+query,{signal});
    const data = await response.json();
    if (signal.aborted) return;
    if (!response.ok) throw new Error(data.error);
    if (data.status==='empty') {
      $('status').textContent = 'Il primo calcolo delle previsioni è in attesa di pubblicazione.';
      return;
    }
    report = data;
    for (const id of fields) {
      $(id).replaceChildren(...data[id+'s'].map(v=>new Option(v,v)));
      $(id).value = data[id];
    }
    $('pickers').hidden = false;
    $('analytics').href = profileURL(data.profile);
    $('warning').hidden = !data.outdated;
    $('warning').textContent = 'L’archivio è cambiato dopo il calcolo del '+day(data.trained)+'. Aggiornamento delle previsioni in attesa.';
    page = 0;
    renderMatch();
    renderValidation();
    renderHistory();
    $('status').hidden = true;
    $('report').hidden = false;
  } catch (error) {
    if (signal.aborted) return;
    $('status').textContent = error.message || 'Previsioni non disponibili.';
    $('reset').hidden = false;
  }
}

for (const [i,id] of fields.entries()) {
  $(id).onchange = () => load(new URLSearchParams(fields.slice(0,i+1).map(key=>[key,$(key).value])));
}
for (const button of $('model').children) {
  button.onclick = () => { model=button.dataset.model; renderModel(); };
}
$('scope').onchange = $('snapshot').onchange = () => { page=0; renderHistory(); };
$('prev').onclick = () => { page--; renderHistory(); };
$('next').onclick = () => { page++; renderHistory(); };
$('export').onclick = () => {
  const table = node('table');
  fillTable(table,historyRows());
  exportTable($('export'),table,'mycombo-quote-'+$('snapshot').value);
};
load(params);
