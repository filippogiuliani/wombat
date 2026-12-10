// Load something now and again every `every` ms while the page is visible.
// A page opened hidden (an app starting, a tab in the background, back from the browser's cache) loads as soon as it shows;
// coming back to it reloads if the data is old; a failed load is retried soon instead of waiting a whole round.
export function poll(load, every, { retry = 10000, when = () => true } = {}) {
  let last = 0, timer = null, busy = false, stopped = false;
  const schedule = (ms) => { clearTimeout(timer); if (!stopped) timer = setTimeout(run, ms); };
  async function run() {
    if (stopped || busy) return;
    if (document.hidden || !when()) return schedule(every); // visibilitychange brings it back sooner
    busy = true;
    try { await load(); last = Date.now(); schedule(every); }
    catch (e) { console.warn("poll: load failed, retrying soon", e); schedule(retry); }
    finally { busy = false; }
  }
  const onShow = () => { if (!document.hidden && Date.now() - last >= Math.min(every, 30000)) run(); };
  document.addEventListener('visibilitychange', onShow);
  window.addEventListener('pageshow', onShow);
  window.addEventListener('focus', onShow);
  run();
  return () => {
    stopped = true;
    clearTimeout(timer);
    document.removeEventListener('visibilitychange', onShow);
    window.removeEventListener('pageshow', onShow);
    window.removeEventListener('focus', onShow);
  };
}
