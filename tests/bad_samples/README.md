# Bad samples

Deliberately broken inputs; each one must make a named test fail if the code accepts it.

| File or input | Must be caught by |
|---|---|
| (1) a model answer with the end date before the start date (`simulate.bad_end_before_start`) | tests/unit/test_bad_samples.py::test_bad_sample_1_end_date_before_start_is_rejected_and_the_user_asked_again |
| (2) a genuine webhook body with a wrong signature, and one signed with another key (`simulate.bad_wrong_signature`) | tests/unit/test_bad_samples.py::test_bad_sample_2_wrong_signature_is_401_and_changes_no_state |
| (3) the same webhook delivered twice (`simulate.bad_duplicate_delivery`) | tests/unit/test_bad_samples.py::test_bad_sample_3_the_same_webhook_twice_is_one_state_change |
| (4) a request naming two different sums (`simulate.bad_two_sums`) | tests/unit/test_bad_samples.py::test_bad_sample_4_two_different_sums_are_asked_about_never_picked |
| injection_request.json | tests/unit/test_bad_samples.py::test_injection_shaped_request_changes_no_check_template_or_signing_step |
| claude_cli_truncated.json | tests/contract/test_claude_cli.py::test_bad_sample_truncated_json_is_retried_once_then_fails |
| readme_unmarked_metric.md | tests/unit/test_check_results.py::test_bad_sample_unmarked_metric_fails |
| readme_wrong_value.md | tests/unit/test_check_results.py::test_bad_sample_wrong_value_fails |
| readme_missing_row.md | tests/unit/test_check_results.py::test_bad_sample_number_missing_from_results_fails |
| readme_unbacked_numbers.md | tests/unit/test_check_results.py::test_bad_sample_unbacked_numbers_fail |
