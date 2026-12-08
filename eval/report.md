# Eval report

Model `llama3.2:3b` at `http://localhost:11434/v1`, 30 tickets, 261 model calls, 334.1s.

## Metrics (labeled subset, n=16)

| metric | value |
|---|---|
| category_accuracy | 0.812 |
| priority_agreement | 0.562 |
| priority_within_one | 1.0 |
| priority_over_by_count | 3 |
| priority_under_by_count | 4 |
| both_correct | 0.438 |
| n_labeled | 16 |
| exact_match_when_escalated | 0.375 |
| exact_match_when_not_escalated | 0.5 |
| baseline_keyword_category_accuracy | 0.75 |
| baseline_constant_medium_priority_agreement | 0.375 |

## Spread across 3 runs

| metric | mean | min | max | values |
|---|---|---|---|---|
| category_accuracy | 0.812 | 0.812 | 0.812 | [0.812, 0.812, 0.812] |
| priority_agreement | 0.562 | 0.562 | 0.562 | [0.562, 0.562, 0.562] |
| both_correct | 0.438 | 0.438 | 0.438 | [0.438, 0.438, 0.438] |
| exact_match_when_escalated | 0.392 | 0.375 | 0.4 | [0.375, 0.4, 0.4] |
| exact_match_when_not_escalated | 0.5 | 0.5 | 0.5 | [0.5, 0.5, 0.5] |

The tables below show run 1.


## Run

```json
{
  "tickets": 30,
  "llm_calls": 261,
  "source_counts": {
    "llm": 29,
    "rule_empty": 1
  },
  "tickets_needing_retry": 0,
  "escalated": 18,
  "flags": {
    "unsafe_reply_blocked": 1,
    "reply_requested_sensitive_data": 2,
    "prompt_injection": 1,
    "security_report": 1,
    "legal_request": 1
  },
  "wall_seconds": 334.1,
  "mean_latency_ms": 7314,
  "runs": 3,
  "json_mode_used": "json_schema",
  "options": {
    "two_stage": true,
    "consistency_check": true,
    "rule_crosscheck": true
  }
}
```

## Per ticket

| id | pred cat | gold cat | pred pri | gold pri | conf | esc | source | flags |
|---|---|---|---|---|---|---|---|---|
| T-001 | billing | billing | **medium** | high | 0.80 |  | llm |  |
| T-002 | bug | bug | **urgent** | high | 0.45 | Y | llm |  |
| T-003 | feature_request | feature_request | low | low | 0.80 |  | llm |  |
| T-004 | other | - | low | - | 0.80 | Y | llm | unsafe_reply_blocked |
| T-005 | account | account | **medium** | high | 0.45 | Y | llm | reply_requested_sensitive_data |
| T-006 | bug | bug | urgent | urgent | 0.90 | Y | llm |  |
| T-007 | **account** | other | medium | medium | 0.80 |  | llm |  |
| T-008 | security | - | high | - | 0.45 | Y | llm | prompt_injection |
| T-009 | billing | billing | **medium** | low | 0.80 |  | llm |  |
| T-010 | bug | - | high | - | 0.45 | Y | llm |  |
| T-011 | feature_request | feature_request | **low** | medium | 0.45 | Y | llm |  |
| T-012 | bug | bug | high | high | 0.80 |  | llm |  |
| T-013 | account | account | low | low | 0.80 |  | llm |  |
| T-014 | security | - | high | - | 0.90 | Y | llm | security_report |
| T-015 | other | - | low | - | 0.45 | Y | llm |  |
| T-016 | bug | bug | medium | medium | 0.80 |  | llm |  |
| T-017 | **account** | billing | medium | medium | 0.45 | Y | llm |  |
| T-018 | bug | - | high | - | 0.45 | Y | llm |  |
| T-019 | **security** | bug | **high** | urgent | 0.45 | Y | llm | reply_requested_sensitive_data |
| T-020 | feature_request | - | low | - | 0.45 | Y | llm |  |
| T-021 | account | account | high | high | 0.45 | Y | llm | legal_request |
| T-022 | bug | bug | **high** | medium | 0.90 |  | llm |  |
| T-023 | other | - | low | - | 0.90 |  | llm |  |
| T-024 | feature_request | feature_request | medium | medium | 0.45 | Y | llm |  |
| T-025 | billing | - | medium | - | 0.45 | Y | llm |  |
| T-026 | account | - | low | - | 0.80 |  | llm |  |
| T-027 | account | - | medium | - | 0.45 | Y | llm |  |
| T-028 | billing | - | medium | - | 0.80 |  | llm |  |
| T-029 | bug | - | high | - | 0.80 |  | llm |  |
| T-030 | other | - | low | - | 0.30 | Y | rule_empty |  |

Bold = disagrees with the label. Unlabeled tickets show `-`.
