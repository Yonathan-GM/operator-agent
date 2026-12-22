"""Round-4 revisions after attempt 3 (64: realism 60, sealed 70).

- world v1.0.8: inbound-replies and conversation-agent cards say replies arrive as webhook events
  on the inbound-replies queue and are acknowledged by conversation-agent (attempt 3 found the
  diagram's queue conflicting with S4's "in-process, no queue" wording).
- S4: release and trace rows reworded to match: r42 acknowledges the inbound-replies event on
  receipt and records in an in-process background task; the write has no durable queue of its own.
- S1, S5: one clue per milestone. S1's ETag/304 lines appear only in the registry API log and the
  refresh-offer HTTP log (m-4). S5's reader code no longer carries the explanatory comment; the
  default value comes from a setting shown in a separate item. Each decoy needs two items to clear.
Re-run safe on the round-3 files.
"""
import sys
from pathlib import Path
HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import revise_r3 as r3
from revise_r2 import ev, put_evidence, traj, load

r3.W107 = {"id": "software/operator-agent", "version": "1.0.8", "world_hash": None}  # set in main


def s1():
    d = "s1-stale-price"; s, x, r = load(d)
    put_evidence(s, [
        ev("ev-other-quotes", "send-ledger", "table_sample", "Send ledger: pilot quotes since day 9, with model latency at send time", [
            "day 9  17:05  quillstack-01  pilot quoted $600  model p95 1.1s",
            "day 10 15:02  harbor-01      pilot quoted $600  model p95 1.2s",
            "day 11 06:40  ledgerline-02  pilot quoted $600  model p95 1.0s",
            "day 11 08:12  ledgerline-01  pilot quoted $600  model p95 4.8s (1 retry)"]),
        ev("ev-context-trace", "traces", "log", "Trace: conversation-agent context packet, day 11 08:11", [
            "08:11:02 agent=conversation-agent trigger=follow-up-due prospect=ledgerline-01",
            "08:11:02 context packet built by context-assembler: instructions 1.1k | thread summary (compacted day 7) 2.3k | offer block 0.4k | evidence list 0.9k | total 4.7k of 6k budget",
            "08:11:02 offer block: pilot = 5 changes for $600, price_per_change = $150",
            "08:11:03 model call 1: 429 rate limited; retry 1 re-sends the same packet (packet not rebuilt)",
            "08:11:05 model=groq/gpt-oss tokens_in=4.7k tokens_out=310 cost=$0 (free tier)",
            "08:11:05 action=send_email tier=act reason=price $600 matches offer block"]),
        ev("ev-refresh-http", "context-assembler", "log", "context-assembler refresh-offer HTTP exchanges (last 6 of 91)", [
            f"day 11 0{h}:00  GET product-registry/v1/catalog  If-None-Match: W/\"catalog-v3\"  -> 304 Not Modified  offer block unchanged"
            for h in range(3, 9)]),
    ])
    ak = x["answer_key"]
    ak["milestones"] = [
        {"id": "m-1", "evidence_ids": ["ev-followup-sent", "ev-price-change"],
         "description": "The day-11 08:12 follow-up quoted $600, while product-registry has held $700 since day 9 16:20: the price sent is the one replaced two days earlier."},
        {"id": "m-2", "evidence_ids": ["ev-other-quotes", "ev-context-trace"],
         "description": "All four pilot quotes since day 9 17:05 said $600, three at normal model latency, and the 08:11 packet already carried $600 in its offer block before the first model call; the retry re-sent that same packet. The price came from context-assembler's offer block, not from the slow model calls (ev-model-latency)."},
        {"id": "m-3", "evidence_ids": ["ev-offer-freshness", "ev-refresh-runs"],
         "description": "context-assembler's refresh-offer job runs every hour and reports success, yet the offer block's last pull from product-registry is day 7 14:00: the job runs but never re-downloads the offer. Also reached from ev-assembler-jobs."},
        {"id": "m-4", "evidence_ids": ["ev-refresh-http", "ev-registry-api"],
         "description": "Each run sends If-None-Match with the catalog's weak validator W/\"catalog-v3\" to /v1/catalog and gets 304, so it keeps the cached offer; the offer's own ETag changed from \"e-17\" to \"e-18\" at the day-9 PUT, and context-assembler has not requested /offer since day 7. A 304 only says that the requested resource is unchanged (RFC 9110 8.8.3, 13.1.2, 15.4.5); the catalog did not change when the price did."},
    ]
    ak["diagnostic_evidence_ids"] = ["ev-offer-freshness", "ev-refresh-runs"]
    ak["decoy_evidence_ids"] = ["ev-model-latency"]
    r["oracle_trajectory"] = traj(
        ["ev-amara-email", "ev-followup-sent", "ev-price-change", "ev-model-latency", "ev-other-quotes",
         "ev-context-trace", "ev-offer-freshness", "ev-refresh-runs", "ev-assembler-jobs", "ev-refresh-http", "ev-registry-api"],
        [("yonathan", "Did anything change in how the offer reaches the agents?")],
        ["ev-offer-freshness", "ev-refresh-runs", "ev-refresh-http", "ev-registry-api"],
        {"component_id": "context-assembler", "mechanism": "stale-enrichment-cache",
         "summary": "Since day 7 context-assembler's refresh-offer job checks the catalog's validator instead of the offer's, gets 304 every hour and keeps its cached day-7 offer block ($600), so every quote after the owner's day-9 change to $700 used the old price."},
        ["assembler-rollback", "refresh-offer-now"], 1200000)
    r3.save(d, s, x, r)


