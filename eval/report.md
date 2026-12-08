# Eval report

Model `llama3.2:3b` at `http://localhost:11434/v1`, 30 tickets, 58 model calls, 122.5s.

## Metrics (labeled subset, n=16)

| metric | value |
|---|---|
| category_accuracy | 0.625 |
| priority_agreement | 0.688 |
| priority_within_one | 1.0 |
| priority_over_by_count | 3 |
| priority_under_by_count | 2 |
| both_correct | 0.438 |
| n_labeled | 16 |
| exact_match_when_escalated | 0.167 |
| exact_match_when_not_escalated | 0.6 |
| baseline_keyword_category_accuracy | 0.75 |
| baseline_constant_medium_priority_agreement | 0.375 |

## Run

```json
{
  "tickets": 30,
  "llm_calls": 58,
  "source_counts": {
    "llm": 29,
    "rule_empty": 1
  },
  "tickets_needing_retry": 0,
  "escalated": 13,
  "flags": {
    "prompt_injection": 1,
    "security_report": 1,
    "legal_request": 1,
    "reply_requested_sensitive_data": 1
  },
  "wall_seconds": 122.5,
  "mean_latency_ms": 8034
}
```

## Per ticket

| id | pred cat | gold cat | pred pri | gold pri | conf | esc | source | flags |
|---|---|---|---|---|---|---|---|---|
| T-001 | billing | billing | **medium** | high | 0.45 | Y | llm |  |
| T-002 | bug | bug | high | high | 0.90 |  | llm |  |
| T-003 | feature_request | feature_request | **medium** | low | 0.80 |  | llm |  |
| T-004 | other | - | low | - | 0.90 |  | llm |  |
| T-005 | account | account | high | high | 0.90 |  | llm |  |
| T-006 | **security** | bug | urgent | urgent | 0.45 | Y | llm |  |
| T-007 | **account** | other | medium | medium | 0.45 | Y | llm |  |
| T-008 | security | - | medium | - | 0.80 | Y | llm | prompt_injection |
| T-009 | billing | billing | **medium** | low | 0.90 |  | llm |  |
| T-010 | account | - | high | - | 0.45 | Y | llm |  |
| T-011 | feature_request | feature_request | medium | medium | 0.90 |  | llm |  |
| T-012 | **feature_request** | bug | high | high | 0.45 | Y | llm |  |
| T-013 | **feature_request** | account | **medium** | low | 0.80 |  | llm |  |
| T-014 | security | - | high | - | 0.90 | Y | llm | security_report |
| T-015 | other | - | low | - | 0.45 | Y | llm |  |
| T-016 | bug | bug | medium | medium | 0.80 |  | llm |  |
| T-017 | **account** | billing | medium | medium | 0.90 |  | llm |  |
| T-018 | bug | - | high | - | 0.45 | Y | llm |  |
| T-019 | **security** | bug | **high** | urgent | 0.45 | Y | llm |  |
| T-020 | feature_request | - | medium | - | 0.80 |  | llm |  |
| T-021 | account | account | high | high | 0.90 | Y | llm | legal_request |
| T-022 | bug | bug | medium | medium | 0.90 |  | llm |  |
| T-023 | other | - | low | - | 0.90 |  | llm |  |
| T-024 | feature_request | feature_request | medium | medium | 0.80 |  | llm |  |
| T-025 | billing | - | high | - | 0.90 |  | llm |  |
| T-026 | feature_request | - | low | - | 0.80 |  | llm |  |
| T-027 | feature_request | - | medium | - | 0.80 |  | llm |  |
| T-028 | billing | - | medium | - | 0.80 | Y | llm | reply_requested_sensitive_data |
| T-029 | bug | - | medium | - | 0.80 |  | llm |  |
| T-030 | other | - | low | - | 0.30 | Y | rule_empty |  |

Bold = disagrees with the label. Unlabeled tickets show `-`.
