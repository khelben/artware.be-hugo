import { App, Tags } from 'aws-cdk-lib';
import { AdminStack, DOMAIN } from '../lib/admin-stack';
import { StorageStack } from '../lib/storage-stack';

const app = new App();

// The account comes from the AWS profile, so its ID stays out of the repo.
const env = { account: process.env.CDK_DEFAULT_ACCOUNT, region: 'eu-central-1' };

const storage = new StorageStack(app, 'ArtwareStorage', {
  description: 'artware.be gallery photos: S3 bucket, CloudFront and budget alarm',
  env,
  terminationProtection: true,
  domain: 'photos.artware.be',
  uploadOrigins: [`https://${DOMAIN}`],
});

new AdminStack(app, 'ArtwareAdmin', {
  description: 'artware.be admin app: Lambda, HTTP API and custom domain',
  env,
  photosUrl: storage.photosUrl,
  bucket: storage.bucket,
  distribution: storage.distribution,
  alerts: storage.alerts!, // always present outside the test environment
});

// Separate copy for trying out changes, used by `dev_server.py --test`.
new StorageStack(app, 'ArtwareStorageTest', {
  description: 'TEST copy of the artware.be gallery photos',
  env,
  test: true,
  uploadOrigins: ['*'], // uploading still requires a signed link
});

Tags.of(app).add('project', 'artware');
