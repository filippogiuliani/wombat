<script>
  // The entrance: the apps this person may use, one tap away (signed in to each with the same Pocket ID).
  import { app } from '../lib/store.svelte.js';
  import { get } from '../lib/api.js';
  import { language, t } from '../lib/i18n.svelte.js';
  import Icon from '../components/Icon.svelte';
  import AppIcon from '../components/AppIcon.svelte';
  import LinkIcon from '../components/LinkIcon.svelte';
  import { COLOR, duration, when as ago } from '../lib/backups.js';
  const apps = $derived(app.me.apps ?? []);
  const links = $derived(app.me.shortcuts ?? []);
  // Is each service up? Asked to Wombat (it opens the addresses), again every minute while the page is open
  let status = $state({});
  $effect(() => {
    if (!links.some((l) => l.monitor)) return;
    const load = () => { if (!document.hidden) get('/shortcuts/status').then((r) => (status = r)).catch(() => {}); };
    load();
    const timer = setInterval(load, 60000);
    return () => clearInterval(timer);
  });
  // Widgets: a few numbers from each service (read by Wombat, at most once a minute)
  let widgetData = $state({});
  $effect(() => {
    if (!links.some((l) => l.has_widget)) return;
    const load = () => { if (!document.hidden) get('/shortcuts/widgets').then((r) => (widgetData = r)).catch(() => {}); };
    load();
    const timer = setInterval(load, 60000);
    return () => clearInterval(timer);
  });
  // Backups (checks pinged by borgmatic): their state, again every minute
  let backups = $state([]);
  $effect(() => {
    const load = () => { if (!document.hidden) get('/checks').then((r) => (backups = r)).catch(() => {}); };
    load();
    const timer = setInterval(load, 60000);
    return () => clearInterval(timer);
  });
  const lineLabel = (x) => x.label ?? t('widget.' + x.key);
  const lineValue = (x) => x.value_key ? t('widget.' + x.value_key, x.params) : x.value;
  // A short summary from each app (what is coming up, today's meals, documents to fix): asked to Wombat, which asks the apps
  let summary = $state(null); // { apps: { id: data | null } }
  $effect(() => {
    app.me.family?.id;
    const load = () => { if (!document.hidden) get('/home/summary').then((r) => (summary = r)).catch(() => {}); };
    load();
    const timer = setInterval(load, 120000);
    return () => clearInterval(timer);
  });
  const today = new Date().toISOString().slice(0, 10);
  const tomorrow = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
  function when(d, time) {
    const day = d < today ? t('sum.overdue_on', { date: shortDate(d) }) : d === today ? t('sum.today') : d === tomorrow ? t('sum.tomorrow') : shortDate(d);
    return time ? `${day} ${time}` : day;
  }
  const shortDate = (d) => new Date(d + 'T12:00:00').toLocaleDateString(language.id, { day: 'numeric', month: 'short' });
  const statusText = (st) => !st ? t('links.status_checking')
    : st.up ? t('links.status_up', { ms: st.ms ?? '?' })
    : st.code ? t('links.status_error', { code: st.code })
    : t(st.reason === 'timeout' ? 'links.status_timeout' : 'links.status_down');
  // Links in their groups, in the admin's order (a group sits where its first link is)
  const groups = $derived.by(() => {
    const out = [];
    for (const l of links) {
      let gr = out.find((x) => x.name === (l.group || ''));
      if (!gr) out.push((gr = { name: l.group || '', links: [] }));
      gr.links.push(l);
    }
    return out;
  });
</script>

<header class="head">
  <h1>{t('home.hello', { name: app.me.user.name.split(' ')[0] })}</h1>
  <p class="muted">{app.me.family?.name}</p>
</header>

