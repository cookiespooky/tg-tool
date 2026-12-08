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
      return Object.assign({ hideNames: false, includeBots: false, onlyIntersections: false, collapse: false }, JSON.parse(root.localStorage.getItem(PREFS_KEY) || '{}'))
    } catch (e) {
      return { hideNames: false, includeBots: false, onlyIntersections: false, collapse: false }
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
      el('nav', { class: 'tabs' }, [tabGraph, tabPeople]),
      el('label', { class: 'switch', title: 'Replace every name and group title with a number — for showing the page to someone else' }, [hideSwitch, el('span', { text: 'Hide names' })]),
    ]),
    el('main', {}, [el('section', { class: 'stage' }, [canvasHost, hint, tableHost]), el('aside', { class: 'panel' }, [card, controls])]),
  )

  const canvas = TG.createCanvas(canvasHost, { onNodeClick })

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
      parts.push(list(prefs.hideNames ? [[`${plural(p.common.chats.length, 'group', 'groups')}`]] : p.common.chats.map((t) => [t]), 'None.'))
      parts.push(el('p', { class: 'muted', text: `As Telegram answered on ${day(p.common.asked_at)}.` }))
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
    parts.push(el('p', { class: 'muted', text: 'The page holds names, dates and counts — no message text.' }))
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
        el('li', {}, [line('dashed'), 'A link somebody assigned']),
      ]),
    )
    parts.push(el('p', { class: 'muted', text: 'Click a node to open it, drag to move it, scroll to zoom. Esc goes back.' }))
    controls.replaceChildren(...parts)
  }

  // ---- the table ------------------------------------------------------------------------------------------------------------

  const COLUMNS = [
    { key: 'name', label: 'Name', value: (p) => personName(p).toLocaleLowerCase(), show: (p) => personName(p) },
    { key: 'username', label: 'Username', value: (p) => (prefs.hideNames ? '' : (p.username || '').toLocaleLowerCase()), show: (p) => (prefs.hideNames || !p.username ? '—' : `@${p.username}`) },
    { key: 'direct', label: 'Direct chat', value: (p) => (p.dialog ? p.dialog.last || 1 : 0), show: (p) => (p.dialog ? day(p.dialog.last) : '—'), num: true },
    { key: 'groups', label: 'Groups', value: (p) => p.chats.length, show: (p) => String(p.chats.length), num: true },
    { key: 'messages', label: 'Messages', value: (p) => p.chats.reduce((s, r) => s + r.count, 0), show: (p) => String(p.chats.reduce((s, r) => s + r.count, 0)), num: true },
    { key: 'last', label: 'Last seen', value: lastSeen, show: (p) => day(lastSeen(p)), num: true },
    { key: 'links', label: 'Links', value: (p) => p.links.length, show: (p) => String(p.links.length), num: true },
  ]

  const filterInput = el('input', {
    class: 'filter',
    type: 'search',
    placeholder: 'Filter by name',
    'aria-label': 'Filter by name',
    oninput: (e) => {
      state.filter = e.target.value
      renderRows()
    },
  })
  const tableCount = el('span', { class: 'muted' })
  const tbody = el('tbody')
  const thead = el('thead')
  tableHost.append(el('div', { class: 'table-tools' }, [filterInput, tableCount]), el('div', { class: 'table-scroll' }, [el('table', {}, [thead, tbody])]))

  function renderRows() {
    const column = COLUMNS.find((c) => c.key === state.sort.key)
    const needle = state.filter.trim().toLocaleLowerCase()
    const people = shownPeople()
    const rows = people.filter((p) => !needle || personName(p).toLocaleLowerCase().includes(needle) || (!prefs.hideNames && (p.username || '').toLocaleLowerCase().includes(needle)))
    rows.sort((a, b) => {
      const x = column.value(a)
      const y = column.value(b)
      return (x < y ? -1 : x > y ? 1 : a.id - b.id) * state.sort.dir
    })
    thead.replaceChildren(
      el('tr', {}, COLUMNS.map((c) => {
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
      })),
    )
    tbody.replaceChildren(
      ...rows.map((p) =>
        el('tr', { tabindex: 0, onclick: () => navigate({ type: 'user', id: p.id }), onkeydown: (e) => e.key === 'Enter' && navigate({ type: 'user', id: p.id }) }, COLUMNS.map((c) => el('td', { class: c.num ? 'num' : '', text: c.show(p) }))),
      ),
    )
    tableCount.textContent = rows.length === people.length ? plural(people.length, 'person', 'people') : `${rows.length} of ${people.length}`
  }

  // ---- render ------------------------------------------------------------------------------------------------------------------

  function render() {
    const center = current()
    const neighborhood = V.getNeighborhood(center, model, {
      includeBots: prefs.includeBots,
      onlyIntersections: prefs.onlyIntersections,
      collapseInactive: prefs.collapse && !state.expanded,
      chats: state.chats,
      hideNames: prefs.hideNames,
    })
    state.layoutMode = V.layoutModeFor(neighborhood, state.layoutMode)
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

    const people = neighborhood.nodes.filter((n) => n.kind === 'user').length
    const hidden = prefs.collapse && !state.expanded ? neighborhood.meta.hiddenCount : 0
    hint.textContent = neighborhood.nodes.length === 0 ? 'Nothing to show with these switches.' : `${plural(people, 'person', 'people')} shown` + (hidden ? ` · ${hidden} more behind «+ ${hidden}»` : '')

    renderCard(neighborhood)
    renderControls()
    if (!onGraph) renderRows()
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && e.target.tagName !== 'INPUT') back()
  })

  render()
  TG.page = { state, model, canvas, navigate, render }
})(window)
