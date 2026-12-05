"""Page scripts shared by reading and page sessions.

``DEEP`` defines helpers that also look inside open shadow roots (web
components) and same-origin frames, which ``innerText`` and
``querySelectorAll`` don't reach, and find open pop-ups (dialogs, modals).
Scripts start with it: ``DEEP + "(() => ...)()"``.
"""

DEEP = r"""
var __leb = (() => {
  const roots = (start) => {
    const out = [start];
    for (let i = 0; i < out.length; i++) {
      for (const el of out[i].querySelectorAll('*')) {
        if (el.shadowRoot) out.push(el.shadowRoot);
        if (el.tagName === 'IFRAME' || el.tagName === 'FRAME') {
          try {
            const d = el.contentDocument;
            if (d && d.body) out.push(d.body);
          } catch (e) { /* another site's frame */ }
        }
      }
    }
    return out;
  };
  const all = (sel, start) => roots(start || document).flatMap(r => [...r.querySelectorAll(sel)]);
  const textOf = (node) => node.innerText !== undefined ? node.innerText
    : [...node.children].map(c => c.innerText || '').join('\n');
  // Text of an element and of the shadow roots and frames inside it.
  const text = (start) => roots(start).map(textOf).filter(t => t && t.trim()).join('\n')
    .replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n\n').trim();
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && st.visibility !== 'hidden' && st.display !== 'none';
  };
  // Open pop-ups, outermost only, last opened (topmost) first.
  const dialogs = () => {
    const found = all('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true]')
      .filter(shown);
    return found.filter(d => !found.some(o => o !== d && o.contains(d))).reverse();
  };
  return {roots, all, text, shown, dialogs};
})();
"""
