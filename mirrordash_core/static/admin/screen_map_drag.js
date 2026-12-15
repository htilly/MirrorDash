// Drag and drop on the screen map (features/modules/templates/screen_map.html): a module's tile dropped on
// another tile goes just before it, dropped elsewhere in a position goes last there. The same request as the
// tile's "Move to" menu, which stays the way for a keyboard or a phone (HTML5 drag and drop is the mouse's).
// Delegated on the document: htmx redraws the map after every move.
let draggedInstance = null;

function dropPlace(event) {
    const slot = event.target.closest?.('.mirror-slot[data-position]');
    if (!slot || !draggedInstance) return null;
    const tile = event.target.closest('.mirror-tile[data-instance]');
    return {slot, before: tile && tile.dataset.instance !== draggedInstance ? tile : null};
}

function clearDropMarks() {
    document.querySelectorAll('.drop-target, .drop-before').forEach(el => el.classList.remove('drop-target', 'drop-before'));
}

document.addEventListener('dragstart', event => {
    const tile = event.target.closest?.('.mirror-tile[data-instance]');
    if (!tile) return;
    draggedInstance = tile.dataset.instance;
    getSelection()?.removeAllRanges();  // a selection left over would be dragged instead of the tile
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', draggedInstance);  // Firefox starts no drag without data
    tile.classList.add('dragging');
});

document.addEventListener('dragend', event => {
    event.target.closest?.('.mirror-tile')?.classList.remove('dragging');
    draggedInstance = null;
    clearDropMarks();
});

document.addEventListener('dragover', event => {
    const place = dropPlace(event);
    if (!place) return;
    event.preventDefault();  // allows the drop
    event.dataTransfer.dropEffect = 'move';
    clearDropMarks();
    place.slot.classList.add('drop-target');
    place.before?.classList.add('drop-before');
});

document.addEventListener('drop', event => {
    const place = dropPlace(event);
    if (!place) return;
    event.preventDefault();
    const values = {position: place.slot.dataset.position};
    if (place.before) values.before = place.before.dataset.instance;
    htmx.ajax('POST', `/admin/panels/modules/move?instance_id=${encodeURIComponent(draggedInstance)}`, {values, swap: 'none'});
    // The move redraws the map, so the dragged tile leaves the page and its dragend never reaches the document
    draggedInstance = null;
    clearDropMarks();
    getSelection()?.removeAllRanges();
});
