import { createUploader } from './upload.js';

// Same order as on the website.
const GALLERIES = {
    process: 'Proces',
    witteklei: 'Witte klei',
    grijzeklei: 'Grijze klei',
    zwarteklei: 'Zwarte klei',
    rodeklei: 'Rode klei',
};
const PHOTOS_URL = document.body.dataset.photosUrl;
const byId = id => document.getElementById(id);
const content = byId('content');
const viewer = byId('viewer');
const canEdit = document.body.dataset.canEdit === 'yes';
const DELETED = 'verwijderd';
const SORT = 'volgorde';

let galleries = null;
let changes = 0; // counts deletes and restores, see refresh()
let latestRefresh = 0;
let shown = null; // what is on screen: { name, deleted, sort }; an empty name is the overview
let sorting = null; // while sorting: { ids, before, picked }

function element(tag, properties = {}, ...children) {
    const node = Object.assign(document.createElement(tag), properties);
    node.append(...children);
    return node;
}

function thumbnail(photo) {
    // loading must be set before src
    return element('img', { loading: 'lazy', alt: '', src: `${PHOTOS_URL}/${photo.thumb}` });
}

function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    svg.setAttribute('class', 'icon');
    svg.setAttribute('aria-hidden', 'true');
    use.setAttribute('href', `#i-${name}`);
    svg.append(use);
    return svg;
}

const countText = number => (number === 1 ? '1 foto' : `${number} foto's`);

function overview() {
    return element('div', { className: 'galleries' }, ...Object.entries(GALLERIES).map(([name, title]) => {
        const photos = galleries[name] ?? [];
        const link = element('a', { className: 'gallery', href: `#${name}` },
            photos.length ? thumbnail(photos[0]) : element('div', { className: 'empty' }),
            element('div', { className: 'label' },
                element('h2', { textContent: title }),
                element('p', { textContent: countText(photos.length) })));
        link.dataset.clay = name; // its color, see app.css
        return link;
    }));
}

function photoGrid(name) {
    const photos = galleries[name] ?? [];
    if (!photos.length) return element('p', { className: 'notice', textContent: "Nog geen foto's in deze galerij." });
    return element('div', { className: 'photos' }, ...photos.map((photo, index) => {
        const link = element('a', { href: `#${name}/${photo.id}` }, thumbnail(photo));
        link.setAttribute('aria-label', `Foto ${index + 1} vergroten`);
        return link;
    }));
}

function button(text, className, action) {
    const node = element('button', { type: 'button', className, textContent: text });
    node.addEventListener('click', action);
    return node;
}

// Draw the current page.
function draw() {
    const { name, deleted, sort } = shown;
    const title = GALLERIES[name];
    byId('title').textContent = !name ? 'Galerijen' : deleted ? `Verwijderd uit ${title}` : sort ? `Volgorde van ${title}` : title;
    byId('count').textContent = name && !deleted && !sort ? countText((galleries[name] ?? []).length) : '';
    byId('back').hidden = !name;
    byId('back').href = deleted || sort ? `#${name}` : '#';
    byId('back-text').textContent = deleted || sort ? title : 'Galerijen';
    document.body.dataset.clay = name;
    byId('to-deleted').hidden = !canEdit || !name || deleted || sort;
    byId('sort-help').hidden = byId('sort-actions').hidden = !sort;
    byId('to-deleted').firstElementChild.href = `#${name}/${DELETED}`;
    updateAddButton();
    if (deleted) showDeleted(name);
    else if (sort) startSorting(name);
    else content.replaceChildren(name ? photoGrid(name) : overview());
}

function updateAddButton() {
    const hidden = !canEdit || !shown?.name || shown.deleted || shown.sort || uploader.isActive();
    byId('add').hidden = hidden;
    byId('sort').hidden = hidden || (galleries[shown.name] ?? []).length < 2;
}

