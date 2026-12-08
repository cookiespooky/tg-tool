// Colours and sizes of the graph canvas. The panel's own colours are in page.css; the two are chosen together, so a
// node colour is judged against the ground it is drawn on.
//
// Light only, on purpose: the hover dimming mixes every colour toward the ground, and one palette is most of what
// keeps that cheap. Six-digit hex throughout — the canvas colour mixer parses nothing else.
(function (root) {
  'use strict'
  const TG = (root.TG = root.TG || {})

  TG.theme = {
    graph: {
      // A person the owner has a direct chat with.
      user: '#1f6fbf',
      // Someone known only from having written in a named group: an observation, not a relationship of the
      // owner's, so a deliberately different hue.
      discovered: '#6c4fd6',
      chat: '#9e4e0a',
      // A collapsed tail should recede, but it is still a click target, so it stops at the lightest value that
      // reads as a shape against white.
      more: '#8f8681',
      edge: '#c9bdb5',
      // A group shared with a person, known from one question to Telegram and not from an observed message — a
      // real but weaker claim than "wrote there", so it reads fainter.
      edgeMembership: '#c2bad4',
      // A link somebody assigned. Dark and dashed: it is the one thing on the canvas that Telegram did not say.
      assigned: '#3b3b3b',
      // Hover: everything unrelated to the hovered node collapses toward the ground — on a light canvas that is up,
      // toward white.
      dimmed: '#efe9e5',
      edgeHighlight: '#ff6f21',
      inkDark: '#0a0a0a',
      inkLight: '#ffffff',
      label: '#0a0a0a',
      ground: '#ffffff',
    },
    font: 'system-ui, -apple-system, "Segoe UI", sans-serif',
  }

  // Tuned by hand on a real account in the app this canvas comes from: strong repulsion with generous collision
  // padding and long links — a sparse graph with real distance between people — and short fades, since longer ones
  // were waited on rather than noticed.
  TG.graphSettings = {
    repulsion: -3000,
    repulsionRangeFactor: 0.9,
    collidePadding: 40,
    collideIterations: 3,
    anchorStrength: 0.08,
    // Zero on purpose: when links arrange the view, the anchors do nothing and the edges alone decide.
    clusteredAnchorStrength: 0,
    linkStrength: 0.26,
    linkDistanceFactor: 1.5,
    velocityDecay: 0.6,
    alphaDecay: 0.045,
    neighborDragPull: 0.15,
    layoutScale: 300,
    baseNodeSize: 9,
    nodeSizeSpread: 15,
    centerNodeSize: 24,
    labelSize: 12,
    // On-screen radius below which a node loses its caption.
    labelMinNodeSize: 4,
    initialsMinSize: 11,
    hoverFadeMs: 100,
    nodeFadeMs: 100,
    zoomStep: 1.2,
  }
})(typeof window !== 'undefined' ? window : globalThis)
