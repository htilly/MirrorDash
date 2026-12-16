// A card that reaches across into another column of its band, and the rest of that band (ARCHITECTURE #10).
// The regions are placed one by one (style.css), so a full-width card at the bottom center would lie over the
// bottom corners. Here a band is rows instead, from the edge it is pinned to inward, as the admin page's screen
// map draws it (features/modules/screen_map.py band_rows): a wide card (one that reaches out of its third of the
// screen and lies across a card of another column: Width is only a cap, so the card itself is measured) gets a row of its own across the band
// at its place in its region's order; the cards before it are nearer the edge, the ones after it beyond it, and
// a wide card that comes first in its region keeps the edge and the other columns start beyond it. A margin on
// the first card of each row moves it there (margin-top in the top band, margin-bottom in the bottom band,
// whose regions stack upward); nothing moves while no card is wide.
// ponytail: the middle band grows from the screen's middle both ways, so it is left as it is.
const BANDS = [['top', 'marginTop'], ['bottom', 'marginBottom']];
const bandMoved = new Set();  // the cards that have a margin from here, cleared on every layout


function layoutBand(edge, margin) {
    const regions = ['left', 'center', 'right'].map(column => document.getElementById(`${edge}_${column}`)).filter(Boolean);
    const gap = parseFloat(getComputedStyle(regions[0]).rowGap) || 0;
    const scale = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--screen-scale')) || 1;
    const shown = regions.map(region => [...region.children].filter(el => el.getClientRects().length > 0));
    // Wide: it reaches out of its own third of the screen and lies across a card of another column there, side
    // by side (only the sideways extent counts, which the margins here don't change). The narrow card it lies
    // across stays in its column: it reaches nowhere.
    const third = document.documentElement.clientWidth / 3;
    const rect = el => el.getBoundingClientRect();
    const reaches = (el, i) => rect(el).left < i * third - 1 || rect(el).right > (i + 1) * third + 1;
    const across = (a, b) => rect(a).left < rect(b).right && rect(b).left < rect(a).right;
    const wide = new Set(shown.flatMap((cards, i) => cards.filter(el => reaches(el, i)
        && shown.some((other, j) => j !== i && other.some(o => across(el, o))))));
    if (!wide.size) return;

    // Each region as parts (the cards up to its next wide card) and its wide cards; lead: the wide cards it
    // starts with, which keep the edge, so the regions with fewer start that many rows further in
    const split = shown.map(cards => {
        const parts = [[]], wides = [];
        for (const el of cards) {
            if (wide.has(el)) { wides.push(el); parts.push([]); } else parts.at(-1).push(el);
        }
        let lead = 0;
        while (lead < wides.length && parts[lead].length === 0) lead++;
        return { parts, wides, lead };
    });
    const maxLead = Math.max(...split.map(s => s.lead));
    const height = el => el.getBoundingClientRect().height;
    const size = cards => cards.reduce((sum, el, i) => sum + height(el) + (i ? gap : 0), 0);

    // Row r of cells, then the wide cards that follow it: where each starts, from the edge
    const rows = Math.max(...split.map(s => s.parts.length + maxLead - s.lead));
    const start = new Map();
    let y = 0;
    for (let r = 0; r < rows; r++) {
        const cells = split.map(s => s.parts[r - (maxLead - s.lead)] || []);
        cells.forEach(cards => cards.length && start.set(cards[0], y));
        const tallest = Math.max(...cells.map(size));
        if (tallest > 0) y += tallest + gap;
        for (const s of split) {
            const wide = s.wides[r - (maxLead - s.lead)];
            if (wide) { start.set(wide, y); y += height(wide) + gap; }
        }
    }

    // In each region the cards follow one another a gap apart; a row's first card moves out to its row
    for (const cards of shown) {
        let next = 0;
        for (const el of cards) {
            const at = Math.max(next, start.get(el) ?? next);
            if (at > next) { el.style[margin] = `${(at - next) / scale}px`; bandMoved.add(el); }  // the card's own lengths are zoomed
            next = at + height(el) + gap;
        }
    }
}

let bandFrame = 0;
function layoutBands() {
    cancelAnimationFrame(bandFrame);
    bandFrame = requestAnimationFrame(() => {
        for (const el of bandMoved) el.style.marginTop = el.style.marginBottom = '';
        bandMoved.clear();
        for (const [edge, margin] of BANDS) layoutBand(edge, margin);
    });
}

// Again whenever a card's size changes (its content, a schedule or privacy mode hiding it: a size of 0), one
// comes or goes, or its width setting changes. A margin changes no card's own size, so this does not loop.
const bandSizes = new ResizeObserver(layoutBands);
const bandCards = new MutationObserver(records => {
    for (const record of records) record.addedNodes.forEach(node => node.nodeType === 1 && bandSizes.observe(node));
    layoutBands();
});
for (const region of document.querySelectorAll('.region:not(.layer)')) {
    if (!/^(top|bottom)_/.test(region.id)) continue;
    bandCards.observe(region, { childList: true, subtree: true, attributes: true, attributeFilter: ['data-width-percent'] });
    [...region.children].forEach(el => bandSizes.observe(el));
}