// The address decides what is shown (#gallery, #gallery/photo, #gallery/verwijderd or #gallery/volgorde),
// so the phone's back button works.
function render() {
    if (!galleries) return;
    const [part, detail] = location.hash.slice(1).split('/');
    const name = Object.hasOwn(GALLERIES, part) ? part : '';
    const deleted = canEdit && name !== '' && detail === DELETED;

    const sort = canEdit && name !== '' && detail === SORT;

    if (name !== shown?.name || deleted !== shown.deleted || sort !== shown.sort) {
        if (isSorted() && !confirm('De nieuwe volgorde is niet bewaard. Toch weggaan?')) {
            history.pushState(null, '', `#${shown.name}/${SORT}`);
            return;
        }
        const firstRender = shown === null;
        sorting = null;
        shown = { name, deleted, sort };
        hideUndo();
        draw();
        if (!firstRender) {
            scrollTo(0, 0);
            byId('title').focus({ preventScroll: true });
            refresh();
        }
    }

    const photo = name && galleries[name]?.find(p => p.id === detail);
    if (photo) {
        // The thumbnail shows underneath until the full photo has loaded.
        byId('photo').style.backgroundImage = `url("${PHOTOS_URL}/${photo.thumb}")`;
        byId('photo').src = `${PHOTOS_URL}/${photo.src}`;
        offerDelete(photo);
        if (!viewer.open) viewer.showModal();
    } else if (viewer.open) {
        viewer.close();
    }
}

// Deleting and restoring

const change = (action, name, id) => post(action, { gallery: name, id });
const saveOrder = (name, ids) => post('order', { gallery: name, ids });

async function post(action, data) {
    const response = await fetch(`/api/${action}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
    });
    ({ galleries } = await readJson(response));
    changes += 1;
}

function offerDelete(photo) {
    const actions = byId('viewer-actions');
    actions.hidden = !canEdit;
    const remove = button(' Verwijderen', 'btn btn-outline-light', () => confirmDelete(photo));
    remove.prepend(icon('trash3'));
    actions.replaceChildren(...(galleries[shown.name][0].id === photo.id ? [] : [frontButton(photo)]), remove);
}

function frontButton(photo) {
    const { name } = shown;
    const front = button('Vooraan zetten', 'btn btn-outline-light', async () => {
        const buttons = byId('viewer-actions').querySelectorAll('button');
        buttons.forEach(node => { node.disabled = true; });
        front.textContent = 'Bezig…';
        const before = galleries[name].map(p => p.id);
        try {
            await saveOrder(name, [photo.id, ...before.filter(id => id !== photo.id)]);
        } catch (error) {
            console.error(error);
            buttons.forEach(node => { node.disabled = false; });
            front.textContent = 'Niet gelukt. Opnieuw proberen';
            return;
        }
        if (location.hash === `#${name}/${photo.id}`) viewer.close();
        if (shown.name !== name || shown.deleted || shown.sort) return;
        draw();
        offerUndo('De foto staat nu vooraan.', () => saveOrder(name, before));
    });
    return front;
}

function confirmDelete(photo) {
    const { name } = shown;
    const question = element('p', { textContent: 'Deze foto van de website halen?' });
    question.setAttribute('role', 'status');
    const confirm = button('Ja, verwijderen', 'btn btn-danger', async () => {
        confirm.disabled = cancel.disabled = true;
        confirm.textContent = 'Bezig…';
        try {
            await change('delete', name, photo.id);
        } catch (error) {
            console.error(error);
            question.textContent = 'Verwijderen is niet gelukt. Probeer het opnieuw.';
            confirm.disabled = cancel.disabled = false;
            confirm.textContent = 'Opnieuw proberen';
            return;
        }
        if (location.hash === `#${name}/${photo.id}`) viewer.close();
        draw();
        if (shown.name === name) offerUndo('De foto is verwijderd.', () => change('restore', name, photo.id));
    });
    const cancel = button('Annuleren', 'btn btn-outline-light', () => offerDelete(photo));
    byId('viewer-actions').replaceChildren(question, confirm, cancel);
    cancel.focus();
}

function hideUndo() {
    byId('undo').hidden = true;
    byId('undo').replaceChildren();
}

function offerUndo(message, action) {
    const text = element('span', { textContent: message });
    const undo = button('Ongedaan maken', 'btn btn-link', async () => {
        undo.disabled = true;
        try {
            await action();
            hideUndo();
            draw();
        } catch (error) {
            console.error(error);
            text.textContent = 'Ongedaan maken is niet gelukt.';
            undo.disabled = false;
        }
    });
    byId('undo').replaceChildren(text, undo);
    byId('undo').hidden = false;
}

