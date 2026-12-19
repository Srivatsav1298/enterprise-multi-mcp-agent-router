# AWS Deployment Notes

These notes describe a sensible production shape. They are guidance, not a claim that this exact deployment is running.

## Compute options

1. App Runner suits a first deployment. Point it at the backend image, set environment variables, and let it handle scaling and TLS. The frontend image can run as a second service, or the built static files can go to S3 with CloudFront.
2. ECS on Fargate suits teams that already run containers on AWS. Run backend and frontend as separate services behind an application load balancer, with the backend health endpoint wired to the target group health check.

## Bedrock access

1. Enable model access for the chosen model in the deployment region.
2. Give the task role permission to invoke the model. The policy needs `bedrock:InvokeModel` and `bedrock:InvokeModelWithResponseStream` on the model resource, plus `bedrock:ListFoundationModels` only if you need discovery at runtime.
3. Set `MODEL_PROVIDER=bedrock`, `AWS_REGION` and `BEDROCK_MODEL_ID` in the service environment.
4. Use the task role for credentials. Never place AWS keys in environment files or images.

## Data services for production

1. Replace SQLite with RDS PostgreSQL or Aurora when more than one backend task runs.
2. Replace the local ChromaDB store with a hosted vector service or OpenSearch when the corpus grows or tasks multiply.
3. Point MLflow at a tracking server with a managed database and object storage for artefacts.
4. Export OpenTelemetry spans to a collector and onward to your tracing platform instead of the in memory exporter.

## Secrets and configuration

Store API keys in Secrets Manager or SSM Parameter Store and inject them at runtime. Rotate the demo keys before any shared deployment. Keep `.env` files out of images and repositories.

## Networking

Keep the backend reachable only through the load balancer or App Runner endpoint. The MCP server runs as a child process of the backend over stdio in this design, so it needs no network exposure. If tools later split into their own services, move MCP transport to streamable HTTP inside the VPC with authentication between services.
