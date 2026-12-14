# Eval results

_2026-12-14 20:00_

**2/7 scenarios fully passed · 14/45 checks · median 73.7s · model `openai/gpt-oss-120b`**

| Scenario | Outcome | Checks | Time | Tokens | LLM calls | Failed checks |
|---|---|---|---|---|---|---|
| brief | error | 1/10 | 230.1s | 36,592 | 9 | is_plan, places_are_real, why_for_every_item, within_window, has_tradeoffs_and_plan_b, within_budget_x1.1, no_meat_focused, no_high_crowd, at_most_4_stops |
| vague | error | 0/2 | 0.8s | 0 | 0 | is_clarify, asks_with_options |
| unknown_city | clarify | 2/2 | 5.7s | 3,643 | 2 | — |
| tiny_budget | plan | 8/8 | 50.5s | 17,651 | 6 | — |
| family_metro | error | 2/9 | 209.0s | 41,629 | 10 | is_plan, places_are_real, why_for_every_item, within_window, has_tradeoffs_and_plan_b, no_bars, at_least_2_stops |
| no_alcohol_nightlife | error | 0/7 | 75.2s | 20,441 | 7 | is_plan, places_are_real, why_for_every_item, within_window, has_tradeoffs_and_plan_b, no_bars, within_budget_x1.1 |
| area_walk | error | 1/7 | 73.7s | 17,343 | 6 | is_plan, places_are_real, why_for_every_item, within_window, has_tradeoffs_and_plan_b, within_budget_x1.1 |
