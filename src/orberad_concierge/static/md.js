// A deliberately small markdown: paragraphs, lists, headings, fences, **bold** and `code`.
// Everything else (links, markup) stays text. No DOM, no imports.

/** Inline runs of one line or paragraph: [{k: 't'|'b'|'c', v}]. */
export function inline(s) {
  const out = [];
  for (const part of String(s).split(/(\*\*[^*\n]+?\*\*|`[^`\n]+`)/)) {
    if (!part) continue;
    if (part.length > 4 && part.startsWith('**') && part.endsWith('**'))
      out.push({ k: 'b', v: part.slice(2, -2) });
    else if (part.length > 2 && part.startsWith('`') && part.endsWith('`'))
      out.push({ k: 'c', v: part.slice(1, -1) });
    else out.push({ k: 't', v: part });
  }
  return out;
}

const UL = /^\s*[-*•]\s+(.*)$/,
  OL = /^\s*\d+[.)]\s+(.*)$/,
  HEADING = /^#{1,4}\s+(.*)$/,
  FENCE = /^\s*```/;

/** [{t: 'p'|'h'|'pre'|'ul'|'ol', inl?, text?, items?}] */
export function miniMd(text) {
  const blocks = [];
  let para = [],
    list = null,
    fence = null;
  const flushP = () => {
    if (para.length) blocks.push({ t: 'p', inl: inline(para.join('\n')) });
    para = [];
  };
  const flushL = () => {
    if (list) blocks.push(list);
    list = null;
  };
  const item = (t, v) => {
    flushP();
    if (!list || list.t !== t) {
      flushL();
      list = { t, items: [] };
    }
    list.items.push(inline(v));
  };
  for (const line of String(text || '').split('\n')) {
    if (fence) {
      if (FENCE.test(line)) {
        blocks.push({ t: 'pre', text: fence.join('\n') });
        fence = null;
      } else fence.push(line);
      continue;
    }
    let m;
    if (FENCE.test(line)) {
      flushP();
      flushL();
      fence = [];
    } else if (!line.trim()) {
      flushP();
      flushL();
    } else if ((m = UL.exec(line))) item('ul', m[1]);
    else if ((m = OL.exec(line))) item('ol', m[1]);
    else if ((m = HEADING.exec(line))) {
      flushP();
      flushL();
      blocks.push({ t: 'h', inl: inline(m[1]) });
    } else {
      flushL();
      para.push(line);
    }
  }
  if (fence) blocks.push({ t: 'pre', text: fence.join('\n') });
  flushP();
  flushL();
  return blocks;
}
