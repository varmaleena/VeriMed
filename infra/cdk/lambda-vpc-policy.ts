import { PolicyDocument, PolicyStatement } from "aws-cdk-lib/aws-iam";

/** Inline on role creation so Lambda never races a separately attached policy. */
export function lambdaVpcPolicy(): PolicyDocument {
  return new PolicyDocument({
    statements: [
      new PolicyStatement({
        // AWS requires Resource:* for these Hyperplane ENI operations:
        // https://docs.aws.amazon.com/lambda/latest/dg/configuration-vpc.html
        actions: [
          "ec2:CreateNetworkInterface",
          "ec2:DescribeNetworkInterfaces",
          "ec2:DescribeSubnets",
          "ec2:DeleteNetworkInterface",
          "ec2:AssignPrivateIpAddresses",
          "ec2:UnassignPrivateIpAddresses",
        ],
        resources: ["*"],
      }),
    ],
  });
}
