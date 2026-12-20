'use strict';

const $ = id => document.getElementById(id);
const grid = $('grid');
const viewport = $('viewport');
const dialog = $('detail');
const requests = new Map();
const pendingActions = new Set();
const tileVersion = new WeakMap();
const cache = { jobs: [], library: [] };
const feeds = { jobs: { loaded: false, error: '' }, library: { loaded: false, error: '' } };
const reading = {};
const offsets = { browse: 0, library: 0, jobs: 0 };
let requestNumber = 0;
let view = 'browse';
let signedIn = null;
let account = '';
let statusError = '';
let signInBusy = false;
let signInOpened = false;
let filter = 'newest';
let query = '';
let selection = null;
let listType = '';
let statusKey = '';
let statusAction = null;
let moreTimer, searchTimer, pollTimer, toastTimer;
let generation = 0;
let shelf = freshShelf();

function freshShelf() {
  return { cards: [], byId: new Map(), more: true, loading: false, started: false, error: '', emptyPages: 0 };
}

function bridgeCall(method, params = {}) {
  const bridge = window.webkit?.messageHandlers?.movieNight;
  if (!bridge || typeof bridge.postMessage !== 'function') {
    return Promise.reject(new Error('Open this window in movie night to continue.'));
  }
  const id = 'movie-night-' + (++requestNumber);
  const timeout = ({ shelf: 150000, download: 180000, signIn: 300000, openFile: 300000 })[method] || 30000;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      requests.delete(id);
      reject(new Error('The request timed out. Please try again.'));
    }, timeout);
    requests.set(id, { resolve, reject, timer });
    try { bridge.postMessage({ id, method, params }); }
    catch {
      clearTimeout(timer); requests.delete(id);
      reject(new Error('Couldn’t reach movie night. Please try again.'));
    }
  });
}

function message(error) {
  if (typeof error === 'string' && error.trim()) return error.slice(0, 450);
  return (typeof error?.message === 'string' && error.message.trim())
    ? error.message.slice(0, 450) : 'Please try again.';
}

window.movieNightReply = reply => {
  const pending = requests.get(String(reply?.id));
  if (!pending) return;
  requests.delete(String(reply.id));
  clearTimeout(pending.timer);
  if (reply.error) pending.reject(new Error(message(reply.error)));
  else pending.resolve(reply.result);
};

window.movieNightEvent = (event, payload) => {
  if (event === 'status' && typeof payload?.signedIn === 'boolean') applyStatus(payload);
  if (event === 'badge') applyBadge(payload);
  if (event === 'showLibrary') navigate('library');
  if (event === 'libraryChanged') void refreshAfterChange('library');
  if ((event === 'library' || event === 'jobs') && Array.isArray(payload)) applyList(event, payload);
};

function applyBadge(badge) {
  if (!badge || typeof badge !== 'object') return;
  const count = Number.isSafeInteger(badge.count) && badge.count > 0 ? badge.count : 0;
  $('invite-count').hidden = !count;
  $('invite-count').textContent = count > 99 ? '99+' : String(count);
  const friends = 'Friends and invitations' + (count ? ', ' + count + ' pending' : '');
  $('friends').setAttribute('aria-label', friends);
  $('friends').title = friends + ' (⌘K)';
  const active = badge.inRoom === true;
  const room = active && typeof badge.status === 'string' && badge.status.trim() ? badge.status : 'Watch together';
  $('room').classList.toggle('in-room', active);
  $('room-name').textContent = room;
  $('room').title = room + ' (⌘R)';
  $('room').setAttribute('aria-label', active ? 'Watch together, ' + room : room);
}

async function showTogether(section) {
  try { await bridgeCall('showTogether', { section }); }
  catch (error) { actionError(error); }
}

function node(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function symbol(name, extra = '') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'icon' + (extra ? ' ' + extra : ''));
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(svg.namespaceURI, 'use');
  use.setAttribute('href', '#i-' + name);
  svg.append(use);
  return svg;
}

function posterURL(value) {
  if (typeof value !== 'string' || !value) return '';
  if (/^data:image\/(?:jpeg|jpg|png|webp|gif);base64,/i.test(value)) return value;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : '';
  } catch { return ''; }
}

function isYouTube(movie) {
  return typeof movie.movieId === 'string' && /^yt:[\w-]{11}$/.test(movie.movieId);
}

