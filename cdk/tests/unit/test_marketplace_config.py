from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
CONFIG = yaml.safe_load((ROOT / "marketplace_config.yaml").read_text())


def test_version_usage_instructions_disclose_external_connections():
    # marketplace.py sends the top-level usage_instructions with each version, and the
    # Marketplace user-data scan rejects the version (SCAN_ERROR) without a disclosure.
    text = CONFIG["usage_instructions"]
    assert "EXTERNAL CONNECTIONS" in text
    for phrase in [
        "Amazon Bedrock",
        "Amazon SES",
        "DnsHostname",
        "downloads no code at boot",
        "connectors",
        "LLM providers",
        "Ordinary Experts",
    ]:
        assert phrase in text, phrase


def test_version_usage_instructions_fit_the_marketplace_limit():
    # The Catalog API limits UsageInstructions to 4,000 characters.
    assert len(CONFIG["usage_instructions"]) <= 4000