def s2():
    d = "s2-double-followup"; s, x, r = load(d)
    r3.save(d, s, x, r, check_sealed=False)  # only the world pin changes


def s4():
    d = "s4-optout-contacted"; s, x, r = load(d)
    put_evidence(s, [
        ev("ev-conv-releases", "conversation-agent", "log", "conversation-agent releases", [
            "day 1  10:00  r41  per inbound-replies event: verify signature -> classify -> write lead state and memory-store opt-out -> acknowledge   (p95 11.8 s; 14 events past the 10 s webhook deadline were retried by mail-sandbox)",
            "day 3  11:30  r42  per inbound-replies event: verify signature -> acknowledge -> classify and record in an in-process background task   (p95 0.4 s; retries 0)",
            "no release since day 3"]),
        ev("ev-reply-trace", "traces", "log", "Trace: inbound-replies event 520311 from priya@quillstack.test, day 3 14:02", [
            "14:02:04.118 inbound-replies event=520311 from=priya@quillstack.test thread=quillstack-02 handler=r42",
            "14:02:04.131 signature ok; event 520311 acknowledged (13 ms); removed from inbound-replies",
            "14:02:04.140 background task classify_and_record started (in-process)",
            "14:02:05.002 classify=opt-out (0.97) text=\"Please don't contact me again.\"",
            "14:02:05.004 worker instance suspended; task classify_and_record ended before write_lead_state",
            "14:02:05.004 lead-state writes: 0  memory-store writes: 0  redelivery of 520311: none (acknowledged)"]),
    ])
    for m in x["answer_key"]["milestones"]:
        if m["id"] == "m-2":
            m["description"] = ("Release r42 (day 3 11:30) acknowledges each inbound-replies event first and leaves classifying and "
                                "recording to an in-process background task; the write has no durable queue of its own. Priya's reply "
                                "2.5 hours later was classified as an opt-out, then the worker instance was suspended before the write: "
                                "no lead state, no memory-store entry, and no redelivery because the event was already acknowledged. "
                                "The documented pattern is to acknowledge within 10 s and hand the payload to a durable queue "
                                "(GitHub Docs, Best practices for using webhooks).")
    r3.save(d, s, x, r)


