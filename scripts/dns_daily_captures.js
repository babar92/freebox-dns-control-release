// Capture headless des rubriques du dashboard DNS Control
const puppeteer = require('/home/freebox/gods-eye-view/node_modules/puppeteer-core');
const outDir = process.argv[2] || '/home/freebox/.hermes/cache/scratch';
const wait = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  const browser = await puppeteer.launch({
    executablePath: '/home/freebox/.agent-browser/browsers/chrome-156.0.8078.80/chrome',
    headless: 'new',
    args: ['--no-sandbox', '--disable-gpu', '--hide-scrollbars', '--force-color-profile=srgb'],
    defaultViewport: { width: 1600, height: 1100, deviceScaleFactor: 2 },
  });
  try {
    const page = await browser.newPage();
    page.setDefaultNavigationTimeout(60000);
    await page.goto('http://127.0.0.1:8085/', { waitUntil: 'networkidle2' });
    // Thème sombre + masquer le fil "Activité en direct" (inclus dans #profiling)
    // — uniquement dans cette session headless, rien ne persiste.
    await page.evaluate(() => {
      document.body.classList.add('dark');
      document.querySelectorAll('#profiling .card').forEach(c => {
        if (c.querySelector('.live-card-header')) c.style.display = 'none';
      });
    });
    await wait(3000);

    // --- Bande passante (sidebar) ---
    const bw = await page.$('.bandwidth-widget');
    if (!bw) throw new Error('bandwidth-widget introuvable');
    await page.evaluate(el => el.scrollIntoView({ block: 'start' }), bw);
    await wait(3000); // fin animation Chart.js
    await bw.screenshot({ path: outDir + '/bw_captures.png' });

    // --- Profiling 24 h : section chargée uniquement quand hash='profiling' ---
    await page.evaluate(() => { window.location.hash = 'profiling'; });
    const cardsReady = await page.waitForFunction(() => {
      const c = document.getElementById('profiling-cards');
      return c && c.children.length > 0 && !c.textContent.includes('Chargement');
    }, { timeout: 30000 }).then(() => true).catch(() => false);
    await wait(2500); // dernier fetch + animations
    const prof = await page.$('#profiling');
    if (!prof) throw new Error('section profiling introuvable');
    await prof.screenshot({ path: outDir + '/profiling24h.png' });
    console.log('OK cards_ready=' + cardsReady);
  } finally {
    await browser.close();
  }
})().catch(e => { console.error('ERREUR:', e.message); process.exit(1); });
