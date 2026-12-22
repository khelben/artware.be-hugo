import { CfnOutput, CfnParameter, Duration, RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import * as apigw from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import * as acm from 'aws-cdk-lib/aws-certificatemanager';
import type * as cloudfront from 'aws-cdk-lib/aws-cloudfront';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import type * as s3 from 'aws-cdk-lib/aws-s3';
import type * as sns from 'aws-cdk-lib/aws-sns';
import type { Construct } from 'constructs';
import * as path from 'node:path';
import { addFailureAlarm } from './alarm';

export const DOMAIN = 'admin.artware.be';

// Created by hand, so the values never pass through this code or CloudFormation.
const CLIENT_SECRET_PARAM = '/artware/admin/google-client-secret';
const SESSION_KEY_PARAM = '/artware/admin/session-key';

export interface AdminStackProps extends StackProps {
  photosUrl: string;
  bucket: s3.IBucket;
  distribution: cloudfront.IDistribution;
  alerts: sns.ITopic;
}

export class AdminStack extends Stack {
  constructor(scope: Construct, id: string, props: AdminStackProps) {
    super(scope, id, props);

    const clientId = new CfnParameter(this, 'GoogleClientId', {
      description: 'OAuth client ID from the Google Cloud console',
      allowedPattern: '.+\\.apps\\.googleusercontent\\.com',
    });
    const allowedDomain = new CfnParameter(this, 'AllowedDomain', {
      description: 'Google Workspace domain; everyone in it has access',
      allowedPattern: '[a-z0-9.-]+\\.[a-z]+',
    });
    // Requested separately: it needs a DNS record at EasyHost, which would block a deploy.
    const certificateArn = new CfnParameter(this, 'CertificateArn', {
      description: `Issued ACM certificate for ${DOMAIN}, in this region`,
      allowedPattern: 'arn:aws:acm:.+',
    });

    const app = new lambda.Function(this, 'App', {
      description: 'artware.be admin app',
      runtime: lambda.Runtime.PYTHON_3_13,
      architecture: lambda.Architecture.ARM_64,
      handler: 'main.handler',
      code: lambda.Code.fromAsset(path.join(__dirname, '../../admin/app'), {
        exclude: ['__pycache__', '*.pyc', '.DS_Store'],
      }),
      memorySize: 512,
      timeout: Duration.seconds(20),
      logGroup: new logs.LogGroup(this, 'AppLogs', {
        retention: logs.RetentionDays.ONE_MONTH,
        removalPolicy: RemovalPolicy.DESTROY,
      }),
      environment: {
        BASE_URL: `https://${DOMAIN}`,
        PHOTOS_URL: props.photosUrl,
        BUCKET: props.bucket.bucketName,
        DISTRIBUTION_ID: props.distribution.distributionId,
        GOOGLE_CLIENT_ID: clientId.valueAsString,
        ALLOWED_DOMAIN: allowedDomain.valueAsString,
        GOOGLE_CLIENT_SECRET_PARAM: CLIENT_SECRET_PARAM,
        SESSION_KEY_PARAM: SESSION_KEY_PARAM,
      },
    });
    app.addToRolePolicy(new iam.PolicyStatement({
      actions: ['ssm:GetParameters'],
      resources: [CLIENT_SECRET_PARAM, SESSION_KEY_PARAM].map(name =>
        this.formatArn({ service: 'ssm', resource: 'parameter', resourceName: name.slice(1) })),
    }));

    const objects = (...keys: string[]) => keys.map(key => props.bucket.arnForObjects(key));
    const photos = ['public/photos/*', 'public/thumbs/*', 'deleted/*'];
    app.addToRolePolicy(new iam.PolicyStatement({
      actions: ['s3:GetObject'],
      resources: objects(...photos, 'public/gallery.json', 'status/*'),
    }));
    app.addToRolePolicy(new iam.PolicyStatement({
      actions: ['s3:PutObject'],
      resources: objects(...photos, 'public/gallery.json', 'uploads/*'),
    }));
    // The bucket keeps old versions, so this can always be undone for 90 days.
    app.addToRolePolicy(new iam.PolicyStatement({
      actions: ['s3:DeleteObject'],
      resources: objects(...photos),
    }));
    props.distribution.grantCreateInvalidation(app);
    // Without this, S3 answers "access denied" instead of "not found" for a missing status.
    app.addToRolePolicy(new iam.PolicyStatement({
      actions: ['s3:ListBucket'],
      resources: [props.bucket.bucketArn],
    }));

    const domain = new apigw.DomainName(this, 'Domain', {
      domainName: DOMAIN,
      certificate: acm.Certificate.fromCertificateArn(this, 'Certificate', certificateArn.valueAsString),
    });
    const api = new apigw.HttpApi(this, 'Api', {
      description: 'artware.be admin app',
      defaultIntegration: new HttpLambdaIntegration('AppIntegration', app),
      disableExecuteApiEndpoint: true, // only reachable through the custom domain
      createDefaultStage: false,
    });
    api.addStage('LiveStage', {
      stageName: '$default',
      autoDeploy: true,
      domainMapping: { domainName: domain },
      throttle: { rateLimit: 20, burstLimit: 40 },
    });

    // Counts every error answer: crashes, timeouts and failures that the app reports itself.
    addFailureAlarm(this, 'AppAlarm', {
      topic: props.alerts,
      metric: api.metricServerError(),
      name: 'artware.be - admin app error',
      description: `Someone got an error in https://${DOMAIN}. Check whether the app still works. `
        + `Details: CloudWatch, log group ${app.logGroup.logGroupName}.`,
    });

    new CfnOutput(this, 'DnsTarget', {
      description: `CNAME target for ${DOMAIN}`,
      value: domain.regionalDomainName,
    });
  }
}