function durationLabel(duration) {
  if (!Number.isFinite(duration) || duration <= 0) return '';
  const n = Math.floor(duration);
  const pad = v => String(v).padStart(2, '0');
  return (n >= 3600 ? Math.floor(n / 3600) + ':' + pad(Math.floor(n / 60) % 60) : Math.floor(n / 60)) + ':' + pad(n % 60);
}

function addArt(container, movie, lazy) {
  if (isYouTube(movie)) {
    // Give saved videos a recognizable cover without fetching thumbnails or
    // disclosing a local library to a third-party image server.
    const tone = [...movie.movieId].reduce((sum, letter) => sum + letter.charCodeAt(0), 0) % 5;
    const cover = node('span', 'video-cover tone-' + tone);
    cover.setAttribute('aria-hidden', 'true');
    const source = node('span', 'cover-source');
    source.append(symbol('youtube'), 'YouTube');
    cover.append(source, node('span', 'cover-title', movie.title));
    container.replaceChildren(cover);
    return;
  }
  container.replaceChildren(symbol('film'));
  const url = posterURL(movie.poster);
  if (!url) return;
  const img = node('img');
  img.alt = '';
  img.loading = lazy ? 'lazy' : 'eager';
  img.decoding = 'async';
  img.referrerPolicy = 'no-referrer';
  let retried = false;
  img.addEventListener('error', () => {
    if (!retried && url.startsWith('https:') && img.isConnected) {
      retried = true;
      setTimeout(() => { if (img.isConnected) img.src = url; }, 1100);
    } else img.remove();
  });
  img.src = url;
  container.append(img);
}

function makeTile(movie, firstRow) {
  const tile = node('button', 'tile');
  tile.type = 'button';
  tile.dataset.movie = String(movie.id);
  tile.setAttribute('aria-label', movie.year ? movie.title + ', ' + movie.year : movie.title);
  tile.title = movie.title;
  const art = node('span', 'art');
  addArt(art, movie, !firstRow);
  tile.append(art, node('span', 'tile-title', movie.title));
  if (movie.year) tile.append(node('span', 'tile-year', String(movie.year)));
  if (isYouTube(movie)) tile.append(node('span', 'tile-source', ['YouTube', durationLabel(movie.duration)].filter(Boolean).join(' · ')));
  return tile;
}

function paintGrid(type, list) {
  if (listType !== type) { grid.replaceChildren(); listType = type; }
  const old = new Map(Array.from(grid.children, element => [element.dataset.movie, element]));
  const active = new Set();
  let expected = grid.firstElementChild;
  for (let i = 0; i < list.length; i++) {
    const movie = list[i];
    const id = String(movie.id);
    if (active.has(id)) continue;
    active.add(id);
    let tile = old.get(id);
    const previousMovie = tile && tileVersion.get(tile);
    if (!previousMovie || previousMovie.poster !== movie.poster || previousMovie.title !== movie.title || previousMovie.year !== movie.year ||
        previousMovie.movieId !== movie.movieId || (isYouTube(movie) && previousMovie.duration !== movie.duration)) {
      const previous = tile;
      tile = makeTile(movie, i < 6);
      tileVersion.set(tile, movie);
      if (previous) {
        if (expected === previous) expected = tile;
        previous.replaceWith(tile);
      }
    }
    if (type === 'library') {
      let progress = tile.querySelector('progress');
      if (Number.isFinite(movie.progress) && movie.progress > 0) {
        if (!progress) {
          progress = node('progress', 'resume');
          progress.setAttribute('aria-label', 'Played');
          progress.max = 1;
          tile.querySelector('.art').append(progress);
        }
        progress.value = Math.min(1, movie.progress);
      } else progress?.remove();
    }
    if (tile === expected) expected = expected.nextElementSibling;
    else grid.insertBefore(tile, expected);
  }
  for (const [id, tile] of old) if (!active.has(id)) tile.remove();
}

