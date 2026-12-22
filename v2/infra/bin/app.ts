import { App, Tags } from 'aws-cdk-lib';
import { StorageStack } from '../lib/storage-stack';

const app = new App();

new StorageStack(app, 'ArtwareStorage', {
  description: 'artware.be gallery photos: S3 bucket, CloudFront and budget alarm',
  // The account comes from the AWS profile, so its ID stays out of the repo.
  env: { account: process.env.CDK_DEFAULT_ACCOUNT, region: 'eu-central-1' },
  terminationProtection: true,
});

Tags.of(app).add('project', 'artware');
