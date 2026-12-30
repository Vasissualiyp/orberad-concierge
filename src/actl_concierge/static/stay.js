// The log stays at its end while something in it grows by itself (a plan that is read after its
// turn, a line of a run) or while it gets smaller (the message box grows). It never moves under a
// reader who has scrolled up, or who works in it.

const NEAR = 80; // px from the end that still counts as "at the end"
const CONTROL = 'button, summary, input, textarea, select, label, a';

/** @param {HTMLElement} log @returns {{watch(node), unwatch(node), toEnd(), destroy()}} */
export function stayAtEnd(log) {
  let following = true;
  let top = 0;

  const atEnd = () => log.scrollHeight - log.scrollTop - log.clientHeight < NEAR;
  const working = () => document.activeElement !== log && log.contains(document.activeElement);
  const move = () => {
    log.scrollTop = log.scrollHeight;
    top = log.scrollTop;
  };

  // only the reader scrolls up; an event that comes late, after the log grew, is no such thing
  function scrolled() {
    if (!log.clientHeight) return; // the dock is hidden
    const up = log.scrollTop < top - 1;
    top = log.scrollTop;
    if (up || atEnd()) following = atEnd();
  }

  // not every browser gives the focus to a button that is clicked
  function clicked(event) {
    if (event.target.closest(CONTROL)) following = false;
  }

  const sizes = new ResizeObserver(() => {
    if (!log.clientHeight || !following) return;
    if (working()) following = atEnd();
    else move();
  });
  sizes.observe(log, { box: 'border-box' });
  log.addEventListener('scroll', scrolled);
  log.addEventListener('click', clicked, true);

  return {
    watch: (node) => sizes.observe(node, { box: 'border-box' }),
    unwatch: (node) => sizes.unobserve(node),
    toEnd() {
      following = true;
      move();
    },
    destroy: () => sizes.disconnect(),
  };
}
