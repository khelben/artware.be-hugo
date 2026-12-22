import { CfnOutput, CfnParameter, Duration, RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import * as budgets from 'aws-cdk-lib/aws-budgets';
import * as cloudfront from 'aws-cdk-lib/aws-cloudfront';
import * as origins from 'aws-cdk-lib/aws-cloudfront-origins';
import * as s3 from 'aws-cdk-lib/aws-s3';
import type { Construct } from 'constructs';

const SITE_ORIGINS = ['https://artware.be', 'https://www.artware.be', 'http://localhost:1313'];

export class StorageStack extends Stack {
  readonly photosUrl: string;

  constructor(scope: Construct, id: string, props: StackProps) {
    super(scope, id, props);

    // Parameters rather than constants, to keep the email address out of the repo.
    const alertEmail = new CfnParameter(this, 'AlertEmail', {
      description: 'Email address that receives budget alerts',
      allowedPattern: '[^@\\s]+@[^@\\s]+\\.[^@\\s]+',
    });
    const monthlyBudget = new CfnParameter(this, 'MonthlyBudgetUsd', {
      type: 'Number',
      description: 'Monthly budget in USD for the whole AWS account',
      default: 10,
      minValue: 1,
    });

    // Only objects under public/ are reachable through CloudFront.
    const bucket = new s3.Bucket(this, 'Photos', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      versioned: true,
      removalPolicy: RemovalPolicy.RETAIN,
      lifecycleRules: [
        {
          noncurrentVersionExpiration: Duration.days(90),
          abortIncompleteMultipartUploadAfter: Duration.days(7),
        },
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
    const distribution = new cloudfront.Distribution(this, 'Cdn', {
      comment: 'artware.be gallery photos',
      httpVersion: cloudfront.HttpVersion.HTTP2_AND_3,
      priceClass: cloudfront.PriceClass.PRICE_CLASS_100,
      defaultBehavior: {
        origin: origins.S3BucketOrigin.withOriginAccessControl(bucket, { originPath: '/public' }),
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        cachePolicy: cloudfront.CachePolicy.CACHING_OPTIMIZED,
        responseHeadersPolicy: responseHeaders,
      },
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

    new CfnOutput(this, 'BucketName', { value: bucket.bucketName });
    this.photosUrl = `https://${distribution.distributionDomainName}`;
    new CfnOutput(this, 'PhotoBaseUrl', { value: this.photosUrl });
  }
}
