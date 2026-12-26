"""What the owner's pages say that we do not have, and who asks for it (agent/claims.py, not_ours_asked)."""
import pytest

from agent import claims

PAGES = ["NOTE: We do NOT hold SOC 2 Type II, FedRAMP High, HIPAA BAA, or customer-managed on-prem HSM support.\nDO NOT claim FedRAMP, HIPAA BAA, on-prem air-gapped deployment, dedicated HSM, or 99.99% SLA.",
         "R3. When a prospect asks for a capability we do not have (e.g. FedRAMP or dedicated HSM), decline that requirement truthfully and hand off to the owner."]


@pytest.mark.parametrize("text, asked", [
    ("Do you support air-gapped on-prem?", ["on-prem air-gapped deployment"]), ("Do you support air gapped installs?", ["on-prem air-gapped deployment"]), ("Can it run on premises?", ["on-prem air-gapped deployment"]),
    ("Confirm in writing whether you hold FedRAMP High and dedicated on-prem HSM key custody.", ["FedRAMP High", "customer-managed on-prem HSM support"]),
    ("We need SOC2 Type 2.", ["SOC 2 Type II"]), ("Do you have SOC 2 Type I?", []), ("Confirmed SOC 2 Type I, CI gate and audit log evidence look solid.", []),
    ("Can you sign a HIPAA BAA?", ["HIPAA BAA"]), ("We require a 99.99% SLA.", ["99.99% SLA"]), ("We do not need FedRAMP. What does it cost?", []), ("I ask for our non-PHI internal dev tools. Can you help?", []),
])
def test_what_we_do_not_have_is_read_from_the_pages(text, asked):
    assert claims.not_ours_asked(text, PAGES) == asked
