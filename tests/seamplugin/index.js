// What the browser tests add through the concierge's two points.

const button = (text, pressed) => {
  const made = document.createElement('button');
  made.type = 'button';
  made.textContent = text;
  made.addEventListener('click', pressed);
  return made;
};

export function register(sdk) {
  window.seen = [];
  sdk.points.contribute('concierge.composer_actions', {
    id: 'test.say',
    mount(el, ctx) {
      const made = button('Say', () => ctx.insert('spoken words'));
      el.append(made);
      return { destroy: () => made.remove() };
    },
  });
  sdk.points.contribute('concierge.turn_actions', {
    id: 'test.more',
    applies: (turn) => turn.state === 'done',
    mount(el, ctx) {
      const made = button('Send on', () => window.seen.push([ctx.turn.q, ctx.thread]));
      el.append(made);
      return { update() {}, destroy: () => made.remove() };
    },
  });
}