// Sorting: tap a photo, then one of the slots that open up between the photos. Nothing
// changes on the website until it's saved.

const isSorted = () => sorting !== null && sorting.ids.join() !== sorting.before.join();

function startSorting(name) {
    const photos = galleries[name] ?? [];
    const ids = photos.map(photo => photo.id);
    sorting = { ids, before: [...ids], picked: null };
    const cells = photos.map(photo => {
        const tile = element('button', { type: 'button', className: 'tile' }, thumbnail(photo), element('span', { className: 'place' }));
        const cell = element('div', { className: 'cell' }, slot(), tile);
        cell.dataset.id = photo.id;
        tile.addEventListener('click', () => pick(cell));
        return cell;
    });
    content.replaceChildren(element('div', { className: 'photos sorting' }, ...cells,
        element('div', { className: 'cell end' }, slot())));
    byId('sort-cancel').disabled = false; // may still be off from saving
    showSorting();
}

// Each cell starts with a slot, so a slot means "before this photo"; the last cell is only a slot.
function slot() {
    const node = element('button', { type: 'button', className: 'slot' }, icon('plus-lg'));
    node.addEventListener('click', () => placeBefore(node.parentElement));
    return node;
}

function pick(cell) {
    sorting.picked = sorting.picked === cell ? null : cell;
    showSorting();
}

function placeBefore(cell) {
    const { picked } = sorting;
    cell.before(picked);
    sorting.picked = null;
    sorting.ids = [...content.querySelectorAll('.cell[data-id]')].map(node => node.dataset.id);
    showSorting();
    picked.lastElementChild.focus({ preventScroll: true });
    picked.classList.remove('moved');
    void picked.offsetWidth; // restarts the animation
    picked.classList.add('moved');
}

function showSorting(message) {
    const { picked } = sorting;
    content.firstElementChild.classList.toggle('placing', picked !== null);
    [...content.querySelectorAll('.cell')].forEach((cell, index) => {
        const [opening, tile] = cell.children;
        // On either side of the picked photo there is nothing to move.
        opening.classList.toggle('unused', cell === picked || cell === picked?.nextElementSibling);
        opening.setAttribute('aria-label', tile ? `Plaatsen vóór foto ${index + 1}` : 'Achteraan plaatsen');
        if (!tile) return;
        tile.lastElementChild.textContent = index + 1;
        tile.setAttribute('aria-label', `Foto ${index + 1} verplaatsen`);
        tile.setAttribute('aria-pressed', cell === picked);
    });
    byId('sort-help').textContent = message
        ?? (picked ? 'Tik op de plus op de nieuwe plaats.' : 'Tik op de foto die je wilt verplaatsen.');
    byId('sort-save').disabled = !isSorted();
}

async function finishSorting() {
    const { name } = shown;
    const { ids, before } = sorting;
    const controls = [byId('sort-save'), byId('sort-cancel'), ...content.querySelectorAll('button')];
    controls.forEach(node => { node.disabled = true; });
    byId('sort-help').textContent = 'Bezig met bewaren…';
    try {
        await saveOrder(name, ids);
    } catch (error) {
        console.error(error);
        if (sorting?.ids !== ids) return;
        controls.forEach(node => { node.disabled = false; });
        showSorting('Bewaren is niet gelukt. Probeer het opnieuw.');
        return;
    }
    if (sorting?.ids !== ids) return;
    leaveSorting();
    offerUndo('De volgorde is bewaard.', () => saveOrder(name, before));
}

function leaveSorting() {
    sorting = null;
    history.replaceState(null, '', `#${shown.name}`);
    render();
}