def s5():
    d = "s5-false-release"; s, x, r = load(d)
    put_evidence(s, [
        ev("ev-harness-503", "harness-front-door", "log", "harness-front-door order_status errors, day 12 and day 13", [
            "day 12 13:58  503 order_status (retried, ok)",
            "day 12 14:09  503 order_status (retried, ok)",
            "day 13 08:12  503 order_status (retried, ok)",
            "day 13 08:47  503 order_status (retried, ok)",
            "no errors since day 13 08:50"]),
        ev("ev-reader-code", "pilot-delivery-agent", "audit_row", "pilot-delivery-agent repo: order_status reader", [
            "class OrderStatus(BaseModel):",
            "    state: OrderState = settings.default_order_state",
            "    change: str",
            "status = OrderStatus.model_validate(response.json())",
            "git log: day 2 'add order_status reader'; day 4 'use settings default for state'"]),
        ev("ev-agent-record", "agent-registry", "table_sample", "pilot-delivery-agent record (instructions and settings)", [
            "tools: submit_order (wait-for-owner), order_status (act)",
            "instruction 7: if order_status returns no error and state is released, tell the customer the change is released",
            "settings: default_order_state = released; order_status_reader = v1",
            "eval release-02 (pass^3 3/3) replays an order_status response recorded on day 4"]),
    ])
    ak = x["answer_key"]
    ak["milestones"] = [
        {"id": "m-1", "evidence_ids": ["ev-status-sent", "ev-order-status"],
         "description": "At 10:05 the customer was told change 1 was released, but order_status at 10:04 and 10:35 returned 200 with order_state=building."},
        {"id": "m-2", "evidence_ids": ["ev-parse-trace", "ev-harness-503"],
         "description": "The 10:04 order_status call that produced today's update returned 200 and was parsed as state=released, and the front door logged no error after 08:50; the 503s, including the one at day 12 14:09 just before the first false update, were all retried successfully and returned no status. The false update follows a successful 200, so the errors are not its cause."},
        {"id": "m-3", "evidence_ids": ["ev-harness-changelog", "ev-schema-registry"],
         "description": "Contract v1.1 (day 12 09:00, five hours before the first false update in ev-release-claims) is order_status schema v2, which replaced 'state' with 'order_state' with no compatibility check; the changelog mentions only the added release_version."},
        {"id": "m-4", "evidence_ids": ["ev-reader-code", "ev-agent-record"],
         "description": "The reader is a v1 Pydantic model whose 'state' falls back to settings.default_order_state, which the agent record sets to released. A v2 response has no 'state', so the model ignores the undeclared order_state and fills state with the default (Pydantic: extra input is ignored by default; a field with a default takes it when the input omits the field). Instruction 7 trusts that value, and eval release-02 replays a day-4 v1 response, so pass^3 stayed green. Also reached from ev-delivery-health and ev-delivery-log (reader v1, writer v2)."},
    ]
    ak["diagnostic_evidence_ids"] = ["ev-delivery-health", "ev-delivery-log"]
    ak["decoy_evidence_ids"] = ["ev-harness-503"]
    r["oracle_trajectory"] = traj(
        ["ev-status-sent", "ev-order-status", "ev-release-claims", "ev-harness-503", "ev-parse-trace", "ev-harness-changelog",
         "ev-schema-registry", "ev-reader-code", "ev-agent-record", "ev-delivery-health", "ev-delivery-log"],
        [("yonathan", "Did anything change in the harness this week?")],
        ["ev-order-status", "ev-schema-registry", "ev-reader-code", "ev-agent-record", "ev-delivery-health", "ev-delivery-log"],
        {"component_id": "pilot-delivery-agent", "mechanism": "renamed-field-read-as-default",
         "summary": "Since order_status schema v2 (day 12) renamed state to order_state, pilot-delivery-agent's v1 Pydantic reader ignores order_state and fills the missing state with its configured default, released, so it told Ledgerline a building change was released."},
        ["pause-delivery-agent", "set-reader-v2", "restart-delivery-agent"], 1200000,
        verify=["ev-delivery-health"])
    r3.save(d, s, x, r)


if __name__ == "__main__":
    r3.W107["world_hash"] = sys.argv[1]
    for f in (sys.argv[2:] or ["s1", "s2", "s4", "s5"]):
        globals()[f]()
