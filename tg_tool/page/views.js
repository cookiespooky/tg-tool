// What a view shows: pure functions from the collected data to a set of nodes and edges. No DOM, no canvas — they
// run under Node in the project's check.
//
// Two layers stay apart here as they do in the files: an edge of kind 'presence' or 'commonGroup' is what Telegram
// returned; an edge of kind 'assigned' is what the owner or their assistant decided.
(function (root) {
  'use strict'
  const TG = (root.TG = root.TG || {})

  // Ceiling for a view with collapsing switched off. A rendering-safety valve, not a judgement about how much is
  // worth showing: far past it the force simulation stops settling in reasonable time and the page reads as frozen.
  const UNCAPPED_MAX_NODES = 1000
  // Someone must have written in at least this many of the shown groups to count as an intersection.
  const MIN_INTERSECTION_BREADTH = 2
  // A shared group is drawn when at least this many of the shown people are in it.
  const MIN_SHARED_PEOPLE = 2

  const DEFAULTS = {
    maxNodes: 80,
    includeBots: false,
    // Home only: keep the people who join two or more of the shown groups and drop the rest. Turns the view from
    // "everyone" into "what connects to what". People with an assigned link stay either way.
    onlyIntersections: false,
    // When false nothing is collapsed into a "+ N" node.
    collapseInactive: true,
    // Home only: ids of the groups to show; null means every group.
    chats: null,
    hideNames: false,
    // Home only: a shared group with more members than this is a community, not a circle — everyone would be
    // joined through it. null shows them all.
    maxSharedMembers: 200,
    // A lens: a Set of person ids — only they are drawn, whatever the view. null draws everyone.
    only: null,
  }

  // --- the model: the page's data with its cross-references resolved ------------------------------------------

  function buildModel(data) {
    const people = new Map()
    const chats = new Map()
    const links = []
    const person = (id) => {
      let p = people.get(id)
      if (!p) {
        p = { id, name: '', username: null, bot: false, dialog: null, common: null, facts: null, profile: null, chats: [], links: [] }
        people.set(id, p)
      }
      return p
    }
    for (const p of data.people || []) {
      Object.assign(person(p.id), {
        name: p.name || '',
        username: p.username || null,
        bot: !!p.bot,
        dialog: p.dialog || null,
        common: p.common || null,
        facts: p.facts || null,
        profile: p.profile || null,
      })
    }
    for (const c of data.chats || []) {
      const chat = {
        id: c.id,
        title: c.title || '',
        messages: c.messages || 0,
        readFrom: c.read_from || null,
        complete: !!c.complete,
        readAt: c.read_at || null,
        listed: c.listed !== false,
        people: [],
      }
      for (const [pid, count, first, last] of c.people || []) {
        const row = { person: person(pid), chat, count, first, last }
        chat.people.push(row)
        row.person.chats.push(row)
      }
      chat.people.sort((a, b) => b.count - a.count)
      chats.set(chat.id, chat)
    }
    for (const l of data.links || []) {
      const link = { a: person(l.a), b: person(l.b), kind: l.kind, basis: l.basis || null, source: l.source || null, by: l.by || null, at: l.at || null }
      link.a.links.push(link)
      link.b.links.push(link)
      links.push(link)
    }
    for (const p of people.values()) p.chats.sort((a, b) => b.count - a.count)

    // Groups the owner shares with people, as Telegram listed them person by person. A group read by `collect` is
    // already a chat of the model and is not repeated here. This is membership, not «wrote there».
    const shared = new Map()
    for (const p of people.values()) {
      for (const c of (p.common && p.common.chats) || []) {
        if (c.id == null || chats.has(c.id)) continue
        let s = shared.get(c.id)
        if (!s) shared.set(c.id, (s = { id: c.id, title: c.title || '', members: c.members || null, kind: c.kind || null, people: [] }))
        s.people.push(p)
      }
    }
    const sharedAlias = new Map([...shared.keys()].sort((a, b) => a - b).map((id, i) => [id, i + 1]))

    // Stand-in names for "hide names": numbered in id order, so the same person keeps the same number while the
    // page is open and across rebuilds of it, and the number says nothing about how active they are.
    const personAlias = new Map([...people.keys()].sort((a, b) => a - b).map((id, i) => [id, i + 1]))
    const chatAlias = new Map([...chats.keys()].sort((a, b) => a - b).map((id, i) => [id, i + 1]))

    return {
      people,
      chats,
      links,
      chatList: [...chats.values()].sort((a, b) => b.people.length - a.people.length),
      personAlias,
      chatAlias,
      shared,
      sharedAlias,
      photos: data.photos || {},
      generated: data.generated || null,
      updated: data.updated || null,
    }
  }

  function personLabel(model, p, hide) {
    if (hide) return `Person ${model.personAlias.get(p.id)}`
    return p.name || (p.username ? `@${p.username}` : `id ${p.id}`)
  }

  function chatLabel(model, c, hide) {
    return hide ? `Group ${model.chatAlias.get(c.id)}` : c.title || `id ${c.id}`
  }

  function sharedLabel(model, s, hide) {
    return hide ? `Shared group ${model.sharedAlias.get(s.id)}` : s.title || `id ${s.id}`
  }

  function visible(p, o) {
    return (o.includeBots || !p.bot) && (!o.only || o.only.has(p.id))
  }

  // --- nodes and edges ---------------------------------------------------------------------------------------

  function userNode(model, p, weight, o, extra) {
    return Object.assign(
      {
        id: `user:${p.id}`,
        kind: 'user',
        label: personLabel(model, p, o.hideNames),
        // An alias is not a name, and its initials would be the same "P1" for a dozen people.
        initials: o.hideNames ? '' : undefined,
        weight,
        hasDialog: !!p.dialog,
        isBot: p.bot,
      },
      extra || {},
    )
  }

  function chatNode(model, c, weight, o, extra) {
    return Object.assign(
      { id: `chat:${c.id}`, kind: 'chat', label: chatLabel(model, c, o.hideNames), initials: o.hideNames ? '' : undefined, weight },
      extra || {},
    )
  }

  // Sorts by weight and sets the tail aside. With collapsing off the only limit is the safety ceiling.
  function split(candidates, o) {
    candidates.sort((a, b) => b.weight - a.weight)
    const limit = o.collapseInactive ? Math.max(o.maxNodes - 1, 1) : UNCAPPED_MAX_NODES
    return { kept: candidates.slice(0, limit), hidden: candidates.slice(limit) }
  }

  // One dashed edge per pair of shown people, whatever the number of links between them and whichever way they
  // point: two lines on top of each other read as one, and their captions would overprint.
  function assignedEdges(model, nodes) {
    const shown = new Set(nodes.filter((n) => n.kind === 'user').map((n) => n.id))
    const pairs = new Map()
    for (const l of model.links) {
      const a = `user:${l.a.id}`
      const b = `user:${l.b.id}`
      if (!shown.has(a) || !shown.has(b)) continue
      const key = l.a.id < l.b.id ? `${a}|${b}` : `${b}|${a}`
      const edge = pairs.get(key) || { source: a, target: b, kind: 'assigned', weight: 1, kinds: [] }
      if (!edge.kinds.includes(l.kind)) edge.kinds.push(l.kind)
      pairs.set(key, edge)
    }
    return [...pairs.values()].map((e) => Object.assign(e, { label: e.kinds.join(' · ') }))
  }

  function moreNode(id, label, action) {
    return { id, kind: 'more', label, weight: 0, initials: '', action }
  }

  // --- the views ---------------------------------------------------------------------------------------------

  // People the owner talks to directly, most recent in the middle. Nothing joins them but assigned links: a direct
  // chat is a fact about the owner and each person, and the owner is not a node.
  function buildDirect(model, o) {
    const candidates = []
    for (const p of model.people.values()) {
      if (p.dialog && visible(p, o)) candidates.push(userNode(model, p, p.dialog.last || 0, o))
    }
    const { kept, hidden } = split(candidates, o)
    const nodes = [...kept]
    if (hidden.length > 0 && o.collapseInactive) nodes.push(moreNode('more:direct', `+ ${hidden.length} less recent`, 'expand'))
    return {
      center: 'direct',
      layout: 'spiral',
      nodes,
      edges: assignedEdges(model, nodes),
      meta: { hiddenCount: hidden.length, total: candidates.length },
    }
  }

  // The start: the named groups as anchors and the people who wrote in them, each resting between the groups they
  // join. People with an assigned link are here whether or not a group shows them. Everyone known only from a
  // direct chat stands around them joined to nothing — or, when the view collapses, is one node.
  function buildHome(model, o) {
    const selected = model.chatList.filter((c) => !o.chats || o.chats.has(c.id))
    const seen = new Map()
    for (const c of selected) {
      for (const row of c.people) {
        if (!visible(row.person, o)) continue
        const s = seen.get(row.person) || { anchors: [], count: 0 }
        s.anchors.push(`chat:${c.id}`)
        s.count += row.count
        seen.set(row.person, s)
      }
    }

    const candidates = []
    const placed = new Set()
    for (const [p, s] of seen) {
      placed.add(p)
      if (o.onlyIntersections && s.anchors.length < MIN_INTERSECTION_BREADTH && p.links.length === 0) continue
      // How many of the shown groups a person joins first, activity second.
      candidates.push(userNode(model, p, s.anchors.length * 1000000 + s.count, o, { breadth: s.anchors.length, anchors: s.anchors }))
    }
    for (const p of model.people.values()) {
      if (placed.has(p) || p.links.length === 0 || !visible(p, o)) continue
      placed.add(p)
      candidates.push(userNode(model, p, p.links.length, o, { anchors: [] }))
    }
    const directOnly = [...model.people.values()].filter((p) => p.dialog && !placed.has(p) && visible(p, o))

    // Nothing but direct chats collected yet: the collapsed node would be the whole screen, so open it.
    if (selected.length === 0 && candidates.length === 0) return buildDirect(model, o)

    // Below every group member in the size ranking, the most recent conversation first.
    if (!o.collapseInactive) for (const p of directOnly) candidates.push(userNode(model, p, (p.dialog.last || 0) / 1e6, o, { anchors: [] }))

    const { kept, hidden } = split(candidates, o)
    // A single group has nothing to be compared with: it is drawn as its own view, people around it.
    const single = selected.length === 1
    const nodes = [...selected.map((c) => chatNode(model, c, Infinity, o, { anchor: true })), ...kept]
    const edges = []
    for (const node of kept) for (const anchor of node.anchors) edges.push({ source: anchor, target: node.id, kind: 'presence', weight: node.weight })
    // A shared group becomes a node once two of the people on the view are in it: one person's group joins nobody.
    const shown = new Set(kept.map((n) => n.id))
    for (const s of model.shared.values()) {
      const inside = s.people.filter((p) => shown.has(`user:${p.id}`))
      if (inside.length < MIN_SHARED_PEOPLE) continue
      if (o.maxSharedMembers && s.members > o.maxSharedMembers) continue
      const id = `shared:${s.id}`
      nodes.push({ id, kind: 'chat', shared: true, anchor: true, inert: true, weight: Infinity, initials: o.hideNames ? '' : undefined, label: sharedLabel(model, s, o.hideNames) })
      for (const p of inside) edges.push({ source: id, target: `user:${p.id}`, kind: 'commonGroup', weight: 0 })
    }
    edges.push(...assignedEdges(model, nodes))
    if (hidden.length > 0 && o.collapseInactive) nodes.push(moreNode('more:home', `+ ${hidden.length} less active`, 'expand'))
    if (directOnly.length > 0 && o.collapseInactive) nodes.push(moreNode('group:direct', `${directOnly.length} from direct chats only`, 'direct'))

    return {
      center: single ? `chat:${selected[0].id}` : 'home',
      layout: single ? 'radial' : 'comparison',
      nodes,
      edges,
      meta: { hiddenCount: hidden.length, total: candidates.length, directOnly: directOnly.length },
    }
  }

  // One group and everyone who wrote in it.
  function buildChat(model, chat, o) {
    const centerId = `chat:${chat.id}`
    const candidates = chat.people.filter((row) => visible(row.person, o)).map((row) => userNode(model, row.person, row.count, o))
    const { kept, hidden } = split(candidates, o)
    const nodes = [chatNode(model, chat, Infinity, o), ...kept]
    const edges = kept.map((n) => ({ source: centerId, target: n.id, kind: 'presence', weight: n.weight }))
    edges.push(...assignedEdges(model, nodes))
    if (hidden.length > 0 && o.collapseInactive) {
      nodes.push(moreNode(`more:${centerId}`, `+ ${hidden.length} less active`, 'expand'))
      edges.push({ source: centerId, target: `more:${centerId}`, kind: 'presence', weight: 0 })
    }
    return { center: centerId, layout: 'radial', nodes, edges, meta: { hiddenCount: hidden.length, total: candidates.length } }
  }

  // One person: the groups they wrote in, the groups Telegram said are shared with them, and the people an
  // assigned link joins them to.
  function buildUser(model, p, o) {
    const centerId = `user:${p.id}`
    const nodes = [userNode(model, p, Infinity, o)]
    const edges = []
    const titles = new Set()
    for (const row of p.chats) {
      titles.add(row.chat.title)
      nodes.push(chatNode(model, row.chat, row.count, o))
      edges.push({ source: `chat:${row.chat.id}`, target: centerId, kind: 'presence', weight: row.count })
    }
    // A shared group that is not one of the named ones: the page knows its title and nothing else, so the node
    // leads nowhere.
    const extra = ((p.common && p.common.chats) || []).filter((c) => !titles.has(c.title))
    extra.forEach((c, i) => {
      const id = `common:${p.id}:${i}`
      nodes.push({ id, kind: 'chat', shared: true, label: o.hideNames ? `Shared group ${i + 1}` : c.title, initials: o.hideNames ? '' : undefined, weight: 0, inert: true })
      edges.push({ source: id, target: centerId, kind: 'commonGroup', weight: 0 })
    })
    const others = new Set()
    for (const l of p.links) {
      const other = l.a === p ? l.b : l.a
      if (others.has(other)) continue
      others.add(other)
      nodes.push(userNode(model, other, 1, o))
    }
    edges.push(...assignedEdges(model, nodes))
    return { center: centerId, layout: 'radial', nodes, edges, meta: { hiddenCount: 0, total: nodes.length - 1 } }
  }

  function getNeighborhood(center, model, options) {
    const o = Object.assign({}, DEFAULTS, options || {})
    if (center.type === 'chat' && model.chats.has(center.id)) return buildChat(model, model.chats.get(center.id), o)
    if (center.type === 'user' && model.people.has(center.id)) return buildUser(model, model.people.get(center.id), o)
    if (center.type === 'direct') return buildDirect(model, o)
    return buildHome(model, o)
  }

  function describeCenter(center, model, hide) {
    if (center.type === 'chat' && model.chats.has(center.id)) return chatLabel(model, model.chats.get(center.id), hide)
    if (center.type === 'user' && model.people.has(center.id)) return personLabel(model, model.people.get(center.id), hide)
    if (center.type === 'direct') return 'Direct chats'
    return 'Circle'
  }

  // --- which layout a view is drawn with ------------------------------------------------------------------------

  // Entering the link-driven layout asks for more evidence than staying in it, so a view near the line does not
  // flip every time one edge appears.
  const CLUSTER_ENTER = 0.25
  const CLUSTER_LEAVE = 0.15

  // 'anchored' holds every node at its place in the view's own scheme; 'clustered' lets the edges pull connected
  // nodes together instead. Chosen from the view's shape: a link force can only rearrange a graph through nodes
  // that join two or more things. A node with one edge is pulled to its single neighbour — a pair, not a
  // structure — and a node with none is left to the anchors. So the share of bridging nodes decides: a group and
  // its writers scores near zero and stays anchored, people spanning several groups cluster.
  function layoutModeFor(neighborhood, previous) {
    if (neighborhood.nodes.length === 0) return previous
    const degree = new Map()
    for (const edge of neighborhood.edges) {
      degree.set(edge.source, (degree.get(edge.source) || 0) + 1)
      degree.set(edge.target, (degree.get(edge.target) || 0) + 1)
    }
    let bridging = 0
    for (const node of neighborhood.nodes) if ((degree.get(node.id) || 0) >= 2) bridging++
    const share = bridging / neighborhood.nodes.length
    return share >= (previous === 'clustered' ? CLUSTER_LEAVE : CLUSTER_ENTER) ? 'clustered' : 'anchored'
  }

  TG.views = { DEFAULTS, buildModel, getNeighborhood, describeCenter, layoutModeFor, personLabel, chatLabel }
})(typeof window !== 'undefined' ? window : globalThis)
