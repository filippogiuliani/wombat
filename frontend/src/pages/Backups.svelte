<script>
  // Backups: the checks borgmatic (or any job) pings like Healthchecks.io. Everyone sees them; the admin manages them.
  // With an id in the address (#/backups/3) the page shows that check's pings and the log of its last run.
  import { del, get, post, put } from '../lib/api.js';
  import { app, showError, toast } from '../lib/store.svelte.js';
  import { t } from '../lib/i18n.svelte.js';
  import { COLOR, duration, schedule, size, when } from '../lib/backups.js';
  import Icon from '../components/Icon.svelte';

  let { id = '' } = $props();
  const admin = $derived(app.me.role === 'admin');
  let list = $state(null);
  let check = $state(null);       // the open check, with its pings
  let shown = $state(null);       // the log on screen: {id, at, kind, body, size}
  let form = $state(null);        // {id?, name, period (h), grace (h)}

  async function load() {
    try {
      if (id) {
        check = await get(`/checks/${id}`);
        if (!shown || !check.pings.some((p) => p.id === shown.id)) shown = check.last_log;
      } else list = await get('/checks');
    } catch (e) { showError(e); }
  }
  $effect(() => {
    load();
    const timer = setInterval(() => { if (!document.hidden && !form) load(); }, 30000);
    return () => clearInterval(timer);
  });

  const hours = (s) => Math.round((s / 3600) * 100) / 100;
  const startNew = () => (form = { name: '', period: 24, grace: 2 });
  const edit = (c) => (form = { id: c.id, name: c.name, period: hours(c.period), grace: hours(c.grace) });
  async function save(e) {
    e.preventDefault();
    const body = { name: form.name, period: Math.round(form.period * 3600), grace: Math.round(form.grace * 3600) };
    try {
      if (form.id) await put(`/checks/${form.id}`, body);
      else await post('/checks', body);
      form = null; toast(t('common.saved')); load();
    } catch (err) { showError(err); }
  }
  async function remove(c) {
    if (!confirm(t('backup.confirm_delete', { name: c.name }))) return;
    try { await del(`/checks/${c.id}`); location.hash = '#/backups'; } catch (e) { showError(e); }
  }
  async function copy(url) {
    try { await navigator.clipboard.writeText(url); toast(t('backup.copied')); }
    catch { prompt(t('backup.copy_by_hand'), url); }       // no clipboard (http, old browsers): select it by hand
  }
  async function open(p) {
    if (!p.has_body) return;
    try { shown = await get(`/checks/${check.id}/pings/${p.id}`); } catch (e) { showError(e); }
  }
  // send_logs: borgmatic 2.x sends its log only when asked
  const borgmatic = (url) => `healthchecks:\n    ping_url: ${url}\n    send_logs: true`;
</script>

