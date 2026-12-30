# 1.0.0

* Initial release: Onyx v4.9.0 (community edition) with Aurora PostgreSQL 15, ElastiCache Redis 7, S3 file store, Amazon OpenSearch Service (IAM auth), SES email, Amazon Bedrock pre-wired as the default LLM, and the Onyx code interpreter. Graviton (arm64) AMI on Debian 13 (trixie); the SSH user, if you set a key pair, is `admin`.
* Regions omitted from the family's standard list because Amazon Bedrock or OpenSearch Service is not offered there: ap-east-1.
