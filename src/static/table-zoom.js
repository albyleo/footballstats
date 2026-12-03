/* Local display preference only: no API requests or changes to exported values. */
(() => {
  const mobile = window.matchMedia('(max-width: 720px)');
  document.querySelectorAll('[data-table-zoom]').forEach(viewport => {
    const tools = document.createElement('div');
    tools.className = 'table-zoom-tools';
    const button = (text, accessible) => {
      const el = document.createElement('button');
      el.type = 'button'; el.textContent = text;
      el.setAttribute('aria-label', accessible); el.title = accessible;
      el.setAttribute('aria-controls', viewport.id);
      return el;
    };
    const toggle = button('', `Opzioni zoom: ${viewport.dataset.tableZoom}`);
    toggle.className = 'table-zoom-toggle';
    toggle.innerHTML = '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5M7.5 10.5h6M10.5 7.5v6"/></svg>';
    const panel = document.createElement('div');
    panel.id = `${viewport.id}-zoom-panel`;
    panel.className = 'table-zoom-panel';
    panel.hidden = true;
    panel.setAttribute('role', 'group');
    panel.setAttribute('aria-label', `Zoom: ${viewport.dataset.tableZoom}`);
    toggle.setAttribute('aria-controls', panel.id);
    toggle.setAttribute('aria-expanded', 'false');
    const output = document.createElement('output');
    output.setAttribute('aria-label', 'Zoom tabella');
    output.setAttribute('aria-live', 'polite');
    const minus = button('−', 'Riduci zoom tabella');
    const plus = button('+', 'Aumenta zoom tabella');
    const reset = button('100%', 'Ripristina zoom al 100%');
    reset.className = 'table-zoom-reset';
    const hint = document.createElement('span');
    hint.className = 'table-zoom-hint';
    hint.textContent = 'Pizzica con due dita o usa Ctrl + rotella';
    panel.append(minus, output, plus, reset, hint);
    tools.append(toggle, panel);
    viewport.before(tools);
    const setOpen = open => {
      panel.hidden = !open;
      toggle.setAttribute('aria-expanded', String(open));
    };
    toggle.addEventListener('click', () => setOpen(panel.hidden));
    document.addEventListener('pointerdown', event => {
      if (!tools.contains(event.target)) setOpen(false);
    });
    tools.addEventListener('keydown', event => {
      if (event.key === 'Escape' && !panel.hidden) {
        setOpen(false);
        toggle.focus();
        event.preventDefault();
      }
    });
    // Version the preference so the old automatic 80% mobile setting is retired.
    const key = () => `mycombo:table-zoom:v2:${location.pathname}:${viewport.id}:${mobile.matches ? 'mobile' : 'desktop'}`;
    let value;
    let wheelValue;
    let saveTimer;
    const save = () => {
      const storageKey = key();
      const savedValue = String(value);
      clearTimeout(saveTimer);
      saveTimer = setTimeout(() => {
        try { localStorage.setItem(storageKey, savedValue); } catch (_) { /* Private browsing. */ }
      }, 120);
    };
    const apply = (next, persist = true, anchor = null) => {
      value = Math.max(50, Math.min(130, Math.round(next)));
      const previous = Number(viewport.style.getPropertyValue('--table-zoom')) || 1;
      const bounds = viewport.getBoundingClientRect();
      const x = anchor ? Math.max(0, Math.min(viewport.clientWidth, anchor.x - bounds.left)) : 0;
      const y = anchor ? Math.max(0, Math.min(viewport.clientHeight, anchor.y - bounds.top)) : 0;
      const left = (viewport.scrollLeft + x) / previous;
      const top = (viewport.scrollTop + y) / previous;
      viewport.style.setProperty('--table-zoom', value / 100);
      viewport.scrollLeft = left * value / 100 - x;
      viewport.scrollTop = top * value / 100 - y;
      output.value = `${value}%`;
      minus.disabled = value === 50;
      plus.disabled = value === 130;
      if (persist) save();
    };
    const restore = () => {
      let saved;
      try { saved = Number(localStorage.getItem(key())); } catch (_) { /* Storage is optional. */ }
      wheelValue = null;
      apply(Number.isFinite(saved) && saved >= 50 && saved <= 130 ? saved : (mobile.matches ? 50 : 100), false);
    };
    const setFromButton = next => {
      wheelValue = null;
      apply(next);
    };
    minus.addEventListener('click', () => setFromButton(value - 10));
    plus.addEventListener('click', () => setFromButton(value + 10));
    reset.addEventListener('click', () => setFromButton(100));

    // Trackpad pinch emits Ctrl+wheel. Ordinary wheel/one-finger swipes still scroll.
    viewport.addEventListener('wheel', event => {
      if (!event.ctrlKey || !event.cancelable) return;
      event.preventDefault();
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? viewport.clientHeight : 1;
      const delta = Math.max(-100, Math.min(100, event.deltaY * unit));
      wheelValue = Math.max(50, Math.min(130, (wheelValue ?? value) * Math.exp(-delta * 0.003)));
      apply(wheelValue, true, { x: event.clientX, y: event.clientY });
    }, { passive: false });

    let pinch = null;
    const touchGeometry = touches => ({
      distance: Math.hypot(touches[1].clientX - touches[0].clientX, touches[1].clientY - touches[0].clientY),
      x: (touches[0].clientX + touches[1].clientX) / 2,
      y: (touches[0].clientY + touches[1].clientY) / 2,
    });
    viewport.addEventListener('touchstart', event => {
      wheelValue = null;
      if (event.touches.length !== 2) { pinch = null; return; }
      const geometry = touchGeometry(event.touches);
      pinch = { distance: Math.max(1, geometry.distance), value };
      if (event.cancelable) event.preventDefault();
    }, { passive: false });
    viewport.addEventListener('touchmove', event => {
      if (!pinch || event.touches.length !== 2 || !event.cancelable) return;
      event.preventDefault();
      const geometry = touchGeometry(event.touches);
      apply(pinch.value * geometry.distance / pinch.distance, true, geometry);
    }, { passive: false });
    const endPinch = () => { pinch = null; };
    viewport.addEventListener('touchend', endPinch);
    viewport.addEventListener('touchcancel', endPinch);
    mobile.addEventListener('change', restore);
    restore();
  });
})();
