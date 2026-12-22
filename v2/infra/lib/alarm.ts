import { Duration } from 'aws-cdk-lib';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';
import { SnsAction } from 'aws-cdk-lib/aws-cloudwatch-actions';
import type { ITopic } from 'aws-cdk-lib/aws-sns';
import type { Construct } from 'constructs';

export interface FailureAlarmProps {
  topic: ITopic;
  /** Counts the failures. */
  metric: cloudwatch.Metric;
  /** Subject of the email. */
  name: string;
  /** Text of the email: what it means and where to look. */
  description: string;
}

/** Sends an email when something fails at least once within five minutes. */
export function addFailureAlarm(scope: Construct, id: string, props: FailureAlarmProps) {
  new cloudwatch.Alarm(scope, id, {
    alarmName: props.name,
    alarmDescription: props.description,
    metric: props.metric.with({ statistic: cloudwatch.Stats.SUM, period: Duration.minutes(5) }),
    threshold: 1,
    evaluationPeriods: 1,
    comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
    treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING, // nobody using it is fine
  }).addAlarmAction(new SnsAction(props.topic));
}
