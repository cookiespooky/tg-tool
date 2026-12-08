// The page around the canvas: the header with Back, the people table, the card of whatever is in the centre, the
// view controls. Read-only — nothing here writes anywhere but this browser's own preferences.
//
// Every piece of collected text reaches the page through textContent, never through markup: a name is somebody
// else's input.
(function (root) {
  'use strict'
  const TG = root.TG
  const V = TG.views

  const model = V.buildModel(JSON.parse(document.getElementById('graph-data').textContent))

  // ---- preferences: this browser only, and the page works without them -----------------------------------------

  const PREFS_KEY = 'tg-tool.graph.page'
  function loadPrefs() {
    try {
      return Object.assign({ hideNames: false, includeBots: false, onlyIntersections: false, collapse: false, largeShared: false }, JSON.parse(root.localStorage.getItem(PREFS_KEY) || '{}'))
    } catch (e) {
      return { hideNames: false, includeBots: false, onlyIntersections: false, collapse: false, largeShared: false }
    }
  }
  function savePrefs() {
    try {
      root.localStorage.setItem(PREFS_KEY, JSON.stringify(prefs))
    } catch (e) {
      /* a private window or a blocked store: the switches still work until the page is closed */
    }
  }
  const prefs = loadPrefs()

  const state = {
    trail: [{ type: 'home' }],
    tab: 'graph',
    // The "+ N" node of the current view was clicked: show everything. Reset by every navigation.
    expanded: false,
    // Home: ids of the groups left switched on; null — all of them.
    chats: null,
    layoutMode: 'anchored',
    sort: { key: 'last', dir: -1 },
    filter: '',
    // The table's column filters, by column key. Together with the search box they are also the graph's lens.
    filters: {},
  }

  // ---- small helpers ----------------------------------------------------------------------------------------------

  function el(tag, props, children) {
    const node = document.createElement(tag)
    for (const [key, value] of Object.entries(props || {})) {
      if (value === undefined || value === null || value === false) continue
      if (key === 'class') node.className = value
      else if (key === 'text') node.textContent = value
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value)
      else if (key in node && typeof value === 'boolean') node[key] = value
      else node.setAttribute(key, value === true ? '' : String(value))
    }
    for (const child of [].concat(children || [])) if (child) node.append(child)
    return node
  }

  const pad = (n) => String(n).padStart(2, '0')
  function day(ts) {
    if (!ts) return '—'
    const d = new Date(ts * 1000)
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
  }
  function minute(ts) {
    if (!ts) return '—'
    const d = new Date(ts * 1000)
    return `${day(ts)} ${pad(d.getHours())}:${pad(d.getMinutes())}`
  }
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`

  const personName = (p) => V.personLabel(model, p, prefs.hideNames)
  const chatName = (c) => V.chatLabel(model, c, prefs.hideNames)
  const current = () => state.trail[state.trail.length - 1]
  const sameCenter = (a, b) => a.type === b.type && a.id === b.id
  const shownPeople = () => [...model.people.values()].filter((p) => prefs.includeBots || !p.bot)

  function lastSeen(p) {
    return Math.max(p.dialog && p.dialog.last ? p.dialog.last : 0, ...p.chats.map((row) => row.last || 0))
  }

  // ---- navigation ---------------------------------------------------------------------------------------------------

  function navigate(center) {
    if (!sameCenter(center, current())) state.trail.push(center)
    state.expanded = false
    state.tab = 'graph'
    render()
  }

  function back() {
    if (state.tab !== 'graph') {
      state.tab = 'graph'
    } else if (state.expanded) {
      state.expanded = false
    } else if (state.trail.length > 1) {
      state.trail.pop()
    } else {
      return
    }
    render()
  }

  function onNodeClick(node) {
    if (node.action === 'expand') {
      state.expanded = true
      render()
    } else if (node.action === 'direct') {
      navigate({ type: 'direct' })
    } else if (node.kind === 'user' || node.kind === 'chat') {
      navigate({ type: node.kind, id: Number(node.id.split(':')[1]) })
    }
  }

  // ---- the frame --------------------------------------------------------------------------------------------------------

  const backButton = el('button', { class: 'back', type: 'button', text: '← Back', onclick: back })
  const title = el('h1', { class: 'title' })
  const tabGraph = el('button', { class: 'tab', type: 'button', text: 'Graph', onclick: () => setTab('graph') })
  const tabPeople = el('button', { class: 'tab', type: 'button', text: 'People', onclick: () => setTab('people') })
  // Shown on both tabs while anything is filtered: on the graph it is the only sign of why people are missing.
  const clearButton = el('button', { class: 'back clear', type: 'button', hidden: true, onclick: () => clearFilters() })
  const hideSwitch = el('input', { type: 'checkbox', checked: prefs.hideNames, onchange: (e) => setPref('hideNames', e.target.checked) })
  const canvasHost = el('div', { class: 'canvas' })
  const hint = el('div', { class: 'hint' })
  const tableHost = el('div', { class: 'table-wrap' })
  const card = el('div', { class: 'card' })
  const controls = el('div', { class: 'controls' })

  document.getElementById('app').append(
    el('header', { class: 'bar' }, [
      backButton,
      title,
      clearButton,
      el('nav', { class: 'tabs' }, [tabGraph, tabPeople]),
      el('label', { class: 'switch', title: 'Replace every name and group title with a number — for showing the page to someone else' }, [hideSwitch, el('span', { text: 'Hide names' })]),
    ]),
    el('main', {}, [el('section', { class: 'stage' }, [canvasHost, hint, tableHost]), el('aside', { class: 'panel' }, [card, controls])]),
  )

  // Profile photos, decoded once. A picture identifies a person as a name does, so «Hide names» hides it too.
  const faces = new Map()
  for (const [id, b64] of Object.entries(model.photos)) {
    const image = new Image()
    image.onload = () => canvas && canvas.sigma.refresh({ skipIndexation: true })
    image.src = `data:image/jpeg;base64,${b64}`
    faces.set(`user:${id}`, image)
  }
  const faceOf = (nodeId) => {
    const image = prefs.hideNames ? null : faces.get(nodeId)
    return image && image.complete && image.naturalWidth ? image : null
  }
  let canvas = null
  canvas = TG.createCanvas(canvasHost, { onNodeClick, imageFor: faceOf })

  function setTab(tab) {
    state.tab = tab
    render()
  }

  function setPref(key, value) {
    prefs[key] = value
    savePrefs()
    render()
  }

  // ---- the card: what is known about the centre -----------------------------------------------------------------------

  const row = (label, value) => el('div', { class: 'row' }, [el('span', { class: 'k', text: label }), el('span', { class: 'v', text: value })])
  const heading = (text) => el('h3', { text })
  const link = (text, center) => el('button', { class: 'link', type: 'button', text, onclick: () => navigate(center) })

  function list(items, empty) {
    if (items.length === 0) return el('p', { class: 'muted', text: empty })
    return el('ul', { class: 'list' }, items.map((parts) => el('li', {}, parts)))
  }

  function linkItem(person, l) {
    const other = l.a === person ? l.b : l.a
    // The kind reads from the first person to the second, so say which way this one points.
    const direction = l.a === person ? `${l.kind} →` : `← ${l.kind}`
    const about = [l.basis, l.source ? `source: ${l.source}` : null, [l.by, l.at ? day(l.at) : null].filter(Boolean).join(', ')].filter(Boolean)
    return [el('span', { class: 'kind', text: direction }), ' ', link(personName(other), { type: 'user', id: other.id }), about.length ? el('div', { class: 'muted', text: about.join(' · ') }) : null]
  }

  function userCard(p) {
    const parts = [el('h2', { text: personName(p) })]
    if (!prefs.hideNames && model.photos[p.id]) parts.unshift(el('img', { class: 'avatar', alt: '', src: `data:image/jpeg;base64,${model.photos[p.id]}` }))
    if (!prefs.hideNames) parts.push(el('p', { class: 'muted', text: [p.username ? `@${p.username}` : null, `id ${p.id}`, p.bot ? 'bot' : null].filter(Boolean).join(' · ') }))
    parts.push(heading('Direct chat'))
    parts.push(p.dialog ? row('Last message', `${day(p.dialog.last)} · ${p.dialog.last_from_me ? 'from you' : 'from them'}`) : el('p', { class: 'muted', text: 'None — known only from groups.' }))
    parts.push(heading(`Wrote in ${plural(p.chats.length, 'group', 'groups')}`))
    parts.push(
      list(
        p.chats.map((r) => [link(chatName(r.chat), { type: 'chat', id: r.chat.id }), el('div', { class: 'muted', text: `${plural(r.count, 'message', 'messages')} · ${day(r.first)} — ${day(r.last)}` })]),
        'In none of the named groups.',
      ),
    )
    if (p.common) {
      parts.push(heading('Groups shared with you'))
      parts.push(list(prefs.hideNames ? [[`${plural(p.common.chats.length, 'group', 'groups')}`]] : p.common.chats.map((c) => [c.title, c.members ? el('span', { class: 'count', text: ` · ${c.members}` }) : null]), 'None.'))
      parts.push(el('p', { class: 'muted', text: `As Telegram answered on ${day(p.common.asked_at)}.` }))
    }
    if (!prefs.hideNames) {
      const known = PROFILE.map((c) => [c.label, c.show(p)]).filter(([, v]) => v && v !== '—')
      if (known.length) {
        parts.push(heading('Profile'))
        for (const [k, v] of known) parts.push(row(k, v))
        if (p.profile && p.profile.asked_at) parts.push(el('p', { class: 'muted', text: `As Telegram answered on ${day(p.profile.asked_at)}.` }))
      }
    }
    parts.push(heading(`Assigned links · ${p.links.length}`))
    parts.push(list(p.links.map((l) => linkItem(p, l)), 'None assigned.'))
    return parts
  }

  function chatCard(c) {
    const people = c.people.filter((r) => prefs.includeBots || !r.person.bot)
    return [
      el('h2', { text: chatName(c) }),
      el('p', { class: 'muted', text: c.listed ? 'A group named in the settings.' : 'No longer named in the settings — kept as it was read.' }),
      row('People who wrote', String(people.length)),
      row('Messages read', String(c.messages)),
      row('Read back to', c.complete ? `${day(c.readFrom)} — the start` : day(c.readFrom)),
      row('Last read on', day(c.readAt)),
      heading('Most active'),
      list(
        people.slice(0, 12).map((r) => [link(personName(r.person), { type: 'user', id: r.person.id }), el('span', { class: 'count', text: ` ${r.count}` })]),
        'Nobody wrote in the part that was read.',
      ),
      el('p', { class: 'muted', text: '«Wrote here» is what is known. Someone silent in the part that was read is not on the page.' }),
    ]
  }

  function overviewCard(neighborhood) {
    const people = shownPeople()
    const direct = people.filter((p) => p.dialog).length
    const parts = [
      el('h2', { text: current().type === 'direct' ? 'Direct chats' : 'Circle' }),
      row('People', String(people.length)),
      row('Direct chats', String(direct)),
      row('Groups', String(model.chats.size)),
      row('Assigned links', String(model.links.length)),
      row('Collected', minute(model.updated)),
    ]
    if (current().type === 'direct' || neighborhood.center === 'direct') {
      parts.push(el('p', { class: 'muted', text: 'Everyone you have a direct chat with, the most recent in the middle. Nothing joins them here except the links you assign.' }))
    }
    if (model.chats.size === 0) {
      parts.push(el('p', { class: 'note', text: 'No groups are named yet. Name the ones that matter in graph_chats and run «graph collect» again: this view will then show who joins which of them.' }))
    }
    parts.push(el('p', { class: 'muted', text: 'The page holds names, dates, counts and the profiles that were asked for — no message text.' }))
    return parts
  }

  function renderCard(neighborhood) {
    const center = current()
    let parts
    if (center.type === 'user' && model.people.has(center.id)) parts = userCard(model.people.get(center.id))
    else if (center.type === 'chat' && model.chats.has(center.id)) parts = chatCard(model.chats.get(center.id))
    else parts = overviewCard(neighborhood)
    card.replaceChildren(...parts.filter(Boolean))
  }

  // ---- the view controls -------------------------------------------------------------------------------------------------

  function check(label, checked, onchange, disabled) {
    return el('label', { class: 'check' }, [el('input', { type: 'checkbox', checked, disabled, onchange: (e) => onchange(e.target.checked) }), el('span', { text: label })])
  }

  function toggleChat(id, on) {
    const selected = new Set(state.chats || model.chatList.map((c) => c.id))
    if (on) selected.add(id)
    else selected.delete(id)
    state.chats = selected.size === model.chatList.length ? null : selected
    render()
  }

  const dot = (color) => el('i', { class: 'dot', style: `background:${color}` })
  const line = (cls) => el('i', { class: `line ${cls}` })

  function renderControls() {
    const C = TG.theme.graph
    const parts = [heading('View')]
    if (model.chatList.length > 1) {
      parts.push(check('Only people who join two or more groups', prefs.onlyIntersections, (v) => setPref('onlyIntersections', v)))
    }
    parts.push(check('Show bots', prefs.includeBots, (v) => setPref('includeBots', v)))
    if (model.shared.size > 0) parts.push(check(`Shared groups over ${V.DEFAULTS.maxSharedMembers} members too`, prefs.largeShared, (v) => setPref('largeShared', v)))
    parts.push(check('Collapse the less active into one node', prefs.collapse, (v) => setPref('collapse', v)))
    if (model.chatList.length > 0) {
      parts.push(heading('Groups on the start view'))
      parts.push(el('div', { class: 'checks' }, model.chatList.map((c) => check(`${chatName(c)} · ${c.people.length}`, !state.chats || state.chats.has(c.id), (v) => toggleChat(c.id, v)))))
    }
    parts.push(heading('Legend'))
    parts.push(
      el('ul', { class: 'legend' }, [
        el('li', {}, [dot(C.user), 'A person you have a direct chat with']),
        el('li', {}, [dot(C.discovered), 'A person known only from a group']),
        el('li', {}, [dot(C.chat), 'A group']),
        el('li', {}, [dot(C.more), 'Collapsed — click to open']),
        el('li', {}, [line('solid'), 'Wrote in the group — observed']),
        el('li', {}, [line('faint'), 'Is in a group you share — as Telegram listed']),
        el('li', {}, [line('dashed'), 'A link somebody assigned']),
      ]),
    )
    parts.push(el('p', { class: 'muted', text: 'Click a node to open it, drag to move it, scroll to zoom. Esc goes back.' }))
    controls.replaceChildren(...parts)
  }

  // ---- the table ------------------------------------------------------------------------------------------------------------

  // What `graph profiles` and the dialog list said about a person. Every one of them identifies somebody, so with
  // names hidden they all read as a dash.
  const SEEN = { online: 'online', recently: 'recently', lastweek: 'within a week', lastmonth: 'within a month', empty: 'long ago' }
  const yes = (v) => (v ? 'yes' : '—')
  const fact = (p, k) => (p.facts ? p.facts[k] : null)
  const prof = (p, k) => (p.profile ? p.profile[k] : null)
  const biz = (p, k) => (p.profile && p.profile.business ? p.profile.business[k] : null)
  const channel = (p) => prof(p, 'channel')
  const seenRank = (p) => {
    const s = fact(p, 'seen')
    if (!s) return 0
    return s.at || { online: 4e10, recently: 3, lastweek: 2, lastmonth: 1 }[s.kind] || 0
  }
  const birthday = (p) => {
    const b = prof(p, 'birthday')
    return b ? `${String(b.day).padStart(2, '0')}.${String(b.month).padStart(2, '0')}${b.year ? `.${b.year}` : ''}` : ''
  }
  const hours = (p) => {
    const open = biz(p, 'open')
    if (!open || !open.length) return ''
    const clock = (m) => `${String(Math.floor((m % 1440) / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`
    const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    return open.map(([a, b]) => `${days[Math.floor(a / 1440) % 7]} ${clock(a)}–${clock(b)}`).join(', ') + (biz(p, 'timezone') ? ` (${biz(p, 'timezone')})` : '')
  }
  const flags = (p) => [fact(p, 'verified') && 'verified', fact(p, 'scam') && 'scam', fact(p, 'fake') && 'fake', prof(p, 'blocked') && 'blocked by you', fact(p, 'close_friend') && 'close friend'].filter(Boolean).join(', ')
  const textColumn = (key, label, get, wide) => ({ key, label, wide, private: true, type: 'text', value: (p) => String(get(p) || '').toLocaleLowerCase(), show: (p) => String(get(p) || '—') })
  const numColumn = (key, label, get) => ({ key, label, num: true, private: true, type: 'num', value: (p) => Number(get(p)) || 0, show: (p) => (get(p) == null ? '—' : String(get(p))) })
  const flagColumn = (key, label, get) => ({ key, label, private: true, type: 'flag', value: (p) => (get(p) ? 1 : 0), show: (p) => yes(get(p)), num: true })
  const PROFILE = [
    textColumn('about', 'About', (p) => prof(p, 'about'), true),
    textColumn('channel', 'Channel', (p) => (channel(p) ? [channel(p).title, channel(p).username ? `@${channel(p).username}` : null].filter(Boolean).join(' · ') : ''), true),
    numColumn('subscribers', 'Subscribers', (p) => (channel(p) ? channel(p).subscribers : null)),
    numColumn('shared', 'Shared groups', (p) => (p.profile && !p.profile.error ? p.profile.common_chats_count || 0 : null)),
    flagColumn('contact', 'In your contacts', (p) => fact(p, 'contact')),
    flagColumn('mutual', 'Mutual contact', (p) => fact(p, 'mutual_contact')),
    textColumn('phone', 'Phone', (p) => (fact(p, 'phone') ? `+${fact(p, 'phone')}` : '')),
    { key: 'seen', label: 'Online', num: true, private: true, value: seenRank, show: (p) => { const s = fact(p, 'seen'); return !s ? '—' : s.at && s.kind !== 'online' ? day(s.at) : SEEN[s.kind] || s.kind } },
    flagColumn('premium', 'Premium', (p) => fact(p, 'premium')),
    flagColumn('photo', 'Photo', (p) => fact(p, 'has_photo')),
    { key: 'birthday', label: 'Birthday', private: true, type: 'text', value: (p) => { const b = prof(p, 'birthday'); return b ? b.month * 100 + b.day : 0 }, show: (p) => birthday(p) || '—', num: true },
    textColumn('address', 'Business address', (p) => biz(p, 'address'), true),
    textColumn('hours', 'Business hours', hours, true),
    textColumn('intro', 'Business intro', (p) => [biz(p, 'intro_title'), biz(p, 'intro')].filter(Boolean).join(' — '), true),
    textColumn('forward', 'Name on forwards', (p) => prof(p, 'private_forward_name')),
    textColumn('usernames', 'Other usernames', (p) => (fact(p, 'usernames') || []).filter((u) => u !== p.username).map((u) => `@${u}`).join(' ')),
    numColumn('gifts', 'Gifts', (p) => prof(p, 'gifts')),
    textColumn('note', 'Your note', (p) => prof(p, 'note'), true),
    textColumn('flags', 'Marks', flags),
    { key: 'asked', label: 'Profile asked', num: true, private: true, type: 'date', value: (p) => (p.profile ? p.profile.asked_at || 0 : 0), show: (p) => (!p.profile ? '—' : p.profile.error ? `refused: ${p.profile.error}` : day(p.profile.asked_at)) },
  ]

  const COLUMNS = [
    { key: 'name', label: 'Name', type: 'text', value: (p) => personName(p).toLocaleLowerCase(), show: (p) => personName(p) },
    { key: 'username', label: 'Username', type: 'text', value: (p) => (prefs.hideNames ? '' : (p.username || '').toLocaleLowerCase()), show: (p) => (prefs.hideNames || !p.username ? '—' : `@${p.username}`) },
    { key: 'direct', label: 'Direct chat', type: 'date', value: (p) => (p.dialog ? p.dialog.last || 1 : 0), show: (p) => (p.dialog ? day(p.dialog.last) : '—'), num: true },
    { key: 'groups', label: 'Groups', type: 'num', value: (p) => p.chats.length, show: (p) => String(p.chats.length), num: true },
    { key: 'messages', label: 'Messages', type: 'num', value: (p) => p.chats.reduce((s, r) => s + r.count, 0), show: (p) => String(p.chats.reduce((s, r) => s + r.count, 0)), num: true },
    { key: 'last', label: 'Last seen', type: 'date', value: lastSeen, show: (p) => day(lastSeen(p)), num: true },
    { key: 'links', label: 'Links', type: 'num', value: (p) => p.links.length, show: (p) => String(p.links.length), num: true },
    // Every group a person is known in by title — named ones they wrote in and the ones shared with the owner.
    textColumn('where', 'Group titles', (p) => [...new Set([...p.chats.map((r) => r.chat.title), ...((p.common && p.common.chats) || []).map((c) => c.title)])].filter(Boolean).join(' · '), true),
    ...PROFILE,
  ]
  // The filter reads the texts a person published too: «who offers the same» is one word typed here.
  const SEARCHED = PROFILE.filter((c) => ['about', 'channel', 'address', 'intro', 'note', 'phone'].includes(c.key))
  const cell = (c, p) => (c.private && prefs.hideNames ? '—' : c.show(p))

  // ---- filters: the table's, and the graph's lens ------------------------------------------------------------------

  // One filter per column, by the column's kind: text — contains (a lone * means «filled in»); a number — at
  // least; a date — on or after; a flag — yes or no. A person passes when every filter and the search box agree.
  // The same set of people is what the graph draws: a filter typed here is a lens there.
  const FILTERS = {
    text: (c, v) => {
      const needle = v.trim().toLocaleLowerCase()
      if (!needle) return null
      return needle === '*' ? (p) => c.show(p) !== '—' && c.show(p) !== '' : (p) => c.show(p).toLocaleLowerCase().includes(needle)
    },
    num: (c, v) => (v === '' || Number.isNaN(Number(v)) ? null : (p) => c.value(p) >= Number(v)),
    date: (c, v) => {
      const since = v ? Date.parse(`${v}T00:00:00`) / 1000 : NaN
      return Number.isNaN(since) ? null : (p) => c.value(p) >= since
    },
    flag: (c, v) => (v === 'yes' ? (p) => !!c.value(p) : v === 'no' ? (p) => !c.value(p) : null),
  }
  function activeFilters() {
    const tests = []
    for (const c of COLUMNS) {
      const make = FILTERS[c.type]
      const test = make && state.filters[c.key] !== undefined ? make(c, state.filters[c.key]) : null
      if (test) tests.push(test)
    }
    const needle = state.filter.trim().toLocaleLowerCase()
    if (needle) tests.push((p) => personName(p).toLocaleLowerCase().includes(needle) || (!prefs.hideNames && ((p.username || '').toLocaleLowerCase().includes(needle) || SEARCHED.some((c) => c.value(p).includes(needle)))))
    return tests
  }
  const passing = (people, tests) => people.filter((p) => tests.every((t) => t(p)))
  // The graph's lens: ids of the people who pass, or null when nothing is filtered.
  function lens() {
    const tests = activeFilters()
    return tests.length ? new Set(passing([...model.people.values()], tests).map((p) => p.id)) : null
  }
  function clearFilters() {
    state.filters = {}
    state.filter = ''
    filterInput.value = ''
    for (const input of filterRow.querySelectorAll('input, select')) input.value = ''
    render()
  }

  const filterInput = el('input', {
    class: 'filter',
    type: 'search',
    placeholder: 'Filter by name or profile text',
    'aria-label': 'Filter by name or profile text',
    oninput: (e) => {
      state.filter = e.target.value
      renderRows()
    },
  })
  // Built once and kept: re-making an input on every keystroke would take the cursor out of it.
  const filterRow = el('tr', { class: 'filters' }, COLUMNS.map((c) => {
    const set = (e) => {
      state.filters[c.key] = e.target.value
      renderRows()
    }
    const label = `Filter: ${c.label}`
    const input =
      c.type === 'flag' ? el('select', { 'aria-label': label, onchange: set }, [el('option', { value: '', text: 'any' }), el('option', { value: 'yes', text: 'yes' }), el('option', { value: 'no', text: 'no' })])
      : c.type === 'num' ? el('input', { type: 'number', min: '0', placeholder: '≥', 'aria-label': label, oninput: set })
      : c.type === 'date' ? el('input', { type: 'date', title: 'on or after', 'aria-label': label, oninput: set })
      : c.type === 'text' ? el('input', { type: 'search', placeholder: 'contains · *', title: 'contains this text; * — filled in', 'aria-label': label, oninput: set })
      : null
    return el('th', {}, input ? [input] : [])
  }))
  const headRow = el('tr')
  const tableCount = el('span', { class: 'muted' })
  const tbody = el('tbody')
  const thead = el('thead')
  tableHost.append(el('div', { class: 'table-tools' }, [filterInput, tableCount]), el('div', { class: 'table-scroll' }, [el('table', {}, [thead, tbody])]))

  function showClear() {
    const count = activeFilters().length
    clearButton.hidden = count === 0
    clearButton.textContent = `Clear ${plural(count, 'filter', 'filters')}`
  }

  function renderRows() {
    const column = COLUMNS.find((c) => c.key === state.sort.key)
    const people = shownPeople()
    const tests = activeFilters()
    const rows = passing(people, tests)
    showClear()
    rows.sort((a, b) => {
      const x = column.value(a)
      const y = column.value(b)
      return (x < y ? -1 : x > y ? 1 : a.id - b.id) * state.sort.dir // with names hidden a private column still sorts: the order alone names nobody
    })
    headRow.replaceChildren(
      ...COLUMNS.map((c) => {
        const active = c.key === state.sort.key
        return el('th', { class: c.num ? 'num' : '', 'aria-sort': active ? (state.sort.dir > 0 ? 'ascending' : 'descending') : null }, [
          el('button', {
            type: 'button',
            text: c.label + (active ? (state.sort.dir > 0 ? ' ↑' : ' ↓') : ''),
            onclick: () => {
              // A new column starts from its useful end: text from A, numbers and dates from the largest.
              state.sort = active ? { key: c.key, dir: -state.sort.dir } : { key: c.key, dir: c.num ? -1 : 1 }
              renderRows()
            },
          }),
        ])
      }),
    )
    if (!thead.firstChild) thead.append(headRow, filterRow)
    tbody.replaceChildren(
      ...rows.map((p) =>
        el('tr', { tabindex: 0, onclick: () => navigate({ type: 'user', id: p.id }), onkeydown: (e) => e.key === 'Enter' && navigate({ type: 'user', id: p.id }) }, COLUMNS.map((c) => el('td', { class: (c.num ? 'num' : '') + (c.wide ? ' wide' : ''), text: cell(c, p) }))),
      ),
    )
    tableCount.textContent = rows.length === people.length ? plural(people.length, 'person', 'people') : `${rows.length} of ${people.length} — the graph shows the same people`
  }

  // ---- render ------------------------------------------------------------------------------------------------------------------

  function render() {
    const center = current()
    const only = lens()
    const neighborhood = V.getNeighborhood(center, model, {
      includeBots: prefs.includeBots,
      onlyIntersections: prefs.onlyIntersections,
      collapseInactive: prefs.collapse && !state.expanded,
      maxSharedMembers: prefs.largeShared ? null : V.DEFAULTS.maxSharedMembers,
      chats: state.chats,
      hideNames: prefs.hideNames,
      only,
    })
    state.layoutMode = V.layoutModeFor(neighborhood, state.layoutMode)
    // A photo takes the place of the initials.
    if (!prefs.hideNames) for (const node of neighborhood.nodes) if (faces.has(node.id)) node.initials = ''
    canvas.update(neighborhood, state.layoutMode)

    const onGraph = state.tab === 'graph'
    title.textContent = onGraph ? V.describeCenter(center, model, prefs.hideNames) : 'People'
    document.title = `${prefs.hideNames ? 'Circle' : title.textContent} — tg-tool graph`
    backButton.disabled = onGraph && !(prefs.collapse && state.expanded) && state.trail.length < 2
    tabGraph.setAttribute('aria-pressed', String(onGraph))
    tabPeople.setAttribute('aria-pressed', String(!onGraph))
    hideSwitch.checked = prefs.hideNames
    canvasHost.style.visibility = onGraph ? 'visible' : 'hidden'
    hint.hidden = !onGraph
    tableHost.hidden = onGraph
    document.body.classList.toggle('table-mode', !onGraph) // the table is wide: it takes the panel's place

    const people = neighborhood.nodes.filter((n) => n.kind === 'user').length
    const hidden = prefs.collapse && !state.expanded ? neighborhood.meta.hiddenCount : 0
    hint.textContent = neighborhood.nodes.length === 0 ? 'Nothing to show with these switches.' : `${plural(people, 'person', 'people')} shown` + (only ? ` · lens: ${plural(activeFilters().length, 'filter', 'filters')} from the People table` : '') + (hidden ? ` · ${hidden} more behind «+ ${hidden}»` : '')

    renderCard(neighborhood)
    renderControls()
    if (!onGraph) renderRows()
    showClear()
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && e.target.tagName !== 'INPUT') back()
  })

  render()
  TG.page = { state, model, canvas, navigate, render }
})(window)
