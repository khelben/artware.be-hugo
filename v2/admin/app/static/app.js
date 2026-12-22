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

let galleries = null;
let shown = null; // the gallery on screen; '' is the overview

function element(tag, properties = {}, ...children) {
    const node = Object.assign(document.createElement(tag), properties);
    node.append(...children);
    return node;
}

function thumbnail(photo) {
    // loading must be set before src
    return element('img', { loading: 'lazy', alt: '', src: `${PHOTOS_URL}/${photo.thumb}` });
}

const countText = number => (number === 1 ? '1 foto' : `${number} foto's`);

function overview() {
    return element('div', { className: 'galleries' }, ...Object.entries(GALLERIES).map(([name, title]) => {
        const photos = galleries[name] ?? [];
        return element('a', { className: 'gallery', href: `#${name}` },
            photos.length ? thumbnail(photos[0]) : element('div', { className: 'empty' }),
            element('h2', { textContent: title }),
            element('p', { textContent: countText(photos.length) }));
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

// The address decides what is shown (#gallery/photo), so the phone's back button works.
function render() {
    if (!galleries) return;
    const [part, photoId] = location.hash.slice(1).split('/');
    const name = Object.hasOwn(GALLERIES, part) ? part : '';

    if (name !== shown) {
        const firstRender = shown === null;
        shown = name;
        byId('title').textContent = name ? GALLERIES[name] : 'Galerijen';
        byId('count').textContent = name ? countText((galleries[name] ?? []).length) : '';
        byId('back').hidden = !name;
        content.replaceChildren(name ? photoGrid(name) : overview());
        if (!firstRender) {
            scrollTo(0, 0);
            byId('title').focus({ preventScroll: true });
        }
    }

    const photo = name && galleries[name]?.find(p => p.id === photoId);
    if (photo) {
        // The thumbnail shows underneath until the full photo has loaded.
        byId('photo').style.backgroundImage = `url("${PHOTOS_URL}/${photo.thumb}")`;
        byId('photo').src = `${PHOTOS_URL}/${photo.src}`;
        if (!viewer.open) viewer.showModal();
    } else if (viewer.open) {
        viewer.close();
    }
}

async function load() {
    content.replaceChildren(element('p', { className: 'notice', textContent: "Foto's laden…" }));
    try {
        const response = await fetch('/api/galleries');
        if (response.status === 401) return location.reload(); // session expired: shows the login page
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        ({ galleries } = await response.json());
    } catch (error) {
        console.error(error);
        const retry = element('button', { className: 'retry', type: 'button', textContent: 'Opnieuw proberen' });
        retry.addEventListener('click', load);
        content.replaceChildren(element('div', { className: 'notice' },
            element('p', { textContent: "De foto's kunnen nu niet geladen worden." }), retry));
        return;
    }
    render();
}

byId('close').addEventListener('click', () => viewer.close());
viewer.addEventListener('close', () => {
    byId('photo').removeAttribute('src');
    // Closed with the button or Esc: drop the photo from the address without adding history.
    if (location.hash.includes('/')) history.replaceState(null, '', `#${shown}`);
});
addEventListener('hashchange', render);
load();