{#if !apps.length}
  <p class="empty">{t('home.no_apps')}</p>
{/if}
{#if apps.length || backups.length}
  <div class="grid">
    {#each apps as a (a.id)}
      {@const sm = summary?.apps?.[a.id]}
      <section class="app-card">
        <a class="tile" href={a.url || '#'} aria-disabled={!a.url}>
          <AppIcon id={a.id} size={44} />
          <span class="txt">
            <b>{a.name}</b>
            <span class="small muted">{a.description?.[language.id] ?? a.description?.en ?? ''}</span>
            {#if a.level === 'limited'}<span class="badge">{t('access.limited')}</span>{/if}
          </span>
          <Icon name="right" size={18} />
        </a>
        <div class="sum">
          {#if !summary}<p class="small muted">…</p>
          {:else if summary.apps[a.id] === undefined}
          {:else if !sm}<p class="small muted">{t('sum.no_answer', { app: a.name })}</p>
          {:else if a.id === 'kooka'}
            <p class="counts small">
              {#if sm.overdue}<span class="late">{t('sum.n_overdue', { n: sm.overdue })}</span>{/if}
              <span>{t('sum.n_today', { n: sm.today })}</span><span>{t('sum.n_week', { n: sm.week })}</span>
            </p>
            {#each sm.items as it (it.id)}
              <a class="line" href={it.url ?? a.url}><span class="grow ell">{it.title}</span>
                <span class="small" class:late={it.due_date < today}>{when(it.due_date, it.due_time)}</span>
                {#if it.who}<span class="small muted who" class:mine={it.mine}>{it.who}</span>{/if}</a>
            {:else}<p class="small muted">{t('sum.nothing_due')}</p>{/each}
          {:else if a.id === 'wallaby'}
            {#each sm.children as c (c.name)}
              <p class="small"><b>{c.name}</b> · {c.meals_today.length ? c.meals_today.map((m) => t('meal.' + m)).join(', ') : t('sum.no_meals')}</p>
            {:else}<p class="small muted">{t('sum.no_children')}</p>{/each}
            {#if sm.jars_soon}<p class="small late">{t('sum.jars_soon', { n: sm.jars_soon })}</p>{/if}
          {:else if a.id === 'pelican'}
            <p class="counts small">
              {#if sm.to_fix}<span class="late">{t('sum.to_fix', { n: sm.to_fix })}</span>{/if}
              {#if sm.errors}<span class="late">{t('sum.import_errors', { n: sm.errors })}</span>{/if}
              <span>{t('sum.added_week', { n: sm.added_week })}</span>
            </p>
            {#each sm.expiring as d (d.id)}
              <a class="line" href={d.url ?? a.url}><span class="grow ell">{d.title}</span>
                {#if d.person}<span class="small muted">{d.person}</span>{/if}
                <span class="small" class:late={d.expiry_date < today}>{t(d.expiry_date < today ? 'sum.expired_on' : 'sum.expires_on', { date: shortDate(d.expiry_date) })}</span></a>
            {/each}
          {:else if a.id === 'quokka'}
            {#if !sm.linked}<p class="small muted">{t('sum.mail_not_linked')}</p>
            {:else}
              <p class="counts small"><span class:strong={sm.unread}>{t('sum.n_unread', { n: sm.unread })}</span></p>
              {#each sm.mailboxes.filter((m) => m.unread) as m (m.address)}
                <a class="line" href={sm.url ?? a.url}><span class="grow ell">{m.address}</span><span class="small">{m.unread}</span></a>
              {/each}
            {/if}
          {/if}
        </div>
      </section>
    {/each}
    {#if backups.length}
      <section class="app-card">
        <a class="tile" href="#/backups">
          <span class="bk"><Icon name="archive" size={24} /></span>
          <span class="txt"><b>{t('nav.backups')}</b><span class="small muted">{t('backup.card_note')}</span></span>
          <Icon name="right" size={18} />
        </a>
        <div class="sum">
          {#each backups as c (c.id)}
            <a class="line bline" href="#/backups/{c.id}">
              <span class="bdot {COLOR[c.state]}" title={t('backup.s_' + c.state)}></span>
              <span class="grow"><span class="ell bname">{c.name}</span>
                <span class="small muted">{c.state === 'ok' || !c.last_success ? '' : t('backup.s_' + c.state) + ' · '}{t('backup.last_ok_short', { when: ago(c.last_success?.at) })}{#if c.last_success?.duration != null}{' · '}{duration(c.last_success.duration)}{/if}</span></span>
            </a>
          {/each}
        </div>
      </section>
    {/if}
  </div>
  {#if apps.length}<p class="tiny muted note">{t('home.note')}</p>{/if}
{/if}

{#if links.length || app.me.role === 'admin'}
  <div class="spread sub">
    <h2>{t('links.title')}</h2>
    {#if app.me.role === 'admin'}<a class="btn ghost sm" href="#/links"><Icon name="edit" size={14} />{t('links.manage')}</a>{/if}
  </div>
{/if}
{#if !links.length && app.me.role === 'admin'}
  <a class="empty-links" href="#/links">
    <Icon name="plus" size={18} />
    <span><b>{t('links.add_first')}</b><br /><span class="small muted">{t('links.add_first_note')}</span></span>
  </a>
{/if}
<div class="groups">
{#each groups as gr (gr.name)}
  <section class="group" style:--n={gr.links.reduce((n, l) => n + (l.wide ? 2 : 1), 0)}>
    {#if gr.name}<h3>{gr.name}</h3>{/if}
    <div class="links">
      {#each gr.links as l (l.id)}
        <a class="link" class:wide={l.wide} href={l.url} target="_blank" rel="noopener noreferrer">
          <span class="lic" class:plain={l.icon_kind === 'image'}><LinkIcon link={l} size={l.icon_kind === 'image' ? 42 : 26} /></span>
          <span class="txt"><b>{l.name}</b>{#if l.description}<span class="small muted desc">{l.description}</span>{/if}
            {#if l.has_widget}
              {@const w = widgetData[l.id]}
              {#if w?.items}
                <span class="wlines">{#each w.items as x}<span class="wl"><span class="muted">{lineLabel(x)}</span> <b class={x.state ?? ''}>{lineValue(x)}</b></span>{/each}</span>
              {:else if w?.systems}
                <span class="machines">{#each w.systems as m}
                  <span class="machine">
                    <span class="mhead"><span class="mdot {m.status}"></span><b>{m.name}</b>
                      {#if m.status !== 'up'}<span class="tiny" class:mdown={m.status === 'down'}>{t('widget.sys_' + m.status)}</span>
                      {:else}<span class="tiny muted">{#if m.temp}<span class={m.temp.state}>{m.temp.value}</span>{/if}{#if m.temp && m.uptime}{' · '}{/if}{#if m.uptime}{t('widget.sys_uptime', { time: m.uptime })}{/if}</span>{/if}</span>
                    {#each m.bars as x}<span class="bar"><span class="muted ell">{lineLabel(x)}</span>
                      <span class="track"><span class="fill {x.state}" style:width="{x.pct}%"></span></span><span class="pct {x.state}">{x.pct}%</span></span>{/each}
                  </span>{/each}</span>
              {:else if w?.error && app.me.role === 'admin'}
                <span class="tiny werr">{t('widget.err_' + w.error, w.params)}</span>
              {/if}
            {/if}</span>
          {#if l.monitor}
            {@const st = status[l.id]}
            <span class="dot" class:up={st?.up} class:down={st && !st.up} title={statusText(st)} aria-label={statusText(st)} role="img"></span>
          {/if}
        </a>
      {/each}
    </div>
  </section>
{/each}
</div>

<style>
  .head { margin-bottom: 20px; display: flex; flex-direction: column; gap: 4px; }
  .grid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 340px), 1fr)); align-items: start; }
  .app-card { border: 1px solid var(--line); border-radius: var(--r-lg); background: var(--surface); overflow: hidden; }
  .tile { display: flex; align-items: center; gap: 14px; padding: 16px 18px; text-decoration: none; color: var(--ink); }
  .tile:hover { background: var(--surface-2); }
  .sum { display: flex; flex-direction: column; gap: 6px; padding: 0 18px 16px; }
  .sum:empty { display: none; }
  .sum p { margin: 0; }
  .counts { display: flex; flex-wrap: wrap; gap: 4px 12px; color: var(--muted); }
  .line { display: flex; align-items: baseline; gap: 8px; padding: 6px 8px; margin: 0 -8px; border-radius: var(--r-sm, 8px);
    text-decoration: none; color: var(--ink); }
  .line:hover { background: var(--surface-2); }
  .grow { flex: 1; min-width: 0; }
  .ell { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .late { color: var(--danger); }
  .empty + .grid { margin-top: 14px; }
  .bk { width: 44px; height: 44px; border-radius: 12px; background: var(--primary-soft); color: var(--primary); display: grid; place-items: center; flex-shrink: 0; }
  .bline { align-items: center; }
  .bline .grow { display: flex; flex-direction: column; }
  .bname { font-weight: 600; }
  .bdot { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; background: var(--line-strong); }
  .bdot.ok { background: #2f9e44; }
  .bdot.warn { background: #f2a50c; }
  .bdot.bad { background: #e03131; box-shadow: 0 0 0 3px color-mix(in srgb, #e03131 22%, transparent); }
  .strong { color: var(--ink); font-weight: 600; }
  .who.mine { color: var(--primary); font-weight: 600; }
  .txt { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .txt b { font-size: 1.05rem; }
  .wlines { display: flex; flex-direction: column; gap: 1px; margin-top: 4px; font-size: 0.8rem; font-variant-numeric: tabular-nums; }
  /* label whole on the left, value on the right (cut with … only when it really does not fit) */
  .wl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 10px; align-items: baseline; }
  .wl > span { white-space: nowrap; }
  .link .txt .wl b { font-size: 0.8rem; font-weight: 650; text-align: right; overflow-wrap: anywhere; }
  .link .txt .wl b.ok { color: var(--ok, #2e7d32); }
  .link .txt .wl b.warn { color: var(--warn, #b26a00); }
  .link .txt .wl b.bad { color: var(--danger); }
  /* Beszel: one block per machine, side by side when they fit */
  .machines { display: grid; gap: 12px 20px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 190px), 1fr)); margin-top: 8px; }
  .machine { display: flex; flex-direction: column; gap: 3px; min-width: 0; font-size: 0.8rem; font-variant-numeric: tabular-nums; }
  .mhead { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 7px; }
  .link .txt .mhead b { font-size: 0.86rem; white-space: normal; overflow-wrap: anywhere; }
  .mdot { width: 8px; height: 8px; border-radius: 50%; background: var(--line-strong); align-self: center; flex-shrink: 0; }
  .mdot.up { background: #2f9e44; }
  .mdot.down { background: #e03131; }
  .mdown { color: var(--danger); font-weight: 600; }
  .bar { display: grid; grid-template-columns: 62px minmax(0, 1fr) 38px; gap: 8px; align-items: center; }
  .track { height: 6px; border-radius: 3px; background: var(--line); overflow: hidden; }
  .fill { display: block; height: 100%; border-radius: 3px; background: #2f9e44; }
  .fill.warn { background: #e8890c; }
  .fill.bad { background: #e03131; }
  .pct { text-align: right; }
  .pct.warn, .mhead .warn { color: var(--warn, #b26a00); }
  .pct.bad, .mhead .bad { color: var(--danger); }
  .link.wide { align-items: flex-start; }
  @media (min-width: 700px) { .link.wide { grid-column: span 2; } }
  .werr { color: var(--danger); margin-top: 4px; }
  .txt .badge { align-self: flex-start; margin-top: 4px; }
  .note { margin-top: 16px; }
  .sub { margin: 28px 0 12px; }
  .empty-links { display: flex; align-items: center; gap: 12px; padding: 16px; border: 1.5px dashed var(--line-strong); border-radius: var(--r-md);
    text-decoration: none; color: var(--ink); }
  .empty-links:hover { border-color: var(--primary); background: var(--primary-soft); }
  /* groups that fit stand side by side (each as wide as its links), the others go on the next row */
  .groups { display: flex; flex-wrap: wrap; gap: 18px 24px; }
  .group { flex: 1 1 min(100%, calc(var(--n) * 272px - 12px)); min-width: 0; }
  .group h3 { margin: 0 0 8px; font-size: 0.8rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }
  .links { display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); }
  .link { position: relative; display: flex; align-items: center; gap: 14px; padding: 16px 18px; border: 1px solid var(--line);
    border-radius: var(--r-lg); background: var(--surface); text-decoration: none; color: var(--ink); min-width: 0; min-height: 84px; }
  .link:hover { border-color: var(--line-strong); background: var(--surface-2); }
  .lic { width: 48px; height: 48px; border-radius: 12px; background: var(--primary-soft); color: var(--primary); display: grid;
    place-items: center; flex-shrink: 0; }
  .link .txt b { font-size: 1rem; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .desc { display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; line-height: 1.3; }
  .dot { position: absolute; top: 10px; right: 10px; width: 9px; height: 9px; border-radius: 50%; background: var(--line-strong); }
  .dot.up { background: #2f9e44; box-shadow: 0 0 0 3px color-mix(in srgb, #2f9e44 22%, transparent); }
  .dot.down { background: #e03131; box-shadow: 0 0 0 3px color-mix(in srgb, #e03131 22%, transparent); }
  .lic.plain { background: none; }
</style>