{#snippet status(c)}
  <span class="st {COLOR[c.state]}"><span class="dot"></span>{t('backup.s_' + c.state)}</span>
{/snippet}

{#snippet editor()}
  <form class="box stack" onsubmit={save}>
    <input class="input" bind:value={form.name} maxlength="80" placeholder={t('backup.name_ph')} aria-label={t('common.name')} required />
    <div class="grid2">
      <label class="stack tight small">{t('backup.period')}
        <input class="input" type="number" min="0.02" max="8760" step="any" bind:value={form.period} required /></label>
      <label class="stack tight small">{t('backup.grace')}
        <input class="input" type="number" min="0.02" max="720" step="any" bind:value={form.grace} required /></label>
    </div>
    <p class="tiny muted">{t('backup.period_help')}</p>
    <div class="row">
      <button class="btn primary" disabled={!form.name.trim()}>{t('common.save')}</button>
      <button type="button" class="btn ghost" onclick={() => (form = null)}>{t('common.cancel')}</button>
    </div>
  </form>
{/snippet}

{#if id}
  <a class="btn ghost sm back" href="#/backups"><Icon name="left" size={15} />{t('nav.backups')}</a>
  {#if check}
    <header class="head spread top">
      <div><h1>{check.name}</h1><p class="small muted">{schedule(check)}</p></div>
      {@render status(check)}
    </header>
    <section class="card stack">
      <div class="facts">
        <div><span class="tiny muted">{t('backup.last_success')}</span><b>{when(check.last_success?.at)}</b></div>
        <div><span class="tiny muted">{t('backup.duration')}</span><b>{check.last_success?.duration != null ? duration(check.last_success.duration) : '—'}</b></div>
        {#if check.running_since}<div><span class="tiny muted">{t('backup.running_since')}</span><b>{when(check.running_since)}</b></div>{/if}
      </div>
      {#if admin}
        {#if form}{@render editor()}
        {:else}
          <div class="url"><code>{check.url}</code>
            <button class="btn soft sm" onclick={() => copy(check.url)}><Icon name="copy" size={14} />{t('backup.copy')}</button></div>
          <details class="small">
            <summary>{t('backup.how')}</summary>
            <p class="small">{t('backup.how_borgmatic')}</p>
            <pre class="cfg">{borgmatic(check.url)}</pre>
            <p class="tiny muted">{t('backup.how_other', { url: check.url })}</p>
          </details>
          <div class="row wrap">
            <button class="btn ghost sm" onclick={() => edit(check)}><Icon name="edit" size={14} />{t('backup.edit')}</button>
            <button class="btn danger sm" onclick={() => remove(check)}><Icon name="trash" size={14} />{t('common.delete')}</button>
          </div>
        {/if}
      {/if}
    </section>

    <h2 class="sub">{shown ? t('backup.log_of', { kind: t('backup.k_' + shown.kind), when: when(shown.at) }) : t('backup.log')}</h2>
    {#if shown}
      <pre class="log">{shown.body}</pre>
      {#if shown.size > shown.body.length}<p class="tiny muted">{t('backup.cut', { size: size(shown.size) })}</p>{/if}
    {:else}<p class="small muted">{t('backup.no_log')}</p>{/if}

    <h2 class="sub">{t('backup.history')}</h2>
    {#if check.pings.length}
      <ul class="pings card">
        {#each check.pings as p (p.id)}
          <li>
            <button class="ping" class:on={shown?.id === p.id} disabled={!p.has_body} onclick={() => open(p)}>
              <span class="k k-{p.kind}">{t('backup.k_' + p.kind)}{#if p.exit_status != null && p.exit_status !== 0} ({p.exit_status}){/if}</span>
              <span class="grow">{when(p.at)}</span>
              {#if p.duration != null}<span class="small muted">{duration(p.duration)}</span>{/if}
              {#if p.has_body}<span class="tiny muted">{size(p.size)}</span>{/if}
              <span class="tiny muted ip" title={p.agent}>{p.remote}</span>
            </button>
          </li>
        {/each}
      </ul>
      <p class="tiny muted">{t('backup.kept')}</p>
    {:else}<p class="small muted">{t('backup.no_pings')}</p>{/if}
  {/if}
{:else}
  <header class="head spread top">
    <div><h1>{t('nav.backups')}</h1><p class="muted">{t('backup.subtitle')}</p></div>
    {#if admin && !form}<button class="btn soft sm" onclick={startNew}><Icon name="plus" size={15} />{t('backup.add')}</button>{/if}
  </header>
  {#if form}{@render editor()}{/if}
  {#if list?.length}
    <ul class="checks">
      {#each list as c (c.id)}
        <li class="card">
          <a class="open" href="#/backups/{c.id}">
            <span class="grow"><b>{c.name}</b><span class="small muted">{schedule(c)}</span></span>
            {@render status(c)}
          </a>
          <div class="small muted line">
            {t('backup.last_success')}: <b>{when(c.last_success?.at)}</b>
            {#if c.last_success?.duration != null} · {duration(c.last_success.duration)}{/if}
          </div>
          {#if admin}
            <div class="row wrap">
              <button class="btn soft sm" onclick={() => copy(c.url)}><Icon name="copy" size={14} />{t('backup.copy')}</button>
              <button class="btn ghost sm" onclick={() => edit(c)}><Icon name="edit" size={14} />{t('backup.edit')}</button>
              <button class="btn ghost sm" onclick={() => remove(c)}><Icon name="trash" size={14} />{t('common.delete')}</button>
            </div>
          {/if}
        </li>
      {/each}
    </ul>
  {:else if list && !form}
    <p class="empty">{admin ? t('backup.none_admin') : t('backup.none')}</p>
  {/if}
{/if}

<style>
  .head { margin-bottom: 16px; }
  .top { align-items: flex-start; flex-wrap: wrap; }
  .head h1 { margin: 0 0 4px; overflow-wrap: anywhere; }
  .back { margin: 0 0 10px -8px; }
  .sub { margin: 24px 0 10px; font-size: 1.05rem; }
  .box { padding: 12px; border-radius: var(--r-md); background: var(--primary-soft); margin-bottom: 14px; }
  .grid2 { display: grid; gap: 8px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .tight { gap: 4px; }
  .wrap { flex-wrap: wrap; }
  .grow { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .checks { list-style: none; margin: 0; padding: 0; display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(min(100%, 320px), 1fr)); }
  .checks li { display: flex; flex-direction: column; gap: 10px; }
  .open { display: flex; align-items: flex-start; gap: 12px; text-decoration: none; color: var(--ink); }
  .open b { overflow-wrap: anywhere; }
  .st { display: inline-flex; align-items: center; gap: 6px; font-size: 0.84rem; font-weight: 650; white-space: nowrap; padding: 3px 10px;
    border-radius: 999px; background: var(--surface-2); }
  .dot { width: 9px; height: 9px; border-radius: 50%; background: var(--line-strong); }
  .st.ok { color: #2b8a3e; } .st.ok .dot { background: #2f9e44; }
  .st.warn { color: #b26a00; } .st.warn .dot { background: #f2a50c; }
  .st.bad { color: var(--danger); } .st.bad .dot { background: #e03131; }
  .facts { display: flex; flex-wrap: wrap; gap: 10px 32px; }
  .facts div { display: flex; flex-direction: column; gap: 2px; }
  .url { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .url code { flex: 1; min-width: 0; overflow-wrap: anywhere; font-size: 0.82rem; padding: 6px 8px; border-radius: 6px; background: var(--surface-2); }
  summary { cursor: pointer; color: var(--primary); }
  .cfg, .log { margin: 6px 0; padding: 10px 12px; border-radius: var(--r-sm, 8px); background: var(--surface-2); border: 1px solid var(--line);
    font: 0.78rem/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; overflow-wrap: anywhere; }
  .log { max-height: 420px; overflow: auto; }
  .pings { list-style: none; margin: 0; padding: 4px 0; }
  .pings li + li { border-top: 1px solid var(--line); }
  .ping { width: 100%; display: flex; align-items: baseline; gap: 10px; padding: 9px 14px; border: 0; background: none; color: var(--ink);
    font: inherit; text-align: left; cursor: pointer; }
  .ping:disabled { cursor: default; }
  .ping:not(:disabled):hover, .ping.on { background: var(--surface-2); }
  .ping .grow { display: block; }
  .k { min-width: 92px; font-size: 0.82rem; font-weight: 650; }
  .k-success { color: #2b8a3e; } .k-fail { color: var(--danger); } .k-start { color: #b26a00; } .k-log { color: var(--muted); }
  .ip { max-width: 110px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  @media (max-width: 520px) { .ip { display: none; } .k { min-width: 76px; } }
</style>
