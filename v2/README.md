# artware.be v2: photos on AWS, managed through a web admin

## Status (2026-12-22)

| Step | Status |
|---|---|
| 1. Storage | Done: S3, CloudFront and the budget alarm are live, with all 126 photos |
| 2. Website | Done: artware.be loads its galleries from AWS |
| 3. Admin, viewing | Done: https://admin.artware.be, with Google login |
| 4. Admin, upload | Done: with progress per photo |
| 5. Admin, delete and restore | Done: deleted photos can be restored for 90 days |
| 6. Handover | Done: Dutch error messages, budget alarm and failure alerts by email |
| 7. Clean up | Planned for early 2027, once v2 has proven itself; the old photos and `add-slides.sh` are still in git |

- **Adding and deleting photos:** in the admin app. `add-slides.sh` no longer changes the live site.
- **Going back:** the tag `v1` marks the old site. `git revert -m 1 517b844` on `main` restores it, without the photos added or deleted in the admin app since.
- **Running the admin app locally:** `python3 v2/admin/dev_server.py`; the options are described at the top of that file. See also Test environment.

## Goal

Let someone other than the site owner manage the gallery photos from a phone: view, upload and delete. Login uses Google accounts from the owner's Google Workspace domain.

## Decision

Photos move out of git to AWS, and the website loads them directly from there. Hugo and GitHub Pages keep serving the site itself (texts, hero image, styling).

```
Admin app (admin.artware.be) ──> Lambda ──> S3: photos, thumbnails, gallery.json
                                                     │
Visitor ──> artware.be (GitHub Pages) ──────> CloudFront
```

- `gallery.json` lists the photos per gallery, in display order. The website and the admin app both use it.
- A photo change needs no git commit and no site build, so it is live within seconds.

### Alternatives considered

| Option | Why not |
|---|---|
| Admin app that commits photos to git | Each change waits minutes for a deploy; git history keeps growing; needs GitHub access |
| Photos in S3, fetched during the Hugo build | Still has the slow publishing step |
| Shared Google Drive folders, synced to the site | Less tailored, no "published" feedback, delayed by the sync interval |
| Git-based CMS (Decap, Sveltia) | Normally expects a GitHub login; no watermarking |

### Trade-offs accepted

- Galleries are filled in by JavaScript: photos appear slightly later and may be indexed less reliably by Google Images.
- If AWS has an outage, the texts stay up but the galleries are empty.
- Git is no longer the backup for photos (see Delete and restore).

## Infrastructure

```mermaid
flowchart LR
    manager(["Photo manager<br/>on a phone"])
    google["Google login"]
    visitor(["Visitor"])

    subgraph aws["AWS, eu-central-1"]
        api["API Gateway<br/>admin.artware.be"]
        admin["Lambda<br/>admin app"]
        uploads[("S3: uploads/<br/>originals, 30 days")]
        processor["Lambda<br/>photo processing"]
        deleted[("S3: deleted/<br/>90 days")]
        public[("S3: public/<br/>photos, thumbnails,<br/>gallery.json")]
        cdn["CloudFront<br/>photos.artware.be"]
    end

    subgraph github["GitHub"]
        repo["Repository<br/>main branch"]
        pages["GitHub Pages<br/>artware.be"]
    end

    manager -->|"1. manage"| api --> admin
    admin <-->|"check login"| google
    manager -->|"2. upload"| uploads
    uploads -->|"EventBridge"| processor
    processor -->|"add"| public
    admin -->|"delete, restore"| public
    admin <--> deleted
    public --> cdn
    cdn -->|"photos"| visitor
    repo -->|"Hugo build"| pages
    pages -->|"website"| visitor
```

The arrows follow a photo from the phone to the visitor. The three S3 folders are in one private bucket; only `public/` is reachable, through CloudFront. For an upload, the admin app first hands out a signed link (1), with which the phone sends the photo straight to S3 (2).

Not in the diagram:

- **Login secrets:** in SSM Parameter Store, readable only by the admin app.
- **`status/` in the bucket:** the result of each upload, which the admin app reads to show the progress. Kept for 7 days.
- **DNS:** managed at EasyHost, see To arrange.
- **Certificates:** in AWS Certificate Manager; the one for `photos.artware.be` is in `us-east-1`.
- **Logs and budget:** CloudWatch keeps logs for a month, and AWS Budgets sends the cost alerts.
- **Test environment:** a separate copy of the bucket, CloudFront and photo processing. Its admin app runs on your own computer.

| CDK stack | Contains |
|---|---|
| `ArtwareStorage` | Bucket, CloudFront, photo processing, budget and failure alerts |
| `ArtwareAdmin` | API Gateway, admin app and its failure alert |
| `ArtwareStorageTest` | The test environment |

## How it works

### Viewing

A list of galleries with photo counts, then a thumbnail grid in the same order as the website. Tapping a photo enlarges it.

### Upload

