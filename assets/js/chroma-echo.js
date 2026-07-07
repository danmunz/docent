/* ============================================================
   Atelier — Chroma Echo
   The signature Docent interaction: hovering a painting makes the
   top bar briefly "echo" that work's saturation-weighted dominant
   color — logo glyph, wordmark, header wash, icon glyphs, and the
   browser favicon — while functional colors (jade live-status,
   clay primary CTA fill) stay put. Contrast-clamped for legibility.

   Usage:
     ChromaEcho.initFavicon();                 // once, if recoloring the tab
     ChromaEcho.bindGallery(grid, header, {
       cardSelector: '.card',
       srcFor: card => card.querySelector('img').src,
       logo, word, icons: [...], pill, cta, tab   // optional targets
     });

   Or drive it yourself:
     const hex = await ChromaEcho.extract(imgSrc);
     ChromaEcho.apply({ logo, word, header, icons, pill, cta, tab }, hex);
     ChromaEcho.reset({ ...same });
   ============================================================ */
(function (global) {
  const _cache = {};
  const FALLBACK = '#3A3632';

  function toRGB(hex) {
    return [parseInt(hex.slice(1, 3), 16), parseInt(hex.slice(3, 5), 16), parseInt(hex.slice(5, 7), 16)];
  }
  function toHex(r, g, b) {
    return '#' + [r, g, b].map(v => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0')).join('');
  }
  // relative luminance (WCAG) — used to clamp echoed TEXT for legibility
  function luminance(r, g, b) {
    const s = [r, g, b].map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * s[0] + 0.7152 * s[1] + 0.0722 * s[2];
  }
  function mix(hex, target, t) {
    const [r, g, b] = toRGB(hex), [tr, tg, tb] = toRGB(target);
    return toHex(r + (tr - r) * t, g + (tg - g) * t, b + (tb - b) * t);
  }

  /* Saturation-weighted dominant color — matches Docent's own algorithm.
     Downsample to 32px, drop transparent / near-black / near-white pixels,
     take the mean of the top 10% most-saturated, then push saturation 1.5x. */
  function extract(imgSrc) {
    if (_cache[imgSrc]) return Promise.resolve(_cache[imgSrc]);
    return new Promise(resolve => {
      const img = new Image();
      img.crossOrigin = 'anonymous';
      img.onload = () => {
        const c = document.createElement('canvas');
        c.width = c.height = 32;
        const ctx = c.getContext('2d');
        ctx.drawImage(img, 0, 0, 32, 32);
        let d;
        try { d = ctx.getImageData(0, 0, 32, 32).data; }
        catch (e) { resolve(FALLBACK); return; } // tainted canvas (cross-origin)
        const px = [];
        for (let i = 0; i < d.length; i += 4) {
          if (d[i + 3] < 128) continue;
          const r = d[i], g = d[i + 1], b = d[i + 2];
          const mx = Math.max(r, g, b), mn = Math.min(r, g, b);
          if (mx < 20 || mn > 240) continue;      // skip near-black / near-white
          px.push({ r, g, b, sat: mx > 0 ? (mx - mn) / mx : 0 });
        }
        if (!px.length) { resolve(FALLBACK); return; }
        px.sort((a, b) => b.sat - a.sat);
        const top = Math.max(1, Math.floor(px.length * 0.1));
        let r = 0, g = 0, b = 0;
        for (let i = 0; i < top; i++) { r += px[i].r; g += px[i].g; b += px[i].b; }
        let avg = [r / top, g / top, b / top];
        const gray = (avg[0] + avg[1] + avg[2]) / 3;
        avg = avg.map(v => gray + (v - gray) * 1.5);       // boost saturation
        const hex = toHex(avg[0], avg[1], avg[2]);
        _cache[imgSrc] = hex;
        resolve(hex);
      };
      img.onerror = () => resolve(FALLBACK);
      img.src = imgSrc;
    });
  }

  /* Derive the legible variants of a raw painting color. */
  function derive(hex) {
    const [r, g, b] = toRGB(hex);
    const L = luminance(r, g, b);
    // clamp echoed TEXT toward ink — more the paler the source
    let t = 0.24; if (L > 0.55) t = 0.42; if (L > 0.72) t = 0.55;
    return {
      raw: hex,
      logo: mix(hex, '#231F1B', 0.10),            // the strongest, most vivid echo
      text: mix(hex, '#231F1B', t),               // wordmark + icon glyphs
      surface: `rgba(${r},${g},${b},0.15)`,       // header wash over paper
      edge: `rgba(${r},${g},${b},0.40)`,          // pill border / hairline hint
      glow: `0 8px 18px -8px rgba(${r},${g},${b},0.60)`, // CTA glow echo
    };
  }

  function apply(t, hex) {
    const v = derive(hex);
    if (t.logo)  t.logo.style.backgroundColor = v.logo;   // masked glyph
    if (t.word)  t.word.style.color = v.text;
    if (t.header) t.header.style.backgroundColor = `color-mix(in srgb, ${hex} 15%, #FBFAF7)`;
    if (t.icons) t.icons.forEach(i => { i.style.color = v.text; });
    if (t.pill)  t.pill.style.borderColor = v.edge;       // dot stays jade!
    if (t.cta)   t.cta.style.boxShadow = v.glow;          // fill stays clay!
    if (t.tab)   t.tab.style.backgroundColor = v.raw;     // mock favicon chip
    setFaviconColor(hex);
  }

  function reset(t) {
    ['logo', 'word', 'header', 'pill', 'cta', 'tab'].forEach(k => {
      if (t[k]) { t[k].style.backgroundColor = ''; t[k].style.color = ''; t[k].style.borderColor = ''; t[k].style.boxShadow = ''; }
    });
    if (t.icons) t.icons.forEach(i => { i.style.color = ''; });
    resetFavicon();
  }

  /* ---- Favicon recoloring (real browser tab) ---------------- */
  const _fav = { img: null, links: [], originals: [] };
  function initFavicon() {
    const links = document.querySelectorAll('link[rel="icon"][type="image/png"], link[rel="icon"][type="image/svg+xml"]');
    if (!links.length) return;
    _fav.links = [...links];
    _fav.originals = [...links].map(l => l.href);
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => { _fav.img = img; };
    img.src = links[0].href;
  }
  function setFaviconColor(hex) {
    const { img, links } = _fav;
    if (!img || !links.length) return;
    const c = document.createElement('canvas');
    c.width = c.height = 32;
    const ctx = c.getContext('2d');
    ctx.drawImage(img, 0, 0, 32, 32);
    let data;
    try { data = ctx.getImageData(0, 0, 32, 32); } catch (e) { return; }
    const d = data.data, [r, g, b] = toRGB(hex);
    for (let i = 0; i < d.length; i += 4) { if (d[i + 3] < 10) continue; d[i] = r; d[i + 1] = g; d[i + 2] = b; }
    ctx.putImageData(data, 0, 0);
    const url = c.toDataURL('image/png');
    links.forEach(l => { l.href = url; });
  }
  function resetFavicon() {
    _fav.links.forEach((l, i) => { if (_fav.originals[i]) l.href = _fav.originals[i]; });
  }

  /* ---- Convenience binder ----------------------------------- */
  function bindGallery(grid, header, opts = {}) {
    const cardSel = opts.cardSelector || '.card';
    const srcFor = opts.srcFor || (card => { const im = card.querySelector('img'); return im && im.src; });
    const targets = { header, logo: opts.logo, word: opts.word, icons: opts.icons || [], pill: opts.pill, cta: opts.cta, tab: opts.tab };
    let last = null;
    grid.addEventListener('mouseover', async e => {
      const card = e.target.closest(cardSel);
      if (!card) return;
      const key = card.dataset.id || srcFor(card);
      last = key;
      const src = srcFor(card);
      if (!src) return;
      const hex = await extract(src);
      if (last !== key) return;                 // race guard: hover moved on
      apply(targets, hex);
    });
    grid.addEventListener('mouseleave', () => { last = null; reset(targets); });
  }

  global.ChromaEcho = { extract, derive, apply, reset, initFavicon, setFaviconColor, resetFavicon, bindGallery };
})(window);