function stateBox({ title = '', copy = '', button = '', action, icon, loading, standalone = false, shortcuts = false } = {}) {
  const el = $('state');
  const key = JSON.stringify([title,copy,button,icon,!!loading,standalone,shortcuts]);
  statusAction = action || null;
  if (key === statusKey) return;
  statusKey = key;
  el.replaceChildren();
  el.hidden = !title && !copy && !loading && !button;
  if (el.hidden) return;
  el.className = 'state ' + (standalone ? 'standalone' : 'compact');
  if (loading) el.append(node('span', 'spinner'));
  else if (icon) el.append(symbol(icon, 'state-icon'));
  if (title) el.append(node('h2', '', title));
  if (copy) el.append(node('p', '', copy));
  if (button) {
    const control = node('button', standalone ? 'primary' : 'secondary', button);
    control.type = 'button';
    control.addEventListener('click', () => statusAction?.());
    el.append(control);
  }
  if (shortcuts) {
    const actions = node('div', 'quick-actions');
    for (const [icon, label, run] of [['folder','Open file…',openFile], ['room','Watch together',()=>showTogether('room')], ['youtube','YouTube',()=>showTogether('youtube')]]) {
      const shortcut = node('button');
      shortcut.type = 'button';
      shortcut.append(symbol(icon), label);
      shortcut.addEventListener('click', run);
      actions.append(shortcut);
    }
    el.append(actions);
  }
}

function showToast(text) {
  clearTimeout(toastTimer);
  const box = $('toast');
  box.textContent = text; box.hidden = false;
  toastTimer = setTimeout(() => { box.hidden = true; }, 4200);
}

function cleanedCard(card) {
  if (!card || card.id === undefined || card.id === null || String(card.id) === '' || typeof card.title !== 'string' || !card.title.trim()) return null;
  return { ...card, id: String(card.id), title: card.title.trim() };
}

function applyStatus(result) {
  if (typeof result?.signedIn !== 'boolean') return;
  applyBadge(result.badge);
  const was = signedIn;
  const previousAccount = account;
  signedIn = result.signedIn;
  account = typeof result.account === 'string' ? result.account.trim() : '';
  statusError = '';
  if (signedIn) signInOpened = false;
  $('account-name').textContent = signedIn ? account || 'Signed in' : 'Sign in';
  $('account').title = signedIn ? account || 'Signed in' : 'Sign in to RuTracker';
  $('account').disabled = signedIn || signInBusy;
  if (was !== signedIn || (signedIn && previousAccount !== account)) {
    if (dialog.open) dialog.close();
    resetShelf();
  } else if (view === 'browse' && !signedIn) paint();
}

function refreshStatus() {
  if (reading.status) return reading.status;
  reading.status = bridgeCall('status').then(result => {
    if (typeof result?.signedIn !== 'boolean') throw new Error('Account status is unavailable.');
    applyStatus(result);
  }).catch(error => {
    statusError = message(error);
    if (view === 'browse' && signedIn === null) paint();
  }).finally(() => { delete reading.status; });
  return reading.status;
}

function applyList(kind, items) {
  if (kind === 'library') cache.library = items.map(cleanedCard).filter(Boolean);
  else {
    cache.jobs = items.filter(job => job?.id !== undefined && job?.id !== null).map(job => ({ ...job, id: String(job.id) }));
    for (const job of cache.jobs) {
      if (['error','failed','canceled','cancelled'].includes(stage(job))) submittedDownloads.delete(String(job.movieId || job.id));
    }
  }
  feeds[kind] = { loaded: true, error: '' };
  const active = cache.jobs.filter(job => !finished(job) && !['cancelled','canceled','error','failed'].includes(stage(job))).length;
  $('job-count').textContent = String(active); $('job-count').hidden = active === 0;
  if (view === kind) paint();
  if (dialog.open) paintAction();
}

function refreshList(kind) {
  if (reading[kind]) return reading[kind];
  reading[kind] = bridgeCall(kind).then(result => {
    if (!Array.isArray(result)) throw new Error('Couldn’t read the ' + (kind === 'jobs' ? 'transfers.' : 'library.'));
    applyList(kind, result);
  }).catch(error => {
    feeds[kind].error = message(error);
    if (view === kind) paint();
  }).finally(() => { delete reading[kind]; });
  return reading[kind];
}

async function refreshAfterChange(kind) {
  if (reading[kind]) await reading[kind];
  return refreshList(kind);
}


function resetShelf() {
  clearTimeout(moreTimer);
  generation++;
  shelf = freshShelf();
  offsets.browse = 0;
  if (view === 'browse') {
    viewport.scrollTop = 0;
    paint();
    if (signedIn) loadPage();
  }
}

