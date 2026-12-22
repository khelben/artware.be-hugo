import { App, Tags } from 'aws-cdk-lib';
import { AdminStack } from '../lib/admin-stack';
import { StorageStack } from '../lib/storage-stack';

const app = new App();

// The account comes from the AWS profile, so its ID stays out of the repo.
const env = { account: process.env.CDK_DEFAULT_ACCOUNT, region: 'eu-central-1' };

const storage = new StorageStack(app, 'ArtwareStorage', {
  description: 'artware.be gallery photos: S3 bucket, CloudFront and budget alarm',
  env,
  terminationProtection: true,
});

new AdminStack(app, 'ArtwareAdmin', {
  description: 'artware.be admin app: Lambda, HTTP API and custom domain',
  env,
  photosUrl: storage.photosUrl,
});

Tags.of(app).add('project', 'artware');
