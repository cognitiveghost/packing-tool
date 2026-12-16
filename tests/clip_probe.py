"""Find text that a page cuts off, in a real QtWebEngine view.

A text node is cut when its box leaves the nearest clipping ancestor, or
leaves the viewport vertically when no scrollable ancestor exists. An
ellipsised element with a `title` is elided on purpose, so it does not count.
"""

import json

PROBE_JS = r"""JSON.stringify((function () {
  const out = [], vw = innerWidth, vh = innerHeight, seen = new Set();
  const scrolls = (el, axis) => { for (let a = el; a; a = a.parentElement) {
    const o = getComputedStyle(a)[axis]; if (o === "auto" || o === "scroll") return true; } return false; };
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const n = walker.currentNode; if (!n.textContent.trim()) continue;
    const el = n.parentElement; if (seen.has(el) || el.closest("[hidden]")) continue; seen.add(el);
    const r = document.createRange(); r.selectNodeContents(n);
    const box = r.getBoundingClientRect(); if (!box.width) continue;
    const clip = {l: 0, r: vw, b: vh};
    for (let a = el; a && a !== document.body; a = a.parentElement) {
      const cs = getComputedStyle(a), b = a.getBoundingClientRect();
      if (cs.overflowX !== "visible") { clip.r = Math.min(clip.r, b.right); clip.l = Math.max(clip.l, b.left); }
      if (cs.overflowY !== "visible") clip.b = Math.min(clip.b, b.bottom);
    }
    const cs = getComputedStyle(el);
    const elided = cs.textOverflow === "ellipsis" && !!el.closest("[title]");
    const xcut = (box.right > clip.r + 1 || box.left < clip.l - 1) && !scrolls(el, "overflowX");
    const ycut = box.bottom > clip.b + 1 && !scrolls(el, "overflowY");
    if ((xcut || ycut) && !elided)
      out.push({text: n.textContent.trim().slice(0, 60), cls: String(el.className).slice(0, 60),
                right: Math.round(box.right), limit: Math.round(clip.r)});
  }
  return out;
})())"""


def cut_text(qtbot, view) -> list[dict]:
    """Every text node the page cuts off. An empty list means nothing is cut."""
    box = []
    view.page().runJavaScript(PROBE_JS, 0, box.append)
    qtbot.waitUntil(lambda: bool(box), timeout=5000)
    return json.loads(box[0])