function releaseOrder(movie) {
  const date = typeof movie.date === 'string' ? movie.date.slice(0, 10) : '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(date)) return date;
  return /^\d{4}$/.test(String(movie.year)) ? movie.year + '-01-01' : '';
}

function nearEnd() {
  return viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight < Math.max(280, viewport.clientHeight * .65);
}

function considerMore() {
  clearTimeout(moreTimer);
  if (view !== 'browse' || document.hidden || !signedIn || !shelf.more || shelf.loading || shelf.error || !nearEnd()) return;
  const current = generation;
  const delay = shelf.emptyPages ? Math.min(1800, shelf.emptyPages * 350) : 50;
  moreTimer = setTimeout(() => {
    if (current === generation && view === 'browse' && !document.hidden && nearEnd()) loadPage();
  }, delay);
}

async function loadPage() {
  const model = shelf;
  if (!signedIn || model.loading || (!model.more && model.started)) return;
  const reset = !model.started;
  model.loading = true; model.error = '';
  if (view === 'browse') paint();
  try {
    const result = await bridgeCall('shelf', { filter, query, reset });
    if (model !== shelf || !signedIn) return;
    if (!Array.isArray(result?.cards) || typeof result.more !== 'boolean') throw new Error('Couldn’t read the movie results.');
    const oldCount = model.cards.length;
    for (const raw of result.cards) {
      const card = cleanedCard(raw);
      if (!card || model.byId.has(card.id)) continue;
      model.byId.set(card.id, card);
      model.cards.push(card);
    }
    if (filter !== 'popular' && !query) model.cards.sort((a,b) => releaseOrder(b).localeCompare(releaseOrder(a)));
    model.more = result.more; model.started = true;
    model.emptyPages = oldCount === model.cards.length ? model.emptyPages + 1 : 0;
  } catch (error) {
    if (model !== shelf) return;
    model.error = message(error);
    void refreshStatus();
  } finally {
    model.loading = false;
    if (model === shelf && view === 'browse') { paint(); requestAnimationFrame(considerMore); }
  }
}

function stage(job) { return String(job?.status || '').trim().toLowerCase(); }
function finished(job) { return ['done','ready','completed','complete'].includes(stage(job)); }
function sameTitleAndYear(list, movie) {
  if (!movie.year || !movie.title) return undefined;
  const title = movie.title.trim().toLowerCase();
  const matches = list.filter(item => String(item.year) === String(movie.year) && String(item.title || '').trim().toLowerCase() === title);
  return matches.length === 1 ? matches[0] : undefined;
}
function libraryFor(card) {
  return cache.library.find(item => item.id === card.id || (item.movieId && String(item.movieId) === card.id)) || sameTitleAndYear(cache.library, card);
}
function jobFor(card) {
  const active = cache.jobs.filter(job => !['error','failed','cancelled','canceled'].includes(stage(job)));
  return active.find(job => String(job.movieId || job.id) === card.id) || sameTitleAndYear(active, card);
}
function jobLibrary(job) {
  return cache.library.find(item => item.id === String(job.movieId || job.id) || (item.movieId && String(item.movieId) === String(job.movieId || job.id))) || sameTitleAndYear(cache.library, job);
}

function paintJobs() {
  const list = $('transfer-list');
  const signature = JSON.stringify(cache.jobs.map(job => [job.id, job.title, job.status, job.progress, job.message, job.speedText, job.canCancel, jobLibrary(job)?.id, pendingActions.has('cancel:' + job.id)]));
  if (list.dataset.signature === signature) return;
  const focused = document.activeElement?.closest('[data-job]');
  const focusedId = focused?.dataset.job;
  list.dataset.signature = signature;
  list.replaceChildren();
  for (const job of cache.jobs) {
    const row = node('article', 'transfer');
    const info = node('div');
    info.append(node('strong', '', job.title || 'Movie'));
    const status = String(job.status || 'Transfer');
    const label = status.charAt(0).toUpperCase() + status.slice(1);
    const detail = typeof job.message === 'string' ? job.message.trim() : '';
    info.append(node('small', '', detail && detail.toLowerCase() !== stage(job) ? label + ' · ' + detail : label));
    const meter = node('div', 'meter');
    if (Number.isFinite(job.progress) && job.progress >= 0 && job.progress <= 1) {
      const progress = node('progress');
      progress.max = 1; progress.value = job.progress;
      progress.setAttribute('aria-label', 'Download progress for ' + (job.title || 'movie'));
      meter.append(progress);
      meter.append(node('div', 'speed', [Math.floor(job.progress * 100) + '%', job.speedText].filter(Boolean).join(' · ')));
    } else if (job.speedText) meter.append(node('span','speed',String(job.speedText)));
    row.append(info, meter);
    const canCancel = job.canCancel === true || (job.canCancel === undefined && ['queued','finding','downloading','paused','checking'].includes(stage(job)));
    if (finished(job) || canCancel) {
      const button = node('button','secondary');
      button.dataset.job = job.id;
      if (finished(job)) {
        const item = jobLibrary(job);
        button.textContent = item ? 'Play' : 'View library';
        button.onclick = () => item ? play(item.id) : navigate('library');
      } else {
        button.textContent = 'Cancel';
        button.disabled = pendingActions.has('cancel:' + job.id);
        button.onclick = () => cancelJob(job.id);
      }
      row.append(button);
    }
    list.append(row);
  }
  if (focusedId && !focused.isConnected) Array.from(list.querySelectorAll('[data-job]')).find(el => el.dataset.job === focusedId)?.focus({ preventScroll: true });
}

