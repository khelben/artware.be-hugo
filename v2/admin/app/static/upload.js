// Adding photos: choose, check, upload, follow the processing.
const MAX_PHOTOS = 50;
const MAX_BYTES = 40 * 1024 * 1024;
const PARALLEL = 2;
const POLL_MS = 1500;
const PATIENCE_MS = 3 * 60 * 1000;

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

class UploadError extends Error {}

async function api(path, options) {
    const response = await fetch(path, options);
    if (response.status === 401) throw new UploadError('Je bent afgemeld. Herlaad de pagina en meld je opnieuw aan.');
    if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
    return response.json();
}

async function requestLinks(gallery, count) {
    const { uploads } = await api('/api/uploads', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ gallery, count }),
    });
    return uploads;
}

// XMLHttpRequest, because fetch cannot report upload progress.
function send(file, { url, fields }, onProgress) {
    return new Promise((resolve, reject) => {
        const form = new FormData();
        Object.entries(fields).forEach(([name, value]) => form.append(name, value));
        form.append('file', file); // must come last
        const request = new XMLHttpRequest();
        request.upload.onprogress = event => event.lengthComputable && onProgress(event.loaded / event.total);
        request.onload = () => (request.status < 300 ? resolve() : reject(new Error(`Upload: HTTP ${request.status}`)));
        request.onerror = () => reject(new Error('Upload: no connection'));
        request.open('POST', url);
        request.send(form);
    });
}