async function showDeleted(name) {
    const stillHere = () => shown.deleted && shown.name === name;
    content.replaceChildren(element('p', { className: 'notice', textContent: "Foto's laden…" }));
    let photos;
    try {
        ({ photos } = await readJson(await fetch(`/api/deleted?gallery=${name}`)));
    } catch (error) {
        console.error(error);
        if (stillHere()) content.replaceChildren(loadError(() => showDeleted(name)));
        return;
    }
    if (!stillHere()) return;
    if (!photos.length) {
        content.replaceChildren(element('p', { className: 'notice', textContent: "Er zijn geen verwijderde foto's." }));
        return;
    }
    content.replaceChildren(
        element('p', { className: 'explanation', textContent: "Verwijderde foto's worden na 90 dagen definitief gewist." }),
        element('ul', { className: 'deleted' }, ...photos.map(photo => deletedPhoto(name, photo))));
}

function deletedPhoto(name, photo) {
    const date = new Date(photo.deleted * 1000).toLocaleDateString('nl-BE', { day: 'numeric', month: 'long', year: 'numeric' });
    const text = element('p', { textContent: `Verwijderd op ${date}` });
    const restore = button('Terugzetten', 'btn btn-outline-primary btn-sm', async () => {
        restore.disabled = true;
        try {
            await change('restore', name, photo.id);
            text.textContent = '✓ Staat weer op de website';
            restore.remove();
        } catch (error) {
            console.error(error);
            text.textContent = 'Terugzetten is niet gelukt.';
            restore.disabled = false;
        }
    });
    return element('li', {}, element('img', { loading: 'lazy', alt: '', src: photo.thumb }), text, restore);
}

// Loading

async function readJson(response) {
    if (response.status === 401) {
        location.reload(); // session expired: shows the login page
        return new Promise(() => {});
    }
    if (!response.ok) throw new Error(`${response.url}: HTTP ${response.status}`);
    return response.json();
}

function loadError(retry) {
    return element('div', { className: 'notice' },
        element('p', { textContent: "De foto's kunnen nu niet geladen worden." }),
        button('Opnieuw proberen', 'btn btn-primary', retry));
}

const fetchGalleries = async () => (await readJson(await fetch('/api/galleries'))).galleries;

// Pick up changes made elsewhere, without making anyone wait: the known photos stay on
// screen until the latest list is in.
async function refresh() {
    if (!galleries) return;
    latestRefresh += 1;
    const turn = latestRefresh;
    const changesBefore = changes;
    let latest;
    try {
        latest = await fetchGalleries();
    } catch (error) {
        console.error(error); // keep showing what we have
        return;
    }
    // Outdated by a newer refresh, or by a delete or restore in the meantime.
    if (turn !== latestRefresh || changes !== changesBefore) return;
    if (JSON.stringify(latest) === JSON.stringify(galleries)) return;
    galleries = latest;
    if (!shown.deleted && !shown.sort) draw();
}

async function load() {
    content.replaceChildren(element('p', { className: 'notice', textContent: "Foto's laden…" }));
    try {
        galleries = await fetchGalleries();
    } catch (error) {
        console.error(error);
        content.replaceChildren(loadError(load));
        return;
    }
    render();
}

const uploader = createUploader({
    panel: byId('uploads'),
    element,
    countText,
    onActiveChange: updateAddButton,
    onLive: refresh,
});
byId('add').addEventListener('click', () => byId('files').click());
byId('files').addEventListener('change', event => {
    const files = [...event.target.files];
    event.target.value = ''; // so that choosing the same photo again also works
    if (files.length) uploader.review(shown.name, GALLERIES[shown.name], files);
});

byId('sort').addEventListener('click', () => { location.hash = `${shown.name}/${SORT}`; });
byId('sort-save').addEventListener('click', finishSorting);
byId('sort-cancel').addEventListener('click', leaveSorting);
addEventListener('beforeunload', event => isSorted() && event.preventDefault());

byId('close').addEventListener('click', () => viewer.close());
viewer.addEventListener('close', () => {
    byId('photo').removeAttribute('src');
    byId('viewer-actions').replaceChildren();
    // Closed with the button or Esc: drop the photo from the address without adding history.
    if (location.hash.includes('/') && !shown.deleted) history.replaceState(null, '', `#${shown.name}`);
});
addEventListener('hashchange', render);
// Coming back to the app on a phone usually doesn't reload the page.
document.addEventListener('visibilitychange', () => document.hidden || refresh());
load();