1. The person picks a gallery and one or more photos.
2. The browser uploads straight to a private S3 location through short-lived links.
3. A second Lambda (`processor/`) fixes the rotation, limits the size to 2048 pixels, removes metadata such as the location, adds the watermark, makes a thumbnail and updates `gallery.json`. It accepts HEIC.

New photos come first in the clay galleries and last in `process`. Originals are kept privately for 30 days.

Progress shown: upload (real progress bar per photo) → processing ("3 of 5") → live. The page must stay open during the upload only. If one photo fails, the others continue.

### Test environment

The stack `ArtwareStorageTest` is a separate copy with its own bucket, CloudFront address and processing, so test photos never reach artware.be. The admin app for it runs on your own computer:

```bash
python3 -m venv v2/.venv && v2/.venv/bin/pip install -r v2/requirements-dev.txt   # once
v2/.venv/bin/python v2/admin/dev_server.py --test --lan
```

The command prints how to run a local copy of the website with the test photos. Before deploying, build the processing Lambda with `v2/processor/build.sh`. Deploy from `v2/infra`: to test with `npx cdk deploy ArtwareStorageTest --exclusively --profile recipes`, to production with `npx cdk deploy ArtwareStorage ArtwareAdmin --profile recipes`.

### Delete and restore

Deleting removes the photo from `gallery.json` and moves its files to the private `deleted/` folder, so its own web address stops working too. Each gallery has a list of deleted photos, from which a photo can be put back in its old position. S3 removes deleted photos for good after 90 days.

The position follows from the photo's id, which sorts by age. In a gallery that was sorted by hand, the photo returns next to its old neighbor; `record.json` keeps the order at the time of deleting.

### Changing the order

"Volgorde wijzigen" lets you tap a photo and then one of the slots that open up between the photos; "Vooraan zetten" is on each enlarged photo. Saving rewrites the order in `gallery.json`. Photos added or deleted by someone else in the meantime are kept as they are. If two people sort the same gallery, the last one to save wins. New photos still go first, and last in `process`.

### Login

Google Sign-In directly, without Cognito. Everyone in the Google Workspace domain has access, nobody else. The Lambda checks this at login and sets a secure session cookie for 7 days. Someone whose Workspace account is removed can therefore stay logged in for up to 7 days; replacing the session key logs everyone out at once.

### Region

Everything runs in `eu-central-1` (Frankfurt). The one exception is the HTTPS certificate for a custom photo domain on CloudFront, which AWS requires in `us-east-1`.

### Budget alarm

$10 per month for the whole AWS account, with an email at 80% of actual spending and when the forecast exceeds 100%. The email address is a deploy parameter (`AlertEmail`) and is deliberately not in this repo.

### Failure alerts

An email goes to the same address as the budget alarm when processing a photo fails, or when someone gets an error in the admin app (`infra/lib/alarm.ts`). A file that isn't a readable photo doesn't count: the person sees that on screen. After the first deploy, AWS sends an email with a link to confirm the subscription.

### Hosting

API Gateway and one Lambda serve the admin page and its data, in plain HTML and a little JavaScript. Infrastructure as code with CDK (`infra/lib/admin-stack.ts`). The Google client secret and session key are in SSM Parameter Store under `/artware/admin/`; the client ID, Workspace domain and certificate are deploy parameters. Expected cost: cents per month.

## Build order

1. **Storage:** set up S3 and CloudFront; copy the 126 existing photos as they are (already watermarked, so do not watermark again).
2. **Website:** load the galleries from AWS; keep the photos in git until this has proven itself.
3. **Admin, viewing:** Google login and the gallery grid.
4. **Admin, upload:** with progress.
5. **Admin, delete and restore.**
6. **Handover:** Dutch error messages, failure alerts, budget alarm.
7. **Clean up:** remove the gallery photos and `add-slides.sh` from the repo. Rewriting git history to shrink `.git` (158 MB) is optional.

## Points to watch

- `add-slides.sh` ignores EXIF rotation and does not accept HEIC. The new processing must handle both, as phone photos need it.
- PhotoSwipe needs each photo's width and height, so `gallery.json` must include them.
- Today the clay galleries show the newest photo first, while `process` shows the oldest first. Keep this.
- `gallery.json` needs a short cache time, and simultaneous updates must not overwrite each other.
- The website and CloudFront are on different domains, so CORS must allow `artware.be` and local development.

## Open questions

1. ~~Does the other person have a Workspace account?~~ Yes, so the Google OAuth app can be "Internal".
2. Are captions or moving photos between galleries wanted later?
3. Should they manage all five galleries, including `process` and `rodeklei`?
4. ~~Which AWS account?~~ Decided: the owner's existing account (ID deliberately not in this repo).

## To arrange

Keep these at EasyHost, which manages the DNS:

- the `admin` CNAME record, which points to the admin app
- the `photos` CNAME record, which points to the photos on CloudFront
- the `_ac4bc….admin` and `_12d5c….photos` CNAME records, which AWS needs to renew the HTTPS certificates
- DNSSEC off: an outdated key at the .be registry made the site unreachable for many visitors