export function createUploader({ panel, element, countText, onActiveChange, onLive }) {
    let batch = null; // { gallery, title, items, started }
    let polling = false;
    let wakeLock = null;

    const isActive = () => batch !== null;
    const inState = (...states) => batch.items.filter(item => states.includes(item.state));

    function button(text, className, action) {
        const node = element('button', { type: 'button', className, textContent: text });
        node.addEventListener('click', action);
        return node;
    }

    function close() {
        batch.items.forEach(item => URL.revokeObjectURL(item.preview));
        batch = null;
        panel.hidden = true;
        panel.replaceChildren();
        onActiveChange();
    }

    function createItem(file) {
        const item = { file, state: 'ready', progress: 0, message: '', preview: URL.createObjectURL(file) };
        const image = element('img', { alt: '', src: item.preview });
        // Not every browser can show HEIC photos; they do upload fine.
        image.addEventListener('error', () => image.replaceWith(element('div', { className: 'no-preview' })));
        item.bar = element('progress', { max: 1, value: 0, hidden: true });
        item.bar.setAttribute('aria-label', `Voortgang van ${file.name}`);
        item.text = element('div', { className: 'state' });
        item.retry = button('Opnieuw', 'btn btn-outline-primary btn-sm', () => retry(item));
        item.retry.hidden = true;
        item.row = element('li', {}, image,
            element('div', { className: 'info' }, element('div', { className: 'name', textContent: file.name }), item.bar, item.text),
            item.retry);
        if (file.size > MAX_BYTES) fail(item, 'Te groot: maximaal 40 MB per foto.', false);
        return item;
    }

    function setState(item, state, message = '') {
        Object.assign(item, { state, message });
        showItem(item);
        showSummary();
    }

    function fail(item, message, canRetry = true) {
        item.canRetry = canRetry;
        item.state = 'failed';
        item.message = message;
        showItem(item);
        showSummary();
    }

    function showItem(item) {
        const percent = Math.round(item.progress * 100);
        item.text.textContent = {
            ready: '',
            waiting: 'Wacht op uploaden',
            uploading: `Uploaden: ${percent}%`,
            processing: 'Verwerken…',
            done: '✓ Staat op de website',
        }[item.state] ?? item.message;
        item.bar.hidden = item.state !== 'uploading';
        item.bar.value = item.progress;
        item.row.className = item.state;
        item.retry.hidden = !(item.state === 'failed' && item.canRetry && batch?.started);
    }

    // Shown first, because the photos go straight to the website.
    function review(gallery, title, files) {
        batch = { gallery, title, items: [], started: false };
        batch.items = files.slice(0, MAX_PHOTOS).map(createItem);
        const usable = inState('ready').length;

        batch.heading = element('h2', { tabIndex: -1, textContent: `${countText(usable)} toevoegen aan ${title}?` });
        batch.summary = element('p', { textContent: "De foto's komen meteen op artware.be." });
        batch.summary.setAttribute('role', 'status');
        batch.actions = element('div', { className: 'actions' },
            ...(usable ? [button('Uploaden', 'btn btn-primary', start)] : []),
            button('Annuleren', 'btn btn-link', close));
        const parts = [batch.heading, batch.summary];
        if (files.length > MAX_PHOTOS) {
            parts.push(element('p', { textContent: `Je koos ${files.length} foto's. Alleen de eerste ${MAX_PHOTOS} worden toegevoegd.` }));
        }
        panel.replaceChildren(...parts, batch.actions, element('ul', {}, ...batch.items.map(item => item.row)));
        panel.hidden = false;
        onActiveChange();
        batch.heading.focus({ preventScroll: true });
        panel.scrollIntoView({ block: 'start' });
    }

    function showSummary() {
        if (!batch?.started) return;
        const uploading = inState('waiting', 'uploading').length;
        const processing = inState('processing').length;
        const done = inState('done').length;
        const total = batch.items.length;

        batch.heading.textContent = `Toevoegen aan ${batch.title}`;
        const progress = `${done} van ${countText(total)} op de website.`;
        const failed = inState('failed').length;
        const text = uploading ? `${progress} Houd deze pagina open tot alles geüpload is.`
            : processing ? `${progress} Alles is geüpload. Je mag deze pagina nu sluiten.`
            : failed ? `${progress} ${failed === 1 ? '1 foto is' : `${failed} foto's zijn`} niet toegevoegd.`
            : `Klaar! ${progress}`;
        if (batch.summary.textContent !== text) batch.summary.textContent = text;

        const finished = !uploading && !processing;
        if (finished !== (batch.actions.childElementCount > 0)) {
            batch.actions.replaceChildren(...(finished ? [button('Sluiten', 'btn btn-primary', close)] : []));
        }
        if (uploading) keepAwake(); else letSleep();
    }

    async function keepAwake() {
        if (wakeLock || !navigator.wakeLock) return;
        wakeLock = navigator.wakeLock.request('screen').catch(() => null);
    }

    async function letSleep() {
        const lock = wakeLock;
        wakeLock = null;
        (await lock)?.release();
    }

    async function start() {
        batch.started = true;
        batch.actions.replaceChildren();
        await run(inState('ready'));
    }

    async function retry(item) {
        await run([item]);
    }

    async function run(items) {
        items.forEach(item => {
            item.progress = 0;
            setState(item, 'waiting');
        });
        let links;
        try {
            links = await requestLinks(batch.gallery, items.length);
        } catch (error) {
            console.error(error);
            items.forEach(item => fail(item, failureText(error)));
            return;
        }
        const queue = items.map((item, index) => [item, links[index]]);
        await Promise.all(Array.from({ length: PARALLEL }, async () => {
            for (let next = queue.shift(); next; next = queue.shift()) await uploadOne(...next);
        }));
    }

    const failureText = error =>
        (error instanceof UploadError ? error.message : 'Uploaden mislukt. Controleer je verbinding.');

    async function uploadOne(item, link) {
        try {
            setState(item, 'uploading');
            await send(item.file, link, progress => {
                item.progress = progress;
                showItem(item);
            });
            item.id = link.id;
            item.since = Date.now();
            setState(item, 'processing');
            poll();
        } catch (error) {
            console.error(error);
            fail(item, failureText(error));
        }
    }

    async function poll() {
        if (polling) return;
        polling = true;
        while (batch && inState('processing').length) {
            await wait(POLL_MS);
            const items = inState('processing');
            let statuses = {};
            try {
                ({ statuses } = await api(`/api/uploads?ids=${items.map(item => item.id).join(',')}`));
            } catch (error) {
                console.error(error); // try again on the next round
            }
            let live = false;
            items.forEach(item => {
                const status = statuses[item.id];
                if (status?.state === 'done') {
                    setState(item, 'done');
                    live = true;
                } else if (status?.state === 'failed') {
                    fail(item, 'Dit bestand kan niet als foto gelezen worden.', false);
                } else if (Date.now() - item.since > PATIENCE_MS) {
                    // No retry: it may still succeed, and would then appear twice.
                    fail(item, 'Verwerken duurt lang. Kijk straks of de foto in de galerij staat.', false);
                }
            });
            if (live) await onLive();
        }
        polling = false;
    }

    addEventListener('beforeunload', event => {
        if (batch?.started && inState('waiting', 'uploading').length) event.preventDefault();
    });

    return { review, isActive };
}
