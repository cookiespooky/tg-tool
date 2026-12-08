// The graph canvas: one persistent Graphology + Sigma pair with a d3-force simulation under it. A view is diffed
// into it, never rebuilt — that is what lets a node that survives a navigation keep its place.
//
// TG.createCanvas(container, { onNodeClick, imageFor }) → { update(neighborhood, layoutMode), destroy() }
//
// Carried over from the author's desktop graph client (a React component there, a plain function here), with what
// only a live client needs — photos, unread marks, multi-selection — left behind.
(function (root) {
  'use strict'
  const TG = (root.TG = root.TG || {})
  const theme = TG.theme
  const COLORS = theme.graph
  const settings = TG.graphSettings

  // How far outside the layout the camera's fixed bounding box extends, as a multiple of the world scale. Locking
  // the box (rather than letting Sigma auto-fit) is what keeps the camera still while physics moves nodes inside it.
  const WORLD_EXTENT_FACTOR = 2.5

  // Animations are quantised to this many steps, and Sigma is asked to repaint only when the quantised value
  // changes. A refresh re-adds every node and edge to its indices; painting more often than the colour actually
  // changes would be pure waste, and the fade has only this many distinct colours in it either way.
  const FADE_STEPS = 8

  // The simulation's heat at which a changed view is framed: once when it has mostly settled, so the reader is not
  // left looking at half of it, and once more when it has stopped spreading.
  const FIT_AT_ALPHA = [0.08, 0.012, 0.002]

  // ---- node size: rank, not raw weight -----------------------------------------------------------------------

  const MORE_NODE_SIZE = 12

  // Sizes come from a node's rank among the distinct weights present in the view, not from normalising the weight
  // against its minimum and maximum. A weight can be a timestamp (direct chats), a message count (a group) or a
  // composite (home): on timestamps a linear scale collapses to "everything recent is maximum size". Ranking
  // spreads the range over whatever values actually occur.
  function buildSizeScale(nodes) {
    // Zero is excluded: it means "nothing known", not "the least of what is here".
    const ranked = [...new Set(nodes.filter((n) => Number.isFinite(n.weight) && n.weight > 0).map((n) => n.weight))].sort((a, b) => a - b)
    const rank = new Map(ranked.map((weight, i) => [weight, ranked.length > 1 ? i / (ranked.length - 1) : 1]))
    return (node) => {
      if (node.kind === 'more') return MORE_NODE_SIZE
      // Centers and anchors carry weight Infinity. Catching it here is load-bearing for the physics: size feeds
      // the collision radius, and an infinite radius sends the node to infinity on the first tick.
      if (!Number.isFinite(node.weight)) return settings.centerNodeSize
      return settings.baseNodeSize + (rank.get(node.weight) || 0) * settings.nodeSizeSpread
    }
  }

  // ---- initials and the ink they are drawn in -----------------------------------------------------------------

  // Grapheme-aware rather than label[0]: emoji and combining marks in names are the normal case, and indexing
  // into the string would hand back half a character.
  const segmenter = typeof Intl !== 'undefined' && Intl.Segmenter ? new Intl.Segmenter(undefined, { granularity: 'grapheme' }) : null
  const STANDS_ALONE = /\p{Extended_Pictographic}|\p{Regional_Indicator}/u
  // Letters, digits and emoji can stand as an initial; brackets and quotes cannot.
  const USABLE = /[\p{L}\p{N}]|\p{Extended_Pictographic}|\p{Regional_Indicator}/u

  function firstUsableGrapheme(word) {
    const parts = segmenter ? Array.from(segmenter.segment(word), (s) => s.segment) : Array.from(word)
    for (const part of parts) if (USABLE.test(part)) return part
    return ''
  }

  // Up to two characters standing for a label, or '' when nothing meaningful can be derived.
  function initialsFor(label) {
    const trimmed = (label || '').trim()
    if (!trimmed) return ''
    // "id 12345" and a bare number are not a name; two digits of an internal id identify nothing.
    if (/^(id\s*)?\d+$/.test(trimmed)) return ''
    const marks = trimmed.split(/\s+/).map(firstUsableGrapheme).filter(Boolean)
    if (marks.length === 0) return ''
    // An emoji or flag is already a mark of its own; pairing it with a letter reads as two unrelated glyphs.
    if (STANDS_ALONE.test(marks[0])) return marks[0]
    if (!marks[1] || STANDS_ALONE.test(marks[1])) return marks[0].toLocaleUpperCase()
    return (marks[0] + marks[1]).toLocaleUpperCase()
  }

  function luminance(hex) {
    const value = Number.parseInt(hex.slice(1), 16)
    const channel = (shift) => {
      const s = ((value >> shift) & 0xff) / 255
      return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
    }
    return 0.2126 * channel(16) + 0.7152 * channel(8) + 0.0722 * channel(0)
  }

  function contrastRatio(a, b) {
    const la = luminance(a)
    const lb = luminance(b)
    return la > lb ? (la + 0.05) / (lb + 0.05) : (lb + 0.05) / (la + 0.05)
  }

  const inkCache = new Map()

  // Whichever of the two inks is more legible on a fill. Both are measured rather than thresholding luminance: a
  // threshold is a guess at where the crossover sits, and a wrong guess puts light ink on a mid-tone.
  function pickInk(background) {
    const cached = inkCache.get(background)
    if (cached !== undefined) return cached
    const ink = contrastRatio(background, COLORS.inkDark) >= contrastRatio(background, COLORS.inkLight) ? COLORS.inkDark : COLORS.inkLight
    inkCache.set(background, ink)
    return ink
  }

  // ---- colour mixing -------------------------------------------------------------------------------------------

  // Cached by (from, to, step): about ten colours times eight steps, so after warm-up a fade allocates no strings.
  const colorMixCache = new Map()

  function mixColor(from, to, step) {
    if (step <= 0) return from
    if (step >= FADE_STEPS) return to
    const key = `${from}|${to}|${step}`
    const cached = colorMixCache.get(key)
    if (cached !== undefined) return cached
    const t = step / FADE_STEPS
    const a = Number.parseInt(from.slice(1), 16)
    const b = Number.parseInt(to.slice(1), 16)
    const mix = (shift) => {
      const from8 = (a >> shift) & 0xff
      const to8 = (b >> shift) & 0xff
      return Math.round(from8 + (to8 - from8) * t)
    }
    const result = `#${((1 << 24) | (mix(16) << 16) | (mix(8) << 8) | mix(0)).toString(16).slice(1)}`
    colorMixCache.set(key, result)
    return result
  }

  // Moves current toward target by amount, without overshooting.
  function approach(current, target, amount) {
    if (current < target) return Math.min(target, current + amount)
    return Math.max(target, current - amount)
  }

  function colorFor(node) {
    if (node.kind === 'more') return COLORS.more
    if (node.kind === 'chat') return COLORS.chat
    return node.hasDialog === false ? COLORS.discovered : COLORS.user
  }

  // ---- drawing a node's caption and initials -------------------------------------------------------------------

  // Sigma's built-in label draws to the right of the node; on a crowded graph that reads as attached to whichever
  // neighbour happens to sit there. Centred underneath reads as belonging to the node above it. The same pass
  // draws the initials inside the node: Sigma renders nodes in WebGL, but labels are a canvas pass on top.
  //
  // Three kinds of quiet. A receding node (mid-transition) draws nothing at all: marks on something in transition
  // read as debris. A dimmed node loses its caption and its initials — text at 30% is unreadable rather than
  // quiet. A node that is simply nameless keeps whatever it has.
  function drawNodeLabelBelow(context, data, sigmaSettings) {
    if (data.receding) return
    context.textAlign = 'center'
    if (data.label && !data.dimmed) {
      context.fillStyle = COLORS.label
      context.font = `${sigmaSettings.labelWeight} ${sigmaSettings.labelSize}px ${sigmaSettings.labelFont}`
      context.fillText(data.label, data.x, data.y + data.size + sigmaSettings.labelSize)
    }
    // data.size is the rendered radius, so the threshold is in on-screen pixels: zooming in brings initials out on
    // nodes that were too small for them.
    if (data.size >= settings.initialsMinSize && data.initials && !data.dimmed) {
      const fontSize = Math.round(data.size * (data.initials.length > 1 ? 0.85 : 1.1))
      context.font = `600 ${fontSize}px ${sigmaSettings.labelFont}`
      context.fillStyle = pickInk(data.color)
      context.textBaseline = 'middle'
      context.fillText(data.initials, data.x, data.y)
      context.textBaseline = 'alphabetic' // Sigma's other passes assume the default.
    }
    context.textAlign = 'start'
  }

  // A hover node program that renders nothing. Sigma draws the hovered node twice: once through the label pass
  // (where the initials are painted) and again as a plain disc on a layer above it — which would paint a flat
  // circle over the one node being pointed at to be looked at.
  class NoHoverNodeProgram {
    constructor() {
      this.drawLabel = undefined
      this.drawHover = undefined
    }
    kill() {}
    reallocate() {}
    process() {}
    render() {}
  }

  // ---- where a node rests ---------------------------------------------------------------------------------------

  // The collapsed tails belong to no ring and stand for a count, not for anyone: they rest in a corner of the view,
  // clear of the people, rather than competing for a real place.
  function miscAnchor(index) {
    return { x: (-1.4 + index * 0.6) * settings.layoutScale, y: 1.3 * settings.layoutScale }
  }

  const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5))
  // Layout area given to each node that nothing joins, in the ring around a comparison.
  const LOOSE_NODE_AREA = 14000

  // The target that the anchoring forces pull each node toward. Recomputed from the view on every update and never
  // stored: an anchor is a moving target, not something a node owns.
  function computeAnchors(neighborhood) {
    const scale = settings.layoutScale
    const anchors = new Map()
    const regular = neighborhood.nodes.filter((n) => n.kind !== 'more')

    if (neighborhood.layout === 'comparison') {
      const anchorNodes = regular.filter((n) => n.anchor)
      anchorNodes.forEach((node, i) => {
        const angle = (i * 2 * Math.PI) / Math.max(anchorNodes.length, 1) - Math.PI / 2
        // A few groups stand close; many need a ring wide enough for the people between them.
        const ring = scale * Math.max(0.4, 0.09 * anchorNodes.length)
        anchors.set(node.id, { x: ring * Math.cos(angle), y: ring * Math.sin(angle) })
      })
      // Each person rests at the centroid of the groups they actually wrote in — so the resting place itself says
      // which combination of groups a person joins. Someone in none of them (here through an assigned link only)
      // rests in the middle.
      const connected = new Map()
      for (const edge of neighborhood.edges) {
        if (edge.kind !== 'presence' && edge.kind !== 'commonGroup') continue
        const list = connected.get(edge.target) || []
        list.push(edge.source)
        connected.set(edge.target, list)
      }
      // Joined to nothing at all: a ring of its own around the groups, the heaviest nearest, at an even density —
      // in the middle they would bury the people the view is about.
      const joined = new Set()
      for (const edge of neighborhood.edges) joined.add(edge.source).add(edge.target)
      const loose = regular.filter((n) => !n.anchor && !joined.has(n.id)).sort((a, b) => b.weight - a.weight)
      loose.forEach((node, i) => {
        const r = Math.sqrt((1.6 * scale) ** 2 + (i * LOOSE_NODE_AREA) / Math.PI)
        anchors.set(node.id, { x: r * Math.cos(i * GOLDEN_ANGLE), y: r * Math.sin(i * GOLDEN_ANGLE) })
      })
      for (const node of regular) {
        if (node.anchor || anchors.has(node.id)) continue
        const points = (connected.get(node.id) || []).map((id) => anchors.get(id)).filter(Boolean)
        if (points.length === 0) anchors.set(node.id, { x: 0, y: 0 })
        else anchors.set(node.id, { x: points.reduce((s, p) => s + p.x, 0) / points.length, y: points.reduce((s, p) => s + p.y, 0) / points.length })
      }
    } else if (neighborhood.layout === 'spiral') {
      // No centre and nothing to sort into sectors: a sunflower spiral, heaviest in the middle. Spacing shrinks
      // with the count so a large view still lands inside the camera's box.
      const ordered = [...regular].sort((a, b) => b.weight - a.weight)
      const step = Math.min(0.22, 2 / Math.sqrt(Math.max(ordered.length, 1))) * scale
      ordered.forEach((node, i) => {
        const r = step * Math.sqrt(i + 0.5)
        anchors.set(node.id, { x: r * Math.cos(i * GOLDEN_ANGLE), y: r * Math.sin(i * GOLDEN_ANGLE) })
      })
    } else {
      // One centre: everything else evenly around it.
      const others = regular.filter((n) => n.id !== neighborhood.center)
      anchors.set(neighborhood.center, { x: 0, y: 0 })
      others.forEach((node, i) => {
        const angle = (i * 2 * Math.PI) / Math.max(others.length, 1) - Math.PI / 2
        anchors.set(node.id, { x: scale * Math.cos(angle), y: scale * Math.sin(angle) })
      })
    }

    neighborhood.nodes.filter((n) => n.kind === 'more').forEach((node, i) => anchors.set(node.id, miscAnchor(i)))
    return anchors
  }

  // ---- the canvas ------------------------------------------------------------------------------------------------

  TG.createCanvas = function createCanvas(container, callbacks) {
    const Graph = root.graphology
    const Sigma = root.Sigma
    const d3 = root.d3

    const graph = new Graph()
    // Positions of nodes not on screen now, so a node that comes back a few navigations later comes back where it
    // was. For this page's lifetime only.
    const layoutMemory = new Map()
    // Live simulation state of the nodes on screen: update() owns membership, the simulation owns x/y/vx/vy.
    const simNodes = new Map()
    let anchors = new Map()
    let simLinks = []
    let linkedIds = new Set()
    let layoutMode = 'anchored'
    let assigned = []
    let nodesById = new Map()

    // Hover highlight: the hovered node and its direct neighbours stay lit, everything else dims. "Which node the
    // dim is computed against" is separate from "is the dim on": when the pointer leaves, the fade still needs to
    // know whose neighbours were lit, or the dim would snap off instead of fading out.
    let hoverNode = null
    let hoverActive = false
    let hoverNeighbors = new Set()
    let hoverFade = 0 // 0 = nothing dimmed, 1 = fully dimmed

    let raf = null
    let lastFrame = 0
    // Per-node visibility, 0..1. Absent means fully visible, so the common path is one failed lookup.
    const nodeFade = new Map()
    const nodeFadeTarget = new Map()
    // Nodes kept in the graph only so they can be seen leaving. They are out of the simulation already, so they
    // hold still while they shrink.
    const leaving = new Set()
    let painted = { hover: 0, fadeSum: 0, hoverNode: null }
    let fitsLeft = 0

    // Drag: which node is pinned to the pointer, and a short window of recent positions for a throw velocity on
    // release. didDrag tells a drag from a click — Sigma's own tolerance is off once its default is prevented.
    let draggedId = null
    let dragMoves = []
    let didDrag = false

    const sigma = new Sigma(graph, container, {
      renderLabels: true,
      zoomingRatio: settings.zoomStep,
      // A node's size is a length in the layout's own space, like the distance between two nodes: zooming out
      // shrinks both by the same factor, so a wide view stays a field of separate dots instead of closing into a
      // lump. Sigma's default (sizes in screen pixels, softened by a square root) keeps nodes large as the space
      // between them shrinks. The same number feeds the collision radius, so what the physics keeps apart is what
      // is drawn.
      itemSizesReference: 'positions',
      zoomToSizeRatioFunction: (ratio) => ratio,
      // Small nodes of a wide view keep their captions until they are dots; Sigma's label grid thins them out.
      labelRenderedSizeThreshold: settings.labelMinNodeSize,
      labelColor: { color: COLORS.label },
      labelSize: settings.labelSize,
      labelFont: theme.font,
      // Every node carries its caption underneath, so Sigma's floating hover box would only repeat it — offset, on
      // top of neighbours, and fighting the dimming that hover is for.
      defaultDrawNodeHover: () => {},
      nodeHoverProgramClasses: { circle: NoHoverNodeProgram },
      defaultDrawNodeLabel: drawNodeLabelBelow,
      // Reducers run per render and leave the graph data untouched, which keeps the hover highlight from fighting
      // update(): that owns the real colour and label. Sigma hands a fresh copy of the attributes on every call,
      // so writing to it is safe.
      nodeReducer: (node, data) => {
        const fade = nodeFade.get(node)
        if (fade !== undefined) {
          data.size = data.size * fade
          data.label = '' // keeps a node in transition out of Sigma's label grid
          data.receding = true
        }
        // Sigma drops captions below a size threshold, so zooming out takes away the one thing that identifies a
        // node — exactly when hovering is how one asks "what is this?". Forced for the hovered node and the
        // neighbours it lights up, and for nothing else.
        if (hoverNode && (node === hoverNode || hoverNeighbors.has(node))) data.forceLabel = true
        if (hoverFade > 0 && hoverNode && node !== hoverNode && !hoverNeighbors.has(node)) {
          data.color = mixColor(data.color, COLORS.dimmed, Math.round(hoverFade * FADE_STEPS))
          data.dimmed = hoverFade
        }
        return data
      },
      edgeReducer: (edge, data) => {
        if (hoverFade === 0 || !hoverNode) return data
        const step = Math.round(hoverFade * FADE_STEPS)
        if (graph.hasExtremity(edge, hoverNode)) {
          data.color = mixColor(data.color, COLORS.edgeHighlight, step)
          data.size = 1 + hoverFade
        } else {
          data.color = mixColor(data.color, COLORS.dimmed, step)
        }
        return data
      },
    })

    // ---- assigned links: a dashed layer under Sigma's own --------------------------------------------------------

    // Sigma's edges are solid WebGL lines. An assigned link has to look like a different kind of statement, so it
    // is drawn here, on a plain canvas placed under Sigma's transparent layers and repainted after each of its
    // renders. In the graph the same edges exist hidden — that is what makes hover light up a linked person and a
    // drag pull them along.
    const overlay = document.createElement('canvas')
    overlay.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;pointer-events:none'
    container.insertBefore(overlay, container.firstChild)
    const overlayContext = overlay.getContext('2d')

    function drawAssigned() {
      const ratio = root.devicePixelRatio || 1
      const width = container.clientWidth
      const height = container.clientHeight
      if (overlay.width !== Math.round(width * ratio) || overlay.height !== Math.round(height * ratio)) {
        overlay.width = Math.round(width * ratio)
        overlay.height = Math.round(height * ratio)
      }
      const ctx = overlayContext
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
      ctx.clearRect(0, 0, width, height)
      if (assigned.length === 0) return
      const step = Math.round(hoverFade * FADE_STEPS)
      const captions = []
      ctx.lineWidth = 1.5
      ctx.setLineDash([5, 4])
      for (const edge of assigned) {
        if (!graph.hasNode(edge.source) || !graph.hasNode(edge.target)) continue
        if (nodeFade.has(edge.source) || nodeFade.has(edge.target)) continue // an end is still arriving or leaving
        const a = sigma.graphToViewport(graph.getNodeAttributes(edge.source))
        const b = sigma.graphToViewport(graph.getNodeAttributes(edge.target))
        const lit = hoverNode && (edge.source === hoverNode || edge.target === hoverNode)
        ctx.strokeStyle = hoverNode && step > 0 ? mixColor(COLORS.assigned, lit ? COLORS.edgeHighlight : COLORS.dimmed, step) : COLORS.assigned
        ctx.beginPath()
        ctx.moveTo(a.x, a.y)
        ctx.lineTo(b.x, b.y)
        ctx.stroke()
        if (lit && hoverActive && edge.label) captions.push({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, text: edge.label })
      }
      ctx.setLineDash([])
      // What kind of link it is, said at the middle of the line and only for the node being pointed at.
      if (captions.length > 0) {
        ctx.font = `500 11px ${theme.font}`
        ctx.textAlign = 'center'
        ctx.textBaseline = 'middle'
        ctx.lineJoin = 'round'
        for (const c of captions) {
          ctx.lineWidth = 4
          ctx.strokeStyle = COLORS.ground
          ctx.strokeText(c.text, c.x, c.y)
          ctx.fillStyle = COLORS.assigned
          ctx.fillText(c.text, c.x, c.y)
        }
      }
    }
    sigma.on('afterRender', drawAssigned)

    // ---- faces: profile photos over the nodes ---------------------------------------------------------------------

    // Sigma paints a node as a flat disc in WebGL. A photo is drawn here instead, on a plain canvas between
    // Sigma's node layer and its label layer, clipped to the same circle and repainted after each render — no
    // texture atlas and no extra library. The disc underneath stays: it is what the pointer hits, and what shows
    // until the picture has decoded.
    const faces = document.createElement('canvas')
    faces.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;pointer-events:none'
    container.insertBefore(faces, sigma.getCanvases().labels)
    const facesContext = faces.getContext('2d')

    function drawFaces() {
      const ratio = root.devicePixelRatio || 1
      const width = container.clientWidth
      const height = container.clientHeight
      if (faces.width !== Math.round(width * ratio) || faces.height !== Math.round(height * ratio)) {
        faces.width = Math.round(width * ratio)
        faces.height = Math.round(height * ratio)
      }
      const ctx = facesContext
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
      ctx.clearRect(0, 0, width, height)
      if (!callbacks.imageFor) return
      graph.forEachNode((id, attrs) => {
        const image = callbacks.imageFor(id)
        if (!image) return
        const fade = nodeFade.get(id)
        const radius = sigma.scaleSize(attrs.size * (fade === undefined ? 1 : fade))
        if (radius < 2.5) return // a dot: the colour says as much as four pixels of a face
        const p = sigma.graphToViewport(attrs)
        if (p.x < -radius || p.y < -radius || p.x > width + radius || p.y > height + radius) return
        const dimmed = hoverFade > 0 && hoverNode && id !== hoverNode && !hoverNeighbors.has(id)
        ctx.globalAlpha = dimmed ? 1 - 0.8 * hoverFade : 1
        ctx.save()
        ctx.beginPath()
        ctx.arc(p.x, p.y, radius, 0, 2 * Math.PI)
        ctx.clip()
        ctx.drawImage(image, p.x - radius, p.y - radius, radius * 2, radius * 2)
        ctx.restore()
      })
      ctx.globalAlpha = 1
    }
    sigma.on('afterRender', drawFaces)

    // ---- animation: one driver for every fade ----------------------------------------------------------------------

    // One loop, not one per animation: two would each ask Sigma to repaint and race on the same reducers. It
    // advances whatever is live, repaints only when a quantised value changed, and stops itself when nothing is
    // moving — a settled, un-hovered graph does no work at all.
    function tickAnimations() {
      const now = performance.now()
      const dt = Math.min(now - lastFrame, 100) // a backgrounded tab must not jump every animation to its end
      lastFrame = now
      let running = false

      const hoverTarget = hoverActive ? 1 : 0
      if (hoverFade !== hoverTarget) {
        hoverFade = approach(hoverFade, hoverTarget, settings.hoverFadeMs > 0 ? dt / settings.hoverFadeMs : 1)
        if (hoverFade !== hoverTarget) running = true
        else if (hoverTarget === 0) {
          hoverNode = null
          hoverNeighbors = new Set()
        }
      }

      for (const [id, target] of nodeFadeTarget) {
        const next = approach(nodeFade.get(id) || 0, target, settings.nodeFadeMs > 0 ? dt / settings.nodeFadeMs : 1)
        nodeFade.set(id, next)
        if (next !== target) {
          running = true
          continue
        }
        nodeFadeTarget.delete(id)
        nodeFade.delete(id) // fully visible is the absent state
        if (target === 0) {
          leaving.delete(id) // finished leaving: now it can actually go
          if (graph.hasNode(id)) graph.dropNode(id)
        }
      }

      // The fade signature is position-weighted rather than a plain sum, so one node fading in cannot cancel
      // another fading out and skip a frame. hoverNode is part of it because moving straight from one node to an
      // adjacent one changes which nodes are lit without changing the amount.
      let fadeSum = 0
      let i = 1
      for (const value of nodeFade.values()) {
        fadeSum += Math.round(value * FADE_STEPS) * i
        i++
      }
      const hoverStep = Math.round(hoverFade * FADE_STEPS)
      if (hoverStep !== painted.hover || fadeSum !== painted.fadeSum || hoverNode !== painted.hoverNode) {
        painted = { hover: hoverStep, fadeSum, hoverNode }
        sigma.refresh({ skipIndexation: true })
      }
      raf = running ? requestAnimationFrame(tickAnimations) : null
    }

    function startAnimation() {
      if (raf !== null) return
      lastFrame = performance.now()
      raf = requestAnimationFrame(tickAnimations)
    }

    // ---- physics ------------------------------------------------------------------------------------------------------

    // Physics moves every node on every tick, which would make Sigma's auto-fit box — and so the camera — shift
    // each frame. A fixed window around the world scale keeps the camera still while nodes move inside it.
    const worldExtent = settings.layoutScale * WORLD_EXTENT_FACTOR
    sigma.setCustomBBox({ x: [-worldExtent, worldExtent], y: [-worldExtent, worldExtent] })

    const charge = d3.forceManyBody()
    const collide = d3.forceCollide()
    const forceX = d3.forceX((d) => (anchors.get(d.id) || { x: 0 }).x)
    const forceY = d3.forceY((d) => (anchors.get(d.id) || { y: 0 }).y)

    // Runs continuously, cooling by itself; update() reheats it on a structural change. Every tick pushes the live
    // x/y into the graph, and Sigma re-renders off those attribute changes.
    const simulation = d3
      .forceSimulation([])
      .force('charge', charge)
      .force('collide', collide)
      .force('x', forceX)
      .force('y', forceY)
      .on('tick', () => {
        for (const simNode of simNodes.values()) {
          if (graph.hasNode(simNode.id)) graph.mergeNodeAttributes(simNode.id, { x: simNode.x, y: simNode.y })
        }
        if (fitsLeft > 0 && simulation.alpha() < FIT_AT_ALPHA[FIT_AT_ALPHA.length - fitsLeft]) {
          fitsLeft--
          fit()
        }
      })

    // Frames the view once it has mostly settled after a change of membership. The camera's box is fixed, and a
    // link-driven layout decides its own extent: without this a large view ends with half of itself off screen and
    // a small one sits lost in the middle. Only after a change of membership, so it never fights a zoom the reader chose afterwards.
    function fit() {
      const width = container.clientWidth
      const height = container.clientHeight
      if (!width || !height || simNodes.size === 0) return
      let minX = Infinity
      let maxX = -Infinity
      let minY = Infinity
      let maxY = -Infinity
      for (const node of simNodes.values()) {
        const p = sigma.graphToViewport({ x: node.x, y: node.y })
        // Room for the caption: it hangs under the node and is wider than it.
        minX = Math.min(minX, p.x - 60)
        maxX = Math.max(maxX, p.x + 60)
        const radius = sigma.scaleSize(node.size)
        minY = Math.min(minY, p.y - radius - 12)
        maxY = Math.max(maxY, p.y + radius + 28)
      }
      const camera = sigma.getCamera()
      const now = camera.getState()
      const ratio = Math.min(Math.max(now.ratio * Math.max((maxX - minX) / width, (maxY - minY) / height), 0.45), 6)
      const center = sigma.viewportToFramedGraph({ x: (minX + maxX) / 2, y: (minY + maxY) / 2 })
      // A nudge too small to notice is only a twitch.
      if (Math.abs(ratio - now.ratio) / now.ratio < 0.02 && Math.hypot(center.x - now.x, center.y - now.y) < 0.01 * now.ratio) return
      camera.animate({ x: center.x, y: center.y, ratio }, { duration: 250 })
    }

    // Swaps forces on the live simulation rather than rebuilding it, so a change of layout animates out of the
    // current positions instead of resetting the space.
    function applyLayoutForces() {
      const clustered = layoutMode === 'clustered'
      if (clustered) {
        // Attached before its links are set: the link force can resolve ids only once it has the node array.
        const link = d3
          .forceLink()
          .id((node) => node.id)
          .distance(settings.layoutScale * settings.linkDistanceFactor)
          .strength(settings.linkStrength)
        simulation.force('link', link)
        link.links(simLinks)
      } else {
        simulation.force('link', null)
      }
      simulation.velocityDecay(settings.velocityDecay).alphaDecay(settings.alphaDecay)
      charge.strength(settings.repulsion).distanceMax(settings.layoutScale * settings.repulsionRangeFactor)
      collide.radius((d) => d.size + settings.collidePadding).iterations(settings.collideIterations)
      // In the link-driven layout the anchors let go of every node that has a link to be arranged by. A node with
      // no edge at all keeps its anchor: the link force offers it nothing, and repulsion alone would push it away
      // until the simulation cooled.
      const strength = (d) => (clustered && linkedIds.has(d.id) ? settings.clusteredAnchorStrength : settings.anchorStrength)
      forceX.strength(strength)
      forceY.strength(strength)
    }
    applyLayoutForces()

    // ---- pointer -----------------------------------------------------------------------------------------------------

    sigma.on('enterNode', ({ node }) => {
      hoverNode = node
      hoverActive = true
      hoverNeighbors = new Set(graph.hasNode(node) ? graph.neighbors(node) : [])
      const data = nodesById.get(node)
      container.style.cursor = data && !data.inert ? 'pointer' : 'default'
      startAnimation()
    })
    sigma.on('leaveNode', () => {
      hoverActive = false // hoverNode stays until the fade finishes
      container.style.cursor = 'default'
      startAnimation()
    })

    // Drag: pin the node to the pointer while held, reheating the simulation so the rest reacts live; on release,
    // take a throw velocity from the last ~100 ms of movement and hand the node back to physics with it.
    const DRAG_VELOCITY_WINDOW_MS = 100
    const MS_PER_TICK = 1000 / 60

    sigma.on('downNode', ({ node, event }) => {
      if (!simNodes.has(node)) return
      draggedId = node
      dragMoves = []
      didDrag = false
      event.preventSigmaDefault()
      event.original.preventDefault()
      event.original.stopPropagation()
    })

    const captor = sigma.getMouseCaptor()

    captor.on('mousemovebody', (coords) => {
      if (!draggedId) return
      const simNode = simNodes.get(draggedId)
      if (!simNode) return
      if (!didDrag) {
        didDrag = true
        simulation.alphaTarget(0.3).restart()
      }
      const pos = sigma.viewportToGraph(coords)
      const prevX = simNode.fx != null ? simNode.fx : simNode.x != null ? simNode.x : pos.x
      const prevY = simNode.fy != null ? simNode.fy : simNode.y != null ? simNode.y : pos.y
      simNode.fx = pos.x
      simNode.fy = pos.y
      const dx = pos.x - prevX
      const dy = pos.y - prevY
      if ((dx !== 0 || dy !== 0) && graph.hasNode(draggedId)) {
        for (const neighborId of graph.neighbors(draggedId)) {
          const neighbor = simNodes.get(neighborId)
          // A neighbour that is itself pinned must not be fought over by two position sources.
          if (!neighbor || neighbor.fx != null) continue
          neighbor.vx = (neighbor.vx || 0) + dx * settings.neighborDragPull
          neighbor.vy = (neighbor.vy || 0) + dy * settings.neighborDragPull
        }
      }
      const now = performance.now()
      dragMoves.push({ t: now, x: pos.x, y: pos.y })
      while (dragMoves.length > 1 && now - dragMoves[0].t > DRAG_VELOCITY_WINDOW_MS) dragMoves.shift()
      coords.preventSigmaDefault()
    })

    function endDrag() {
      const id = draggedId
      if (!id) return
      draggedId = null
      if (!didDrag) return // a plain click on a node: nothing was pinned
      const simNode = simNodes.get(id)
      if (simNode) {
        const first = dragMoves[0]
        const last = dragMoves[dragMoves.length - 1]
        if (first && last && last.t > first.t) {
          const dt = last.t - first.t
          simNode.vx = ((last.x - first.x) / dt) * MS_PER_TICK
          simNode.vy = ((last.y - first.y) / dt) * MS_PER_TICK
        }
        simNode.fx = null
        simNode.fy = null
      }
      dragMoves = []
      simulation.alphaTarget(0)
      simulation.alpha(Math.max(simulation.alpha(), 0.4)).restart()
    }
    captor.on('mouseup', endDrag)

    sigma.on('clickNode', ({ node }) => {
      if (didDrag) {
        didDrag = false
        return
      }
      const data = nodesById.get(node)
      if (data && !data.inert) callbacks.onNodeClick(data)
    })

    // Sigma does not watch its container. A resize leaves the canvases at their old pixel size and cleared, and
    // nothing else asks for a redraw.
    const resizeObserver = new ResizeObserver(() => {
      if (!container.clientWidth) return // the zero-size moment during layout, which Sigma throws on
      sigma.resize()
      sigma.refresh()
    })
    resizeObserver.observe(container)

    // ---- diffing a view in ----------------------------------------------------------------------------------------------

    // Nodes gone from the new view have their position remembered and leave the graph and the simulation; new
    // nodes are placed (from memory if they were seen before) and join. Once a node is in the simulation, its x/y
    // belongs to the tick handler — this function owns membership and every attribute that is not a position.
    function update(neighborhood, mode) {
      layoutMode = mode
      nodesById = new Map(neighborhood.nodes.map((n) => [n.id, n]))
      const sizeOf = buildSizeScale(neighborhood.nodes)
      const newIds = new Set(neighborhood.nodes.map((n) => n.id))
      const fadeMs = settings.nodeFadeMs
      // Only a real change of membership reheats the simulation: a relabel must not jiggle settled nodes.
      let structureChanged = false

      for (const id of graph.nodes()) {
        if (newIds.has(id) || leaving.has(id)) continue
        const simNode = simNodes.get(id)
        layoutMemory.set(id, {
          x: simNode ? simNode.x : graph.getNodeAttribute(id, 'x'),
          y: simNode ? simNode.y : graph.getNodeAttribute(id, 'y'),
          vx: simNode ? simNode.vx || 0 : 0,
          vy: simNode ? simNode.vy || 0 : 0,
        })
        // Out of the simulation at once: a departing node has no anchor in the new view, and the anchoring forces
        // would drag it to the middle of the screen on its way out.
        simNodes.delete(id)
        if (fadeMs > 0) {
          leaving.add(id)
          nodeFade.set(id, 1)
          nodeFadeTarget.set(id, 0)
        } else {
          graph.dropNode(id)
        }
        structureChanged = true
      }

      // The pointer was on a node that this view no longer has (a click on it opened another view). Sigma reports
      // leaving a node only on the next pointer move, so until then the whole new view would stay dimmed.
      if (hoverNode && !newIds.has(hoverNode)) hoverActive = false

      anchors = computeAnchors(neighborhood)

      neighborhood.nodes.forEach((node, index) => {
        const attrs = {
          label: node.label,
          color: colorFor(node),
          size: sizeOf(node),
          // Derived here rather than in the draw pass: segmenting graphemes per node per frame is far too heavy.
          initials: node.initials !== undefined ? node.initials : initialsFor(node.label),
        }
        const simNode = simNodes.get(node.id)
        if (graph.hasNode(node.id) && simNode) {
          graph.mergeNodeAttributes(node.id, attrs)
          simNode.size = attrs.size
          return
        }
        if (graph.hasNode(node.id)) {
          // In the graph but out of the simulation: caught mid-exit and back again (a quick Back). Cancel the
          // exit and re-enter it from where it is.
          leaving.delete(node.id)
          graph.mergeNodeAttributes(node.id, attrs)
          nodeFadeTarget.set(node.id, 1)
          simNodes.set(node.id, { id: node.id, size: attrs.size, x: graph.getNodeAttribute(node.id, 'x'), y: graph.getNodeAttribute(node.id, 'y'), vx: 0, vy: 0 })
          structureChanged = true
          return
        }
        const remembered = layoutMemory.get(node.id)
        // A new node starts at its anchor, nudged: many share one (everyone in the same two groups), and nodes
        // born on exactly the same point leave the collision force nothing to push along.
        const anchor = anchors.get(node.id) || { x: 0, y: 0 }
        const pos = remembered || { x: anchor.x + 24 * Math.cos(index * GOLDEN_ANGLE), y: anchor.y + 24 * Math.sin(index * GOLDEN_ANGLE) }
        graph.addNode(node.id, Object.assign({ x: pos.x, y: pos.y }, attrs))
        simNodes.set(node.id, { id: node.id, size: attrs.size, x: pos.x, y: pos.y, vx: remembered ? remembered.vx : 0, vy: remembered ? remembered.vy : 0 })
        if (fadeMs > 0) {
          nodeFade.set(node.id, 0)
          nodeFadeTarget.set(node.id, 1)
        }
        structureChanged = true
      })

      const newEdgeKeys = new Set(neighborhood.edges.map((e) => `${e.source}→${e.target}`))
      for (const edgeId of graph.edges()) {
        if (!newEdgeKeys.has(`${graph.source(edgeId)}→${graph.target(edgeId)}`)) graph.dropEdge(edgeId)
      }
      for (const edge of neighborhood.edges) {
        if (!graph.hasNode(edge.source) || !graph.hasNode(edge.target) || graph.hasEdge(edge.source, edge.target)) continue
        graph.addEdge(edge.source, edge.target, {
          size: 1,
          color: edge.kind === 'commonGroup' ? COLORS.edgeMembership : COLORS.edge,
          // An assigned link is drawn by the dashed layer; here it only makes its two ends neighbours.
          hidden: edge.kind === 'assigned',
        })
      }
      assigned = neighborhood.edges.filter((e) => e.kind === 'assigned')

      // Fresh objects each time: the link force rewrites source and target in place from ids to node references.
      simLinks = neighborhood.edges.filter((e) => simNodes.has(e.source) && simNodes.has(e.target)).map((e) => ({ source: e.source, target: e.target }))

      linkedIds = new Set(simLinks.flatMap((l) => [l.source, l.target]))

      // Re-binding the node array re-initialises the bound forces, so collision and anchoring pick up new sizes
      // and anchors.
      simulation.nodes([...simNodes.values()])
      applyLayoutForces() // after nodes(), so the link force can resolve ids
      if (structureChanged) fitsLeft = FIT_AT_ALPHA.length
      simulation.alpha(structureChanged ? 1 : Math.max(simulation.alpha(), 0.3)).restart()

      if (nodeFadeTarget.size > 0) startAnimation()
      sigma.refresh()
    }

    function destroy() {
      resizeObserver.disconnect()
      simulation.stop()
      if (raf !== null) cancelAnimationFrame(raf)
      raf = null
      sigma.kill()
      overlay.remove()
    }

    return { update, destroy, sigma, graph }
  }

  TG.canvasInternals = { initialsFor, buildSizeScale, computeAnchors, mixColor }
})(typeof window !== 'undefined' ? window : globalThis)
