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

let galleries = null;
let changes = 0; // counts deletes and restores, see refresh()
let latestRefresh = 0;
let shown = null; // what is on screen: { name, deleted }; an empty name is the overview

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
    const { name, deleted } = shown;
    const title = GALLERIES[name];
    byId('title').textContent = !name ? 'Galerijen' : deleted ? `Verwijderd uit ${title}` : title;
    byId('count').textContent = name && !deleted ? countText((galleries[name] ?? []).length) : '';
    byId('back').hidden = !name;
    byId('back').href = deleted ? `#${name}` : '#';
    byId('back-text').textContent = deleted ? title : 'Galerijen';
    document.body.dataset.clay = name;
    byId('to-deleted').hidden = !canEdit || !name || deleted;
    byId('to-deleted').firstElementChild.href = `#${name}/${DELETED}`;
    updateAddButton();
    if (deleted) showDeleted(name);
    else content.replaceChildren(name ? photoGrid(name) : overview());
}

function updateAddButton() {
    byId('add').hidden = !canEdit || !shown?.name || shown.deleted || uploader.isActive();
}

// The address decides what is shown (#gallery, #gallery/photo or #gallery/verwijderd),
// so the phone's back button works.
function render() {
    if (!galleries) return;
    const [part, detail] = location.hash.slice(1).split('/');
    const name = Object.hasOwn(GALLERIES, part) ? part : '';
    const deleted = canEdit && name !== '' && detail === DELETED;

    if (name !== shown?.name || deleted !== shown.deleted) {
        const firstRender = shown === null;
        shown = { name, deleted };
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

async function change(action, name, id) {
    const response = await fetch(`/api/${action}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ gallery: name, id }),
    });
    ({ galleries } = await readJson(response));
    changes += 1;
}

function offerDelete(photo) {
    const actions = byId('viewer-actions');
    actions.hidden = !canEdit;
    const remove = button(' Verwijderen', 'btn btn-outline-light', () => confirmDelete(photo));
    remove.prepend(icon('trash3'));
    actions.replaceChildren(remove);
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
        if (shown.name === name) offerUndo(name, photo.id);
    });
    const cancel = button('Annuleren', 'btn btn-outline-light', () => offerDelete(photo));
    byId('viewer-actions').replaceChildren(question, confirm, cancel);
    cancel.focus();
}

function hideUndo() {
    byId('undo').hidden = true;
    byId('undo').replaceChildren();
}

function offerUndo(name, id) {
    const text = element('span', { textContent: 'De foto is verwijderd.' });
    const undo = button('Ongedaan maken', 'btn btn-link', async () => {
        undo.disabled = true;
        try {
            await change('restore', name, id);
            hideUndo();
            draw();
        } catch (error) {
            console.error(error);
            text.textContent = 'Terugzetten is niet gelukt.';
            undo.disabled = false;
        }
    });
    byId('undo').replaceChildren(text, undo);
    byId('undo').hidden = false;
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
    if (!shown.deleted) draw();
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
