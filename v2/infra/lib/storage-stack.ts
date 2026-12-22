import { CfnOutput, CfnParameter, Duration, RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import * as budgets from 'aws-cdk-lib/aws-budgets';
import * as acm from 'aws-cdk-lib/aws-certificatemanager';
import * as cloudfront from 'aws-cdk-lib/aws-cloudfront';
import * as origins from 'aws-cdk-lib/aws-cloudfront-origins';
import * as events from 'aws-cdk-lib/aws-events';
import * as targets from 'aws-cdk-lib/aws-events-targets';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as sns from 'aws-cdk-lib/aws-sns';
import { EmailSubscription } from 'aws-cdk-lib/aws-sns-subscriptions';
import type { Construct } from 'constructs';
import * as path from 'node:path';
import { addFailureAlarm } from './alarm';

const SITE_ORIGINS = ['https://artware.be', 'https://www.artware.be', 'http://localhost:1313'];

export interface StorageStackProps extends StackProps {
  /** A disposable copy for testing: removed together with the stack, and without alerts. */
  test?: boolean;
  /** Address for the photos; without it, they only have the CloudFront address. */
  domain?: string;
  /** Websites from which the browser may upload. */
  uploadOrigins: string[];
}

export class StorageStack extends Stack {
  readonly photosUrl: string;
  readonly bucket: s3.Bucket;
  readonly distribution: cloudfront.Distribution;
  /** Sends failure alerts by email. */
  readonly alerts?: sns.Topic;

  constructor(scope: Construct, id: string, props: StorageStackProps) {
    super(scope, id, props);

    // Only objects under public/ are reachable through CloudFront.
    const bucket = this.bucket = new s3.Bucket(this, 'Photos', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      versioned: true,
      removalPolicy: props.test ? RemovalPolicy.DESTROY : RemovalPolicy.RETAIN,
      autoDeleteObjects: props.test,
      cors: [{ allowedOrigins: props.uploadOrigins, allowedMethods: [s3.HttpMethods.POST], allowedHeaders: ['*'] }],
      lifecycleRules: [
        {
          noncurrentVersionExpiration: Duration.days(90),
          abortIncompleteMultipartUploadAfter: Duration.days(7),
        },
        // Originals, in case a photo has to be processed again.
        { prefix: 'uploads/', expiration: Duration.days(30), noncurrentVersionExpiration: Duration.days(1) },
        // Deleted photos, which can be restored until then.
        { prefix: 'deleted/', expiration: Duration.days(90), noncurrentVersionExpiration: Duration.days(1) },
        { prefix: 'status/', expiration: Duration.days(7), noncurrentVersionExpiration: Duration.days(1) },
      ],
    });

    const responseHeaders = new cloudfront.ResponseHeadersPolicy(this, 'PhotoHeaders', {
      corsBehavior: {
        accessControlAllowOrigins: SITE_ORIGINS,
        accessControlAllowMethods: ['GET', 'HEAD'],
        accessControlAllowHeaders: ['*'],
        accessControlAllowCredentials: false,
        accessControlMaxAge: Duration.days(1),
        originOverride: true,
      },
      securityHeadersBehavior: { contentTypeOptions: { override: true } },
    });

    // Cache times come from each object's Cache-Control header: long for photos, short for gallery.json.
    const distribution = this.distribution = new cloudfront.Distribution(this, 'Cdn', {
      comment: 'artware.be gallery photos',
      httpVersion: cloudfront.HttpVersion.HTTP2_AND_3,
      priceClass: cloudfront.PriceClass.PRICE_CLASS_100,
      ...(props.domain && { domainNames: [props.domain], certificate: this.certificate(props.domain) }),
      defaultBehavior: {
        origin: origins.S3BucketOrigin.withOriginAccessControl(bucket, { originPath: '/public' }),
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        cachePolicy: cloudfront.CachePolicy.CACHING_OPTIMIZED,
        responseHeadersPolicy: responseHeaders,
      },
    });

    const processor = this.addProcessor();
    if (!props.test) {
      this.alerts = this.addAlerts();
      addFailureAlarm(this, 'ProcessorAlarm', {
        topic: this.alerts,
        metric: processor.metricErrors(),
        name: 'artware.be - photo processing failed',
        description: 'Processing an uploaded photo failed. AWS tries again twice, so first check '
          + 'whether the photo is in the gallery after all. If not, upload it again. '
          + `Details: CloudWatch, log group ${processor.logGroup.logGroupName}.`,
      });
    }

    new CfnOutput(this, 'BucketName', { value: bucket.bucketName });
    this.photosUrl = `https://${props.domain ?? distribution.distributionDomainName}`;
    // Used by ArtwareAdmin before photos.artware.be existed. Removing an export in the same
    // deploy as its last use fails, so it can only go once ArtwareAdmin uses the new address.
    if (props.domain) this.exportValue(distribution.distributionDomainName);
    new CfnOutput(this, 'DistributionId', { value: distribution.distributionId });
    new CfnOutput(this, 'PhotoBaseUrl', { value: this.photosUrl });
  }

  /** Requested separately: it needs a DNS record at EasyHost, which would block a deploy. */
  private certificate(domain: string) {
    const arn = new CfnParameter(this, 'PhotosCertificateArn', {
      description: `Issued ACM certificate for ${domain}, in us-east-1 as CloudFront requires`,
      allowedPattern: 'arn:aws:acm:us-east-1:.+',
    });
    return acm.Certificate.fromCertificateArn(this, 'PhotosCertificate', arn.valueAsString);
  }

  /** Processes each photo that lands in uploads/. Build it first with v2/processor/build.sh. */
  private addProcessor() {
    const processor = new lambda.Function(this, 'Processor', {
      description: 'Processes uploaded photos for artware.be',
      runtime: lambda.Runtime.PYTHON_3_13,
      architecture: lambda.Architecture.ARM_64,
      handler: 'main.handler',
      code: lambda.Code.fromAsset(path.join(__dirname, '../../processor/build')),
      memorySize: 2048,
      timeout: Duration.minutes(1),
      environment: { BUCKET: this.bucket.bucketName },
      logGroup: new logs.LogGroup(this, 'ProcessorLogs', {
        retention: logs.RetentionDays.ONE_MONTH,
        removalPolicy: RemovalPolicy.DESTROY,
      }),
    });
    const objects = (...prefixes: string[]) => prefixes.map(prefix => this.bucket.arnForObjects(prefix));
    processor.addToRolePolicy(new iam.PolicyStatement({
      actions: ['s3:GetObject'],
      resources: objects('uploads/*', 'public/gallery.json'),
    }));
    processor.addToRolePolicy(new iam.PolicyStatement({
      actions: ['s3:PutObject'],
      resources: objects('public/photos/*', 'public/thumbs/*', 'public/gallery.json', 'status/*'),
    }));

    // Set directly, because CDK's own option adds an extra Lambda just to switch this on.
    (this.bucket.node.defaultChild as s3.CfnBucket).addPropertyOverride(
      'NotificationConfiguration.EventBridgeConfiguration.EventBridgeEnabled', true);
    new events.Rule(this, 'PhotoUploaded', {
      eventPattern: {
        source: ['aws.s3'],
        detailType: ['Object Created'],
        detail: { bucket: { name: [this.bucket.bucketName] }, object: { key: [{ prefix: 'uploads/' }] } },
      },
      targets: [new targets.LambdaFunction(processor)],
    });
    return processor;
  }

  /** The budget alarm, and the topic for failure alerts. */
  private addAlerts() {
    // Parameters rather than constants, to keep the email address out of the repo.
    const alertEmail = new CfnParameter(this, 'AlertEmail', {
      description: 'Email address that receives budget and failure alerts',
      allowedPattern: '[^@\\s]+@[^@\\s]+\\.[^@\\s]+',
    });
    const monthlyBudget = new CfnParameter(this, 'MonthlyBudgetUsd', {
      type: 'Number',
      description: 'Monthly budget in USD for the whole AWS account',
      default: 10,
      minValue: 1,
    });

    const subscribers = [{ subscriptionType: 'EMAIL', address: alertEmail.valueAsString }];
    new budgets.CfnBudget(this, 'Budget', {
      budget: {
        budgetType: 'COST',
        timeUnit: 'MONTHLY',
        budgetLimit: { amount: monthlyBudget.valueAsNumber, unit: 'USD' },
      },
      notificationsWithSubscribers: [
        {
          notification: {
            notificationType: 'ACTUAL',
            comparisonOperator: 'GREATER_THAN',
            threshold: 80,
            thresholdType: 'PERCENTAGE',
          },
          subscribers,
        },
        {
          notification: {
            notificationType: 'FORECASTED',
            comparisonOperator: 'GREATER_THAN',
            threshold: 100,
            thresholdType: 'PERCENTAGE',
          },
          subscribers,
        },
      ],
    });

    // AWS first sends an email to confirm the subscription.
    const topic = new sns.Topic(this, 'Alerts', { displayName: 'artware.be' });
    topic.addSubscription(new EmailSubscription(alertEmail.valueAsString));
    return topic;
  }
}
