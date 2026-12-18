| sample | expected | observed | result |
|---|---|---|---|
| 1 end date before start date | rejected, user asked again, no contract until fixed | asked=True, drafted after first message=False, after the reply: sent_for_signature | PASS |
| 2 valid body, wrong signature | 401, no state change | wrong signature 401, wrong key 401, state sent_for_signature unchanged=True; the genuine delivery then 200 | PASS |
| 3 same webhook twice | one state change | first 200, second 200 duplicate, state changes to signed: 1, signed notices: 1 | PASS |
| 4 two different sums | the agent asks, does not pick one | asked about both sums=True, drafted=False | PASS |
