// The highlight rings in the graph (a `core.graph_layers` item) and the move of the camera to them:
// never during a drag, not within 4 s of the person's own pan or zoom, at once with reduced motion.

import { autoFrame, frameDecision, split } from './highlight.js';

const SVG = 'http://www.w3.org/2000/svg';
const PAD = 40; // px around what is framed
const GLIDE_MS = 250;

/** The circle of one highlighted item in world units, or null when the graph does not draw it. */
export function circleOf(ctx, item) {
  if (item.kind === 'agent') {
    const at = ctx.anchor(item.id);
    return at ? { x: at.x, y: at.y, r: at.rad + 8 } : null;
  }
  const circle = ctx.model.circles.get(item.id);
  return circle ? { x: circle.x, y: circle.y, r: circle.r + 4 } : null;
}

/** The camera that puts the circles into the free part of the drawing, never zooming in. */
export function fitCamera(circles, camera, free) {
  const box = {
    left: Math.min(...circles.map((c) => c.x - c.r)),
    right: Math.max(...circles.map((c) => c.x + c.r)),
    top: Math.min(...circles.map((c) => c.y - c.r)),
    bottom: Math.max(...circles.map((c) => c.y + c.r)),
  };
  const w = Math.max(1, free.right - free.left - 2 * PAD);
  const h = Math.max(1, free.bottom - free.top - 2 * PAD);
  const k = Math.min(camera.k, w / (box.right - box.left), h / (box.bottom - box.top));
  return {
    k,
    x: (free.left + free.right) / 2 - (k * (box.left + box.right)) / 2,
    y: (free.top + free.bottom) / 2 - (k * (box.top + box.bottom)) / 2,
  };
}

const outside = (circles, camera, free) =>
  circles.some((c) => {
    const x = c.x * camera.k + camera.x,
      y = c.y * camera.k + camera.y;
    return x < free.left || x > free.right || y < free.top || y > free.bottom;
  });

function drawRings(ctx, wanted) {
  const have = [...ctx.g.children];
  wanted.forEach(({ circle, strength }, i) => {
    let el = have[i];
    if (!el) {
      el = document.createElementNS(SVG, 'circle');
      ctx.g.append(el);
    }
    el.setAttribute('class', `cc-ring ${strength}`);
    el.setAttribute('cx', String(circle.x));
    el.setAttribute('cy', String(circle.y));
    el.setAttribute('r', String(circle.r));
  });
  for (const extra of have.slice(wanted.length)) extra.remove();
}

function glide(state, ctx, next, snap) {
  cancelAnimationFrame(state.gliding);
  if (snap) return ctx.setCamera(next);
  const from = { ...ctx.camera };
  const start = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - start) / GLIDE_MS);
    const e = 1 - (1 - t) ** 3;
    ctx.setCamera({
      x: from.x + (next.x - from.x) * e,
      y: from.y + (next.y - from.y) * e,
      k: from.k + (next.k - from.k) * e,
    });
    if (t < 1) state.gliding = requestAnimationFrame(step);
  };
  state.gliding = requestAnimationFrame(step);
}

function frameItems(state, ctx, items, force) {
  if (!ctx.el.getClientRects().length) return false;
  const { primary, candidate } = split(items);
  const keys = force ? [...primary, ...candidate] : primary;
  const circles = keys.map((k) => circleOf(ctx, items.get(k))).filter(Boolean);
  if (!circles.length) return false;
  const free = ctx.free();
  const decision = frameDecision({
    drag: !!ctx.drag,
    off: outside(circles, ctx.camera, free),
    force,
    autoFrame: autoFrame(),
    primary: primary.length,
    movedAt: state.movedAt,
    now: Date.now(),
    reduced: ctx.reduced,
  });
  if (decision.frame) glide(state, ctx, fitCamera(circles, ctx.camera, free), decision.snap);
  return true;
}

/** The item of `core.graph_layers`; one state per graph. */
export function graphLayer(highlights) {
  const states = new WeakMap();
  return {
    id: 'concierge.hl',
    z: 30,
    mount(ctx) {
      const state = { movedAt: 0, gliding: 0, down: false };
      const moved = () => {
        cancelAnimationFrame(state.gliding);
        state.movedAt = Date.now();
      };
      const handlers = [
        ['wheel', moved],
        ['pointerdown', () => (state.down = true)],
        ['pointermove', () => state.down && moved()],
        ['pointerup', () => (state.down = false)],
        ['pointercancel', () => (state.down = false)],
      ];
      for (const [type, fn] of handlers) ctx.el.addEventListener(type, fn, { passive: true });
      const stops = [
        highlights.onChange(() => ctx.paint()),
        highlights.addFramer((items, force) => frameItems(state, ctx, items, force)),
      ];
      states.set(ctx, () => {
        cancelAnimationFrame(state.gliding);
        for (const [type, fn] of handlers) ctx.el.removeEventListener(type, fn);
        for (const stop of stops) stop();
      });
    },
    frame(ctx) {
      const wanted = [];
      for (const item of highlights.items().values()) {
        const circle = circleOf(ctx, item);
        if (circle) wanted.push({ circle, strength: item.strength });
      }
      drawRings(ctx, wanted);
    },
    destroy(ctx) {
      states.get(ctx)?.();
      ctx.g.replaceChildren();
    },
  };
}
