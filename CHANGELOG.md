# 1.0.0

* Initial release: Onyx v4.9.0 (community edition) with Aurora PostgreSQL 15, ElastiCache Redis 7, S3 file store, Amazon OpenSearch Service (IAM auth), SES email, Amazon Bedrock pre-wired as the default LLM, and the Onyx code interpreter. Graviton (arm64) AMI on Debian 13 (trixie); the SSH user, if you set a key pair, is `admin`.
* Regions omitted from the family's standard list because Amazon Bedrock or OpenSearch Service is not offered there: ap-east-1. Also omitted because Amazon SES has no SMTP endpoint there (Onyx sends email through SES SMTP in the stack's region): af-south-1, ap-south-2, ap-southeast-3, ap-southeast-4, eu-central-2, eu-south-1, eu-south-2, me-central-1, me-south-1.