function paint() {
  $('heading').textContent = ({browse:'Browse', library:'Library', jobs:'Transfers'})[view];
  $('filters').hidden = view !== 'browse' || !signedIn;
  $('search-form').hidden = view !== 'browse' || !signedIn;
  $('transfer-list').hidden = view !== 'jobs' || cache.jobs.length === 0;
  grid.hidden = view === 'jobs';
  $('sentinel').hidden = view !== 'browse' || !signedIn;
  for (const button of document.querySelectorAll('[data-view]')) {
    if (button.dataset.view === view) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  for (const button of $('filters').querySelectorAll('button')) button.setAttribute('aria-pressed', String(!query && button.dataset.filter === filter));
  viewport.setAttribute('aria-label', ({browse:'Movie results',library:'Movie library',jobs:'Transfers'})[view]);
  if (view === 'browse') {
    paintGrid('browse', signedIn ? shelf.cards : []);
    if (signedIn === null) {
      stateBox(statusError ? {title:'Couldn’t connect',copy:statusError,button:'Retry',action:refreshStatus,standalone:true,shortcuts:true}
        : {copy:'Checking sign-in…',loading:true,standalone:true});
    } else if (!signedIn) {
      stateBox({ title:'Sign in to browse', copy:signInOpened ? 'Finish signing in using the account window.' : 'Use your RuTracker account to browse available movies. You can also start watching below.',
        button:signInBusy ? '' : 'Sign in', icon:'user', action:signIn, standalone:true, shortcuts:true });
    } else if (shelf.error) {
      stateBox({title:shelf.cards.length ? '' : 'Couldn’t load movies',copy:shelf.error,button:'Retry',action:loadPage,standalone:!shelf.cards.length});
    } else if (shelf.loading || (shelf.more && !shelf.cards.length)) {
      stateBox({copy:shelf.cards.length ? 'Loading more movies…' : 'Finding available movies…',loading:true,standalone:!shelf.cards.length});
    } else if (!shelf.cards.length) {
      stateBox({title:'No movies found',copy:query ? 'Try another title or choose a category.' : 'There are no available movies in this selection.',icon:'search',standalone:true});
    } else stateBox();
    return;
  }
  if (view === 'library') paintGrid('library', cache.library);
  if (view === 'jobs') paintJobs();
  const feed = feeds[view];
  const hasItems = cache[view].length > 0;
  if (feed.error) {
    stateBox({title:hasItems ? '' : 'Couldn’t load ' + (view === 'jobs' ? 'transfers' : 'the library'),copy:feed.error,button:'Retry',action:()=>refreshList(view),standalone:!hasItems});
  } else if (!feed.loaded) stateBox({copy:'Loading…',loading:true,standalone:true});
  else if (!hasItems && view === 'library') stateBox({title:'Your library is empty',copy:'Completed movies appear here.',button:'Open local file',icon:'library',action:openFile,standalone:true});
  else if (!hasItems) stateBox({title:'No transfers',copy:'Downloads appear here when you start one.',button:'Browse movies',icon:'transfer',action:()=>navigate('browse'),standalone:true});
  else stateBox();
}

function navigate(next) {
  if (dialog.open) dialog.close();
  if (view !== next) {
    offsets[view] = viewport.scrollTop;
    view = next;
    paint();
    viewport.scrollTop = offsets[next] || 0;
  }
  if (next === 'browse') {
    if (signedIn && !shelf.started && !shelf.loading && !shelf.error) loadPage();
    else considerMore();
  } else refreshList(next);
}

function searchNow() {
  clearTimeout(searchTimer);
  const term = $('search-box').value.trim();
  if (query === term) return;
  query = term;
  resetShelf();
}

function selectFilter(next) {
  clearTimeout(searchTimer);
  if (!query && filter === next && !$('search-box').value) return;
  query = ''; filter = next; $('search-box').value = '';
  resetShelf();
}


const submittedDownloads = new Set();

function actionFor(movie) {
  const item = selection?.local ? movie : libraryFor(movie);
  if (item) return { method:'play', id:item.id, label:isYouTube(item) ? (item.progress > 0 ? 'Resume video' : 'Play video') : 'Play movie' };
  const job = jobFor(movie);
  if (job && finished(job)) return { method:'library', label:'View library' };
  if (job || submittedDownloads.has(movie.id)) return { method:'jobs', label:'View transfer' };
  return signedIn ? { method:'download', id:movie.id, label:'Download' } : { method:'signIn', label:'Sign in to download' };
}

function paintAction() {
  if (!selection) return;
  const movie = selection.movie;
  const action = actionFor(movie);
  const pending = pendingActions.has('download:' + movie.id) || pendingActions.has('play:' + action.id);
  const button = $('detail-action');
  button.disabled = pending || (action.method === 'signIn' && signInBusy);
  button.textContent = pending ? (action.method === 'play' ? 'Opening…' : 'Starting…') : action.label;
}

function openDetails(movie, trigger) {
  selection = { movie, trigger, local:view === 'library' };
  $('detail-title').textContent = movie.title;
  let when = movie.year ? String(movie.year) : '';
  if (isYouTube(movie)) when = ['YouTube', durationLabel(movie.duration)].filter(Boolean).join(' · ');
  if (typeof movie.date === 'string' && /^\d{4}-\d{2}-\d{2}/.test(movie.date)) {
    const stamp = Date.parse(movie.date.slice(0,10) + 'T00:00:00Z');
    if (Number.isFinite(stamp)) when = new Intl.DateTimeFormat(undefined,{year:'numeric', month:'short', day:'numeric', timeZone:'UTC'}).format(stamp);
  }
  $('detail-meta').textContent = [when, movie.runtime, movie.rating].filter(value => typeof value === 'string' && value.trim()).join(' · ');
  $('detail-description').textContent = typeof movie.detail === 'string' ? movie.detail : '';
  $('detail-error').hidden = true;
  addArt($('detail-art'), movie, false);
  paintAction();
  dialog.showModal();
}

function actionError(error) {
  const text = message(error);
  if (dialog.open) { $('detail-error').textContent = text; $('detail-error').hidden = false; }
  else showToast(text);
}

async function play(id) {
  const key = 'play:' + id;
  if (pendingActions.has(key)) return;
  pendingActions.add(key); paintAction();
  try {
    await bridgeCall('play', {id});
    if (dialog.open && selection && (selection.movie.id === id || libraryFor(selection.movie)?.id === id)) dialog.close();
  } catch (error) { actionError(error); }
  finally { pendingActions.delete(key); paintAction(); }
}

async function download(movie) {
  const key = 'download:' + movie.id;
  if (pendingActions.has(key) || submittedDownloads.has(movie.id)) return;
  pendingActions.add(key); paintAction();
  try {
    const result = await bridgeCall('download', {id:movie.id});
    if (result?.cancelled || result?.canceled) return;
    submittedDownloads.add(movie.id);
    await refreshAfterChange('jobs');
    showToast('Transfer started for ' + movie.title + '.');
  } catch (error) { actionError(error); void refreshStatus(); }
  finally { pendingActions.delete(key); paintAction(); }
}

async function cancelJob(id) {
  const key = 'cancel:' + id;
  if (pendingActions.has(key)) return;
  pendingActions.add(key); paintJobs();
  try {
    await bridgeCall('cancel', {id});
    const job = cache.jobs.find(item => item.id === id);
    if (job) submittedDownloads.delete(String(job.movieId || job.id));
    await refreshAfterChange('jobs');
  } catch (error) { actionError(error); }
  finally { pendingActions.delete(key); if (view === 'jobs') paintJobs(); }
}

async function openFile() {
  if (pendingActions.has('openFile')) return;
  pendingActions.add('openFile');
  try { await bridgeCall('openFile'); await refreshAfterChange('library'); }
  catch (error) { actionError(error); }
  finally { pendingActions.delete('openFile'); }
}

async function signIn() {
  if (signInBusy || signedIn) return;
  signInBusy = true; signInOpened = true;
  $('account').disabled = true; paint(); paintAction();
  try { await bridgeCall('signIn'); }
  catch (error) { signInOpened = false; actionError(error); }
  finally {
    signInBusy = false;
    $('account').disabled = !!signedIn;
    await refreshStatus();
    if (view === 'browse') paint();
    paintAction();
  }
}

$('detail-action').addEventListener('click', () => {
  if (!selection) return;
  $('detail-error').hidden = true;
  const movie = selection.movie;
  const action = actionFor(movie);
  if (action.method === 'play') play(action.id);
  else if (action.method === 'download') download(movie);
  else if (action.method === 'signIn') signIn();
  else navigate(action.method);
});
$('detail-close').addEventListener('click', () => dialog.close());
dialog.addEventListener('click', e => {
  if (e.target !== dialog) return;
  const rect = dialog.getBoundingClientRect();
  if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) dialog.close();
});
dialog.addEventListener('close', () => {
  if (dialog.open) return;
  const origin = selection?.trigger;
  selection = null;
  if (origin?.isConnected && origin.offsetParent !== null) origin.focus({preventScroll:true});
});
grid.addEventListener('click', event => {
  const tile = event.target.closest('button[data-movie]');
  if (!tile) return;
  const movie = view === 'library' ? cache.library.find(item=>item.id === tile.dataset.movie) : shelf.byId.get(tile.dataset.movie);
  if (movie) openDetails(movie, tile);
});

document.querySelectorAll('[data-view]').forEach(button => button.addEventListener('click', () => navigate(button.dataset.view)));
document.querySelectorAll('[data-section]').forEach(button => button.addEventListener('click', () => showTogether(button.dataset.section)));
$('filters').addEventListener('click', e => { const button=e.target.closest('button[data-filter]'); if (button) selectFilter(button.dataset.filter); });
$('open-file').addEventListener('click',openFile);
$('account').addEventListener('click',signIn);
$('search-form').addEventListener('submit', event => { event.preventDefault(); searchNow(); });
$('search-box').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(searchNow, 430); });
viewport.addEventListener('scroll', considerMore, {passive:true});
window.addEventListener('resize', considerMore);
if ('IntersectionObserver' in window) {
  const observer = new IntersectionObserver(entries => { if (entries.some(entry=>entry.isIntersecting)) considerMore(); }, {root:viewport,rootMargin:'350px'});
  observer.observe($('sentinel'));
}
document.addEventListener('keydown', event => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'f' && !dialog.open) {
    event.preventDefault(); navigate('browse'); $('search-box').focus(); $('search-box').select(); return;
  }
  const focused = document.activeElement;
  if (!focused?.matches('.tile') || dialog.open || event.metaKey || event.ctrlKey || event.altKey) return;
  const keys = ['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'];
  if (!keys.includes(event.key)) return;
  const tiles = Array.from(grid.children);
  const columns = getComputedStyle(grid).gridTemplateColumns.split(/\s+/).length;
  const step = {ArrowLeft:-1,ArrowRight:1,ArrowUp:-columns,ArrowDown:columns}[event.key];
  tiles[Math.max(0,Math.min(tiles.length-1,tiles.indexOf(focused)+step))]?.focus();
  event.preventDefault();
});

async function poll() {
  clearTimeout(pollTimer);
  if (!document.hidden) {
    const updates = [refreshStatus(), refreshList('jobs')];
    if (!feeds.library.loaded || view === 'library' || dialog.open) updates.push(refreshList('library'));
    await Promise.all(updates);
  }
  clearTimeout(pollTimer);
  pollTimer = setTimeout(poll, !signedIn && signInOpened ? 2000 : view === 'jobs' ? 2300 : 6000);
}
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) { poll(); considerMore(); }
  else { clearTimeout(moreTimer); clearTimeout(pollTimer); }
});
paint();
poll();

